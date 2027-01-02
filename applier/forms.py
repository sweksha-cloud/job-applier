"""Reads and fills application forms in a normal browser. It never tries to hide or get past a bot check."""
import json
import re
from contextlib import contextmanager

from playwright.sync_api import Error as PageError

from .answers import Field, clean

READY = {"greenhouse": "#first_name", "lever": "input[name=name]", "ashby": "#_systemfield_name"}
SUBMIT = {"greenhouse": "button[type=submit]:has-text('Submit')", "lever": "#btn-submit", "ashby": "button:has-text('Submit Application')"}
THANKS = r"thank you for (applying|submitting your application|your (application|interest))|application (was |has been )?(successfully )?(submitted|received)|we.ve received your application"

# Returns every visible question once, grouped by its box on the page.
READ = r"""(site) => {
  const seen = new Set(), out = [];
  const text = e => (e ? e.innerText : '').replace(/\s+/g, ' ').trim();
  const box = {greenhouse: '.field-wrapper, .select, .input-wrapper, .text-input-wrapper, .file-upload, fieldset', lever: '.application-question', ashby: '[class*=fieldEntry], fieldset'}[site];
  const uuid = '[0-9a-f]{8}-[0-9a-f-]{27}';
  // Ashby puts a new random code in front of some ids on every load, so drop it
  const steady = t => t.replace(new RegExp('^' + uuid + '_(?=.)'), '').replace(/-labeled-(checkbox|radio)-\d+$/, '');
  for (const e of document.querySelectorAll('input, textarea, select')) {
    if (e.type === 'hidden' || e.type === 'search' || /captcha/i.test(e.name + e.id)) continue;
    const wrap = e.closest(box);
    const yesNo = wrap && site === 'ashby' && e.type === 'checkbox' ? [...wrap.querySelectorAll('button')].map(text).filter(Boolean) : [];
    if (!yesNo.length && e.type !== 'file' && e.offsetParent === null) continue;
    if (site === 'greenhouse' && !e.id && !e.name) continue;
    if (site === 'ashby' && e.type === 'file' && !e.id) continue;
    const group = e.type === 'radio' || e.type === 'checkbox';
    const id = steady(group && !/-labeled-checkbox-/.test(e.id) ? e.name : e.id || e.name);
    if (!id) continue;
    e.setAttribute('data-applier', id);
    if (seen.has(id)) continue;
    seen.add(id);
    const same = [...document.querySelectorAll('input')].filter(x => x.type === e.type && steady(/-labeled-checkbox-/.test(x.id) ? x.id : x.name) === id);
    const own = e.labels && e.labels[0] ? text(e.labels[0]) : e.getAttribute('aria-label') || '';
    let label = own, options = [], required = e.required || e.getAttribute('aria-required') === 'true';
    if (group) {
      const title = wrap && wrap.querySelector('legend, .application-label, label[class*=heading], label[class*=title], label[class*=question]');
      label = text(title) || text(wrap).split('?')[0];
      options = yesNo.length ? yesNo : same.map(x => x.labels && x.labels[0] ? text(x.labels[0]) : x.value);
      const head = wrap && wrap.querySelector('label[class*=required], legend[class*=required]');
      required = required || same.some(x => x.required) || !!head || /[*✱]/.test(label);
    } else if (e.tagName === 'SELECT') options = [...e.options].map(o => o.text).filter(t => t && !/^select/i.test(t));
    if (e.type === 'file') {
      const title = wrap && wrap.querySelector('label, .label, .upload-label, [id$=label]');
      label = /resume/i.test(e.id + e.name) ? 'Resume' : /cover/i.test(e.id + e.name) ? 'Cover letter' : text(title) || own;
      required = required || (wrap && wrap.getAttribute('aria-required') === 'true') || /^resume[^a-z]*[*✱]/i.test(text(wrap));
    }
    const heading = wrap && wrap.querySelector('.application-label');
    if (!group && e.type !== 'file' && heading) label = text(heading);
    required = required || /[*✱]\s*$/.test(own) || /[*✱]\s*$/.test(label);
    const under = wrap && wrap.querySelector('[class*=question-description], .question-description');
    out.push({id, label, options, required, note: text(under).slice(0, 1500), number: e.type === 'number' || ['numeric', 'decimal'].includes(e.inputMode),
      combo: e.getAttribute('role') === 'combobox', place: e.id === 'location-input', yesNo: yesNo.length > 0,
      kind: e.type === 'file' ? 'file' : e.type === 'checkbox' && !yesNo.length ? 'choices'
        : group || e.tagName === 'SELECT' || e.getAttribute('role') === 'combobox' ? 'choice' : e.tagName === 'TEXTAREA' ? 'long_text' : 'text'});
  }
  return out;
}"""


