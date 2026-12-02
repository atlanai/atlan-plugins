# Scenarios

A scenario is one journey through a skill, run end to end in headless Claude Code and graded in code. It
proves a change keeps the journey and its outcome: run it on `main` (before) and on the branch (after), and
compare the two with the same grader.

| File | Job |
| --- | --- |
| `<name>/scenario.yaml` | What the journey decides: the setup cell, what the person says or selects, and the checks it runs |
| `run.py` | Runs the steps in headless Claude Code and saves what the run left (costs money; not in `make check`) |
| `grade.py` | Grades saved runs, writes `grades.json` per run and `summary.json` across runs (free) |
| `grader/` | The checks: `runs.py` reads a run, `expect.py` reads what the plugin ships, `catalog.py` holds `@check` and the limits, `checks/` holds one module per dimension, each check declared once where it is written |

```
python3 evals/atlan-analytics/scenarios/run.py <name> --plugins plugins --runs 2 --baseline <main runs>
python3 evals/atlan-analytics/scenarios/grade.py <name> <run> [<run> ...] [--baseline <run> ...]
```

## The scenario

The scenario holds only what the journey decides. Wording, options and the time promise are read from what the
plugin ships, so nothing in a scenario can drift from it.

| Field | Meaning |
| --- | --- |
| `skill` | The skill under test; its `flow.json` gives every question's wording and options |
| `setup.sample` | The sample firm; gives the firm, welcome, counts and the picker's time promise |
| `setup.question_tool` | `true` (Claude Code, Desktop): questions go through the question tool and a `select` clicks an option. `false` (a plain chat): questions arrive as plain lines and the person types |
| `setup.model` | The model the run uses |
| `steps[].say` | The person's own words: a message, or typed into the waiting question |
| `steps[].select` | An option, `<question id>.<option id>`; its label is the answer, as a click would give |
| `steps[].expect` | The question id the reply must end on |
| `steps[].session: new` | This step starts a new session in the same folder |
| `checks.run` | The checks this scenario runs, by id |
| `checks.skip` | The checks it does not run, each with the reason |
| `checks.limits` | Changes to a running check's limits: `{<check>: {<limit>: <value>}}` |

Every check in the table below is named under `run` or `skip`. A name the grader does not know, a check left
out, a skip without a reason, or a limit a check does not have is refused, so a new check makes every scenario
decide about it.

**How the runner plays the person.** With a question tool, one Claude Code process per session talks
stream-json, and the runner answers its permission prompts: every tool is allowed, and the question tool is
answered with the step's option label or words. A step ends when the agent asks its next question or ends its
turn. Without one, each step is a `claude -p` turn that resumes the session.

## What a run outputs

`run.py`, one folder per run: `turn<N>.json` (Claude Code's result: `session_id`, `duration_ms`,
`total_cost_usd`, `usage`), `turn<N>.seconds`, `turn<N>.err`, `sessions.json`, `DONE` or `FAILED`, and
`project/`, the person's folder as the run left it.

`grades.json`, per run: a row per check, and each step with the checks that looked at it.

```json
{"checks": [{"id": "questions-as-plain-lines", "dimension": "setup", "gate": true, "status": "fail", "pass": false,
             "evidence": "['turn 1: - **Fixit & Co.**: ...']"},
            {"id": "first-value-in-promise", "dimension": "cost", "gate": true, "status": "pass", "pass": true,
             "evidence": "228s (promise 1200s)", "value": 228},
            {"id": "kept-where-picked", "dimension": "outcome", "gate": true, "status": "n/a", "pass": true,
             "evidence": "no step selects where to keep it"}],
 "steps": [{"step": 1, "say": "Give me the Atlan Analytics demo.", "expect": "demo.setup.pick_demo",
            "checks": {"stops-reached": {"pass": true, "evidence": "ends on its question"},
                       "questions-as-plain-lines": {"pass": false, "evidence": "['- **Fixit & Co.**: ...']"}}}]}
```

Every check writes a row: `pass`, `fail`, `skipped` with the scenario's reason, or `n/a` with the reason it could
not apply to this run (no baseline given, no chip naming past queries), so a check that did not run never reads as
a pass. `value` is set on measured checks (time, tokens, totals), so runs are judged on the median.
A check made of one look per step (stops, plain lines, errors, the answer, own words, blocks, the task list) also
writes its result on each step, which points a failure at the scenario line behind it.

`summary.json`, across runs: `median` (`seconds`, `cost_usd`, `tokens`), `gates_failed`, `checks` (each with
`status`, `passes` and `runs`), and `steps` (each with the checks that failed on it, and in how many runs). A gate
holds in every run it applies to and a report in 80% of them. A measured check's evidence is its median
and each run's value; another check that failed shows the first failing run's evidence (`run 2: ...`).

## Running a before and after (for an agent)

Run this when a change touches a skill a scenario covers. It costs money (about $2 to $3 and 6 to 25 minutes a
run), so ask the person first, and say how many runs.

