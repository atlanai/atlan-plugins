# Propose a metric or correction for review

`/analytics-agent:metrics-generation propose` drafts a **new metric** for a missing measure
or a **fix** to a published metric. Its owners review the proposal in Metric Studio.

It only proposes. It never creates or saves a metric, even for someone who could. It needs
Atlan Trident access for duplicate checks and filing. Only use a warehouse the person
selected for testing. An available connection alone grants no permission to query.

## Explaining a proposal

For a question about how proposals work, use the relevant short answer below. Keep
the file details when asked what gets written. Stop before drafting or calling tools.

**New metric.** I check the workspace for a matching metric or proposal, including
dismissed proposals. If either exists, I write nothing. I draft the full definition
from the source model or SQL, test its SQL with the warehouse query tool and record
the result or mark it untested. After preview and your approval, I file a workspace
`file` of type `application/vnd.atlan.improvement+json` with empty `subject_id` and
the definition in `proposed`. Owners see the rule, sources and checks without chat
history. I never save the metric. Its owners create it in Metric Studio.

**Correction.** I skip duplicate pending proposals. I read the current metric head and
record its version ordinal and definition hash. I propose only changed fields, each
as a `replace_field` change with its source, reason and checks. I omit `version`,
`spec_version` and chat history. I preview the proposal and ask before filing a file
in the metric's workspace. Even with edit access, I never save the metric. Its owner
applies the correction in Metric Studio.

For view-only access, add the filing limitation and who can file from section 5.

## 1. Name the gap

Use the requested measure or correction and the target workspace. For a fix, identify the
published metric by id. Ask for a missing rule or target before drafting.

If the request leaves the workspace or access unclear, ask "May I check <workspace> in
Atlan for <measure> and existing proposals before drafting this for its owners?" Never ask
again if they already requested this check there.

## 2. Check what exists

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

## 3. Draft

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

## 4. Explain the rule

Write one or two sentences from the source model, checked SQL or current metric definition.
Describe the proposed business rule, what supports it and which checks passed or remain
untested. Leave query text in the definition or changed field. Omit the optional run
evidence. Never copy chat messages, participant details,
message timestamps or session references into the proposal.

## 5. Preview, then write

Read [the proposal record](propose-record.md) even when resuming at preview. For a
new metric, copy the checked definition intact, including its nested objects and filter
strings. Check every level of the JSON.
Remove `version`, `spec_version` and `evidence`, including inside `proposed.definition`.
For a fix, retain `base_version_ordinal` and `base_content_hash`.
Use this three-part preview, with the actual workspace and record, then stop.

1. "Draft for <workspace>. Nothing has been filed."
2. The exact JSON record in one code block. Keep the rationale and check status inside.
3. "Should I file this proposal for its owners to review in Metric Studio?"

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
proposal nowhere else: Metric Studio lists only the proposals in the metric's workspace. Say
"You can only view <workspace>, so I couldn't file this. Here it is in full." and give the
full record, so the draft is not lost. Then say who can file it: for a fix, "The metric's owner
can file it." (its `owner_id`); otherwise "Anyone who can edit <workspace> can file it."

Tell the person "Filed proposal <id>. Its owners review it in Metric Studio's metrics list in
Atlan." (`suggestion=<file id>` opens it there directly.) End naturally with the result and the owners' next action, as `conventions.md` describes.
