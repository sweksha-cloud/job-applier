"""Checks that the real forms still look the way the code expects. It only reads them; nothing is filled or sent."""
from concurrent.futures import ThreadPoolExecutor

from . import forms, jobs


def check_site(site, found, per_site):
    good, closed, problems = 0, 0, []
    with forms.browser_page() as page:
        for job in [j for j in found if j["site"] == site][: per_site * 3]:
            if good == per_site:
                break
            try:
                forms.open_form(page, job)
            except forms.NeedsPerson:
                closed += 1
                continue
            fields = forms.read_fields(page, site)
            labels = " | ".join(f.label.lower() for f in fields)
            missing = [word for word in ("name", "email", "resume") if word not in labels]
            if page.locator(forms.SUBMIT[site]).count() == 0:
                missing.append("submit button")
            if any(not f.label for f in fields):
                missing.append("some question text")
            forms.open_form(page, job)
            if [f.id for f in fields] != [f.id for f in forms.read_fields(page, site)]:
                missing.append("ids that stay the same between loads")
            if missing:
                problems.append(f"{site}: missing {', '.join(missing)} at {job['url']}")
                break
            good += 1
    if good == 0 and closed >= 3:
        problems.append(f"{site}: none of {closed} forms opened")
    return f"{site}: {good} forms read fine, {closed} didn't open", problems


def check(settings, per_site=2, rows=None, say=print):
    rules = {**settings["jobs"], "roles": ["SWE", "AI/ML", "DevOps/SRE", "FDE", "PM", "Data", "Security"], "seasons": [], "max_age_days": 60}
    found, _ = jobs.find(rules, rows)
    broken = []
    with ThreadPoolExecutor(3) as pool:
        for line, problems in pool.map(lambda site: check_site(site, found, per_site), rules["sites"]):
            say(line)
            broken += problems
    return broken
