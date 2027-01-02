import argparse
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import backup, canary, claims, forms, jobs, llm, ops, pipeline, rag, summary, web
from .settings import Settings
from .store import Store


def main():
    try:
        command()
    except llm.AIError as error:
        sys.exit(f"The AI step failed: {error}")


def command():
    parser = argparse.ArgumentParser(prog="applier", description="Prepares and sends internship applications from answers you approved.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="see what's still missing from your setup")
    sub.add_parser("index", help="read your notes again after they change")
    find = sub.add_parser("find", help="list matching jobs without preparing anything")
    find.add_argument("--all", action="store_true")
    run = sub.add_parser("run", help="find, prepare and finish applications")
    run.add_argument("--limit", type=int)
    run.add_argument("--show", action="store_true", help="watch the browser")
    run.add_argument("--daily-after", type=int, metavar="HOUR", help="for the schedule: run once a day, and not before this hour")
    sub.add_parser("status", help="counts, and what the AI has used")
    health = sub.add_parser("health", help="exit with 1 if the daily run needs attention")
    health.add_argument("--notify", action="store_true", help="also show a notification")
    health.add_argument("--wait", action="store_true", help="let a run that just started finish first")
    sub.add_parser("backup", help="copy the application history and check the copy")
    restore = sub.add_parser("restore", help="go back to a backup without forgetting what was sent")
    restore.add_argument("file", nargs="?", help="newest good one if left out")
    sub.add_parser("selftest", help="check that this version can start with your files; sends nothing")
    page = sub.add_parser("web", help="open the review page")
    page.add_argument("--hours", type=float, help="close it after this long")
    sub.add_parser("finish", help="send what you've answered, in a window where you can type an emailed code")
    last = sub.add_parser("summary", help="what the last run sent, what it didn't, and why")
    last.add_argument("--days", type=int, help="the last few days instead")
    sub.add_parser("pause")
    sub.add_parser("resume")
    sub.add_parser("canary", help="check that the real forms still work with this code")
    interview = sub.add_parser("interview", help="practise on what you told one company")
    interview.add_argument("company")
    interview.add_argument("--list", action="store_true", help="just print the questions")
    interview.add_argument("--fresh", action="store_true", help="write new questions")
    ask = sub.add_parser("ask", help="draft one answer from your notes")
    ask.add_argument("question")
    args = parser.parse_args()

    try:
        settings = Settings()
    except SystemExit as error:
        # a typo in the settings would otherwise stop the daily run without a word
        if args.command == "run" or getattr(args, "notify", False):
            ops.notify(str(error))
        raise
    if args.command == "restore":
        chosen, found, fixed = backup.restore(settings.data, args.file)
        print(f"Restored {found['jobs']} jobs from {chosen.name}. {fixed} sent since then were added back.")
        return
    if args.command == "canary":
        broken = canary.check(settings)
        print("\n".join(broken) or "All forms look right.")
        sys.exit(1 if broken else 0)
    if args.command == "find":
        from .jobs import find as find_jobs
        found, skipped = find_jobs(settings["jobs"])
        for job in found if args.all else found[:25]:
            print(f"{job['site']:<11}{job['role']:<12}{job['company']}: {job['title']}")
        print(f"\n{len(found)} match. Left out: " + ", ".join(f"{n} {why}" for why, n in Counter(skipped).most_common()))
        return

    try:
        if args.command == "run":
            backup.make(settings.data)   # before anything can change it, including a migration
        store = Store(settings.data / "applier.db")
    except sqlite3.DatabaseError as error:
        ops.notify("The application history is damaged. Run: applier restore")
        sys.exit(f"The application history can't be read ({error}). Run `applier restore`.")
    if args.command == "run" and args.daily_after is not None and not ops.due(store, args.daily_after):
        return print("Not due: it already ran today, or it's too early.")
    index = settings.data / "notes.json"
    if args.command == "check":
        return check(settings, index)
    if args.command == "index":
        files = settings.note_files()
        notes = rag.build(files, index, settings["notes"]["embeddings"])
        print(f"Indexed {len(notes.chunks)} pieces from {len(files)} files.")
    elif args.command == "status":
        print("\n".join(f"{n:>4}  {web.NAMES.get(s, s)}" for s, n in Counter(r["status"] for r in store.all()).most_common()) or "No jobs yet.")
        for r in store.db.execute("select step, count(*) n, sum(input_tokens) i, sum(output_tokens) o, avg(seconds) s, sum(1-ok) bad from ai_calls group by step"):
            print(f"{r['step']:<9}{r['n']} calls, {r['i'] or 0} tokens in, {r['o'] or 0} out, {r['s']:.1f}s each, {r['bad']} failed")
        for r in store.runs():
            print(f"run {r['started'][:16]} {r['outcome'] or 'unfinished'}: {r['detail'] or ''}")
    elif args.command == "health":
        if args.wait:
            ops.wait_for_run(settings.data)
        wrong = ops.problems(store)
        for name, p in ops.promises(store).items():
            print(f"{name}: {p['good']} of {p['of']} (promise {p['promise']:.0%}, {max(p['left'], 0):.0%} of the error budget left)")
        print("\n".join(wrong) or "Healthy.")
        if wrong and args.notify:
            ops.notify(wrong[0][:150])
        sys.exit(1 if wrong else 0)
    elif args.command in ("pause", "resume"):
        store.flag("paused", "yes" if args.command == "pause" else "no")
        if args.command == "resume":
            store.flag("trusted_since", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        print("Paused." if args.command == "pause" else "Running again.")
    elif args.command == "summary":
        print(summary.text(summary.build(store, args.days, settings["jobs"].get("near", []))))
    elif args.command == "finish":
        with ops.only_one(settings.data):
            backup.make(settings.data)
            pipeline.finish_with_you(settings, store)
    elif args.command == "backup":
        print(f"Saved and checked {backup.make(settings.data)}")
    elif args.command == "selftest":
        settings.profile(), rag.load(index), llm.pick_backend(settings["ai"])
        with forms.browser_page() as page:
            page.set_content("<p>ok</p>")
        print("This version starts fine.")
    elif args.command == "web":
        try:
            web.serve(settings, hours=args.hours)
        except KeyboardInterrupt:
            pass
    else:
        ai, notes = llm.AI(llm.pick_backend(settings["ai"]), store), rag.load(index)
        if args.command == "run":
            ops.stay_awake()
            try:
                with ops.recorded(store, settings.data) as result:
                    if args.daily_after is not None:
                        ops.wait_for_internet(settings["jobs"]["feed"])
                    result.update(pipeline.run(settings, store, ai, notes, args.limit, args.show))
            except pipeline.Stopped as stop:
                sys.exit(f"Stopped early: {stop}")
            finally:
                print("\n" + summary.text(summary.build(store, near=settings["jobs"].get("near", []))))
                if args.daily_after is not None:
                    ops.show_summary(settings.data)
        elif args.command == "interview":
            interview_practice(settings, store, ai, args)
        else:
            from .agents import grounded_answer, route
            from .answers import Field
            searches = route(ai, Field("", args.question, "long_text", True), "", notes.headings())["searches"]
            draft, problems = grounded_answer(ai, notes, args.question, searches, "")
            print(draft["answer"] if draft else "No draft.")
            for claim in (draft or {"claims": []})["claims"]:
                print(f'  "{claim["quote"]}" ({claim["source"]})')
            if problems:
                print("Failed its check: " + "; ".join(problems))


def interview_practice(settings, store, ai, args):
    rows = [r for r, _ in claims.told(store) if args.company.lower() in r["company"].lower()]
    if not rows:
        sys.exit("Nothing was sent or filled in for a company with that name.")
    for row in rows[1:]:
        print(f"Also: {row['company']}, {row['title']}")
    row = rows[0]
    path = claims.sent_resume(settings.data, row)
    resume = claims.resume_text(path) if path else ""
    cards = [] if args.fresh else store.cards(row["key"])
    if not cards:
        try:
            posting = jobs.description(pipeline.as_job(row))
        except Exception:   # the posting is often gone by the time you get an interview
            posting = ""
        cards = store.cards(row["key"], claims.questions(ai, row, resume, posting))
    print(f"{row['company']}, {row['title']}. {len(cards)} questions about what you told them.\n")
    for n, card in enumerate(cards, 1):
        print(f"{n}. {card['question']}\n   You told them: \"{card['quote']}\" ({card['source']})")
        if args.list:
            print(f"   Explain: {card['listen_for']}\n")
            continue
        said = input("   Your answer (Enter to skip, q to stop): ").strip()
        if said.lower() == "q":
            break
        if said:
            heard = claims.grade(ai, card, said, row, resume)
            print("".join(f"   Clashes: {c}\n" for c in heard["clashes"]) + (f"   Add: {heard['missing']}\n" if heard["missing"] else "") + ("   Solid.\n" if heard["solid"] else ""))
        else:
            print(f"   Explain: {card['listen_for']}\n")


def check(settings, index):
    profile, missing = settings.profile(), []
    for section in ("contact", "education", "facts", "preferences"):
        missing += [f"{section}.{k}" for k, v in profile.get(section, {}).items() if not v]
    for role in ["default", *settings["jobs"]["roles"]]:
        path = profile.get("resumes", {}).get(role, "")
        if path and not pipeline.pick_resume({"resumes": {role: path}}, role):
            missing.append(f"resumes.{role} (file not found)")
    missing += [f"resumes_by_title.{words} (file not found)" for words, path in profile.get("resumes_by_title", {}).items() if not Path(path).expanduser().is_file()]
    if not pipeline.pick_resume(profile, "default"):
        missing.append("resumes.default")
    print("Still blank: " + (", ".join(missing) or "nothing"))
    print(f"Notes: {len(settings.note_files())} files listed, " + ("indexed" if index.exists() else "not indexed yet (run `applier index`)"))
    print(f"Mode: {settings['run']['mode']}, up to {settings['run']['daily_limit']} sent a day")


if __name__ == "__main__":
    main()
