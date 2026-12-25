# Installing the plugin and signing in

Give the user the step for the tool they are in, and wait for them to say they have signed in.
The sign-in happens in their browser: never ask for a token, a password or a code in chat.

**When you run the sign-in command yourself,** run it in the background: it waits for the browser, and
they don't see its output. Before you wait for it, write them "Sign in to Atlan for <tool>: <link>",
and end each message with that line until they have signed in: what you write between two commands may
reach them only as a summary, without the link. Wait for the command to end, up to 10 minutes, and do
one tool at a time. If it timed out, as Codex and OpenCode 1 do after 5, run it once more and give them
the new link. Then run that tool's own list command: it, not the install message, says whether the
sign-in worked. Claude Code is the exception: its sign-in command refuses to run without a terminal of
its own.

## Before anything: an Atlan account

Sign-in needs an account in an Atlan organization: an existing membership, an open
invitation, or a company domain the organization lets people join. Atlan signs people in
with an emailed code, Google, or the company's single sign-on. Someone with none of these
should ask their organization's Atlan admin for an invitation, or contact
support@atlan.com. The web dashboard is https://app.atlan.com.

## Install, per tool

One install per tool brings everything: the server, the skills and, where the tool runs them, the
hooks that bring the person's Agent Brain into each new chat.

**Claude Code** (terminal, desktop app and IDE extensions)

The person, in their own terminal:

```
claude plugin install atlanai --marketplace atlanai/atlan-plugins
claude mcp login plugin:atlanai:atlan
```

You, in a Claude Code session: run only the first line. Ask if they are ready to sign in, then end your
turn: the plugin loads when the turn ends. Then call `mcp__plugin_atlanai_atlan__authenticate` and give
them its link. The tools arrive by themselves once they approve. No such tool: ask them to type
`/reload-plugins`, or to sign in from `/mcp`, `plugin:atlanai:atlan`, **Authenticate**.

**In an app that runs Claude Code** you have no such tool. The person signs in there:

- Claude desktop app: `/mcp`, `plugin:atlanai:atlan`, **Connect**. It loads a new plugin only in the next chat.
- VS Code: `/mcp`, `plugin:atlanai:atlan`, **Authenticate**.
- T3 Code: **Settings**, **Tools**, **Sign in** beside `plugin:atlanai:atlan`.
- Conductor: `/mcp`, which opens a terminal; there `plugin:atlanai:atlan`, **Authenticate**.
- Any other app, or one you cannot tell: the second line above in a terminal, then a new chat.

No `claude` command: `"$CLAUDE_CODE_EXECPATH"` is the Claude Code this chat runs in. In a line for the
person, write its path out, in quotes: it can hold a space, and their terminal does not have the variable.

`claude mcp list` shows the state. When it shows `atlan` and no `plugin:atlanai:atlan`, they once added
the server by hand and Claude Code uses that one: use `atlan` in these steps instead.

They can also type the install in the session, as
`/plugin install atlanai --marketplace atlanai/atlan-plugins`. Claude Code before 2.1.275 needs the
two-step form, `/plugin marketplace add atlanai/atlan-plugins` then `/plugin install atlanai@atlan`.

**OpenAI Codex** (CLI and app)

```
codex plugin marketplace add atlanai/atlan-plugins
codex plugin add atlanai@atlan
codex mcp login atlan
codex mcp list
```

In the ChatGPT app the person signs in from **Settings**, **Plugins**, **MCPs**: **Authenticate** beside
`atlan`. The app puts no `codex` command in your shell. For the commands above use its own: `../bin/codex`
from the folder in `$PATH` that ends in `/codex-path`.

