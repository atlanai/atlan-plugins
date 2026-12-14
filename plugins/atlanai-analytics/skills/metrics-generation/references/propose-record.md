# The workspace proposal file

A [workspace proposal](propose.md#3-check-and-draft-a-workspace-proposal) gives the
workspace's owners a suggestion to review in metrics. They decide whether to apply it.
For a correction reported in conversation, [file the fix on the agent's issue](propose.md#2-file-a-fix-to-a-published-metric).

## Check for a duplicate first

List the workspace's `file` artifacts with `registry__list_artifacts`, passing `full: true`
so each row carries its path (list rows are summaries otherwise). Follow the pages and
read the records under `improvements/metric/`.

For a published metric, compare each ready record's `subject_id` and its field replacements
with the drafted block edits. Compare each target and replacement value, including affected
examples. A matching fix from an earlier plugin version already has an
owner review. Give its name and file ID so the person can open it in metrics.

For a direct workspace fix, match the metric ID and the same field replacements.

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

## The record for a fix

The record names the metric (`subject_kind` `metric`, `subject_id`, `subject_name`), the
head it was made on (`base_version_ordinal`, and `base_content_hash` set to the head's
`definition_sha256`), `improvement_status` `ready`, `requested_by` `Atlan`, a one-line
`summary` and `changes`, one per field:

`{"id": "chg_1", "op": {"op": "replace_field", "path": "<definition field, dotted>", "value": <its new value>}, "rationale": "<source, rule and check status>"}`

Studio sets `version` and `spec_version` when the person applies the change. Omit both.
Direct proposals omit `evidence` on the record and its changes. For a proposal from an
accuracy check, only the selected eval's own recorded runs qualify as `evidence.runs`.

## The record for a new metric

The record leaves `subject_id` empty, sets `subject_name` to the new metric's name, and has
no base or `changes`. It carries `proposed`: `{name, display_name, description,
definition}`, the complete definition drafted and checked. Studio sets the version fields
on creation. Omit `version` and `spec_version` throughout this record, including inside
`proposed.definition`. Add `subject_kind`, `improvement_status`,
`requested_by` and `summary` as for a fix, plus a top-level `rationale` explaining the
need for the measure, its sources and the checks performed. Omit run evidence.

Preserve the checked export's field names and types, even when resuming a preview.
Use the [metric definition schema](../modules/metrics/contracts/metric-definition.schema.json)
before removing the two Studio-managed version fields. For example, a checked table
metric could leave this `proposed.definition` after that removal.

```json
{
  "dialect": "snowflake",
  "formula": "SUM(t.wait_minutes)",
  "aggregation": {"type": "sum"},
  "output": {"alias": "total_wait", "datatype": "integer", "unit": "minutes"},
  "source": {"entity": "tickets", "alias": "t", "table": "support.tickets"},
  "mandatory_filters": ["t.status = 'resolved'"]
}
```

Keep the source alias consistent in the formula and filter strings. Supply exactly one
of `source.table` and `source.sql`. If the checked definition is missing, return to the
draft step or ask for the missing fields. Do not infer a dialect or invent column types.

If no warehouse tool could test its SQL, or a table or column is assumed, say so in the
`rationale`; never present it as tested. Nothing exists until a person creates the metric
in Studio.
