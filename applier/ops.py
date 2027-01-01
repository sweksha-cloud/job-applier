"""Keeps an unattended run honest: one at a time, every run recorded, and a warning when something is wrong."""
import fcntl
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import summary

# What I expect of it over four weeks. The part that may go wrong is the error budget.
DAYS = 28
RUNS_PROMISE = 0.90      # days with a good run. A laptop is sometimes closed.
JOBS_PROMISE = 0.95      # jobs handled without an error or an unclear send
ENOUGH = 10              # with fewer jobs than this, one bad one would look like a disaster


def notify(text):
    """A Mac notification. The text is passed as an argument, so it can't run as a script."""
    if sys.platform == "darwin" and not os.environ.get("APPLIER_QUIET"):
        subprocess.run(["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Job applier"', "-e", "end run", text],
                       capture_output=True, timeout=10)


def stay_awake():
    """Keeps the Mac from dozing off mid-run. Closing the lid still puts it to sleep."""
    if sys.platform == "darwin":
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def show_summary(folder, port=8787):
    """Opens the summary after the daily run. The page closes itself after 12 hours."""
    if sys.platform != "darwin" or os.environ.get("APPLIER_QUIET"):
        return
    with open(folder / "web.log", "w") as log:
        # its own session, or the scheduler would stop it together with the run
        subprocess.Popen([sys.executable, "-m", "applier.cli", "web", "--hours", "12"], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(20):
        time.sleep(0.5)
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            subprocess.run(["open", f"http://127.0.0.1:{port}/summary"], capture_output=True, timeout=10)
            return
        except OSError:
            continue


def due(store, hour, now=None):
    """Whether today's scheduled run should start. Says yes once a day, so a failed run isn't repeated."""
    now = now or datetime.now()
    today = now.date().isoformat()
    if now.hour < hour or store.flag("daily_run") == today:
        return False
    store.flag("daily_run", today)
    return True


def wait_for_internet(url, tries=24, pause=5):
    """A laptop that was just opened needs a moment to get online."""
    for _ in range(tries):
        try:
            socket.create_connection((urlsplit(url).hostname, 443), timeout=5).close()
            return
        except OSError:
            time.sleep(pause)
    raise RuntimeError("there was no internet")


def wait_for_run(folder, settle=30, tries=120, pause=30):
    """After a late start, the run and the check begin together. Lets the run finish, for up to an hour."""
    time.sleep(settle)
    for _ in range(tries):
        with open(folder / "run.lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                pass
        time.sleep(pause)


@contextmanager
def only_one(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "run.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another run is still going.")
        yield


@contextmanager
def recorded(store, folder, alert=notify):
    """Wraps a run. A second run at the same time is refused, and a failed one is recorded and shown."""
    with only_one(folder):
        run, result = store.start_run(os.environ.get("APPLIER_VERSION", "")), {}
        try:
            yield result
        except BaseException as error:
            store.end_run(run, "failed", f"{type(error).__name__}: {error}")
            alert(f"The run failed: {error}"[:150])
            raise
        store.end_run(run, "ok", ", ".join(f"{n} {status}" for status, n in result.items()) or "nothing to do")
        if said := summary.short(summary.build(store)):
            alert(said)


def promises(store):
    """Both promises with what was kept and how much budget is left (below zero is overspent)."""
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=DAYS)).isoformat(timespec="seconds")
    out = {}
    first = store.db.execute("select min(started) from runs").fetchone()[0]
    if first:
        local = "date(ended, 'localtime')"
        days = min(DAYS, (datetime.now().date() - datetime.fromisoformat(first).astimezone().date()).days + 1)
        good = store.db.execute(f"select count(distinct {local}) from runs where outcome='ok' and {local} > date('now', 'localtime', ?)", (f"-{days} days",)).fetchone()[0]   # noqa: S608 (fixed text)
        out["days with a good run"] = (good, days, RUNS_PROMISE)
    since = max(since, store.flag("trusted_since"))
    total, bad = store.db.execute("""select count(distinct key), count(distinct case when what in ('error', 'unsure') then key end) from events
        where at > ? and what in ('ready', 'needs_you', 'practiced', 'submitted', 'skipped', 'error', 'unsure')""", (since,)).fetchone()
    if total:
        out["jobs handled cleanly"] = (total - bad, total, JOBS_PROMISE)
    return {name: {"good": good, "of": of, "promise": promise, "left": round(1 - (of - good) / of / (1 - promise), 2)} for name, (good, of, promise) in out.items()}


def sending_held(store):
    """Why nothing should be sent right now, or an empty string. Preparing still goes on."""
    jobs = promises(store).get("jobs handled cleanly")
    if jobs and jobs["of"] >= ENOUGH and jobs["left"] < 0:
        return f"{jobs['of'] - jobs['good']} of the last {jobs['of']} jobs went wrong. Look at them first, then run `applier resume`."
    return ""


def problems(store, hours=36):
    """What's wrong right now, in plain words. Empty means healthy."""
    out, runs = [], store.runs(1)
    if not runs:
        return ["it has never run"]
    last = runs[0]
    if last["outcome"] == "failed":
        out.append(f"the last run failed: {last['detail']}")
    elif not last["outcome"]:
        out.append(f"the last run never finished (started {last['started']})")
    good = store.db.execute("select max(ended) from runs where outcome='ok'").fetchone()[0]
    if not good or datetime.fromisoformat(good) < datetime.now(timezone.utc) - timedelta(hours=hours):
        out.append(f"no good run in the last {hours} hours")
    stuck = len(store.all("submitting")) + len(store.all("unsure"))
    if stuck:
        out.append(f"{stuck} may or may not have been sent, so check them on the site")
    if held := sending_held(store):
        out.append(f"sending is on hold: {held}")
    recent = store.db.execute("select count(*), sum(1-ok) from (select ok from ai_calls order by rowid desc limit 20)").fetchone()
    if recent[0] >= 10 and recent[1] > recent[0] / 4:
        out.append(f"{recent[1]} of the last {recent[0]} AI calls failed")
    return out
