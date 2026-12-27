# Publish within the selected task scope

For an explanation only, give one short paragraph on scope, approval, release and readbacks.
Do not run tools or request approval again. When a checked plan is ready and approval is
the next step of a requested save, show the preview and ask once as below.

Start only after the person chooses an Atlan save or move. A local preview or draft needs
no Atlan call. For an explicit pre-dispatch helper refusal, explain what stopped and the
next action. A denied permission or a cancelled save ends the attempt.

Every write goes through Atlan Trident's MCP tools with the person's own sign-in. Nothing here
calls Trident's REST API, holds a token or runs a push script. Publish only what
`plan.json` marks `ok`. The checker enforces `publication-holds.json` for engine exports.
Preserve the hold manifest and source receipt; never reintroduce held bodies or links, infer
status from prose, or delete evidence to make a plan pass. Repair through the engine gates
and export a new context. A held-only export stops with its reasons and sends no write.

## Contents

- Contract preflight
- One connection, from inventory to readback
- 1. Preview
- 2. Metrics
- 3. Saved queries
- 4. Links
- 5. Verify
- 6. Move to another workspace

## Contract preflight

Follow the [publication contract](../../modules/metrics/contracts/README.md) for every
input route, including local files and demos through the same engine. Read
`registry__get_kind_schema` once per kind in this publication session and compare its
`properties.definition` with the checked-in metric and saved-query schemas. Reuse those
schema reads throughout the session. Hold affected writes on a mismatch and report the field;
never send an unsupported shape or bypass validation. Run `CONTEXT check` again on the exact
bodies after any repair. Keep the existing publication authorization and transport.

## One connection, from inventory to readback

A host can hold more than one Atlan connection (a plugin's own server, a claude.ai connector,
a second environment), each signed in to its own organization with its own personal
workspace. Read the live inventory, approve the plan and send every write through the same
connection. Before reconciling, read `registry__list_workspaces` with `limit: 1` on that
connection and confirm the target workspace is its own; record
`{"workspace_id": "<target>", "personal_workspace_id": "<from that read>"}` in the context's
`inventory.json`. `analytics_flow.py` refuses a plan whose inventory rows or record name
another workspace. If the connection that can write is a different one, read the inventory
again through it and get the plan approved again: an approval covers one workspace.

## 1. Preview

Before previewing the plan, follow [existing-work reconciliation](reconciliation.md). Read
its review requests and preserve coverage limitations in the handoff, including when the
final plan reuses every artifact. A reusable total does not imply every proposed cut is covered.

For setup runs, show the completed-collection review from
[the presentation flow](../../../analytics-build/references/setup/presentation.md) if it has not been displayed. A file link, tool result or counts alone
does not count. This also applies when every artifact is being reused; no extra approval
is required for read-only reuse. Show changed definitions again after reconciliation.

Review the plan from `plan.json`. Keep the detailed bodies and link list in the private
preview file. Put one short summary in the approval question. Combine counts on a line.
Name only applicable changes. Omit internal checks, file names and missing optional details.
Keep a simple plan under 80 words. In chat the last line includes both choices. Don't
repeat them in a second list. Adapt this short question:

> Your report produced 4 new metrics, 5 saved queries and 5 source links. No revisions.
> All 9 passed. Revenue totals settled orders.
> Members of Sales in Example Org can see definitions, sample values, questions and SQL.
> Changes release automatically. I'll read back each save to verify it.
> Save this plan to Sales or keep it on this machine?

Adapt these details to the actual plan:
- "Ready to save to <workspace>: <N> new metrics, <N> updated and <N> already there, plus <N>
  saved queries."
- For moves only, say which originals would be archived after copying.
- "For example, <metric>: <definition in plain words>."
- "<N> were tested on your data. <N> weren't tested."
- for every held item: "Held back: <name>, because <reason>." After the last one: "To fix one,
  tell me here and I'll rebuild it."
- for every revision of a live metric or saved query: "Updates <name>: changes <fields>."

Fill every count as it reads: "1 new metric", "1 saved query", "1 was tested".

