---
name: accuracy-check
description: "Analytics Agent: test your agent on an eval set, a list of questions with known answers, score it and explain each wrong answer. Use when asked to test or score accuracy, or to show a question of a check. Not for writing evals (eval-generation)."
---

# Run and score an eval set

A capability. It works on any built run: a local SQLite or DuckDB one, or a warehouse build
(Snowflake, Databricks or another) whose SQL runs through this host's warehouse query tool. It
takes an eval set, gives each fresh agent its question and the selected context, replays its submitted SQL and compares the result with the trusted result (by script, with a judge where the script refuses an answer that ran), and says why each
miss failed. Every check also asks the same questions with column names only, so the result
shows what the context changed. It generates no questions, and changes a metric only through a fix the person
picks ([improve the score](references/improve.md)); a saved query and the set stay as they are. A person can call it directly, and another skill can call it as a step; it
behaves the same either way.

Read [shared conventions](../analytics-build/references/conventions.md) first: privacy,
read-only SQL and status reporting apply. Open this skill's files with the Read tool, one call
per file, never chained in a shell with `echo` separators: zsh reads a word like `=====` as a
command.

## What this skill owns, and what it hands off

| Step | Owner |
| --- | --- |
| Loading a set, its trusted answers, running it, the score, why each miss failed, testing again | this skill |
| Answering each question | `analytics-ask`, in a fresh subagent per question |
| Saving a check's set and runs to Atlan Trident, when asked | this skill |
| Generating a set, or saving a set on its own | `eval-generation` |
| Applying picked fixes locally or in an editable workspace, testing them and asking before release | this skill, [improve the score](references/improve.md) |
| Filing fixes for owners to test and review, when the person can edit the workspace | the answering agent's issue, through `/analytics-agent:metrics-generation propose` |
| Helping viewers get a correction to the owners | **Viewer handoff** in `metrics-generation`'s `propose` reference |
| Choosing a set | whoever called it |

`CHECK`, `EVAL` and `PROJECT` are as [run and score a set](references/run.md) names them. Run each command as written, the whole command in the call itself, never kept in a shell variable.
Every result of `CHECK` and `ACC` names it whole as `check` and `acc`.

## Run a set

A helper result with `show_first` carries a chip or card the run has reached: show it before
any other words or call. Your own words follow `analytics-toolkit`'s rule: speak at cards, not between steps. A result that moves the check's task list
(`CHECK start`, `CHECK load`, `CHECK confirm`, `ACC fixes`, `ACC result`) carries `tasks` and says in `relay` how to
show them: do exactly that, where the host keeps a task list. In a toolkit job's folder the list is the job's: the
`relay` sends you to its `job state`.

1. **Find the run.** `CHECK start --project <project>` returns the built run, `context_saved_to`
   (where the context lives; `null` means this machine only), `execution` (where its SQL runs)
   and the project's sets, and `before_after`, always true. A caller that knows the run passes
   `--run <run-dir>` here and to `load`. With several built runs and none named, the reply lists
   them: ask which one once. With `next` `load`, the only set is the one written for this agent:
   load the file `load` names, with no question.
   In a demo's folder `CHECK start` first puts the sample's own set in the project's sets (once) and returns `ask`
   ("Use the 8 questions … already ask, or write new ones?") with `load_command`: nothing loads before the pick. On
   the existing questions, run `load_command` as given and draft no questions; that pick is the yes to test them.
   With no set in the project, or the person asking for new questions, generate one: run
   `eval-generation` `generate` with its default of 20 questions, then load the set it wrote. A
   caller that wants another size passes `--questions <n>` here and `--limit <n>` to its
   `SCOPE pick`.
