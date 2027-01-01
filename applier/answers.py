"""Answers that must be exactly right. Plain rules only: no AI writes or picks these.

Every rule returns the approved answer, or a reason to ask you. Nothing here guesses.
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class Field:
    id: str
    label: str
    kind: str              # text, long_text, file, choice, choices
    required: bool = False
    options: list = field(default_factory=list)
    number: bool = False   # the box only takes a number


@dataclass
class Answer:
    value: object = None   # None means leave blank
    source: str = ""       # where it came from, shown on the review page
    ask: str = ""          # set when you need to answer


BLANK = Answer(None, "left blank (optional)")

CONTACT = [
    (r"^(legal )?first name|^given name", "first_name"),
    (r"^(legal )?last name|^family name|^surname", "last_name"),
    (r"^(full |legal |your )*name$", "full_name"),
    (r"^e-?mail( address)?$", "email"),
    (r"^(mobile |cell )?phone( number)?$", "phone"),
    (r"^country$", "country"),
    (r"^(current )?location( \(city\))?$|^city$|^(current )?city,? (and )?state", "city"),
    (r"github.*\b(built|projects?|work)\b", "github"),
    (r"linkedin", "linkedin"),
    (r"^github|github (url|profile|link)", "github"),
    (r"^(what is your )?preferred (first )?name", "preferred_name"),
    (r"^where are you (currently )?(located|based)|^what is your (current )?location", "city"),
    (r"^(personal )?(website|portfolio)( url| link)?$", "website"),
]
EDUCATION = [
    (r"^(current )?(school|university|college)( name)?$|which (school|university|college)", "school"),
    (r"^(field of study|major|discipline)", "major"),
    (r"^degree( type)?$", "degree"),
    (r"\bgpa\b", "gpa"),
    (r"(expected |anticipated )?graduation (date|month|year)|when (do|will) you graduate", "graduation"),
]
PREFERENCES = [
    (r"^(?!.*\b(outside|abroad|international|countr)).*\b(open|willing|able) to relocat", "relocate"),
    (r"^what (months?|month\(s\)) (are|can|could) you (available )?(to )?start", "start_date"),
    (r"(earliest|available|desired|preferred).*start date|when (can|could) you start", "start_date"),
    (r"(desired|expected).*(pay|rate|salary|compensation)|(pay|salary|compensation) expectation", "pay"),
    (r"^how did you (first )?(hear|find|learn)", "how_heard"),
]
SELF_ID = r"\bgender|\brace\b|racial|ethnic|hispanic|latin[oax]\b|veteran|disabilit|sexual orientation|transgender|pronoun|lgbt"
DECLINE = r"declin|prefer not|(do not|don.?t) (wish|want) to|not to (say|answer|disclose)|choose not"
AI_WORDS = r"\b(ai|a\.i\.|artificial intelligence|chatgpt|llms?|generative|claude|automated tools?)\b"
NOT_ALLOWED = r"\b(without|not|never|avoid|refrain|prohibit\w*|\w+n['’]t)\b"
ABOUT_APPLYING = r"applying|application|answers?\b|responses|materials|cover letter|interview|assessment"
US = r"\b(u\.?s\.?a?|united states)(\b|$)"
OTHER_COUNTRY = r"\b(canada|uk|united kingdom|ireland|germany|france|india|singapore|australia|mexico|japan|netherlands|eu|european)\b"


def clean(label):
    return re.sub(r"\s+", " ", re.sub(r"[*✱]|\((required|optional)\)", "", label)).strip()


def pick(options, wanted):
    """The one option that matches, or None if it isn't clear."""
    def same(text):
        return text.strip().lower().replace("’", "'")
    want = same(wanted)
    exact = [o for o in options if same(o) == want]
    if len(exact) == 1:
        return exact[0]
    if want in ("yes", "no"):
        close = [o for o in options if re.match(rf"{want}\b", o.strip().lower())]
    else:
        close = [o for o in options if want in same(o)]
    return close[0] if len(close) == 1 else None