CODE = "the site emailed you a code to prove you're human"


class NeedsPerson(Exception):
    pass


@contextmanager
def browser_page(show=False):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not show)
        try:
            yield browser.new_page(no_viewport=True) if show else browser.new_page(viewport={"width": 1100, "height": 1400})
        finally:
            browser.close()


def open_form(page, job):
    page.goto(job["url"], wait_until="domcontentloaded", timeout=45000)
    try:
        page.wait_for_selector(READY[job["site"]], timeout=20000)
    except Exception:
        raise NeedsPerson("the form didn't load (closed, moved, or needs a login)")
    page.wait_for_timeout(1000)


def block_sending(page):
    """Practice mode: the page can load things but can't send anything, not even a draft or a file."""
    page.route("**/*", lambda route: route.continue_() if route.request.method in ("GET", "HEAD", "OPTIONS") else route.abort())


def allow_sending(page):
    page.unroute("**/*")


def read_fields(page, site, known_options=None):
    fields = []
    for raw in page.evaluate(READ, site):
        options = raw["options"] or (known_options or {}).get(raw["id"], [])
        field = Field(raw["id"], clean(raw["label"]), raw["kind"], raw["required"], options, raw["number"])
        field.note = raw.get("note", "")
        if raw["combo"] and not options:
            field.kind = "text"
        field.combo, field.yes_no, field.place = raw["combo"], raw["yesNo"], raw["place"]
        fields.append(field)
    return fields


def _find(page, field_id):
    return page.locator(f"[data-applier={json.dumps(field_id)}]")


def _choose(page, box, field, value):
    """Type into a dropdown, then click the option whose text matches."""
    box.click()
    box.fill(value[:60])
    options = page.locator("[role=option]:visible")
    try:
        options.first.wait_for(timeout=6000)
    except Exception:
        raise NeedsPerson(f"no choices appeared for: {field.label}")
    texts = [t.strip() for t in options.all_inner_texts()]
    same = [i for i, t in enumerate(texts) if t.lower() == value.lower()]
    if not same and not field.options:
        same = [i for i, t in enumerate(texts) if t.lower().startswith(value.lower())][:1]
    if not same:
        raise NeedsPerson(f"couldn't pick '{value}' for: {field.label}")
    options.nth(same[0]).click()


STATES = dict(pair.split(":") for pair in (
    "alabama:al,alaska:ak,arizona:az,arkansas:ar,california:ca,colorado:co,connecticut:ct,delaware:de,florida:fl,georgia:ga,hawaii:hi,idaho:id,"
    "illinois:il,indiana:in,iowa:ia,kansas:ks,kentucky:ky,louisiana:la,maine:me,maryland:md,massachusetts:ma,michigan:mi,minnesota:mn,mississippi:ms,"
    "missouri:mo,montana:mt,nebraska:ne,nevada:nv,new hampshire:nh,new jersey:nj,new mexico:nm,new york:ny,north carolina:nc,north dakota:nd,ohio:oh,"
    "oklahoma:ok,oregon:or,pennsylvania:pa,rhode island:ri,south carolina:sc,south dakota:sd,tennessee:tn,texas:tx,utah:ut,vermont:vt,virginia:va,"
    "washington:wa,west virginia:wv,wisconsin:wi,wyoming:wy").split(","))


def _choose_place(page, box, field, value):
    """Lever's location box only keeps a place picked from its own list."""
    city, _, state = [part.strip().lower() for part in value.partition(",")]
    box.click()
    box.press_sequentially(city, delay=40)
    results = page.locator(".dropdown-location")
    try:
        results.first.wait_for(timeout=8000)
    except Exception:
        results = page.locator("#no-such-place")
    for result in results.all():
        if result.inner_text().strip().lower().startswith(f"{city}, {STATES.get(state, state)}, usa"):
            return result.click()
    if field.required:
        raise NeedsPerson(f"couldn't find your city in the list for: {field.label}")
    box.fill("")


