"""Is this a job you've already dealt with? Skip it when that's clear, ask when it isn't."""
import re
from datetime import datetime, timedelta, timezone

APPLIED = ("submitting", "submitted", "unsure", "applied_by_you")
TERM = r"\b(summer|fall|autumn|winter|spring)\b(?:\s*(?:/|-|term|semester|of))?\s*'?((?:20)?\d\d\b)?"
SAME_WORDS = {"swe": "software engineer", "sde": "software engineer", "engineering": "engineer", "internship": "intern", "internships": "intern", "interns": "intern",
              "coop": "intern", "development": "developer", "ml": "machine learning", "ai": "artificial intelligence"}
FILLER = {"the", "a", "an", "of", "and", "for", "in", "at", "program", "student", "undergraduate", "term", "semester", "year", "round", "multiple", "us", "usa"}


def term_of(title, season=""):
    """"summer 2027", "summer" when there's no year, or "" when nothing says. The title wins over the feed."""
    for text in (title, season or ""):
        found = re.findall(TERM, text.lower())
        if found:
            name, year = found[0]
            year = year or next((y for _, y in found if y), "")
            return f"{'fall' if name == 'autumn' else name} {'20' + year[-2:] if year else ''}".strip()
    return ""


def company_name(text):
    return re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company)\b", "", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def board_of(url):
    """The company's own name on the job site. Feeds spell companies in more than one way, and this stays the same."""
    found = re.search(r"greenhouse\.io/embed/job_app\?for=([\w-]+)|(?:greenhouse\.io|lever\.co|ashbyhq\.com)/([\w.%-]+)/", url or "")
    return (found[1] or found[2]).lower() if found else ""


def same_company(one, other):
    """Takes two (name, url) pairs."""
    boards = board_of(one[1]), board_of(other[1])
    return company_name(one[0]) == company_name(other[0]) or bool(boards[0]) and boards[0] == boards[1]


def role_words(title):
    """What's left of a title once the term, the year and different spellings are out of the way."""
    text = re.sub(r"\b20\d\d\b", " ", re.sub(TERM, " ", title.lower().replace("co-op", "coop")))
    words = " ".join(SAME_WORDS.get(w, w) for w in re.findall(r"[a-z0-9+#]+", text)).split()
    return frozenset(words) - FILLER


def compare(job, row, again_after, today=None):
    """("skip", why), ("ask", why) or ("", "") for a job against one you already have."""
    same_link = job["key"] == row["key"].split("@")[0]
    if not same_link and not same_company((job["company"], job.get("url")), (row["company"], dict(row).get("url"))):
        return "", ""
    mine, theirs = role_words(job["title"]), role_words(row["title"])
    close = len(mine & theirs) / max(len(mine | theirs), 1)
    if not same_link and close < 0.6:
        return "", ""
    new, old = job.get("term", ""), row["term"] or ""
    if len(new.split()) == len(old.split()) == 2 and new != old:
        return "", ""   # the same role in another term is a new job
    applied = row["status"] in APPLIED
    day = datetime.fromisoformat(row["submitted"] or row["updated"] or row["created"])
    recent = (today or datetime.now(timezone.utc)) - day < timedelta(days=again_after)
    when = f"{day.astimezone():%B} {day.astimezone().day}, {day.astimezone().year}"
    if same_link or mine == theirs:
        if recent or new and new == old:
            return "skip", f"same as {row['title']}"
        if applied:
            return "ask", f"you applied to this on {when}. It's still posted, so you could try again"
        return ("", "") if row["status"] in ("dismissed", "skipped") else ("skip", "already on your list")
    if applied and recent:
        return "ask", f"looks a lot like {row['title']}, which you applied to on {when}"
    return "", ""


def check(job, rows, again_after, today=None):
    """The strictest result over everything you already have."""
    results = [compare(job, row, again_after, today) for row in rows]
    return next((r for r in results if r[0] == "skip"), None) or next((r for r in results if r[0] == "ask"), ("", ""))


def stated_limit(posting):
    """How many jobs the company says you may apply to, or None."""
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    found = re.search(r"(?:apply|applications?|applying)\b[^.]{0,40}\b(?:no more than|up to|maximum of|at most|only|limited to)\s+(one|two|three|four|five|[1-9])\b(?! (?:week|day|month|year|hour|minute))[^.]{0,30}"
                      r"\b(?:roles?|positions?|jobs?|openings?|postings?|internships?|applications?)", posting.lower())
    return (words.get(found[1]) or int(found[1])) if found else None


def too_many(company, rows, limit, days, stated=None, today=None, url=""):
    """Why another application to this company needs your okay, or an empty string."""
    since = (today or datetime.now(timezone.utc)) - timedelta(days=days)
    sent = [r for r in rows if r["status"] in APPLIED and same_company((company, url), (r["company"], dict(r).get("url")))
            and datetime.fromisoformat(r["submitted"] or r["updated"]) > since]
    if stated and len(sent) >= stated:
        return f"you've applied to {len(sent)} here, and the posting says the most is {stated}"
    return f"you've applied to {len(sent)} jobs here in the last {days} days" if len(sent) >= limit else ""
