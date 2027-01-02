import pytest

from applier.answers import Field, bans_ai, citizens_only, from_rules, give, leftover, lowest_hourly, pay_answer, settle
from applier.store import Store

PROFILE = {
    "contact": {"first_name": "Ada", "last_name": "Park", "email": "ada@example.com", "linkedin": "https://linkedin.com/in/ada", "city": "San Jose, CA"},
    "education": {"graduation": "May 2028", "school": "Example State"},
    "facts": {"authorized_us": "Yes", "needs_sponsorship": "No", "over_18": "Yes", "worked_here_before": "No"},
    "preferences": {"pay": ""},
}
YN = ["Yes", "No"]


def answer(label, options=YN, required=True, kind="choice", profile=PROFILE, store=None):
    return from_rules(Field("id:x", label, kind, required, options), profile, store or Store(":memory:"), "Acme")


@pytest.mark.parametrize("label,expected", [
    ("Are you authorized to work in the United States?*", "Yes"),
    ("Are you legally authorized to work for any employer in the US?", "Yes"),
    ("Do you now, or will you in the future, require sponsorship to work in the United States?", "No"),
    ("Will you require Acme to sponsor you for a work permit now or in the future in the United States?", "No"),
    ("Will you now, or in the future, require sponsorship of an employment visa (e.g. H-1B visa status)", "No"),
    ("Can you work in the U.S. without sponsorship? Are you authorized to work?", "Yes"),
    ("Do you now, or will you in the future, require sponsorship for employment visa status (e.g., H-1B visa status) to work legally for our company in the United States?", "No"),
    ("As of today's date, are you legally authorized to work in the country in which the position is located?", "Yes"),
    ("Will you now or in the future require visa sponsorship? (e.g H1B visa)", "No"),
    ("Are you at least 18 years old?", "Yes"),
    ("Are you over the age of 18?", "Yes"),
    ("Have you previously worked at Acme?", "No"),
])
def test_known_wording(label, expected):
    assert answer(label).value == expected


@pytest.mark.parametrize("label", [
    "Are you unable to work in the United States without sponsorship?",
    "Are you authorized to work in Canada?",
    "Are you authorized to work in the US and will you need sponsorship?",
    "Are you a U.S. citizen or permanent resident?",   # the made-up profile doesn't say
    "Are you a U.S. citizen, permanent resident, refugee or asylee?",
    "Are you a U.S. citizen or permanent resident, and can you get a clearance?",
    "What is your work authorization visa type?",
    "Are you authorized to work?",
    "In compliance with Federal Law, all persons hired will be required to verify identity and eligibility to work in the United States",
    "Are you legally authorized to work in the United States without restrictions?",
    "If you are a foreign national, will you now or in the future require sponsorship for employment visa status?",
    "Will you require CPT (Curricular Practical Training) work authorization under an F-1 visa to work in this role?",
    "I certify that everything here is true",
    "Did you use AI to complete this application?",
    "Have you ever been convicted of a crime?",
])
def test_unclear_wording_goes_to_you(label):
    result = answer(label)
    assert result.value is None and result.ask


@pytest.mark.parametrize("citizen,resident,expected", [("No", "Yes", "Yes"), ("Yes", "", "Yes"), ("No", "No", "No"), ("No", "", None)])
def test_green_card_counts_when_the_question_allows_it(citizen, resident, expected):
    profile = {**PROFILE, "facts": {"us_citizen": citizen, "permanent_resident": resident}}
    assert answer("Are you a U.S. citizen or lawful permanent resident?", profile=profile).value == expected
    assert answer("Are you a U.S. citizen?", profile=profile).value == citizen


def test_sponsorship_flips_the_combined_question():
    needs = {**PROFILE, "facts": {"authorized_us": "Yes", "needs_sponsorship": "Yes"}}
    assert answer("Are you authorized to work in the US without sponsorship?", profile=needs).value == "No"


def test_needing_sponsorship_later_is_not_the_same_as_now():
    later = {**PROFILE, "facts": {"authorized_us": "Yes", "needs_sponsorship": "Yes"}}
    assert answer("Do you currently require visa sponsorship for employment?", profile=later).ask
    assert answer("Will you now or in the future require visa sponsorship?", profile=later).value == "Yes"


def test_dropdown_fallbacks_are_tried_in_order():
    heard = {**PROFILE, "preferences": {"how_heard": "Job board | Other"}}
    assert answer("How did you hear about us?", ["LinkedIn", "Other"], profile=heard).value == "Other"
    assert answer("How did you hear about us?", [], kind="text", profile=heard).value == "Job board"


