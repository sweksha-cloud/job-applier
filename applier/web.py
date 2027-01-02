"""A small page for reviewing applications. Only reachable from this computer."""
import html
import json
import re
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import summary
from .answers import pick
from .ops import problems, promises
from .pipeline import can_finish
from .store import Store

NAMES = {"needs_you": "Needs you", "ready": "Ready", "practiced": "Practiced", "submitted": "Sent", "unsure": "Check these",
         "submitting": "Stopped mid-send", "error": "Errors", "found": "Waiting", "applied_by_you": "You applied", "skipped": "Skipped", "dismissed": "Dismissed"}
STYLE = """:root{color-scheme:light dark;--line:color-mix(in srgb,CanvasText 16%,Canvas);--dim:color-mix(in srgb,CanvasText 62%,Canvas);--go:#2c6e63}
@media(prefers-color-scheme:dark){:root{--go:#7cc4b6}}
body{font:16px/1.5 system-ui;max-width:860px;margin:0 auto;padding:24px 18px 80px}h1{font-size:24px;margin:0}h2{font-size:17px;margin:30px 0 6px}
a{color:var(--go)}.dim{color:var(--dim);font-size:14px}.job,.q{border-top:1px solid var(--line);padding:12px 0}.top{display:flex;gap:16px;align-items:center;flex-wrap:wrap;justify-content:space-between}
button{font:inherit;padding:7px 14px;border:1px solid var(--line);border-radius:7px;background:transparent;color:inherit;cursor:pointer}button.main{background:var(--go);color:Canvas;border-color:var(--go)}
textarea,select,input[type=text]{font:inherit;width:100%;box-sizing:border-box;padding:8px;border:1px solid var(--line);border-radius:7px;background:Canvas;color:inherit}textarea{min-height:130px}
.ask{font-weight:600}.row{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}blockquote{margin:6px 0;padding-left:12px;border-left:2px solid var(--line)}img{max-width:100%;border:1px solid var(--line)}"""
e = html.escape


def list_page(store, token):
    parts = [f"<div class=top><h1>Applications</h1><form method=post action=/pause><input type=hidden name=token value={token}>"
             f"<button>{'Resume' if store.flag('paused') == 'yes' else 'Pause everything'}</button></form></div>"]
    parts.append("<p><a href='/waiting'>Waiting for you</a> · <a href='/outside'>Apply yourself</a> · <a href='/summary'>Last run</a> · <a href='/reliability'>Reliability</a></p>")
    rows = store.all()
    if not rows:
        parts.append("<p>Nothing yet. Run <code>applier run</code> to look for jobs.</p>")
    for status, name in NAMES.items():
        group = [r for r in rows if r["status"] == status]
        if group:
            parts.append(f"<h2>{name} ({len(group)})</h2>")
            parts += [f"<div class=job><a href='/job?key={quote(r['key'])}'>{e(r['company'])}: {e(r['title'])}</a><div class=dim>{e(r['reason'] or '')}</div></div>" for r in group]
    return "".join(parts)


def hand_rows(rows, token):
    """Jobs to do by hand, each with its link and two buttons."""
    return "".join(f"<div class=job><a href='{e(r['url'])}' target=_blank rel=noreferrer>{e(r['company'])}: {e(r['title'])}</a> <span class=dim>{e(r['role'])}</span><div class=dim>{e(r['place'])}</div>"
                   f"<form method=post action=/outside class=row><input type=hidden name=token value={token}><input type=hidden name=url value='{e(r['url'])}'>"
                   "<button name=do value=applied>I applied</button><button name=do value=no>Not for me</button></form></div>" for r in rows)


def outside_page(store, token, near=()):
    rows = summary.by_hand(store, near)
    top = "<p><a href='/'>All applications</a> · <a href='/summary'>Last run</a></p>"
    return top + f"<h1>Apply yourself ({len(rows)})</h1><p>These fit your rules, but they're on sites this can't fill out.</p>" + hand_rows(rows, token)


def summary_page(store, days=None, token="", near=()):
    found = summary.build(store, days, near)
    parts = [f"<p><a href='/'>All applications</a> · <a href='/waiting'>Waiting for you</a> · <a href='/summary{'' if days else '?days=7'}'>{'Last run' if days else 'Last 7 days'}</a></p>"
             f"<h1>{e(summary.heading(found))}</h1><p>{found['week']} sent in the last 7 days, {found['total']} in total. {found['untouched']} still to look at.</p>"]
    for name, title in summary.GROUPS.items():
        rows = found["groups"][name]
        if not rows and name != "sent":
            continue
        roles = ", ".join(f"{n} {role}" for role, n in found["roles"].most_common()) if name == "sent" else ""
        parts.append(f"<h2>{title} ({len(rows)})</h2>" + (f"<p class=dim>{e(roles)}</p>" if roles else ""))
        parts += [f"<div class=job><a href='/job?key={quote(r['key'])}'>{e(r['company'])}: {e(r['title'])}</a> <span class=dim>{e(r['role'])}</span><div class=dim>{e(r['why'])}</div></div>" for r in rows]
    if found["hand"]:
        parts.append(f"<h2>Apply yourself ({found['hand_new']} new)</h2><p>On sites this can't fill out. <a href='/outside'>See all {len(found['hand'])}</a></p>" + hand_rows(found["hand"][:10], token))
    return "".join(parts) + (f"<p class=dim>{e(found['search'])}</p>" if found["search"] else "")