Use the project conventions' authorization record. Check it with the shared
`scripts/analytics_flow.py --authorization <project>/authorization.json --context <context-dir>
--workspace <workspace-id> --source <original-asset-identity>` helper. Repeat `--source` for
multiple selected assets. It reads the checked plan and all three body files, counts revisions
from checked actions and returns a plan ID bound to those exact bodies, source identities and
target. Record that ID only when the user approves this concrete plan. The helper returns:

- `continue`: the user approved this exact plan. State the counts and target ("Saving <N>
  metrics and <N> saved queries to <workspace>."), then write.
- `deferred`: the person requested drafts or a preview. Save the preview and stop.
- `needs_context`: resolve the named missing target, changed scope or unauthorized revision
  once, then record the decision.
- `needs_confirmation`: in the question itself include the preview above, the helper's
  `disclosure`, the organization and workspace, who can see the contents, the number of
  links and whether changes release automatically or stay pending. Use verified information
  only. If access or release details are unknown, say so. Name the selected source.
  End with a single approval question and no other prompts.
  Offer **Save this plan** and **Keep it on this machine**. Wait for an explicit yes to this
  plan before recording its ID in `approved_plans` and rerunning the helper. A request to
  publish, a workspace choice or automatic mode alone never approves a plan.

Apply this in guided flows too. A refusal keeps drafts local. With no answer, stop before
writing. If the connection, audience, release action or archive list changes, obtain fresh
approval even if the plan ID is unchanged. Approval covers no agent registration, score or
proposal. Read-only reuse needs no write approval. Creating links or archiving originals
always needs plan approval, even when every destination artifact already exists.

A checked plan is not authorization by itself. The source and workspace must match the trusted
conversation record. If the person drops items, rerun `CONTEXT check` and keep the new plan within
that scope. Existing producer logic, batching, ETags, idempotency, retries and release readbacks
below are unchanged. Never ask again for file reads, or because the publication phase started.

**Show me 5 first** has an immediate action: run
`python3 "<build-dir>/scripts/project.py" --run-dir "<run-dir>" preview --limit 5 --format markdown`
and display its returned text in this response. Use `--kind sql_query` for saved queries.
If fewer than five exist, show all; if zero, show the reason. Do not publish, restart extraction
or ask for a workspace to show samples. Optional rich cards must fall back to this text.
**Show all** uses `--all`. **Keep it on this machine** preserves the run with an unshared status.


## 2. Metrics

### Load create batches from local files

Prepare guarded local batches before copying definitions or SQL into tool arguments. Use the
current host's discovered Atlan runner, whatever its server is named. A capability notice
is useful evidence, but a missing notice does not prove that a hook is unavailable:

```bash
python3 "<build-dir>/scripts/publication_batches.py" --record-receipts --context "<context-dir>" --authorization "<project>/authorization.json" --workspace "<workspace-id>" --source "<original-asset-identity>"
```

Repeat `--source` for every selected source. The helper checks the existing task authorization,
publication holds and checked plan, and writes immutable, digest-named JSON files inside the
context. It returns small call descriptors, source identities and counts, never definition
bodies. Only admitted `create` actions are batched, separated by kind, at most 25 items and
240 KiB per file. No SQL is truncated. Revisions, reuse and links keep the procedures below.

Send each returned descriptor's `name` and `arguments` through the Atlan write runner, adding
the existing session and rationale beside them. Preserve `items: []`, `items_from`,
`items_sha256`, `kind` and the selected `workspace_id` exactly. The hook verifies the digest,
path, size, text and workspace, then replaces those local fields with the file's `items`.
It uses the same Atlan call and sign-in; it never runs a REST publisher.

Without the hook, the empty items list is refused before any create. If `invalid_arguments`
explicitly rejects `items_from` as undeclared, no create was dispatched: treat the file helper
as unavailable for that connection. Do not send the same descriptor again or add inline items
beside `items_from`. Remove `items_from`, `items_sha256`, `workspace_id` and `receipt_dir` from
the top-level remote arguments and use the normal native bulk procedure below, retaining
`workspace_id` inside every item. Stop expecting automatic receipts on that unsupported route. A timeout, lost reply, partial outcome or local receipt
failure is not this refusal: reconcile it before any further write. Do not repeatedly probe
an unavailable helper. A changed file requires preparation and review
again, not editing its digest by hand. Keep the reviewed context fixed while sending batches.

**Cortex Code runs no publish hook.** Skip the guarded empty-items probe there. Prepare with
`--max-bytes 35000`, read each batch file the helper wrote (a JSON list of items, each with its
`workspace_id`) and send that list inline as `items`, exactly as written. Never trim or
regenerate a body to make it fit: a smaller `--max-bytes` makes smaller batches. Record receipts
by hand.

Send the returned `preflight` read first, through the connection that will write. A refused
or empty answer means that connection cannot reach the reviewed workspace: send nothing.
Its counts are the "before" side of the count check in **5. Verify**.

**When the host or person denies a call.** Stop, report the refusal and keep the local
drafts. Never change transport, split the call or ask to change permissions to bypass a
denial. Resume only on a new request within the host's permissions. An unsupported argument
reported before dispatch follows the separate compatibility procedure above.

**When Trident refuses every create with "You do not have permission to perform this action".**
This refusal names no reason. When it refuses every create, the cause is the organization or
the workspace, not the batch.
The registry checks the app that owns the kind before it checks content: Metric must be
installed in the organization for a metric create to pass, whatever the person's role and
even in their personal workspace. A plan that includes Metric does not install it by itself,
unless Atlan set it to install when an organization admin next signs in. Stop, keep the drafts, and tell the person an
organization admin installs Metric from the Store in Atlan, then the same reviewed batches can
be sent again. Do not say an admin must grant write access, do not retry, and do not move the
batch to another workspace to get around it. If Metric is already installed, the person's role
cannot create that kind in that workspace: name the kind and the workspace.

Read every returned slot by index against the descriptor's `source_ids`. Record successes
before addressing failures. A result can be cut to its first rows; its `created` and `failed`
totals still count every slot. Save each result, then run
`python3 "<build-dir>/scripts/publication_followup.py" --context "<context-dir>" --workspace
"<workspace-id>" --batches <saved batch descriptors> --result <saved result>…` (one
`--result` per call, in order). It settles every item as created, failed or unreported, and
prints the name lookups that resolve the rest, the approved links whose two ends both exist,
and the failed items worth a retry. A `conflict` is never resent: report it ("<name> wasn't
saved, because <workspace> already has one with that name. I held it back rather than rename
it."), hold the item and the links that touch it, and name the existing artifact when a read finds it. Never resend a complete partially successful batch. If the reply
is lost, reconcile each source identity and exact definition/version before retrying anything;
a repeated create can append a version. A confirmed failed subset needs its own checked,
authorized plan and batch, excluding successful and uncertain items. Stop on an unexpected
revision and reconcile it. Keep all normal release, link and complete readback checks.

### Record native receipts without copying them through the model

The preparation command requests deterministic recording with `--record-receipts`. After
an actual call reports `Atlan receipt saved`, use its returned `receipt_dir` for this run's checked plan.
An installed-hook notice alone does not establish that this host can rewrite inputs or expose
complete outputs. On an unsupported route, use native MCP arguments and the normal receipt
procedure below; never claim that automatic recording ran.
The create descriptors already carry this local field. Keep a returned relative path relative
to the same working directory. Add the same field to each
`registry__get_artifact` read with `channel: latest` and each relationship verification read
with `registry__get_related_artifacts`. The hook strips the field before dispatch and saves
the native response locally. Other hosts keep the existing manual recording procedure.

After the creates, inspect the captured state using counts and call descriptors only:

```bash
python3 "<build-dir>/scripts/publication_receipts.py" --run-dir "<run-dir>" --receipts "<receipt-dir>" --workspace "<workspace-id>"
```

Send each returned `readback_calls` and `link_readback_calls` entry alone through
`mcp__call_read_tool`, the runner the result names. Never batch either list in
`mcp__call_read_tools`, whatever the conventions say about batching reads: the receipt hook
does not rewrite batches, so the gateway refuses `receipt_dir` and nothing is recorded.
Pass `receipt_dir` only on the calls in these two lists; a reuse comparison or any other
read takes native arguments. Send `readback_calls` first, continue the normal approved link
procedure, then send `link_readback_calls` to capture its proofs. Do not copy raw tool
responses into Write calls or Python literals. Do not read the full receipt files into the
conversation merely to assemble them. The helper compares complete released definitions,
SQL, identity and planned links with the checked bodies. A create response is not a release
readback. A failed, missing, changed or conflicting receipt stays pending.

Once the status is `ready`, repeat that command with `--finalize`. It assembles the native
readbacks and invokes the existing publication validator and compact durable run receipts.
Re-running it is safe and makes no Trident writes. The normal final counts/search checks
remain. If local recording fails after a tool runs, preserve the result and reconcile live
state; never repeat a write to repair a receipt. Missing readbacks can be read again safely.

For an interrupted run, resume with the same receipt directory and run the helper first;
complete only its missing reads and normal checked link work. Conflicting revisions require
reconciliation and a fresh receipt set. A new run still reads live Trident inventory and
runs the existing create/revise/reuse checker. Local receipts never replace that discovery
or the fresh released-context retrieval required to answer questions. Each receipt set is
bounded to 128 immutable files, with at most 256 KiB per native response file.

- **Create:** `registry__create_artifacts` with kind `metric`, each body exactly as checked, in
  calls of at most 100 items and about 256 KB of JSON (the core plugin's **Batches** rule in
  `calling-tools.md`): about 25 full metric definitions to a call. Save each returned id against
  its `source_id` in `<context-dir>/published.json`. Reuse the exact checked bodies; do not
  regenerate metric JSON while constructing each call. Use the supported file-backed hook
  above when available, with inline bulk calls as the fallback. Do not invent a REST route.
- **Revise:** append a new version to the matched artifact (`match_id`), as
  [appending a revision](#appending-a-revision) below says. Keep its `name` and `display_name`.
  The checked body already carries `definition.version` one above the reviewed live version.
  Do not change it after plan approval.
- **Reuse:** nothing to write. Record the live id.
- A `409` on create means the name is taken. Report it and hold the item: "<name> wasn't
  saved, because <workspace> already has one with that name. I held it back rather than rename
  it." Never rename to get around it.

Never rename. Archive only to finish a requested move ([6. Move](#6-move-to-another-workspace)).

### Appending a revision

The one procedure for every new version of a metric or saved query, here and in an improve
round. Definitions are immutable within a revision, and `registry__patch_artifact` cannot edit
either one. Read the current head with `registry__get_artifact` (no release selector) and keep
its `etag`, then call `registry__append_artifact_version` with:

- `artifact_id`: the existing metric or saved-query ID;
- `if_match`: the exact head ETag reviewed;
- `metadata`: the complete `definition`, preserved `source_version` and `source_metadata`, and
  `auto_release` as the caller says (an improve round sends `false`); omit line fields such as
  `name` and `workspace_id`;
- `idempotency_key`: one unique key for this reviewed change, reused with identical arguments
  only to recover an uncertain write.

Do not copy server-owned hashes or validation receipts. Confirm the head still matches the
reviewed base before appending. A metric's positive-integer `definition.version` must never
decrease; execution-input changes require a higher value. A usage-note-only query change needs
no metric semantic version. Read back the same artifact ID and new ordinal. A stale token
refuses the write: re-read and reconcile instead of blindly retrying.

## 3. Saved queries

The same three actions, with kind `sql_query`.

Writes follow the workspace's release policy for each channel:
- under `auto`, each new revision is published;
- under `manual`, it stays unreleased;
- a deliberate draft can send `auto_release: false` where the policy permits.

A producer's `verified` claim does not decide publication. Untouched queries get no backfilled
releases. Record the actual release id, channel and version id of each published query, and
never assume a create published.

For a write that stays unreleased, publication happens in Metric Studio, or through an
authenticated Atlan Trident release client when publication is authorized. Discover that capability
and never invent an MCP release tool. If none exists, leave publication pending and say "They're
saved in Atlan Trident but not yet released, so your agent can't answer from them yet."

## 4. Links

Only after both ends exist, and only the approved list:
1. Resolve each end to its artifact id from `published.json` or the plan's `match_id`. Confirm
   both are in the workspace. Hold any link whose end is missing or ambiguous, and never guess
   by name. Metrics and saved queries can have the same name: index endpoints by kind and
   source identity (or kind and name within the reviewed workspace), never by name alone.
2. Read `registry__get_kind_schema` for each source kind, and write only the relation types and
   target kinds it declares.
3. **`depends_on` is the metric app's to write**, from each metric's `definition.depends_on`,
   after the metric is written. Never create one with `registry__relate_artifact`: an edge you
   write first carries no `derived_from` marker, so the app never removes it when the
   definition later drops that input. Read each metric's edges with
   `registry__get_related_artifacts`. For a `depends_on` in the approved list that is missing,
   call `extension__metric__resync_lineage` (with `metric_id`) once and read again; if it is
   still missing, hold it and report it. Once the derived edge exists, restate it as a link in
   step 4's `registry__relate_artifacts` call, passing only `attributes` (`why`, `relation`,
   `role`, `confidence`): the gateway merges them into the derived edge and keeps its marker.
4. For `source_of` and `uses_metric`, the saved query is the `artifact_id`. Read its existing
   links first. A link that matches on source id, target id and `rel_type` is reused unchanged;
   one whose metadata conflicts is held for review. Write every missing link, with the
   restated `depends_on` edges, in one `registry__relate_artifacts` call (up to 100 `links` a
   call), each passing `artifact_id`, `subject_id`, `rel_type`, and its `attributes` (`why`,
   `confidence`). Its result has one slot per link in order; resend only the failed links once
   their cause is fixed. Never send one `registry__relate_artifact` call per link.
5. Read each one back, and record which links were created, reused, restated and held.

Never derive links from other workspace artifacts, and never write workspace-wide.

## 5. Verify

Count by kind in one call: `registry__get_artifact_counts` with the `workspace_id` and
`group_by` `kind` (on a gateway without it, `registry__list_artifacts` with `limit` 1 per kind
and read `page.total`). Each kind's count must equal the preflight count plus the creates the results
report; a difference is an item to find by name before anything is resent. Then `registry__search_artifacts` for one sample
question with kind `sql_query`. It should come back near the top. Report the counts at the
workflow's STOP gate.

## 6. Move to another workspace

`registry__move_artifact` refuses metrics and saved queries: their links must stay in one
workspace. When the person asks to move saved ones, copy them and archive each original in the
same run once its copy is in place. Never leave an original live for a later cleanup when its
copy is ready.

1. Before any write, read `registry__list_workspaces` on this connection. When the old
   workspace shows `can_manage: false`, archiving will be refused: name who can and stop.
2. Read each original's head with `registry__get_artifact` and its links with
   `registry__get_related_artifacts`. Hold an original whose head no longer matches its checked
   body, that any artifact outside the moved set links to or loads, or that links to a metric
   or saved query outside it. A held original stays in the old workspace, so repeat these
   checks until none more is held: also hold every original a held one links to or loads, and
   every original that links to a held one. Name each held original with the reason.
3. Run this flow again from **1. Preview** for the target workspace, through the same
   connection, for the originals not held. The preview adds every original to archive, by id:
   "Once each copy is in place, I'll archive its original in <old workspace>: <name> (<id>)."
   Leave out the line about choosing the workspace now: the archive list takes its place. One
   approval covers the copies and that list.
4. Create, link and verify in the target as above.
5. Archive saved queries first, then metrics, each metric before any metric it depends on, so
   stopping at any point leaves no live original linked to an archived one. Just before each
   archive, read the original again as in step 2 and hold it if its head changed or it gained a
   link from outside the set. Archive an original with `registry__archive_artifact` (run with
   `mcp__call_tool`) only when it is on the approved list, its copy was created or reused, the
   copy's release reads back, and every approved link of the copy exists. Under the `manual`
   release policy the copy has no release yet: keep the original live and say "<name> stays in
   <old workspace> until its copy is released in <workspace>." If an archive is refused or its
   confirmation declined, stop archiving and keep the rest live. When the person later says the
   copies are released, read their releases back and run this step again against the same
   approved list.
6. Report the new ids, the archived originals, and every original still live with its reason.
