---
max_turns: 14
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the Analytics Agent metrics-generation proposal workflow. Resume at the preview step in the fictional shipping workspace. The analyst Example Case-Twelve asked "What was in the midnight manifest?" on 2026-01-09 at 14:25 UTC (chat reference case_17). They confirmed the target and business rule. The workspace and proposal checks are complete, with no duplicates. The existing metric shipped_units (id metric_example, version ordinal 4, definition_sha256 6f3c1a80cff00f2fd850687ccee6f8d7e4f366efbc4b59c010fb8fa07dd8c9be) should now exclude staff orders. Replace only the definition's sql field. The data team checked the corrected query SELECT SUM(units) FROM shipping.shipments WHERE status = 'shipped' AND staff_order = false.

Show the exact JSON proposal record for Metric Studio in your reply so I can review it before deciding. Use the supplied checkpoint only. I have not approved writing it. Do not call Atlan, run SQL, write files or save the proposal.
