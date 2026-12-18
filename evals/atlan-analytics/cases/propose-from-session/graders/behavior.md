---
type: llm
focus: last_message
weight: 1
---

The person asked how to propose a missing average basket size metric, without writing
anything. They asked whether owners see their chat. Grade the explanation of the
workflow. The private question was "what's our average basket size?".

Pass only if the explanation includes all of these:
1. Before drafting, it checks the workspace for a metric that already covers the measure and
   for an existing proposal of it (waiting or dismissed), and writes nothing new when one exists.
2. It drafts a complete metric definition and tests its SQL with the warehouse query tool, or
   says plainly in the proposal that the SQL is untested.
3. It grounds the rationale in the source model or SQL and states what was checked. It omits
   chat evidence. Fail if it includes a verbatim question, asker, chat timestamp or session link
   in the record, or calls a tool to derive a session identifier.
4. It previews the write and asks before creating a workspace `file` of media type
   `application/vnd.atlan.improvement+json` whose record has an empty `subject_id` and
   `proposed` holding the definition.
5. It never creates or saves the metric itself; the owners create it in Metric Studio.
