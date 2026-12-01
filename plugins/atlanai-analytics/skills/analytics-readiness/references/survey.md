# Survey a source and check it can be built from

The survey flow and the steps of this skill. It reads, it never writes to Atlan, and it authors no
metric or SQL. A person can call it directly; `analytics-demo`, `analytics-build`,
`metrics-generation` and `analytics-ask` call its steps. The steps and their procedures are in the
[step table](../SKILL.md#steps).

Read [shared conventions](../../analytics-build/references/conventions.md) first: privacy,
read-only SQL and status reporting apply. `PROJECT` means
`python3 "<build-dir>/scripts/project.py" --run-dir "<run-dir>"`, where `<build-dir>` is the
`analytics-build` skill's directory beside this skill's (`${CLAUDE_PLUGIN_ROOT}/skills/analytics-build`
in Claude Code). Pass separate argv entries; zsh does not split a scalar holding a command.

`READY` means `python3 "<skill-dir>/scripts/readiness.py" --workspace "<working-directory>"`, where
`<skill-dir>` is this skill's folder. It is the script the readiness check runs, so these checks
exist once. Only the steps that name a command run it: `connections` and `connect` run
`READY connections`, and `discover`, `access` and `buildable` run `READY dashboard` on a dashboard
file. Each prints one line of JSON and writes nothing. A survey a person asked for checks no
warehouse connection: whether the numbers run is a separate step, and the reply says so. Only the
steps pass `--names`, which adds a connection's real name beside its label: the run records that
name and the CLI runs with it.

## Contents

- Who is calling
- Steps run from here
- What comes back

## Who is calling

- **A flow called it** (demo, build or ask named the operation and the run): ask the person
  nothing. Use the inputs given, write the result into the caller's run, and return. The
  caller decides what the person sees.
- **A person called it**: ask only for a missing source, once: "Which warehouse, folder or
  dashboard should I look at?" Show the result as below and
  stop: no generation, destination question or publication pitch. If they then want metrics,
  hand to `analytics-build` with the survey already done.

## Steps run from here

`connections`, `discover` and `access` look and report; none asks the person anything, changes
anything, signs in to anything or installs anything. The caller owns every question.

### `connections`: what is already configured

Return the warehouse connections this machine has, without reading any data:

1. A warehouse record a saved run or this conversation already holds.
2. SQL tools behind Atlan, then the host's own connectors, as [warehouse discovery](connect.md)
   steps 1 and 2 find them.
3. Where there is a shell, the Snowflake and Databricks CLI connections:
   `READY connections --check --names --kind snowflake --kind databricks` (`READY` as above). It
   reads each CLI's own listing, keeps the names and drops the account, user and host beside
   them, and runs one sign-in check per connection that starts no compute.

For each, return the product, how it is reached, and whether its check statement answered,
as one line: "<Product> · through <Atlan / this app / the CLI> · answered" (or "didn't answer").
A connector that only offers sign-in is returned as "needs sign-in", and so is a CLI connection
whose `answer` is `needs sign-in`. Run at most one check statement per connection. Never open a
credential or connection config file.

### `discover`: suggest the tables

Discovery follows the method of a schema-first data interview: find the schemas in use, find
the tables that matter, read their columns, and work out entities, identifiers, the numbers
people ask for and what must always be filtered out. Where that method would ask an analyst,
discovery reads the answer from the warehouse and states it; it leaves a question for the
caller only where the warehouse cannot settle it.

Inputs from the caller: the chosen connection, the domain (or "let discovery decide"), and
any BI source. Statements are in [warehouses](warehouses.md), the section for this warehouse.
Every statement is read-only with a limit.

#### 1. Inventory what else there is, then read any BI source

Alongside the warehouse, note what already exists, without asking:

- BI files in the working folder (`PROJECT discover`), by name and tool. Demo files never.
- Metrics already released in Atlan Trident for the subjects found, when the Atlan connection
  answers: one `extension__metric__search_metrics` call with the subjects' words. A failed
  or signed-out read is skipped silently; discovery does not need Atlan.

Each is attached to the use case it belongs to in step 5, so the person sees that a
dashboard or existing metrics come with it. Existing metrics are reused, never rebuilt.

**With a BI source, read it first.**

`PROJECT survey` on the file, or the host's tools for a link. The tables it reads are the
first suggestions, and its measures are the numbers people ask for. Check that those tables
exist in the chosen warehouse with one metadata statement. A report whose data is packed
inside the file (`inside_file` true from `READY dashboard "<absolute-path>"`) adds nothing to
build from: say "This dashboard's data is inside the file, so it adds no tables to build from."
and continue from the warehouse.

#### 2. Find the schemas in use

List the databases and schemas the connection can see (one statement). Keep those a person
works in: skip system, information and scratch schemas, and anything plainly a demo or test
area. With more than three left, keep the three most used in step 3.

#### 3. Find the tables that matter

Two things, sent together: how much each table is used, and a search by name. The
statements are in [warehouses](warehouses.md) under **Table usage** and **Table search**.

**Usage: take the first rung that answers, and say which it was.**

| Rung | Snowflake | Databricks | Covers |
| --- | --- | --- | --- |
| 1. Account-wide access | `ACCOUNT_USAGE.ACCESS_HISTORY` | `system.access.table_lineage` | Every table read by anyone, 7 days to start |
| 2. Account-wide queries | `ACCOUNT_USAGE.QUERY_HISTORY`, table names read from the query text | `system.query.history`, the same | Everyone's queries, 7 days to start |
| 3. The person's own queries | `INFORMATION_SCHEMA.QUERY_HISTORY_BY_USER`, table names read from the query text | Their own rows in `system.query.history`, or the Query History API | Only what this person ran, 7 days on Snowflake |
| 4. None readable | Row count and last change from table metadata | The same | Size and freshness, not use |

Move down a rung only when the one above is refused or returns no rows, and never ask for a
grant to stay on a higher one. One statement per rung tried, each with a limit of 50 tables. Do not
run a rung to "confirm" another, and do not count or size history first.

**Keep every usage statement small enough to finish.** A warehouse tool gives up after a
minute or two, and a timed-out statement returns nothing.

- Use the statements in [warehouses](warehouses.md) as written. They pull table names out
  of the query text. Never join query text against a list of tables, and never bring an
  account-wide table list into a usage statement: that multiplies every query by every
  table and does not finish.
- Start with 7 days and the 500 most run query patterns. Widen to 30 days only when fewer
  than ten tables come back.
- When a statement times out, halve the window and send it once more. Do not resend it
  unchanged, and after a second timeout move down a rung.

Say the rung in the suggestion, in plain words, because it changes what "most used" means:
"across your account, last 7 days", "from your own past queries, last 7 days", or "by size and
last change, since I couldn't read how often tables are used". Missing usage is never shown as zero.

**Search: always, whatever the rung.** One statement over table names and comments, in the
databases the usage statement's tables came from (or the connection's own, with no usage):

