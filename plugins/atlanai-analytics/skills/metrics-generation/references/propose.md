# Propose a metric from this conversation

`/atlanai-analytics:metrics-generation propose` sends a correction to the agent's issue or
proposes a new metric to the workspace's owners. The metric changes only on owner review.

## 1. Name the gap

Use the question and answer to identify the measure and workspace. If the person corrected a
published metric's number, follow section 2. If the answer found no published metric for the
measure, follow section 3. If neither is clear, ask what they want to propose.
Use the Atlan Trident session and tool runners from the shared conventions.

## 2. File a fix to a published metric

1. If the conversation ran without a registered agent, stop here. Say "A published metric's
   fix needs the agent that answered so it can be tested. Ask the agent to answer using
   this metric, then propose the fix from that session."
   Otherwise, identify the answering session in Atlan Trident. If its ID is missing, ask for
   its session link. Read it with `registry__get_artifact` if you need the agent ID.
   Its `metadata.subject_kind` must be `agent` and `metadata.subject_id` identifies the agent.
   Never substitute a harness name, local trace ID or the MCP connection's session ID.
2. Read the metric's current head with `registry__get_artifact`, asking for
   `properties: ["definition"]` without a release selector. Keep its `version_ordinal` with
   the draft. Use [the metrics engine](metrics-engine.md) and
   source evidence to check changes to the calculation, population or source. Draft one to six
   `replace_block` changes. Use the metric's block IDs, such as `formula`, `source.sql` or
   `mandatory_filters`. Also replace any worked SQL example the change affects
   (`example-1-sql` is the first example). Give the full replacement as text. Use plain text
   for formulas and SQL, a JSON array for filters, joins or source parameters, and one line
   per exclusion. Keep unaffected entries. Explain each change in your own words. Keep the
   person's wording in the conversation evidence.
3. Before filing, [check the workspace's existing proposals](propose-record.md#check-for-a-duplicate-first).
   If a ready proposal already covers this metric and the same edits, direct the person to
   that review in Metric Studio and stop. Otherwise preview the metric, the agent's issue as
   the destination, the conversation evidence and the block changes. After approval, find
   `extension__eval__propose_metric_fix` on the Atlan
   server. In search mode, pass that name and these `arguments` to its write runner
   (`mcp__call_write_tool`). Put the MCP session ID and rationale beside `name` and `arguments`.

   | Argument | Value |
   | --- | --- |
   | `subject`, `agent_id` | The metric ID and the registered agent ID from the answering session |
   | `base_version_ordinal` | The integer head ordinal the draft was checked against |
   | `conversation` | `{session_id, feedback, questions}` with the answering session's Atlan Trident ID and the person's own words about what was wrong |
   | `conversation.questions` | One to ten questions in conversation order. Each has the original `question` and its `at` time in RFC 3339. Include `expected_value` as text only when the person gave one. Ask for missing times before filing |
   | `changes` | One entry per affected block, such as `{"op":"replace_block","block_id":"formula","proposed_text":"COUNT(DISTINCT order_id)","rationale":"Count each order once across its line items.","evidence":[]}` |

4. On `ready`, use the returned issue to tell the person where it was filed. For a calculation
   change, say "I filed the fix on the agent's issue for testing.
   The metric's owner can review it on the issue or the metric's page." A supplied expected
   value is a test case. For a wording-only change, report the owner review.
   - `refused`: explain the named field and rule in plain words. Revise that block and
     preview the correction again.
   - `409 stale_base`: read the current head, explain what changed and preview the revised
     blocks. Wait for approval of that revision before filing. Do the same if a head read
     shows the approved draft is already stale.
   - `422 invalid_field`: use the field and detail. For an unverified read, say the service
     could not verify that this conversation read the metric. Ask the person to propose it
     from the agent session that did. For a missing agent, harness or mismatched session, use
     the agent-session step above.
   - `404`: name what was unavailable. For an unavailable agent, ask the person to propose
     again from a session with an accessible registered agent that read the metric.

End the fix here on every outcome. Never write a workspace file for a conversation fix.

## 3. Check and draft a new metric

Confirm the measure and workspace. Search the workspace under likely names with
`registry__search_artifacts`, kind `metric`. If a metric already covers the measure, point the
person to it and stop. Check for [an existing proposal](propose-record.md) before drafting.

Generate the definition through [the main metrics engine](metrics-engine.md) from source-backed
model or SQL evidence, using related released metrics to establish population, filters and
scope. Complete its gates and use the exported definition in the proposal. Without execution
access, record that check limitation in the rationale.

## 4. Attach this conversation to the new metric proposal

Run `EVAL session-run`, that is
`python3 "<build-dir>/scripts/analytics_eval.py" session-run`, with `<build-dir>` the `analytics-build` skill directory
(from Codex, add `--harness codex --session-id <its session id>`). Its `trace_id` names the
trace this session becomes once the desktop app syncs it. Add one
`evidence.runs` entry per question: `{trace_id, agent, question, asked_by, at}`, where `agent`
is the talk-to-data agent that answered, or the harness when the person asked directly,
`asked_by` is the person's name when the conversation shows it, or `"unknown"` (don't ask just
for this), and `at` is when they asked, in UTC, or the time of this
propose run when the conversation does not show it. Tell
the person: "In Metric Studio, the owners see your question, who asked it and when. A link to
this chat works there once this session syncs to Atlan."

## 5. Preview and file the new metric proposal

Preview the target workspace and [the proposal record](propose-record.md). After a yes,
create the workspace file with `registry__create_artifact`. Name it
`propose-new-<metric>-<YYYYMMDDHHMM>` at `improvements/metric/new-<metric>-<YYYYMMDDHHMM>.json`.

If Atlan Trident refuses the write because the person can only view the workspace, keep the
proposal in the reply. Say "You can only view <workspace>, so I couldn't file this. Here it
is in full." Give the draft and end with "Anyone who can edit <workspace> can file it."

On success, tell the person "Filed proposal <id>. Its owners review it in Metric Studio's metrics list in
Atlan." (`suggestion=<file id>` opens it there directly.)
