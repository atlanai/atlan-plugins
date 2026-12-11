# Prepare existing context for questions

Use seven stages: **Inspect, Scope, Build, Check, Preview, Publish, Ready to ask**.
The person sees them as the guided flow's steps in [the checklist](setup/checklist.md): ten
in the task list for own data (`analytics-build`), eight for a demo (`analytics-demo`), the build
shown as four steps in each.
The result is released metrics and saved queries in Atlan Trident, used by this chat through MCP.
An input folder is ordinary customer context. Never depend on a particular repository,
sample schema or database name. Explicit agent and evaluation modes remain separate.

`PROJECT` means `python3 "<skill-dir>/scripts/project.py" --run-dir "<run-dir>"`.
Run each command as written, the whole command in the call itself, never kept in a shell variable. Write its
request files inside `<run-dir>`: it refuses paths through a symlink, such as `/tmp` on macOS.
Use the metrics engine's pinned Python 3.11/3.12 runtime for generation and CSV
preparation. The project helper retains local checks and publication state.
The [local procedures](project.md) describe binding, preparation and complete release readbacks.
Missing Atlan Trident access follows [connection recovery](auth-recovery.md): inspect the current
host, start the host's sign-in when required, watch its native task and resume after a
successful Trident read. Continue independent local work while waiting; do not simply ask
for "continue".

## Orient before work

A demo follows [the demo skill](../../analytics-demo/SKILL.md), which uses this file's
technical stages on the demo's working folder. An own-data request starts with
[the interview](setup/intent.md): which warehouse and what the person wants to do, then one
of three branches (discover use cases, a dashboard, or tables they already know).
All setup uses [one presentation flow](setup/presentation.md), with actual source facts.

Explain the outcome, next action and controls. For example: "I'll build
an agent that answers questions about these dashboards, using them and your team's past
queries. You'll see each step and choose what matters." Continue authorized work without another go-ahead. On resume, state the saved result
and next action instead of repeating the introduction.

Read [native conversation and saved choices](setup/workbench.md) on starting or resuming.
Show [the setup checklist](setup/checklist.md) in chat and the host's task list when available
before the first helper call, and keep both true to the saved run.
Read `PROJECT journey status` for an existing run before continuing. A paused or local-only
run waits for an explicit resume; details requests do not resume work.

Ask [the interview](setup/intent.md) before reading any data: card 1, then the chosen
branch's ask, skipping what the request already answered. The discovery branch
[offers use cases with their tables](setup/names.md); the other two check access to what the
person named. Nothing is authored before the branch's go-ahead: the use-case pick in discovery,
tables that all read (or "Continue with the rest"), the readiness check from a dashboard.
Demos use their preset intent and source question instead. Retain answers already given.
The purpose sets the stopping point. Understanding-only intent ends with requested evidence;
it does not require a destination or publication question. Render the question itself, without
explaining the interview mechanics or showing helper commands.

## Read one stage file at a time

Open only the file for the stage you are entering. A resume starts at the saved stage, and a
run whose candidates were never shown in chat starts at Preview.

| Entering | Read |
| --- | --- |
| Inspect or Scope | [inspect and scope](../../source-survey/references/inspect-scope.md), the `source-survey` skill's procedure |
| Build or Check | [build and check](setup/build-check.md); new metrics also follow [the metrics module](../../metrics-generation/references/metrics-engine.md) for every source, including demos |
| Preview, Publish or Ready to ask | [preview and publish](setup/preview-publish.md) |
| Starting, resuming or any stage change | [the setup checklist](setup/checklist.md) |
| A long helper run, or when to talk | [progress and presentation](setup/progress.md) |
| The person asks for a visual view | [a view on request](setup/render.md) |

## Binary Power BI files

Dashboard import and direct eval generation can read a binary `.pbix` offline with PBIXRay 0.15.5.
On a new machine, the user or administrator runs the [one-time setup](../scripts/dashboard_runtime/scripts/setup_pbixray.py)
with Python after approving installation. It requires uv and Python 3.12 and checks the package hashes
against the plugin's lockfile. Retry the original report once setup completes.
For a standalone inventory, run the [inspector](../scripts/dashboard_runtime/scripts/inspect_powerbi.py)
with the decoder's interpreter and pass `<exact-file.pbix> --output <new-private-inventory.json>`.

## Review the completed collection

**Visible preview is a required conversation step.** Before a destination question or
publication/reuse, show the completed-collection review through
the [presentation flow](setup/presentation.md), including actual counts and one relevant
metric's rule, source and check status. Demos build the selected collection directly,
without a separate metric-list checkpoint. Tool output, counts and a
file link alone do not satisfy this step. This applies on resume and reuse, and adds no
approval prompt. A plan-only request needs no generated preview.

- When candidates are already supplied or readable, show one in this reply before the next
  destination question. Fresh intake establishes intent first; saved-preview and details requests
  do not restart intake. Do not ask whether to show a sample or rerun generation. Expand to five/all only when
  requested, preserving the supplied SQL, filters and evidence exactly in details.
- If the previous turn only linked a file, resume at Preview and show one actual sample
  before announcing Ready. The final answer keeps that sample and factual published/local/
  held counts so it remains useful when commentary collapses.
- Use `PROJECT experience --format json` for the block's saved evidence. During engine work add
  `--engine-dir <within-run-engine>`. `--detail` exposes that sample's SQL, source and checks.
  This read-only view does not export, publish or change eligibility.

On resume, reuse a readable run or candidate output already supplied in the conversation.
If neither is available, ask only for the existing run directory. Do not search unrelated
folders or home caches, request the original source again, or restart extraction to satisfy
a preview choice. With no shell, read existing candidate/preview files through the host's
file tool and show them directly. If the path is missing, name that one missing input.

## Presentation and stopping point

Follow [one presentation flow](setup/presentation.md) through the collection review,
celebration and ready handoff. Explain material reconciled definition or count changes
with their actual check status. Details-only requests end at their evidence; they are
not completion handoffs and need no question suggestions or publication pitch.

For the first useful reveal or question handoff, read
[the workbench interaction](setup/workbench.md). Preserve the same metric identity through
refreshes.