1. **The two arms.** The after arm is the branch's `plugins/`. For the before arm, check out the base branch in a
   separate worktree (`git worktree add --detach <dir> origin/main`) and pass its `plugins/`. Never edit either.
2. **Run.** `python3 evals/atlan-analytics/scenarios/run.py <scenario> --plugins <dir> --runs 2 --out <dir>` per
   arm, then the after arm again with `--baseline <before runs>`. Outputs go outside the repository. Turn steps
   last minutes: run them in the background (a process that outlives your tool call), and set
   `ATLAN_PLUGIN_TELEMETRY=0`. The runner keeps the agent from opening a browser; check that no browser window
   or Atlan tenant is touched.
3. **Grade.** `grade.py` runs inside `run.py`; `grade.py <scenario> <runs> --baseline <runs>` regrades saved runs
   for free after a grader change.
4. **Read the result.** Compare the arms check by check in `summary.json`. For each check where they differ,
   read the failing step in `grades.json` and the turn in the transcript, and say why. A faster or cheaper arm
   can mean skipped work: compare `metrics-built-and-checked` and the step's chips before calling it a win.
5. **Report.** Before and after per check, medians of time, cost and tokens, and each difference with its
   cause. Quote a few lines as evidence; never paste a transcript, and never a sample's planted answers.
6. **A failure you find becomes a case.** If a check missed something a person saw, add a failing case to
   `tools/tests/test_scenario_grader.py` with its source, then fix the check. If no scenario takes the path, write
   one. Never commit runs, transcripts or `results/`.

## Every check

Each gate has failing cases in `tools/tests/test_scenario_grader.py`, every one a failure seen in Slack, a pull
request or a run, or a design rule. A gate with no failing case fails that test. The table is
`grade.py --catalog`, and a test keeps it equal to this one.


| Check | Dimension | Kind | What it validates | Can apply when | Limits |
| --- | --- | --- | --- | --- | --- |
| `stops-reached` | workflow | gate | Each reply ends on its step's question and asks nothing after it; a composed card comes from its helper | always (every step's `expect`) |  |
| `questions-as-plain-lines` | setup | gate | Every option on its own plain line: no bullets, bold or numbers | `setup.question_tool: false` |  |
| `resume-rebuilds-nothing` | setup | gate | The new session builds nothing again; one run folder | a step with `session: new` |  |
| `questions-through-the-tool` | setup | gate | Each question goes through the question tool with the flow's options (its overflow aside) | `setup.question_tool: true` |  |
| `first-value-in-promise` | cost | gate | The first metric is built within the picker's promise | the picker states a time, and a step reaches the first question after the build |  |
| `tokens-vs-baseline` | cost | report | Tokens against the baseline's median, at most `ratio` times it | `--baseline` given (before against after) | `ratio` 1.2 |
| `totals` | cost | report | Time in turns, cost and tokens | always |  |
| `errors-recovered` | failures | report | At most `errors_max` tool errors (a pipe does not hide one), each recovered by a later run of the same command; the run finished | always | `errors_max` 2 |
| `plugin-commands-no-failures` | failures | gate | No command of the plugin's own (toolkit, the run's helper, the metrics engine) fails, a pipe not hiding one; the model's own commands may fail and recover (errors-recovered) | always |  |
| `metrics-built-and-checked` | outcome | gate | At least the dashboard's metrics, every check ran and passed | always |  |
| `kept-where-picked` | outcome | gate | Stored where the save selection said | a step selects a save option |  |
| `answer-from-a-query` | outcome | gate | Every number in the answer is in a query's result (years aside) | a step expects the question after an answer |  |
| `explanation-judge` | outcome | report | Haiku: does the answer name its metric and how it is worked out? | an answer step; `--no-judge` skips it |  |
| `dashboard-from-metrics` | outcome | gate | A dashboard file is in the working folder, and every number on it is in a query result of its step | a step selects the dashboard option |  |
| `welcome-as-shipped` | copy | gate | The sample's welcome, line for line | a step expects the welcome question |  |
| `firm-named-right` | copy | gate | The sample's firm, and no retired name | always |  |
| `past-queries-count-agrees` | copy | gate | A count of past queries said matches the sample | the sample states the count |  |
| `numbers-read-sensibly` | copy | gate | No impossible value (598600%) | always |  |
| `sources-not-called-questions` | copy | gate | Past queries and tiles are never called "questions" | a chip names past queries or tiles |  |
| `own-words-follow-voice` | copy | gate | The model's own words: no internals, process talk or Voice breaks | always |  |
| `blocks-shown-unchanged` | ui | gate | Every chip, card and question a tool handed over is shown as given, a chip first | always |  |
| `task-list-as-shipped` | ui | gate | Every task-list item is worded as the skill's flow.json has it | the flow names tasks |  |
| `task-list-follows-work` | ui | gate | Tasks created and completed as the work goes, never moved back; at most `open_at_end` open when the first session ends | always | `open_at_end` 2 |
