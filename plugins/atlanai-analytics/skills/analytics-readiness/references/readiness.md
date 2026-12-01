# Readiness check

Find out whether this person is ready to build an agent with Atlan Analytics on one use case of
theirs: a coding agent, Atlan Trident, one way to run SQL on their warehouse as themselves, and a
BI dashboard to start from. It ends with a report at `.atlan-analytics/readiness/report.md`: a
verdict, and each step that would speed the build up, with who takes it and the command. About ten
minutes. It needs only this skill's folder: no other skill, no setup and no build helper.

`READY` means `python3 "<skill-dir>/scripts/readiness.py" --workspace "<working-directory>"`, where
`<skill-dir>` is this skill's folder (`${CLAUDE_PLUGIN_ROOT}/skills/analytics-readiness` in Claude
Code). Any Python 3 runs it (`py -3` on Windows). Pass separate argv entries; each command prints
one line of JSON. Never open its state file.

Atlan calls in search mode (the default) go through the runner for what they do,
`mcp__call_read_tool` for a read, with `session_id` and a first-person `rationale` beside `name`
and `arguments`; the first call opens the session by sending `objective`. In full mode, open it
with `mcp__initialise` and call the tool directly. Replies lead with the result, in four sentences
or fewer and under 80 words (a table or a list the person asked for aside). Check each: no
greeting, apology or closing offer; counts rather than lists; one next step, not a menu; nothing
about how tools work or which files you read.

## Rules

- **Read-only, and nothing installed or changed.** You run the script, one Atlan read and one check
  per warehouse route, each check after a yes. Installing a CLI, signing in on its own, adding a
  connection or a grant is the person's or their admin's to do: the report gives its exact command,
  and you never run it here, even when asked mid-check.
- **Names only.** Never open a CLI's or an agent's configuration file, `.env`, a key or a token
  file. The script lists names and replaces those that look like account identifiers with labels
  (`snowflake connection 2`). Use the labels in the chat and in every `record`, and never write a
  name that reads as an account, workspace or organization id, even one the script kept.