def box(name, f):
    """The box for one answer, filled in with the draft if there is one."""
    value = f["value"] if not isinstance(f["value"], list) else ", ".join(f["value"])
    if f["options"]:
        return f"<select name='{e(name)}' aria-label='{e(f['label'])}'><option value=''>Choose</option>" + "".join(f"<option>{e(o)}</option>" for o in f["options"]) + "</select>"
    if f["kind"] == "long_text" or value:
        return f"<textarea name='{e(name)}' aria-label='{e(f['label'])}'>{e(str(value or ''))}</textarea>"
    return f"<input type=text name='{e(name)}' aria-label='{e(f['label'])}'>"


def waiting_page(settings, store, token):
    """Every open question and draft in one place."""
    rows = [r for r in store.all("needs_you") + store.all("practiced") + store.all("ready")]
    parts, alone = [], []
    for row in rows:
        packet = json.loads(row["packet"] or "{}")
        asks = [(i, f) for i, f in enumerate(packet.get("fields", [])) if f["ask"]]
        done = can_finish(row, settings)
        if not packet.get("fields") or not asks and not done and row["status"] == "needs_you":
            alone.append(row)
            continue
        if row["status"] == "ready" and not done:
            continue
        fit = packet.get("fit", {})
        note = row["reason"] if row["status"] == "needs_you" and not asks else "Answered and ready to send" if done else f"{fit.get('fit', 'unrated')} match: {fit.get('reason', '')}"
        first = "queue" if row["status"] != "practiced" else "later"
        choices = "".join(f"<option value={value}{' selected' if value == first else ''}>{name}</option>" for value, name in (("queue", "Send it"), ("later", "Leave it for later"), ("dismissed", "Dismiss it")))
        parts.append(f"<h2><a href='/job?key={quote(row['key'])}'>{e(row['company'])}: {e(row['title'])}</a></h2><p class=dim>{e(note)}</p>")
        for c in packet.get("conflicts", []):
            parts.append(f"<div class=q><div class=ask>Doesn't match {e(c['where'])}</div><div>Here: {e(c['mine'])}<br>There: {e(c['theirs'])}</div></div>")
        for i, f in asks:
            keep = "" if f["proof"] else f"<label class=dim><input type=checkbox name='{e(row['key'])}|keep{i}' value=1> Use this answer whenever this exact question comes up</label>"
            parts.append(f"<div class=q><div>{e(f['label'])}</div><div class=dim>{e(f['ask'])}</div>{box(row['key'] + '|f' + str(i), f)}{keep}</div>")
        parts.append(f"<div class=row><select name='{e(row['key'])}|do' aria-label='What to do with {e(row['company'])}'>{choices}</select></div>")
    top = "<p><a href='/'>All applications</a> · <a href='/summary'>Last run</a></p><h1>Waiting for you</h1>"
    if parts:
        send = "<button class=main name=then value=send>Save and send now</button>" if settings["run"]["mode"] == "auto" else ""
        top += ("<p>Anything in a box is a draft you can change. Jobs set to \"Send it\" go out once nothing is blank. If a site emails you a code, a window stays open for you to type it in.</p>"
                f"<form method=post action=/waiting><input type=hidden name=token value={token}>{''.join(parts)}<div class=row>{send}<button name=then value=save>Save for the next run</button></div></form>")
    else:
        top += "<p>Nothing to answer.</p>"
    if alone:
        top += "<h2>Only you can do these</h2>" + "".join(f"<div class=job><a href='/job?key={quote(r['key'])}'>{e(r['company'])}: {e(r['title'])}</a><div class=dim>{e(r['reason'])}</div></div>" for r in alone)
    return top


def save_all(store, form):
    """Takes the answers for every job on the waiting page."""
    for name in form:
        key, _, what = name.rpartition("|")
        row = store.get(key) if what == "do" else None
        choice = form[name][0]
        if not row or row["status"] not in ("needs_you", "practiced", "ready") or choice == "later":
            continue
        if choice == "dismissed":
            store.set(key, "dismissed")
        elif row["status"] == "practiced":
            queue(store, row)
        elif row["status"] == "needs_you" and any(f["ask"] for f in json.loads(row["packet"])["fields"]):
            save(store, row, {n.rpartition("|")[2]: v for n, v in form.items() if n.rpartition("|")[0] == key})


