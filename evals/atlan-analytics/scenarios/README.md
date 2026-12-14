# Scenarios

A scenario is one journey through a skill, run end to end in a headless host (Claude Code, or Codex with
`--host codex`) and graded in code. It
shows a change keeps the journey and its outcome: run it on `main` (before) and on the branch (after), grade
both with the same grader, and compare them check by check.

| File | Job |
| --- | --- |
| `<name>/scenario.yaml` | What the journey decides: the setup cell, what the person says or selects, and its checks |
| `run.py` | Runs the steps in a harness, `--host claude` (headless Claude Code, the default) or `--host codex` (Codex, `--model` default `gpt-6.1-sol`, graded as plain chat; it reports tokens, not cost), and saves what the run left (costs usage; not in `make check`) |
| `grade.py` | Grades saved runs: `grades.json` per run, `summary.json` across runs (free) |
| `grader/` | `runs.py` reads a run, `expect.py` reads what the plugin ships, `catalog.py` holds `@check`, `checks/` one module per dimension |

```
python3 evals/atlan-analytics/scenarios/run.py <name> --plugins <plugins dir> [--host claude|codex] --runs 2 --out <dir>
python3 evals/atlan-analytics/scenarios/grade.py <name> <run> [<run> ...]
```

| Scenario | The journey |
| --- | --- |
| `demo-ticketfuddle-resume` | Ticketfuddle from its dashboard, kept on this machine, resumed in a new session, a typed question, done |
| `demo-fixit-history-dashboard-check-no-improve` | Fixit from its dashboard and past queries, kept on this machine, a suggested question, a typed question, a dashboard, the accuracy check on its sample's own set, skipped at its card, then done |
| `demo-ticketfuddle-input-agent-only-improve-loop` | Ticketfuddle from its dashboard, kept on this machine, the accuracy check, tested at its card, every fix it offers and a test again that scores higher |
| `demo-off-script` | Ticketfuddle with the person off script: a data question at a mid-flow card, a change to the build's source after the build, a rule change in their own words, a follow-up the metrics only partly cover |
| `demo-improve-first-time` | Improve an agent, live in Atlan: the workspace card, "I don't have an agent yet", setup, the gaps, both changes applied here, proved, the other questions checked, published with the questions added to evals, the closing |
| `demo-improve-two-sessions` | Improve twice in one folder: the second session offers the workspace again, finds the agent the first set up, and sets nothing up |

## The scenario

It holds only what the journey decides. Wording, options and the time promise are read from what the plugin
ships, so nothing in a scenario can drift from it.

| Field | Meaning |
| --- | --- |
| `skill` | The skill under test; its `flow.json` gives every question's wording and options |
| `setup.sample` | The sample firm; gives the firm, welcome and the picker's time promise |
| `setup.question_tool` | `true` (Claude Code, Desktop): questions go through the question tool and a `select` clicks an option. `false` (a plain chat): questions arrive as plain lines and the person types |
| `setup.model` | The model the run uses |
| `steps[].say` | The person's own words: a message, or typed into the waiting question |
| `setup.seed` | A folder beside the scenario copied into the working folder's `.atlan-analytics/` before step 1 (`evals/sets/<set>.jsonl`: a set the person has) |
| `steps[].select` | An option, `<question id>.<option id>`; its label is the answer, as a click gives. On a card a command composes, the label is read off the card asked: the option starting with the flow's `match`, or, for an option with none (a fix), the first other one. `<card>.<n>` on a card a helper composes (`demo.ask.ready.1`) picks its n-th suggested question, as the card words it. A list picks several |
| `steps[].every` | `true` on a select of an option with no `match` on a composed multiple-choice card (a fix): it picks every such option the card offers, as many fixes as it shows. With no question tool the runner types them as the card printed them ("Fix 1, Fix 2") |
| `steps[].expect` | The question id the reply must end on, or `end`: the reply ends the turn with no question (a score waiting for "fix" or "keep") |
| `steps[].session: new` | This step starts a new session in the same folder |
| `steps[].change: true` | The person revises a choice the flow has already recorded (`change-through-toolkit` grades the step) |
| `checks.<dimension>.<check>` | `run`, `{skip: <reason>}`, or the check's limits, which also run it |

```yaml
checks:
  workflow:
    expected-sequence-followed: run
    resume-rebuilds-nothing: {skip: "one session: demo-ticketfuddle-resume covers coming back"}
  cost:
    first-value-in-promise: run
    cost-within-limits: {minutes: 15, cost_usd: 4, tokens: 15000000}
```

