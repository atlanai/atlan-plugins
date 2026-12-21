# Propose a metric or correction for review

`/analytics-agent:metrics-generation propose` keeps local corrections on this machine.
For a published correction, people who can edit the workspace can save a revision or ask to
file a fix on the answering agent's issue. People who can only view the workspace can give the
correction to the agent in their session. It also drafts new metrics and direct workspace
proposals for review in metrics.

The agent issue and workspace proposal routes need Atlan Trident access for
duplicate checks and filing. Use the session and tool runners from the shared conventions.
Only use a warehouse the person selected for testing.

## Contents

- Explaining a proposal
- 1. Choose the route
- 2. File a fix to a published metric
- 3. Check and draft a workspace proposal
- 4. Preview and file a workspace proposal

## Explaining a proposal

For questions about how proposals work, explain the relevant route and stop before calling
tools. Include the file details when asked what gets written.

**Correction from an answer.** For a local metric I use the project's edit and check path.
If you can edit the published metric's workspace, I check the edit and preview an unreleased
revision for your approval, then ask before releasing the saved version. If you can edit and
ask to file for the owners, I verify the agent session and metric, check for a matching fix
and preview the changes and evidence before asking to file on the agent's issue. If you can
only view the workspace, I check the correction and help you tell the agent in your session
what the number should be. Atlan Trident uses corrections in the session to raise them on the
agent's issue for the owners.

**New metric.** I check the workspace for a matching metric or proposal, including
dismissed proposals. If either exists, I write nothing. I draft the full definition
from the source model or SQL, test its SQL with the warehouse query tool and record
the result or mark it untested. After preview and your approval, I file a workspace
`file` of type `application/vnd.atlan.improvement+json` with empty `subject_id` and
the definition in `proposed`. Owners see the rule, sources and checks without chat
history. I never save the metric. Its owners create it in metrics.

**Direct workspace correction.** I skip duplicate pending proposals. I read the current
metric head and record its version ordinal and definition hash. I propose only changed fields, each
as a `replace_field` change with its source, reason and checks. I omit `version`,
`spec_version` and chat history. I preview the proposal and ask before filing a file
in the metric's workspace. Even with edit access, I never save the metric. Its owner
applies the correction in metrics.

For a workspace proposal with view-only access, explain the filing limitation from section 4.

## 1. Choose the route

Identify the requested measure or correction and check whether the metric is published.
Ask for any missing rule or target before drafting.
For a signed-in correction to a published metric, use access already established for its
workspace. If access is unclear, ask whether the person can edit it.

