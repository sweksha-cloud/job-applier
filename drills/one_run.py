"""One real run against the fake job site in run.py, set up to die at a chosen moment."""
import os
import signal
import sys

from applier import forms, jobs, ops, pipeline
from applier.llm import AI, AIError
from applier.settings import Settings
from applier.store import Store

home, site, moment = sys.argv[1:]
assert site.startswith("http://127.0.0.1:")
CHOICES = {"question_1": ["Yes", "No"], "question_2": ["Yes", "No"]}
jobs.find = lambda rules, rows=None, others=None: ([], {})
jobs.greenhouse_options = lambda job: CHOICES
jobs.description = lambda job: "A software internship."


def die(*_):
    os.kill(os.getpid(), signal.SIGKILL)


class Down:
    model = "down"

    def ask(self, *_):
        raise AIError("no reply")


claim, submit = Store.claim, forms.submit
if moment == "before the claim":
    Store.claim = die
elif moment == "after the claim":
    Store.claim = lambda *a: claim(*a) and die()
elif moment == "after the reply":
    forms.submit = lambda *a: submit(*a) and die()

settings = Settings(home)
store = Store(settings.data / "applier.db")
if moment == "seed":
    answers = {"First Name": "Ada", "Last Name": "Park", "Email": "ada@example.com", "Phone": "408-555-0100", "Country": "United States", "Resume": f"{home}/resume.pdf",
               "Tell us about a project you built.": "A garden bot.", "Are you authorized to work in the United States?": "Yes", "Will you require Acme to sponsor you now or in the future?": "No"}
    job = {"key": "greenhouse:1", "company": "Acme", "title": "Intern", "url": site, "role": "SWE", "site": "greenhouse"}
    with forms.browser_page() as page:
        forms.open_form(page, job)
        fields = [{"id": f.id, "label": f.label, "options": f.options, "value": answers.get(f.label)} for f in forms.read_fields(page, "greenhouse", CHOICES)]
    store.add(job)
    store.set(job["key"], "ready", "", {"fields": fields, "fit": {"fit": "good"}})
elif moment == "AI down":
    for i in range(5):
        store.add({"key": f"greenhouse:{i + 10}", "company": f"C{i}", "title": "Intern", "url": site, "role": "SWE", "site": "greenhouse"})
    try:
        with ops.recorded(store, settings.data, print):
            pipeline.run(settings, store, AI(Down()), None)
    except pipeline.Stopped as stop:
        print("stopped:", stop)
else:
    if moment == "when the site gets it":
        # the fake site kills this process the moment the application arrives
        (settings.data / "kill").write_text(str(os.getpid()))
    with ops.recorded(store, settings.data, print) as result:
        result.update(pipeline.run(settings, store, None, None))