def test_project_question_is_not_mistaken_for_an_ai_question():
    assert answer("Describe a project. What technologies did you use, and what did AI tools teach you?", [], kind="long_text") is None


def test_blank_fact_is_never_guessed():
    blank = {**PROFILE, "facts": {}}
    assert answer("Are you authorized to work in the United States?", profile=blank).ask
    assert answer("What is your desired hourly pay?", options=[], kind="text").ask


def test_self_id_is_declined_or_blank():
    assert answer("Gender", ["Female", "Male", "Decline to answer"], required=False).value == "Decline to answer"
    assert answer("Race", ["A", "I don't wish to answer"], kind="choices").value == ["I don't wish to answer"]
    assert answer("Veteran status", YN, required=False).value is None


def test_option_must_match_clearly():
    assert answer("Expected graduation date", ["Spring 2027", "Spring 2028"]).ask
    assert answer("Expected graduation date", ["May 2027", "May 2028"]).value == "May 2028"


def test_saved_answer_only_fits_the_same_question():
    store = Store(":memory:")
    store.save_answer("Are you okay with $26 per hour?", "Yes")
    assert answer("Are you okay with $26 per hour? *", store=store).value == "Yes"
    assert answer("Are you okay with $12 per hour?", store=store) is None


@pytest.mark.parametrize("text,expected", [
    ("Please complete this application without the use of AI.", True),
    ("Do not use ChatGPT for your answers.", True),
    ("AI tools are not permitted during the application.", True),
    ("We support AI tools at work. However, during the application process, we ask that you complete it without AI assistance.", True),
    ("You will build AI agents without much oversight from day one.", False),
    ("We use AI tools every day.", False),
])
def test_ai_ban(text, expected):
    assert bans_ai(text) is expected


@pytest.mark.parametrize("posting,expected", [
    ("Applicants must be a U.S. citizen.", True),
    ("US citizenship is required for this role.", True),
    ("Must hold an active clearance. U.S. Citizens only.", True),
    ("You must be a U.S. citizen or permanent resident.", False),
    ("Must be a US Person (U.S. citizen, green card holder or refugee).", False),
    ("We hire regardless of citizenship.", False),
    ("U.S. citizenship is not required.", False),
])
def test_citizen_only_postings_are_flagged(posting, expected):
    assert citizens_only(posting, {"us_citizen": "No"}) is expected
    assert not citizens_only(posting, {"us_citizen": "Yes"})


@pytest.mark.parametrize("posting,rate", [
    ("The hourly rate for this position is $47/hr for Undergrad, $53/hr for Graduate students", "47"),
    ("Hourly rate range* Undergraduate: $23.15-$29.18 Graduate: $39.07 - $40.22", "23.15"),
    ("is $40.00 to $45.00 per hour.", "40"),
    ("paid hourly at $35-$40/hr and a $20 lunch stipend", "35"),
    ("Compensation: $2,500 per week.", ""),
    ("Compensation $100,000 - $140,000/year", ""),
    ("a $42.2 billion wholesale bank with hourly staff", ""),
    ("We grew from $0 to $60M and pay hourly", ""),
])
def test_lowest_hourly_rate(posting, rate):
    assert lowest_hourly(posting) == rate


def test_pay_is_open_in_words_and_the_minimum_in_number_boxes():
    def pay(label, number=False, posting="$30 - $55 per hour"):
        box = Field("x", label, "text", True, [], number)
        return pay_answer(box, give(box, "Open", "preferences.pay"), posting)
    assert pay("What are your salary expectations?").value == "Open"
    assert pay("Desired hourly rate").value == pay("Desired pay", number=True).value == "30"
    assert pay("Desired hourly rate", posting="Great pay!").ask and pay("Expected annual salary", number=True).ask


def test_studying_and_resident_lists():
    profile = {**PROFILE, "education": {"major": "Computer Science"}, "facts": {"us_citizen": "No", "permanent_resident": "Yes"}}
    assert answer("Are you pursuing a degree in Computer Science, Computer Engineering, or equivalent major?", profile=profile).value == "Yes"
    assert answer("Are you pursuing a Master's degree in Computer Science?", profile=profile) is None
    assert answer("Are you pursuing a degree in Biology?", profile=profile).ask
    assert answer("Are you one of the following: U.S. Citizen or National. U.S. Lawful Permanent Resident. Refugee.", profile=profile).value == "Yes"
    assert answer("Are you a national, citizen, or permanent resident of Cuba, Iran or Syria?", profile=profile).ask


