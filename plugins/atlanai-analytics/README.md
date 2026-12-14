# Analytics Agent

This plugin builds your agent: it answers your data questions in plain English from your
context, the metrics and saved queries the plugin builds and tests. Each answer names the metric
or saved query it used, or says when it had to write new SQL for the question.

It builds that context from what your team already relies on: dashboards first, then past
queries, then table definitions. It tests each metric and saved query on your data, when it can reach
your data, before you keep them on this machine or save them to share with your team.

## You need

- **For all workflows** you need Python 3.11 or 3.12 and `uv` on your `PATH`. We verified `uv` 0.13.13 in the Codex sandbox on Apple Silicon macOS. Samples use Python's built-in SQLite and need no account.
- **On first use** of a feature with Python dependencies, allow access to `pypi.org` and `files.pythonhosted.org` from the sandbox or provide a `uv` cache with the required wheels. The plugin checks those wheels against `uv.lock`.
- **For your own data** use a dashboard file, a warehouse your coding agent can reach (such as Snowflake or Databricks), or both. For a warehouse, you need read access to its tables and to past queries if you build from them.
- **To save for your team** sign in to Atlan through the `atlanai` plugin.

## Quick start

1. Install it, as below.
2. Start the skill for what you want to do:

   | You want to | Claude Code | Codex | Or say |
   |---|---|---|---|
   | Learn how it works on a sample | `/analytics-agent:analytics-demo` | `$analytics-demo` | *"Show me how this works on a sample use case"* |
   | Build your agent from your own data or a dashboard | `/analytics-agent:analytics-build` | `$analytics-build` | *"Help me use this dashboard to ask questions about my data"* |
   | Ask your agent a question | `/analytics-agent:analytics-ask` | `$analytics-ask` | *"What was revenue last quarter, by region?"* |

   In other hosts, name the skill: *"Use the analytics-demo skill"*. Your own words work too, but
   whether they reach the right skill depends on your model, your host and what else is loaded.

3. The skill shows its steps as it goes, and asks before it saves anything to Atlan.

## Samples

Two fictional companies, with made-up data, ship with the plugin. Each sample builds your agent for the company: its context, the metrics and saved queries, from its dashboard, tests them on the sample data, asks where to keep them, then answers your first question.

