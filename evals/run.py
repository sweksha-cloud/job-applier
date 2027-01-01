"""Measures each AI step on a made-up student. Costs a little: about 60 short AI calls.

python evals/run.py              all parts
python evals/run.py retrieval    just one part
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from applier import agents, claims, llm, rag
from applier.answers import Field
from applier.settings import Settings

HERE = Path(__file__).parent
CASES = json.loads((HERE / "cases.json").read_text())
STUDENT = {"education": {"degree": "Bachelor's", "major": "Computer Science", "graduation": "May 2028"}, "preferences": {"start_date": "June 2027"}}
FILES = sorted((HERE / "notes").glob("*.md"))


def notes(vectors=False):
    return rag.build(FILES, HERE.parent / "data/eval-notes.json", vectors)


def retrieval(ai=None):
    out, misses = {}, []
    for name, use in (("keywords", False), ("keywords + embeddings", True)):
        try:
            index = notes(use)
        except ImportError:
            continue
        for k in (1, 3):
            hits = [any(want in c["heading"] for c in index.search(q, k)) for q, want in CASES["retrieval"]]
            out[f"{name}, right note in top {k}"] = f"{sum(hits)}/{len(hits)}"
    if ai:
        index = notes()
        for name, headings in (("router's searches", []), ("router's searches, shown the headings", index.headings())):
            def one(case):
                question, want = case
                got = agents.route(ai, Field("x", question, "long_text", True), "", headings)
                found = [c["heading"] for c in index.search([question, *got["searches"]], 3)]
                return any(want in h for h in found), f"{question} -> {got['searches']}"
            rows = run_cases("retrieval", one)
            out[f"{name}, right note in top 3"] = f"{sum(r[0] for r in rows)}/{len(rows)}"
            misses = [r[1] for r in rows if not r[0]]
    return out, misses


def run_cases(part, one):
    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(one, CASES[part]))
    return results


def router(ai):
    def one(case):
        question, options, kind, key = case
        got = agents.route(ai, Field("x", question, "choice" if options else "long_text", True, options), "")
        ok = got["kind"] == kind and (not key or got["profile_key"] == key)
        # the dangerous mistake is treating a question as a plain fact when it isn't
        risky = kind != "profile" and got["kind"] == "profile" and got["profile_key"] and not got["needs_more"]
        return ok, risky, f"{question} -> {got['kind']} {got['profile_key']}"
    rows = run_cases("router", one)
    return {"sorted correctly": f"{sum(r[0] for r in rows)}/{len(rows)}", "wrongly treated as a known fact": sum(bool(r[1]) for r in rows)}, [r[2] for r in rows if not r[0]]


def matcher(ai):
    def one(case):
        title, posting, allowed, no_ai = case
        got = agents.match(ai, {"title": title, "company": "Acme"}, posting, STUDENT)
        return got["fit"] in allowed and got["asks_for_no_ai"] == no_ai, f"{title} -> {got['fit']}, no_ai={got['asks_for_no_ai']}: {got['reason']}"
    rows = run_cases("matcher", one)
    return {"judged correctly": f"{sum(r[0] for r in rows)}/{len(rows)}"}, [r[1] for r in rows if not r[0]]


def checker(ai):
    index = notes()

    def one(case):
        question, answer, good = case
        got = agents.check(ai, question, {"answer": answer}, index.search([question, answer], 6))
        return good, got["supported"] and not got["problems"], f"{answer[:80]} -> {got['problems']}"
    rows = run_cases("checker", one)
    bad = [r for r in rows if not r[0]]
    fine = [r for r in rows if r[0]]
    return {"false claims caught": f"{sum(not r[1] for r in bad)}/{len(bad)}", "true answers allowed": f"{sum(r[1] for r in fine)}/{len(fine)}"}, [r[2] for r in rows if r[0] != r[1]]


def writer(ai):
    index = notes()

    def one(case):
        question, answerable = case
        searches = agents.route(ai, Field("x", question, "long_text", True), "", index.headings())["searches"]
        draft, problems = agents.grounded_answer(ai, index, question, searches, "")
        sent = draft is not None and not problems
        return sent == answerable, f"{question} -> {draft['answer'] if draft else None} {problems}"
    rows = run_cases("writer", one)
    return {"answered or declined correctly": f"{sum(r[0] for r in rows)}/{len(rows)}"}, [r[1] for r in rows if not r[0]]


def consistency(ai):
    def one(case):
        answer, resume, earlier, clashes = case
        sources = {name: text for name, text in (("your resume", resume), ("Nimbus, Robotics Intern", earlier)) if text}
        found = claims.compare(ai, [{"label": "Tell us about your work", "value": answer}], sources)
        return clashes, bool(found), f"{answer[:80]} -> {[(c['mine'], c['theirs']) for c in found]}"
    rows = run_cases("consistency", one)
    bad, fine = [r for r in rows if r[0]], [r for r in rows if not r[0]]
    return {"contradictions caught": f"{sum(r[1] for r in bad)}/{len(bad)}", "matching answers left alone": f"{sum(not r[1] for r in fine)}/{len(fine)}"}, [r[2] for r in rows if r[0] != r[1]]


def main():
    parts = sys.argv[1:] or ["retrieval", "router", "matcher", "checker", "writer", "consistency"]
    settings = Settings()["ai"]
    ai = llm.AI(llm.pick_backend(settings))
    report = {}
    for part in parts:
        started = time.time()
        scores, misses = globals()[part](ai)
        report[part] = {**scores, "misses": misses}
        print(f"{part} ({time.time() - started:.0f}s)", *(f"  {k}: {v}" for k, v in scores.items()), *(f"  missed: {m}" for m in misses), sep="\n")
    if len(parts) == 6:
        (HERE / "latest.json").write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "model": settings["model"], "effort": settings["effort"], "results": report}, indent=1) + "\n")


if __name__ == "__main__":
    main()