def queue(store, row):
    store.set(row["key"], "ready", "you approved it", {**json.loads(row["packet"]), "go": True})


def reliability_page(store):
    parts = ["<p><a href='/'>All applications</a></p><h1>Reliability</h1>"]
    wrong = problems(store)
    parts.append("<h2>Right now</h2>" + ("".join(f"<div class=job>{e(w)}</div>" for w in wrong) or "<p>Healthy.</p>"))
    parts.append("<h2>Last four weeks</h2>")
    for name, p in promises(store).items():
        left = max(p["left"], 0)
        parts.append(f"<div class=job>{p['good']} of {p['of']} {name}<div class=dim>The promise is {p['promise']:.0%}. Room left for mistakes: {left:.0%}.</div>"
                     f"<meter min=0 max=1 low=.25 optimum=1 value={left:.2f} style='width:100%' aria-label='Error budget left'></meter></div>")
    parts.append("<h2>Runs</h2>" + "".join(f"<div class=job>{e(r['started'][:16].replace('T', ' '))} UTC, {e(r['outcome'] or 'unfinished')}"
                                          f"<div class=dim>{e(r['detail'] or '')} {e(r['version'] or '')}</div></div>" for r in store.runs(14)))
    rows = store.db.execute("select step, count(*) n, avg(seconds) s, max(seconds) m, sum(1-ok) bad from steps group by step").fetchall()
    if rows:
        parts.append("<h2>Where the time goes</h2>" + "".join(f"<div class=job>{e(r['step'])}<div class=dim>{r['s']:.0f}s on average, {r['m']:.0f}s at most, {r['bad']} of {r['n']} failed</div></div>" for r in rows))
    return "".join(parts)


def job_page(row, token, cards=()):
    packet = json.loads(row["packet"] or "{}")
    parts = [f"<p><a href='/'>All applications</a></p><h1>{e(row['company'])}</h1><p>{e(row['title'])} · <b>{NAMES.get(row['status'], row['status'])}</b><br>"
             f"<span class=dim>{e(row['reason'] or '')}</span></p><p><a href='{e(row['url'])}' target=_blank rel=noreferrer>Open the application</a></p>"
             f"<form method=post action=/save><input type=hidden name=token value={token}><input type=hidden name=key value='{e(row['key'])}'>"]
    for c in packet.get("conflicts", []):
        parts.append(f"<div class=q><div class=ask>Doesn't match {e(c['where'])}</div><div>Here: {e(c['mine'])}<br>There: {e(c['theirs'])}</div><div class=dim>{e(c['why'])}</div></div>")
    for i, f in enumerate(packet.get("fields", [])):
        value = f["value"] if not isinstance(f["value"], list) else ", ".join(f["value"])
        parts.append(f"<div class=q><div>{e(f['label'])}{' *' if f['required'] else ''}</div>")
        if f["ask"] and row["status"] == "needs_you":
            parts.append(f"<div class=ask>{e(f['ask'])}</div>")
            parts.append(box(f"f{i}", f))
            if not f["proof"]:
                parts.append(f"<label class=dim><input type=checkbox name=keep{i} value=1> Use this answer whenever this exact question comes up</label>")
        else:
            parts.append(f"<div class=dim>{e(str(value)) if value else 'Blank'} ({e(f['source'])})</div>")
        parts += [f"<blockquote class=dim>{e(p['quote'])}<br>{e(p['source'])}</blockquote>" for p in f["proof"]]
        parts.append("</div>")
    buttons = []
    if row["status"] == "needs_you" and packet.get("fields"):
        buttons.append("<button class=main name=do value=save>Save answers</button>")
    if row["status"] == "needs_you" and not row["approved"] and re.search("you applied to|you've applied to", row["reason"] or ""):
        buttons.append("<button class=main name=do value=again>Apply anyway</button>")
    if row["status"] == "practiced":
        buttons.append("<button class=main name=do value=ready>Looks right, queue it to send</button>")
    if row["status"] not in ("submitted", "applied_by_you"):
        buttons.append("<button name=do value=applied_by_you>I applied myself</button><button name=do value=dismissed>Dismiss</button>")
    parts.append(f"<div class=row>{''.join(buttons)}</div></form>")
    if cards:
        parts.append("<h2>Interview practice</h2>" + "".join(f"<details class=q><summary>{e(c['question'])}</summary><blockquote>{e(c['quote'])}<br><span class=dim>{e(c['source'])}</span></blockquote>"
                                                               f"<div class=dim>Explain: {e(c['listen_for'])}</div></details>" for c in cards))
    if row["screenshot"]:
        parts.append(f"<h2>Filled form</h2><img alt='Screenshot of the filled form' src='/shot?key={quote(row['key'])}'>")
    return "".join(parts)


