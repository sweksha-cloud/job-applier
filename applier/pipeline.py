"""Takes a job from found to submitted, and stops for you whenever something isn't certain."""
import json
import traceback
from pathlib import Path

from . import agents, answers, claims, forms, jobs, ops, repeats
from .llm import AIError


def pick_resume(profile, role, title=""):
    """A word in the job title wins, then the role type, then the default."""
    by_title = (p for words, p in profile.get("resumes_by_title", {}).items() if any(w.strip() in title.lower() for w in words.split("|")))
    path = next(by_title, "") or profile.get("resumes", {}).get(role) or profile.get("resumes", {}).get("default", "")
    path = Path(path).expanduser() if path else None
    return str(path) if path and path.is_file() else ""


class NotOpenToYou(Exception):
    """A question showed that this job is for someone else."""


def answer_field(field, job, posting, profile, store, ai, notes, send_unread=(), before=None):
    """Returns a dict for the packet: value, source, ask (why you're needed), and proof for written answers."""
    ruled = answers.leftover(field, profile, before) or answers.from_rules(field, profile, store, job["company"])
    if ruled is not None and ruled.stop:
        raise NotOpenToYou(ruled.stop)
    if ruled is None and field.kind == "file":
        resume = pick_resume(profile, job["role"], job.get("title", ""))
        ruled = answers.Answer(resume, Path(resume).name) if resume else answers.Answer(ask="no resume file is set")
    term = job.get("term") or ""
    if ruled is not None:
        ruled = answers.settle(field, ruled, profile, posting, term)
        return {"value": ruled.value, "source": ruled.source, "ask": ruled.ask, "proof": []}

    kind = agents.route(ai, field, posting, notes.headings())
    if kind["kind"] == "profile" and kind["profile_key"] and not kind["opposite"] and not kind["needs_more"]:
        key = kind["profile_key"]
        section = "education" if key in ("graduation", "gpa", "school", "major", "degree") else "preferences"
        given = answers.give(field, profile.get(section, {}).get(key, ""), f"{section}.{key}")
        given = answers.settle(field, given, profile, posting, term)
        return {"value": given.value, "source": given.source, "ask": given.ask, "proof": []}
    if kind["kind"] in ("experience", "motivation") and not field.options:
        draft, problems = agents.grounded_answer(ai, notes, field.label, kind["searches"], posting)
        text, proof = (draft["answer"], draft["claims"]) if draft else (None, [])
        if problems:
            return {"value": text, "source": "draft that failed its check", "ask": "; ".join(problems[:3]), "proof": proof}
        ask = "" if kind["kind"] in send_unread else "read this draft before it goes out"
        return {"value": text, "source": "written from your notes", "ask": ask, "proof": proof}
    return {"value": None, "source": "", "ask": f"needs your own answer ({kind['kind']})", "proof": []}


def prepare(job, page, settings, profile, store, ai, notes):
    """Fill in a packet for one job. Never touches the real form's submit button."""
    posting = jobs.description(job)
    if answers.bans_ai(posting):
        return "needs_you", "the posting asks for no AI help, so this one is yours to write", {}
    if answers.citizens_only(posting, profile.get("facts", {})):
        return "skipped", "US citizens only", {}
    limit, row = repeats.stated_limit(posting), store.get(job["key"])
    if limit and (why := store.similar(row, settings["jobs"]["again_after_days"], settings["jobs"]["ask_after_per_company"], limit)):
        return "needs_you", why, {}
    fit = agents.match(ai, job, posting, profile)
    if fit["asks_for_no_ai"]:
        return "needs_you", "the posting asks for no AI help, so this one is yours to write", {}
    if fit["fit"] == "no":
        return "skipped", "; ".join(fit["blockers"]) or fit["reason"], {}

    forms.open_form(page, job)
    options = jobs.greenhouse_options(job) if job["site"] == "greenhouse" else None
    packet = {"fit": fit, "fields": []}
    for field in forms.read_fields(page, job["site"], options):
        if answers.bans_ai(field.label):
            return "needs_you", "the form asks for no AI help, so this one is yours to write", {}
        try:
            result = answer_field(field, job, posting, profile, store, ai, notes, settings["run"]["send_unread"], packet["fields"][-1] if packet["fields"] else None)
        except NotOpenToYou as stop:
            return "skipped", str(stop), {}
        packet["fields"].append({"id": field.id, "label": field.label, "kind": field.kind, "required": field.required,
                                 "options": field.options, **result})
    claims.check(ai, store, job["key"], packet)
    waiting = sum(1 for f in packet["fields"] if f["ask"])
    if waiting:
        return "needs_you", f"{waiting} question{'s' if waiting > 1 else ''} for you", packet
    return "ready", "", packet


