# Find the warehouse query tool

Every `analytics-*` skill reads the warehouse through one read-only SQL tool. This skill
finds that tool, proves it works and records it in state. Later runs reuse the record and only
re-check it.

Connecting is always the person's own sign-in. Never ask for, print or store a warehouse
password, key or token. The statements for each warehouse are in
[warehouses](warehouses.md); read only the section for the warehouse in question.

## 0. Reuse what state holds

For a selected local project setup run, inspect its `run.json` through `project.py status`.
If it holds `execution.kind: sqlite` or `duckdb`, use [project setup](../../analytics-build/references/project.md#2-bind-data-once) and its
recorded interpreter. The local executor is a connection and takes precedence over warehouse
discovery. Rebind if its schema changed; never silently select another database or server.

If `state.json` has `warehouse.tool`, run that warehouse's check statement once. If it works,
say "<Kind> is connected through <route>.", where the route is Atlan (`via` `atlan`), the
connector's own display name (`host`, such as "your Sales connector") or the <kind> CLI (`cli`),
and return. If it fails, continue at step 1.

A setup run does not require DuckDB. `PROJECT answer` reads this same warehouse record and
returns a validated plan with `execute_in_host`. Use its SQL and separate native bindings
with the recorded read-only tool; report results only after that call succeeds. A report
export's original connector does not override the data source the person selected.

## 1. Look through Atlan first

The Atlan MCP server fronts the MCP servers the organization registered, so a Snowflake or
Databricks server an admin added is reachable through the same connection, signed in as the
person.

1. Search for a SQL tool. In search mode, call `mcp__search_tools` with the query "run a
   read-only SQL query on the data warehouse (Snowflake, Databricks)". In full mode, read the
   listed tools.
2. A candidate runs one SQL statement and returns rows. Recognise the warehouse from the tool's
   `_meta`:
   - `com.atlan/server-domain` `snowflakecomputing.com` is Snowflake;
   - `databricks.com` or `azuredatabricks.net` is Databricks;
   - otherwise use the server and tool names, and ask the person when it is still unclear.
3. Prefer a server whose `com.atlan/server-source` is `atlan_catalog` (installed from Atlan's
   catalog) over `custom`. When several warehouses match, ask "Which warehouse should I read from?" with one option
   per warehouse found.
4. Skip tools that create, write or call procedures. Record only the query tool.
5. A matching server listed under `connect` is registered but not signed in for this person.
   Connect it with `mcp__connect_server`, which returns a sign-in link, and say "<server> is
   added in Atlan Trident, but you haven't signed in to it yet. Sign in with this link, then tell me
   when you're done: <link>" Then search again. A call that comes back with a sign-in link means the same thing:
   show the link that way and wait.

If a tool is found, go to step 5.

## 2. The harness's own connectors

Look for a SQL tool connected to this harness directly: in Claude Code, ToolSearch
`snowflake sql query` and `databricks sql`; elsewhere, the listed MCP tools. The candidate
rules in step 1 apply. If only sign-in or connect tools come back, the connector is not signed
in: say "<connector> is connected here, but not signed in. Sign in, then tell me." Then search
again.

If a tool is found, go to step 5.

## 3. A vendor CLI, where there is a shell

Only when this harness runs shell commands (Claude Code, Codex, Cursor's agent, VS Code agent
mode) and the CLI is already installed and configured: a connection or profile in
`READY connections --names --kind <snowflake|databricks>` (`READY` as [the survey](survey.md)
defines it), which reads the CLI's own listing and keeps the names only: record and run its
`name`. It skips a CLI that is not installed rather than failing, so never probe with
`which a b c`: that exits non-zero when any one is missing, and the host shows a failed command.
Never install a CLI, and never open its config files: they can
hold secrets. When there are several connections or profiles, ask "Which <snow / databricks> CLI connection
should I use?"

Run the check statement through it ([through a CLI](#through-a-cli))
and ask about the role it ran as: "The CLI connects as role <role>. Is that role read-only?
I'll use the CLI only if you confirm it is." A CLI does not enforce read-only access, so the
connection must use a read-only role: if they can't confirm it, don't use the CLI. The read-only rules apply to every statement you send.

If it works, go to step 5 with `via` `cli`.

## 4. Ask for it to be added

No tool in steps 1–3 means the organization has not added one for this person.
Snowflake, Databricks and ClickHouse are in the Atlan Store's MCP catalog. An Atlan admin
installs the listing in the Store with the warehouse's host (for Snowflake, also the database,
schema and MCP server name), then each person connects their own account. You can't install it
from here.

Ask "How should I reach your warehouse?" under the line
`<slug> · warehouse · deciding how to reach the warehouse`, with these options:
- **Ask an Atlan admin to add <warehouse> (Recommended)**: They add it from the Atlan Store
  once. Then each person signs in with their own account. On this choice, say "I'll wait. Once
  <warehouse> is added in Atlan Trident, sign in to it and tell me."
- **Add it to this app yourself**: I'll give you the steps. Ask me again once it's connected. On
  this choice, give the steps for this harness from
  [adding a server here](#adding-a-warehouse-server-to-this-tool), then name the missing connection.

In metrics mode, add **No warehouse**: Build from a model file (dbt, LookML), a dashboard file
or an export instead. Return without a tool when it is chosen.

## 5. Check and record

1. Run the warehouse's check statement once. The read-only rules apply.
2. Record it in the run, as soon as the run's folder is known and before any test: with the
   `analytics-build` helper, `PROJECT --run-dir <run-dir> warehouse --kind <kind> --via <via>
   --tool <tool>`, adding `--server` and `--runner` through Atlan, `--profile` through a CLI,
   `--dialect` for another warehouse and `--bulk-via` (section 6). It writes the run's
   `state.json` record below, which the tests, answers, side page and ready block read; never
   write it by hand. Outside a setup run (metrics mode with no `PROJECT`), write the same record:

   ```json
   "warehouse": {
     "kind": "snowflake | databricks | other",
     "dialect": "snowflake | databricks | <dialect>",
     "via": "atlan | host | cli",
     "tool": "<the exact tool name, or snow | databricks>",
     "server": "<the Atlan server name, when via is atlan>",
     "runner": "<the runner its run_with names, when via is atlan>",
     "profile": "<the CLI connection or profile name, when via is cli>",
     "bulk": {"via": "cli | tool | file", "profile": "<when via is cli>"}
   }
   ```

   Through Atlan in search mode, `tool` is the name you pass to a runner; record the runner its
   `run_with` names as `runner` beside it (`mcp__call_read_tool` for a read-only query tool). Through a
   harness connector it is the full name the harness lists, with its prefix.
3. Say "<Kind> is connected through <route>.", with the route named as in step 0.

## 6. Bulk reads

The query-history pull can return 5,000 rows of SQL text, which should not pass through this
conversation when it can be avoided. Record `warehouse.bulk`, in this order:
1. **`cli`**, when step 3's conditions hold (a shell, an installed and configured CLI, a
   read-only role), even if small reads go through MCP: the CLI writes the rows straight to a
   file ([through a CLI](#through-a-cli)).
2. **`tool`**: the query tool above, paged 5,000 rows at a time. Where the host saves a large
   tool result to a file and names its path, `CONTEXT querylog` reads that file, so the rows are
   never copied out by hand.
3. **`file`**: an export someone with access makes.

The CLI is never required: with no shell, `tool` or `file` covers every harness.

From here on, the skills call it "the warehouse query tool recorded in state". Write SQL in the
recorded dialect, using the statements in [warehouses](warehouses.md).

End with the useful result or one recovery action in natural language.

## Through a CLI

Only where step 3 allowed it, with the connection or
profile recorded in `warehouse.profile`. Send the same read-only statements as `warehouses.md`.

- **Snowflake:** `snow sql -c <connection> --format json -q "<statement>"`. The check is
  `select current_role(), current_warehouse()`.
- **Databricks:** the Statement Execution API through the CLI:
  `databricks api post /api/2.0/sql/statements -p <profile> --json '{"warehouse_id": "<id>",
  "statement": "<statement>", "wait_timeout": "50s", "format": "JSON_ARRAY", "disposition":
  "INLINE"}'`. List warehouse ids with `databricks warehouses list -p <profile>`. Poll a
  `PENDING` statement with `databricks api get /api/2.0/sql/statements/<statement_id>`.

For the history pull, redirect the output to `<context-dir>/querylog.raw.json`, then run
`CONTEXT querylog <context-dir>/querylog.raw.json <context-dir>/querylog.jsonl`. It prints counts,
never the rows.

## Adding a warehouse server to this tool

Recommend the Atlan route first: "The simplest way: an Atlan admin adds <warehouse> from the
Atlan Store once. Then everyone reaches it through Atlan, signed in as themselves." When the person wants it in this tool
only, give the steps for the harness you are running in:

- **Claude Code:** `claude mcp add --transport http <name> <url>`, then `/mcp` to sign in.
- **Claude desktop or claude.ai:** In Settings, open Connectors and add a custom connector with
  this URL: `<url>`.
- **Codex:** `codex mcp add <name> --url <url>`, or a `[mcp_servers.<name>]` table with `url` in
  `~/.codex/config.toml`, then `codex mcp login <name>`.
- **Cursor:** add `"<name>": {"url": "<url>"}` under `mcpServers` in `.cursor/mcp.json`.

Your warehouse admin also has to allow this app to sign in. Never put a password or token in
these files.