@pytest.mark.parametrize("question,expected", [
    ("If you don't live in the San Francisco area, are you open to relocating for this role?", "Yes"),
    ("Are you willing to relocate to another country?", None),
    ("Website URL / LinkedIn / Github (Show us what you have built):", "https://github.com/ada"),
])
def test_relocating_and_showing_work(question, expected):
    profile = {**PROFILE, "contact": {**PROFILE["contact"], "github": "https://github.com/ada"}, "preferences": {**PROFILE.get("preferences", {}), "relocate": "Yes"}}
    shape = {"options": [], "kind": "text"} if "Github" in question else {}
    got = answer(question, profile=profile, **shape)
    assert (got.value if got else None) == expected


# ---------- answers given once for every application ----------

ONCE = {**PROFILE, "education": {"degree": "Bachelor's", "major": "Computer Science", "graduation": "May 2028"},
        "preferences": {"start_dates": {"summer 2027": "May 27, 2027"}, "end_date": "August 18, 2027"},
        "defaults": {"disability": "No", "contract_limits": "No", "text_messages": "No", "nothing_to_add": "N/A", "agree": ["privacy", "truth"]}}
DISABLED = ["Yes, I have a disability, or have had one in the past", "No, I do not have a disability and have not had one in the past", "I do not want to answer"]


@pytest.mark.parametrize("label,options,expected", [
    ("Have you been diagnosed with any disability or impairment?", ["Yes", "No", "I don't wish to answer"], "No"),
    ("Please check one of the boxes below:", DISABLED, DISABLED[1]),
    ("Disability Status", DISABLED, DISABLED[1]),
    ("Do you have any contractual restrictions on your employment?", YN, "No"),
    ("Are you subject to a non-compete or other agreement that would limit your work here?", YN, "No"),
    ("Phone Number", ["Yes - I consent to receiving text messages", "No - I do not consent to receiving text messages"], "No - I do not consent to receiving text messages"),
    ("Do you consider yourself a member of the Lesbian, Gay or Bisexual (LGB) community?", ["Yes", "No", "I don't wish to answer"], "I don't wish to answer"),
    ("I certify that the information on this application is correct and that false statements may end my employment.", YN, "Yes"),
    ("Your personal data will be processed by Acme to manage recruiting, and kept for two years.", ["Acknowledge"], "Acknowledge"),
    ("Will you be entering your junior or senior year in Fall 2027?", YN, "Yes"),
    ("Are you currently enrolled in a graduate program (e.g., Master’s, PhD, or other post-baccalaureate program)?", YN, "No"),
    ("Are you able to work a full-time, 3-month (12-week) internship during the Summer of 2027?", YN, "Yes"),
])
def test_standing_answers(label, options, expected):
    assert answer(label, options, profile=ONCE).value == expected


@pytest.mark.parametrize("label,options", [
    ("Do you need an accommodation for a disability?", YN),
    ("Are you currently enrolled in a graduate program or an undergraduate program?", YN),
    ("Do you have a confidentiality agreement or contract that would limit your work?", YN),
    ("Are you not bound by any non-compete?", YN),
    ("I certify my answers are true and agree to binding arbitration.", YN),
    ("I certify that the information is true and authorize a background check.", YN),
    ("I certify that my application is accurate and was completed without AI.", YN),
    ("I certify that my answers are correct and entirely my own work.", YN),
    ("I agree to the privacy policy and to receive marketing emails.", ["I agree"]),
    ("I certify that this information is true.", ["True", "False"]),
    ("Are you able to work a full-time, 16-week internship during the Summer of 2027?", YN),
])
def test_anything_beyond_the_standing_answers_is_still_asked(label, options):
    got = answer(label, options, profile=ONCE)
    assert got is None or got.value is None and got.ask


def test_standing_answers_are_only_used_when_given():
    assert answer("Do you have any contractual restrictions on your employment?") is None
    assert answer("Have you been diagnosed with any disability?", ["Yes", "No", "I don't wish to answer"]).value == "I don't wish to answer"


def test_a_job_for_another_class_year_is_stopped():
    got = answer("Will you be entering your freshman, sophomore, or junior year of your undergraduate degree program in Fall 2027?", profile=ONCE)
    assert got.value == "No" and "senior" in got.stop


