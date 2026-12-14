# Find the warehouse query tool

Use this procedure only for a requested connection check or an agreed warehouse read.
Listing connections uses [visible names only](discovery.md). A local source or demo
requires no remote check. Before a call, name the selected connection, what will be read
and why. A product name alone does not select among multiple routes or accounts. If the
choice or read scope is missing, ask the person or return it to the calling flow.
Do not test candidates to narrow a choice. A failed check stops that route. Ask before
changing routes, widening scope or starting sign-in.

Connecting is always the person's own sign-in. Never ask for, print or store a warehouse
password, key or token. The statements for each warehouse are in
[warehouses](warehouses.md); read only the section for the warehouse in question.

## 0. Reuse what state holds

For a selected local project setup run, inspect its `run.json` through `project.py status`.
If it holds `execution.kind: sqlite` or `duckdb`, use [project setup](../../analytics-build/references/project.md#2-bind-data-once) and its
recorded interpreter. The local executor is a connection and takes precedence over warehouse
discovery. Rebind if its schema changed; never silently select another database or server.

A saved `state.json` warehouse is a hint for this run, never permission to connect. Reuse it
only for the selected warehouse and approved task. If already checked during this task,
skip the check. Otherwise go to step 5. For a new connection use just the chosen route
in steps 1, 2 or 3. If no route is available, use step 4.

A setup run does not require DuckDB. `PROJECT answer` reads this same warehouse record and
returns a validated plan with `execute_in_host`. Use its SQL and separate native bindings
with the recorded read-only tool; report results only after that call succeeds. A report
export's original connector does not override the data source the person selected.

## 1. Through Atlan

Only if the person chose Atlan to reach this warehouse, use `mcp__search_tools` in search
mode with "read-only SQL query on <chosen product>". Send no subject, schema, table or
query text for tool discovery. In full mode use the listed tools. Select only the matching
server and a tool that runs a single read-only statement and returns rows. Never use
write, create or procedure tools. If several match, offer their display names and wait
for a choice. This routing does not authorize searching Atlan for metrics.

If the selected server needs sign-in, ask "Start sign-in for <server> through Atlan?"
Only after approval call `mcp__connect_server` for that server. Show its provider sign-in
link and wait for confirmation. Retry the same lookup once. Stop if refused or cancelled.
With the selected query tool, go to step 5.

## 2. The host's connector

Only for the selected connector, find its read-only SQL tool in the host's list or use
ToolSearch for that connector and SQL. Apply step 1's selection rules. If needed, ask the
person to sign in through that connector and wait. Then go to step 5.

## 3. A vendor CLI, where there is a shell

Use only an explicitly selected CLI and profile. Ask for a missing profile by name and
confirmation that it uses a read-only role before running any command. If the person
cannot confirm, stop. Never enumerate profiles, open config files, install a CLI or look
outside PATH. Check availability only for the chosen CLI with `command -v snow` or
`command -v databricks`. Go to step 5 with `via` `cli` and use the named profile for
[CLI reads](warehouses/cli.md). A CLI does not enforce read-only access.

## 4. Ask for it to be added

An unavailable route does not establish which other connections exist.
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
  [adding a server here](warehouses/add-server.md), then name the missing connection.

In metrics mode, add **No warehouse**: Build from a model file (dbt, LookML), a dashboard file
or an export instead. Return without a tool when it is chosen.

## 5. Check and record

1. Run the selected warehouse's read-only check statement once. On failure, report the
   result and stop. Never record an unverified connection.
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
3. Say "<Kind> is connected through <route>.", using Atlan, the connector name or the CLI as the route.

## 6. Bulk reads

Do not test or pull warehouse history unless the person chose to include it. Keep bulk
reads on the same route. Record `warehouse.bulk` as `cli` for the approved CLI profile,
or `tool` for a read-only query tool, paging at most 5,000 rows at a time. Use `file` for
a supplied export. Never switch to a CLI for convenience. Where the host saves a large
tool result and gives its path, `CONTEXT querylog` can read that file directly.

From here on, the skills call it "the warehouse query tool recorded in state". Write SQL in the
recorded dialect, using the statements in [warehouses](warehouses.md).

End with the useful result or one recovery action in natural language.
