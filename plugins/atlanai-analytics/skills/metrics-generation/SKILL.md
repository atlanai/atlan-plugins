---
name: metrics-generation
description: "Analytics Agent: build, test, change or save metrics and saved queries from dashboards, BI files, models or query history. Use when asked to refresh, fix, propose or publish a metric, or when an answer was wrong and should go to the metric's owners."
---

# Generate, check, edit and save metrics

A capability. It turns surveyed sources into `metric` and `sql_query` definitions, checks
them, changes them, and saves them on this machine or to Atlan Trident. The engine lives in this
skill's `modules/metrics/`; the plugin drives the conversation and Atlan Trident publication. A
person can call it directly; `analytics-demo`, `analytics-build` and `analytics-ask` call it.

Read [shared conventions](../analytics-build/references/conventions.md) first: task
authorization, privacy, read-only SQL and status reporting apply.

A helper or `ENGINE` result with `show_first` carries a chip or card the build has reached: show it
before any other words or call, and do what its `side view` line says. It is the update on that
step: add no words of your own about it. Run each helper command on its own and read all it
returns: a script or filter of yours drops its chip. Your own words follow `analytics-toolkit`'s rule: speak at cards, not between steps.

Paths:
- `<metrics-dir>` is this skill's directory (`${CLAUDE_PLUGIN_ROOT}/skills/metrics-generation`
  in Claude Code). `ENGINE` means `python3 "<metrics-dir>/scripts/analytics_agent.py" metrics
  --runtime <runtime>`. Run each command as written, the whole command in the call itself, never kept in a shell variable.
- `<build-dir>` is the `analytics-build` skill's directory beside it. It holds the shared
  helpers: `PROJECT` is `<build-dir>/scripts/project.py` and `CONTEXT` is
  `<build-dir>/scripts/context_contracts.py`. `EDIT` is `TOOLKIT metrics edit --run-dir "<run>"`, the
  `analytics-toolkit` skill's command (load it once; it says what `TOOLKIT` is).

This skill needs the complete Analytics plugin, including its sibling `analytics-build`
skill. A standalone download that misses either cannot initialize the engine; refresh the
plugin when the dispatcher reports missing module files.

## Who is calling

- **A flow called it** (it named the operation, the run and the selection): use the caller's
  decisions and record the result in its run. Do not repeat its interview. Still show the
  checked plan and get approval before sharing unless the person approved this exact plan.
