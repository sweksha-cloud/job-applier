# job-applier

Finds internships, fills out the real application forms, and submits them. It runs on my Mac and only uses answers I approved.

I built it because most of an application is the same 15 answers typed into a slightly different form. The risky part is the rest: work authorization questions with tricky wording, and essays where an AI will happily invent experience you don't have. Most of the code is about those two problems.

## How it works

```mermaid
flowchart LR
  feed[Job feed] --> rules[Your filters] --> matcher[Matcher agent]
  matcher --> read[Read the form]
  read --> fixed[Fixed answers<br/>no AI]
  read --> router[Router agent]
  router --> search[Search your notes] --> writer[Writer agent]
  writer --> quotes[Quote check<br/>no AI] --> checker[Checker agent]
  checker -- problem: one rewrite --> writer
  fixed --> review[Review page]
  checker --> review
  review --> fill[Fill, read back, submit once]
```

- **Fixed answers.** Contact details, work authorization, sponsorship and age come straight from a file you fill in. The AI never writes them. If the wording is unusual, the question goes to you.
- **Written answers.** The router looks at your note headings and picks what to search for. The writer has to attach an exact quote to every claim. Plain code checks that each quote exists and that every number is in one, then a second AI looks for anything exaggerated.
- **Submitting.** The job is marked before the click, so a crash can't send it twice. It only counts as sent if the site says so. Otherwise it's listed under "Check these" and never retried.

- **Sending on its own.** In auto mode it works through new jobs until it has sent the day's limit. Only good matches with nothing left to ask go out. A blocked one is saved with its answers and the next one gets its place.

**Repeats.** Companies post the same internship every term, and some leave one up all year, so "never apply twice" isn't quite right.

| The new posting is | What happens |
|---|---|
| The same role and term, even with a new link or wording | Skipped |
| The same role in another term | Treated as new |
| The same role with no term listed, less than six months after applying | Skipped |
| The same, after six months | Asks me, with the date I applied |
| Close to one I applied to, like another team | Asks me |
| The fourth at one company in six months, or over a limit the posting states | Asks me |

The numbers are `again_after_days` and `ask_after_per_company` in `settings.toml`. My start date also depends on the term.

**What each company was told.** Every application keeps its answers, the quotes behind them, and the resume that was sent.

- Before a new one goes out, it's compared with your resume and with earlier applications. If one says a project cut costs by 30% and another says 45%, it stops and shows you both lines.
- When you get an interview, `applier interview NAME` asks about the specific things you told that company. Type an answer and it points out anything that clashes with your application.

It works with Greenhouse, Lever and Ashby. It doesn't create accounts, solve captchas, or hide that it's a browser. If a site emails a code to check that you're human, a window stays open for you to type it in. If a posting asks for no AI help, that application is left to you.

## Set up

You need Python 3.12 and either a Claude API key or the `claude` command, signed in.

```sh
git clone https://github.com/sweksha-cloud/job-applier && cd job-applier
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
mkdir -p private && cp profile.example.toml private/profile.toml
echo "~/path/to/project-notes.md" > private/notes.txt
```

1. Fill in `private/profile.toml`: your contact details, work authorization, start dates, and the path to each resume. `[defaults]` holds answers you'd otherwise repeat on every form, like agreeing to a privacy notice. Git ignores this folder.
2. List your project notes in `private/notes.txt`, one file per line. Written answers only use these.
3. Choose roles and limits in `settings.toml`.
4. For the API, run `ant auth login` or set `ANTHROPIC_API_KEY` ([ant CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)). Skip this if you use the `claude` command.
5. Check it. The first command lists anything still blank:

```sh
.venv/bin/applier check
.venv/bin/applier index
```

## Run it

Run these from the project folder, whenever you like.

**1. Start a run.** It finds jobs, fills out the forms and stops at the daily limit.

```sh
.venv/bin/applier run               # add --limit 3 for only three jobs, --show to watch the browser
```

**2. Answer what it couldn't.** Leave this running and open http://127.0.0.1:8787/waiting. Every open question and draft is on that one page. Press Ctrl+C to close it.

```sh
.venv/bin/applier web
```

**3. Send those.** Press "Save and send now" on that page, or run this. Each form opens in a window, so you can type in a code if the site emails you one.

```sh
.venv/bin/applier finish
```

