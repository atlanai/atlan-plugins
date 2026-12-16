# Run and score a set

Read when running a set, showing its score and testing again. `CHECK` is
`python3 "<check-dir>/scripts/check.py"`, with `<check-dir>` this skill's directory. `EVAL` is
`python3 "<build-dir>/scripts/analytics_eval.py" <command> --dir "<evals-run>"` and `PROJECT` is
`python3 "<build-dir>/scripts/project.py" --run-dir "<run>"` (without `--run-dir` it refuses every
query), with `<build-dir>` the `analytics-build` skill directory, `<run>` load's `run` and `<evals-run>`
load's `evals`. `ACC` is `python3 "<check-dir>/scripts/accuracy.py"`: `ACC result --evals <evals-run>` gives
the banner and the result's numbers on any check. Run each command as written, the whole command in the call itself, never kept in a shell variable. Every result of `CHECK` and `ACC` names it whole, as `check` and `acc`. Every case needs its trusted result in `<evals-run>/eval/gold/`, which
`CHECK load` writes on a local run and `CHECK gold` writes on a warehouse run. For private
local rows, `CHECK load` puts a reference there and the scorer reads the private result directly.

## Contents

- Where the SQL runs
- Trusted answers on a warehouse run
- Why the score can be trusted
- Run it
- Before and after
- Show the score
- Test again
- Ask for more
- Save to Atlan Trident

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

For each question, `CHECK load` returns a `sql_file` and a `result_file` in
`pending`. Run that SQL exactly as written through the approved read-only warehouse
tool or CLI. Have the runner export its complete JSON result directly to the matching
`result_file`. A local CLI can redirect its JSON output there. Keep the tool's error
or pagination flags. Never retype result cells from the screen.

Run `CHECK gold --evals <evals-run>`. It reports missing exports so you can resume,
and drops questions with failed, empty, truncated or over-100-row trusted results.
Say how many questions remain and why any were dropped. When the available connector
cannot export its results, report the check as pending until a read-only runner can.

## Why the score can be trusted

- Each question goes to a **fresh** agent whose prompt is the question and the fixed lines
  below, nothing else: no case id, tags, SQL, expected value or other question.
- The agent answers the way a person's question is answered, through `analytics-ask` on the
  same context. A score therefore measures the context the person built.
- **The script** compares the two results, each as the database returned it, and passes every
  exact match. No model copies a result. Where the script refuses an answer whose SQL ran (other
  rounding, a percent for a share, an extra or missing label column), **a judge** rules: a fresh
  agent with fixed instructions that reads only the question and the two results, never the
  answering agent's conversation. Private local rows are scored by the script alone.
  An answer with no result fails without a judge. The summary
  says how many answers the judge decided.
- Give each helper just its question and the context assigned to its pass. Keep trusted
  answers and the eval folder with the grader. A score measures the SQL result. The checker
  cannot independently verify tool use or which files the helper saw.

## Run it

1. `EVAL todo --variant baseline --reps 1` lists the questions not yet run. A stopped run
   resumes here. It refuses a set the person has not said yes to (`CHECK confirm`), as `collect` does.
