# Analytics plugin design

How the Atlan Analytics plugin is designed: today, its skills and their evals. The analytics demo
(`plugins/atlanai-analytics/skills/analytics-demo/`) and the toolkit it runs on
(`skills/analytics-toolkit/`) are the worked example; the eval is in
`evals/atlan-analytics/scenarios/` (see its README).

## Designing a skill

| Principle | Example | Why |
|---|---|---|
| A skill orchestrates; tools do the work. Its `SKILL.md` holds the goal, a few principles and how to read state and act. | The demo's `SKILL.md` is 31 lines: start the job, then do what each result's `next` says until it says `stop`. | Procedure written as prose gets followed loosely; procedure in a tool runs the same way every time. |
| Stages are data, not prose. | `flow.json` holds stages, conditions (`step:`, `picked:`, `job:`), questions and where each option leads, checked against `schemas/toolkit.schema.json`. | An order fixed in prose can't be checked; data can be validated and tested. |
| Extend with data and tools, not paragraphs. | A question that takes the person's own words declares `typed` in `flow.json`; `question choose --typed` records them. | A new paragraph is one more rule to forget; a new field is enforced by code. |
| Say a rule when it applies. Results carry `next` (the move to make) and `relay` (how to show a block). | With the print rule only in `SKILL.md`, 0 of 6 cards reached the person unchanged in a test run; with `relay` on each result, 5 of 6. | A rule read once at the start doesn't hold across a long session. |
| Questions and UI elements (chips, cards, the task list) have fixed wording, from tools. Everything else is the model's own words. | The picker, the welcome, each chip and each task-list item come from the toolkit and `flow.json`. | People see the same choices the tool accepts; the rest can adapt to the moment. |
| Enforce in the tools: refuse with the reason and the way forward. | `source add` before "Start building" returns `refused` naming the pick it needs; an option the question doesn't offer is refused. | Add-ons run no hooks, and a refusal is a gate the model can't talk past. |
| Skills depend on each other by name and command, never by file path. Shared code lives in one skill. | The demo names `analytics-toolkit` and its commands; only the toolkit's own `SKILL.md` names its script. | A path into another skill's folder breaks when either moves, and when a skill is copied on its own. |
| A flow hands off to another skill by name (a `skill` move), never to its files. | The demo's dashboard option is `{kind: skill, run: analytics-ask}`; `check_flow` refuses a `reference` move that leaves the flow's own skill, and `tools/lint.py` refuses a link, a flow path or a script path into another skill's folder (today's are an allowlist that may only shrink). | A reference into another skill breaks when that skill restructures, and the receiving skill can't change its own procedure. |
| Fail loudly. | An unknown condition in `flow.json` is named when the flow loads; a state read that fails comes back as a warning. | A silent default hides the bug until a person hits it. |
| Fix what must come out the same every time; reason where judgment is the work. Reasoning may change the path only at points the flow declares, and only through the toolkit. An off-script turn is a detour: the toolkit records it and returns to the open step (`question aside`, `then` on every `wait`, results that hand back the open card); returning is never left to prose. | The demo's order, cards and task list are fixed; typed replies (`typed`), free-text slots, `wait` moves, `skill` moves (answering) and engine gates are where the model reasons. In the `demo-off-script` eval the model answered a data question at the save card, then never asked the card again; after a rule change in the person's words it ended on its own summary. Now `question aside` keeps the card open and names it as `next`, `answer record` and `metrics edit` hand it back, "Your own change" waits with `then`, and `check_flow` refuses a `wait` without one. | A fixed route keeps the journey the same every time; declared reasoning points let it handle what the person actually says; reasoning anywhere else is drift. Systems that hold a fixed path return in code, not in the model's memory: Rasa CALM resumes the interrupted flow from its stack, Dialogflow CX handlers name a return target (`CURRENT_PAGE`), Copilot Studio resumes the originating topic by default. |

## Writing an eval

Single-prompt cases live in `evals/<plugin>/cases/` and run with `claude plugin eval`. A journey
across several turns or sessions is a scenario in `evals/atlan-analytics/scenarios/`, with its own
runner and grader.

| Principle | Example | Why |
|---|---|---|
| Start from the job. A scenario is an intent and the person's picks, run to an outcome. | `demo-ticketfuddle-resume`: a demo built from its dashboard, kept on this machine, resumed in a new session, then a typed question. | Grading the path the person takes catches what a single-step case can't, like a rebuild on resume. |
| Every check is code and a gate. A number it judges is a limit the scenario sets, never a report to read. | `cost-within-limits: {minutes: 15, cost_usd: 4, tokens: 15000000}`; no AI judge. | A report nobody acts on is noise; a judge's verdict varies run to run, code's doesn't. |
| A scenario names every check under its dimension, and skips one only with a reason. | `checks: {numbers: {dashboard-from-metrics: {skip: "no dashboard step"}}}`; a check left out or under the wrong dimension is refused. | A check that silently doesn't run reads as a pass; a new check makes every scenario decide about it. |
| Run as the person's host does. | `question_tool: true` for Claude Code and Desktop: the runner answers the question tool with the selected option, as a click would. | A run in a host nobody uses tests the wrong thing. |
| Each gate earns its place: it has a test case where it fails, a failure we have seen or a design rule. | `tools/tests/test_scenario_grader.py` holds the cases, each with its source; the test fails on a gate with none. | Gates added for their own sake cost review time and hide the ones that matter. One check per failure, not one per option. |
| A check must be able to fail. With nothing to look at, it fails. | A run with no answer turn fails `answer-from-a-query`; each test case builds a run from its evidence and asserts the check fails for the reason given. | A check that passes on an empty run proves nothing. |
| Grade what the person saw. | Every message in a turn, and every question put through a question tool, not only the last message. | The last message alone missed a chip printed earlier in the turn. |
| Compare before and after the same way: one runner, one scenario, several runs per arm. Explain each difference to its cause. | Two runs per arm; the refactor's shorter build traced to an idle 181-second wait it no longer makes. | One run per arm is inside the noise, and a faster run can mean skipped work. |

Evidence is a few quoted lines, never a whole transcript: no tokens, private paths, customer data
or the answers a sample is built to test.