It starts in **practice mode**: forms get filled in and a screenshot is saved, but nothing can be sent. When you trust it, put this in `private/settings.toml`, and runs will submit for real:

```toml
[run]
mode = "auto"
```

Anything in that file wins over `settings.toml`.

| Other commands | |
|---|---|
| `.venv/bin/applier find` | Lists matching jobs and does nothing else |
| `.venv/bin/applier summary` | What the last run sent, what it didn't, and why. `--days 7` covers a week |
| `.venv/bin/applier status` | Counts, recent runs and AI usage |
| `.venv/bin/applier ask "Tell us about a hard bug"` | Tries one question against your notes |
| `.venv/bin/applier interview Acme` | Practice questions on what you told Acme. `--list` just prints them |
| `.venv/bin/applier pause` | Stops all runs until `.venv/bin/applier resume` |

### Run it every day

Nothing runs by itself until you turn this on. If the Mac is asleep or off at 10:00, it runs when you next open it or log in, once a day at most.

```sh
deploy/release.sh             # tests this code, tries it on a copy of your history, then switches to it
deploy/release.sh schedule    # runs at 10:00 or later that day, and checks at 18:00
deploy/release.sh rollback    # back to the version before
```

After each daily run, a summary opens in your browser with a link to whatever is waiting for you. It also lists jobs that fit your rules but are on sites this can't fill out, so you can apply to those yourself.

The daily run uses a released copy, so half-finished edits in this folder can't touch it.

A run can't overlap with another one, stops after three failures in a row, and shows a Mac notification if it fails or needs answers. `.venv/bin/applier health` says what's wrong and exits with 1, so other tools can watch it. `.venv/bin/applier status` lists recent runs.

To stop: `deploy/release.sh unschedule`.

Your history is backed up before every run, and each copy is opened and checked. `.venv/bin/applier restore` goes back to the newest good one. Every send is also written to `data/sent.log` first, so a restored backup can't cause a second application.

If more than 5% of recent jobs go wrong (counted from ten jobs up), it keeps preparing applications but stops sending until you run `.venv/bin/applier resume`. The review page has a Reliability view with the numbers.

## How well it does

`python evals/run.py` runs everything against a made-up student. Results from December 31, 2026 and January 1, 2027 with Claude Opus 5.6:

| Step | Result |
|---|---|
| Right note in the top 3, keyword search on the question alone | 5 of 12 |
| Same, with embeddings added | 8 of 12 |
| Same, keyword search with the router's searches | 11 of 12 |
| Questions sorted correctly | 12 of 12 |
| Job fit judged correctly | 7 of 7 |
| False claims caught by the checker | 5 of 5 |
| Questions answered or declined correctly | 6 of 6 |
| Contradictions with the resume or an earlier application caught | 8 of 8 |
| Matching answers left alone | 8 of 8 |

These sets are small and I wrote them myself, so read them as a check that nothing is broken, not as an accuracy rate. The search result is why embeddings are off by default: letting the router see the note headings helped more, with nothing extra to install.

## Keeping it working

Job sites change their pages without notice. A GitHub Action opens a few real forms every morning without typing anything, and opens an issue if the code can't read them.

Every push also runs the tests, a secret scan, a check for packages with known vulnerabilities, and linters for the code and the workflows. Packages and Actions are pinned to exact versions, and Dependabot suggests updates after a week's wait.

### Breaking it on purpose

`python drills/run.py` starts a fake job site on this computer, runs the applier against it, and kills the program at bad moments. It counts what the site really received.

| What goes wrong | Result |
|---|---|
| Dies just before marking the job | Sent once, on the next run |
| Dies after marking it, before the click | Not sent, and listed for me to check |
| Dies the moment the site gets it | Sent once, never retried, listed for me to check |
| Dies before saving the confirmation | Sent once, never retried, listed for me to check |
| Two runs start together | One is refused, sent once |
| The history file is damaged after sending | `.venv/bin/applier restore` brings back a backup, and the job it had forgotten isn't sent again |
| The AI is down | Stops after three jobs and keeps them for the next run |
| A release has a bug the tests catch, or can't start with my files | Refused, the old version stays |

The second row is a choice. The program can't tell "about to click" from "just clicked", and missing one application is better than sending two.

There's no Docker image. It needs a browser on the machine with your files, and a container would only add a step.