def same_form(packet, fields):
    return [(f["id"], f["label"], f["options"]) for f in packet["fields"]] == [(f.id, f.label, f.options) for f in fields]


def may_send(packet, settings):
    """Good matches go out by themselves. Anything else waits until you say so on the review page."""
    return bool(packet.get("go")) or packet.get("fit", {}).get("fit") in settings["run"].get("send_fits", ["good"])


def finish(job, packet, page, settings, store, hold=False, person=False):
    """Fill the live form, check every box, then submit (auto mode) or stop (practice mode, or on hold).

    With a person there, a site that emails a code gets time for it to be typed in."""
    forms.open_form(page, job)
    options = jobs.greenhouse_options(job) if job["site"] == "greenhouse" else None
    fields = forms.read_fields(page, job["site"], options)
    if not same_form(packet, fields):
        store.set(job["key"], "found", "the form changed, so it will be prepared again", packet={})
        return "found"
    values = {f["id"]: f["value"] for f in packet["fields"]}
    practice = hold or settings["run"]["mode"] != "auto"
    if practice:
        forms.block_sending(page)
    try:
        with store.step(job["key"], "fill in and check"):
            forms.fill(page, job, fields, values)
            wrong = forms.read_back(page, fields, values)
        return _finish(job, page, settings, store, wrong, practice, person)
    finally:
        if practice:
            page.goto("about:blank")
            forms.allow_sending(page)


def _finish(job, page, settings, store, wrong, practice, person):
    shot = settings.data / "screenshots" / (job["key"].replace(":", "-") + ".png")
    shot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(shot), full_page=True)
    if wrong:
        store.set(job["key"], "needs_you", "these didn't fill in correctly: " + ", ".join(wrong)[:300], screenshot=shot)
        return "needs_you"
    if practice:
        store.set(job["key"], "practiced", "filled in but not sent", screenshot=shot)
        return "practiced"
    if store.flag("paused") == "yes":
        return "ready"
    claims.keep_resume(settings.data, job["key"], claims.fields_of(store.get(job["key"])))
    if not store.claim(job["key"], 1000 if person else settings["run"]["daily_limit"]):
        return "ready"
    try:
        with store.step(job["key"], "send"):
            status, reason = forms.submit(page, job["site"], person) if person else forms.submit(page, job["site"])
    except forms.NeedsPerson as stop:
        # raised only when nothing was sent
        store.set(job["key"], "needs_you", str(stop), screenshot=shot)
        store.release(job["key"])
        return "needs_you"
    except Exception as error:
        status, reason = "unsure", f"stopped during submit: {type(error).__name__}"
    if not page.is_closed():
        page.screenshot(path=str(shot), full_page=True)
    store.set(job["key"], status, reason, screenshot=shot)
    return status


def as_job(row):
    job = {k: row[k] for k in ("key", "company", "title", "url", "role", "site", "term")}
    return job


def guarded(store, key, work):
    """One broken posting shouldn't stop the run."""
    try:
        return work()
    except forms.NeedsPerson as stop:
        status, reason = "needs_you", str(stop)
    except AIError as error:
        store.set(key, "found", f"AI step failed, will try again next run: {error}"[:300])
        return "ai_failed"
    except jobs.Closed as error:
        status, reason = "skipped", str(error)
    except Exception as error:
        traceback.print_exc()
        status, reason = "error", f"{type(error).__name__}: {error}"[:300]
    if store.get(key)["status"] in ("submitting", "submitted"):
        status = "unsure"
    store.set(key, status, reason)
    return status


class Stopped(Exception):
    """The run ended early because things kept failing."""


class Breaker:
    """Stops the run after three failures in a row. That's a broken site or a broken program, not a bad posting."""

    def __init__(self):
        self.failed = 0

    def saw(self, status):
        self.failed = self.failed + 1 if status in ("error", "ai_failed", "unsure") else 0
        if self.failed == 3:
            raise Stopped(f"three in a row ended in {status}")


