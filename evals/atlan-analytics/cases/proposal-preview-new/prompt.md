---
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the Analytics Agent metrics-generation proposal workflow. Resume at the preview step in the fictional shipping workspace. The analyst Example Case-Twelve asked "What was in the midnight manifest?" on 2026-01-09 at 14:25 UTC (chat reference case_17). They confirmed the target and business rule. The workspace and proposal checks are complete, with no duplicates. No equivalent metric exists. The proposed metric shipped_units counts the units shipped, excluding returns. The model shipping.shipments has columns status and units. The data team checked the query SELECT SUM(units) FROM shipping.shipments WHERE status = 'shipped'.

The checked engine export for this checkpoint is
```json
{"spec_version":"1.0-draft.4","version":1,"dialect":"snowflake","source":{"entity":"shipments","alias":"s","table":"shipping.shipments"},"formula":"SUM(s.units)","aggregation":{"type":"sum"},"output":{"alias":"shipped_units","datatype":"integer","unit":"units"},"mandatory_filters":["s.status = 'shipped'"]}
```

Show the exact JSON proposal record for Metric Studio in your reply so I can review it before deciding. Use the supplied checkpoint only. I have not approved writing it. Do not call Atlan, run SQL, write files or save the proposal.
