import json
from contextlib import contextmanager

import pytest

from applier import forms, jobs, pipeline, settings, summary, web
from applier.store import Store


class Fake(dict):
    def __init__(self, data, mode="auto", limit=2, cap=10):
        super().__init__(run={"mode": mode, "daily_limit": limit, "max_prepared_per_run": cap, "send_unread": [], "send_fits": ["good"]},
                         jobs={"again_after_days": 180, "ask_after_per_company": 3})
        self.data = data

    def profile(self):
        return {}


def packet(fit="good", ask="", label="Why us?", kind="long_text", options=()):
    return {"fit": {"fit": fit, "reason": "r"}, "fields": [{"id": "a", "label": label, "kind": kind, "required": True, "options": list(options), "value": "draft" if ask else "x",
                                                         "source": "", "ask": ask, "proof": []}]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Jobs named for what happens to them. Nothing real is opened."""
    store = Store(":memory:")

    @contextmanager
    def no_browser(show=False):
        yield None

    def prepare(job, *_):
        kind = job["company"].split()[0]
        if kind == "ask":
            return "needs_you", "1 question for you", packet(ask="read this")
        return ("skipped", "US citizens only", {}) if kind == "citizens" else ("ready", "", packet("maybe" if kind == "maybe" else "good"))

    def finish(job, pack, page, config, store, hold=False, person=False):
        kind = job["company"].split()[0]
        if hold:
            store.set(job["key"], "practiced", "filled in but not sent")
            return "practiced"
        if kind == "code" and not person:
            store.set(job["key"], "needs_you", forms.CODE)
            return "needs_you"
        assert store.claim(job["key"], 1000 if person else config["run"]["daily_limit"])
        status = "unsure" if kind == "unclear" else "submitted"
        store.set(job["key"], status)
        return status
    monkeypatch.setattr(forms, "browser_page", no_browser)
    monkeypatch.setattr(pipeline, "prepare", prepare)
    monkeypatch.setattr(pipeline, "finish", finish)

    def go(*companies, **options):
        rows = [{"key": f"lever:{n}", "company": c, "title": "Intern", "url": "", "role": "SWE", "site": "lever"} for n, c in enumerate(companies)]
        monkeypatch.setattr(jobs, "find", lambda rules, others=None: (rows, {}))
        # the newest is looked at first, so make the order the one given
        store.start_run()
        monkeypatch.setattr(Store, "all", lambda self, status=None, real=Store.all: sorted(real(self, status), key=lambda r: int(r["key"].split(":")[1])))
        pipeline.run(Fake(tmp_path, **options), store, None, None, say=lambda *_: None)
        return {r["company"]: r["status"] for r in store.all()}
    return store, go, tmp_path


def test_blocked_jobs_are_kept_and_dont_use_up_a_place(world):
    store, go, _ = world
    got = go("code A", "ask B", "maybe C", "citizens D", "good E", "good F", "good G")
    assert got == {"code A": "needs_you", "ask B": "needs_you", "maybe C": "practiced", "citizens D": "skipped", "good E": "submitted", "good F": "submitted", "good G": "found"}
    assert json.loads(store.get("lever:0")["packet"])["fields"]


def test_an_unclear_send_counts_toward_the_limit(world):
    _, go, _ = world
    assert list(go("unclear A", "good B", "good C").values()) == ["unsure", "submitted", "found"]


def test_practice_mode_sends_nothing(world):
    store, _, tmp = world
    with pytest.raises(SystemExit):
        pipeline.finish_with_you(Fake(tmp, mode="practice"), store)


def test_codes_and_approved_drafts_go_out_with_you_there(world):
    store, go, tmp = world
    go("code A", "ask B", "maybe C", "ask D")
    page = web.waiting_page(Fake(tmp), store, "t")
    assert "draft" in page and "Save and send now" in page and "emailed you a code" in page
    web.save_all(store, {"lever:0|do": ["queue"], "lever:1|do": ["queue"], "lever:1|f0": ["my words"], "lever:2|do": ["queue"], "lever:3|do": ["later"], "lever:3|f0": ["draft"]})
    pipeline.finish_with_you(Fake(tmp), store, say=lambda *_: None)
    assert [r["status"] for r in store.all()] == ["submitted", "submitted", "submitted", "needs_you"]
    assert json.loads(store.get("lever:1")["packet"])["fields"][0]["value"] == "my words"


def test_other_reasons_to_stop_are_never_sent_by_finish(world):
    store, _, tmp = world
    store.add({"key": "lever:1", "company": "Acme", "title": "Intern", "url": "", "role": "SWE", "site": "lever"})
    store.set("lever:1", "needs_you", "these didn't fill in correctly: Email", packet())
    assert not pipeline.can_finish(store.get("lever:1"), Fake(tmp))


def test_summary_says_what_went_out_and_why_not(world):
    store, go, _ = world
    go("good A", "ask B", "maybe C", "citizens D", "unclear E")
    found = summary.build(store)
    said = summary.text(found)
    for part in ("Sent: 1 (1 SWE)", "good A: Intern [SWE]", "Why us?", "maybe match", "US citizens only", "May or may not have been sent: 1", "Sent in total: 1"):
        assert part in said, said
    assert summary.short(found) == "Sent 1, 2 waiting for you, 1 to check"
    assert "good A" in web.summary_page(store) and "US citizens only" in web.summary_page(store, 7)


def test_your_own_settings_win(tmp_path):
    shared = {part: dict.fromkeys(keys, 5) for part, keys in settings.NEEDED.items()}
    shared["run"]["mode"] = "practice"
    (tmp_path / "settings.toml").write_text("".join(f"[{part}]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in keys.items()) for part, keys in shared.items()))
    assert settings.Settings(tmp_path)["run"]["mode"] == "practice"
    (tmp_path / "private").mkdir()
    (tmp_path / "private/settings.toml").write_text('[run]\nmode = "auto"\n')
    mine = settings.Settings(tmp_path)
    assert mine["run"]["mode"] == "auto" and mine["run"]["daily_limit"] == 5


# ---------- a real browser on a local page ----------

@pytest.mark.parametrize("typed,then,expected", [
    ("12345678", "document.body.innerHTML = '<h1>Thank you for applying!</h1>'", "submitted"), ("12345678", "", "unsure"), ("", "", None)])
def test_waiting_for_an_emailed_code(typed, then, expected):
    with forms.browser_page() as page:
        page.set_content("<input data-applier=a value=x><input id=code>")
        page.evaluate("([t, s]) => setTimeout(() => { document.getElementById('code').value = t; setTimeout(() => eval(s), 1500); }, 300)", [typed, then])
        if expected is None:
            with pytest.raises(forms.NeedsPerson):
                forms.wait_for_person(page, minutes=0.05)
        else:
            assert forms.wait_for_person(page, minutes=0.1)[0] == expected
