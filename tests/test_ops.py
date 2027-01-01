import sqlite3
from datetime import datetime

import pytest

from applier import backup, jobs, ops, pipeline, settings, web
from applier.store import MIGRATIONS, Store


def make(status="found"):
    store = Store(":memory:")
    store.add({"key": "lever:1", "company": "Acme", "title": "Intern", "url": "", "role": "SWE", "site": "lever"})
    store.set("lever:1", status)
    return store


def test_a_bug_is_an_error_not_a_skipped_job():
    store = make()
    assert pipeline.guarded(store, "lever:1", lambda: {}["missing"]) == "error"

    def closed():
        raise jobs.Closed("the posting is closed")
    assert pipeline.guarded(store, "lever:1", closed) == "skipped"


def test_three_failures_in_a_row_stop_the_run():
    breaker = pipeline.Breaker()
    for status in ("error", "error", "ready", "ai_failed", "error"):
        breaker.saw(status)
    with pytest.raises(pipeline.Stopped):
        breaker.saw("error")


def test_runs_are_recorded_and_failures_are_shown(tmp_path):
    store, shown = make(), []
    assert ops.problems(store) == ["it has never run"]
    with ops.recorded(store, tmp_path, shown.append):
        store.set("lever:1", "needs_you", "2 questions for you")
    assert ops.problems(store) == [] and shown[0] == "1 waiting for you"
    with pytest.raises(ValueError), ops.recorded(store, tmp_path, shown.append):
        raise ValueError("boom")
    assert "boom" in ops.problems(store)[0] and "boom" in shown[1]


def test_only_one_run_at_a_time(tmp_path):
    store = make()
    with ops.recorded(store, tmp_path, print), pytest.raises(SystemExit), ops.recorded(store, tmp_path, print):
        pass


def test_unclear_submissions_and_old_runs_need_attention(tmp_path):
    store = make("unsure")
    with ops.recorded(store, tmp_path, print):
        pass
    store.db.execute("update runs set ended='2020-01-01T00:00:00+00:00'")
    assert len(ops.problems(store)) == 2


def test_missing_settings_are_named(tmp_path):
    (tmp_path / "settings.toml").write_text('[run]\nmode = "practice"\n')
    with pytest.raises(SystemExit, match="run.daily_limit"):
        settings.Settings(tmp_path)


# ---------- history, backups and promises ----------

def on_disk(tmp_path):
    store = Store(tmp_path / "applier.db")
    store.add({"key": "lever:1", "company": "Acme", "title": "Intern", "url": "u", "role": "SWE", "site": "lever"})
    store.set("lever:1", "ready")
    return store


def test_restoring_an_old_backup_never_sends_again(tmp_path):
    store = on_disk(tmp_path)
    backup.make(tmp_path)
    assert store.claim("lever:1", 5)
    store.set("lever:1", "submitted")
    store.db.close()
    _, found, fixed = backup.restore(tmp_path)
    again = Store(tmp_path / "applier.db")
    assert found["jobs"] == 1 and fixed == 1 and again.get("lever:1")["status"] == "unsure" and not again.claim("lever:1", 5)


def test_a_job_missing_from_the_backup_comes_back(tmp_path):
    Store(tmp_path / "applier.db").db.close()
    backup.make(tmp_path)
    store = on_disk(tmp_path)
    assert store.claim("lever:1", 5)
    store.db.close()
    backup.restore(tmp_path)
    again = Store(tmp_path / "applier.db")
    assert again.get("lever:1")["status"] == "unsure"
    assert not again.add({"key": "lever:2", "company": "ACME", "title": "intern", "url": "", "role": "SWE", "site": "lever"})


def test_a_claim_that_sent_nothing_can_be_tried_again(tmp_path):
    store = on_disk(tmp_path)
    assert store.claim("lever:1", 5)
    store.release("lever:1")
    store.set("lever:1", "ready")
    assert store.remember_sent() == 0 and store.claim("lever:1", 5)


def test_damaged_backups_are_skipped(tmp_path):
    on_disk(tmp_path).db.close()
    good, bad = backup.make(tmp_path), backup.make(tmp_path)
    bad.write_bytes(b"not a database" * 500)
    assert backup.newest(tmp_path) == good
    (tmp_path / "applier.db").write_bytes(b"broken" * 1000)
    with pytest.raises(sqlite3.DatabaseError):
        backup.make(tmp_path)
    backup.restore(tmp_path)
    assert Store(tmp_path / "applier.db").get("lever:1")["status"] == "ready"


def test_an_old_database_is_upgraded_in_place(tmp_path):
    path = tmp_path / "applier.db"
    old = sqlite3.connect(path)
    old.executescript(MIGRATIONS[0])
    old.execute("insert into runs(started, outcome) values('2026-12-01T00:00:00+00:00', 'ok')")
    old.commit(), old.close()
    store = Store(path)
    assert store.runs()[0]["version"] == "" and store.db.execute("pragma user_version").fetchone()[0] == len(MIGRATIONS)
    Store(path)


def test_sending_stops_when_too_much_goes_wrong_until_you_resume():
    store = Store(":memory:")
    for i in range(12):
        store.add({"key": f"lever:{i}", "company": f"C{i}", "title": "Intern", "url": "", "role": "SWE", "site": "lever"})
        store.set(f"lever:{i}", "error" if i < 2 else "ready")
    assert "2 of the last 12" in ops.sending_held(store) and ops.promises(store)["jobs handled cleanly"]["left"] < 0
    store.flag("trusted_since", "9999")
    assert ops.sending_held(store) == ""


def test_one_early_failure_doesnt_stop_sending():
    assert ops.sending_held(make("error")) == ""


def test_steps_are_timed_even_when_they_fail():
    store = make()
    with pytest.raises(ValueError), store.step("lever:1", "send"):
        raise ValueError
    assert store.steps("lever:1")[0]["ok"] == 0 and "send" in web.reliability_page(store)


def test_the_daily_run_catches_up_once(tmp_path):
    store = Store(tmp_path / "a.db")
    day = datetime(2027, 1, 4)
    assert not ops.due(store, 10, day.replace(hour=8))
    assert ops.due(store, 10, day.replace(hour=15)) and not ops.due(store, 10, day.replace(hour=16))
    assert ops.due(store, 10, day.replace(day=5, hour=10))


def test_no_internet_ends_the_run_with_a_reason():
    with pytest.raises(RuntimeError, match="no internet"):
        ops.wait_for_internet("https://nothing.invalid/feed", tries=2, pause=0)
