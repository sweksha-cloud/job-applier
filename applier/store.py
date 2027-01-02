"""Application history. One row per job, so nothing is ever applied to twice."""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from . import repeats

# Each entry is applied once, in order. Only add to the end, and only add tables and columns:
# after a rollback the older program has to work with the newer database.
MIGRATIONS = ["""
create table if not exists jobs (
  key text primary key, company text, title text, url text, role text, site text,
  status text not null, reason text default '', packet text default '{}',
  screenshot text default '', created text, updated text, submitted text);
create table if not exists events (at text, key text, what text, detail text);
create table if not exists saved_answers (question text primary key, answer text, at text);
create table if not exists ai_calls (at text, step text, model text, input_tokens int, output_tokens int, seconds real, ok int);
create table if not exists runs (id integer primary key, started text, ended text, outcome text, detail text);
create table if not exists flags (name text primary key, value text);
""", """
alter table runs add column version text default '';
create table steps (at text, key text, step text, seconds real, ok int);
create index steps_key on steps (key);
create index events_at on events (at);
""", """
alter table jobs add column term text default '';
alter table jobs add column approved int default 0;
""", """
create table practice (key text primary key, at text, cards text);
""", """
create table outside (url text primary key, company text, title text, role text, place text, term text, posted text, seen text, status text default '');
"""]
# found -> skipped | needs_you | ready -> practiced | submitting -> submitted | unsure
DONE = ("submitting", "submitted", "unsure", "applied_by_you", "dismissed")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def same_text(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class Store:
    def __init__(self, path):
        self.journal = None
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
            self.journal = path.parent / "sent.log"
        self.db = sqlite3.connect(path, timeout=20)
        self.db.row_factory = sqlite3.Row
        self.migrate()

    def migrate(self):
        if self.db.execute("pragma user_version").fetchone()[0] >= len(MIGRATIONS):
            return
        with self.db:
            self.db.execute("begin immediate")
            done = self.db.execute("pragma user_version").fetchone()[0]
            for number, script in enumerate(MIGRATIONS[done:], done + 1):
                for statement in filter(str.strip, script.split(";")):
                    self.db.execute(statement)
                self.db.execute(f"pragma user_version = {number}")

    def get(self, key):
        return self.db.execute("select * from jobs where key=?", (key,)).fetchone()

    def all(self, status=None):
        if status:
            return self.db.execute("select * from jobs where status=? order by updated desc", (status,)).fetchall()
        return self.db.execute("select * from jobs order by updated desc").fetchall()

    def add(self, job, again_after=180):
        """True if the job is new to you. See repeats.py for what counts as the same one."""
        job = {"term": "", **job}
        row = self.get(job["key"])
        if row and not row["term"] and job["term"] and row["status"] not in repeats.APPLIED:
            with self.db:
                self.db.execute("update jobs set term=? where key=?", (job["term"], job["key"]))
        me = (job["company"], job["url"])
        rows = [r for r in self.db.execute("select * from jobs") if r["key"].split("@")[0] == job["key"] or repeats.same_company(me, (r["company"], r["url"]))]
        verdict, why = repeats.check(job, rows, again_after)
        if verdict == "skip":
            return False
        key = job["key"]
        if row:
            # the same link, but a new chance: it gets its own entry and the old one stays as history
            key = f"{key}@{(job['term'] or now()[:10]).replace(' ', '-')}"
            if self.get(key):
                return False
        with self.db:
            self.db.execute("insert into jobs(key,company,title,url,role,site,status,reason,term,created,updated) values(?,?,?,?,?,?,?,?,?,?,?)",
                            (key, job["company"], job["title"], job["url"], job["role"], job["site"], "needs_you" if verdict else "found", why, job["term"], now(), now()))
        return True

    def similar(self, job, again_after=180, per_company=3, stated=None):
        """Why you should look before this one goes out, now that others may have been sent since it was found."""
        if job["approved"]:
            return ""
        mine = {**dict(job), "key": job["key"].split("@")[0]}
        rows = [r for r in self.all() if r["key"] != job["key"] and r["status"] in repeats.APPLIED]
        return repeats.check(mine, rows, again_after)[1] or repeats.too_many(job["company"], rows, per_company, again_after, stated, url=job["url"])

    def set_outside(self, rows):
        """Jobs on sites this can't fill out, for you to do by hand. Replaces the ones that have left the feed. Returns how many are new."""
        had = {r["url"]: r for r in self.db.execute("select * from outside")}
        mine = [dict(r) for r in self.all()]
        kept, new = {}, 0
        for row in rows:
            same = (repeats.company_name(row["company"]), repeats.role_words(row["title"]), row["term"])
            if same in kept or row["url"] in kept.values() or repeats.check({**row, "key": row["url"]}, mine, 180)[0] == "skip":
                continue
            kept[same] = row["url"]
            if row["url"] not in had:
                new += 1
                with self.db:
                    self.db.execute("insert into outside values(?,?,?,?,?,?,?,?,'')", (row["url"], row["company"], row["title"], row["role"], row["place"], row["term"], row["posted"], now()))
        with self.db:
            self.db.executemany("delete from outside where url=? and status=''", [(url,) for url in had if url not in kept.values()])
        return new

    def outside(self):
        return self.db.execute("select * from outside where status='' order by posted desc").fetchall()

    def close_outside(self, url, applied):
        """You applied there yourself, or don't want it. Applied ones count like any other, so they aren't applied to twice."""
        row = self.db.execute("select * from outside where url=? and status=''", (url,)).fetchone()
        if not row:
            return
        with self.db:
            self.db.execute("update outside set status=? where url=?", ("applied" if applied else "dismissed", url))
            if applied:
                key = "web:" + hashlib.sha256(url.encode()).hexdigest()[:16]
                self.db.execute("insert or ignore into jobs(key,company,title,url,role,site,status,term,created,updated,submitted) values(?,?,?,?,?,'web','applied_by_you',?,?,?,?)",
                                (key, row["company"], row["title"], url, row["role"], row["term"], now(), now(), now()))
                self.db.execute("insert into events values(?,?,?,?)", (now(), key, "applied_by_you", "you applied on their site"))

    def approve(self, key):
        """You want this one even though it looks like a repeat."""
        row = self.get(key)
        fields = json.loads(row["packet"] or "{}").get("fields", [])
        with self.db:
            self.db.execute("update jobs set approved=1 where key=?", (key,))
        self.set(key, "ready" if fields and not any(f["ask"] for f in fields) else "found", "you said to go ahead")

    def set(self, key, status, reason="", packet=None, screenshot=None):
        with self.db:
            self.db.execute("update jobs set status=?, reason=?, updated=? where key=?", (status, reason, now(), key))
            if packet is not None:
                self.db.execute("update jobs set packet=? where key=?", (json.dumps(packet), key))
            if screenshot is not None:
                self.db.execute("update jobs set screenshot=? where key=?", (str(screenshot), key))
            self.db.execute("insert into events values(?,?,?,?)", (now(), key, status, reason))

    def claim(self, key, daily_limit):
        """Mark a job as being submitted before the click. Returns False if it's already taken or the limit is hit.

        If the program dies after this, the job stays in "submitting" and is never retried on its own.
        It's also written to sent.log, so going back to an older database can't forget it.
        """
        job = self.get(key)
        if self.journal and self.sent().get(key):
            return False
        with self.db:
            self.db.execute("begin immediate")
            sent = self.sent_today()
            if sent >= daily_limit:
                return False
            changed = self.db.execute("update jobs set status='submitting', submitted=?, updated=? where key=? and status='ready'",
                                      (now(), now(), key)).rowcount
            if changed:
                self._note("sending", job)
            return changed == 1

    def sent_today(self):
        midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0).astimezone(timezone.utc)
        return self.db.execute("select count(*) from jobs where submitted >= ?", (midnight.isoformat(timespec="seconds"),)).fetchone()[0]

    def release(self, key):
        """Nothing was sent after all."""
        with self.db:
            self.db.execute("update jobs set submitted=null where key=?", (key,))
        self._note("not sent", self.get(key))

    def _note(self, what, job):
        if self.journal:
            with open(self.journal, "a") as file:
                file.write(json.dumps({"at": now(), "what": what, **{k: job[k] for k in ("key", "company", "title", "url", "role", "site")}}) + "\n")
                file.flush()
                os.fsync(file.fileno())

    def sent(self):
        """Everything sent.log says went out, or may have."""
        out = {}
        if self.journal and self.journal.exists():
            for line in self.journal.read_text().splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue   # the last line can be cut off if the power went out
                out[entry["key"]] = entry if entry["what"] == "sending" else None
        return {key: entry for key, entry in out.items() if entry}

    def remember_sent(self):
        """Puts back applications that sent.log knows about and this database doesn't. Returns how many."""
        fixed = 0
        for key, entry in self.sent().items():
            row = self.get(key)
            if row and row["status"] in DONE:
                continue
            with self.db:
                if not row:
                    self.db.execute("insert into jobs(key,company,title,url,role,site,status,created,updated) values(?,?,?,?,?,?,'found',?,?)",
                                    (key, entry["company"], entry["title"], entry["url"], entry["role"], entry["site"], entry["at"], now()))
                self.db.execute("update jobs set submitted=? where key=?", (entry["at"], key))
            self.set(key, "unsure", "sent.log says this was sent, but the database had forgotten it")
            fixed += 1
        return fixed

    @contextmanager
    def step(self, key, name):
        started, ok = time.monotonic(), False
        try:
            yield
            ok = True
        finally:
            with self.db:
                self.db.execute("insert into steps values(?,?,?,?,?)", (now(), key, name, round(time.monotonic() - started, 2), int(ok)))

    def steps(self, key):
        return self.db.execute("select * from steps where key=? order by rowid", (key,)).fetchall()

    def start_run(self, version=""):
        with self.db:
            return self.db.execute("insert into runs(started, version) values(?,?)", (now(), version)).lastrowid

    def end_run(self, run, outcome, detail=""):
        with self.db:
            self.db.execute("update runs set ended=?, outcome=?, detail=? where id=?", (now(), outcome, detail[:300], run))

    def runs(self, count=5):
        return self.db.execute("select * from runs order by id desc limit ?", (count,)).fetchall()

    def save_answer(self, question, answer):
        with self.db:
            self.db.execute("insert or replace into saved_answers values(?,?,?)", (same_text(question), answer, now()))

    def saved_answer(self, question):
        row = self.db.execute("select answer from saved_answers where question=?", (same_text(question),)).fetchone()
        return row["answer"] if row else None

    def cards(self, key, cards=None):
        """Interview questions for one application."""
        if cards is not None:
            with self.db:
                self.db.execute("insert or replace into practice values(?,?,?)", (key, now(), json.dumps(cards)))
        row = self.db.execute("select cards from practice where key=?", (key,)).fetchone()
        return json.loads(row["cards"]) if row else []

    def log_ai(self, step, model, tokens_in, tokens_out, seconds, ok):
        with self.db:
            self.db.execute("insert into ai_calls values(?,?,?,?,?,?,?)", (now(), step, model, tokens_in, tokens_out, seconds, int(ok)))

    def flag(self, name, value=None):
        if value is None:
            row = self.db.execute("select value from flags where name=?", (name,)).fetchone()
            return row["value"] if row else ""
        with self.db:
            self.db.execute("insert or replace into flags values(?,?)", (name, value))
