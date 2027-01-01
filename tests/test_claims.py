import json

import pytest

from applier import claims, web
from applier.store import Store

JOB = {"company": "Acme", "title": "Software Intern", "url": "u", "role": "SWE", "site": "lever"}


def field(label, value, source="facts.x", proof=(), kind="text", options=()):
    return {"id": label, "label": label, "kind": kind, "required": True, "options": list(options), "value": value, "source": source, "ask": "", "proof": list(proof)}


STORY = field("What did you build?", "I built a garden robot. It replies in under 100 ms.", "written from your notes", [{"claim": "c", "quote": "q", "source": "s"}], "long_text")


class AI:
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def ask(self, step, system, user, schema):
        self.seen.append(user)
        return self.replies.pop(0)


@pytest.fixture
def store():
    store = Store(":memory:")
    for n, (company, status, value) in enumerate([("Old", "submitted", "Yes"), ("Draft", "needs_you", "Maybe")]):
        store.add({**JOB, "company": company, "key": f"lever:{n}", "title": f"Role {n}"})
        store.set(f"lever:{n}", status, packet={"fields": [field("Will you relocate?", value), field("Pay", "Open", "preferences.pay"), STORY]})
    return store


def test_a_changed_fact_is_asked_about(store):
    packet = {"fields": [field("Will you relocate? *", "No"), field("Pay", "$40", "preferences.pay")]}
    assert claims.check(AI(), store, "lever:9", packet) == 1
    assert "Old" in packet["fields"][0]["ask"] and not packet["fields"][1]["ask"]


def test_only_the_latest_answer_counts(store):
    store.add({**JOB, "company": "Newer", "key": "lever:5", "title": "Other thing"})
    store.set("lever:5", "submitted", packet={"fields": [field("Will you relocate?", "No")]})
    with store.db:
        store.db.execute("update jobs set updated='2999-01-01' where key='lever:5'")
    assert claims.check(AI(), store, "lever:9", {"fields": [field("Will you relocate?", "No")]}) == 0


def conflict(**changes):
    return {"conflicts": [{"answer": 0, "mine": "under 100 ms", "source": "your resume", "theirs": "11 ms", "why": "two speeds", **changes}]}


@pytest.mark.parametrize("reply,count", [(conflict(), 1), (conflict(mine="under 200 ms"), 0), (conflict(theirs="12 ms"), 0), (conflict(answer=7), 0), (conflict(source="nowhere"), 0)])
def test_conflicts_need_real_quotes_from_both_sides(store, monkeypatch, reply, count):
    monkeypatch.setattr(claims, "resume_text", lambda path: "Garden robot: 11 ms replies")
    packet = {"fields": [json.loads(json.dumps(STORY)), field("Resume", "/r.pdf", "r.pdf", kind="file")]}
    assert claims.check(AI(reply), store, "lever:9", packet) == count == len(packet["conflicts"])
    assert bool(packet["fields"][0]["ask"]) == bool(count)


def test_unsent_drafts_are_not_something_you_told_them(store):
    ai = AI({"conflicts": []})
    claims.check(ai, store, "lever:9", {"fields": [json.loads(json.dumps(STORY))]})
    assert "Old" in ai.seen[0] and "Draft" not in ai.seen[0]


def test_questions_about_things_you_never_said_are_dropped(store):
    card = {"question": "How?", "quote": "under 100 ms", "source": "your answers", "listen_for": "how it was measured"}
    kept = claims.questions(AI({"cards": [card, {**card, "quote": "a team of twelve"}]}), store.get("lever:0"), "resume text")
    assert kept == [card]
    store.cards("lever:0", kept)
    page = web.job_page(store.get("lever:0"), "t", store.cards("lever:0"))
    assert "Interview practice" in page and "how it was measured" in page


def test_the_resume_that_was_sent_is_kept(store, tmp_path):
    resume = tmp_path / "r.pdf"
    resume.write_bytes(b"first")
    fields = [field("Resume", str(resume), kind="file")]
    store.set("lever:0", "submitted", packet={"fields": fields})
    claims.keep_resume(tmp_path, "lever:0", fields)
    resume.write_bytes(b"edited later")
    assert claims.sent_resume(tmp_path, store.get("lever:0")).read_bytes() == b"first"


def test_a_missing_resume_file_does_not_stop_anything(tmp_path):
    claims.keep_resume(tmp_path, "lever:0", [field("Resume", "/not/there.pdf", kind="file")])
    claims.keep_resume(tmp_path, "lever:0", [{"label": "Resume", "value": "x"}])
