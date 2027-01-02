from datetime import datetime, timezone

from applier import jobs, summary, web
from applier.repeats import board_of
from applier.store import Store

RULES = {"sites": ["greenhouse", "lever", "ashby"], "roles": ["SWE"], "seasons": [], "exclude_companies": [], "exclude_title_words": ["phd"], "include_places": [], "max_age_days": 21}
NOW = datetime.now(timezone.utc).isoformat()


def posting(url, company="Acme", title="Software Intern", place="Austin, TX", **more):
    return {"u": url, "c": company, "t": title, "rc": "SWE", "l": place, "s": "Summer 2027", "p": NOW, **more}


def test_a_greenhouse_form_behind_a_company_page_is_found(monkeypatch):
    def fetch(url):
        if "/boards/acme/jobs/55" in url:
            return {}
        raise jobs.Closed("no")
    monkeypatch.setattr(jobs, "fetch_json", fetch)
    found, _ = jobs.find(RULES, [posting("https://www.acmecareers.com/jobs/?gh_jid=55", "Acme Robots")])
    assert found[0]["key"] == "greenhouse:55" and found[0]["url"] == "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=55"
    assert jobs.site_of(found[0]["url"]) == ("greenhouse", "acme", "55") and board_of(found[0]["url"]) == "acme"


def test_wanted_jobs_on_other_sites_are_listed():
    others = []
    rows = [posting("https://acme.wd5.myworkdayjobs.com/job/1"), posting("https://b.example/2", "B", "PhD Intern"), posting("javascript:alert(1)", "C")]
    found, skipped = jobs.find(RULES, rows, others)
    assert not found and [r["company"] for r in others] == ["Acme"] and skipped == {"unsupported application site": 3}


def outside(url, company="Acme", title="Software Intern", place="Austin, TX", term="summer 2027"):
    return {"url": url, "company": company, "title": title, "role": "SWE", "place": place, "term": term, "posted": NOW}


def test_the_list_keeps_up_with_the_feed_and_your_choices():
    store = Store(":memory:")
    store.add({"key": "lever:1", "company": "Known", "title": "Software Intern", "url": "", "role": "SWE", "site": "lever", "term": "summer 2027"})
    assert store.set_outside([outside("https://a/1"), outside("https://a/copy"), outside("https://b/1", "B", place="San Jose, CA"), outside("https://k/1", "Known"), outside("https://c/1", "C")]) == 3
    assert [r["company"] for r in summary.by_hand(store, ["San Jose"])][0] == "B"
    store.close_outside("https://a/1", applied=True)
    store.close_outside("https://b/1", applied=False)
    assert store.set_outside([outside("https://a/1"), outside("https://b/1", "B")]) == 0 and store.outside() == []
    assert not store.add({"key": "lever:2", "company": "Acme", "title": "Software Intern", "url": "", "role": "SWE", "site": "lever", "term": "summer 2027"})
    assert summary.build(store, 1)["total"] == 1


def test_one_link_listed_under_two_titles_is_kept_once():
    store = Store(":memory:")
    assert store.set_outside([outside("https://a/1"), outside("https://a/1", title="Firmware Intern")]) == 1 and len(store.outside()) == 1


def test_one_company_under_two_names_is_still_one_company():
    store, link = Store(":memory:"), "https://job-boards.greenhouse.io/figs/jobs/"
    job = {"key": "greenhouse:7", "company": "Figs AI", "title": "Embedded Intern", "url": link + "7", "role": "SWE", "site": "greenhouse", "term": "summer"}
    assert store.add(job)
    assert not store.add({**job, "company": "Figs", "title": "Embedded Intern [Summer 2027]", "term": "summer 2027"})
    for n in range(3):
        store.add({**job, "key": f"greenhouse:{n}", "title": ["Web", "Data", "Cloud"][n] + " Intern", "url": link + str(n)})
        store.set(f"greenhouse:{n}", "submitted")
    other = {**job, "key": "greenhouse:9", "company": "Figs", "title": "Security Analyst Intern", "url": link + "9"}
    assert store.add(other) and "3 jobs here" in store.similar(store.get("greenhouse:9"))


def test_listed_jobs_are_escaped():
    store = Store(":memory:")
    store.set_outside([outside("https://a/'><script>", "<script>x</script>")])
    page = web.outside_page(store, "t") + web.summary_page(store, 1)
    assert "<script>" not in page and "Apply yourself" in page
