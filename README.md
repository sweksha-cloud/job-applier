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

It works with Greenhouse, Lever and Ashby. It doesn't create accounts, solve captchas, or hide that it's a browser. If a site shows a bot check, or a posting asks for no AI help, that application is left to you.

## Set up

```sh
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
mkdir -p private && cp profile.example.toml private/profile.toml   # fill this in
echo "~/path/to/project-notes.md" > private/notes.txt              # one file per line
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
.venv/bin/applier check                                            # shows what's still blank
.venv/bin/applier index
```

Without an API sign-in it uses the `claude` command if that's installed and signed in.

## Use

```sh
applier find      # matching jobs, nothing else
applier run       # prepare and finish applications (add --show to watch)
applier web       # review page at http://127.0.0.1:8787
applier ask "Tell us about a hard bug"   # try one question against your notes
applier status    # counts and AI usage
applier pause
```

It starts in practice mode, which fills the form and takes a screenshot with all sending blocked. Set `mode = "auto"` in `settings.toml` when you trust it. The daily limit is in the same file.

### Run it every day

```sh
deploy/release.sh             # tests this code, tries it on a copy of your history, then switches to it
deploy/release.sh schedule    # runs at 10:00, and checks at 18:00 that it worked
deploy/release.sh rollback    # back to the version before
```

The daily run uses a released copy, so half-finished edits in this folder can't touch it.

A run can't overlap with another one, stops after three failures in a row, and shows a Mac notification if it fails or needs answers. `applier health` says what's wrong and exits with 1, so other tools can watch it. `applier status` lists recent runs.

To stop: `deploy/release.sh unschedule`.

Your history is backed up before every run, and each copy is opened and checked. `applier restore` goes back to the newest good one. Every send is also written to `data/sent.log` first, so a restored backup can't cause a second application.

If more than 5% of recent jobs go wrong (counted from ten jobs up), it keeps preparing applications but stops sending until you run `applier resume`. The review page has a Reliability view with the numbers.

## How well it does

`python evals/run.py` runs everything against a made-up student. Results from December 31, 2026 with Claude Opus 5.6:

| Step | Result |
|---|---|
| Right note in the top 3, keyword search on the question alone | 5 of 12 |
| Same, with embeddings added | 8 of 12 |
| Same, keyword search with the router's searches | 11 of 12 |
| Questions sorted correctly | 12 of 12 |
| Job fit judged correctly | 7 of 7 |
| False claims caught by the checker | 5 of 5 |
| Questions answered or declined correctly | 6 of 6 |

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
| The history file is damaged after sending | `applier restore` brings back a backup, and the job it had forgotten isn't sent again |
| The AI is down | Stops after three jobs and keeps them for the next run |
| A release has a bug the tests catch, or can't start with my files | Refused, the old version stays |

The second row is a choice. The program can't tell "about to click" from "just clicked", and missing one application is better than sending two.

There's no Docker image. It needs a browser on the machine with your files, and a container would only add a step.