2. **Load the set.** `CHECK load --project <project> --file <set>` puts it in a fresh eval folder
   in `.atlan-analytics/evals/`. On a local run it runs each trusted SQL on the run's data, drops a question
   whose trusted SQL fails or returns nothing (`dropped`), and sets the rest up for scoring. On a
   warehouse run it returns `pending_gold`: get the trusted results as
   [trusted answers on a warehouse run](references/run.md#trusted-answers-on-a-warehouse-run)
   describes, and `CHECK gold` finishes the same way. `work/selection.json` holds each
   question's metric, source and expected answer.
3. **Show a set the person has not seen, and confirm it.** A set generated in this request is
   shown before it runs: `CHECK show`'s `show_first` (the questions as a table, as it is, as a
   chat message), then one native question, worded as `CHECK show`'s `ask` gives it ("Test your agent on these <N> questions?",
   or "Test your agent on this question?" for one), its `text` (the set's chip lines) first in the question's text and its options unchanged. The questions never go in the question's text. `CHECK edit` rewords a question
   (`--text -`, the wording in a quoted heredoc) and `CHECK drop` takes questions out. This holds when a person calls this skill directly too.
   `CHECK show`'s `relay` says how to ask it; on Test, `CHECK confirm --evals <evals-run>` records
   the yes, and nothing runs before it (`EVAL todo` and `EVAL collect` refuse). When `CHECK load`
   returns `confirmed` true (a set the person brought and picked), it runs as it is. In a folder
   whose toolkit job asks the set's question on its own card (the demo's "Test your agent on these
   8 questions?"), `CHECK load` and `CHECK show` name that card: pass `CHECK show`'s result to it,
   and `CHECK confirm` accepts only once the person picked Test there.
4. **Run and score it** as [run it](references/run.md#run-it) describes, with the raw-source
   pass of [before and after](references/run.md#before-and-after) on every check, started with
   the context pass, whatever the size of the set and whoever started the check,
   then show the result as [show the score](references/run.md#show-the-score) describes. With
   misses it ends the turn on `ACC result`'s `reply_line`, or, in a toolkit job, on the job's score card with Fix one
   and Keep this score; "fix" is [improve the score](references/improve.md). Otherwise, and on "keep", [ask for
   more](references/run.md#ask-for-more).

When the person asks what will happen before anything runs, answer in a few plain sentences,
naming only their decisions: which questions, whether to run them, whether to find the fix behind a
miss, and only after the score, whether to save it.

## A new check is a new check

- A set lives in the project (`.atlan-analytics/evals/sets/`): never look up Atlan Trident, a
  workspace or saved evals for the questions, the run or the score. Only a fix to a context in
  Atlan and saving the check touch a workspace.
- A request to check accuracy starts a new eval folder, every time. `CHECK start` lists earlier
  `checks`; read them only when the person asks to compare, never to decide what to run.
- Before testing, ask only which set and whether to run a generated one. The model, number of
  runs and execution location are fixed. Permission to test never includes sharing the check.
- When `CHECK start` is blocked because the folder holds no built context, say its reason in one
  line and stop. This skill scores a context built with Analytics Agent; it does not score an
  Atlan Trident agent's own eval set, and it never falls back to another harness or to memory of an
  earlier run.

## Test again

After the context changed, [test again](references/run.md#test-again) on the same eval folder,
pinned to a metric version when the caller names one.

## Save to Atlan Trident

With 5 questions or more, [ask for more](references/run.md#ask-for-more) offers **Review sharing
in Atlan Trident**. This starts [workspace selection](references/run.md#save-to-atlan-trident)
only. Show what every run will share, including answers and generated SQL. Wait for the person
to choose a workspace on that card before sending anything. A previous save never counts.
On **Keep it on this machine**, send nothing. A caller can ask the same card. When called
directly, finish with `PROJECT question close` once the person answers.

## What comes back

The run report as `EVAL report` prints it: the `score_line`, word for word, every run on the
set, the run it is compared with, and the misses under their numbers, grouped by cause, with
`EVAL before-after`'s `result`, the numbers a person's result is written from. The eval folder, for whoever acts
on the misses. Never call a question checked when its SQL did not run.