def give(field, value, source):
    if not value:
        return Answer(ask=f"your profile has no answer for this ({source})") if field.required else BLANK
    if field.options:
        # "Job board | Other" means: try Job board first, then Other
        option = next((o for o in (pick(field.options, v) for v in value.split("|")) if o), None)
        if option is None:
            return Answer(source=source, ask=f"none of the choices clearly matches your saved answer ({source})")
        value = [option] if field.kind == "choices" else option
    elif isinstance(value, str):
        value = value.split("|")[0].strip()
    return Answer(value, source)


def work_rights(text, facts):
    """Work authorization and sponsorship. Wording that flips the meaning goes to you."""
    text = re.sub(r"\((e\.g\.?|for example|such as|including|i\.e\.?)[^)]*\)", "", text)
    asks_sponsor = re.search(r"sponsor", text)
    asks_right = re.search(r"(authori[sz]ed|eligible|legally able|legal right|right|permitted|authori[sz]ation) (to|for)( legally)? (work|employment)"
                           r"|work authori[sz]ation|legally work", text)
    if not asks_sponsor and not asks_right:
        return None
    if len(text) > 260 or not re.match(r"(as of today.s date, )?(are|do|does|will|can|could|would) you\b|u\.?s\.? work auth", text):
        return "", "a notice or an unusual question"
    if re.search(r"restriction|limitation|\b(cpt|opt)\b(?!.*without)", text):
        return "", "depends on your visa details"
    if re.search(OTHER_COUNTRY, text):
        return "", "work rights in another country"
    if re.search(r"\b(not|unable|aren.t|isn.t|cannot|can.t|don.t|won.t)\b", text):
        return "", "worded as a negative"
    plain_text = re.sub(r"employment visa status|in which|visa status", "", text)
    if re.search(r"\b(citizen|permanent resident|green card|visa type|which|what|explain|describe|if (yes|so|no))\b", plain_text):
        return "", "asks for more detail than yes or no"
    right, sponsor = facts.get("authorized_us", ""), facts.get("needs_sponsorship", "")
    without = re.search(r"without\b.{0,60}sponsor", text)
    if without:
        if not right or not sponsor:
            return "", "facts.authorized_us and facts.needs_sponsorship"
        return ("Yes" if right == "Yes" and sponsor == "No" else "No"), "facts.authorized_us + facts.needs_sponsorship"
    if asks_sponsor and asks_right and not re.search(r"(require|need).{0,80}sponsor", text):
        return "", "mixes two questions"
    if asks_sponsor:
        if not re.search(r"(require|need|sponsor you)", text):
            return "", "unusual sponsorship wording"
        # "Are you authorized to work, and will you need sponsorship?" is two questions with one answer box
        if re.search(r"^(are|do) you (legally |currently )*(authori|eligible|have)", text):
            return "", "mixes two questions"
        if sponsor == "Yes" and "future" not in text:
            return "", "asks only about right now"
        return sponsor, "facts.needs_sponsorship"
    if not re.search(US, text) and not re.search(r"country (in which|where)|this (country|location)", text):
        return "", "doesn't say which country"
    return right, "facts.authorized_us"


def lowest_hourly(posting):
    """The lowest hourly rate the posting lists, or an empty string if it isn't clear."""
    text, rates = re.sub(r"\s+", " ", posting), []
    for found in re.finditer(r"\$\s?(\d{2,3}(?:\.\d{1,2})?)(?![\d,.]*\d)(?!\s?(?:k|m|b|million|billion)\b)", text, re.I):
        before, after = text[max(0, found.start() - 60): found.start()].lower(), text[found.end(): found.end() + 40].lower()
        hourly = re.search(r"hour|/ ?hr|p/h|per hr", before + after) or re.search(r"compensation|pay (rate|range)|\brate\b|wage", before)
        other = re.search(r"stipend|meal|lunch|bonus|allowance|reimburs|credit|gift", before[-30:] + after[:25].split("$")[0]) or re.match(r"[^$]{0,12}(day|week|month|year|annual)", after)
        if hourly and not other and 10 <= float(found[1]) <= 150:
            rates.append(float(found[1]))
    return f"{min(rates):.2f}".removesuffix(".00") if rates else ""


