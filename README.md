<p align="center">
  <img src="assets/hero.png" alt="Atlan plugins: your organization's skills, agents, knowledge and MCP servers, in the coding agent you already use" width="100%">
</p>

<p align="center">
  <a href="https://github.com/atlanai/atlan-plugins/actions/workflows/ci.yml"><img src="https://github.com/atlanai/atlan-plugins/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <a href="https://agent-plugins.org"><img src="https://img.shields.io/badge/Agent%20Plugins-1.0-2026D2" alt="Agent Plugins 1.0"></a>
</p>

<p align="center">
  <a href="https://platform.atlan.com/">Docs</a> ·
  <a href="#install">Install</a> ·
  <a href="#plugins">Plugins</a> ·
  <a href="#what-you-can-ask">What you can ask</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#privacy-and-security">Privacy and security</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

# Atlan plugins

Atlan's plugin marketplace for AI agents. Install one plugin, sign in once, and the agent you
already use has your **Agent Brain**: the notes, skills and apps that are yours, the same in every
agent. It also reaches the rest of your organization's Atlan Trident, the skills, agents, knowledge
and MCP servers your teams have published, and can publish new work back.

## Install

You need an account in an Atlan organization. You sign in through your browser, so there is no
API key to create or paste. Nothing is copied to your computer to keep in step, so an agent in the
cloud gets the same as one on your laptop.

