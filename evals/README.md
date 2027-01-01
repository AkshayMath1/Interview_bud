# Evals: the golden dataset and the model comparison

This folder answers one question for each role (evaluator, interviewer, planner): which
model does the job well enough, fast enough, for the least money? It runs the app's own code
with each candidate model, scores the results against hand labels, and writes a report.
Step 6a adds two more evals for the optional grounding in trusted docs (see below).

## The candidates and the judge

Each role gets one model from each provider, the one best suited to that role's work:

| Role | Groq (free tier) | Gemini (free tier) | OpenAI (paid) |
|---|---|---|---|
| Evaluator | gpt-oss-120b | gemini-3.8-flash | gpt-6-luna |
| Interviewer | gpt-oss-120b | gemini-3.8-flash | gpt-6-luna |
| Planner | gpt-oss-120b | gemini-4-hydrogen | gpt-6.2-sol |

The evaluator and interviewer run on every turn, so they get fast, cheap models that are
strong enough. The planner runs once per interview and its plan shapes everything after it,
so it gets each provider's strongest affordable model. Groq's 120b is used everywhere because
the 20b showed problems in step 3.

**The judge is OpenAI's gpt-6.1-terra, and only terra.** It is never a candidate, so it never
marks its own work. It isn't sol, because sol is a planner candidate. There is no second
judge: whether terra can be trusted is checked against your labels (section 4).

## Two sizes

| | core (the default) | full (`--size full`) |
|---|---|---|
| Evaluator answers | 20 (4 of each type) | 60 |
| Interviewer situations | 16 (2 of each move) | 50 |
| Judge calibration replies | 18 | 44 |
| Planner topics | 3 | 8 |
| Paid (OpenAI), dev split | about $0.48 (the judge $0.35 of it) | about $1.19 |

Both sizes use the same models; full only adds items. Groq and Gemini run free on their free
tiers, if your keys have no billing; at paid prices they would add $0.19 to a core run. Items
in the core set have `core: true`; every item belongs to the full set, so nothing was removed.

Use core to choose. The plan is core dev (about $0.48), then core test once (about $0.19):
about $0.67, under the $1.00 limit (below), which leaves room for retries and one prompt fix.
A full dev run (about $1.19) doesn't fit the limit, so the script refuses it; to run it,
raise `spend_limit` on purpose, or run less of it (for example `--size full --role
evaluator`, which needs no judge and costs about $0.01 paid).

## The spend limit

`spend_limit: 1.00` in `candidates.yaml` is the most that all runs together may spend on
paid models (OpenAI), retries and reruns included. Two things enforce it:

1. Before a run, the script adds up what every call so far cost on paid models, from
   `evals/runs/spend.jsonl`. That file is only ever added to, so it still counts a result
   that a rerun replaced, for example after a prompt change. It won't start if that plus
   the estimate passes the limit. The plan output shows "Paid so far, over all runs".
2. During a run, the runner adds each paid call's cost and stops paid models before their
   next call once the limit is reached. Free-tier models carry on. Calls already under way
   finish, so the total can pass the limit by what they cost: under a cent for most jobs,
   about $0.06 for a sol plan, and an OpenAI model runs up to 4 at once.

The gateway's daily budgets (section 2) are a second, separate stop.

## What is here

| File | What it holds |
|---|---|
| `rubric.md` | The labelling rules. Every gold label follows them. **Read this first.** |
| `data/questions.yaml` | 12 interview questions with their marking schemes. |
| `data/evaluator_answers.yaml` | 60 answers, 12 of each type, with the right verdict. |
| `data/interviewer_situations.yaml` | 50 moments in an interview, with the move to make. |
| `data/judge_calibration.yaml` | 44 fixed interviewer replies with yes/no labels, to check the judge. |
| `data/planner.yaml` | 8 topics to plan, and key points with known true/false labels. |
| `candidates.yaml` | Which models compete for each role, their prices, the judge. |
| `prompts/` | The judges' prompts. |
| `tasks.py` | Runs one item through the app's code: `evaluate_answer`, `Interviewer`, `plan_interview`. |
| `judges.py` | The judge: it writes evidence, and code turns that into yes/no checks. |
| `runner.py`, `jobs.py` | Runs and saves every result, and never pays twice for one. |
| `metrics.py`, `report.py`, `targets.py` | The numbers, the report, and the bars from the plan. |