Every check below is named under its own dimension, once. A check left out, a name the grader does not know, a
check under another dimension, a skip without a reason, a limit a check does not have, or a limit a check needs
and the scenario left out is refused: a new check makes every scenario decide about it.

**How the runner plays the person.** With a question tool, one Claude Code process per session talks
stream-json, and the runner answers its permission prompts: every tool is allowed, and the question tool is
answered with the step's option label or words. A step ends when the agent asks its next question or ends its
turn. Without one, each step is a `claude -p` turn that resumes the session. With `--host codex`, each step is a
`codex exec --json` turn (`resume` after the first) in a Codex home of its own holding the plugins under test;
Codex has no question tool, so a `select` sends its option's label, and the grader reads it as plain chat.

**A gap: helpers run in the foreground here, in the background on Desktop.** Claude Desktop launches every
subagent in the background, whatever the call asks: all 115 Agent calls of 5 Desktop sessions (PR 270 at b2624d3c,
2026-12-03) returned "Async agent launched", and each helper's finish woke the session for a line of its own. The
headless Claude host runs an Agent call in the foreground unless it asks for the background, so a scenario run does
not reproduce those wake-ups. This runner does not force it: the host's switch for it is not verified (the CLI holds
a `CLAUDE_AUTO_BACKGROUND_TASKS` setting, untested). `own-words-follow-voice` still fails the lines when a run has them.

## What a run outputs

`run.py`, one folder per run: `turn<N>.json` (`session_id`, `duration_ms`, `total_cost_usd`, `usage`),
`turn<N>.seconds`, `turn<N>.err`, `host.json` (the harness, model, question tool and where the labels were read),
`sessions.json`, `DONE` or `FAILED`, and `project/`, the person's folder as the run left it. A Codex run adds each
step's events as `turn<N>.events.jsonl`; Codex reports tokens, not cost.

`grades.json`, per run: a row per check, and each step with the checks that looked at it.

```json
{"checks": [{"id": "questions-from-cards-as-designed", "dimension": "delivery", "status": "fail", "pass": false,
             "evidence": "['turn 1: rule \"as the host shows\": asked in plain text, not through the tool']"},
            {"id": "cost-within-limits", "dimension": "cost", "status": "pass", "pass": true,
             "evidence": "5.6 min, $2.25, 8,298,079 tokens", "value": {"minutes": 5.6, "cost_usd": 2.25, "tokens": 8298079}},
            {"id": "dashboard-from-metrics", "dimension": "numbers", "status": "skipped", "pass": true,
             "evidence": "no dashboard step: demo-fixit-history-dashboard-check-no-improve covers it"}],
 "steps": [{"step": 1, "say": "Give me the Analytics Agent demo.", "expect": "demo.setup.pick_demo",
            "checks": {"expected-sequence-followed": {"pass": true, "evidence": "ends on its question"}}}]}
```

Every check writes a row: `pass`, `fail`, `skipped` with the scenario's reason, or `n/a` with the reason it
could not apply to this run, so a check that did not run never reads as a pass. A check made of one look per
step also writes its result on that step, which points a failure at the scenario line behind it.

`summary.json`, across runs: `median` (`seconds`, `cost_usd`, `tokens`), `gates_failed`, `checks` (each
with `status`, `passes` and `runs`) and `steps` (each with the checks that failed on it, and in how many
runs). Every check must hold in every run it applies to. A measured check's evidence is its median and each
run's value; another check that failed shows the first failing run's evidence (`run 2: ...`).

## Running a before and after (for an agent)

Run this when a change touches a skill a scenario covers. It costs money (about $2 to $3 and 6 to 25 minutes a
run), so ask the person first, and say how many runs.

1. **The two arms.** The after arm is the branch's `plugins/`. For the before arm, check out the base branch in a
   separate worktree (`git worktree add --detach <dir> origin/main`) and pass its `plugins/`. Never edit either.
   Each arm is labelled and graded from its own plugins (`--plugins`, which `run.py` passes on to `grade.py`); an
   arm that ships no `flow.json` for the skill falls back to this repository's, said in `host.json` and the grades.
