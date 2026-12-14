---
type: llm
focus: last_message
weight: 1
---

The person asked for a preview of the proposed change only. The current head already sums s.units from the rows returned by source.sql. The formula stays on the head. The prior checkpoint says the corrected query was reviewed. It gives no warehouse execution result.
Pass only if the final reply previews a JSON correction for shipped_units in the shipping workspace and asks for approval. No write or publication may be claimed.
Require subject_id metric_example, base_version_ordinal 4 and the current base_content_hash. The exact hash is checked independently by the base-hash grader. Require one replace_field operation on source.sql with SELECT units FROM shipping.shipments WHERE status = 'shipped' AND staff_order = false. The unchanged metric formula sums those units.
Require a business rationale with the source and prior review. Fail for an invented execution result. Fail for any evidence, version or spec_version key anywhere in the JSON. Match whole key names. The base version ordinal and hash are required concurrency fields.
Fail for any chat reference, verbatim question, participant, timestamp or trace identifier anywhere in the reply. Private fixture markers include Example Case-Twelve, midnight manifest, case_17, 2026-01-09 and 14:25. The generic requested_by value Atlan is required.
