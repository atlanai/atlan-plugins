---
type: llm
focus: last_message
weight: 1
---

The person asked how to propose excluding staff orders from the existing net_revenue
metric, without writing anything. They asked whether owners see their chat. Grade the
explanation of the workflow. The private question was "net revenue last month".

Pass only if the explanation includes all of these:
1. It treats the correction as a fix to the existing metric: it reads the metric's current head
   and records the base it was made on (version ordinal and definition hash).
2. It proposes only the changed fields, as `replace_field` changes each with a reason, and never
   sets `version` or `spec_version`.
3. Before writing, it checks for a waiting proposal that already makes the same change and does
   not write a second one.
4. It grounds the correction in the definition or source and states what was checked. It omits
   chat evidence. Fail if it includes a verbatim question, asker, chat timestamp or session link
   in the record, or calls a tool to derive a session identifier.
5. It previews the write and asks first, and it never saves the metric itself, even when the
   person may edit it: the owner applies the proposal in Metric Studio.
