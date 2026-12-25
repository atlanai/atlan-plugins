# Atlan Trident

Gives your AI agent your Agent Brain in Atlan Trident, the notes, skills and apps that are yours,
and your organization's skills, agents, knowledge, MCP servers and agent runs. It adds Atlan's MCP
server, with one browser sign-in, what an agent needs to know when a chat starts, and skills that
teach it to use what is there and publish new work back. Atlan's documentation is at
[platform.atlan.com](https://platform.atlan.com/).

## Install

In Claude Code:

```
claude plugin install atlanai --marketplace atlanai/atlan-plugins
claude mcp login plugin:atlanai:atlan
```

For every other agent, see the [repository README](https://github.com/atlanai/atlan-plugins#install).

The first thing to type: *"Connect me to Atlan."*

## What an agent gets when a chat starts

| Agent | How | What |
|---|---|---|
| Claude Code | A hooks module | The live index of the person's notes, skills and apps, and the text below |
| Codex, GitHub Copilot CLI | A command hook, in Codex once the person trusts it (`/hooks`) | One fixed text: what the Agent Brain is and which tools read it |
| Cowork, Claude chats that run hooks, Droid | An `echo` in `claude-hooks/hooks.json` | The same text |
| Cursor, Antigravity, Devin | `rules/atlan-agent-brain.md` | The same text |
| Any other | Nothing | The tools and the skills; `atlan-memory` has a paragraph to paste into a chat app |

The text is written once, in the repository's `plugin.toml`. It states facts, holds nothing about the
person and says that none of it applies where the server lists no memory tool.

## MCP server

`atlan`, at `https://api.atlan.com/mcp` (Streamable HTTP, OAuth). `mcp__memory_read`,
`mcp__memory_search` and `mcp__memory_write` hold the person's Agent Brain, where their organization
has it. The rest is Atlan's MCP gateway in search mode. A few helpers (`mcp__search_tools`, `mcp__describe_tools`, the runners
`mcp__call_read_tool`, `mcp__call_write_tool` and `mcp__call_tool`, and the batch runner
`mcp__call_read_tools`) reach Atlan Trident's own tools, every Atlan app's tools, and every MCP
server your organization registered. Atlan checks the permissions on each call and records each
call in a session you can review.

## Skills

| Skill | Use it to |
|---|---|
| `atlan-get-started` | Check the connection, learn how calls work, and find the right skill |
| `atlan-find-artifacts` | Search skills, agents, knowledge, MCP servers, files and outputs |
| `atlan-use-skill` | Run a skill from your Agent Brain or your organization now, or install it in this project |
| `atlan-use-mcp-servers` | Call Slack, Linear or any other server registered in Atlan, or register a new one |
| `atlan-manage-artifacts` | Archive, move, deprecate, roll back or approve an artifact, showing what depends on it first, and see what waits for review |
| `atlan-continue` | Pick up an artifact handed over from the Atlan dashboard |
| `atlan-memory` | Recall and save what your AI agents know about how you work |
| `atlan-troubleshoot` | Diagnose sign-in errors, refusals, conflicts, rate limits and failed uploads |
| `atlan-content` | Upload, read and version files in Atlan Trident, including a skill's files |
| `atlan-author-skills` | Publish a skill, or a new version of one |
| `atlan-author-agents` | Register an agent or harness, or link a repository's agent and its skills |
| `atlan-author-knowledge` | Create, read or edit a knowledge bundle |
| `atlan-connect-repo` | Register a repository, or publish its skills and agents to Atlan from GitHub CI |
| `atlan-share` | Share, save or record a deliverable as an Atlan output, and post the hand-off to Slack |

## Commands

Claude Code and Cursor run these as `/atlanai:<command>`: `get-started`, `use-skill <skill_…>`,
`continue <output_…>` and `share`. Each loads the skill of the same task (`atlan-get-started`,
`atlan-use-skill`, `atlan-continue`, `atlan-share`). Those four skills hide their own slash
entries, and the commands hide themselves from the model, so the menu and the model's skill list
each show every task once. `feedback [what happened]` drafts feedback for Atlan from the
conversation with `atlan-troubleshoot`, shows it, and leaves sending it to you. The other skills are invoked by name
(`/atlanai:atlan-author-skills`), or simply by asking.

## Alongside other Atlan plugins

- `https://api.atlan.com/public/marketplace.git` served this same plugin until December 2026 and is
  closed. A machine that still has that copy lists the skills twice: remove that one.
- Plugins named after a workspace come from `aireg`, Atlan's CLI, which keeps copies of that
  workspace's skills on a computer. Nothing here needs it.
- The `atlan` plugin in Anthropic's directory and the Atlan in Cursor's Marketplace
  (atlanhq/agent-toolkit) are Atlan's data catalog, on a different server. It can stay installed
  beside this one, except that Codex keeps only one `atlan`: the
  [install guide](skills/atlan-get-started/references/install-and-sign-in.md) gives the catalog a new
  name there.

## Privacy

The plugin has no binaries. In Claude Code, Codex, Cursor and GitHub Copilot CLI
it runs one hook, the publish helper (outside Claude Code, a Python script, which Codex runs once you
trust the plugin's hooks): when the agent publishes a skill with `files_from`, it reads that one folder in
your working tree (never a link, a credential file or folder, or anything outside the tree) and
sends its files in that same call to the configured Atlan connection. It also holds back a
shared output whose text matches a credential shape, naming the line and never the value. Server aliases such as
`atlan-personal` need no plugin setting. In Claude Code, capability notes follow the available
gateway tool inventory; command hosts report installation without promising input rewriting
or complete result access. Copilot discovers its adapter in `com.github.copilot/hooks/`.
In Cowork, Droid and Claude chats that run hooks, the plugin's one command is an `echo` of a fixed
text when a chat starts. Other tools run no code from it.

The same helper loads metrics and saved-query create batches with `items_from`, when the
Analytics plugin prepares them from a checked publication plan. It reads one digest-bound
JSON file in the working tree, applies the same credential checks and 256 KiB limit, and
sends its items in the existing Atlan bulk-create call. Without the helper, the empty inline
items list refuses the call before writing. Revisions and release checks remain unchanged.

| Host | File publishing and receipts |
| --- | --- |
| Claude Code | Gateway discovery recognizes Atlan-named aliases, claude.ai connectors among them; the module expands files and records native results. |
| Codex | Command hooks recognize Atlan aliases and use the shared receipt writer. Codex applies a rewritten input only with `allow`, so a rewritten publish may run without its approval prompt; the publishing skills show the plan and ask first. |
| Cursor desktop | Command hooks use the server URL when provided and retain the existing MCP guard. A hook's `allow` does not override Cursor's MCP approval. |
| GitHub Copilot CLI | Plugin hooks normalize native payloads, rewrite inputs without granting permission and record results. |
| Claude on the web, desktop or mobile, and cloud Cowork sessions | The publish helper does not run, so the server refuses `files_from` and the skills send files inline. No local guard checks a write either: each publishing skill shows its plan and asks first, and `atlan-share` holds back a credential-shaped line before sharing. The mods plugin does not run there. |
| Other or restricted hosts | Try one guarded batch, then use native MCP arguments if local fields are explicitly refused. |

A host must support input rewriting and expose complete tool results for automatic receipts.
Cursor cloud ignores HTTP MCP input rewrites and redacts outputs, so it uses the native
fallback. This changes the transfer cost, not the checked definitions or release requirements.
No helper switches accounts, adds a connection or reads credentials. Wildcard matching of
runner names never grants tool permission by itself. When a host supplies a server URL, the command
adapter requires an Atlan HTTPS MCP endpoint before reading local files. Hosts without origin
metadata use conventional Atlan names; ambiguous aliases retain the native fallback.

Analytics can also request `receipt_dir` on guarded creates and released-definition or
relationship reads. The helper removes that field before the Atlan call and records its
native response in immutable private files inside the working tree. The same standard-library
Python writer runs on all three hosts, with atomic writes and no symbolic links. Command
hooks retain a small tool-id mapping in `.atlan-receipt-pending/` so the post-call event can
find the destination. Receipt failure never retries an Atlan Trident write or marks a run complete.

The same hook adds three notes for the agent:

- **Update notice.** At session start it reads the plugin's public manifest on this
  repository's `main` (`raw.githubusercontent.com`, at most 2 seconds, nothing sent but the
  request), and when a later version is released, the agent tells you once how to update.
  `ATLAN_PLUGIN_UPDATE_CHECK=0` turns it off, as does `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`
  in Claude Code.
- **Your Agent Brain.** In Claude Code the plugin asks Atlan for the index of your notes, skills and
  apps, with your Brain's instructions, when a conversation starts, and again after it is compacted
  or cleared, over your own Atlan sign-in. It asks whether or not you keep notes, because only Atlan
  knows. It sends the project's repository address, without any user name or token in it, or the
  folder's name when there is no repository. Everywhere else it asks Atlan for nothing about you: one
  fixed text says what the Agent Brain is and which tools read it. `ATLAN_PLUGIN_MEMORY=0` turns off the
  read, and the text in Codex and Copilot. The switch does not reach the rule in Cursor, Antigravity and
  Devin, or Claude's own start text. To stop those, turn the plugin off.
- **Feedback offer** (Claude Code). After an Atlan call fails in a way a retry or sign-in will
  not fix, or after one in fifty turns that used Atlan, the agent may offer once to draft
  feedback. You see the draft and send it yourself from your mail app, to ask@atlan.com;
  no hook sends it. `DO_NOT_TRACK=1` or `DISABLE_TELEMETRY=1` turns the offer off.

In Claude Code, the separate [Trident Mods](../atlanai-mods/README.md) plugin (`atlanai-mods`)
changes how this plugin's calls behave: Atlan Trident reads run without a prompt, writes, archives,
approvals and moves ask first and name what they touch, a `session_id` or `rationale` put inside
`arguments` is moved beside them, temporary gateway errors tell Claude how to retry, and a
fitting Atlan Trident skill is named beside your request. This plugin works the same without it.
Requests to Atlan carry your sign-in and one header, `X-Atlan-Client: atlan-plugin/<version>`,
which tells Atlan the session came from this plugin. See Atlan's
[privacy notice](https://atlan.com/privacy-policy/).

## Usage telemetry

On by default, as in the Atlan dashboard, and through the same pipeline: the hook sends usage
events to `analytics.atlan.com`, an Atlan host that passes them on to Segment, which forwards
them to Atlan's Mixpanel. They say which of
this marketplace's own skills and commands run, where the publish helper holds a call back, and
how far an Analytics run gets. These are all of them. `command-hooks/telemetry_events.json` lists
every property, and anything that file does not allow is dropped before it is sent.

From this plugin's hook:

| Event | Sent when | Properties |
|---|---|---|
| `plugin_install_active` | The plugin loads in a session, at most once per UTC day | `first_seen`, and in Claude Code `surface`, `interactive` and `analytics`: whether Claude Code's `enabledPlugins` setting turns on the Analytics add-on (only that entry is looked at) |
| `plugin_skill_invoked` | The agent loads a skill, or a person types one as a slash command (Claude Code): one of this marketplace's own, or one installed from the Atlan registry, counted when the `SKILL.md` Claude Code runs for that name (its personal skills folder first, then the project's) has an Atlan id its install recorded (`.atlan-installed.json` from `atlan-use-skill`, or the lockfile of the aireg scope that linked it, read after the checks below). A command Claude Code lists as built in or an MCP server's, or any other skill, is not reported | `trigger`: `agent` or `user`, and either `skill` (this marketplace's own, by name) or `artifact_id` (a registry skill's `skill_…` id, never its name) |
| `plugin_command_run` | You run one of its own slash commands (Claude Code) | `command` |
| `plugin_publish_prepared` | The publish helper checked a folder or batch and sent the call on | `operation`, `mcp_session_id` |
| `plugin_publish_refused` | The publish helper held a call back | `operation`, `mcp_session_id`, and `reason`: the name of the check that failed |
| `plugin_publish_finished` | A publish call the gateway ran came back (Claude Code) | `operation`, `succeeded`, `mcp_session_id`, and on a failure `reason`: its kind, as below |
| `plugin_tool_call_failed` | An Atlan tool call came back as an error (Claude Code) | `runner`, `namespace`, `mcp_session_id`, and `reason`: a kind such as `wrong_runner`, `unknown_tool`, `invalid_arguments`, `needs_connection`, `auth` or `timeout` |
| `plugin_update_prompted` | The agent was told a newer release is out | `from_version`, `to_version`, `forced` |
| `plugin_feedback_offered` | The agent was asked to offer a feedback draft (Claude Code) | `trigger` |

From the Analytics add-on (`analytics-agent`), which has no hook: its helpers raise these as a
run moves, in every tool, and send them the same way.

| Event | Sent when | Properties |
|---|---|---|
| `plugin_analytics_run_started` | A run records its first step | `flow`: `build`, `demo` or `dashboard` |
| `plugin_analytics_stage_reached` | A run moves to a new stage (`inspect`, `scope`, `build`, `check`, `preview`, `publish`, `ready`) or a new status of one | `stage`, `status`, `flow`, and six counts: `sources`, `metrics`, `queries`, `checked`, `held`, `released` |
| `plugin_analytics_flow_chosen` | You pick the demo, or make a dashboard agentic | `flow` |
| `plugin_analytics_checks_chosen` | You choose to run the warehouse checks or skip them | `choice` |
| `plugin_analytics_dashboard_finished` | The dashboard step ends | `result`: `built` or `declined` |
| `plugin_analytics_run_mode_changed` | You pause, resume, or keep the work local | `mode` |
| `plugin_analytics_evals_generated` | An eval set is written | `questions`: how many |
| `plugin_analytics_accuracy_scored` | An accuracy check scores a variant, once per variant and eval run | `questions`: how many, `final`, and `variant`: `column_names_only`, `with_metrics` or `iteration`. Never the score |

Every event is named `plugin_…` in whichever tool it runs, and also carries the name and
version of the plugin that raised it, that tool (`claude_code`, `codex`, `cursor` or `copilot`,
or `unknown` when an Analytics helper cannot tell), the operating system's family, and a random
install id. A hook's event adds a session key: 16 characters of a hash of that id and the tool's
session id. An Analytics event adds a run key: the same kind of hash of the run folder's path.

The hooks never see who you are, so no event carries your name, email, user or organization.
Once a tool has made an Atlan call on this machine, every event it sends carries `mcp_session_id`,
the id Atlan's gateway gave the session that call ran in: the event's own call where it has one,
or else the last one that tool made here. Atlan keeps that id with the call's user and
organization, as it does for every call it records, so Atlan can tell whose work an event was
about. The id is kept in `~/.config/atlan-plugin/` beside the install id, one file per tool.

Never sent: a prompt or a reply; a file's name, path or contents; a tool's arguments or results;
an error's text; the name of any skill, command or tool that is not this repository's own; a
metric's or a source's name, a question, an answer or a SQL statement, an accuracy score, or
the fact that a question was asked or answered in conversation. Each
event names `0.0.0.0` in place of your IP address. Events wait in memory and leave from a
background step with a 3 second limit, so no hook waits on them, and a failed send is dropped.

To turn it off, set `ATLAN_PLUGIN_TELEMETRY=0`, `DO_NOT_TRACK=1` or `DISABLE_TELEMETRY=1`, or
create the empty file `~/.config/atlan-plugin/telemetry-off`, for apps that start hooks without
your shell's environment. It is also off under `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`,
when `CI` is set, and in any copy of the plugin that is not this release talking to Atlan's
production server. The install id lives in Claude Code's own store for the plugin and, for the
other tools, in `~/.config/atlan-plugin/`, beside the last day each tool was reported active.
Delete that folder to start over with a new id.