def run(settings, store, ai, notes, limit=None, show=False, say=print):
    if store.flag("paused") == "yes":
        say("Paused. Run `applier resume` to continue.")
        return {}
    profile, tally, breaker = settings.profile(), {}, Breaker()
    if fixed := store.remember_sent():
        say(f"{fixed} sent before the database was restored. They're under \"Check these\" and won't be sent again.")
    others = []
    found, skipped = jobs.find(settings["jobs"], others=others)
    new = sum(store.add(job, settings["jobs"]["again_after_days"]) for job in found)
    store.set_outside(others)
    search = f"{len(found)} jobs match your rules, {new} new. Left out: " + ", ".join(f"{n} {why}" for why, n in sorted(skipped.items(), key=lambda x: -x[1]))
    store.flag("last_search", search)
    say(search)
    repeat_rules = (settings["jobs"]["again_after_days"], settings["jobs"]["ask_after_per_company"])
    auto, limit_today, told = settings["run"]["mode"] == "auto", settings["run"]["daily_limit"], []

    def enough():
        return auto and store.sent_today() >= limit_today

    def held():
        why = auto and ops.sending_held(store)
        if why and not told:
            told.append(why)
            say(f"Not sending: {why}")
        return bool(why)

    def count(status):
        tally[status] = tally.get(status, 0) + 1
        breaker.saw(status)

    with forms.browser_page(show) as page:
        def complete(row):
            job, packet = as_job(row), json.loads(row["packet"])
            if why := store.similar(row, *repeat_rules):
                store.set(job["key"], "needs_you", why)
                return count("needs_you")
            hold = auto and not may_send(packet, settings)
            status = guarded(store, job["key"], lambda: finish(job, packet, page, settings, store, hold))
            say(f"  finished {job['company']}: {job['title']} -> {status}")
            count(status)

        # the ones already answered go first, best matches before the rest
        for row in sorted(store.all("ready"), key=lambda r: json.loads(r["packet"]).get("fit", {}).get("fit") != "good"):
            if enough() or held():
                break
            complete(row)
        # then one new job at a time until enough have gone out, so a blocked one never uses up a place
        for row in store.all("found")[: limit or settings["run"]["max_prepared_per_run"]]:
            if enough():
                break
            job = as_job(row)

            def work():
                if why := store.similar(store.get(job["key"]), *repeat_rules):
                    store.set(job["key"], "needs_you", why)
                    return "needs_you"
                with store.step(job["key"], "read and answer"):
                    status, reason, packet = prepare(job, page, settings, profile, store, ai, notes)
                store.set(job["key"], status, reason, packet)
                return status
            status = guarded(store, job["key"], work)
            say(f"  prepared {job['company']}: {job['title']} -> {status}")
            if status == "ready" and not held():
                complete(store.get(job["key"]))
            else:
                count(status)
    return tally


def can_finish(row, settings):
    """Nothing is left to answer, and it's either cleared to send or only waiting for an emailed code."""
    packet = json.loads(row["packet"] or "{}")
    if not packet.get("fields") or any(f["ask"] for f in packet["fields"]):
        return False
    return row["status"] == "ready" and may_send(packet, settings) or row["status"] == "needs_you" and row["reason"] == forms.CODE


def finish_with_you(settings, store, say=print):
    """Sends what's ready in a window you can see, so you can type in any code a site emails you."""
    if settings["run"]["mode"] != "auto":
        raise SystemExit("It's in practice mode, so nothing can be sent.")
    if store.flag("paused") == "yes":
        raise SystemExit("Paused. Run `applier resume` first.")
    tally = {}
    rows = [r for r in store.all("ready") + store.all("needs_you") if can_finish(r, settings)]
    say(f"{len(rows)} to send.")
    for row in rows:
        job, packet = as_job(row), json.loads(row["packet"])
        say(f"{job['company']}: {job['title']}")
        if why := store.similar(row, settings["jobs"]["again_after_days"], settings["jobs"]["ask_after_per_company"]):
            store.set(job["key"], "needs_you", why)
            status = "needs_you"
        else:
            if row["status"] != "ready":
                store.set(job["key"], "ready", "trying again with you there")
            with forms.browser_page(True) as page:
                status = guarded(store, job["key"], lambda: finish(job, packet, page, settings, store, person=True))
        tally[status] = tally.get(status, 0) + 1
        say(f"  {status}")
    return tally