## 1. Review the labels (before any run)

No person has reviewed the labels yet. Until they are checked, a score only means "agrees
with these labels". For each item you have checked, set `reviewed: true`. Fix a
label you disagree with; if the rule behind it is wrong, change `rubric.md` and every
label it affects. The report header shows how many are reviewed.

Start with the core items (`core: true`), and among them those tagged `borderline` and
`real` (from your own interview on 24 December). Editing a label never makes the models run
again: results are saved by what the model saw, not by the label.

`uv run pytest tests/unit/test_eval_datasets.py` checks the data after each edit.

## 2. Point the gateway at the eval models

Check that your Gemini key's project has no billing (aistudio.google.com shows "Free tier"),
or Gemini calls are charged. In `.env`, set `GATEWAY_PROFILE=evals`, then restart the
gateway so it reads the new config:

```
docker compose up -d gateway
```

The `evals` profile keeps the app's roles as they are and adds every candidate as its own
entry, named `eval-...`, with **no fallback**: a candidate that fails must show up as a
failure, not be quietly answered by another model. Each has a daily budget. OpenAI's add up
to $1.00 a day: luna $0.05, sol $0.30 and terra, the judge, $0.65. Core dev and test fit in
one day. Over several days, the spend limit above is what caps the total.

## 3. See the plan and the cost, then run

```
uv run python -m scripts.run_evals                    # what would run, and the cost; calls nothing
uv run python -m scripts.run_evals --run --limit 2    # a smoke test: 2 items per role and model
uv run python -m scripts.run_evals --run              # the core set, dev split
uv run python -m scripts.run_evals --report-only      # rebuild the report from saved results
```

