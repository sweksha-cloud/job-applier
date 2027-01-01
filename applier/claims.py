"""Remembers what each company was told, and notices when two answers don't agree."""
import json
import re
import shutil
from pathlib import Path

from pypdf import PdfReader

from .agents import FLAG, INTERNET, TEXT, _object, squash
from .answers import clean
from .llm import untrusted
from .repeats import APPLIED

TOLD = (*APPLIED, "ready", "practiced")
# these may differ from job to job
VARIES = ("preferences.pay", "preferences.start_date", "preferences.end_date", "preferences.how_heard")


def resume_text(path):
    try:
        return "\n".join(page.extract_text() for page in PdfReader(path).pages)
    except Exception:   # a resume that can't be read shouldn't stop an application
        return ""


def fields_of(row):
    return json.loads(row["packet"] or "{}").get("fields", [])


def told(store, but_not=""):
    """Every application that went out or is about to, with its answers."""
    return [(row, fields) for row in store.all() if row["status"] in TOLD and row["key"] != but_not and (fields := fields_of(row))]


def written(fields):
    return [f for f in fields if f["proof"] and f["value"]]


def plain_conflicts(fields, others):
    """No AI: the same question with a different answer than last time. Only the latest one counts, so a change is asked about once."""
    def facts(items):
        out = {}
        for f in items:
            if f["value"] in (None, "", []) or f["kind"] == "file" or f["proof"] or f["source"] in VARIES:
                continue
            value = ", ".join(f["value"]) if isinstance(f["value"], list) else str(f["value"])
            out[clean(f["label"]).lower()] = (f, value)
        return out
    mine, found, seen = facts(fields), [], set()
    for row, theirs in others:
        for label, (f, value) in facts(theirs).items():
            if label in seen:
                continue
            seen.add(label)
            # different forms offer different choices, so those only count when the choices are the same
            if label in mine and squash(mine[label][1]) != squash(value) and mine[label][0]["options"] == f["options"]:
                found.append({"label": mine[label][0]["label"], "mine": mine[label][1], "theirs": value, "where": row["company"], "why": "the same question got a different answer"})
    return found


def compare(ai, answers, sources):
    """Consistency reader: do these new answers contradict the resume or earlier answers? Quotes are checked by code."""
    row = _object(answer={"type": "integer"}, mine=TEXT, source=TEXT, theirs=TEXT, why=TEXT)
    schema = _object(conflicts={"type": "array", "items": row})
    system = ("A student is sending new application answers. Compare them with their resume and with what they told other companies. Report only statements about the "
              "same thing that can't both be true, or that an interviewer holding both would ask about: different numbers for the same measurement, different dates, roles, "
              "team sizes, tools or outcomes. Rounding, leaving something out, and talking about a different project are fine. "
              "A looser number that's still true, such as 'under 100 ms' beside '11 ms', counts only if the two would look like different results. "
              "Copy `mine` from the new answer and `theirs` from the source, both exactly and short. Give the answer's number and the source's name. "
              "Most of the time there are none. Keep `why` under 25 words. " + INTERNET)
    user = "\n\n".join(untrusted("new_answer", f"[{i}] {f['label']}\n{f['value']}") for i, f in enumerate(answers))
    user += "\n\n" + "\n\n".join(untrusted("source", f"[{name}]\n{text}") for name, text in sources.items())
    found = []
    for c in ai.ask("consistency", system, user, schema)["conflicts"]:
        real = 0 <= c["answer"] < len(answers) and len(squash(c["mine"])) > 3 and len(squash(c["theirs"])) > 1 \
            and squash(c["mine"]) in squash(answers[c["answer"]]["value"]) and squash(c["theirs"]) in squash(sources.get(c["source"].strip("[]"), ""))
        if real:
            found.append({"label": answers[c["answer"]]["label"], "mine": c["mine"], "theirs": c["theirs"], "where": c["source"].strip("[]"), "why": c["why"]})
    return found


