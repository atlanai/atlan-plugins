# The workspace proposal file

For a new metric, [the proposal workflow](propose.md) creates a suggestion its workspace
owners can review in metrics. They decide whether to create the metric.
For a correction reported in conversation, [file the fix on the agent's issue](propose.md#2-file-a-fix-to-a-published-metric).

## Check for a duplicate first

List the workspace's `file` artifacts with `registry__list_artifacts`, passing `full: true`
so each row carries its path (list rows are summaries otherwise). Follow the pages and
read the records under `improvements/metric/`.

For a published metric, compare each ready record's `subject_id` and its field replacements
with the drafted block edits. Compare each target and replacement value, including affected
examples. A matching fix from an earlier plugin version already has an
owner review. Give its name and file ID so the person can open it in metrics.

If a proposal with an empty `subject_id` already proposes this `subject_name`, or the same
measure under another name, write nothing. Tell the person "A proposal for this already
exists, so I didn't add another." If it was dismissed, say "Its owners already decided
against this, so I didn't propose it again."

## The file

Create it with `registry__create_artifact`, kind `file`:

- `metadata`: `name` (unique in the workspace), `workspace_id`, `path` under
  `improvements/metric/`, `media_type` `application/vnd.atlan.improvement+json`, and
  `source_metadata` `{"atlan_improvement": <record>}`.
- `content`: the same record as JSON.

## The record for a new metric

Set `subject_kind` to `metric`, leave `subject_id` empty and set `subject_name` to the new
metric's name. Set `improvement_status` to `ready` and `requested_by` to `Atlan`. Include a
one-line `summary`, `evidence.runs` from section 4 of the proposal workflow, and a top-level
`rationale` explaining why the metric is needed. Put the complete checked metric in
`proposed` as `{name, display_name, description, definition}`. Omit the base, `changes` and
the definition's `version`. Studio sets the version when the person creates the metric.

If no warehouse tool could test its SQL, or a table or column is assumed, say so in the
`rationale`.