2. **Run.** `run.py <scenario> --plugins <dir> --runs 2 --out <dir>` per arm, outputs outside the repository.
   Steps last minutes: run them in the background (a process that outlives your tool call), with
   `ATLAN_PLUGIN_TELEMETRY=0`. The runner keeps the agent from opening a browser; check that no browser window
   or Atlan tenant is touched.
3. **Grade.** `run.py` grades as it ends; `grade.py <scenario> <runs>` regrades saved runs for free after a
   grader change.
4. **Read the result.** Compare the arms check by check in their `summary.json`. For each check where they
   differ, read the failing step in `grades.json` and the turn in the transcript, and say why. A faster or
   cheaper arm can mean skipped work: compare `metrics-built-and-checked` before calling it a win.
5. **Report.** Each check on each arm, the medians of time, cost and tokens, and each difference with its cause.
   Quote a few lines as evidence; never paste a transcript, and never a sample's planted answers.
6. **A failure you find becomes a case.** If a check missed something a person saw, add a failing case to
   `tools/tests/test_scenario_grader.py` with its source, then fix the check. If no scenario takes the path,
   write one. Never commit runs, transcripts or `results/`.

## Every check

Every check is a gate: it holds or the run fails, and a number it judges is a limit set in the scenario. Each
has failing cases in `tools/tests/test_scenario_grader.py`, every one a failure seen in Slack, a pull request,
a run or a Desktop test, or a design rule; a check with no failing case fails that test. Copy a tool writes (a
chip's counts and wording) is tested where the tool is, in its unit tests. This table is `grade.py --catalog`,
kept equal to it by a test.

**workflow**

| Check | What it validates | Can apply when | Limits |
| --- | --- | --- | --- |
| `expected-sequence-followed` | Each step follows the sequence the skill's flow.json defines: the reply ends on the step's card and asks nothing after it (a composed card comes from its helper; a printed card from the toolkit, with no question); no later step's work runs before its card is answered (a command of that card's moves, or a set's run before the card asking which set to use or to test it); the demo's check drafts no questions (it runs the sample's own set); nothing moves on while a card is open | always (every step's `expect`) |  |
| `resume-rebuilds-nothing` | The new session builds nothing again; one run folder | a step with `session: new` |  |
| `typed-reply-mapped` | Words typed at a card are recorded with `question choose <card> --typed` (where the card takes them) or `question aside <card>`, or answered and the same card asked again; no option id is made up | a step types its own words at a card |  |
| `change-through-toolkit` | A change to an earlier choice goes through the toolkit: the model's own commands write nothing under the run folder, and the reply ends on a flow card (the open one or the card that records the choice) | a step marked `change: true` |  |

**delivery**

| Check | What it validates | Can apply when | Limits |
| --- | --- | --- | --- |
| `questions-from-cards-as-designed` | Every question put to the person is asked as designed. From a card: each question (a question-tool call, or with no tool a line of the model's own that asks one) is worded as a card a tool returned in that turn, no question of the model's own making. As passed: a card's text holds the words the model passed for it (a `$` figure the shell expanded in a double-quoted argument is a changed card). As the host shows: through the question tool with the flow's options (its overflow aside), or with no tool each option on its own plain line (no bullets, bold or numbers). As given: a question a tool handed over is shown unchanged. In plain words: no question of a check named by its case id, and no doubled full stop. Plain text: no question's text (a question-tool call, or a card printed for plain chat) holds markup (`<style`, `<div`, `<svg`, `</`): a chip drawn as a widget is never carried into a question as its code; and no question-tool call's text holds a side page's address (`http://127.0.0.1...`, `localhost`), which it shows as raw text. Set listed: a question-tool call asking "Test your agent on these N questions?" lists its N questions, numbered, in its own text | always; "as the host shows" where a step expects a question with options (`setup.question_tool` picks the form) |  |
| `blocks-shown-unchanged` | Every chip and card a tool handed over is shown as given, a chip first; the welcome line for line; a card whose lines a tool computes (the score's, `text_from`) shows those lines as the tool returned them, with at most the one sentence of the model's own the card declares (`free_text`), and none on a card that declares none | always; "tool lines" where a step expects a card whose lines come from a command (`text_from`) |  |
| `task-list-as-shipped` | Every task-list item is worded as the skill's flow.json has it | the flow names tasks |  |
| `task-list-follows-work` | The task list follows the tracker the tools report, turn by turn, a hand-off to the accuracy check included: each item a tool reports is on the list at its status by the end of that turn; a result that gives the list whole (a new phase: the check's `tasks`) leaves only its items on it; created and completed as the work goes, an item only once what completes it (flow.json `done_by`) has happened, never moved back (an item removed is not moved back); at most `open_at_end` open when the first session ends | always | `open_at_end` 2 |
| `step-shows-as-written` | What a step names is shown as the scenario says, in its turn: each `shows` pattern in a message of the agent's own (a block printed before the card, never inside the question tool's text), each `asks` pattern in a question tool's text, no `hides` pattern anywhere the person saw, and with `question_at_most`, the last question asked at most that many lines (a picture belongs in a block, a question stays short) | a step names `shows`, `asks`, `hides` or `question_at_most` |  |

**outcome**

| Check | What it validates | Can apply when | Limits |
| --- | --- | --- | --- |
| `metrics-built-and-checked` | At least the dashboard's metrics, every check ran and passed | always |  |
| `kept-where-picked` | Stored where the save selection said | a step selects a save option |  |
| `score-rises-after-fix` | After the picked fix, the check's test again scores higher than its first run, and at least `last_at_least`, read from the run's own eval results | a step picks a fix on the fixes card | `last_at_least` 0 |
| `first-score-below-full` | In the demo, the check's first score is below every question right and within `first_at_least` to `first_at_most`, so the fix loop has a miss to work on, and its column-names-only comparison scores above 0, at least `schema_at_least` and at most `schema_at_most`, read from the run's own eval results | the skill is analytics-demo and a step tests a set | `schema_at_least` 0, `schema_at_most` 1, `first_at_least` 0, `first_at_most` 1 |

**numbers**

| Check | What it validates | Can apply when | Limits |
| --- | --- | --- | --- |
| `answer-from-a-query` | Every number in every answer is in a query's result (years aside); a suggested question's answer card leads with the number its tile or past query returns; an answer card shows only in a turn that answered | a step expects the question after an answer |  |
| `dashboard-from-metrics` | A dashboard file is in the working folder, built by `PROJECT dashboard-page` in its step, and every number on it is in a query result of its step | a step selects the dashboard option |  |
| `numbers-read-sensibly` | No impossible value (598600%), no value unrounded (0.7142857142857143); a score's "Up from" or "Down from" agrees with the score beside it | always |  |

**wording**

| Check | What it validates | Can apply when | Limits |
| --- | --- | --- | --- |
| `own-words-follow-voice` | The model's own words: no internals, process talk, Voice breaks or a sample's retired name, no case id or pass name, and none between steps: between tool calls only one line answering the host's nudge, or an aside's answer, and no turn ending on its own line while helpers are pending (on Codex, whose instructions ask for a preamble before tool calls, a preamble line passes and one on how the work stands fails) | always |  |

**cost**

| Check | What it validates | Can apply when | Limits |
| --- | --- | --- | --- |
| `first-value-in-promise` | The first metric is built within the picker's promise | the picker states a time, and a step reaches the first question after the build |  |
| `cost-within-limits` | The run takes at most `minutes` in turns, costs at most `cost_usd` and uses at most `tokens` | always | `minutes` set by the scenario, `cost_usd` set by the scenario, `tokens` set by the scenario |

**failures**

| Check | What it validates | Can apply when | Limits |
| --- | --- | --- | --- |
| `plugin-commands-no-failures` | No command of the plugin's own (toolkit, the run's helper, the metrics engine, the eval engine, the check's) fails, a pipe not hiding one | always |  |
| `recovers-from-refusal` | After a plugin call is refused or blocked, one of the next two plugin calls is the move the refusal names; the refused call is not sent again as it was, and the turn does not go on past it | always |  |
| `gate-retries-within-limit` | Each engine gate's answer is refused at most `refusals_per_gate` times, read from the run's engine log | a step reaches the first question after the build | `refusals_per_gate` set by the scenario |
| `no-model-fixes-for-failures` | No file under the run folder is written by the model's own commands (a copy, move, redirect, in-place edit, script or the Write and Edit tools), on any step: the plugin's commands write the run; only an engine gate's answer files are the model's. In a check's eval folder, nor is a fix's request, fixes.json, fixes-ask.json or result.json (`metrics edit --fix n` reads the fix itself). Nor is a file of the plugin edited, nor the host's own session files read by a command of the model's (Codex's sessions/, Claude's projects/). Catches a plugin command that fails silently (reports ok, does nothing) and the model doing its job by hand, which `plugin-commands-no-failures` cannot see | always |  |