- **A person called it**: ask only for what the operation cannot proceed without, once: the
  source for `generate` ("Which dashboard, file or past queries should I build from?"), the
  metric for `edit` ("Which metric should I change?"), the destination for `save` ("Keep these
  on this machine, or save them to Atlan Trident?"). Then show the definition and its check status
  and stop.

For `propose`, start with [the proposal workflow](references/propose.md).
For generation without a survey, run `source-survey` `inventory` within the selected scope.
Never probe connections to prepare a local preview or decide where to save.

## Operations

| Operation or argument | Does | Procedure |
| --- | --- | --- |
| `generate`, or `metrics` with a scope | Authors the selected metrics and what they depend on, with every surveyed source as context | [The metrics workflow](references/metrics.md) and [the metrics module](references/metrics-engine.md) |
| `check` | Runs each definition on the data and records what passed, what is untested and what is held | [Build and check](../analytics-build/references/setup/build-check.md), section 4 |
| `edit` | Changes one definition's rule, re-checks it and returns the difference | Below |
| `save` | Keeps definitions on this machine or publishes them to a workspace, or moves saved ones to another workspace | [Publication](references/metrics/publish.md), [contracts](references/metrics/contracts.md); a move is [publication step 6](references/metrics/publish.md#6-move-to-another-workspace) |
| `dashboard` | A Power BI or Tableau dashboard to metrics | [Dashboard through the metrics module](references/dashboard-agent.md); a saved dashboard-helper job uses [legacy readback](references/dashboard.md) |
| `propose` | Draft a metric or correction for owner review | [The proposal workflow](references/propose.md). Keep chat details and identifiers out of the reply. |

### `generate`: scan everything, then build

Read every surveyed source before authoring any metric. The engine sees the whole survey
even when the selection is two names, so a source read later cannot contradict a formula
written earlier. Author the selected names and their dependencies, through the complete
collection's gates in one run; do not author the rest of the survey unasked.

All sources use the one engine: demos, local files, dashboards and query history. Models and
BI files need no warehouse; query-log filtering and `CONTEXT` are permitted. Do not create a
second authoring path because an executor is missing; mark SQL untested and keep the work.
Effective compiler-review failures become structured publication holds; never bypass them.

### `edit`: change a rule

Run warehouse checks only on the connection the person selected for testing this rule.
Otherwise pause before sending SQL and leave the change untested.

| The definition is | Do |
| --- | --- |
| In this run, not yet published | Write `{"name", "changes": [{"path", "value"}], "before", "after"}` (each rule in plain words; a `path` is a field of the metric's or saved query's `definition` in the run's `context/metrics.json` or `context/queries.json`, such as `formula`, `source.sql`, `mandatory_filters` or a query's `sql`, or its `description`) to a file outside the run and run `EDIT <that file>`: it changes the definition, re-checks it and hands over the edit card in `show_first`, which says the change. On a warehouse it returns `run_on_warehouse` with `sql`: run that with the warehouse tool, then `EDIT` a file holding the metric's `name` and `result` (the rows, or `{"error": ...}`), and the card comes then. Without a card, return "Changed <metric>." then "Before: <old rule> · <test result>" and "After: <new rule> · <test result>" |
| Published, and the person can edit its workspace and asks to file for the owners | [File a fix](references/propose.md#2-file-a-fix-to-a-published-metric) |
| Published, and the person can edit its workspace | The same. If no destination was requested, ask "Review this change for sharing in Atlan Trident?" (Review changes, Keep it on this machine), including the edit card's lines in a terminal. For Atlan, follow `save` to confirm a revision of the same metric, never a new one. For an answer correction, use [the separate save and release approvals](references/propose.md#1-choose-the-route) |
| Published, and the person cannot edit its workspace | Follow the [viewer handoff](references/propose.md#viewer-handoff) |

Keep the metric's identity through an edit. If reconciliation changes a definition or a
count, say which and show its check status again: "<workspace> already had <metric>, so I'm
using that definition. Its test: <test result>." ([reconciliation](references/metrics/reconciliation.md)).

### `save`: this machine or Atlan

- **Keep it on this machine:** skip Atlan sign-in, workspace reads and uploads.
- **Save to Atlan Trident:** choosing a destination or asking to save an edit starts
  [publication review](references/metrics/publish.md#1-preview). Show the actual workspace,
  audience, contents (including SQL), counts and revisions. Write only after the person
  approves that exact plan. Keep drafts local on decline. Respect explicit draft requests.

Trident writes use the Atlan MCP connection with the person's sign-in. If Trident tools are
missing or sign-in is required, follow
[connection recovery](../analytics-build/references/auth-recovery.md) and resume the save.

## What comes back

For a workspace proposal preview, stop after the workspace, one JSON block and the approval
question. Include only a short business reason, source and prior check status in the
rationale. Omit process notes, even about fields removed or deferred.

Return to the caller, or show the person, for each definition this request made or changed:
"<name>: <rule in plain words>. Counts <population>. From <source>. <Tested / Not tested / Held
back, because <reason>>." A request about one metric returns that one; the side page lists the
rest. Keep execution, source review, holds and release status as separate facts. Total
definitions are metrics plus saved queries. SQL and file paths are shown
only when asked. Inside a guided flow, return to that flow after the checks. Metrics-only work
ends after the publication summary.

Never expose credentials or identifying query literals. Keep eval answers and gold outside
all metric-generation context.

Before sending: the first sentence is the result; one next step, not a menu; no apology, no
closing offer; commas and full stops, no em dashes or exclamation marks.