def fill(page, job, fields, answers):
    for field in fields:
        value = answers.get(field.id)
        if value in (None, "", []):
            continue
        spot = _find(page, field.id)
        if field.kind == "file":
            spot.first.set_input_files(value)
            page.wait_for_timeout(1500)
        elif field.yes_no:
            spot.first.locator("xpath=ancestor::*[contains(@class,'fieldEntry')][1]").get_by_role("button", name=value, exact=True).click()
        elif field.place:
            _choose_place(page, spot.first, field, value)
        elif field.combo:
            _choose(page, spot.first, field, value)
        elif field.kind in ("choice", "choices") and spot.first.evaluate("e => e.tagName") == "SELECT":
            spot.first.select_option(label=value, force=True)
        elif field.kind in ("choice", "choices"):
            for want in value if isinstance(value, list) else [value]:
                spot.nth(field.options.index(want)).check(force=True)
        else:
            spot.first.fill(str(value))


def read_back(page, fields, answers):
    """Fields whose value on the page isn't what we meant to enter."""
    wrong = []
    for field in fields:
        value = answers.get(field.id)
        if value in (None, "", []) or field.kind == "file" or field.yes_no or field.place:
            continue
        spot = _find(page, field.id)
        if field.combo:
            shown = spot.first.evaluate("e => (e.closest('.select__control') || e.parentElement.parentElement).innerText")
            # the country box shows only "+1" once a country is picked, so any picked value counts there
            good = str(value).lower() in shown.lower() if field.options else bool(shown.strip())
        elif field.kind in ("choice", "choices") and field.options and spot.first.evaluate("e => e.tagName") != "SELECT":
            wants = value if isinstance(value, list) else [value]
            good = all(spot.nth(field.options.index(w)).is_checked() for w in wants)
        elif field.kind == "choice":
            good = spot.first.evaluate("e => e.options[e.selectedIndex].text") == value
        else:
            digits = re.sub(r"\D", "", str(value))
            shown = spot.first.input_value()
            good = shown == str(value) or (field.label.lower().startswith("phone") and re.sub(r"\D", "", shown).endswith(digits[-10:]))
        if not good:
            wrong.append(field.label)
    return wrong


def challenge(page):
    """True when a bot check is showing a puzzle. The small invisible badge doesn't count."""
    for frame in page.locator("iframe[src*='bframe'], iframe[src*='hcaptcha'], iframe[title*='challenge']").all():
        box = frame.bounding_box()
        if frame.is_visible() and box and box["width"] > 250 and box["height"] > 250:
            return True
    return False


def thanked(page):
    return bool(re.search(THANKS, page.locator("body").inner_text(), re.I) or re.search(r"/(thanks|confirmation)", page.url))


def typed(page):
    """How many boxes that weren't on the form before have something in them, like the one for the code."""
    return page.evaluate("[...document.querySelectorAll('input:not([data-applier])')].filter(e => e.offsetParent && !['checkbox', 'radio', 'file'].includes(e.type) && e.value).length")


def wait_for_person(page, minutes=10):
    """You type the code and press submit. This only watches for the thank-you page."""
    started, touched = typed(page), False
    for _ in range(int(minutes * 60)):
        try:
            page.wait_for_timeout(1000)
            if thanked(page):
                return "submitted", ""
            touched = touched or typed(page) > started
        except PageError:
            if page.is_closed():
                break   # anything else is the page changing, so look again
    if touched:
        return "unsure", "you entered the code, but no confirmation message was seen"
    raise NeedsPerson(CODE)


def submit(page, site, person=False):
    """Press submit once. "submitted" only when the site says so."""
    if challenge(page):
        raise NeedsPerson("a bot check is showing")
    page.wait_for_timeout(4000)   # let the resume finish uploading
    if re.search(r"failed to upload|upload failed", page.locator("body").inner_text(), re.I):
        raise NeedsPerson("the resume didn't upload")
    page.locator(SUBMIT[site]).last.click()
    for _ in range(20):
        page.wait_for_timeout(1000)
        if challenge(page):
            return "unsure", "a bot check appeared after pressing submit"
        body = page.locator("body").inner_text()
        if thanked(page):
            return "submitted", ""
        if re.search(r"verification code was sent .{0,120}to submit your application", body, re.I | re.S):
            # the site says it isn't submitted until you type the code
            if person:
                print("  Type the code from your email into the window, then press submit there.", flush=True)
                return wait_for_person(page)
            raise NeedsPerson(CODE)
    return "unsure", "no confirmation message appeared"