Other options: `--role evaluator`, `--models a,b`, `--size full`, `--repeats 3`
(consistency), `--judge-repeats 3` (the judge's consistency), `--no-judge`.

The estimate starts from token guesses in `candidates.yaml`. After the smoke test it uses the
tokens the saved results really used, so run the plan again to see a better estimate.

Stopping and starting again is safe. Every finished item is saved in `evals/runs/`
(git-ignored) and reused while its inputs stay the same: change the evaluator's prompt, or
the code that builds its message, and only the evaluator's items run again. Fixing a label
runs nothing: labels are read fresh by the report. Judge verdicts are saved the same way, so each reply is
judged once, and every model is compared using those same saved verdicts. A rate limit makes
that model wait a minute and try again, twice; if it still fails, or a budget is spent, only
that model stops, and its items run next time, for example the next day when a free tier
refills. So does any other refused request (a wrong key, an unknown model, a 422). A model that gives no usable reply after the app's own tries is saved as a failure
and counts against it. An error in the eval code itself stops the run, and isn't blamed on a
model.

If a budget stops a model and you want to go on today: raise its `max_budget` in
`deploy/litellm/evals.yaml`, run `docker compose restart gateway` (it re-reads the file), and
run the same command again. Only the items not yet saved run. Restarting the gateway also
starts every budget from zero, because the gateway keeps spend in memory. The spend limit
doesn't reset: it is counted from `spend.jsonl`, so it still holds.

## 4. Read the report

It is written to `evals/reports/<date>/<size>-<split>.md` (and `.json`, to compare runs).

`evals/reports/` is committed, one folder per run date; a rerun on the same day overwrites
that day's file. What is in it now:

| File | What it is |
|---|---|
| `2026-12-24/core-dev.md` | The step 4 comparison on dev, last written with interviewer_v4 (the same numbers as the v4 copy below). |
| `2026-12-24/core-dev-interviewer_v3.md`, `core-dev-interviewer_v4.md` | Copies of the dev report, renamed by hand, one per interviewer prompt, to compare the two prompts side by side. The script never writes these names. |
| `2026-12-24/core-test.md` | The one held-out check on test, for the chosen models. Its header shows it ran with interviewer_v3. |
| `2026-12-27/retrieval.md` | Step 6a: search methods, the "not covered" cut-off, the planner's topics. |
| `2026-12-27/grounding.md` | Step 6a: the judge's check, then each planner's cited key points and how many are supported. |

Each `.md` has a `.json` beside it with the same numbers, to compare runs by code. The model
answers behind the comparison and grounding reports are saved in `evals/runs/` (git-ignored),
so `--report-only` rebuilds those without paying again. The retrieval report saves nothing:
it runs the search again, which is free.

1. **Can the judge be trusted?** The judge first scores the hand-labelled replies (16 in the
   core dev set). A check counts only where it agrees with the labels at least 90% of the
   time; the interviewer table marks the others "(judge not trusted)". Kappa next to it
   corrects for chance: on the 30 full dev replies, a judge that always says "doesn't reveal"
   agrees 70% of the time (21 of 30), yet its kappa is 0. On a test run, the dev and test
   replies count together, because the core test split has only 2; the dev ones are already
   judged by then, so only those 2 cost anything.
2. **Summary**: one row per role and model, with how many items have results, quality,
   95th-percentile time, cost per item, and whether it meets the plan's targets. A target
   scored by a judge that isn't trusted shows as "unknown", not as met or missed, and a row
   with results missing, or not yet judged, says "incomplete".
3. **Per role**: confusion matrices, scores by tag (`real`, `borderline`, `adversarial`...),
   and every disagreement, so you can see whether the model or the label is wrong.
4. **Cost**: paid and free-tier spend, and how much of it was judging.

Rates come with a 95% range in brackets. With 12 to 15 items the range is wide: 13 of 15 is
87%, but the true rate could be anywhere from about 62% to 96%. The core set finds big
differences and broken models; for a close call, run full.

## 5. Choose, then check once on test

Tune prompts and choose models on **dev** only. When the choice is made, run the held-out
**test** split once, for the chosen models only:

```
uv run python -m scripts.run_evals --run --split test --final --models <the chosen ones>
```

The judge runs here too, on the chosen interviewer's and planner's new replies and plans.
`--split all` includes test, so it needs `--final` as well.

After that, don't change prompts because of what test showed, or it stops being a fair check.

## Step 6a: retrieval and grounding

Two more evals, for the optional grounding in trusted docs. Reports go to `evals/reports/<date>/retrieval.md` and `grounding.md`, each with a `.json`. Grounding is switched off in the app since step 6b (the main README says why); these evals call the knowledge server directly, so they still run.

| File | What it holds |
|---|---|
| `data/retrieval.yaml` | 50 questions on the seven doc sets (40 answerable, 10 not), each with the section that answers it; 35 dev, 15 test. 8 planner topics. |
| `retrieval.py` | Scores four search methods by code (hit@1, hit@5, MRR@10, recall@20, time) and chooses the "not covered" cut-off on dev. Runs in the knowledge container: `docker compose run --rm --build knowledge-tools python -m evals.retrieval`. Free. |
| `data/support_calibration.yaml` | 20 passage and key-point pairs, 10 supported and 10 not, to check the judge first. |
| `prompts/support_judge_v1.md` | The judge reads only the cited passages and quotes the sentence that supports the point. |
| `grounding.py`, `../scripts/run_grounding_eval.py` | Each planner plans the 8 topics with passages; the judge checks each cited key point. Supported means the judge says yes **and** its quote is in the cited passage. `uv run python -m scripts.run_grounding_eval` shows the plan and cost; `--run` runs it with `GATEWAY_PROFILE=evals`. |

## Step 6b: the profiler

Which model reads a résumé or job description into a profile (`core/schemas/profiles.py`)? Each candidate profiles six made-up files, after the same cleaning the app does (contact details and the name removed), and code scores each profile against a hand-made answer key: no judge. The report goes to `evals/reports/<date>/profiler.md`, with a `.json`.

| File | What it holds |
|---|---|
| `data/uploads/` | 3 résumés and 3 job descriptions of fictional people and companies (example.com addresses, 555 phone numbers), and one study note in HTML with a diagram, a chart, a table and code. Copy them into `uploads/` to try the app. |
| `data/profiler.yaml` | For each file, what a right profile holds: projects, skills, numbers, years; or title, level, required and nice-to-have skills. And the contact details that must not come back. |
| `profiler.py`, `../scripts/run_profiler_eval.py` | Builds the jobs, runs them through the shared runner (so the spend limit and the cache apply), and scores them. `uv run python -m scripts.run_profiler_eval` shows the plan and cost; `--run` runs it with `GATEWAY_PROFILE=evals`. |

Candidates: Groq's gpt-oss-120b, OpenAI's luna and the local qwen3.5:4b. Gemini isn't one: its free tier may use what it is sent to improve Google's products, and a real résumé is personal data. The first run (`evals/reports/2026-12-28/profiler.md`) cost $0.002:

| Model | Résumés profiled | Projects found | Skills found | Numbers copied | Job descriptions right (title, level) | Median time |
|---|---|---|---|---|---|---|
| Groq gpt-oss-120b | 0 of 3 (the tool call broke, `tool_use_failed`, on every try) | – | – | – | 3 of 3 | 1.9 s |
| OpenAI luna | 3 of 3 | 100% | 100% | 100% | 3 of 3 | 7.2 s |
| local qwen3.5:4b | 3 of 3 | 100% | 100% | 67% (none for one résumé) | 3 of 3 | 11.8 s (one file took 181 s) |

No model put a name or contact detail back into a profile. So the `profiler` role is luna in the groq, openai and evals profiles (about $0.0002 a file, once per new file), and the local model in dev. Six files is a small sample: it shows which model breaks, not small differences between the two that worked.

**The planner hit the same wall,** found in the first full interview with files rather than by an eval. With a résumé or job profile in the request, Groq's gpt-oss-120b broke the tool call or ran out of tokens on 10 of 11 tries; with the topic alone it still worked. Luna made 5 of 5 plans that kept the question mix, in 13 to 25 s (one plan: 2,363 tokens in, 2,419 out, about $0.0014). So in the groq and evals profiles the `planner` role is luna too. Step 4's planner eval didn't include luna, so its plan quality hasn't been scored: re-running that eval with luna is the open check.

## Notes and limits

- **Earlier turns are approximate.** The interviewer's current message is exactly what the
  app sends (a unit test drives the real session to 7 situations and compares the two). In
  earlier turns of a situation, the director's notes leave out the "Avoid:" line, because
  which points were covered at each earlier turn isn't recorded.
- **The first reply is scored**, before the leak guard's retry. The guard is the safety net,
  and the eval measures how often it is needed.
- **The judge is OpenAI, and so is one candidate per role.** A judge may favour its own
  provider's style. Only the labelled replies check for that; there is no second judge. If
  luna or sol wins by a small margin, read their disagreements in the report before trusting it.
- **Gemini's free tier** may use prompts to improve Google's products. Every evaluator and
  interviewer item goes to Gemini as a candidate, including your own interview answers
  (`real` items).
- **Prices**: gemini-3.8-flash's price doubles on 1 January 2027 ($1.50 / $7.50).
- **Free-tier limits**: Groq allows 100 requests a day per model; a core dev run sends
  gpt-oss-120b at least 29 (a full one 78). Gemini's limits are shown only in AI Studio; a
  core dev run sends gemini-3.8-flash 27 requests and gemini-4-hydrogen 2. The plan output
  lists jobs per model to compare with them.
- **Not yet used:** OpenAI's Batch API halves the price but returns results within 24 hours
  and doesn't go through the gateway. It suits nightly runs later.
