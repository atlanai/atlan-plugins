---
name: cowork-skill-sync-run
description: Send your new and changed Claude skills to your personal Atlan Trident workspace, without questions. Use when the daily sync task runs, or when asked to sync Claude skills to Atlan now. Not for setting the sync up (cowork-skill-sync-setup).
user-invocable: false
license: Apache-2.0
---

# Sync Claude skills to Atlan Trident

This usually runs from a Cowork scheduled task with nobody watching. Never ask a question and
never wait for an answer: where a step cannot go on, stop and say why in the report. Setting up
the task was the user's approval to write, so send without asking. Never send a skill the plan
does not mark `upload`, and never change a skill's files.

In search mode, run each tool through its runner (`mcp__call_read_tool` for a read,
`mcp__call_write_tool` for the create), with `session_id` and a first-person `rationale` beside
`name` and `arguments`. Your first call opens the session by sending `objective`, and its result
carries `mcp_session_id`. The tools carry the host's prefix: `mcp__plugin_atlanai_atlan__…` from
the `atlanai` plugin, or a connector's name in claude.ai. With no Atlan tools, stop and report:
"Atlan Trident is not connected. Connect it in Settings, Connectors."

The arguments the command passed may hold `skip=a,b` (leave these out), `only=a,b` (send only
these) and `include-org-shared`. Skill names use only a-z, 0-9 and `-`; ignore anything else.

## 1. Find the personal workspace

Read `registry__list_workspaces` with `{"kind": "user_default", "limit": 1}` and use its
`personal_workspace_id`. None: stop and report it.

## 2. Read what Atlan Trident already has

Read `registry__list_artifacts` with
`{"kind": "skill", "workspace_id": "<personal workspace>", "full": true, "limit": 100}`, and page
with `offset` until you have every row (`page.total`). Keep the `source_id` and `source_digest`
of each row whose `source_id` starts with `skill_01`, and write them with the Write tool to
`/tmp/cowork-skill-sync-have.json`:

```json
[{"source_id": "skill_01…", "source_digest": "<64 hex characters>"}]
```

If the read fails after 3 tries, or no row has a `source_digest`, go on without the file. Atlan
Trident refuses an unchanged skill itself, after more work.

## 3. Plan

Run with a shell, adding `--have /tmp/cowork-skill-sync-have.json` when you wrote it, and
`--skip a,b`, `--only a,b` or `--include-org-shared` to match the arguments:

```bash
node "${CLAUDE_PLUGIN_ROOT}/skills/cowork-skill-sync-run/scripts/plan.mjs" --have /tmp/cowork-skill-sync-have.json
```

The script is in this skill's own `scripts/` folder if `CLAUDE_PLUGIN_ROOT` is unset. It prints
JSON with names, sizes and hashes, never a skill's text. With `error`, stop and report it. Each
skill row has an `action`:

| `action` | Meaning |
|---|---|
| `upload` | New or changed: send it |
| `unchanged` | Atlan Trident already holds this exact content |
| `skipped` | Left out by the arguments, or shared with the organization (`reason`) |
| `too_big` | Has non-text files or is over 128 files or 256 KiB, which this sync cannot send |
| `invalid` | `problem` says what is wrong |

No row marked `upload`: go to step 5.

## 4. Send each batch

`batches` lists skill names grouped so each call stays inside Atlan Trident's limits. For each
batch, read every file named in each skill's `sha256`, from its `folder`, with the Read tool or
`cat`. Copy each file's text exactly, never retyped, fixed or trimmed. Then send one create:

```
mcp__call_write_tool {
  "name": "extension__skill__create",
  "arguments": {
    "skills": [{
      "name": "<row name>",
      "workspace_id": "<personal workspace>",
      "source_type": "external",
      "source_id": "<row claude_id>",
      "idempotency_key": "<row idempotency_key>",
      "files": { "SKILL.md": "<exact text>", "<path>": "<exact text>" },
      "sha256": <the row's sha256 object, unchanged>
    }]
  },
  "session_id": "mcp_session_…",
  "rationale": "Syncing the user's new and changed Claude skills, as their scheduled task asks."
}
```

Read each slot of the result:

- Created: keep the skill's id, version and status.
- `duplicate_content`: the skill is unchanged.
- `sha256_mismatch`: a copy differed. Read the files it names again and send those skills once
  more with the same `idempotency_key`. A second mismatch: record the skill as failed.
- Any other refusal: record it with its reason and go on to the next batch.

A call that fails with 502, 503, 504 or `retryable: true` is sent again unchanged with the same
`idempotency_key`, 3 tries in all.

## 5. Report

Lead with the result, under 80 words, with no file contents: the count sent, each sent skill's
name and version, and one line for each failed, `too_big` or `invalid` skill with its reason.
Unchanged and skipped skills are counts only. For example: "Sent 2 skills to Atlan Trident:
meeting-notes v3, pop-quiz v1. 5 unchanged, 1 skipped. Not sent: gtm-deck, it has 21 non-text
files."
