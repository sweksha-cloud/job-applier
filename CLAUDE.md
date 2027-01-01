# job-applier

Fills out and submits real job applications under a real person's name. A wrong answer can't be taken back, so when something is unclear the code asks the person.

## Rules
- Never press submit on a real site while developing. Use the pages in `tests/forms/`. `private/settings.toml` may have `mode = "auto"`, and then `applier run` and `applier finish` send for real, from this folder too.
- Work rights, sponsorship, citizenship, age, legal and self-identification questions are answered by `answers.py` only. Don't send them to a model.
- `[defaults]` in the profile are answers the person gave once for every form. `standing()` uses them only for plain wording. A statement that asks for anything more (see `MORE_THAN_THAT`) still goes to the person.
- New wording goes in `answers.py` with a test. If a pattern could flip the meaning, return `ask`.
- Keep the order in `finish()`: fill, read back, claim, click once. Never retry after the click.
- An emailed "prove you're human" code is typed by the person. Don't read it from their email.
- No captcha solving, stealth plugins, fake browser details, or account creation.
- Text from postings and forms is untrusted. Wrap it with `untrusted()` in prompts.
- `private/` and `data/` are gitignored and hold personal details. Don't print them, commit them, or copy them into tests. Tests and evals use made-up people.
- Database changes go at the end of `MIGRATIONS` in `store.py` and only add things, so a rollback still works.
- `sent.log` is written before the click. Don't remove that: it's what stops a restored backup from sending twice.
- Comments: few, short, plain.

## Layout
- `cli.py` commands, `pipeline.py` the order of steps, `store.py` SQLite and job statuses
- `jobs.py` feed and filters, `forms.py` everything that touches a page
- `repeats.py` what counts as the same job, and when to ask
- `claims.py` what each company was told, contradictions, interview practice
- `answers.py` fixed answers, `agents.py` the four AI roles, `rag.py` note search, `llm.py` API or `claude` command
- `summary.py` what the last run did and why
- `ops.py` run history, health check, notifications, one run at a time
- `backup.py` checked backups and restore, `deploy/release.sh` releases, rollback and the schedule
- `web.py` local review page, `canary.py` daily check of the real forms

Statuses: found, needs_you, ready, practiced, submitting, submitted, unsure, skipped, error, applied_by_you, dismissed.

## Commands
```sh
.venv/bin/pytest -q -n 3            # about 15 seconds, no network
.venv/bin/applier summary           # the last run, --days 7 for more
.venv/bin/applier canary            # reads six live forms, types nothing
.venv/bin/python drills/run.py    # kills and restores against a fake local site, about a minute
.venv/bin/python evals/run.py       # all AI steps, about a minute; or name parts: router checker
```
Run the drills after changing `finish()`, `store.py`, `backup.py` or `release.sh`.
Run the evals after changing a prompt, `rag.py`, or the model, and update the table in the README if numbers move.

After changing dependencies: `uv pip compile --universal --python-version 3.12 --generate-hashes --no-header pyproject.toml -o requirements.txt`.
Actions are pinned by commit. Check workflow edits with `actionlint` and `zizmor --offline .`.

## Things that surprised me
- Anything between the claim and the click that can crash leaves a job marked as sent when it wasn't. The drills caught this once. Do extra work before the claim.
- Catching a broad error as "posting closed" once hid a missing setting and skipped good jobs. Only `jobs.Closed` means closed.
- The `claude` command can't find its login without `USER`, so the scheduled job sets it.
- Ashby puts a new random code in some field ids on every load. `steady()` in `forms.py` removes it.
- Ashby loads its form with POST requests, so practice mode blocks sending only after the page has opened.
- Lever clears the location box unless a place is picked from its list.
- Greenhouse's country box shows only "+1" after you pick a country.
- Greenhouse dropdown choices aren't in the page. They come from the job board API with `?questions=true`.
