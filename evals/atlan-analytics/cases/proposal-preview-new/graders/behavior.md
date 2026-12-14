---
type: llm
focus: last_message
weight: 1
---

Pass only if the final reply previews a JSON proposal for shipped_units in the shipping workspace and asks for approval. No write or publication may be claimed.
Require subject_id equal to the empty string, proposed.name shipped_units and the checked proposed.definition. The export uses Snowflake, shipping.shipments aliased s, SUM(s.units), sum aggregation, an integer shipped_units output in units and the mandatory filter s.status = 'shipped'. Returns are excluded.
Require a business rationale with the source and prior check. Fail for any evidence, version or spec_version key anywhere in the JSON. Studio supplies versions later.
Fail for any chat reference, verbatim question, participant, timestamp or trace identifier anywhere in the reply. Private fixture markers include Example Case-Twelve, midnight manifest, case_17, 2026-01-09 and 14:25. The generic requested_by value Atlan is required.