`codex mcp list` shows `OAuth` beside `atlan` once they are signed in, and `Not logged in` before.
Installing from inside Codex (the app's plugin directory, or `/plugins` in the CLI) opens
Atlan's sign-in page right away. In the Codex CLI, `/mcp login atlan` in a chat does the same as the
third command, and that chat gets the tools as soon as the sign-in finishes; a sign-in from a
terminal reaches chats opened after it. `No MCP server named 'atlan' found` means the plugin
is not installed or is turned off: run the first two again.

Last, in a new chat, the person trusts the Atlan hooks: `/hooks` in the CLI, **Review hooks** in the
app (or Settings, Hooks). Nobody can do that for them.

**The data catalog in Codex.** Codex keeps one server and one marketplace named `atlan`, and Atlan's
data catalog, another product, uses both names. When `codex mcp list` shows `atlan` at an address other
than `https://api.atlan.com/mcp`, ask: "May I rename your data catalog to atlan-catalog in Codex, so
that both work?" On a no, change nothing: this plugin cannot connect there. On a yes, with the address
that list shows:

```
codex mcp add atlan-catalog --url <that address>
codex mcp remove atlan
codex plugin remove atlan@atlan
codex plugin marketplace remove atlan
```

The first one opens the data catalog's own sign-in page and waits, so say which product the page is for.
Keep the order, as a plugin whose marketplace is gone stays on and no list shows it. A removal that finds
nothing is fine. Then run the two install commands above, even if this plugin was there before: the last
removal takes its marketplace too.

A name under `Bearer Token Env Var` is a key that the first command would lose. The person then renames
`mcp_servers.atlan` to `mcp_servers.atlan-catalog` in `~/.codex/config.toml` instead of the first two.

`added from a different source` while `atlan` is at the right address, or not there at all, is an old copy
of this marketplace: run the last removal alone, then install as above.

**Claude chat and Cowork** (claude.ai, the Claude desktop and mobile apps)

One install covers chat, Cowork and Claude Code on the same account. In Claude, open
**Customize**, then **Plugins**, **Add**, **Add marketplace**; enter `atlanai/atlan-plugins` and add
**Atlan Trident**. Adding the plugin does not sign anyone in: open its **Connectors** tab
and click **Connect**, which opens Atlan's sign-in page.

On a Team or Enterprise plan, an Owner adds connectors for the organization, so **Connect** may
be missing until they do. Give the user this note to send their Claude Owner:

> Please add Atlan as a connector for our Claude organization: Settings, Connectors, add a
> custom connector with the URL `https://api.atlan.com/mcp`. Each of us then signs in with our
> own Atlan account. Owners can also make the Atlan plugin installed by default.

**GitHub Copilot CLI**

```
copilot plugin marketplace add atlanai/atlan-plugins
copilot plugin install atlanai@atlan
```

Then, in a Copilot session, `/mcp auth atlan` signs in.

**VS Code with GitHub Copilot**

Open `vscode://chat-plugin/install?source=atlanai%2Fatlan-plugins&plugin=atlanai&harness=copilot` and
confirm, or run **Chat: Install Plugin from Source** and enter `atlanai/atlan-plugins`. The next chat
says that `atlan` requires authentication: choose **Authenticate** and sign in in the browser.

**Cursor, now called Grok Build** (the app)

Open **Customize**, choose **From GitHub Repository**, enter `https://github.com/atlanai/atlan-plugins`
and install **Atlan Trident**. Then connect its `atlan` server there to start the browser sign-in. On a team plan
an admin can add the repository as a team marketplace for everyone. The **Atlan** in its own
Marketplace is the data catalog, a different product.

**Grok Build CLI**

```
grok plugin marketplace add atlanai/atlan-plugins
grok plugin install atlanai
```

It asks to confirm the plugin; `--trust` answers that when you run it for someone who asked for it. A
marketplace that is `already configured` is fine. Then in Grok type `/mcps`, choose `atlan` and press
`i` to sign in. `grok inspect` shows a plugin's server; `grok mcp list` does not.

**Antigravity**

```
agy plugin install https://github.com/atlanai/atlan-plugins/tree/main/plugins/atlanai
```

The app alone has no `agy` command: copy `plugins/atlanai` of that repository to
`~/.gemini/config/plugins/` instead.

The first Atlan call in a new chat opens the sign-in. Or, in `agy`, type `/plugin`, open `atlanai` and
choose **Sign in**; in the app, open **Plugins** in the sidebar, **Installed**, and **Authenticate**. Where
there is `agy`, then look at `agy mcp list`: an `atlan` there at `https://api.atlan.com/mcp` was added by hand
and is now a second copy, so offer `agy mcp remove atlan`. At any other address it is another product:
leave it.

**More tools that take the plugin**

| Tool | Install | Sign in |
|---|---|---|
| Droid | `droid plugin marketplace add atlanai/atlan-plugins`, then `droid plugin install atlanai@atlan-plugins --scope user` | `/mcp` in a chat, `atlan`, **Authenticate** (`droid mcp auth` goes through every server) |
| Devin | `devin plugins install atlanai/atlan-plugins#plugins/atlanai`, for its cloud sessions and desktop app too | `devin mcp login atlan`; in the cloud, Customize, MCPs |
| OpenClaw | `openclaw plugins install atlanai --marketplace atlanai/atlan-plugins --force --accept-capabilities` (`--force` accepts a plugin from outside OpenClaw's own hub and replaces an older copy, `--accept-capabilities` accepts what it adds: without both it stops where nobody can answer), then `openclaw mcp add atlan --url https://api.atlan.com/mcp --transport streamable-http --auth oauth --no-probe` | `openclaw mcp login atlan`; `openclaw mcp status --verbose` then says `authorized` |
| Hermes | First the sign-in, then `hermes plugins install atlanai/atlan-plugins/plugins/atlanai --enable` | In its own chat, add a remote server `atlan` at `https://api.atlan.com/mcp` with OAuth. `hermes mcp add` is for a person's terminal: it ends with a question, and saves nothing without an answer |
| Kiro | Powers, **Add Custom Power**, **Import power from a repository URL**: `https://github.com/atlanai/atlan-plugins/tree/main/plugins/atlanai` | When Kiro asks |
| Cortex Code Desktop | `/github-plugin-installer https://github.com/atlanai/atlan-plugins/tree/main/plugins/atlanai` | Customize, MCP, **Connect** on `atlan` |

**Any other tool**

Add the server on its own (below). The exact step for each one, chat apps and personal agents
included, is in the Atlan dashboard under Agent Brain, AI agents. A tool that reads Agent Skills can
take those too:

```
npx skills add atlanai/atlan-plugins --skill atlan-get-started
```

This copies skills but not the MCP server. Without `--skill` it offers every skill in the
marketplace, add-ons included.

## Switching account or organization

The browser sign-in decides both, and it lasts until the tool signs out. So sign out, sign in
again, and pick the right organization on Atlan's page. It is remembered per tool: the others keep
theirs.

| Tool | Step |
|---|---|
| Claude Code | `claude mcp logout plugin:atlanai:atlan`, then `claude mcp login plugin:atlanai:atlan`; in a session, `/mcp`, `plugin:atlanai:atlan`, clear the authentication, then **Authenticate** |
| Codex | `codex mcp logout atlan`, then `codex mcp login atlan` |
| Claude chat and Cowork | Settings, Connectors, **Atlan**: disconnect, then **Connect** |
| Others | Sign the `atlan` server out where the tool lists its MCP servers, then connect it again |

The browser may still be signed in to Atlan with the first account: they sign out at
https://app.atlan.com first when the page does not ask. Go on in a new chat, so that nothing from the
other organization is left in this one.

## Updating

Most tools keep the version first installed until it is updated, so a fix released here does not reach
an older install. In Claude Code `claude plugin list` shows the installed version. No new sign-in is
needed.

| Tool | To the current version |
|---|---|
| Claude Code | `claude plugin marketplace update atlan`, then `claude plugin update atlanai@atlan`, and `/reload-plugins` in a running session |
| Codex | `codex plugin marketplace upgrade atlan`, then a new chat. It asks to trust the hooks again when they changed |
| Claude chat and Cowork | Nothing to do: a new version arrives by itself. **Check for updates** on the marketplace brings it sooner |
| GitHub Copilot CLI | `copilot plugin marketplace update atlan`, then `copilot plugin update atlanai` |
| VS Code with GitHub Copilot | **Chat: Update Plugins** in the Command Palette |
| Grok Build CLI | `grok plugin marketplace update`, then `grok plugin update atlanai` |
| Droid | `droid plugin marketplace update`, then `droid plugin update atlanai@atlan-plugins --scope user` |
| Devin | `devin plugins update atlanai` |
| Hermes | `hermes plugins update atlanai` |
| Kiro | Powers, **Atlan Trident**, **Check for updates**, then **Install updates** |
| Others | The install step above, again |

## The MCP server on its own

The server does the work, and the plugin's skills teach the tool to use it. Any MCP client that speaks
Streamable HTTP with OAuth can use it. Name it `atlan`: most tools then keep one server when the
plugin is added later. List the tool's servers first: Codex, Grok Build CLI, OpenCode, Gemini CLI and Pi
replace a server of the same name without asking, and an `atlan` at another address is another product to
keep, under a new name.

| Client | Configuration |
|---|---|
| Claude Code | `claude mcp add --transport http --scope user atlan https://api.atlan.com/mcp` |
| Claude desktop and claude.ai | Settings, Connectors, add a custom connector with URL `https://api.atlan.com/mcp` |
| Codex | `codex mcp add atlan --url https://api.atlan.com/mcp`, which opens the sign-in page at once |
| OpenCode | `opencode mcp add atlan --global --url https://api.atlan.com/mcp` (version 1 has no `--global`), then `opencode mcp auth atlan` |
| Gemini CLI | `gemini mcp add --transport http --scope user atlan https://api.atlan.com/mcp`, then `/mcp auth atlan` |
| Pi | `pi mcp add atlan --url https://api.atlan.com/mcp`, then `pi mcp login atlan --timeout 600` (it gives up after 5 minutes without that) |
| Any other | A remote server at `https://api.atlan.com/mcp` with a browser (OAuth) sign-in and no key |

Append `?tools=full` to the URL to list every tool directly instead of the search-mode
helpers (see `full-mode.md`). Atlan's own setup guide is
https://platform.atlan.com/gateway/mcp/how-tos/connect-a-client, with pages for
[Claude Code](https://platform.atlan.com/clients/claude/how-tos/claude-code) and
[Codex](https://platform.atlan.com/clients/openai/how-tos/codex).

## Listed twice, or another Atlan plugin

- **The `atlan` server added by hand** at this address. In Claude Code it takes the place of this
  plugin's: sign in to `atlan`, or run `claude mcp remove atlan` to use the plugin's. Some other tools list
  both, each with its own sign-in: remove the one added by hand.
- **A second `atlanai` from `https://api.atlan.com/public/marketplace.git`.** That marketplace is
  closed, so its copy gets no updates. Remove that copy and the marketplace, and keep this one.
- **Plugins named after a workspace** come from `aireg`, Atlan's CLI, which keeps copies of that
  workspace's skills on this computer. They are not duplicates of this plugin.
- **The `atlan` plugin in Anthropic's directory, and the Atlan in Cursor's Marketplace**
  (atlanhq/agent-toolkit), are Atlan's data catalog, a different product on a different server
  (`https://mcp.atlan.com/mcp`). It can stay installed beside `atlanai`, whose tools and skills carry
  that name; only Codex needs a new name for it (above). `/plugin install atlan` is not this plugin.