def test_listed_majors_are_checked_against_the_posting():
    box = Field("x", "Are you pursuing an undergraduate degree in one of the related fields listed in the Minimum Qualifications section above?", "choice", True, YN)
    given = from_rules(box, ONCE, Store(":memory:"), "Acme")
    assert settle(box, given, ONCE, "A degree in robotics, computer science or similar", "").value == "Yes"
    assert settle(box, given, ONCE, "A degree in biology", "").ask


@pytest.mark.parametrize("label,before,expected", [
    ('If you answered, "yes" to the previous question, please provide additional context below.', "No", "N/A"),
    ('If you answered, "yes" to the previous question, please provide additional context below.', "N/A-I am a US citizen or US Resident", "N/A"),
    ('If you answered, "yes" to the previous question, please provide additional context below.', "Yes", None),
    ("If you answered yes to any question above, explain.", "No", None),
    ("If no, please explain.", "No", None),
    ("Is there anything else you want us to know?", None, "N/A"),
    ("Anything interesting about yourself you want us to know?", None, None),
])
def test_leftover_boxes(label, before, expected):
    given = leftover(Field("x", label, "long_text", True), ONCE, {"value": before, "ask": "", "options": YN} if before else None)
    assert (given.value if given else None) == expected
    assert leftover(Field("x", label, "long_text", True), PROFILE) is None


STATUS = ["A United States citizen or national", "A person lawfully admitted for permanent residence (i.e., “Green Card” holder)", "A refugee", "None of the above"]


@pytest.mark.parametrize("facts,expected", [({"us_citizen": "No", "permanent_resident": "Yes"}, STATUS[1]), ({"us_citizen": "Yes"}, STATUS[0]), ({"us_citizen": "No"}, None), ({}, None)])
def test_status_is_picked_from_a_list_that_spells_it_out(facts, expected):
    got = answer("EXPORT CONTROLS - This position requires access to information that is subject to U.S. export controls.", STATUS, profile={**PROFILE, "facts": facts})
    assert got.value == expected and bool(got.ask) is (expected is None)


def test_living_here_and_numeric_graduation_dates():
    here = {**PROFILE, "contact": {"country": "United States"}}
    assert answer("Do you currently reside in the U.S.?", ["Yes.", "No, but I am planning to relocate.", "No."], profile=here).value == "Yes."
    assert answer("Select your anticipated bachelor's degree graduation date", ["04/2028", "05/2028"]).value == "05/2028"
    assert answer("Select your anticipated master's degree graduation date", ["04/2028", "05/2028"]).ask


@pytest.mark.parametrize("label,sure", [
    ("Are you willing to work in-person for 12 weeks during the internship?", True),
    ("Can you work full-time in Washington, DC this summer?", True),
    ("Are you able to work from our Denver, CO office?", True),
    ("Can you work full-time in London this summer?", False),
    ("Are you willing to relocate to Toronto?", False),
    ("Are you willing to travel in Texas?", False),
    ("Can you work in Austin, TX without visa sponsorship?", False),
    ("Can you work part-time in Austin, TX during the semester?", False),
])
def test_anywhere_in_the_us_covers_only_us_places(label, sure):
    got = answer(label, ["Yes", "No"], profile={"defaults": {"anywhere_in_us": "Yes"}})
    assert bool(got and got.value == "Yes" and not got.ask) is sure


@pytest.mark.parametrize("label,sure", [
    ("Prior US Government Employment?", True), ("Have you ever worked for the U.S. government?", True),
    ("Are you authorized to work by the US government?", False), ("Have any relatives worked for the US government?", False),
])
def test_government_work(label, sure):
    got = answer(label, ["Yes", "No"], profile={"defaults": {"us_government": "No"}})
    assert bool(got and got.source == "defaults.us_government") is sure


def test_data_consent_is_judged_by_the_text_under_it():
    wants = {"agree": ["privacy", "truth"]}
    def ask(note, **more):
        return from_rules(Field("x", "Data Consent", "choice", True, ["I agree", "No, I do not agree"], note=note), {"defaults": {**wants, **more}}, Store(":memory:"))
    later = "Do you agree to allow Acme to contact you about job opportunities for up to 24 months?"
    assert "24 months" in ask(later).ask
    assert ask(later, future_jobs="Yes").value == "I agree" and ask(later, future_jobs="No").value == "No, I do not agree"
    assert ask("We process your personal data as described in our privacy policy.").value == "I agree"
    unclear = ask("")
    assert unclear is None or unclear.value is None
