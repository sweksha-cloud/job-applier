import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from applier.answers import Answer, Field, in_range, settle, start_for
from applier import jobs
from applier.pipeline import pick_resume
from applier.repeats import compare, role_words, stated_limit, term_of, too_many
from applier.store import Store

TODAY = datetime(2027, 9, 1, tzinfo=timezone.utc)


def job(title="Software Engineer Intern", term="", key="lever:1", company="Acme"):
    return {"key": key, "company": company, "title": title, "url": "u", "role": "SWE", "site": "lever", "term": term}


def had(title="Software Engineer Intern", term="", key="lever:1", status="submitted", days=10, company="Acme"):
    at = (TODAY - timedelta(days=days)).isoformat()
    return {**job(title, term, key, company), "status": status, "submitted": at if status == "submitted" else None, "updated": at, "created": at}


@pytest.mark.parametrize("title,season,term", [
    ("SWE Intern - Fall 2027", "Summer 2027", "fall 2027"), ("SWE Intern", "Summer 2027", "summer 2027"), ("SWE Intern, Summer '27", "", "summer 2027"),
    ("Autumn 2027 Co-op", "", "fall 2027"), ("SWE Intern", "Summer", "summer"), ("SWE Intern", "", ""), ("Springboot Developer Intern", None, ""),
])
def test_terms(title, season, term):
    assert term_of(title, season) == term


def test_spellings_are_the_same_role():
    assert role_words("SWE Internship (Summer 2027)") == role_words("Software Engineering Intern") == role_words("Software Engineer Co-op")
    assert role_words("Software Engineer Intern, Robotics") != role_words("Software Engineer Intern")


@pytest.mark.parametrize("new,old,expected", [
    # same role, same term, new link or wording
    (job("SWE Internship", "summer 2027", "lever:2"), had("Software Engineer Intern", "summer 2027"), "skip"),
    (job("SWE Internship", "summer 2027", "lever:2"), had("Software Engineer Intern", "summer 2027", days=300), "skip"),
    # another term, even on the same link
    (job(term="fall 2027", key="lever:2"), had(term="summer 2027"), ""),
    (job(term="summer 2028"), had(term="summer 2027", days=300), ""),
    # posted all year
    (job(), had(days=30), "skip"),
    (job(), had(days=200), "ask"),
    (job(), had(days=200, status="ready"), "skip"),
    # dismissed comes back only after the wait
    (job(), had(days=30, status="dismissed"), "skip"),
    (job(key="lever:2"), had(days=200, status="dismissed"), ""),
    # close but not the same
    (job("Software Engineer Intern, Robotics", key="lever:2"), had(), "ask"),
    (job("Software Engineer Intern, Robotics", key="lever:2"), had(status="ready"), ""),
    (job("Data Science Intern", key="lever:2"), had(), ""),
    (job(key="lever:2", company="Acme, Inc."), had(company="ACME"), "skip"),
    (job(key="lever:2", company="Other"), had(), ""),
])
def test_repeats(new, old, expected):
    assert compare(new, old, 180, TODAY)[0] == expected


def age(store, key, days):
    at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    store.db.execute("update jobs set submitted=?, updated=? where key=?", (at, at, key))
    store.db.commit()


def test_a_year_round_job_asks_once_after_the_wait_and_keeps_its_history(tmp_path):
    store = Store(tmp_path / "applier.db")
    store.add(job())
    store.set("lever:1", "ready")
    assert store.claim("lever:1", 5)
    store.set("lever:1", "submitted")
    assert not store.add(job())
    age(store, "lever:1", 200)
    assert store.add(job()) and not store.add(job())
    again = next(r for r in store.all() if "@" in r["key"])
    assert again["status"] == "needs_you" and "you applied to this on" in again["reason"]
    assert store.get("lever:1")["status"] == "submitted" and store.remember_sent() == 0
    store.approve(again["key"])
    assert store.get(again["key"])["status"] == "found" and store.similar(store.get(again["key"])) == ""
    store.set(again["key"], "ready")
    assert store.claim(again["key"], 5)


def test_a_lookalike_found_before_sending_waits_for_you():
    store = Store(":memory:")
    store.add(job())
    store.add(job("Software Engineer Intern, Robotics", key="lever:2"))
    assert store.similar(store.get("lever:2")) == ""
    store.set("lever:1", "submitted")
    assert "looks a lot like" in store.similar(store.get("lever:2"))
    store.set("lever:2", "needs_you", "x", packet={"fields": [{"ask": ""}]})
    store.approve("lever:2")
    assert store.get("lever:2")["status"] == "ready" and json.loads(store.get("lever:2")["packet"])


