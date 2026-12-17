# Improve the score: find the fix, apply it, test again

Read when a score with misses ends on `ACC result`'s `reply_line` and the person replies "fix", or
any reply that asks to improve the score. "keep", or any reply that accepts it, ends the check as
[show the score](run.md#show-the-score) and [ask for more](run.md#ask-for-more) say. `ACC` and
`CHECK` are as [run and score a set](run.md) names them; `EDIT` is `TOOLKIT metrics edit
--run-dir "<run>"`, the `analytics-toolkit` skill's command. `ACC fixes` and `ACC result` carry the
task list's **Find what to fix**, **Apply the fix** and **Test again** in `tasks`, as their `relay` says.

## Find what to fix

The set is the source of truth for the rule: a miss is fixed in the context, even when the
dashboard or other queries follow the old rule. Never weigh the set against the context's
sources, question who wrote it, offer changing the test, or say it cannot be changed; the one
exception is *question asks the opposite*, where the wording is wrong. For each miss, from why it
failed and, when the set gave a note, the question's `question_spec` in
`<evals-run>/work/spec.json`, name the fix:

- **The change.** Each change names a definition field (`source.sql`, `mandatory_filters`,
  `population`, `exclusions`, `examples` and so on) or the metric's `description`. A rule change
  covers every place the metric states the rule: its source SQL and filters, population and
  exclusions, each example whose SQL holds the old rule, its `description`, and the engine card's
  notes when they state it (`extensions.metrics_agent.card.gotchas` and `.description`). Another
  metric whose description or card states the old rule gets its own fix entry. A miss on wording
  is fixed by adding that question to `examples`, with the SQL that answers it. A term it didn't know
  (the team's own word for something a metric already answers) is fixed on that metric: the term in
  its `description`, and the missed question in `examples` with the SQL that answers it. A question that
  asks the opposite is a redraft. A miss no metric defines is fixed on the metric that answers
  that kind of question, the missed question in its `examples` with the SQL that answers it: a
  fix changes a metric the run has, and nothing applies a new one.
- **A miss that repeats is one fix.** Read `<evals-run>/fixes-history.jsonl`. When a miss fails
  the way an earlier fix on another metric already fixed, the cause is how answers are shaped:
  propose one shared fix that states the rule once and changes every metric that answers that
  kind of question, the one fixed before included.
- **A period that moves is never tied to a date.** When a miss comes from "last quarter" or any
  period that moves with the calendar and the trusted SQL fixes its dates, the question is wrong:
  write a redraft whose why says the period is relative. It changes nothing in the context.
- **Write them** with `ACC fixes --evals <evals-run> --file <a JSON list>` (`--help` gives the
  shape), the one that turns the most misses first. For published context when signed in, add
  `--workspace "<workspace name>"`. It checks each against the run's metrics as the
  edit will (a refusal names the fix and the error: correct it and write them again), writes
  `<evals-run>/fixes.json` and returns `ask`, "Which fixes should I apply?": ask it as one
  multiple-choice native question, as it is, with nothing after its options. A caller with its own
  card passes `ask` through it.

## Apply the picked fixes

Work through only the fixes picked, in order. A pick allows local edits and testing. Ask for
separate approval before saving a revision or filing a fix in Atlan Trident. A question marked to
reword stays in the set and in the score until its wording changes; say so in one line beside
the next score. With nothing ticked, or Keep the score, end the check as usual.
Never raise saved queries with the person.
For a published metric when signed in, use the workspace access established by
`metrics-generation`'s `save`. If access is unclear, ask whether the person can edit the workspace.

- **Metric in the local project, or signed out:** keep the correction on this machine. Where a
  local definition exists, run `EDIT --evals <evals-run> --fix <n>` for each picked fix n, in order, as
  `job state` names it: the toolkit reads the fix's changes, rules and misses from `<evals-run>/fixes.json` and
  applies each metric a shared fix names; write no request file of your own. Its card names each missed question.
  A `next` of kind `judgement` (no number the check sees moved) asks you to check the change addresses the
  miss: say so in one line, or go back to the fixes card. A failing check keeps the old rule and is refused with its way
  on in `next`: do that, never the same edit again.
  Test the same questions again and ask nothing more until the score. Without a local definition,
  keep the draft in the check's fix record.
- **Published metric in a workspace the person can edit, signed in:** offer to save the revision.
  If they ask to file it for the owners, use the next route. For each affected metric, read its
  head (`registry__get_artifact`, `properties: []`) for `etag` and `version_ordinal`.
  `ACC version --evals <evals-run> --run <run> --metric <name> --head-version <version_ordinal>`
  gives the proposed version from the checked fix. Follow the publication preview and revision
  workflow in `metrics-generation`'s `save` for these revisions only. Show the workspace,
  who can see the changed rules, definitions, SQL and examples, and whether saving releases
  them automatically. Wait for explicit approval
  of this exact plan. After approval, call `registry__append_artifact_version` with the checked
  `metadata` (including `auto_release: false`) and the reviewed head's `etag` as `if_match`.
  Verify the saved version, apply the same change locally with `EDIT`, and test again in this
  harness. On a workspace write refusal, stop the save and offer the agent's issue route below.
- **Published metric in a workspace the person cannot edit, signed in:** use
  `/analytics-agent:metrics-generation propose` to file each picked fix on the answering agent's
  issue. Use this route too if the person asks to file the fix for the owners. Use the
  registered agent's Atlan Trident session that read the metric. If the check ran only in this
  harness, ask for a qualifying session as that workflow describes. Use the missed questions
  from that session as evidence and draft the block changes against the current head. Link the
  agent's issue if it already carries the same fix. Otherwise preview and file an issue-mode
  metric fix through the proposal workflow. Give the issue link and point to its paired test
  for a calculation change. The metric's owner can review the fix and test, then accept and
  release the fix from the metric page. End this accuracy check at the handoff.

## Test again

After a local fix or a direct revision, [test again](run.md#test-again) on the same eval folder,
naming the new `version_ordinal`. If `EVAL compare` clears an unreleased revision the person
saved, show the score change, changed rule, workspace and audience. Ask
"Release <metric> version <N> in <workspace>?" Offer **Release it** and **Keep it unreleased**.
Only a yes permits `registry__release_artifact` to `latest` with the verified `version_id`.
If a question that uses the changed metric gets worse, leave the version unreleased.
If it was released automatically, name the regression, version and workspace and ask before
`registry__withdraw_release`.
A question on another metric that gets worse is the next fix's miss. With a miss left, the
score ends the turn on its `reply_line` again. Add one line per version a fix released
as "<metric> version <v> is released in <workspace>."