| Agent | Install | Sign in |
|---|---|---|
| [Claude Code](https://code.claude.com) | `claude plugin install atlanai --marketplace atlanai/atlan-plugins` | `claude mcp login plugin:atlanai:atlan` in a terminal, or ask for it in a chat, as below |
| [OpenAI Codex](https://openai.com/codex/) | `codex plugin marketplace add atlanai/atlan-plugins`, then `codex plugin add atlanai@atlan` | `codex mcp login atlan`. Then in a new chat trust Atlan's hooks: `/hooks`, or **Review hooks** in the app |
| [Claude](https://claude.ai) chat and Cowork | **Customize**, **Plugins**, **Add**, **Add marketplace**: `atlanai/atlan-plugins`; add **Atlan Trident** | **Connect** on its **Connectors** tab |
| [Cursor](https://cursor.com), now Grok Build | **Customize**, **From GitHub Repository**: `https://github.com/atlanai/atlan-plugins`; install **Atlan Trident** | Connect `atlan` there |
| Grok Build CLI | `grok plugin marketplace add atlanai/atlan-plugins`, then `grok plugin install atlanai` | `/mcps`, choose `atlan`, press `i` |
| [GitHub Copilot CLI](https://docs.github.com/en/copilot) | `copilot plugin marketplace add atlanai/atlan-plugins`, then `copilot plugin install atlanai@atlan` | `/mcp auth atlan` in a session |
| [VS Code with GitHub Copilot](https://code.visualstudio.com/docs/copilot/overview) | [Open the install link](https://vscode.dev/redirect?url=vscode%3A%2F%2Fchat-plugin%2Finstall%3Fsource%3Datlanai%252Fatlan-plugins%26plugin%3Datlanai%26harness%3Dcopilot) and confirm | **Authenticate**, when the next chat asks |
| [Antigravity](https://antigravity.google) | `agy plugin install https://github.com/atlanai/atlan-plugins/tree/main/plugins/atlanai` | On the first Atlan call, or `/plugin`, `atlanai`, **Sign in** |
| Droid, Devin, OpenClaw, Hermes, Kiro, Cortex Code | One or two commands each, in the [install guide](plugins/atlanai/skills/atlan-get-started/references/install-and-sign-in.md) | In the guide |
| Any other MCP client | Add the server `https://api.atlan.com/mcp` (Streamable HTTP with OAuth). Skills on their own: `npx skills add atlanai/atlan-plugins` | In the browser |

Then open a new chat and type: *"Connect me to Atlan."* It answers with who is signed in and what
is yours, and helps with the sign-in where one is missing: in a terminal, Claude Code hands you the
link. There, `/atlanai:get-started` does the same.

The [install guide](plugins/atlanai/skills/atlan-get-started/references/install-and-sign-in.md) also
covers switching organization, updating, and a Claude Team or Enterprise plan, where an Owner first
adds the connector for everyone. For the analytics add-on, install `analytics-agent` the same way.
Claude Code installs `atlanai` with it; every other agent needs `atlanai` first.

> **Not the `atlan` plugin in Anthropic's directory, nor the Atlan in Cursor's Marketplace.** Both
> are Atlan's data catalog (atlanhq/agent-toolkit), a different product on a different server. This
> marketplace's plugin is `atlanai`, and the two work side by side. Codex keeps only one `atlan`, so
> there the [install guide](plugins/atlanai/skills/atlan-get-started/references/install-and-sign-in.md) first gives the catalog a new name.

## Plugins

| Plugin | What it adds |
|---|---|
| [**Atlan Trident**](plugins/atlanai) (`atlanai`) | Atlan's remote MCP server, your Agent Brain in each new chat, and the skills to find, use and publish what is in Atlan Trident. Every other plugin here builds on it. |
| [**Analytics**](plugins/atlanai-analytics) (`analytics-agent`) | Answers data questions from your managed metrics, mines your warehouse's past queries into metrics and saved queries, and builds, evaluates and improves a talk-to-data agent on them. Works with Snowflake, Databricks or another warehouse. |
| [**Cowork Skill Sync**](plugins/atlanai-cowork-skill-sync) (`atlanai-cowork-skill-sync`) | Claude only, preview. Keeps the skills you create in claude.ai and Cowork synced to your personal Atlan Trident workspace, with a daily Cowork scheduled task. |
| [**Trident Mods**](plugins/atlanai-mods) (`atlanai-mods`) | Claude Code only. Atlan Trident reads run without a prompt, writes ask first, and an archive or move shows what depends on the artifact. Fixes misplaced session ids and rationales, shows each Atlan call as one readable line, lists what the session read and changed in a pane, follows a skill publish in a band above the prompt, and picks a skill to load with `/atlan skills`. Reports a broken connection on the status line. |

### Atlan Trident

The core plugin connects one MCP server, `atlan`, and teaches your agent when to use it.

| Skill | Use it to |
|---|---|
| `atlan-get-started` | Check the connection, learn how calls work, and find the right skill |
| `atlan-find-artifacts` | Search skills, agents, knowledge, MCP servers, files and outputs |
| `atlan-use-skill` | Run a skill from your Agent Brain or your organization now, or install it in this project |
| `atlan-use-mcp-servers` | Call Slack, Linear or any other server registered in Atlan, or register a new one |
| `atlan-manage-artifacts` | Archive, move, deprecate, roll back or approve an artifact, showing what depends on it first, and see what waits for review |
| `atlan-continue` | Pick up an artifact handed over from the Atlan dashboard |
| `atlan-memory` | Recall and save what your AI agents know: how you like things done, decisions, project facts |
| `atlan-troubleshoot` | Diagnose sign-in errors, refusals, conflicts, rate limits and failed uploads |
| `atlan-content` | Write, upload, read or append files in Atlan Trident |
| `atlan-author-skills` | Create a skill in Atlan or publish a new version |
| `atlan-author-agents` | Register an agent or harness, link a repository's agent, or update one |
| `atlan-author-knowledge` | Publish knowledge to Atlan, or update it |
| `atlan-connect-repo` | Record where a skill came from, or sync a repository's skills from GitHub |
| `atlan-share` | Share a result with your team through Atlan, and post the hand-off to Slack |

In Claude Code and Cursor, the commands `/atlanai:get-started`, `/atlanai:use-skill <skill_…>`,
`/atlanai:continue <output_…>` and `/atlanai:share` run `atlan-get-started`, `atlan-use-skill`,
`atlan-continue` and `atlan-share`; those four skills hide their own slash entries, so each task is
listed once. `/atlanai:feedback` drafts feedback for Atlan and leaves sending it to you. In Codex, the plugin
runs `atlan-get-started` right after install; `codex plugin marketplace upgrade atlan` takes a new version there.

### Trident Mods

A [mod](https://code.claude.com/docs/en/plugins/mods/overview) for Claude Code v2.1.287 or later:
TypeScript that runs inside Claude Code and changes how it treats the `atlan` server's tools.
Install it with `claude plugin install atlanai-mods --marketplace atlanai/atlan-plugins`. Other
agents do not load mods, and every skill works without it. See its
[README](plugins/atlanai-mods) for what it calls and how organizations that allow only managed
mods deploy it.

### Analytics

An add-on for the analytics workload. It uses the core plugin's connection and declares no MCP
server of its own, so no Atlan tool appears twice. It finds your warehouse through Atlan or a
connector you already have, and asks you to connect one when it is missing. Building and
evaluating an agent uses Claude Code or the existing isolated Claude/Codex runner. See its [README](plugins/atlanai-analytics) for the full
list of skills and agents.

New metric runs use the owned metrics module with its original input plugs, readers,
authoring gates and verification. The plugin drives the interview and keeps its existing
Atlan Trident publication flow. See [the module boundaries and setup](docs/metrics-module.md).

### Cowork Skill Sync

A Claude-only add-on, in preview. `/atlanai-cowork-skill-sync:setup` creates a daily Cowork
scheduled task that sends your new and changed claude.ai and Cowork skills to your personal Atlan
Trident workspace, through the core plugin's connection. Text skills only, up to 256 KiB each.
See its [README](plugins/atlanai-cowork-skill-sync) for what an organization owner and each person
set up.

## What you can ask

These work in any host once you are signed in.

| Ask | What happens |
|---|---|
| *"Write the release notes for this version."* | Looks in your Agent Brain first: follows your release-notes skill and what you said about them before |
| *"Remember that finance wants CSVs with semicolons."* | Saves one note that every agent you connect can read |
| *"Show my organization's skills and agents in Atlan."* | Lists what your workspaces hold |
| *"Find an Atlan skill for writing release notes and use it here."* | Uses one from your Agent Brain if it fits. Otherwise shows what your organization has and asks which one to use |
| *"Post a summary of this PR to our team's Slack channel through Atlan."* | Calls an MCP server your organization registered in Atlan, under your permissions |
| *"Share this report with the platform team and post it in #platform-eng."* | Records it in the team's workspace, versioned on each share, and posts the hand-off to Slack after you approve the post |
| *"Publish the skill in this folder to Atlan."* | Bundles the folder, uploads it and creates a new version |
| *"Sync this repository's skills to Atlan from GitHub."* | Sets up GitHub-to-Atlan sync for the repository |
| *"Why did my last Atlan call fail?"* | Reads the error and the session record, and says what to fix |
| *"What was revenue last quarter, by region, from our published metrics?"* | With Analytics: answers from a managed metric and names the definition it used |

## How it works

```mermaid
flowchart LR
  agent["Your AI agent<br/>Claude, Codex, Cursor, Copilot"]
  plugin["atlanai plugin<br/>start text, skills, commands"]
  addon["Add-ons<br/>analytics-agent, atlanai-cowork-skill-sync"]
  gateway["Atlan MCP gateway<br/>api.atlan.com/mcp<br/>OAuth, permissions, sessions"]
  brain["Your Agent Brain<br/>notes, skills, apps"]
  registry["Atlan Trident<br/>skills, agents, knowledge, files, outputs"]
  servers["Your organization's MCP servers<br/>Slack, Linear, warehouses, ..."]

  agent --> plugin
  agent --> addon
  plugin -- "one OAuth sign-in" --> gateway
  addon -. "uses atlan's connection" .-> gateway
  gateway --> brain
  gateway --> registry
  gateway --> servers
```

**When a chat starts**, the agent learns what is yours. In Claude Code the plugin asks Atlan for one
short index, the titles of your notes with the names of your skills and apps, and adds it to the
chat. Elsewhere one fixed text says the index exists and which tool returns it: as a hook in Codex,
GitHub Copilot CLI, Cowork and Droid, and as a rule in Cursor, Antigravity and Devin. The agent opens
a note or a skill only when the task needs it (`mcp__memory_search`, `mcp__memory_read`), and saves a
new note with `mcp__memory_write`. An app with neither hooks nor rules has the same tools, and one
paragraph you paste into its settings makes it look by itself.

**For everything else**, the `atlan` server runs Atlan's MCP gateway in search mode. A few helpers reach Atlan Trident's
own tools, every Atlan app's tools and every MCP server your organization registered:
`mcp__search_tools` and `mcp__describe_tools` find a tool, and a runner for each level of risk
calls it (`mcp__call_read_tool` and its batch form `mcp__call_read_tools` for reads,
`mcp__call_write_tool` for writes, `mcp__call_tool` for anything destructive), so your tool can
let reads run and ask before the rest. `mcp__connect_server` connects your account for one of
those servers. The agent searches for the tool it needs instead of loading hundreds of schemas
up front. Atlan checks your permissions on each call and records it in a session you can review.

The skills are plain Markdown. They teach the agent which tools to call and in what order,
and point at live tools instead of copying reference data that would go stale.

## Privacy and security

- **Little runs on your machine.** The add-ons have no hooks and no binaries. Analytics' skills
  run the Python helpers bundled with them and keep their working files in your project. Cowork
  Skill Sync runs one Node script that lists your Claude skills and their hashes. `atlanai-mods` is
  code that runs inside Claude Code; its [README](plugins/atlanai-mods) lists every call it makes.
- **`atlanai` runs hooks when a chat starts and when the agent calls Atlan.** Codex runs them only
  once you trust them in `/hooks`. Codex, Cursor and GitHub Copilot need `python3` for them.
  - *When a chat starts.* In Claude Code it asks Atlan for the index of your notes, skills and apps,
    over your sign-in, naming the project by its repository address or folder name. Elsewhere it asks
    Atlan for nothing about you: it prints one fixed text. `ATLAN_PLUGIN_MEMORY=0` turns off both, but not
    the text where it is a rule or Claude's own start line. It also reads `atlanai`'s public manifest on
    `main`, so the agent can tell you once when an update is out (`ATLAN_PLUGIN_UPDATE_CHECK=0` turns
    it off).
  - *When the agent publishes.* Given `files_from`, it reads that one folder in your working tree,
    refuses links, credential files and folders, and anything outside the tree, and sends the files
    only in that same call to Atlan. It can also load one digest-bound local JSON batch of metrics or
    saved queries into an Atlan bulk-create call, under the same path, credential and size checks.
    In Codex, a call filled in this way may run without Codex's own approval prompt, so the skills
    show you their plan and ask first. The hook holds back a shared output whose text matches a
    credential shape, naming the line. When Analytics requests receipt recording, it saves native
    results as immutable private run files and small tool-id mappings in `.atlan-receipt-pending/`.
  - *After a failed Atlan call,* in Claude Code, the agent may offer to draft feedback
    (`DO_NOT_TRACK=1` turns it off). You see it and send it yourself; no hook sends it.
- **Your notes stay yours.** Atlan keeps notes only after you turn that on. They are private to you
  and the agents you connect, an agent tells you in one line when it saves one, and you can read and
  remove them in Atlan, under Agent Brain.
- **Your sign-in, your permissions.** Every call carries your own OAuth sign-in, and Atlan
  enforces your organization's permissions on it. The plugins hold no credentials.
- **Every call is recorded.** Atlan keeps each call in a session you can review in the
  dashboard.
- **One identifying header.** Requests carry `X-Atlan-Client: atlan-plugin/<version>`, so
  Atlan can tell a session came from this plugin.
- **Usage telemetry is on by default.** `atlanai`'s hook sends usage events through an Atlan host to Segment, the
  pipeline the Atlan dashboard uses: which of these plugins' own skills and commands ran, what
  the publish helper refused, and which stage an Analytics run reached, with counts. No prompt,
  path, file, argument, result, error text, metric name or question is sent, and the plugins
  never see who you are. `ATLAN_PLUGIN_TELEMETRY=0` or `DO_NOT_TRACK=1`
  turns it off. The [plugin's README](plugins/atlanai/README.md#usage-telemetry) lists every
  event and property.

See Atlan's [privacy notice](https://atlan.com/privacy-policy/). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## Troubleshooting

- **Atlan skills or tools appear twice.** The `atlan` server was also added by hand, or an older copy
  of `atlanai` came from `https://api.atlan.com/public/marketplace.git`, which is closed. Keep this one.
- **The wrong account or organization.** The browser sign-in decides both. Sign the `atlan` server out,
  sign in again and pick the right organization on Atlan's page.
- **A new chat knows nothing about you.** In Codex, trust Atlan's hooks (`/hooks`, or **Review hooks** in
  the app); it asks again after an update that changes them. Then ask *"Connect me to Atlan."*
- **The Atlan tools are about search, lineage and glossaries.** That is the data catalog, a different
  product. Install `atlanai` beside it; in Codex, by the [install guide](plugins/atlanai/skills/atlan-get-started/references/install-and-sign-in.md).
- **The add-on says the Atlan tools are missing.** Outside Claude Code, install `atlanai` first,
  then sign in to its server.
- **Upgrading from 0.2 or earlier.** The plugins were named `atlan` and `atlan-analytics`.
  Uninstall them (`claude plugin uninstall atlan@atlan-plugins`, and the same for
  `atlan-analytics`), then install `atlanai`. Slash commands move from `/atlan:` to `/atlanai:`.
- **Installed from the `atlan-plugins` marketplace.** The marketplace is now named `atlan`.
  Remove the old one (`claude plugin marketplace remove atlan-plugins` in Claude Code) and
  install again.
- **A call is refused or fails.** Ask your agent to use `atlan-troubleshoot`. It reads the
  error and says whether to sign in again, ask for access or retry.

## Repository layout

```
.claude-plugin/marketplace.json   the marketplace, for Claude and Claude Code
.agents/plugins/marketplace.json  the same marketplace, for Codex
.cursor-plugin/marketplace.json   the same marketplace, for Cursor
plugins/<name>/                   one folder per plugin: manifests, skills, commands and agents
plugin.toml                       the source of every manifest
tools/                            the build and lint, and their tests
```

Every plugin is a folder under `plugins/`, the layout Anthropic's
[official marketplace](https://github.com/anthropics/claude-plugins-official) and OpenAI's
[plugins](https://github.com/openai/plugins) use. A workload built on Atlan Trident ships as its
own plugin, named `atlanai-<workload>`. A Claude Code mod ships the same way, as `atlanai-mods`.
Cortex Code installs from a plugin's folder on GitHub and reads its `.cortex-plugin/` manifest.

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) to set up and run
the checks, and [AGENTS.md](AGENTS.md) for the layout rules, environments and releases. Everyone
taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## License

[Apache-2.0](LICENSE). Atlan and the Atlan logo are trademarks of Atlan; the license does not
grant rights to them.