def check(ai, store, key, packet):
    """Adds `conflicts` to a packet and asks you about every answer that has one. Returns how many there are."""
    fields, others = packet["fields"], told(store, key)
    found = plain_conflicts(fields, others)
    new = written(fields)
    if new:
        resume = next((f["value"] for f in fields if f["kind"] == "file" and f["value"]), "")
        sources = {"your resume": resume_text(resume)} if resume else {}
        for row, theirs in others[:12]:
            text = "\n\n".join(f"{f['label']}\n{f['value']}" for f in written(theirs))
            if text:
                sources[f"{row['company']}, {row['title']}"] = text[:6000]
        sources = {name: text for name, text in sources.items() if text}
        found += compare(ai, new, sources) if sources else []
    packet["conflicts"] = found
    for c in found:
        for f in fields:
            if f["label"] == c["label"]:
                f["ask"] = f"doesn't match {c['where']}: you say \"{c['mine']}\" here and \"{c['theirs']}\" there"
    return len(found)


def keep_resume(folder, key, fields):
    """Saves the exact resume that's being sent, since the original gets edited later. A failed copy never stops a send."""
    resume = next((f["value"] for f in fields if f.get("kind") == "file" and f["value"]), "")
    spot = folder / "sent" / (re.sub(r"[^\w@-]", "-", key) + ".pdf")
    try:
        if resume:
            spot.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(resume, spot)
    except OSError as error:
        print(f"Couldn't save a copy of the resume: {error}")


def sent_resume(folder, row):
    kept = folder / "sent" / (re.sub(r"[^\w@-]", "-", row["key"]) + ".pdf")
    return kept if kept.exists() else next((Path(f["value"]) for f in fields_of(row) if f.get("kind") == "file" and f["value"]), None)


def questions(ai, row, resume, posting=""):
    """Interviewer: questions about things this company was actually told. Each one is tied to an exact quote."""
    answers = "\n\n".join(f"{f['label']}\n{f['value']}" for f in written(fields_of(row)))
    sources = {"your answers": answers, "your resume": resume}
    schema = _object(cards={"type": "array", "items": _object(question=TEXT, quote=TEXT, source={"type": "string", "enum": list(sources)}, listen_for=TEXT)})
    system = ("You prepare a student for an interview. Write 8 questions this company's interviewer would ask about specific things the student told them, hardest first. "
              "Aim at claims that need backing up: numbers, results, design choices, what the student did versus the team. Prefer the written answers, then the resume items "
              "closest to this job. For each, copy the exact short claim it's about as `quote`, name its source, and in `listen_for` say in under 30 words what a good "
              "answer has to explain. Don't supply facts that aren't in the sources. " + INTERNET)
    user = (f"Job: {row['title']} at {row['company']}\n" + "\n\n".join(untrusted(name.replace(" ", "_"), text) for name, text in sources.items() if text)
            + "\n\n" + untrusted("posting", posting[:5000]))
    return [c for c in ai.ask("interviewer", system, user, schema)["cards"] if len(squash(c["quote"])) > 5 and squash(c["quote"]) in squash(sources[c["source"]])]


def grade(ai, card, reply, row, resume):
    """Listens to a practice answer. Says what clashed with the application and what was missing."""
    schema = _object(clashes={"type": "array", "items": TEXT}, missing=TEXT, solid=FLAG)
    system = ("A student is practising for an interview. Compare what they just said with what they told the company. In `clashes`, list anything that contradicts it. "
              "In `missing`, say in one plain sentence the most useful thing to add, or leave it empty. solid=true if it's specific and nothing clashes. "
              "Don't invent facts for them. " + INTERNET)
    sent = "\n\n".join(f"{f['label']}\n{f['value']}" for f in written(fields_of(row)))
    user = (f"Question: {card['question']}\nIt's about: {card['quote']}\nA good answer explains: {card['listen_for']}\n\n" + untrusted("said", reply)
            + "\n\n" + untrusted("told_the_company", sent + "\n\n" + resume))
    return ai.ask("listener", system, user, schema)
