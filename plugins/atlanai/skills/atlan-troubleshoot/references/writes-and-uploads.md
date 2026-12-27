# Writes, uploads and content

Open this when a create, update, relate, upload or file read was refused or came back
incomplete. Key on the error's `code` and status, as in `SKILL.md`.

## Writes

| Symptom | Cause and fix |
|---|---|
| A `422` `validation_failed` on create or update that names a `field` | Fix that property (`allowed_values` lists the set when given) and send the call once more. Call `registry__get_kind_schema` only when the type or limit it takes is unclear. |
| A `400` or `422` on create or update that names no field (`validation_failed` or `unprocessable`, from an older gateway) | A property is missing, unknown, the wrong type or out of range for the kind. Call `registry__get_kind_schema` and fix it. |
| `409` creating a `file` | That `path` is taken in the workspace. Use a unique path, for example dated. |
| `409` with `existing_artifact_id` from `extension__skill__create` | The bundle is byte-identical to the current version. Nothing to do. |
| `409` on a skill name | A skill with that name has a different source identity. Reuse the existing skill's `workspace_id`, `source_type` and `source_id` to add a version, or pick another name. |
| A create resent with its `idempotency_key` answers `201` again | Atlan Trident answered from its record of the first write: nothing new was written. Newer gateways say so with `replayed: true`. Do not count it as a second artifact. |
| `409` `idempotency_conflict` | The `idempotency_key` was already used with different arguments. Use a new key for a changed call; reuse one only to resend the identical call. |
| A batch call succeeded but items are missing | Batches report per slot. Read each slot and retry only the failed ones. |
| `create_artifact_linked` created the artifact but not the edge | Fix the edge with `registry__relate_artifact` on the returned handle. Do not call it again. |
| `publish_output` answered `output: null` with `output_error` | The file was saved and the output was not. Fix what `output_error` names and send the same call again: it pins the saved file. |
| `publish_output` refuses with "The request is not valid." and names no field | Nothing was written. A keyed `publish_output` is always refused, and a new version cannot change the first one's `media_type`. Send the call once more without `idempotency_key` and `file.media_type`. Refused again: record through the older route in `skills/atlan-share/references/record.md`, with the same source key. |
| `publish_output` refuses a new version with a bare `409` ("conflicts with the current state") | Nothing was written. Gateway 2.21.0's Trident copy of the tool refuses every new version, edges or not. Do not resend it: append the file version with `registry__append_artifact_version` (the file's `etag` as `if_match`, its existing `path`), then `registry__create_artifact` the output with the same source key and the new `file_version_ordinal`, as `skills/atlan-share/references/record.md` says under its older route. |
| `extension__agent__publish_output` is not a tool on this connection | The agent app serves it. A gateway that predates the move serves the same tool under Trident's `registry__` prefix: call the name `mcp__search_tools` returns for `publish_output`. Neither served (an older gateway, or no agent app): record with separate calls, as `skills/atlan-share/references/record.md` says under its older route. |
| A write is refused with "You do not have permission" and no reason | Two causes give this same answer. Often the app that owns the kind is not installed in the organization: a metric create needs the Metric app installed, an agent create the Agent app, whatever the user's role and even in a personal workspace. An app the plan includes is not installed by that alone, unless Atlan set it to install when an organization admin next signs in; an organization admin can always install it from the Store in Atlan. Otherwise the user's role cannot create that kind in that workspace (an agent create needs more than a personal workspace on some organizations). Say which kind and workspace, name both causes with the app first, and do not retry. |
| A relationship type is refused | Edges are declared by the source kind. An agent-to-skill edge is created from the agent (`uses_skill`), an output-to-skill edge from the output (`used_skill`). |
| A release or a move is refused with a `code` | `skills/atlan-manage-artifacts/references/refusals.md` maps each release code and each move refusal to its one step. |

## Uploads and content

| Symptom | Cause and fix |
|---|---|
| `PUT` to `upload_url` returns `401` | `is_presigned` was `false`: that URL needs the user's bearer token, which an MCP sign-in does not hand to you. Tell the user the upload needs a direct API token. Never ask for one in chat. |
| `PUT` returns `403` or the URL expired | Upload URLs expire (`expires_in_seconds`). Reserve a new one with `registry__request_file_upload`. |
| `registry__get_file_content` refuses over the byte ceiling or as not UTF-8 | The tool returns text up to 256 KiB only. Say which file you could not read; do not guess its content. |
| A skill has no `metadata.files` | Its `artifact_status` is `blocked`: it failed a security scan and its content is withdrawn. `registry__get_security_findings` says why: each finding's rule, file, lines and fix. |
| A skill's `SKILL.md` answers `not found`, or lists `size_bytes: 0` | Its `artifact_status` is `pending_review`: that version's checks have not settled, and it cannot be read until its scan passes or a workspace admin approves it. Read it again shortly. |
| A version stays `pending_review` and `registry__get_security_findings` keeps answering `not_scanned` | The scan did not run to its end. With the owner's or an admin's yes, start it once more: `registry__retrigger_artifact_action` with the `artifact_id` and `"action_name": "scan"`, through `mcp__call_write_tool`. Each call is a new run, so never send it twice, and never again after a timeout: read the head back instead. It approves nothing. Not a tool on this connection: the gateway predates it, so ask a workspace admin to look at the version in the dashboard. |
| A handle such as `out_…` answers `not found` | Outputs are `output_…`. Ask for the handle as the dashboard shows it rather than guessing another. |
| `not found` on a file you just saw listed | The file is withdrawn, or the version you asked for is not readable. Pass the `file_version_ordinal` the manifest gave you. |
