# Scenarios

A scenario is one journey through a skill, run end to end in headless Claude Code and graded in code. It
proves a change keeps the journey and its outcome: run it on `main` (before) and on the branch (after), and
compare the two with the same grader.

| File | Job |
| --- | --- |
| `<name>/scenario.yaml` | What the journey decides: the setup cell, what the person says, what they select |
| `run.py` | Sends each step to `claude -p`, one turn at a time, and saves what the run left (costs money; not in `make check`) |
| `grade.py` | Grades saved runs, writes `grades.json` per run and `summary.json` across runs (free) |
| `grader/` | The checks: `runs.py` reads a run, `expect.py` reads what the plugin ships, `catalog.py` lists every check, `checks/` holds one module per dimension |

```
python3 evals/atlan-analytics/scenarios/run.py <name> --plugins plugins --runs 2 --baseline <main runs>
python3 evals/atlan-analytics/scenarios/grade.py <name> <run> [<run> ...] [--baseline <run> ...]
```

## The scenario

The scenario holds only what the journey decides. Wording, options and limits are read from what the plugin
ships, so nothing in a scenario can drift from it.

| Field | Meaning | Checks it turns on |
| --- | --- | --- |
| `skill` | The skill under test; its `flow.json` gives every question's wording and options | all |
| `setup.sample` | The sample firm; gives the firm, welcome, counts and the picker's time promise | `firm-named-right`, `welcome-as-shipped`, `past-queries-count-agrees`, `first-value-in-promise` |
| `setup.question_tool` | `false`: the host has no question tool, so questions arrive as plain lines | `questions-as-plain-lines` |
| `setup.model` | The model the run uses | none |
| `steps[].say` | The person's own words | none on its own |
| `steps[].select` | An option, `<question id>.<option id>`; the runner sends its label, as a question tool would | `kept-where-picked` (a save option) |
| `steps[].expect` | The question id the reply must end on | `stops-reached`; the welcome and after-answer questions turn on their checks |
| `steps[].session: new` | This step starts a new session in the same folder | `resume-rebuilds-nothing` |
| `grading` (optional) | Overrides of the grader's limits: `tokens_vs_baseline` (1.2), `errors_max` (2). Another name is refused | the checks that use them |

## What a run outputs

`run.py`, one folder per run: `turn<N>.json` (Claude Code's result: `session_id`, `duration_ms`,
`total_cost_usd`, `usage`), `turn<N>.seconds`, `turn<N>.err`, `sessions.json`, `DONE` or `FAILED`, and
`project/`, the person's folder as the run left it.

`grades.json`, one row per check:

```json
{"id": "stops-reached", "dimension": "workflow", "pass": true, "gate": true,
 "evidence": "8 stops, each ending on its question", "value": 260}
```

`value` is set on measured checks (time, tokens, totals), so runs can be judged on their median.

`summary.json`, across runs: `median` (`seconds`, `cost_usd`, `tokens`), `gates_failed`, and `checks`,
each row with `passes` and `runs`. A gate must hold in every run and a report in 80% of them. A measured
check's evidence is its median with each run's value; a check that failed in a run shows that run's evidence
(`run 2: ...`).

## Every check

Each gate has failing cases in `tools/tests/test_scenario_grader.py`, every one a failure seen in Slack, a pull
request or a run, or a design rule. A gate with no failing case fails that test. The table is
`grade.py --catalog`, and a test keeps it equal to this one.

| Check | Dimension | Kind | What it validates | Applies when |
| --- | --- | --- | --- | --- |
| `stops-reached` | workflow | gate | Each reply ends on its step's question and asks nothing after it; a composed card comes from its helper | always (every step's `expect`) |
| `questions-as-plain-lines` | setup | gate | Every option on its own plain line: no bullets, bold or numbers | `setup.question_tool: false` |
| `resume-rebuilds-nothing` | setup | gate | The new session builds nothing again; one run folder | a step with `session: new` |
| `first-value-in-promise` | cost | gate | The first metric is built within the picker's promise | always (the promise is read from the sample) |
| `tokens-vs-baseline` | cost | report | Tokens against the baseline's median, at most `tokens_vs_baseline` times it | `--baseline` given (before against after) |
| `totals` | cost | report | Time in turns, cost and tokens | always |
| `errors-recovered` | failures | gate | At most `errors_max` tool errors, each recovered; the run finished | always |
| `metrics-built-and-checked` | outcome | gate | At least the dashboard's metrics, every check ran and passed | always |
| `kept-where-picked` | outcome | gate | Stored where the save selection said | a step selects a save option |
| `answer-from-a-query` | outcome | gate | Every number in the answer is in a query's result | a step expects the question after an answer |
| `explanation-judge` | outcome | report | Haiku: does the answer name its metric and how it is worked out? | an answer step; `--no-judge` skips it |
| `welcome-as-shipped` | copy | gate | The sample's welcome, line for line | a step expects the welcome question |
| `firm-named-right` | copy | gate | The sample's firm, and no retired name | always |
| `past-queries-count-agrees` | copy | gate | A count of past queries said matches the sample | the sample states the count |
| `numbers-read-sensibly` | copy | gate | No impossible value (598600%) | always |
| `sources-not-called-questions` | copy | gate | Past queries and tiles are never called "questions" | a chip names past queries or tiles |
| `own-words-follow-voice` | copy | gate | The model's own words: no internals, process talk or Voice breaks | always |
| `blocks-shown-unchanged` | ui | gate | Every chip, card and question a tool handed over is shown as given, a chip first | always |
| `task-list-as-shipped` | ui | gate | Every task-list item is worded as the skill's flow.json has it | the flow names tasks |
| `task-list-follows-work` | ui | gate | Tasks created and completed as the work goes, never moved back | always |
