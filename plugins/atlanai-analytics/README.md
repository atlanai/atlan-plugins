# Analytics Agent

This plugin builds your agent: it answers your data questions in plain English from your
context, the metrics and saved queries the plugin builds and tests. Each answer names the metric
or saved query it used, or says when it had to write new SQL for the question.

It builds that context from what your team already relies on: dashboards first, then past
queries, then table definitions. It tests each metric and saved query on your data, when it can reach
your data, before you keep them on this machine or save them to share with your team.

## You need

- **Local tools** require `uv` on your `PATH`. Analytics Agent uses Python 3.11, 3.12 or 3.13 if available. Otherwise, setup asks before letting `uv` download its own copy.
- **Before first use**, type `/analytics-agent:setup` in Claude Code or select `$setup` in Codex. [Guided setup](#package-setup) explains what your task needs and asks before downloading anything. The demo needs no account.
- **For your own data** use a dashboard file, a warehouse your coding agent can reach (such as Snowflake or Databricks), or both. For a warehouse, you need read access to its tables and to past queries if you build from them.
- **To save for your team** sign in to Atlan through the `atlanai` plugin.

## Quick start

1. [Enable the plugin](#install), then run `/analytics-agent:setup` and review the plan.
2. Start the skill for what you want to do:

   | You want to | Claude Code | Codex | Or say |
   |---|---|---|---|
   | Learn how it works on a sample | `/analytics-agent:analytics-demo` | `$analytics-demo` | *"Show me how this works on a sample use case"* |
   | Build your agent from your own data or a dashboard | `/analytics-agent:analytics-build` | `$analytics-build` | *"Help me use this dashboard to ask questions about my data"* |
   | Ask your agent a question | `/analytics-agent:analytics-ask` | `$analytics-ask` | *"What was revenue last quarter, by region?"* |

   In other hosts, name the skill: *"Use the analytics-demo skill"*. Your own words work too, but
   whether they reach the right skill depends on your model, your host and what else is loaded.

3. Choose a source or keep the work local. Before anything is saved to Atlan Trident, review what will be sent and who can see it.

## Samples

A fictional company, with made-up data, ships with the plugin. The sample builds your agent for the company: its context, the metrics and saved queries, from its dashboard, tests them on the sample data, asks where to keep them, then answers your first question.

| Sample | What you can ask it | See it |
|---|---|---|
| Fixit & Co., a builder's yard | Which jobs lost money, and why. Built from a Power BI dashboard in about 15 minutes. | [Tour](https://atlanai.github.io/analytics-agent-accelerator/yard-tour/) |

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
| `setup` | Find warehouses and files and prepare local dependencies | *"Show me the plan for preparing Analytics Agent and finding my data sources."* |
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

## Package setup

Type `/analytics-agent:setup` in Claude Code or select `$setup` in Codex. In other hosts,
select Analytics Agent Setup. No arguments are needed.

1. **Review the plan.** Setup explains which dependencies Analytics Agent needs and
   how it will find warehouses and files. Choose **Start setup** to continue, narrow
   the check to one folder or task, or choose **Not now** to stop.
2. **See what is available.** Once you agree, setup looks for warehouse connections
   here and through Atlan, lists supported files by name and size in the current project
   folder and its subfolders, and checks local dependencies offline. The only lookup
   sent to Atlan is a generic search for warehouse connectors. For the demo alone,
   say "Just the demo" to skip the survey. The demo needs no account.
3. **Prepare missing tools.** Setup explains what is missing and asks before downloading.
   Only after you approve, `uv` fetches missing packages from PyPI and GitHub, checks the pinned
   versions and hashes, caches them on this computer and verifies they load offline.
   Setup remembers which tools worked. After a plugin update, the first use of each tool you
   approved fetches the version the update pins, from the same sources, under that same approval. If
   that download fails, your work is unchanged and the next use tries again. Run setup again to
   add a source or repair the cache.

Listing a connection does not test it. Opening a file, testing a warehouse with
`SELECT 1` or reading tables each needs your permission.

The first row below is shared by all tasks. Work on your own data also includes DuckDB.
Power BI workspace support includes the file reader. Direct PostgreSQL access also needs
system `libpq`. The table lists direct packages: the engine comes from
this repository's GitHub releases, the others from PyPI. See [uv.lock](uv.lock) for
all versions and hashes.

| Task | Direct packages |
|---|---|
| Demos and local evals | `jsonschema==4.26.0`, `PyYAML==6.0.3`, `sqlglot==30.20.0`, `atlan-analytics-engine @ https://github.com/atlanai/atlan-plugins/releases/download/analytics-engine-v1.0.0/atlan_analytics_engine-1.0.0-py3-none-any.whl` |
| Build metrics on your own data or use DuckDB | `duckdb==1.5.6` |
| Read binary Power BI models | `pbixray==0.15.5` |
| Connect to Power BI | `azure-identity==1.27.0` |
| Connect directly to Databricks | `databricks-sdk==0.158.0`, `databricks-sql-connector==4.7.0` |
| Connect directly to Snowflake | `snowflake-connector-python==4.8.1` |
| Connect directly to PostgreSQL | `psycopg==3.3.6` |

### Where the engine code lives

The metrics engine and the eval builder ship as one Python package, `atlan-analytics-engine`,
instead of as files inside this plugin. They moved because the plugin had grown past what the
Claude directory's automated review can read in one pass. Nothing about how the agent behaves
changed.

- **Readable source.** The full, unminified source is in this repository at
  [`python/analytics-engine/`](https://github.com/atlanai/atlan-plugins/tree/main/python/analytics-engine),
  tagged `analytics-engine-v<version>` for each release. GitHub Actions builds the wheel and sdist from reviewed
  source and publishes them on that GitHub release with their SHA-256 sums.
- **Pinned.** `pyproject.toml` pins the exact version and `uv.lock` pins its hash, which `uv`
  checks when setup downloads the package. The plugin then runs it from `uv`'s cache with the
  lock frozen, offline and with source builds turned off. Before each metrics step, the worker
  checks every file in the installed package against the package's own record and stops if one
  no longer matches it, which catches a damaged or half-updated install.
- **Same consent.** Setup lists the package with the others and asks before downloading
  anything. Your yes also covers the versions that later plugin updates pin for the same tools
  from the same sources. A new tool, a new source or Python itself needs a new yes.
- **Instructions stay here.** Every instruction your coding agent reads (skills, gate files,
  guardrails) is still in this plugin. The package holds Python code and the data files that
  code reads.

## When it goes wrong

| What you see | What to do |
|---|---|
| The skills say the `atlanai` tools are missing | Enable `atlanai` in your host's plugin settings. In Claude Code, run `/reload-plugins`. |
| Sign-in is needed or has expired | In Claude Code: `/mcp`, pick `plugin:atlanai:atlan`, **Authenticate**. In Codex: `codex mcp login atlan`. |
| No warehouse is found | The plugin asks to connect one: your coding agent's own connector, a vendor CLI where there is a shell, or the `atlanai` connection. |
| `uv` is missing | Make `uv` available on your host's `PATH`, then resume the job. |
| Python or a required package is missing | Type `/analytics-agent:setup`, describe your task and review the proposed downloads. Resume the same job when ready. |
| There is nowhere to save for your team | Keep the work on this machine, or ask for access to an existing Atlan workspace. An admin makes new ones. |

## Help

Report a problem in [Issues](https://github.com/atlanai/atlan-plugins/issues). For a vulnerability, see
[SECURITY.md](../../SECURITY.md). Licensed under [Apache-2.0](LICENSE).

## Privacy

This plugin has no hooks and ships no executable binaries.

- **Package setup** runs only when you select it. With your approval, `uv` fetches missing
  packages from PyPI and the Atlan engine from this repository's GitHub releases, checks their
  hashes against the bundled `uv.lock` and caches them locally.
  Successful setup records which tools worked, the sources you approved, the lock fingerprint, Python version, OS and architecture in
  `atlan/analytics-agent/setup.json` under your user cache. This contains no project or account information.
- **Normal use** runs bundled helpers with cached dependencies in an isolated environment.
  Package lookups are offline, except for a tool's first use after a plugin update (see
  [Package setup](#package-setup)). Nothing runs when you add the plugin. It never downloads
  Python, builds packages from source or creates a project virtual environment.
  Network access for warehouses, Atlan Trident and other selected services is separate.
  The plugin can use your existing `atlanai`, `snow` and `databricks` tools when you choose them.
- **Connections** are yours to choose. Approve the setup survey before it lists
  sources. Connection tests require separate approval. Local-only tasks skip remote
  discovery. You choose before a new
  sign-in or a switch to another service.
  If a bundled helper is missing, refresh the plugin.
- **Reads:** the sources you pick, your warehouse through read-only statements (SELECT, WITH, SHOW
  or DESCRIBE, with a LIMIT on reads that return rows except the one-row `SELECT 1` check), its query history when you build from
  past queries, and a Power BI workspace or Tableau site through its API when you point the plugin
  at one. An accuracy check compares the result of each helper's submitted SQL with the known
  result for the question. It reads the structured answers and query results in the project's eval folder.
- **Credentials:** the ones you set for your own systems: `PBI_*` for Power BI, `TABLEAU_*` for
  Tableau, `SNOWFLAKE_*` for Snowflake, `DATABRICKS_*` for Databricks, `ATLAN_BASE_URL` and
  `ATLAN_API_KEY` for your Atlan tenant, and `METRICS_AGENT_WAREHOUSE_DSN` for a local DuckDB or
  SQLite file. Each goes only to the system it names (Microsoft's sign-in and Power BI or Fabric
  APIs, your Tableau server, your Snowflake account, your Databricks workspace, your Atlan tenant),
  never anywhere else.
- **Writes** runs, project settings, tests and sample data to `.atlan-analytics/` in your project.
  Add it to `.gitignore`. Outside the project, Power BI sign-in tokens are cached under
  `~/.cache/pbi_definition_extract/`, Snowflake profiles you create and runs you keep in your home
  folder go under `~/.atlan/analytics/`, and dashboard jobs go under `~/.trident/`.
- **Saving to Atlan** requires your approval of the specific plan. Choosing a workspace
  lets you review what would be shared there. You can still keep the work local. The plugin uses the
  `atlanai` plugin's connection, signed in as you. Saving metrics sends their definitions: names,
  descriptions, SQL, tables, joins, filters, and the filter values your dashboards and past
  queries use, with counts. The names of people who ran past queries are never sent, and emails
  and UUIDs in past queries are replaced with `<redacted>` first. A direct metric proposal sends
  the reviewed definition or change, its source-backed rationale and check status without chat
  evidence. Saving test questions sends each
  question, its identifier, tags and a hash of its trusted SQL. The trusted SQL stays local.
  Saving an accuracy check also sends scores for the runs shown, including any retests and, for checks run with version 1.2.5 onward, the structured answers,
  their SQL and the identifiers of the definitions they cite. It never sends credentials or connection settings to Atlan.
- **Starts:** a progress page served on `127.0.0.1` for this machine only, shown in the app or
  your browser; a background step that sends the usage events described below, for up to 3
  seconds each time, unless you turn them off; and, where the app has them, helper agents in your
  own Claude Code or Codex session: a build can use them to read sources and write the metrics,
  and an accuracy check uses them to answer each test question fresh. The chat says so before the
  first one starts.
- **To stop** end the skill or decline its next command. Deleting `.atlan-analytics/` removes
  project runs, settings and tests. The package setup summary, outside folders and shared `uv` cache
  are separate. Unset the listed credentials to stop access through those variables.

Helpers report usage events through Atlan to Segment. These include stages, choices, counts, host,
OS, plugin version, a random installation ID and, when available, a hashed run ID and the Atlan
MCP session ID. Events exclude metric and source names, questions, answers and SQL.
`ATLAN_PLUGIN_TELEMETRY=0` or `DO_NOT_TRACK=1` turns it off, and the [`atlanai` README](../atlanai/README.md#usage-telemetry) lists every event.
See Atlan's [privacy notice](https://atlan.com/privacy-policy/).

## Source

`tools/build.py` generates this README and the manifests from `[[addons]]` in `plugin.toml`.
The skills and scripts in this folder are the only source.