def save(store, row, form):
    """Apply your answers. The job becomes ready once nothing is left to ask."""
    packet = json.loads(row["packet"])
    for i, f in enumerate(packet["fields"]):
        text = form.get(f"f{i}", [""])[0].strip()
        if not f["ask"] or not text:
            continue
        if f["options"]:
            text = pick(f["options"], text)
            if text is None:
                continue
        f.update(value=[text] if f["kind"] == "choices" else text, source="you", ask="")
        if form.get(f"keep{i}"):
            store.save_answer(f["label"], text)
    left = sum(1 for f in packet["fields"] if f["ask"])
    packet["go"] = not left   # you've seen it and answered everything, so it can go out
    store.set(row["key"], "needs_you" if left else "ready", f"{left} left for you" if left else "", packet)


def send_now(settings):
    """Starts `applier finish`, which opens its own browser windows."""
    with open(settings.data / "finish.log", "w") as log:
        subprocess.Popen([sys.executable, "-m", "applier.cli", "finish"], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)


def serve(settings, port=8787, hours=None):
    token, path = secrets.token_urlsafe(24), settings.data / "applier.db"
    hosts = (f"127.0.0.1:{port}", f"localhost:{port}")

    class Page(BaseHTTPRequestHandler):
        def reply(self, body, kind="text/html; charset=utf-8", code=200):
            data = body if isinstance(body, bytes) else (
                f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Applications</title><style>{STYLE}</style>{body}").encode()
            self.send_response(code)
            for name, value in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"),
                                ("Content-Security-Policy", "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def go(self, where):
            self.send_response(303)
            self.send_header("Location", where)
            self.end_headers()

        def do_GET(self):
            # the Host check stops other websites from reading this page through DNS tricks
            if self.headers.get("Host") not in hosts:
                return self.reply("Not allowed", code=403)
            store, url = Store(path), urlparse(self.path)
            if url.path == "/":
                return self.reply(list_page(store, token))
            if url.path == "/summary":
                days = parse_qs(url.query).get("days", [""])[0]
                return self.reply(summary_page(store, int(days) if days.isdigit() else None, token, settings["jobs"].get("near", [])))
            if url.path == "/outside":
                return self.reply(outside_page(store, token, settings["jobs"].get("near", [])))
            if url.path == "/waiting":
                return self.reply(waiting_page(settings, store, token))
            if url.path == "/reliability":
                return self.reply(reliability_page(store))
            row = store.get(parse_qs(url.query).get("key", [""])[0])
            if row and url.path == "/job":
                return self.reply(job_page(row, token, store.cards(row["key"])))
            if row and url.path == "/shot" and row["screenshot"] and Path(row["screenshot"]).exists():
                return self.reply(Path(row["screenshot"]).read_bytes(), "image/png")
            self.reply("Not found", code=404)

        def do_POST(self):
            form = parse_qs(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 200_000)).decode())
            if self.headers.get("Host") not in hosts or not secrets.compare_digest(form.get("token", [""])[0], token):
                return self.reply("Not allowed", code=403)
            store = Store(path)
            if self.path == "/pause":
                store.flag("paused", "no" if store.flag("paused") == "yes" else "yes")
                return self.go("/")
            if self.path == "/outside":
                store.close_outside(form.get("url", [""])[0], form.get("do") == ["applied"])
                return self.go("/outside")
            if self.path == "/waiting":
                save_all(store, form)
                if form.get("then") == ["send"] and settings["run"]["mode"] == "auto":
                    send_now(settings)
                return self.go("/")
            row, do = store.get(form.get("key", [""])[0]), form.get("do", ["save"])[0]
            if not row:
                return self.reply("Not found", code=404)
            if do == "save" and row["status"] == "needs_you":
                save(store, row, form)
            elif do == "again" and row["status"] == "needs_you":
                store.approve(row["key"])
            elif do == "ready" and row["status"] == "practiced":
                queue(store, row)
            elif do in ("applied_by_you", "dismissed") and row["status"] != "submitted":
                store.set(row["key"], do)
            self.go("/job?key=" + quote(row["key"]))

        def log_message(self, *args):
            pass

    print(f"Open http://127.0.0.1:{port} (Ctrl+C to stop)")
    server = ThreadingHTTPServer(("127.0.0.1", port), Page)
    if hours:
        timer = threading.Timer(hours * 3600, server.shutdown)
        timer.daemon = True
        timer.start()
    server.serve_forever()