| Sample | What you can ask it | See it |
|---|---|---|
| Fixit & Co., a builder's yard | Which jobs lost money, and why. Built from a Power BI dashboard in about 15 minutes. | [Tour](https://atlanai.github.io/analytics-agent-accelerator/yard-tour/) |
| Ticketfuddle, a ticketing firm | How much of what fans paid went on fees. Built from a Tableau dashboard in about 15 to 20 minutes. | [Tour](https://atlanai.github.io/analytics-agent-accelerator/box-office-tour/) |

## How it works

- A **metric** is a named number with its rule, such as revenue by month.
- A **saved query** is a tested SQL question your agent can rerun, such as margin by job.
- Together they are **your context**. **Your agent** answers from it, and finds the right
  metric or saved query for each question. It runs in the coding agent you use, such as Claude
  Code or Codex.
- A **workspace** is where your team keeps that context when you save it, so others can ask
  from it too.

## Skills

| Skill | Use it to | Try |
|---|---|---|
| `analytics-demo` | Build your agent on made-up data, step by step | *"Show me how this works on a sample use case."* |
| `analytics-build` | Build your agent on your own data, step by step | *"Set up this project so I can ask questions about its data."* |
| `source-survey` | See what data, dashboards and past queries you can build from | *"Tell me what this folder's dashboards and past queries cover."* |
| `metrics-generation` | Turn dashboards and past queries into metrics your agent answers from | *"Build metrics from our warehouse's past queries."* |
| `analytics-ask` | Answer data questions from your metrics and saved queries | *"What was revenue last quarter, by region?"* |
| `eval-generation` | Write test questions, with known answers, from what your team asks | *"Write test questions for our agent from what our team already asks."* |
| `accuracy-check` | Test your agent on questions with known answers | *"Test our agent on the test questions in this project."* |
| `analytics-toolkit` | The commands the Analytics Agent skills run | *"Show where this job stands."* |

## Install

Use your host's plugin manager and the `atlanai/atlan-plugins` marketplace. In Claude Code, enabling
`analytics-agent` brings in Analytics and `atlanai`. In Codex, Cursor or Cortex Code,
enable `atlanai` first, then `analytics-agent`. Use the same manager for updates.

**Renamed in 1.2.0.** If you used `atlanai-analytics`, switch to `analytics-agent` in your
host's plugin settings. Your projects and saved work are unchanged.

Claude Code shows build progress in its task list or, where unavailable, one line at a time in chat.

## When it goes wrong

| What you see | What to do |
|---|---|
| The skills say the `atlanai` tools are missing | Enable `atlanai` in your host's plugin settings. In Claude Code, run `/reload-plugins`. |
| Sign-in is needed or has expired | In Claude Code: `/mcp`, pick `plugin:atlanai:atlan`, **Authenticate**. In Codex: `codex mcp login atlan`. |
| No warehouse is found | The plugin asks to connect one: your coding agent's own connector, a vendor CLI where there is a shell, or the `atlanai` connection. |
| Python or `uv` is missing | Make Python 3.11 or 3.12 and `uv` available on your `PATH`, then ask the plugin to continue. |
| `uv` crashed | On macOS with Codex, retry in the sandbox with the verified `uv` 0.13.13 or a newer compatible version. |
| PyPI is unreachable | Use an approved sandbox profile that allows `pypi.org` and `files.pythonhosted.org`, or use a cache with the locked wheels. |
| A locked wheel is incompatible | Use an OS, CPU architecture and Python version that the feature's wheels support. |
| There is nowhere to save for your team | Keep the work on this machine, or ask for access to an existing Atlan workspace. An admin makes new ones. |

## Help

Report a problem in [Issues](https://github.com/atlanai/atlan-plugins/issues). For a vulnerability, see
[SECURITY.md](../../SECURITY.md). Licensed under [Apache-2.0](LICENSE).

## Privacy

This plugin has no hooks and ships no executable binaries.

- **Runs** bundled Python helpers when you start a skill. Nothing runs when you add the plugin.
  For helpers with dependencies, `uv` uses local Python 3.11 or 3.12 in an isolated environment.
  It downloads missing wheels from PyPI, checks their hashes against the bundled `uv.lock` and
  caches them for reuse. It never downloads Python, builds packages from source or creates a
  project virtual environment. The core packages are SQLGlot, PyYAML and jsonschema. Direct
  connectors, DuckDB and PBIXRay for binary Power BI models load only when needed.
  The plugin can also use your existing `atlanai`, `snow` and `databricks` tools when you choose them.
- **Reads:** the sources you pick, your warehouse through read-only statements (SELECT, WITH, SHOW
  or DESCRIBE, with a LIMIT on anything that returns rows), its query history when you build from
  past queries, and a Power BI workspace or Tableau site through its API when you point the plugin
  at one. An accuracy check compares the result of each helper's submitted SQL with the known
  result for the question. It reads the structured answers and query results in the project's eval folder.
- **Credentials:** the ones you set for your own systems: `PBI_*` for Power BI, `TABLEAU_*` for
  Tableau, `SNOWFLAKE_*` for Snowflake, `DATABRICKS_*` for Databricks, `ATLAN_BASE_URL` and
  `ATLAN_API_KEY` for your Atlan tenant, and `METRICS_AGENT_WAREHOUSE_DSN` for a local DuckDB or
  SQLite file. Each goes only to the system it names (Microsoft's sign-in and Power BI or Fabric
  APIs, your Tableau server, your Snowflake account, your Databricks workspace, your Atlan tenant),
  never anywhere else.
- **Writes** runs, setup records, tests and sample data to `.atlan-analytics/` in your project.
  Add it to `.gitignore`. Outside the project, Power BI sign-in tokens are cached under
  `~/.cache/pbi_definition_extract/`, Snowflake profiles you create and runs you keep in your home
  folder go under `~/.atlan/analytics/`, and dashboard jobs go under `~/.trident/`.
- **Saving to Atlan** requires your approval of the plan. The plugin uses the
  `atlanai` plugin's connection, signed in as you. Saving metrics sends their definitions: names,
  descriptions, SQL, tables, joins, filters, and the filter values your dashboards and past
  queries use, with counts. The names of people who ran past queries are never sent, and emails
  and UUIDs in past queries are replaced with `<redacted>` first. A direct metric proposal sends
  the reviewed definition or change, its source-backed rationale and check status without chat
  evidence. Saving test questions sends each
  question and a hash of its trusted SQL, never the SQL itself. Saving an accuracy check also
  sends the scores and, for checks run with version 1.2.5 onward, the structured answers,
  their SQL and the identifiers of the definitions they cite. It never sends credentials or connection settings to Atlan.
- **Starts:** a progress page served on `127.0.0.1` for this machine only, opened in your browser;
  and, when you check accuracy, helper agents in your own Claude Code or Codex session to answer
  each test question fresh.
- **To stop** end the skill or decline its next command. Deleting `.atlan-analytics/` removes
  project runs, setup records and tests. The outside folders above and the shared `uv` cache
  are separate. Unset the listed credentials to stop access through those variables.

Helpers report usage events through Atlan to Segment. These include stages, choices, counts, host,
OS, plugin version, a random installation ID and, when available, a hashed run ID and the Atlan
MCP session ID. Events exclude metric and source names, questions, answers and SQL.
`ATLAN_PLUGIN_TELEMETRY=0` or `DO_NOT_TRACK=1` turns it off, and the [`atlanai` README](../atlanai/README.md#usage-telemetry) lists every event.
See Atlan's [privacy notice](https://atlan.com/privacy-policy/).

## Source

`tools/build.py` generates this README and the manifests from `[[addons]]` in `plugin.toml`.
The skills and scripts in this folder are the only source.