def in_range(options, amount):
    """The choice whose range holds the amount, like "$40,000-$50,000"."""
    for option in options:
        ends = [float(n.replace(",", "")) * (1000 if k else 1) for n, k in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s?(k\b)?", option.lower())]
        if len(ends) == 2 and ends[0] <= amount <= ends[1] or len(ends) == 1 and re.search(r"\+|over|more|above", option.lower()) and amount >= ends[0]:
            return option
    return None


def start_answer(field, given, start):
    """When the form lists months, every one from your start date on works."""
    if not field.options or not given.ask:
        return given
    day = month(start)
    later = [o for o in field.options if day and month(o) and month(o) >= day]
    if not later:
        return Answer(ask="none of these months fit your start date")
    return Answer(later if field.kind == "choices" else later[0], "on or after your start date")


def month(text):
    found = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b.*?\b(20\d\d)\b", text.lower())
    return (int(found[2]), ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(found[1])) if found else None


def start_for(term, wants, today=None):
    """Your start date for a term. Without a year, the next one coming up."""
    dates = wants.get("start_dates", {})
    if not dates or not term:
        return wants.get("start_date", "")
    if term in dates:
        return dates[term]
    today = (today or date.today())
    coming = [d for name, d in dates.items() if name.split()[0] == term and datetime.strptime(d, "%B %d, %Y").date() >= today]
    return min(coming, key=lambda d: datetime.strptime(d, "%B %d, %Y"), default="")


def settle(field, given, profile, posting, term):
    """Some saved answers depend on the job: pay, start month, and when you have to be done."""
    if given.source == "preferences.pay":
        return pay_answer(field, given, posting)
    if given.source == "preferences.start_date":
        start = start_for(term, profile["preferences"])
        if not start:
            return Answer(ask="no start date saved for this term")
        return start_answer(field, given, start) if field.options else Answer(start, f"start date for {term or 'any term'}")
    if given.source == "preferences.end_date" and not term.startswith("summer"):
        return Answer(ask="your saved end date is for summer, and this may be another term")
    return given


def pay_answer(field, given, posting):
    """Keeps "Open" where words are fine. Where a number is needed, gives the lowest rate in the posting."""
    label = field.label.lower()
    if field.options and given.ask and not re.search(r"month|week", field.label.lower()):
        rate = lowest_hourly(posting)
        yearly = "," in " ".join(field.options) or re.search(r"\d\s?k\b", " ".join(field.options).lower())
        option = rate and in_range(field.options, float(rate) * (2080 if yearly else 1))
        return Answer(option, "lowest rate in the posting" + (", as a full year" if yearly else "")) if option else given
    if field.options or not given.value or re.search(r"\d", str(given.value)):
        return given
    if not field.number and not re.search(r"hourly|per hour|\bnumber|numeric|\$|\busd\b|amount|how much", label):
        return given
    if re.search(r"annual|year|month|week|salary", label) and not re.search(r"hour", label):
        return Answer(ask="wants a pay number that isn't hourly")
    rate = lowest_hourly(posting)
    return Answer(rate, "lowest hourly rate in the posting") if rate else Answer(ask="wants a pay number, and the posting doesn't give a clear hourly rate")


def citizens_only(posting, facts):
    """True when a posting says it needs a US citizen and the profile says you aren't one."""
    if facts.get("us_citizen") != "No":
        return False
    text = re.sub(r"\s+", " ", posting.lower())
    us = r"(u\.?s\.?|united states)"
    for found in re.finditer(rf"(must|required to) (be|have|hold|possess) (an? )?(\w+ )?{us} citizen(s|ship)?\b"
                             rf"|{us} citizenship (is |status is )?(required|a must)|{us} citizens only|(requires?|requirement:?) {us} citizenship", text):
        near = text[max(0, found.start() - 80): found.end() + 120]
        if not re.search(r"permanent resid|green card|u\.?s\.? persons?|\bnot (required|need)", near):
            return True
    return False


def from_rules(field, profile, store, company=""):
    """An Answer when a rule covers this field, or None when it needs reading."""
    label = clean(field.label)
    text = label.lower()

    saved = store.saved_answer(label)
    if saved is not None:
        return give(field, saved, "an answer you saved")

    if field.kind == "file":
        return None if re.search(r"resume|cv\b", text) else (
            Answer(ask="wants a file") if field.required else BLANK)

    contact, facts = profile.get("contact", {}), profile.get("facts", {})
    contact = {**contact, "preferred_name": contact.get("preferred_name") or contact.get("first_name", ""),
               "full_name": f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip()}
    studying = re.search(r"^are you (currently )?(pursuing|enrolled in|working toward|studying)( an?)? .*degree in (.+)", text)
    if studying and not re.search(r"master|phd|doctora|graduate degree|\bnot\b", text):
        major = profile.get("education", {}).get("major", "").lower()
        return give(field, "Yes", "education.major") if major and major in studying[4] else Answer(ask="asks about your major")
    for rules, section, values in ((CONTACT, "contact", contact), (EDUCATION, "education", profile.get("education", {})),
                                   (PREFERENCES, "preferences", profile.get("preferences", {}))):
        for pattern, key in rules:
            if re.search(pattern, text) and len(text) < 110:
                return give(field, values.get(key, ""), f"{section}.{key}")

    if re.search(SELF_ID, text):
        if field.options:
            option = next((o for o in field.options if re.search(DECLINE, o.lower())), None)
            if option:
                return Answer([option] if field.kind == "choices" else option, "declined to self-identify")
        return Answer(ask="asks about personal background") if field.required else BLANK

    rights = work_rights(text, facts)
    if rights:
        value, source = rights
        if value:
            return give(field, value, source)
        return Answer(ask=f"work rights: {source}")
    if re.search(r"\bcitizen", text):
        if re.search(r"^are you a (u\.?s\.?|united states) citizen\??$", text):
            return give(field, facts.get("us_citizen", ""), "facts.us_citizen")
        if re.search(r"^are you a (u\.?s\.?|united states) citizen or (a )?((u\.?s\.?|lawful) )?permanent resident\??$", text):
            both = (facts.get("us_citizen", ""), facts.get("permanent_resident", ""))
            return give(field, "Yes" if "Yes" in both else "No" if both == ("No", "No") else "", "facts.us_citizen + facts.permanent_resident")
        if re.match(r"are you (one|any) of the following", text) and "permanent resident" in text and not re.search(r"\bnot\b|belarus|iran|syria|cuba", text):
            return give(field, "Yes" if "Yes" in (facts.get("us_citizen"), facts.get("permanent_resident")) else "", "facts.us_citizen + facts.permanent_resident")
        return Answer(ask="asks about citizenship")
    if re.search(r"clearance|export control|itar|criminal|convicted|non-?compete|drug (test|screen)", text):
        return Answer(ask="legal or background question")
    if re.search(r"(at least|over|are you) 18", text):
        return give(field, facts.get("over_18", ""), "facts.over_18")
    if re.search(r"(previously|ever|before|former).{0,40}(work|employ|intern)", text) and \
            (company and company.lower() in text or re.search(r"\b(us|here|this company)\b", text)):
        return give(field, facts.get("worked_here_before", ""), "facts.worked_here_before")
    if re.search(r"\b(in compliance with|certify|acknowledge|consent|i agree|agree to|attest|confirm that|signature|privacy)\b", text):
        return Answer(ask="you have to agree to this yourself") if field.required else BLANK
    if re.search(r"\b(use|used|using|help|assist\w*)\b.{0,60}\b(ai|chatgpt|llms?|automat\w+)\b.{0,80}\b(this|your|these|the) (application|answers?|questions|responses)", text):
        return Answer(ask="asks how this application was written")
    if not field.required:
        return BLANK
    return None


def bans_ai(text):
    """Applications that ask for no AI help go to you in full."""
    return any(re.search(AI_WORDS, part) and re.search(NOT_ALLOWED, part) and re.search(ABOUT_APPLYING, part)
               for part in re.split(r"(?<=[.!?])\s+|\n", text.lower()))
