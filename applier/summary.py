"""What the last run did: what went out, what didn't, and why."""
import json
from collections import Counter
from datetime import datetime, timedelta, timezone

GROUPS = {"sent": "Sent", "waiting": "Needs you", "maybe": "Filled in, waiting for your yes", "check": "May or may not have been sent", "later": "Will be tried again", "skipped": "Skipped"}
PLACE = {"submitted": "sent", "applied_by_you": "sent", "needs_you": "waiting", "practiced": "maybe", "ready": "later", "unsure": "check", "submitting": "check",
         "error": "check", "skipped": "skipped"}


def why(row):
    packet = json.loads(row["packet"] or "{}")
    asks = [f["label"] for f in packet.get("fields", []) if f.get("ask")]
    if row["status"] == "needs_you" and asks:
        return "; ".join(label if len(label) < 90 else label[:87] + "..." for label in asks)
    if row["status"] == "practiced":
        fit = packet.get("fit", {})
        return f"{fit['fit']} match: {fit.get('reason', '')}" if fit.get("fit") else row["reason"]
    if row["status"] == "error":
        return f"something broke: {row['reason']}"
    return row["reason"] if row["status"] != "submitted" else ""


def by_hand(store, near=(), since=""):
    """Jobs on other sites: new ones first, then the places you'd rather be, then the newest."""
    def order(row):
        place = row["place"].lower()
        return row["seen"] < since, next((n for n, want in enumerate(near) if want.lower() in place), len(near))
    return sorted(store.outside(), key=order)   # already newest first


def build(store, days=None, near=()):
    """Everything touched since the last run began, or in the last few days."""
    run = (store.runs(1) or [None])[0]
    if days:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    else:
        since = run["started"] if run else "9999"
    touched = {r["key"] for r in store.db.execute("select distinct key from events where at >= ?", (since,))}
    groups = {name: [] for name in GROUPS}
    for row in store.all():
        place = "later" if row["status"] == "found" and row["reason"] else PLACE.get(row["status"])
        if row["key"] in touched and place:
            groups[place].append({"key": row["key"], "company": row["company"], "title": row["title"], "role": row["role"], "why": why(row)})
    hand = by_hand(store, near, since)
    sent = [r for r in store.all() if r["status"] in ("submitted", "applied_by_you")]
    week = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
    return {"run": run, "days": days, "groups": groups, "roles": Counter(r["role"] for r in groups["sent"]), "search": store.flag("last_search"),
            "hand": hand, "hand_new": sum(r["seen"] >= since for r in hand),
            "total": len(sent), "week": sum((r["submitted"] or r["updated"]) >= week for r in sent), "untouched": len([r for r in store.all("found") if not r["reason"]])}


def heading(found):
    if found["days"]:
        return f"Last {found['days']} day{'s' if found['days'] > 1 else ''}"
    if not found["run"]:
        return "It hasn't run yet"
    start = datetime.fromisoformat(found["run"]["started"]).astimezone()
    return f"Run on {start:%A, %B} {start.day} at {start:%-I:%M %p}" + ("" if found["run"]["outcome"] != "failed" else f" (stopped early: {found['run']['detail']})")


def short(found):
    """One line for a notification, or an empty string when nothing happened."""
    count = {name: len(rows) for name, rows in found["groups"].items()}
    parts = [f"Sent {count['sent']}"] if count["sent"] else []
    waiting = count["waiting"] + count["maybe"]
    parts += [f"{waiting} waiting for you"] if waiting else []
    parts += [f"{count['check']} to check"] if count["check"] else []
    return ", ".join(parts)


def text(found):
    lines = [heading(found)]
    for name, title in GROUPS.items():
        rows = found["groups"][name]
        if not rows and name != "sent":
            continue
        roles = ", ".join(f"{n} {role}" for role, n in found["roles"].most_common()) if name == "sent" else ""
        lines += ["", f"{title}: {len(rows)}" + (f" ({roles})" if roles else "")]
        lines += [f"  {r['company']}: {r['title']} [{r['role']}]" + (f"\n      {r['why']}" if r["why"] else "") for r in rows]
    if found["hand"]:
        lines += ["", f"On sites this can't fill out: {len(found['hand'])} ({found['hand_new']} new). The top ones:"]
        lines += [f"  {r['company']}: {r['title']} [{r['role']}] {r['place']}\n      {r['url']}" for r in found["hand"][:10]]
    lines += ["", f"Sent in the last 7 days: {found['week']}. Sent in total: {found['total']}. Still to look at: {found['untouched']}."]
    return "\n".join(lines + ([found["search"]] if found["search"] else []))
