# Fixing the Atlan connection

Work down the checks and stop at the first one that fails. Run them yourself; the user only does
what needs their screen. The reply is the cause in one sentence and that row's one step, then "say
done and I will check again". When they say done, start again from the first check.

## 1. Are the right tools listed?

Hosts prefix names, so match how a name ends (`…mcp__call_read_tool`).

| What you see | Cause | The one step |
|---|---|---|
| No `atlan` tools, or only a sign-in tool | Not installed, not started or not signed in | Sign in: "Sign in again" below. If their tool lists no `atlan` server at all, the install step for it in `atlan-get-started/references/install-and-sign-in.md`. |
| `…mcp__initialise` and `registry__` tools, but no `…mcp__call_read_tool` | Full mode: the address ends in `?tools=full`. Atlan works, but these skills and memory need search mode | Take `?tools=full` off the address in their tool's MCP settings, then reconnect. If someone set it on purpose, say so and ask first. |
| `atlan` tools, but neither `mcp__initialise` nor `mcp__call_read_tool` | Another server is also called `atlan`: the data-catalog plugin (Anthropic's directory, atlanhq/agent-toolkit), at `https://mcp.atlan.com/mcp` | It can stay. Install `atlanai`, or sign in to it if it is installed: its tools carry `atlanai` (`mcp__plugin_atlanai_atlan__…` in Claude Code). |
| Every Atlan tool or skill twice | The plugin came from two marketplaces (this one and `api.atlan.com/public/marketplace.git`), or an `atlan` server was added by hand | Remove one. In Claude Code, `claude mcp remove atlan` takes out the one added by hand. Get-started, continue, share and use-skill twice is expected: each is a command beside its skill. |
| `…mcp__call_read_tool`, but no `…mcp__call_write_tool` | The connection is read-only: its address ends in `?access=read` | Take `?access=read` off the address in their tool's MCP settings, then reconnect. If someone set it on purpose, say what it blocks (saving, publishing, connecting apps) and ask first. |

## 2. Does it answer, and as whom?

Call `mcp__get_connection_status { "rationale": "Checking my Atlan connection." }` when it is listed.
Not listed, or refused for a missing session: run `registry__list_workspaces` with
`{ "kind": "org_default" }` through `mcp__call_read_tool`, with an `objective` and a `rationale`.
That read is also what names the organization, so make it either way.

| What you see | Cause | The one step |
|---|---|---|
| `401`, "authentication required", "needs login" | The sign-in is missing or expired | "Sign in again" below. |
| The organization is not the one they mean | Signed in with another account | Name both, then "Sign in again" below with the account that belongs to the right one. |
| Signed in, but no organization | The account has none to join | An invitation from their Atlan admin, or support@atlan.com. |
| It answers, but what they expect is missing | The artifact is in a workspace they cannot read, which looks the same as not existing, or in another Atlan environment: read with `verbose: true`, an artifact's `uri` says which one answered | Ask its owner for access, or sign in where it lives. |
| Its `summary` says "Not fully" and names an app | Atlan works, and that app is not connected or not working | The fix the `summary` gives: `mcp__connect_server` after a yes, or their Atlan admin. |
| `502`, `503`, a timeout | Atlan is not answering; nothing on their side is wrong | Try again in a few minutes. |

## 3. Does memory work?

Only when they mention memory or what you should remember, or everything above passed.

| What you see | Cause | The one step |
|---|---|---|
| No `…mcp__memory_read`, though the checks above passed | Their Atlan does not offer memory yet | None. Say so; the rest of Atlan works. |
| The same, and `signed_in_as` names an `agent` | The connection acts as an agent, and memory belongs to a person | Connect again without a custom client ID. |
| `mcp__memory_read` says "Nothing saved yet" | It works, and holds no note yet | None. Say so, and that they can tell you something to remember. |
| It says "Memory is turned off" | The person turned it off | Ask once: "May Atlan keep private notes that the AI agents you connect can read?" On a yes, send `turn_on: true` with their next `mcp__memory_write`. On a no, leave it and do not ask again. |
| Any other sentence in place of notes | It names the cause, such as no personal workspace | The step it names. |
| It works when asked, but a new chat does not start with it: Codex | Codex runs a plugin's hooks only after the person trusts them | Type `/hooks` in the Codex CLI and trust the Atlan ones. None listed: this copy came from Codex's plugin directory, which takes no hooks. Install it from the `atlanai/atlan-plugins` marketplace (`atlan-get-started/references/install-and-sign-in.md`). |
| The same, in Claude Code or Cursor | `ATLAN_PLUGIN_MEMORY=0` is set, or the plugin is older | Take the setting out of their environment. Not set: update the plugin, section 5. |
| The same, in a chat app | Chat apps run no hooks | The paragraph in `atlan-memory/references/agent-instructions.md`, pasted into their own instructions. |

## 4. Is the Agent Brain on?

The Agent Brain is aireg's, not this plugin's: an installed plugin or a list of notes does not mean
it is on. `aireg brain status` says so for each coding agent, and `aireg brain memory` says whether
they share notes. When the name is not found, use `~/.aireg/bin/aireg`.

## 5. Is the plugin current?

A step fails in a way its skill already handles, or something these skills describe does not happen:
the installed plugin is older than the marketplace's. Claude Code keeps the version first installed.
Compare `claude plugin list` with the marketplace, then "Updating" in
`atlan-get-started/references/install-and-sign-in.md`.

Everything passes: say it works, as whom and for which organization, and ask what they saw go wrong.

## Sign in again

Never ask for a token, a password or a code. To change account, sign out first.

| Tool | Sign in | Sign out |
|---|---|---|
| Claude Code | `/mcp`, `plugin:atlanai:atlan`, **Authenticate** | The same menu, **Clear authentication** |
| Codex | `codex mcp login atlan` | `codex mcp logout atlan` |
| Claude chat, Cowork | The Atlan plugin's **Connectors** tab, **Connect** | The same tab, **Disconnect** |
| Cursor | Settings, **Tools & MCP**, connect `atlan` | The same row, log out |

A sign-in made in a terminal reaches chats opened after it.