- If the metric exists only in the local project or the person is signed out, keep the
  correction on this machine, including when they say "propose". Use the
  [`edit` workflow](../SKILL.md#edit-change-a-rule) to check and record the change in the
  local run, or keep it as a draft if there is no local definition to edit. Stop after the
  local result, without opening an Atlan Trident session or asking for an answering agent.
- For a signed-in correction to a published metric, if the person can edit the metric's
  workspace, offer the [`edit`](../SKILL.md#edit-change-a-rule) and
  [`save`](../SKILL.md#save-this-machine-or-atlan) workflows to check and save a revision.
  If they ask to file for the owners, follow section 2. For a direct revision from an answer
  correction, say in the preview that saving will not release the revision. After approval,
  [append the revision](metrics/publish.md#appending-a-revision) with `auto_release: false` in
  `metadata`. Verify the saved version and check whether `latest` points to its `version_id`.
  If it released on save, say "<metric> version <N> is already released in <workspace>."
  If it is unreleased, ask "Release <metric> version <N> in <workspace>?" Offer **Release it**
  and **Keep it unreleased**. Only a yes permits `registry__release_artifact` to `latest`
  with the verified `version_id`.
  If a save is refused for workspace permission, switch to the [viewer handoff](#viewer-handoff).
- If the person cannot edit the workspace, use the [viewer handoff](#viewer-handoff),
  including when they ask to file the correction for the owners.
- For a missing measure or an explicit request for a direct workspace proposal, follow
  section 3. A workspace proposal cannot substitute for a fix from an answer.

### Viewer handoff

Use read-only tools. When a registered agent answered, read its session with
`registry__get_artifact` for the agent ID, as in section 2 step 1. Ask for the session link
if you need it. Read the metric's current head with `registry__get_artifact` (no release
selector, `properties: ["definition"]`). Check the correction against the head and the
[metrics engine](metrics-engine.md) evidence. Offer to test changed SQL if a read-only
warehouse tool is available, and run it only on the connection the person confirms.

Check the agent's open issues with `extension__eval__list_issues`, using the agent as
`subject_id` and the metric's `workspace_id`. Look for the metric in `fix_target_id` or the
issue name. Check plausible matches with `extension__eval__list_improvements` by `issue_id`
and match the fix's `subject_id` to the metric. Link any open issue that already covers the
correction.

In one or two sentences, explain that they cannot file a fix in that workspace. If they have
yet to give the correction there, ask them to tell the agent in that same session what number
was wrong and what it should be. Atlan Trident uses the session as evidence to raise the
correction on the agent's issue for the metric's owners. If they already gave it there,
explain how Atlan Trident picks it up. Give no timing. If there is no registered agent session,
explain that the owners need the correction in an agent session or a note they can review.
Offer the drafted change as a short hand-off note the person can send to the metric's owner,
named from `owner_id` when readable. Never send the note. Do not call any write tool.

## 2. File a fix to a published metric

Use this route when the person can edit the workspace and asks to file for the owners.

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
   source evidence to check changes to the calculation, population or source. Draft one to
   six `replace_block` changes.
   Use the metric's block IDs, such as `formula`, `source.sql` or
   `mandatory_filters`. Also replace any worked SQL example the change affects
   (`example-1-sql` is the first example). Give the full replacement as text. Use plain text
   for formulas and SQL, a JSON array for filters, joins or source parameters, and one line
   per exclusion. Keep unaffected entries. Explain each change in your own words. Keep the
   person's wording in the conversation evidence.
3. Check [the workspace's existing proposals](propose-record.md#check-for-a-duplicate-first).
   If a ready proposal covers this metric and the same edits, direct the person to that review and
   stop. Find the agent's live issues with `extension__eval__list_issues`, using the metric's
   `workspace_id` and the agent as `subject_id`. Look for the metric in `fix_target_id` or the
   issue name, and check plausible matches with `extension__eval__list_improvements` by
   `issue_id`. Match the fix's `subject_id` to the metric. An open fix is running or `ready`
   against the current head. Read its changes with `extension__eval__get_improvement` if needed.
   Point to a matching open fix and stop. `propose_metric_fix` reuses exact retries by the same
   person and guards against multiple open fixes for the same subject on one issue.
4. Verify each original question and its exact message timestamp. Evals' `list_issue_sessions`
   returns session observation times and cited scorer answers. `get_fix_context` returns verdicts
   and run observations. Neither provides the original questions with their message times for
   each linked session. If any question or time is missing from the evidence you can read, ask
   the person for it before filing. Never use the session's start time as the question time.
   When the session has a read-only warehouse query tool, offer to run the drafted SQL before
   preview and ask the person to confirm the connection. Run it only after confirmation.
   Reuse an execution result already verified for the exact draft. In each change's rationale,
   give the test result, mark the SQL untested if it was not run, or say "No SQL change".
   Then preview the metric, the agent's issue as the destination, the block changes and which
   conversation evidence will be sent.
   Describe that evidence without repeating chat details. After approval, find
   `extension__eval__propose_metric_fix` on the Atlan server. In search mode, pass that name
   and these `arguments` to its write runner
   (`mcp__call_write_tool`). Put the MCP session ID and rationale beside `name` and `arguments`.

   | Argument | Value |
   | --- | --- |
   | `subject`, `agent_id` | The metric ID and the registered agent ID from the answering session |
   | `base_version_ordinal` | The integer head ordinal the draft was checked against |
   | `conversation` | `{session_id, feedback, questions}` with the answering session's Atlan Trident ID and the person's own words about what was wrong |
   | `conversation.questions` | One to ten questions in conversation order. Each has the original `question` and its `at` time in RFC 3339. Include `expected_value` as text only when the person gave one. Ask for missing times before filing |
   | `changes` | One entry per affected block, such as `{"op":"replace_block","block_id":"formula","proposed_text":"COUNT(DISTINCT order_id)","rationale":"Count each order once across its line items.","evidence":[]}` |

5. On `ready`, use the returned issue to tell the person where it was filed. For a calculation
   change, say "I filed the fix on the agent's issue for testing.
   The metric's owner can review it on the issue or the metric's page." A supplied expected
   value is a test case. For a wording-only change, report the owner review.
   - `403 access_denied` for workspace permission: switch to the [viewer handoff](#viewer-handoff).
   - `refused`: explain the named field and rule in plain words. Revise that block and
     preview the correction again.
   - `409 stale_base`: read the current head, explain what changed and preview the revised
     blocks. Wait for approval of that revision before filing. Do the same if a head read
     shows the approved draft is already stale.
   - `409 improvement_in_progress`: find the open fix with the issue reads above and point
     the person to it.
   - `422 invalid_field`: use the field and detail. For an unverified read, say the service
     could not verify that this conversation read the metric. Ask the person to propose it
     from the agent session that did. For a missing agent, harness or mismatched session, use
     the agent-session step above.
   - `404`: name what was unavailable. For an unavailable agent, ask the person to propose
     again from a session with an accessible registered agent that read the metric.

End the fix here on every outcome. Never write a workspace file for a conversation fix.

## 3. Check and draft a workspace proposal

Confirm the measure or correction and target workspace with the person. For a fix,
identify the published metric by ID.

If the request leaves the workspace or access unclear, ask "May I check <workspace> in
Atlan Trident for <measure> and existing proposals before drafting this for its owners?"
Use an existing request to check that workspace as approval for the check.

After the person confirms the target, open a Trident session as **Atlan Trident calls**
in the conventions describes. Skip all calls for a local draft or a preview from a checkpoint.
For an approved workspace check:
- **New metric:** search the workspace for the measure under its likely names
  (`registry__search_artifacts`, kind `metric`). If a metric already covers it, write nothing
  and point the person to it: "<metric> already covers this measure."
- **Both:** list the workspace's proposals and apply the duplicate rules in
  [the proposal record](propose-record.md). If one already covers it, write nothing and tell the person: "A
  proposal for this already exists, so I didn't add another." If it was dismissed, say "Its
  owners already decided against this, so I didn't propose it again."

### Draft and check

- **New metric:** generate the definition through [the main metrics engine](metrics-engine.md)
  from source-backed model or SQL evidence, using related released metrics to establish
  population, filters and scope. Complete its gates and use the exported definition in the
  proposal.
- **Fix:** read the current head with `registry__get_artifact` (no release selector).
  Calculation, population or source changes use the same engine and source evidence. Propose
  its checked revision. Use the exact dotted path from the head, such as `source.sql`.
  If the requested field is absent, clarify the target before proposing a replacement.
  Metadata-only corrections can retain the existing definition.

For new metrics and SQL changes, test the draft SQL with the approved read-only warehouse
query tool during drafting. If execution is unavailable, label the SQL untested in the
rationale. Explain this check when describing the workflow. A resumed preview uses the
recorded result and runs no new SQL. If all the checkpoint says is "query checked",
write "SQL reviewed. Warehouse execution unconfirmed." Omit who reviewed it. Claim
execution or non-execution only when the checkpoint establishes it.

### Explain the rule

Write one or two sentences from the source model, checked SQL or current metric definition.
Describe the proposed business rule, what supports it and which checks passed or remain
untested. Leave query text in the definition or changed field. Omit the optional run
evidence. Never copy chat messages, participant details,
message timestamps or session references into the proposal.

## 4. Preview and file a workspace proposal

Read [the proposal record](propose-record.md) even when resuming at preview. For a
new metric, copy the checked definition intact, including its nested objects and filter
strings. Check every level of the JSON.
Remove `version`, `spec_version` and `evidence`, including inside `proposed.definition`.
For a fix, retain `base_version_ordinal` and `base_content_hash`.
Use this three-part preview, with the actual workspace and record, then stop.

1. "Draft for <workspace>. Nothing has been filed."
2. The exact JSON record in one code block. Keep the rationale and check status inside.
3. "Should I file this proposal for its owners to review in metrics?"

Do not promise to file before approval. Leave out filing paths, chat references, names
of participants, verbatim questions and message times from the entire reply, including
any explanation of omissions. If asked
about privacy, say that owners see the proposal without chat history. Never repeat the
excluded values.

Write only after a yes. Confirming the gap or target alone never approves filing. On a
decline or no answer, leave the draft unfiled. If the record, workspace or connection
changes, preview again and wait for fresh approval.

Create it with `registry__create_artifact`, kind `file`, as [the proposal record](propose-record.md) describes:
`media_type` `application/vnd.atlan.improvement+json`, the record in `source_metadata`
`{"atlan_improvement": <record>}`, and `requested_by` `Atlan`. Name it for example
`propose-<metric>-<YYYYMMDDHHMM>` at `improvements/metric/<metric>-<YYYYMMDDHHMM>.json`.
For a new metric, put `new-` before `<metric>` in both. Its record leaves `subject_id` empty,
sets `subject_name` to the new metric's name, has no base or `changes`, and carries `proposed`
(`{name, display_name, description, definition}`) and a top-level `rationale`.

If Atlan Trident refuses the write because the person can only view the workspace, write the
proposal nowhere else: metrics lists only the proposals in the metric's workspace. Say
"You can only view <workspace>, so I couldn't file this. Here it is in full." and give the
full record, so the draft is not lost. Then say who can file it: for a fix, "The metric's owner
can file it." (its `owner_id`); otherwise "Anyone who can edit <workspace> can file it."

Tell the person "Filed proposal <id>. Its owners review it in metrics." (`suggestion=<file id>` opens it there directly.) End naturally with the result and the owners' next action, as `conventions.md` describes.
