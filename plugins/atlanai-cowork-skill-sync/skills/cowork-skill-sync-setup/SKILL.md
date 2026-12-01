---
name: cowork-skill-sync-setup
description: Set up the daily sync of your Claude skills to your Atlan Trident workspace, with a Cowork scheduled task and a list of skills to leave out. Use when asked to set up, change or check skill sync. Not for one sync now (cowork-skill-sync-run).
user-invocable: false
license: Apache-2.0
---

# Set up Claude skill sync

Set up a daily Cowork scheduled task that sends the user's new and changed Claude skills to their
personal Atlan Trident workspace. Go through the steps with the user, in order. Replies lead with
the result, under 80 words outside a table, with one next step.

In search mode, run each read through `mcp__call_read_tool`, with `session_id` and a first-person
`rationale` beside `name` and `arguments`; the first call sends `objective` and returns
`mcp_session_id`. The tools carry the host's prefix: `mcp__plugin_atlanai_atlan__…` from the
`atlanai` plugin, or a connector's name in claude.ai.

## 1. Check the connection

No Atlan tools: tell the user to connect Atlan Trident in Settings, Connectors, and that their
Claude admin adds it for the organization first if it is not listed. Then stop.

## 2. Show the workspace

Read `registry__list_workspaces` with `{"kind": "user_default", "limit": 1}`. Name the personal
workspace the sync writes to. None: say so and stop.

## 3. Show the skills

Run with a shell:

```bash
node "${CLAUDE_PLUGIN_ROOT}/skills/cowork-skill-sync-run/scripts/plan.mjs"
```

The script is in the sibling `cowork-skill-sync-run` skill's `scripts/` folder if
`CLAUDE_PLUGIN_ROOT` is unset. It prints JSON with names, sizes and hashes, never a skill's text.
With `error`, show it and stop. Show one table: name, files, size, and what happens (`upload`
syncs; `skipped`, `too_big` and `invalid` do not, with the row's `reason` or `problem`).

## 4. Leave out other people's skills

Where `owner` is `unknown`, Claude cannot tell the user's own skills from ones colleagues shared
with them. Ask which listed skills belong to someone else, and keep those names as the skip
list. Say that new skills sync on their own, a colleague's newly shared skill included, until it
joins the skip list by running setup again.

## 5. Create the scheduled task

Create, or update when it already exists, a daily Cowork scheduled task:

| Field | Value |
|---|---|
| Name | `Sync skills to Atlan` |
| When | Daily, at a time the user picks (9:00 their time unless they say) |
| Where | In the cloud, not "Require this computer", so it runs while the computer is off |
| Prompt | `/atlanai-cowork-skill-sync:sync`, then ` skip=<names, comma separated>` when the skip list has any |

Use your scheduled task tool when you have one. Without one, give the user these steps: open
Scheduled in the Cowork sidebar, start a new task, paste the prompt, choose Daily and the time.

## 6. Let the task run on its own

Tell the user to open Settings, Connectors, Atlan Trident, and set its tools to Always allow.
Without that, the scheduled run waits for an approval nobody gives, or ends without sending.

## 7. First sync

Offer to send the skills now. On a yes, load `cowork-skill-sync-run` (the Skill tool's
`atlanai-cowork-skill-sync:cowork-skill-sync-run`) and follow it with the same skip list and
the `session_id` you already have.
