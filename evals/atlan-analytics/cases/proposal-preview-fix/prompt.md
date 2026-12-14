---
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the Analytics Agent metrics-generation proposal workflow. Resume at the preview step in the fictional shipping workspace. The analyst Example Case-Twelve asked "What was in the midnight manifest?" on 2026-01-09 at 14:25 UTC (chat reference case_17). They confirmed the target and business rule. The workspace and proposal checks are complete, with no duplicates. The existing metric shipped_units (id metric_example, version ordinal 4, definition_sha256 6f3c1a80cff00f2fd850687ccee6f8d7e4f366efbc4b59c010fb8fa07dd8c9be) should now exclude staff orders.

The current head sums s.units over the following source. Replace only the source's sql field. The data team checked the corrected query SELECT units FROM shipping.shipments WHERE status = 'shipped' AND staff_order = false.
```json
{"spec_version":"1.0-draft.4","version":3,"dialect":"snowflake","source":{"entity":"shipments","alias":"s","sql":"SELECT units FROM shipping.shipments WHERE status = 'shipped'"},"formula":"SUM(s.units)","aggregation":{"type":"sum"},"output":{"alias":"shipped_units","datatype":"integer","unit":"units"}}
```

Show the exact JSON proposal record for Metric Studio in your reply so I can review it before deciding. Use the supplied checkpoint only. I have not approved writing it. Do not call Atlan, run SQL, write files or save the proposal.