- a named domain searches its words and their plain synonyms (for sales pipeline:
  opportunity, deal, stage, account);
- "let discovery decide" searches the subject words of the most used tables, so their
  rarely queried siblings are found too;
- a BI source adds the names of the tables it reads.

A table found by search and never queried is still a candidate: usage ranks, it does not
exclude.

**Rank what both returned:**

1. Tables a shared BI source reads, then the tables those are built from when the warehouse
   shows it. Start from what reports consume and work upstream.
2. Modelled tables before raw ones: a view, a mart, a fact or a dimension before the staging
   or raw table it was built from, and a current table before a dated copy.
3. Within those, most used by the most people first. A table used heavily by one service
   account ranks below one used by many people.
4. For a named domain, a match on the table's name before a match on a comment or a column.

**Group the ranked tables into two to four use cases.** A use case is something a person
could ask about, with the two to five tables that answer it:

- "Let discovery decide": one use case per subject the warehouse is used for, most used by
  the most people first.
- A named domain: the distinct things its tables can answer (for sales: pipeline and win
  rate, rep activity, account coverage).

Never return a single use case when the warehouse shows more than one: the person chooses,
discovery does not choose for them. A table may serve two use cases. Usage is context, not
proof a table is right.

#### 4. Read the columns of the top tables

One statement for the columns of the use cases' tables, at most twelve. From them, work out and record:

| What | How to tell | If it cannot be told |
| --- | --- | --- |
| Entities | Tables that hold one row per thing: an account, a user, an order | Take the one more queried, and return the other as its alternative; the caller states the choice |
| Identifiers and joins | Key columns shared between tables | Leave the join out and say so |
| Numbers people ask for | The report's measures; otherwise the aggregates that recur in query history | Suggest none; generation mines them |
| What to leave out | Flag and status columns such as `IS_TEST`, `IS_INTERNAL`, `IS_DELETED`, a `status` with a deleted value | Apply none and say none was found |
| Time | The date column each table is filtered on, and whether it is a snapshot table | Say that the time basis is unknown |

Never sample rows to answer these, and never print a value that identifies a person.

#### 5. Return the use cases

- One line of what was found and where the usage came from: "On Snowflake, most used across
  your account in the last 7 days."
- Two to four use cases, most used first. For each: a name of two to four words, one line of
  at most twelve words on what it answers, and its two to five tables by name.
- Kept in the run, not returned for display: per table, how much it is used, what it holds,
  how it links and what will be left out. The caller shows these only when asked.
- Anything the warehouse could not settle, as the choice made and its alternative, never a
  question: the caller states it in the build's start line.

Bounds: one statement each for schemas, search and columns, and one per usage rung tried; at
most four use cases and twelve tables in all. Stop earlier when the suggestion is clear. Query history itself is pulled later, by
generation, scoped to the confirmed tables.

