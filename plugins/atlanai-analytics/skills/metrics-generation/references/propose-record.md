# The proposal record

Read when drafting or writing a proposal in [the proposal workflow](propose.md). A proposal
is what Metric Studio shows a metric's owners as a suggestion to apply or dismiss. Nothing
about the metric changes until a person applies it.

## Check for a duplicate first

List the workspace's `file` artifacts with `registry__list_artifacts`, passing `full: true`
so each row carries its path (list rows are summaries otherwise), and read those under
`improvements/metric/`.

- **Fix:** if a proposal for this `subject_id` is still `ready` with the same change, write
  no other. Tell the person: "A proposal for this already exists, so I didn't add another."
- **New metric:** if a proposal with an empty `subject_id` already proposes this
  `subject_name`, or the same measure under another name, whatever its
  `improvement_status`, write no other. If it was dismissed, say "Its owners already
  decided against this, so I didn't propose it again."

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
