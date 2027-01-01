"""Copies of the application history, each one opened and checked before it counts."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .store import Store

KEEP = 14
TABLES = ("jobs", "events", "saved_answers", "runs")


def counts(path):
    """Row counts of a healthy database. Raises if it's damaged."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if (state := db.execute("pragma integrity_check").fetchone()[0]) != "ok":
            raise sqlite3.DatabaseError(state)
        return {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in TABLES}   # noqa: S608 (fixed names)
    finally:
        db.close()


def make(data):
    source, folder = data / "applier.db", data / "backups"
    if not source.exists():
        return None
    folder.mkdir(exist_ok=True)
    target = folder / f"applier-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}.db"
    part = target.with_suffix(".part")
    part.unlink(missing_ok=True)
    before, after = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=20), sqlite3.connect(part)
    try:
        before.backup(after)
        # one plain file, with nothing beside it to forget
        after.execute("pragma journal_mode=delete")
    finally:
        after.close(), before.close()
    counts(part)
    part.rename(target)
    for old in sorted(folder.glob("applier-*.db"))[:-KEEP]:
        old.unlink()
    return target


def newest(data):
    """The newest copy that's still readable."""
    for path in sorted((data / "backups").glob("applier-*.db"), reverse=True):
        try:
            counts(path)
            return path
        except sqlite3.DatabaseError:
            continue
    return None


def restore(data, chosen=None):
    """Swaps in a backup. The current database is kept next to it, and sent.log fills in what the backup missed."""
    chosen = Path(chosen) if chosen else newest(data)
    if not chosen:
        raise SystemExit("There's no backup to restore.")
    found, live = counts(chosen), data / "applier.db"
    aside = data / f"applier-replaced-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.db"
    part = data / "applier.part"
    part.write_bytes(chosen.read_bytes())
    for end in ("-wal", "-shm", "-journal"):
        old = Path(f"{live}{end}")
        if old.exists():
            old.rename(f"{aside}{end}")
    if live.exists():
        live.rename(aside)
    part.rename(live)
    return chosen, found, Store(live).remember_sent()