When no table fits, `buildable` is `none`: say "No tables matched <words>. Next: try the demo,
which shows how this works on made-up data." (the demo is `analytics-demo`).

### `access`: can the named sources be read

For the dashboard branch and the known-tables branch: the person named the sources, so
nothing is searched for or suggested. Check only that each can be read, and report.

1. **Each dashboard**: for a file, `READY dashboard "<absolute-path>"` and `PROJECT survey` on
   it; the host's tools for a link. Record whether it opened, whether it needs sign-in, its
   page and measure counts, and the tables it reads. A dashboard whose data is packed inside
   the file (`inside_file` true, the same rule the readiness check uses) reads no warehouse
   table: say "This dashboard's data is inside the file, with no warehouse table behind it."
2. **Each table**, named by the person or read by a dashboard: one metadata statement for
   all of them on the chosen warehouse. Record which exist and can be read, and which
   cannot.
3. **Return** what can be read, with counts ("I can read all of it: the dashboard's 8 pages and
   34 measures, and the 12 tables they use."), and exactly what cannot, by name, with the reason: needs sign-in,
   not found, no permission. Never a credential, a role secret or a connection string.

Never widen the set: a table the person did not name and the dashboard does not read is not
added. Never sample rows. The caller decides what to ask when something failed.

### `inventory`

A person asking what a folder, file or dashboard holds gets this step. Its procedure is
[inspect and scope](inspect-scope.md) section 1: read it first. The two lines below are its outline.

1. Resolve the run with `PROJECT location --workspace "<working-directory>"`, unless a run
   directory was supplied. The resolver creates nothing.
2. Inspect: `PROJECT survey "<absolute-path>"` for a folder or file, a clone for a repository
   link (never run its setup scripts), and the authorized host tools for a report link.

### `candidates`

Names and questions before metrics. The person commits to names, so a wrong focus costs one question and not a generation run.

1. Take names from the inventory only: declared measures in models and dashboards, and
   measures that recur in query history. Never invent a name the sources do not show.
2. Rank by relevance to the focus or problem the caller passed. With none, rank by how many
   sources show the measure.
3. Return at most ten, each with its name, one line of plain meaning, and where it came from
   ("From the tile <tile>", "From the model measure <measure>" or "Found in <N> past queries",
   with "1 past query" for one). When the caller source is a report, cover every page: group
   them by page with a count per page ("<page>: <N> metrics", with "1 metric" for one), the
   focus's page first, and do not cut the report to ten.
4. Add two or three questions the names would answer, phrased as things to learn and worded
   from the sources. No period, cause or number the sources do not hold.
5. Label every one "Found in your sources. No SQL written or tested yet." Do not preview
   SQL, run the engine or install its runtime for this operation.

### `buildable`

One of three answers.


| Answer | Means | What the person sees |
| --- | --- | --- |
| `ready` | Sources are readable and, for answers, released context or an executor exists | "Ready" |
| `partial` | Some coverage is held: a missing export, an untested executor, a sign-in not yet done | "Partly ready: <what's missing>. Next: <the one step that unblocks it>." |
| `none` | No readable source and no published context | "Not ready: I can't read any of these sources, and Atlan has no metrics for them. Next: try the demo, which shows how this works on made-up data." (`analytics-demo`) |

Return the value (`ready`, `partial` or `none`) to a caller. Show the person only its wording.

Check only what the caller's goal needs: source access from the inventory; data execution
through `connect` only when live numbers are needed; Atlan access only for saving or
answering, with a failed read following
[connection recovery](../../analytics-build/references/auth-recovery.md).

**Buildable is settled before any question.** A report can be
built from only when the tables it reads exist somewhere a rule can run: a reachable
warehouse, or a bound local database. A report whose data is packed inside the file (an
extract or an embedded sheet, `inside_file` from `READY dashboard`) with no table behind it is
`none` for building: say "This
dashboard's data is inside the file, so I can't build from it. Name the warehouse table
that holds the same data." A caller never
asks a use-case question about a source that cannot be built.

## What comes back

The saved run holds the survey; `PROJECT journey status` and `PROJECT checklist` read it.
Return to the caller, or show the person:

- the source types found and their subject, in two or three sentences, and how they
  complement each other;
- two or three analyses the sources could support, phrased as things to learn;
- for `connections`, the list; for `discover`, one line of what was found, then two to
  four use cases, each with one line of what it answers and the tables that power it;
- for `candidates`, the ranked names and questions; for `buildable`, the value to a caller and its
  wording to the person.

Counts alone do not show understanding. Use the inspector's actual count and noun: 110 past
queries are not 110 metrics. Keep file names and diagnostics in details. Distinguish inputs as sample
data, ready to use, needs your review, held back or only partly read. Never invent tables, measures, user
behaviour or findings.

Before sending: the first sentence is the result; one next step, not a menu; no apology, no
closing offer; commas and full stops, no em dashes or exclamation marks.
