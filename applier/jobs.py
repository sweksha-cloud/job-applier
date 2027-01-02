"""Finds jobs in the Internship Radar feed and reads their posting text."""
import html
import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import repeats

SITES = {
    "greenhouse": re.compile(r"https://(?:job-boards|boards)\.greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)(?:/jobs/|&token=)(\d+)"),
    "lever": re.compile(r"https://jobs\.lever\.co/([\w.-]+)/([0-9a-f-]{36})"),
    "ashby": re.compile(r"https://jobs\.ashbyhq\.com/([\w.%-]+)/([0-9a-f-]{36})"),
}

SHORT = re.compile(r"https://go\.vansh\.nyc/")   # a job list that hides the real address behind its own


BEHIND = re.compile(r"[?&]gh_jid=(\d+)")     # a company's own page with a Greenhouse form inside


class Closed(Exception):
    """The posting is gone."""


def fetch_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": "job-applier/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (404, 410):
            raise Closed("the posting is closed") from error
        raise


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def real_url(url):
    """Where a short link goes, without opening that page. Gives the link back if it can't tell."""
    try:
        urllib.request.build_opener(_Stay).open(urllib.request.Request(url, headers={"User-Agent": "job-applier/0.1"}), timeout=15).close()
    except urllib.error.HTTPError as error:
        return error.headers.get("Location") or url
    except OSError:
        pass
    return url


def greenhouse_behind(url, company):
    """The Greenhouse form inside a company's own page. Gives the link back if the company's board can't be found."""
    number = BEHIND.search(url)
    host = urlsplit(url).netloc.lower().removeprefix("www.").split(".")[0]
    name = re.sub(r"[^a-z0-9]", "", company.lower())
    for board in dict.fromkeys([name, host, host.removesuffix("careers"), re.sub(r"(jobboard|inc|health|ai)$", "", name)]) if number else ():
        try:
            fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{number[1]}")
            return f"https://job-boards.greenhouse.io/embed/job_app?for={board}&token={number[1]}"
        except (Closed, OSError, ValueError):
            continue
    return url


def site_of(url):
    for site, pattern in SITES.items():
        match = pattern.match(url)
        if match:
            return site, match.group(1), match.group(2)
    return None


def form_url(site, board, job_id):
    return {
        "greenhouse": f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}",
        "lever": f"https://jobs.lever.co/{board}/{job_id}/apply",
        "ashby": f"https://jobs.ashbyhq.com/{board}/{job_id}/application",
    }[site]


def why_not(row, rules, today=None):
    """The first rule this posting breaks, or an empty string."""
    found = site_of(row["u"])
    if not found or found[0] not in rules["sites"]:
        return "unsupported application site"
    return not_wanted(row, rules, today)


def not_wanted(row, rules, today=None):
    """The same, without looking at which site it's on."""
    if row.get("rc") not in rules["roles"]:
        return "role type not wanted"
    term = repeats.term_of(row["t"], row.get("s"))
    if rules["seasons"] and term and not any(term in s.lower() for s in rules["seasons"]):
        return "different season"
    if row["c"].lower() in [c.lower() for c in rules["exclude_companies"]]:
        return "company excluded"
    if any(word in row["t"].lower() for word in rules["exclude_title_words"]):
        return "title excluded"
    if rules["include_places"] and not any(p.lower() in row.get("l", "").lower() for p in rules["include_places"]):
        return "place not wanted"
    posted = row.get("p") or row.get("f")
    if posted:
        age = (today or datetime.now(timezone.utc)) - datetime.fromisoformat(posted)
        if age > timedelta(days=rules["max_age_days"]):
            return "too old"
    return ""


def find(rules, rows=None, others=None):
    """Jobs this can apply to, and why the rest were left out. Wanted jobs on other sites are added to `others`."""
    rows = fetch_json(rules["feed"]) if rows is None else rows
    short = [r for r in rows if SHORT.match(r["u"]) and r.get("rc") in rules["roles"]]
    with ThreadPoolExecutor(4) as pool:
        for row, url in zip(short, pool.map(lambda r: real_url(r["u"]), short), strict=True):
            row["u"] = url
        inside = [r for r in rows if BEHIND.search(r["u"]) and not site_of(r["u"]) and not not_wanted(r, rules)]
        for row, url in zip(inside, pool.map(lambda r: greenhouse_behind(r["u"], r["c"]), inside), strict=True):
            row["u"] = url
    jobs, skipped, seen = [], {}, set()
    for row in rows:
        reason = why_not(row, rules)
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
            if others is not None and not site_of(row["u"]) and re.match(r"https?://", row["u"]) and not not_wanted(row, rules):
                others.append({"url": row["u"], "company": row["c"], "title": row["t"], "role": row["rc"], "place": row.get("l", ""),
                               "term": repeats.term_of(row["t"], row.get("s")), "posted": row.get("p") or row.get("f") or ""})
            continue
        site, board, job_id = site_of(row["u"])
        if job_id in seen:
            continue
        seen.add(job_id)
        jobs.append({"key": f"{site}:{job_id}", "company": row["c"], "title": row["t"], "role": row["rc"], "term": repeats.term_of(row["t"], row.get("s")),
                     "site": site, "board": board, "job_id": job_id, "url": row["u"] if "/embed/" in row["u"] else form_url(site, board, job_id)})
    return jobs, skipped


def plain(text):
    text = html.unescape(html.unescape(text or ""))
    text = re.sub(r"(?i)<(br|/p|/li|/h\d|/div)[^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0]+", " ", text)).strip()


def description(job):
    site, board, job_id = site_of(job["url"])
    if site == "greenhouse":
        post = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
        return f"{post.get('title', '')}\n{plain(post['content'])}"
    if site == "lever":
        post = fetch_json(f"https://api.lever.co/v0/postings/{board}/{job_id}")
        lists = "\n".join(f"{part['text']}\n{plain(part['content'])}" for part in post.get("lists", []))
        return "\n".join([post.get("descriptionPlain", ""), lists, post.get("additionalPlain", "")])
    for post in fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")["jobs"]:
        if post["id"] == job_id:
            return post["descriptionPlain"]
    raise Closed("the posting is closed")


def greenhouse_options(job):
    """Greenhouse dropdowns only load their choices when opened, so read them from the public API."""
    _, board, job_id = site_of(job["url"])
    data = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?questions=true")
    return {field["name"].removesuffix("[]"): [v["label"] for v in field["values"]]
            for question in data.get("questions", []) for field in question["fields"] if field["values"]}
