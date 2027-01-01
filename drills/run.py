"""Breaks the applier on purpose, against a fake job site on this computer.

python drills/run.py            everything, about two minutes
python drills/run.py crash      one group: crash, twins, restore, ai, release
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ["APPLIER_QUIET"] = "1"   # the damage here is fake, so no alerts on the Mac
ROOT = HERE.parent
PAGE = (ROOT / "tests/forms/greenhouse.html").read_text().replace("window.sent++;", "fetch('/apply', {method: 'POST', body: 'x'});")
assert "/apply" in PAGE


class World:
    """Its own folder, its own fake site, and a count of what the site received."""

    def __enter__(self):
        self.home = Path(tempfile.mkdtemp())
        for name in ("private", "data"):
            (self.home / name).mkdir()
        (self.home / "resume.pdf").write_bytes(b"%PDF-1.4")
        text = (ROOT / "settings.toml").read_text()
        assert 'mode = "practice"' in text
        (self.home / "settings.toml").write_text(text.replace('mode = "practice"', 'mode = "auto"'))
        shutil.copy(ROOT / "profile.example.toml", self.home / "private/profile.toml")
        world, self.received = self, 0

        class Site(BaseHTTPRequestHandler):
            def reply(self, body):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.reply(PAGE.encode())

            def do_POST(self):
                world.received += 1
                target = world.home / "data/kill"
                if target.exists():
                    os.kill(int(target.read_text()), signal.SIGKILL)
                    target.unlink()
                self.reply(b"ok")

            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        shutil.rmtree(self.home)

    def start(self, moment="normal"):
        return subprocess.Popen([sys.executable, HERE / "one_run.py", self.home, self.url, moment], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def run(self, moment="normal"):
        process = self.start(moment)
        said = process.communicate(timeout=120)[0]
        return process.returncode, said

    def seed(self):
        code, said = self.run("seed")
        assert code == 0, said

    def cli(self, *words):
        return subprocess.run([sys.executable, "-m", "applier.cli", *words], cwd=ROOT, env={**os.environ, "APPLIER_HOME": str(self.home)}, capture_output=True, text=True)

    def status(self):
        import sqlite3
        db = sqlite3.connect(self.home / "data/applier.db")
        try:
            return db.execute("select status from jobs where key='greenhouse:1'").fetchone()[0]
        finally:
            db.close()


def crash_at(moment, received, status):
    def drill():
        with World() as w:
            w.seed()
            code, said = w.run(moment)
            assert code == -signal.SIGKILL, f"it didn't die: {said[-300:]}"
            code, said = w.run()
            assert code == 0, said[-300:]
            assert (w.received, w.status()) == (received, status), f"sent {w.received} times, {w.status()}"
            if status == "submitting":
                assert "may or may not have been sent" in w.cli("health").stdout
            return f"sent {w.received} times, then marked {status}"
    return drill


def twins():
    with World() as w:
        w.seed()
        both = [w.start(), w.start()]
        said = [p.communicate(timeout=120)[0] for p in both]
        assert w.received == 1 and any("still going" in s for s in said), said
        return "one was refused, sent once"


def restore():
    with World() as w:
        w.seed()
        assert w.cli("backup").returncode == 0
        w.run()
        assert w.received == 1 and w.status() == "submitted"
        (w.home / "data/applier.db").write_bytes(b"damaged" * 5000)
        broken = w.cli("status")
        assert broken.returncode == 1 and "applier restore" in broken.stderr, broken.stderr
        fixed = w.cli("restore")
        assert fixed.returncode == 0, fixed.stderr
        w.run()
        assert w.received == 1 and w.status() == "unsure", (w.received, w.status())
        return "damage noticed, backup restored, the job it had forgotten wasn't sent again"


def ai():
    with World() as w:
        _, said = w.run("AI down")
        assert "stopped: three in a row" in said, said[-300:]
        assert said.count("prepared") == 3 and w.cli("health").returncode == 1
        return "stopped after 3 of 5 jobs and kept them for the next run"


def release():
    with World() as w:
        copy, base = w.home / "code", w.home / "releases"
        copy.mkdir()
        for name in ("applier", "tests", "deploy"):
            shutil.copytree(ROOT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("pyproject.toml", "requirements.txt"):
            shutil.copy(ROOT / name, copy)
        env = {**os.environ, "APPLIER_HOME": str(w.home), "APPLIER_RELEASES": str(base), "TEST_PYTHON": sys.executable}

        def ship(*words):
            return subprocess.run([copy / "deploy/release.sh", *words], env=env, capture_output=True, text=True)

        def live():
            return os.readlink(base / "current")
        done = ship()
        assert done.returncode == 0, done.stdout + done.stderr
        first = live()
        with open(copy / "applier/ops.py", "a") as file:
            file.write("\n# second version\n")
        assert ship().returncode == 0 and live() != first
        second = live()
        # a bug the tests catch
        store = copy / "applier/store.py"
        good = store.read_text()
        store.write_text(good.replace("if sent >= daily_limit:", "if False:"))
        assert good != store.read_text()
        bad = ship()
        assert bad.returncode == 1 and "tests failed" in bad.stdout and live() == second, bad.stdout
        store.write_text(good)
        # a bug they can't catch: it needs a setting your file doesn't have
        settings = copy / "applier/settings.py"
        settings.write_text(settings.read_text().replace('"run": ["mode",', '"run": ["new_thing", "mode",'))
        bad = ship()
        assert bad.returncode == 1 and "can't start with your files" in bad.stdout and live() == second, bad.stdout + bad.stderr
        assert ship("rollback").returncode == 0 and live() == first
        return "two bad versions refused, rollback worked"


DRILLS = {
    "crash before the claim": crash_at("before the claim", 1, "submitted"),
    "crash after the claim": crash_at("after the claim", 0, "submitting"),
    "crash when the site gets it": crash_at("when the site gets it", 1, "submitting"),
    "crash after the reply": crash_at("after the reply", 1, "submitting"),
    "twins": twins, "restore": restore, "ai": ai, "release": release,
}


def attempt(name):
    started = time.time()
    try:
        ok, said = True, DRILLS[name]()
    except Exception as error:
        ok, said = False, f"{type(error).__name__}: {error}"
    print(f"{'ok    ' if ok else 'FAILED'} {name} ({time.time() - started:.0f}s): {said}", flush=True)
    return {"passed": ok, "result": said}


if __name__ == "__main__":
    chosen = [n for n in DRILLS if not sys.argv[1:] or n.split()[0] in sys.argv[1:]]
    with ThreadPoolExecutor(3) as pool:
        results = dict(zip(chosen, pool.map(attempt, chosen), strict=True))
    if len(chosen) == len(DRILLS) and all(r["passed"] for r in results.values()):
        (HERE / "latest.json").write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "drills": results}, indent=1) + "\n")
    sys.exit(not all(r["passed"] for r in results.values()))