- **A browser sign-in happens inside its check.** Say a tab may open in the question, and run the
  check with a long timeout (300 seconds, or your tool's maximum). In Codex's sandbox, ask to run
  that one command outside the sandbox; when that is refused, the script records it.
- **Collect everything.** A failed check is a finding: record it and go on.
- **Every yes is a choice, one at a time.** Claude Code: `AskUserQuestion`, the recommended option
  first. Codex: `request_user_input` where the mode allows it, otherwise the command approval
  prompt. Cursor, Cortex Code and others: one line ending in numbered options. Only the use case is
  an open question.
- **Nobody there** (a scripted run): ask nothing, treat every yes as no, record answers as
  `unanswered`, and still write the report.
- **No shell** (a chat app): skip the script, run the Atlan and warehouse checks through tools, and
  show the report's sections in the chat.

Show this checklist in the host's task list, or in the first reply, and tick it as you go, with one
status line per step (`<n>/6 <step> · <result>`): use case; 1 coding agent; 2 Atlan Trident;
3 warehouse; 4 BI and starting dashboard; 5 who you are; 6 report.

## Use case

In two sentences: the build starts from one question their team asks of its data again and again,
and every check after this is so they can start on it. Then ask: "What would you like an agent to
answer? A sentence or two: the question your team keeps asking, who asks it, and where the answer
lives today." "Not sure yet" is fine. `READY record use-case --status answered --set text="<their
words>"`.

## 1. Coding agent

`READY probe --fresh` returns: the coding agents installed and their versions; each agent's MCP
servers, warehouse, BI and Atlan ones by name and the rest as a count; the warehouse CLIs with
their connection or profile labels; BI apps; dashboard files in this folder, each opened read-only
(pages, measures, the warehouse it reads, or data inside the file); dashboard file counts in
Desktop, Documents and Downloads; the OS and the Python Atlan Analytics will use; and where the
person's name and email can come from. Record the agent you run in, which you know without
guessing: `READY record harness --status verified --set name="<agent>" --set version="<version>"`,
adding `--set task_list=no` in Claude Code when you have no task list tool.

## 2. Atlan Trident

One `registry__list_workspaces` read through `mcp__call_read_tool`, which opens the session. Record
`READY record atlan --status verified --set workspaces=<count>`; a refused or signed-out read is
`failed --set error="<first line>"`, and no Atlan tools in this agent is `none`. Carry on either
way.

## 3. Warehouse

Follow [warehouse routes and checks](#warehouse-routes-and-checks) below: your own tools first (behind Atlan, or
connected here), then the CLIs, in its order. Ask once per route: "Run the check for `<route>`? It
reads who you are signed in as and whether your team's past queries can be read. If its sign-in
has expired, a browser tab will open." Options: "Run it (Recommended)", "Skip". That one yes covers
both statements; a CLI check runs and records both, and through a tool you run the past-queries
statement from the same file and record it. With
no route at all, ask "Which warehouse does your team use?" (Snowflake, Databricks, BigQuery,
Redshift; Other) and record `READY record warehouse --status none --set kind=<kind>`: the report
then says how to connect it.

## 4. BI and starting dashboard

Ask, one at a time:

1. "Which BI tool does your team use?" Options: Tableau, Power BI, Looker, Sigma, with any found on
   this machine moved first; add "Other" where the host does not.
2. "Which one dashboard would you start from?"
3. "Do you know which tables in your warehouse hold the data for it, or would answer your use
   case?" Options: "Yes, I can name them", "Roughly", "Not sure". On yes or roughly, take the names
   in chat; on not sure, say "No worries, we'll work with you 1:1 if these are needed."

`READY record bi --status answered --set tool="<tool>" --set dashboard="<name>" --set
tables_known=<yes|roughly|no> --set tables="<names as given>"`. When the dashboard's file is in
this folder, the probe opened it: record `--status verified --set file="<file>" --set pages=<n>`,
with `--set measures=<n>` when known and `--set inside_file=yes` when its data is inside the file.
Never ask for exports, screenshots or uploads.

## 5. Who you are

Take the name and work email from the first source that has them: the user the warehouse check
returned, then the probe's `identity` (git config, the OS account, GitHub). Prefer a company
address over a personal or `noreply` one. Confirm in one line: "I have you as <name>, <email>."
Options: "Correct (Recommended)", "Change it". Ask only for what no source gave. `READY record
participant --status answered --set name="<name>" --set email=<email> --set
source=<warehouse|git|os|github|asked>`.

## 6. Report

`READY report` writes the report and prints the verdict (`ready` or `needs_attention`, said as
"Ready" or "Needs attention"), why, the first suggestion and the prompt that starts the build. Show
the summary table, the verdict and the first suggestion with its command, then the report's path.
It stays on this machine: never send it or its contents anywhere. The person shares the file with
whoever they choose.

Close with `6/6 report · <verdict> · .atlan-analytics/readiness/report.md` and the report's start
prompt as the one next step. A build started in this folder reads these answers and does not ask
them again: say so in one line. A suggestion they want done now (installing the Snowflake CLI,
say) is theirs to run: show its command, and run the readiness check again afterwards.

## Warehouse routes and checks

Step 3 of the readiness check. The goal is one way to run SQL on the team's warehouse as this person. Check the
routes in this order, stop at the first that is verified, and record the others found as
`present`. When the person names their warehouse, go straight to its row; a route for a warehouse
the team does not use is noted, not checked. With several connections or profiles on one route,
ask which; never pick for the person.

| Order | Route | Check |
|---|---|---|
| 1 | A warehouse server in **your own tool list**: names with `snowflake`, `databricks`, `bigquery`, `redshift` or `postgres`, or Atlan's gateway fronting one | [Through a tool](#through-a-tool) |
| 2 | **Snowflake CLI** (`snow`), or Cortex Code (`cortex`), which shares its connections | `READY check snowflake --connection "<label>"` |
| 3 | **Databricks CLI** | `READY check databricks --profile "<label>"` |
| 4 | **BigQuery** (`gcloud`, `bq`) | `READY check bigquery --configuration "<label>"`, adding `--project <id>` when the configuration sets none |
| 5 | **Redshift** (`aws`) | `READY check redshift --profile "<label>" --database <db> --workgroup <name>`, or `--cluster <name>` for a provisioned cluster. Ask for the workgroup or cluster and the database: they are not secrets |
| 6 | **Postgres, ClickHouse, Microsoft Fabric or SQL Server, Trino, DuckDB** | [Other warehouses](#other-warehouses) |

`via` in a record is `atlan` (a tool behind Atlan's gateway), `host` (a tool connected to this
agent directly) or `cli` (rows 2 to 6).

### Through a tool

- **Behind Atlan:** `mcp__search_tools` with the query "run a read-only SQL query on the data
  warehouse". A candidate runs one SQL statement and returns rows; skip tools that create, write or
  call procedures. Its `_meta` `com.atlan/server-domain` names the warehouse:
  `snowflakecomputing.com` is Snowflake, `databricks.com` or `azuredatabricks.net` is Databricks;
  otherwise go by the server's and the tool's names. A matching server listed under `connect` is
  set up but not signed in: `mcp__connect_server` returns its sign-in link. Say "<server> is set up
  in Atlan, but you haven't signed in to it yet. Sign in with this link, then tell me when you're
  done: <link>", and record the route `present` until a check passes.
- **Connected to this agent:** a SQL tool in your own list. In Cortex Code, the session's own
  Snowflake connection is one. A server listed but not callable needs the person to sign in from
  their agent (Claude Code `/mcp`; Codex `codex mcp login <name>`; Cursor Settings, then MCP): record
  it `present`.

Run the warehouse's check statement once:

| Warehouse | Check statement | Administrator when |
|---|---|---|
| Snowflake | `select current_user(), current_role(), current_warehouse()` | The role is ACCOUNTADMIN, SECURITYADMIN, SYSADMIN, ORGADMIN or USERADMIN: recording the role is enough |
| Databricks | `select current_user(), current_catalog(), is_member('admins') as is_admin` | `is_admin` is true: add `--set admin=yes` |
| BigQuery | `select session_user()` | |
| Redshift | `select current_user` | |
| Postgres | `select current_user, current_setting('is_superuser')` | The second column is `on`: add `--set admin=yes` |
| Another | `select current_user`, or that engine's equivalent | |

Then `READY record warehouse --status verified --set kind=<kind> --set via=<atlan|host> --set
server="<server>" --set user=<user> --set role=<role>`. A refusal is `failed` with `--set
error="<first line>"`; the script strips hosts and links from it.

### Past queries

The same yes covers one more statement: whether the team's past queries can be read. Each returns a
count from at most one row, never a statement's text. Try everyone's first, then the person's own,
and stop at the first that answers:

| Warehouse | Everyone's | Their own |
|---|---|---|
| Snowflake | `select count(*) as n from (select 1 from snowflake.account_usage.query_history limit 1)` | `select count(*) as n from (select 1 from table(<database>.information_schema.query_history_by_user(result_limit => 1)))`, with a database they read |
| Databricks | `select count(*) as n from (select 1 from system.query.history limit 1)` | |
| BigQuery | ``select count(*) as n from (select 1 from `<project>`.`region-<region>`.INFORMATION_SCHEMA.JOBS limit 1)`` | The same with `JOBS_BY_USER` |
| Redshift | | `select count(*) from (select 1 from sys_query_history limit 1)` |
| Another | Not checked: record `not_checked` | |

Record `READY record history --status verified --set kind=<kind> --set scope=<everyone|your own>`,
or `--status failed --set kind=<kind> --set error="<first line>"` when neither answers.

### Through a CLI

Rows 2 to 5 run through the script: it runs one read-only statement with the person's own sign-in,
keeps names only, flags an administrator role and records the result itself, then checks past
queries the same way and records that too. A connection that
signs in through the browser opens a tab during its check. A sign-in that has to run on its own
(`databricks auth login`, `gcloud auth login`, `aws sso login`, `az login`) is the person's to run:
the check records the failure and the report gives them the command.

### Other warehouses

Run the one command for the person's warehouse after a yes, with the host, database and user they
give you. Those go into the command only, never into a record or the report. A command that asks
for a password is the person's to run in their own terminal: record the route `present`.

| Warehouse | Check command |
|---|---|
| Postgres, Aurora, Supabase, Neon, AlloyDB | `psql -w "host=<host> port=5432 dbname=<db> user=<user> sslmode=require" -Atc "select current_user, current_setting('is_superuser')"`. The password comes from their `~/.pgpass` or `PGPASSWORD`, never from you; `-w` stops it prompting. `on` in the second column is a superuser |
| ClickHouse | `clickhouse-client --host <host> --secure --user <user> --query "select currentUser()"` |
| Microsoft Fabric, SQL Server | `sqlcmd -S <server> -d <database> --authentication-method ActiveDirectoryAzCli -Q "select suser_sname()"`, after the person's own `az login` |
| Trino, Starburst | `trino --server https://<host> --user <user> --external-authentication --execute "select current_user"`, which opens a browser to sign in |
| DuckDB, MotherDuck | `duckdb <file> "select 1"`; MotherDuck `duckdb md: "select 1"` with `motherduck_token` set in their shell |

Record `READY record warehouse --status <verified|failed|present> --set kind=<postgres|clickhouse|
fabric|trino|duckdb> --set via=cli --set user=<user it returned>`, adding `--set admin=yes` for a
superuser. For anything else, record `--set kind=other` with how the person reaches it today as a
`note`: it is not a blocker.

### For your warehouse admin

When only the person's own past queries, or none, can be read, the report hands them the view in
[one-time setup an admin can run](warehouses/query-history.md#one-time-setup-an-admin-can-run) for
their warehouse admin, who reviews and runs it: you never run it.