def test_answers_that_depend_on_the_job():
    profile = {"preferences": {"start_date": "May 27, 2027"}}

    def months(kind, options):
        return settle(Field("x", "What month(s) are you available to start?", kind, True, options), Answer(source="preferences.start_date", ask="?"), profile, "", "")
    assert months("choice", ["April 2027", "May 2027", "June 2027"]).value == "May 2027"
    assert months("choices", ["January 2027", "August 2027", "September 2027"]).value == ["August 2027", "September 2027"]
    assert months("choice", ["January 2027"]).ask
    ranges = ["$30,000-$40,000", "$40,000-$50,000", "$100,000+"]
    pay = settle(Field("x", "What is your desired salary range?", "choice", True, ranges), Answer(source="preferences.pay", ask="?"), profile, "Compensation Statement $23 - $23 USD", "")
    assert pay.value == "$40,000-$50,000" and in_range(ranges, 120000) == "$100,000+" and in_range(ranges, 60000) is None
    end = Answer("August 18, 2027", "preferences.end_date")
    box = Field("x", "End date", "text", True)
    assert settle(box, end, profile, "", "summer 2027").value and settle(box, end, profile, "", "fall 2027").ask


def test_start_dates_follow_the_term():
    wants = {"start_date": "May 27, 2027", "start_dates": {"summer 2027": "May 27, 2027", "fall 2027": "August 16, 2027", "spring 2028": "December 16, 2027"}}
    day = date(2027, 1, 1)
    assert [start_for(t, wants, day) for t in ("fall 2027", "spring", "", "spring 2027", "winter")] == ["August 16, 2027", "December 16, 2027", "May 27, 2027", "", ""]
    assert start_for("summer", wants, date(2027, 7, 1)) == ""
    box, given = Field("x", "Earliest start date", "text", True), Answer("May 27, 2027", "preferences.start_date")
    assert settle(box, given, {"preferences": wants}, "", "fall 2027").value == "August 16, 2027"
    months = Field("x", "What month(s) are you available to start?", "choices", True, ["August 2027", "September 2027"])
    assert settle(months, Answer(source="preferences.start_date", ask="?"), {"preferences": wants}, "", "fall 2027").value == ["August 2027", "September 2027"]


@pytest.mark.parametrize("posting,limit", [
    ("You may apply to up to 3 roles at a time.", 3), ("Candidates can apply for a maximum of two positions.", 2), ("Please limit your applications to no more than 3 jobs.", 3),
    ("Applications are reviewed within up to 3 weeks.", None), ("Apply today! We have up to 5 interns.", None), ("We only hire great people.", None),
])
def test_limits_a_company_states(posting, limit):
    assert stated_limit(posting) == limit


def test_the_fourth_application_to_a_company_asks():
    sent = [had(f"Role {i}", key=f"lever:{i}", days=i) for i in range(3)]
    assert "3 jobs here" in too_many("Acme Inc", sent, 3, 180, today=TODAY) and too_many("Other", sent, 3, 180, today=TODAY) == ""
    assert too_many("Acme", sent[:2], 3, 180, today=TODAY) == "" and "most is 2" in too_many("Acme", sent[:2], 3, 180, 2, TODAY)
    assert too_many("Acme", [had(key=f"lever:{i}", days=200) for i in range(5)], 3, 180, today=TODAY) == ""


def test_the_title_can_pick_a_different_resume(tmp_path):
    for name in ("swe", "ai", "ml"):
        (tmp_path / f"{name}.pdf").write_bytes(b"%PDF")
    profile = {"resumes": {"default": f"{tmp_path}/swe.pdf", "AI/ML": f"{tmp_path}/ai.pdf"}, "resumes_by_title": {"machine learning|data scien": f"{tmp_path}/ml.pdf"}}
    picked = [Path(pick_resume(profile, role, title)).stem for role, title in
              (("AI/ML", "AI Engineer Intern"), ("AI/ML", "Machine Learning Intern"), ("SWE", "Software Intern"))]
    assert picked == ["ai", "ml", "swe"]


def test_short_links_are_followed_and_not_listed_twice(monkeypatch):
    real = "https://job-boards.greenhouse.io/acme/jobs/11"
    monkeypatch.setattr(jobs, "real_url", lambda url: real if url.endswith("/a") else url)
    rows = [{"u": u, "c": "Acme", "t": "Product Manager Intern", "rc": "PM"} for u in (real, "https://go.vansh.nyc/a", "https://go.vansh.nyc/b")]
    rules = {"sites": ["greenhouse"], "roles": ["PM"], "seasons": [], "exclude_companies": [], "exclude_title_words": [], "include_places": [], "max_age_days": 21}
    found, skipped = jobs.find(rules, rows)
    assert [j["url"] for j in found] == [real] and skipped == {"unsupported application site": 1}