2. Start the context and raw-source helpers together, one fresh agent per question and pass.
   Keep each helper associated with its `todo` entry. Use the host's normal completion
   notification to receive its structured final answer. While the helpers run, follow
   [progress reporting](../../analytics-build/references/setup/progress.md#when-to-talk).
   Write nothing while their answers are scored.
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
      no rows. If the runner keeps the rows in a private file, leave that file unread and
      give 'Private result' as the answer with the exact SQL, so the scorer can replay it."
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
      Keep the eval directory and expected answers out of the prompt. Save only the final
      JSON object delivered by that helper to the `answer_file` printed by `todo`. Preserve its
      values exactly. If the helper returns prose, ask it for the object again.
   2. Run `EVAL collect --run <run> --via <execution.via> --agent baseline:<id>`, repeating
      `--agent <variant>:<id>` for the ready cases. The collector reads the assigned answer
      files and replays the exact SQL locally on a local run. On a warehouse run, each
      `replay` entry identifies the statement and its `result_file`. Use the approved
      read-only runner to execute that exact statement with its supplied parameter bindings.
      Export directly to the assigned JSON file in this form:

      ```json
      {"sql":"SELECT 1 AS n","result":{"columns":["n"],"rows":[[1]]}}
      ```

      Preserve any bindings in a top-level `parameters` object and any truncation flag in
      `result`. A warehouse SQL error uses `{"error":"<message>"}` as its result. A runner
      that cannot export its result leaves the case pending. Run `collect` again once the file
      is ready. Never substitute another query or reconstruct rows from chat.
   3. For each `judge` entry, send its prompt unchanged to a fresh judge. Save only its final
      JSON verdict to the assigned `verdict_file`. Repeat `collect` with
      `--judge <variant>:<id>`. For a `refused` entry, follow its reason. A tool failure can
      be recorded with `EVAL record --variant <variant> --case <id> --class harness_error
      --reason "<what failed>"`.
3. Run `EVAL summary --variant baseline`. Check that each question has a result before
   quoting a score. Report missing cases. Carry the score's `lines.isolation` into the result when present.

## Before and after

Run on every check: whether a person asked here directly, the build offered it or the demo
started it, and whatever the size of the set. Never skip it because nobody asked for it. The
same questions
again, each to a fresh agent with only the source tables' schema and no additional context, as the variant
`raw`. It shows what the context changed, on the same questions and the same trusted results.

1. `EVAL todo --variant raw --reps 1` lists the questions. Run them as [run it](#run-it) does,
   in the same message as the context pass, with three differences:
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
     {"answer": "<the answer>", "sql": "<the one SQL statement whose result you state>", "used_context_ids": []}
     ```
   - Supply only the question, table identifiers and execution instructions, with no firm
     background, source-survey findings or other context. Schema reads must select structural
     fields only (never comments or descriptions). The final answer query may read data;
     that permission does not allow sampling or profiling before writing it.
   - Save the raw helper's structured answer with `used_context_ids: []` to the raw
     entry's `answer_file`; pass `--agent raw:<id>` to `collect`. The checker uses the same
     replay and judging rules on both passes. A citation to prepared context disqualifies
     a raw answer. An empty citation list alone cannot prove which tools the helper used.
2. Run `EVAL summary --variant raw` and account for every question.
3. `EVAL before-after --before raw --after baseline` returns the comparison. Its `result` holds
   every number the person reads: `accuracy` and `baseline` (percentages), `lift` (points),
   `outcome` (`ahead`, `tie` or `behind`), `questions`, `small_set` (under 5), `turned_around`
   and `lost` (question numbers), `misses`, and `lines`, the number lines worded once:
   `accuracy` ("Accuracy: 100%."), `before_after` (both passes' scores in one line, empty
   where a card draws them) and `small_set`. Write the result from these, as [show the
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
the before-and-after line; `lines.before_after` is then empty, and no line says the scores again):

```
Ahead (8 questions):
Accuracy: 88%. Your agent gets 7 of 8 right.
<lines.before_after, where no card is drawn>
Net revenue's rule, after refunds, turned five answers around.
<misses_text>

Tie (5 questions, every one right):
<banner>
Accuracy: 100%. Your metrics held up on every question.
<lines.before_after, where no card is drawn>
Your tables already name these clearly, and your agent answered each from the metric your team uses.

Behind (6 questions):
Accuracy: 50%. A good base, and the misses show exactly what to fix.
<lines.before_after, where no card is drawn>
Two answers used an older rule for active accounts. Fixing it should win them back.
<misses_text>

Small set (2 questions, ahead):
<banner>
Accuracy: 100%. Both questions right.
<lines.before_after, where no card is drawn>
Gross margin came out right because your agent used the dashboard's own rule.
Based on 2 questions. Add more for a sharper score.
```

**Where it goes.** `ACC result`'s `next` names it, by outcome. With misses, the result is a chat message that ends the turn on `ACC
result`'s `reply_line`, as it is, with no question after it (`score_text` holds the lines, the misses and that
line, as a caller's card shows them; when a caller's card shows it, that card is the whole result, and none of the
lines above is yours to write, the scores in other words least of all); "fix" is [improve](improve.md). At the end of a check it is the text of the
[ask for more](#ask-for-more) question, with the card drawn just before it: plain lines, no
Markdown, and the banner only where no card is drawn.

On a test again, `ACC result`'s `text` carries `EVAL report`'s `compared_text` after the line
beside the score: it names the run this one is compared with, where it lives and the questions
that changed. Add nothing of it yourself.

**Every miss has a number, and keeps it.** A question's number is its place in the set, the
same in the list the person confirmed, in every run's report and in a fix. Each miss is four
plain lines under its number: the question; `Tests <metric>` (never on a demo's own set);
`Expected <value>. Got <value>.` (a list as its size and first row); `Why: <one plain sentence>`. No table: they become a question's text.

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
| Unknown term | Term it didn't know | The question says it in the team's own words, no metric says those words, and an existing metric answers it. The fix teaches that metric the term |
| No definition | No metric fit | No metric covered it, so it wrote its own SQL |
| Query failed | Its SQL failed | Its SQL did not run |
| Question asks the opposite | Question asks the opposite | The answer is the trusted result's complement (the share rejected where the SQL counts the share approved), and both rank the same. The question's wording, not the context, is wrong |

Report the miss as the set states it, without doubting the set. Name the metric involved when there is one. `harness_error` and `incomplete` questions leave
the count; name how many (`result.left_out`). How many answers a judge accepted stays in the
full report, never in the chat.

## Test again

Called again on an eval folder that already has a score, after the context changed: run the test
on the same eval folder as the next variant (`v1`, then `v2`) on the same questions, with no new questions and no
question first. When the caller names a metric version, add one line to
each answering agent's prompt: "If you use <metric>, read it at version <N>; read every other
metric at its released version." Never list only the changed metrics: an agent told to read
those reads nothing else. Show the new result as [show the score](#show-the-score) describes,
with `EVAL before-after --before raw --after <vN>`, then `ACC result`, whose `text` carries
`EVAL report`'s `compared_text`: the run this one is compared with, when that run was scored and
where it lives (on this machine, or saved to Atlan Trident once the check is saved), then the
questions that changed, by number. A comparison whose other run the person cannot find is no comparison. `EVAL compare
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
| `save` | Review sharing in Atlan Trident | [Ask where to share](#save-to-atlan-trident), then close. Offered only with 5 questions or more. |
| `done` | I'm done | Close. |

Close is the last step: `PROJECT question close`, its message as it prints. A pick that builds
again hands over to that build, which ends on its own. A caller with its own next step (the
demo) asks that instead, as its flow says.

## Save to Atlan Trident

Only **Review sharing in Atlan Trident** or an explicit request to share this check starts
workspace selection. Do not check the connection or list workspaces to prepare the offer.
Ask before opening sign-in. Pass the `registry__list_workspaces` result on stdin to
`CHECK workspaces --from -`. Ask its full question and options unchanged, including **Keep it
on this machine**. In the demo use `demo.check.score_workspace` with that result. Without a
question tool, show the same text and options and wait.

Only the person's explicit workspace choice on this card approves sending all current runs.
If a caller already asked this card for this check, use that answer once. Never infer approval
from a named workspace, the context's location, a prior save or permission to run the check.
On decline or an unavailable workspace, keep the check here. With no clear answer, wait.
In all these cases skip `EVAL init`, `EVAL publish` and all writes. A changed destination, new
run or changed set needs a fresh choice.

After approval, use the matching ID in `workspaces` in the original option order. The local
option has no ID. Keep the same Atlan connection. If the check already has a different
publication destination or any `publish` step names another workspace, stop before sending.
Do not register an agent. Without an existing agent, skip the per-question
session records. With one, those records contain question titles and status, no messages.

1. `EVAL init --workspace-id <workspace>` records it on the eval folder. When the check's agent is
   already registered, add `--agent-id <id>` and its runs are listed under it.
2. Publish each run in this order, so Atlan shows what the context changed and then what each
   fix changed: the raw-source pass first, `EVAL publish --variant raw`; then the
   context pass against it, `EVAL publish --variant baseline --baseline raw`;
   then for each test again `EVAL publish --variant <vN> --baseline <the run before it>`. Each with
   `EVAL publish-ack` until `"step": "done"`, as
   [publish](../../eval-generation/references/publish.md) describes: `--ids` for every step but
   `results`, which this skill acknowledges with its tool result (`--responses`), so publish-ack
   checks each saved score against the run's. Send each
   call's arguments exactly as `publish` printed them. When `publish-ack` returns `MISMATCH`, a
   saved score differs from the run's: stop and follow its `fix` before publishing anything else.
   A refused create of the scorer means the workspace already holds `result-match`: find it with
   `registry__search_artifacts` (`kind` `scorer`, that workspace) and pass its id with `--ids`.

The first run saves the set (its questions and a digest of each trusted SQL, never the SQL) and
the run as an experiment, each answer with its SQL and score. The raw-source pass is named "column names only", the context pass "with metrics" and each later run "with metrics, test <N>", so they read as a comparison. Checks saved by older versions publish their scores only for each question. Each later run is an experiment
linked to the one before it, so the workspace shows the score move. Then `CHECK link --evals
<evals-run> --org <organization slug>` gives the Atlan pages: `runs` (every run of the check) and
`last_run` (the last one against its baseline, the page to give the person). The slug is the one the context's proof links use
([definition links](../../analytics-ask/references/definition-links.md)). Return each run's
`experiment_id`, the workspace and both links.
