# Run and score a set

For a metric named by id or name, or to resume its Trident check, use [check a metric](#check-a-metric).
Read this procedure when running a project eval set, showing its score and testing again. `CHECK` is
`python3 "<check-dir>/scripts/check.py"`, with `<check-dir>` this skill's directory. `EVAL` is
`python3 "<build-dir>/scripts/analytics_eval.py" <command> --dir "<evals-run>"` and `PROJECT` is
`python3 "<build-dir>/scripts/project.py" --run-dir "<run>"` (without `--run-dir` it refuses every
query), with `<build-dir>` the `analytics-build` skill directory, `<run>` load's `run` and `<evals-run>`
load's `evals`. `ACC` is `python3 "<demo-dir>/scripts/accuracy.py"`, with `<demo-dir>` the
`analytics-demo` skill directory: `ACC result --evals <evals-run>` gives the banner and the
result's numbers on a project eval set. Each case in that set needs its trusted result in `<evals-run>/eval/gold/`, which
`CHECK load` writes on a local run and `CHECK gold` writes on a warehouse run.

## Contents

- Check a metric
- Test a proposed fix
- Where the SQL runs
- Trusted answers on a warehouse run
- Why the score can be trusted
- Run it
- Before and after
- Show the score
- Test again
- Ask for more
- Save to Atlan Trident

## Check a metric

A Trident metric check needs the Atlan connection, a fresh worker per question and a
read-only executor on the data. A project folder holds its checkpoint.

`METRIC` below is `CHECK metric --project <project>`.
After start, add `--run-id <returned run_id>` before each subcommand. Only the coordinator
runs this helper. Its answer key and checkpoints live in the private
`.atlan-analytics/evals/metric-checks/` directory. Keep all captured responses there too,
under coordinator-chosen filenames. Workers have no access to that directory, the project
filesystem, other sessions or the coordinator's conversation.

### Start or resume

Resolve an unqualified resume locally first. For a published metric, if Atlan needs
sign-in or the metric check tools are missing, send the host's
[sign-in reply](#blocked-replies) and stop.

1. For “resume this check”, run `METRIC resume` in the same project. It looks for unfinished
   metric checks and project accuracy checks. With `project`, continue the returned eval folder
   at [trusted answers](#trusted-answers-on-a-warehouse-run) or [run it](#run-it), as its
   `next` says. When several are pending, ask which one. Reopen a completed metric check only
   when the person identifies it, using `METRIC --run-id <id> resume`. If a start response
   arrived before the checkpoint was saved, recover that response from the original call.
2. For a fresh check, take the given metric id or the one already selected. For a name, search
   with `extension__metric__search_metrics` using the name as `query`,
   `include_definition: true` and `definition_view: "compact"`. Use its exact name and
   workspace match. If several match, ask which workspace. With no match, ask for the metric id.
3. Open an Atlan session following the [shared conventions](../../analytics-build/references/conventions.md).
   Call `extension__metric__start_metric_check` through `mcp__call_write_tool` with
   `{"metric_id": "<id>"}`. Include `revision` for a requested draft retest and `repeat_of`
   for the earlier run being repeated. A resume keeps the original run.
   If start returns 403 because the caller cannot create runs in this workspace, say one line:

   This check runs on your machine instead.

   Read the selected metric's full pinned revision privately with `registry__get_artifact`.
   Pipe its body into `METRIC local-start --metric-id <id> --harness <host>`. Continue below
   with its questions and compact pinned prompts. In Claude Code, recover the registry
   read with `local-start --coordinator-id <session> --metric-id <id>`; add `--revision`
   for an ordinal read, or use a `channel: latest` release read. On completion report the local score and ask
   “Propose a fix?” On yes follow [the correction flow](../../metrics-generation/references/propose.md).
   This local check also works without a built agent, using the bound executor or connected warehouse.
4. Pipe the start result directly into `METRIC start --harness <claude-code, codex or cursor>` on stdin. It accepts the response body
   or inline MCP result and creates its own private checkpoint. Never use `mkdir`, save the
   start response by hand, or paste its contents into a shell command. In Claude Code, if
   the shell has no direct result stream, use `METRIC start --coordinator-id <Claude session id> --metric-id <metric id>`.
   This selects the latest completed start for that metric and the requested revision.
   `CHECK transcript --session-id <Claude session id>` returns the coordinator's transcript path.
   Add `--agent-id <helper id>` for that helper's transcript. Use the host's reported ids.
   For a draft retest, also pass `--revision <requested ordinal>`. Verify the returned metric. For either start, pass the coordinator's
   `--trace-id` when the host gives one, or its synced Claude Code or Codex `--session-id`.
   The checkpoint attaches this trace to each result.
5. Run `METRIC executor`. It reads the project's execution binding even when no agent has been
   built. A local binding uses the same read-only executor as `PROJECT execute`. A warehouse
   binding names the query tool. For several bindings, pass the selected project run with
   `--run`. With no binding, use the connected warehouse's verified read-only query tool
   if available. If the executor is missing, keep the saved check pending.

### Answer each question blind

**Claude Code.** Use the Agent tool with subagent type `atlanai:metric-check-helper`.
The helper ships with the core `atlanai` plugin that Analytics depends on.
Start one fresh instance per question in the foreground, without forking the conversation.
Wait for its result before continuing. Its entire initial
message is the exact `question` string from `METRIC prompt <case_id>`. Keep its agent id.

For an unreleased revision, first call `registry__get_artifact` privately with the metric's
`artifact_id` and requested `version_ordinal`. Use the same Claude session for this read and
`METRIC prompt` (pass `--coordinator-id <Claude session id>` if needed). The command verifies
the read, keeps only the compact definition and builds the question with it. Send that message
unchanged, without the original registry response. The helper uses the supplied definition.

For a released check in search mode the helper calls `extension__metric__search_metrics` through
`mcp__call_read_tool` with `include_definition: true` and `definition_view: "compact"`.
Keep the key, run and case ids, paths and other answers out of every helper message.

For a local binding, take the helper's proposed SQL and the definition it read. Pipe
`{"sql": "<helper SQL>"}` into `METRIC execute <case_id> --run <bound run>`. This uses
the same read-only executor as `PROJECT execute` and returns a receipt pairing the SQL with
its columns and rows. For an Atlan MCP warehouse read, the helper executes its SQL through
the same read runner with the verified query tool as `name`. If the tool name was not bound
at startup, give the SQL author that name on its foreground continuation. Keep the execution receipt.
If rows are needed to word the answer, start a fresh instance of the same agent with only
the question, its SQL and its result columns and rows. Capture the final wording with the
SQL author's read receipt, metric ids and trace. A decline needs no execution receipt
when the helper ran no SQL.

Claude Code launchers that already verified a project-specific read-only MCP query tool
can bind it directly at session startup. Supply the output of `CHECK claude-helper --run
<bound run> --query-tool <verified fully qualified tool> --core-plugin <installed atlanai folder>`
as one `--agents` argument.
The definition names the project's warehouse read for the runner, or adds the exact
direct tool for a host that lists it separately.

**Codex.** In Codex or Cursor, start a fresh worker with no inherited messages, filesystem or general-purpose
tools. Give it the question from `METRIC prompt <case_id>` and these fixed instructions only:

```
Answer the data question below. Search for metrics as you ordinarily would. Ask for the
definition of any candidate you select. Request definition_view: "compact" on every metric
read. Never read worked examples, an experiment or any check file.
Run your final SQL with the read-only executor.
If you decline, say why. End with JSON containing answer, sql, declined and, for a decline,
decline_reason. List the metric ids you read in used_context_ids, primary metric first.
Use an empty sql string if you ran no statement.

<question>
```

Scope every worker's metric reads to `definition_view: "compact"`. For an ordinary check,
pass its search terms unchanged to `extension__metric__search_metrics` with
`include_definition: true` and the compact view, as in [analytics-ask](../../analytics-ask/SKILL.md#2-find-the-definitions).
Keep the original candidate order. Save the selected item itself as the read receipt when
it contains the definition the worker used, its revision and its current release. If the
selected hit has no definition, fetch it by exact name and workspace with the same compact view.
If its release receipt is missing, use the private registry read below and verify the id,
revision and compact definition against the item the worker saw.

Relay the reads yourself when the host lacks compact metric search or a draft retest needs a
pinned revision. For a draft retest, show only candidate ids, names and descriptions until
the worker selects one. Resolve its id with `METRIC read <selected id>` and pass the selector
privately to `registry__get_artifact`. This reads the pin only for the intended metric and
the released revision for any other selection. The registry has no `definition_view` parameter.
Omit `examples`, `provenance` and `extensions` before showing the worker the id, name and
compact definition. Save the revision receipt with exactly the definition the worker saw.
When it used several definitions, take the one it cites as the basis of its measure.

Relay SQL only to the selected read-only executor and return its actual result. The worker
sees its own results. It never sees the intended metric, selectors, run or case ids, sibling
questions, trusted SQL, expected rows or scoring instructions.

### Blocked replies

Keep any saved run pending. For any `BLOCKED` result send only its `reply` line verbatim and stop.
For a missing prerequisite before a command runs, send the matching line verbatim. Each gives
one next step in under 80 words. Omit diagnostics, tool names, paths and offers to edit the plugin.

If an isolated helper cannot start, has no usable tools or its transcript is unavailable:

Your check is saved. Resume it in a fresh session with access to the metric.

If the executor is missing:

Your check is saved. Connect a read-only executor for this data to resume it.

If sign-in or the check tools are missing in Claude Code:

Sign in to Atlan in Claude Code to check this metric.

If sign-in or the check tools are missing in Cursor:

Sign in to Atlan in Cursor to check this metric.

If sign-in or the check tools are missing in Codex:

Sign in to Atlan in Codex to check this metric.

### Grade and submit

1. **Capture every worker before running any trusted SQL.** The warehouse's query history
   is visible to answering workers. Wait until every worker in this run has returned its final
   answer and capture each one with `METRIC capture <case_id> --answer <final JSON>`.
   For Claude, include `--coordinator-id <Claude session id> --agent-id <SQL author's id>`.
   Repeat `--agent-id` for the helper that worded the answer after a relay. Capture pairs each
   tool result with its call and checks injected context, including attachments. Reads or context leave the case pending if they
   expose worked examples, trusted SQL, expected rows, this check's experiment or a check file.
   The helper's SQL and warehouse results go to the grader, where matching rows can pass.
   Discard an exposed answer and use a fresh
   foreground helper. For a Codex or Cursor worker, pass its `--harness`. On
   resume, use the saved captures first. For a case still in `todo`, check its original
   worker transcript or coordinator files before starting another worker. If a worker read
   worked examples, discard its answer and receipt and start a fresh worker with compact
   reads. For `recover`,
   recapture the listed cases from their original files. A worker that could see trusted
   queries in history cannot replace a missing blind answer.
2. When SQL ran, add `--result <executor receipt>` at capture. Pair the actual statement
   from the executor request with its complete inline response from the same call,
   `{"sql": "<executed statement>", "result": <warehouse response>}`. A confirmed SQL
   failure uses `{"sql": "<executed statement>", "error": "<executor error>"}`. A timeout
   or partial page still needs the full execution. A transcript can supply the receipt with
   `python3 "<build-dir>/scripts/analytics_eval.py" agent-result --inline-only --dir
   <coordinator folder> --transcript <worker transcript> --answer-file <answer> --out <result>`.
   On `replay`, capture the original statement and a complete read-only execution. A mismatch
   with the worker's claimed statement needs the correct execution receipt.
   For a Claude helper, capture takes the read receipt from the SQL author's own transcript,
   or verifies its pinned opening message against the saved read. For Codex and scripted workers,
   add `--readback <metric read response>` for the definition shown to the worker. For older checkpoints without a trace, add
   `--trace-id <coordinator trace>` when available.
3. Once `METRIC resume` returns `grade`, all answers are captured. For each case, run
   `METRIC gold <case_id>`. Execute any returned trusted SQL unchanged on the same
   read-only connection and save its complete result. Run `METRIC grade <case_id>`, adding
   `--gold-result <result>` when SQL was returned. An empty object from `gold` means the
   key supplies the expected rows or decline. A failed trusted query leaves the case pending.
4. On `submit`, get the arguments from `METRIC send` and pass them unchanged to
   `extension__metric__submit_metric_check` through `mcp__call_write_tool`. Each case
   carries the grader's boolean verdict from the complete results. Each side can hold 100
   named rows and 8,192 compact JSON bytes, within 24 KiB for the case. The helper keeps
   the pinned reference intact and samples the observed rows when needed. For a reference
   query it looks for a fitting window that reproduces the verdict, then falls back to
   the largest fitting prefix. The local batch lists sampled cases in `partial_evidence`.
   Answers and decline reasons over
   4,096 UTF-8 bytes end with `[shortened]`. An oversized question (4,096 bytes), SQL
   statement (8,192 bytes), definition (8,192 compact JSON bytes) or id (256 bytes)
   keeps the case pending. The private diagnostics log names the field.
   Feed each response body to `METRIC ack <batch>` on stdin. A retryable response with
   unfinished cases in the batch leaves it pending. On `retry`, give the passed, failed,
   undecided and remaining counts. Run `METRIC send` and submit its same arguments again.
   Trident keeps each finished case, including disagreements. On `awaiting_receipt`,
   acknowledge the saved response if available or resend the batch if the response was lost.
   Allow five resends per batch, including lost responses. At the limit, report the saved
   progress and stop. When the person resumes after the limit, use `METRIC send --resume-retries`.
   Continue until `done`.
5. On `done`, give the [metric check report](#metric-check-report).

### Metric check report

Keep the whole reply under 80 words and within seven lines outside a table. Start with
the score. For each miss give a short business label, expected and observed values with
units, and the cause in plain language. For a decline, describe the expected and actual
response. Group shared causes once and use a compact table when needed. Omit passing questions.

When the receipt includes `inconclusive`, add “We could not decide {count} because the local
check and Atlan disagreed.” If `misses` omits names and the receipt counts failures,
read the saved results with `registry__list_artifacts` through `mcp__call_read_tool`.
Use kind `experiment_result`, name `<run_id>-<case_id>` and `full: true`. Match
`metadata.experiment_id` and `case_id`. Only a zero in `metadata.scores.result_match`
identifies a miss. Its reference is either the saved rows or the rows from the trusted query.

Use `misses` and the submitted case evidence for the values. When `by_cause` lists several
causes, use the saved result for the individual question to identify its cause. If the
cause is unknown, say so. Keep raw grading reasons, SQL, service names and diagnostics private.

| Include | Person-facing wording |
| --- | --- |
| Score | `{metric}, revision {revision}. {passed} passed, {failed} failed.` |
| Each miss | `For {label}, expected {expected}, got {actual} because {cause}.` |
| Unreleased fix | `Unreleased revision {revision} already has this fix.` |
| Released fix | `Released revision {revision} already has this fix.` |

If `fix_on_head` is present, use its `revision` and `is_released` for the fix sentence,
even when a suggestion was also returned. For an unreleased fix, use “Review and release
revision N”. For a released fix, use “Review the metric”. Never ask to add the change again.

If a diagnostic returns a suggestion and no `fix_on_head`, end with “Test this fix?”
On yes run the [paired proposal test](#test-a-proposed-fix) on the returned proposal and its
current changes. Keep the producing experiment as the reason for the test. When the person
already asked to test the suggestion, continue directly. A local result ends with “Propose a fix?”

For a review, end with one [verified review link](../../analytics-ask/references/definition-links.md).
Use the metric and its workspace, reading the metric for the workspace if needed. Only
use `--suggestion <id>` when reviewing a suggestion. For a passing draft, use the release
review line. If the link cannot be built, use only the sign-in line with the intended
action, such as “review and release revision 4”.

| Last line | Person-facing wording |
| --- | --- |
| Unreleased fix to review | `[Review and release revision {revision}]({url}).` |
| Suggestion | `[Review the suggestion]({url}).` |
| Metric | `[Review the metric]({url}).` |
| Link unavailable | `Sign in to the Atlan command line with the account used for this check to {action}.` |

When comparing checks, compare the same question, measure, group and unit. Use the earlier
and later **observed** amounts. Choose the wording from their order and format the absolute
difference in the original unit. Omit the amount comparison when the observations cannot be paired.

| Comparison | Person-facing wording |
| --- | --- |
| Later < earlier | `This revision removes {amount} from {measure}.` |
| Later > earlier | `This revision adds {amount} to {measure}.` |
| Later = earlier | `{measure} is unchanged.` |

## Test a proposed fix

Use the current proposal for “test this fix”, or the named proposal for “test proposal <id>”.
`METRIC` and the host's blocked replies are in [check a metric](#check-a-metric).
The coordinator makes the calls and runs the commands. Keep progress silent unless the
person needs a count. Give each question to a fresh isolated helper for each arm.
The proposal holds the correction. Until the test finishes, keep the correction and the
rule under test out of memory and instruction files. Both arms receive those notes.

1. Read the proposal file with `registry__get_artifact` as the caller. Take its metric id
   and exact selected change ids. Without a narrower selection, use every change on the ready
   proposal. Preserve its check evidence and producing experiment as the reason. Each test
   starts a fresh base. If the proposal or head changed, read it again and test the reviewed
   selection. A conflict on an edited field needs the owner's choice.
2. Choose the same read-only data source for all statements. For a local binding use
   `METRIC executor` and pass its run to `METRIC prepare` with `--run <run>`. The command
   freezes the local copy and hashes it. For a warehouse, verify a read at a specific
   timestamp on the intended source, then bind **every** helper and trusted query to that
   historical snapshot using the warehouse's supported session or query options. Pass
   `--warehouse <source> --as-of <timestamp with zone>` only when that read is verified.
   A wall clock reading cannot establish a snapshot. Without a pin, omit those options
   and continue. Keep the source's sample or production designation for the report.
3. Run `METRIC prepare --metric-id <metric> --proposal-id <file> --change-id <id>
   --harness <claude-code, codex or cursor> --helper-agent <actual helper>`, repeating
   `--change-id` for the selection. Add the data options above and `--model <model>` when
   known. If `prepare` returns `unfinished_pairs`, say “I’ll close the unfinished runs
   for this fix before continuing.” For each returned `run_id`, run
   `METRIC --run-id <id> close`. Use that id for step 7 on `submit` and step 8 on
   `compare` until `done`. Keep those reports private and repeat `prepare` after the last
   pair. Send its exact `arguments` to
   `extension__metric__start_metric_check` through `mcp__call_write_tool`.
   Pipe the response to `METRIC start --prepared <prepared>` on stdin, or in Claude Code
   use `--coordinator-id <session>` to recover that exact call.
   Pass the coordinator's trace id or synced session id as in [start or resume](#start-or-resume).
   If `start` lists earlier pairs, announce and close them the same way, then resume the
   pair it just saved by its `run_id`.
   For denied workspace run creation use that section's local check. If the workspace lacks
   its published result scorer, say “The proposal is untested. Ask a workspace builder to
   publish the metric result scorer.”
4. Use the candidate's run id for the whole checkpoint. Add `--run-id <id> --arm <base or
   candidate>` before the action. For every pending arm and case, send exactly the `question`
   from `prompt <case_id>` as the helper's first message. In Claude Code use the foreground
   `atlanai:proposal-check-helper`. In Codex or Cursor use a fresh tool-free subagent, with
   no inherited conversation or filesystem. Set the static helper instructions in its agent
   configuration: use the pinned definition and return JSON with answer, sql and declined.
   On every host the coordinator executes SQL. Helpers have no file, search, experiment,
   query history or warehouse access. Only relay read-only queries on the bound source tables.
5. Locally pipe the author's SQL as `{"sql":"..."}` to `execute <case_id>`. On the warehouse,
   pair the actual SQL with the complete inline execution response as in [grade and submit](#grade-and-submit).
   A confirmed execution failure uses `{"sql":"...","error":"execution_error"}`. Keep
   the receipt private. When wording needs rows, use `wording <case_id> --result <receipt>`.
   In Claude Code, start a fresh wording helper of type `atlanai:proposal-check-helper`
   for each answer, in the foreground, with exactly that `message` as its first prompt.
   Claude Code wraps messages sent back to the SQL author. In Codex or Cursor, send the exact
   message to the SQL author if the host delivers it unchanged, or use a fresh wording helper.
   No other follow-up text goes to a helper. A decline requires no query. Capture the final JSON with
   `capture <case_id> --answer <answer> --result <receipt>`, omitting the receipt for a
   decline without SQL. Pass the Claude coordinator id and each `--agent-id` in order,
   or each original Codex or Cursor helper JSONL with `--transcript`. Use the host's
   transcript, never a reconstruction. On a collection error, keep the returned reason.
   If the pair cannot finish, run `METRIC --run-id <id> close` and continue at step 7.
   If the checkpoint has no reason, add `--reason "<why collection stopped>"`.
   This records unfinished cases without scores. Submit and acknowledge both arms before
   reporting the verdict. If a saved note reached either arm, remove the note, then start
   the test in a new turn or session. The proposal already holds the correction.
6. Continue both arms until `resume` returns `grade`. Only then request `gold <case_id>`.
   Run returned trusted SQL privately at the same warehouse snapshot and pass the inline
   result to `grade <case_id> --gold-result <result>`. A failed trusted query gets an error
   receipt. Local trusted SQL runs on the frozen copy. Grade every case on both arms.
7. Pass each arm's `send` arguments unchanged to `extension__metric__submit_metric_check`
   through `mcp__call_write_tool`, and pipe each response to `ack <batch>`. Resume a lost
   receipt by resending the same batch. The service attributes keyed 0/1 scores to the locked
   scorer. Effect observations carry no expectation. An execution error or abstention carries
   no score. A recorded disagreement also completes the question without a score. Each
   arm's receipt counts all recorded results. Neither arm files another suggestion.
8. On `compare`, pass `comparison` as the arguments to `extension__metric__get_metric_proposal_test`
   through `mcp__call_read_tool`. Pipe the returned body into `METRIC --run-id <id> comparison`.
   On `read_results`, read each listed result privately with `registry__get_artifact` through
   `mcp__call_read_tool`. Pipe the same comparison into the command again with one
   `--result <file>` per saved response. Give the number of undecided questions and their
   recorded reasons in plain words. Count fixed (0 to 1), newly failing (1 to 0), and still
   failing (0 to 0). Name the affected questions briefly. For the person's question, compare
   the two observed outputs with their units. Say when either observation is missing.
   Label sample data as a sample. Only production-source checks count toward release.

Keep the report under 80 words, with one next step. For example:

“This fix passed. One question is fixed, none are newly failing, and none are still failing.
For your question, the count moves from 3 to 2. Review the tested changes in Metric Studio.”

For a failed test, name the regression or absence of fixes and ask to revise the proposal.
For incomplete coverage, say which observation is missing or why a question could not
be scored. Without a snapshot say “The data
could not be pinned, so this cannot count as a pass.” Include observed changes and ask to
test on a pinned copy. For a passing test, use the verified proposal review link from
[the metric check report](#metric-check-report).

## Where the SQL runs

`CHECK start` and `CHECK load` return `execution`. Read it before running anything: it decides
how every statement in this file is executed, and the two ways are never mixed. Its `tables` are
the source tables the run's metrics read.

| `execution.via` | The run | SQL runs through |
| --- | --- | --- |
| `local` | Bound to a SQLite or DuckDB file: a demo, CSVs, a local database | `PROJECT execute`, on this machine |
| `host` | Built on a warehouse (Snowflake, Databricks or another), in `execution.dialect` | The warehouse query tool, in this host |

On a warehouse run nothing on this machine can run SQL, and `PROJECT execute` refuses. The
warehouse query tool is the one in `execution.warehouse.tool` when the build recorded it, else the
one this conversation built the context with, else the one steps 0 to 2 of
[warehouse discovery](../../source-survey/references/connect.md) find. Its read-only rules apply.
With no tool, say "I can't reach <warehouse> from this chat, so I can't test your agent. Connect
it here, then ask again." and stop: a check that cannot run its SQL has no score.

## Trusted answers on a warehouse run

`CHECK load` returns `status: pending_gold` and `pending`, one `sql_file` per question. The
trusted results come from the warehouse, and no model copies a value:

1. Start one subagent, the runner, in the foreground, with this prompt, filled in:
   ```
   Run each SQL file below on <warehouse> with <the warehouse query tool>, one call per file.
   Send the statement exactly as the file holds it: no edit, no added LIMIT, no comment.
   Read-only. Do nothing else, and reply "done" with how many ran and which failed.
   <each sql_file, one per line>
   ```
   Keep the Agent tool's `output_file`: it is the runner's transcript.
2. `CHECK gold --evals <evals-run> --transcript <output_file>` reads each result from the tool
   call that ran exactly that SQL, following the path when the host saved a large result to a
   file. It drops a question whose trusted SQL failed, returned nothing, returned over 100 rows
   (a list of records, not an answer), or returned more rows than one response holds (`dropped`, each with its reason), and sets the rest up for scoring.
   It returns what `CHECK load` returns on a local run. Say how many were dropped and why: "I left
   out <N> of <M> questions because I couldn't work out their known answers: <reasons>. I'll test
   your agent on the other <K>." With one left, the last sentence is "I'll test your agent on the
   one that's left." A set of 5 can come back as 3.
3. A `BLOCKED` reply names each SQL with no result: it was changed on the way. Run that file
   again exactly as written, or save its raw result to the `result_file` `CHECK load` named, as
   the tool or a CLI (`--format json`) returned it. Then run `CHECK gold` again. Where the host
   has no subagents, run each file yourself and save each raw result to its `result_file`.

## Why the score can be trusted

- Each question goes to a **fresh** agent whose prompt is the question and the fixed lines
  below, nothing else: no case id, tags, SQL, expected value or other question.
- The agent answers the way a person's question is answered, through `analytics-ask` on the
  same context. A score therefore measures the context the person built.
- **The script** compares the two results, each as the database returned it, and passes every
  exact match. No model copies a result. Where the script refuses an answer whose SQL ran (other
  rounding, a percent for a share, an extra or missing label column), **a judge** rules: a fresh
  agent with fixed instructions that reads only the question and the two results, never the
  answering agent's conversation. An answer with no result fails without a judge. The summary
  says how many answers the judge decided.
- A transcript that opens anything under `.atlan-analytics/evals/` or names an eval artifact is marked
  contaminated and fails.

## Run it

1. `EVAL todo --variant baseline --reps 1` lists the questions not yet run. A stopped run
   resumes here.
2. Start the helpers 10 at a time, each 10 in one message: 5 questions with the context and the
   same 5 with column names only ([before and after](#before-and-after)), so both passes finish
   together. Write nothing between batches or while their answers are scored: the app shows each
   helper by name, and the side page's test list fills as each is scored, as
   [when to talk](../../analytics-build/references/setup/progress.md#when-to-talk) says. For each:
   1. Spawn a subagent on the Haiku model (the Agent tool's `model: haiku`), which keeps a run's
      cost down, with this prompt, filled in:
      ```
      <question>

      Answer this question about <firm or project>'s data with the analytics-ask skill, from
      <where the context lives>. That is the only context you need; do not search other
      folders. <how to run SQL>
      End with one JSON object and nothing after it:
      {"answer": "<the answer>", "sql": "<the one SQL statement whose result you state>",
       "used_context_ids": ["<the id of each metric or query you read, like metric_... or sql_query_...; never empty when you read one>"]}
      ```
      `<how to run SQL>` follows `execution.via`. Local: "Run SQL only through the run's query
      runner, never by opening a database file: write {"sql": "<sql>", "limit": 1000} to a file
      and run python3 "<build-dir>/scripts/project.py" --run-dir "<run>" execute <that file>.
      It refuses DESCRIBE and PRAGMA; `SELECT * FROM <table> LIMIT 0` returns its columns with
      no rows."
      A warehouse: "Run SQL only with <the warehouse query tool>, read-only, on <warehouse>,
      in the <dialect> dialect. Run the one statement your answer states, whole, before you
      answer."
      `<where the context lives>` follows `context_saved_to`. In Atlan: "the context
      saved in the Atlan workspace <name>: read its metrics and queries there, at their
      released versions, never from files on this machine; the run folder is only for the query
      runner". On this machine: "the context on this
      machine, in the analytics run at <run-dir>: its metrics and queries are in that run's
      context folder and are not in Atlan Trident, so do not search Atlan Trident; unreleased
      local definitions are the ones to use". A small model answers from Trident unless told.
      Never name the eval folder in the prompt: an agent told to avoid it writes the name into
      its own search filters, and the audit then marks the run contaminated. Keep the Agent
      tool's `output_file`: it is the transcript.
   2. In the same turn as the batch, run `EVAL collect --run <run> --via <execution.via>` with one
      `--agent <variant>:<id>=<output_file>` per helper started so far (`baseline` with the
      context, `raw` with column names only), in the foreground, and run it again, writing
      nothing, while it returns `waiting`. The helpers' reports arrive while it waits. It saves
      each helper's final JSON as its answer, gets the result of its `sql` (run exactly as given
      through the run's runner on this machine; read from the helper's own run on a warehouse,
      or from the last read it ran when it states none) and records the row, so each is scored
      the moment it finishes. Start the next batch once `pending` no longer names the last one.
      Never write a script around these commands, and never edit an answer, a SQL statement or
      a results file: `collect` writes them, and a query that fails as given is `agent_sql_error`.
   3. What `collect` hands back besides `recorded`:
      - `judge`: the exact comparison refused an answer that ran. Start one subagent per entry,
        all in one message, on its `model` with its `prompt` as the whole prompt, unchanged, then
        run `collect` again with `--judge <variant>:<id>=<that judge's output_file>` added for
        each. Never rule yourself, and never tell a judge what you expect.
      - `no_json`: ask that helper once, in the same subagent, for its JSON object alone, then
        `collect` again. With none still, save its last message as
        `<evals-run>/hillclimb/<variant>/answers/<id>_rep0.json` and `collect` again.
      - `replay` (a warehouse only): the result could not be read whole, or the helper stated a
        statement it did not run. Have a runner subagent run the statement exactly as written,
        then `EVAL agent-result --transcript <the runner's output_file> --answer-file <its
        answer> --out <evals-run>/hillclimb/<variant>/agent_results/<id>_rep0.json`, and
        `collect` again. A statement the warehouse rejects in the replay too is saved there as
        `{"error": "<the tool's message>"}`.
      - `refused`: its `reason` says what to fix. A tool timeout is not the agent's miss:
        `EVAL record --variant <variant> --case <id> --class harness_error --reason "<what failed>"`.
3. `EVAL summary --variant baseline --require-isolation` must show one row per question. It
   refuses a score while a row lacks its agent's transcript: re-record that row with
   `--transcript`. Never quote a partial run.

## Before and after

Run on every project eval set: whether a person asked here directly, the build offered it or the demo
started it, and whatever the size of the set. Never skip it because nobody asked for it. The
same questions
again, each to a fresh agent with only the source tables' schema and no additional context, as the variant
`raw`. It shows what the context changed, on the same questions and the same trusted results.

1. `EVAL todo --variant raw --reps 1` lists the questions. Run them as [run it](#run-it) does,
   in the same batches as the context pass, with three differences:
   - The prompt, filled in, with `<tables>` from `execution.tables` and `<how to run SQL>` as above:
     ```
     <question>

     Answer this question using only the schema of these tables: <tables>.
     You may inspect table and column names, data types and declared keys with read-only
     schema queries; on a warehouse DESCRIBE TABLE is usually the quickest. Do not read comments, descriptions, sample rows, distinct values,
     profiles, query history, dashboards, documentation, metrics or saved queries.
     Do not explore data values or run intermediate data queries. Write the final answer
     SQL from the question and schema alone, then execute that statement to get the answer.
     Use no skill or context-retrieval tool, and open no files in the run folder.
     <how to run SQL>
     End with one JSON object and nothing after it:
     {"answer": "<the answer>", "sql": "<the one SQL statement whose result you state>"}
     ```
   - Supply only the question, table identifiers and execution instructions, with no firm
     background, source-survey findings or other context. Schema reads must select structural
     fields only (never comments or descriptions). The final answer query may read data;
     that permission does not allow sampling or profiling before writing it.
   - Name each of its helpers to `collect` as `raw:<id>=<output_file>`: its files go under
     `<evals-run>/hillclimb/raw/`, and every other `EVAL` call names `--variant raw`.
   - `collect` checks each raw answer's transcript: one whose agent reached for a skill, an Atlan
     tool, any MCP server other than the warehouse's, or the run's context folder is
     `raw_used_context` and leaves both scores, as `report` says. Counted as a miss, it would
     flatter the context. Its judges are the context pass's: both passes are graded the same way.
2. `EVAL summary --variant raw --require-isolation` must show one row per question.
3. `EVAL before-after --before raw --after baseline` returns the comparison. Its `result` holds
   every number the person reads: `accuracy` and `baseline` (percentages), `lift` (points),
   `outcome` (`ahead`, `tie` or `behind`), `questions`, `small_set` (under 5), `turned_around`
   and `lost` (question numbers), `misses`, and `lines`, the number lines worded once:
   `accuracy` ("Accuracy: 100%."), `before_after` ("With column names only: 40%. With
   metrics: 100%.") and `small_set`. Write the result from these, as [show the
   score](#show-the-score) describes. Never work a number out yourself, and never show one pass's
   score without the other. Its `show_first` is the result's card, shown as [show the
   score](#show-the-score) says; its `report` and `bars` are for a reader who asks for detail.

## Show the score

The result is a win moment: write it warm, specific and celebratory wherever it truthfully can
be, a small set included. It comes first, after its card where one is drawn, with nothing else around it: no setup recap, no list of
commands, no closing summary. I build and test, you choose, your agent answers: say it that
way, in plain words, with no tool or file names.

**The card first.** `EVAL before-after` (on a demo, `ACC result`) hands over the before-and-after
card in `show_first`, with every question's mark: show it before the result, as its `side view`
line says. The text then leaves out the banner and `lines.before_after`, which the card shows.
With the side page open, the card counts the
questions that changed and the page lists each one with both answers, under the same numbers:
never list them in the chat as well.

**One question.** When the person asks for a question of the check by its number
("show question 5"), run `CHECK question --evals <evals-run> --n <N>`. With `page`, in the
desktop app, open it in the browser pane (your browser tool's navigate call) and show the pane,
with no words. Otherwise answer in three lines from `question`: the question,
the known answer beside your agent's, and, for a miss, its `cause` in plain words.

**What it holds, in this order.** The script computes every number; you write the words.

1. The banner, only when every question is right and no card is drawn: `ACC result`'s `banner`,
   as plain lines.
2. The accuracy first: `lines.accuracy`, and in the same line what it means for this outcome.
3. Before and after, as percentages, where no card is drawn: `lines.before_after`. Counts only where they add something
   (a set of 3 reads better as "all 3").
4. One line on what made the difference, in the person's terms: the metric or rule that turned
   answers around (`turned_around` names them by number), never how the check ran.
5. The misses after, under their numbers, as `EVAL report`'s `misses_text` prints them.
6. With `small_set`, after the celebration, `lines.small_set` as it is.
7. Only when `CHECK load` returned `generated: true`: "These questions come from what your team
   already asks. So the score shows your agent can answer those. It doesn't show how it does on
   new questions." With `generated: false` (a set the person brought) say nothing about where
   its questions came from.

Never in the chat: bars, the card's numbers said again in the text, counts of answers right or wrong both ways, how many answers
a judge decided, the score line said again in other words, or "schema only". The raw pass is
"column names only" and the context pass "with metrics" everywhere the person reads. The full `EVAL report` keeps those details
for a reader who asks.

**Never claim a lift that isn't there.** Write by `outcome`:

- **ahead**: celebrate the gain and name what made it.
- **tie**: celebrate the accuracy and that the metrics held up. Never say they made the
  difference. Below 100%, the misses say what to sharpen.
- **behind**: stay upbeat and say what to fix. Never explain it away.

Examples, each a whole result as it reads where no card is drawn (with a card, drop the banner and
the before-and-after line):

```
Ahead (8 questions):
Accuracy: 88%. Your agent gets 7 of 8 right.
With column names only: 25%. With metrics: 88%.
Net revenue's rule, after refunds, turned five answers around.
<misses_text>

Tie (5 questions, every one right):
<banner>
Accuracy: 100%. Your metrics held up on every question.
With column names only: 100%. With metrics: 100%.
Your tables already name these clearly, and your agent answered each from the metric your team uses.

Behind (6 questions):
Accuracy: 50%. A good base, and the misses show exactly what to fix.
With column names only: 67%. With metrics: 50%.
Two answers used an older rule for active accounts. Fixing it should win them back.
<misses_text>

Small set (2 questions, ahead):
<banner>
Accuracy: 100%. Both questions right.
With column names only: 50%. With metrics: 100%.
Gross margin came out right because your agent used the dashboard's own rule.
Based on 2 questions. Add more for a sharper score.
```

**Where it goes.** With misses and a fix still to offer (the demo's step 3), the result is a chat
message that ends the turn on its reply line. At the end of a check it is the text of the
[ask for more](#ask-for-more) question, with the card drawn just before it: plain lines, no
Markdown, and the banner only where no card is drawn.

On a test again, add `EVAL report`'s `compared_text` after the before and after: it names the run
this one is compared with, where it lives and the questions that changed.

**Every miss has a number, and keeps it.** A question's number is its place in the set, the
same in the list the person confirmed, in every run's report and in a fix. Each miss is four
plain lines under its number: the question; `Tests <metric>`; `Expected <value>. Got <value>.`;
`Why: <one plain sentence>`. No table: they become a question's text.

Before the result, write the why file, `<evals-run>/hillclimb/<variant>/why.json`: for each
missed question id, `{"why": "<one cause from the table below>", "detail": "<one plain
sentence>"}`, read from the agent's answer and SQL against the trusted SQL. `EVAL report` reads it
from there and groups the misses by that cause. A miss you leave out is printed as "Not yet explained", and the
report's `unexplained` names it: explain it and print the report again.

Write the `Why` value exactly. The report prints the cause as `Shown`, and so do you in chat.

| Why | Shown | Means |
| --- | --- | --- |
| Different rule | Different definition | It used a metric whose formula differs from the trusted SQL's (another denominator, another status) |
| Different filter | Different filter | Same formula, another population or window |
| No definition | No metric fit | No metric covered it, so it wrote its own SQL |
| Query failed | Its SQL failed | Its SQL did not run |
| Question asks the opposite | Question asks the opposite | The answer is the trusted result's complement (the share rejected where the SQL counts the share approved), and both rank the same. The question's wording, not the context, is wrong |

Report the miss as the set states it, without doubting the set. Name the metric involved when there is one. `harness_error` and `incomplete` questions leave
the count; name how many (`result.left_out`). How many answers a judge accepted stays in the
full report, never in the chat.

## Test again

For a Trident draft retest, use [check a metric](#check-a-metric).

Called again on a project eval folder that already has a score, after the context changed: run the test
on the same eval folder as the next variant (`v1`, then `v2`) on the same questions, with no new questions and no
question first. When the caller names a metric version, add one line to
each answering agent's prompt: "If you use <metric>, read it at version <N>; read every other
metric at its released version." Never list only the changed metrics: an agent told to read
those reads nothing else. Show the new result as [show the score](#show-the-score) describes,
with `EVAL before-after --before raw --after <vN>` and `EVAL report`'s `compared_text`: it names
the run this one is compared with, when that run was scored and where it lives (on this
machine, or saved to Atlan Trident once the check is saved), then the questions that changed, by
number. A comparison whose other run the person cannot find is no comparison. `EVAL compare
--a baseline --b v1` gives the same change as numbers when asked. The raw-source pass is not
run again: the source did not change.

When the person asks to test only some questions again ("test question 5 again"), run the next
variant with `EVAL todo --questions <numbers>`: only those run, and the side page shows their new
answers beside every other question's last one. Say how each did in one line ("Question 5 is
now right."), with no new score or card: a score counts every question, so it comes from a test
again on all of them.

A comparison is only ever with a run of this same eval folder. When the person asks to compare
with another run (an older check, another set), `CHECK start` lists the project's eval folders
under `checks`: ask which one, once, and say which you used. Never pick one silently, and never
compare runs graded on different questions.

## Ask for more

Right after the result, at the end of every check, ask for more to build from. `CHECK next
--evals <evals-run> --run <run>` returns `lead`, `question` and up to 4 `options`, chosen from
what this run could not read or left out, biggest gap first, with `keys` naming each. Never add,
drop or reorder an option, and never write one from memory.

Ask one native question: its `question`, whose text is the result (as [show the
score](#show-the-score) describes, plain lines), a blank line and `lead`, and its `options` as
they are. Where the host has no question tool, print that text, then the options as plain lines,
and stop. On each answer:

| Key | Option | What happens |
| --- | --- | --- |
| `past_queries` | Let me read your past queries | When they could not be read (`gaps.history_unreadable`), give the person the ask from its description to send their admin, then close. You never change a permission. When they say it is granted, or when the queries were readable but not used, build again with past queries (`analytics-build`) and check again. |
| `other_pages`, `another_dashboard`, `a_dashboard` | Add the other pages, Add another dashboard, Add a dashboard | Build again from it with `analytics-build`, then check again on the same questions. |
| `tables` | Name the tables your team uses | Ask which tables in plain chat, build again with them, then check again. |
| `own_questions` | Add questions of your own | Ask in plain chat for each question and the SQL that gives its known answer (theirs, or a past query or tile they name). Write them as a set in `.atlan-analytics/evals/sets/` and test it as a set the person brought. |
| `save` | Save this score to Atlan Trident | [Save the check](#save-to-atlan-trident), then close. Offered only with 5 questions or more. |
| `done` | I'm done | Close. |

Close is the last step: `PROJECT question close`, its message as it prints. A pick that builds
again hands over to that build, which ends on its own. The demo ends on its own next step
instead, as its [result](../../analytics-demo/references/accuracy.md#5-the-result) says.

## Save to Atlan Trident

Offered in [ask for more](#ask-for-more) when the set holds 5 questions or more, as "Save this
score to Atlan Trident", "Save this score to Atlan Trident, so your team can see it." Never explain how the
SQL is kept. The caller gives the workspace; this skill registers nothing, and no agent is needed. Atlan
holds a run without a subject: the set, each run and its scored answers are saved, and only the
per-question sessions, which Atlan ties to an agent, are left out.

1. `EVAL init --workspace-id <workspace>` records it on the eval folder. When the check's agent is
   already registered, add `--agent-id <id>` and its runs are listed under it.
2. Publish each run in this order, so Atlan shows what the context changed and then what each
   fix changed: the raw-source pass first, `EVAL publish --variant raw --no-transcripts`; then the
   context pass against it, `EVAL publish --variant baseline --baseline raw --no-transcripts`;
   then for each test again `EVAL publish --variant <vN> --baseline <the run before it>
   --no-transcripts`. Each with
   `EVAL publish-ack` until `"step": "done"`, as
   [publish](../../eval-generation/references/publish.md) describes: `--ids` for every step but
   `results`, which this skill acknowledges with its tool result (`--responses`), so publish-ack
   checks each saved score against the run's. Send each
   call's arguments exactly as `publish` printed them. When `publish-ack` returns `MISMATCH`, a
   saved score differs from the run's: stop and follow its `fix` before publishing anything else.
   A refused create of the scorer means the workspace already holds `result-match`: find it with
   `registry__search_artifacts` (`kind` `scorer`, that workspace) and pass its id with `--ids`.

The first run saves the set (its questions and a digest of each trusted SQL, never the SQL) and
the run as an experiment, each answer with its SQL and score. The raw-source pass is named "column names only", the context pass "with metrics" and each later run "with metrics, test <N>", so they read as a comparison. Never the answering agents'
transcripts: they hold this machine's commands and paths. Each later run is an experiment
linked to the one before it, so the workspace shows the score move. Then `CHECK link --evals
<evals-run> --org <organization slug>` gives the Atlan pages: `runs` (every run of the check) and
`last_run` (the last one against its baseline, the page to give the person). The slug is the one the context's proof links use
([definition links](../../analytics-ask/references/definition-links.md)). Return each run's
`experiment_id`, the workspace and both links.
