---
name: source-survey
description: "Analytics Agent: see what a warehouse, folder or dashboard holds: connections, key tables, what a source covers, metric names. Use when asked what data exists, which tables to use, or if a source works. Not for building metrics (metrics-generation)."
---

# Survey a source and check it is ready

Read only the selected sources. Never write to Atlan or author metrics. A person can
call this skill directly or another skill can request a specific check.

Read [shared conventions](../analytics-build/references/conventions.md) first: privacy,
read-only SQL and status reporting apply. `PROJECT` means
`python3 "<build-dir>/scripts/project.py" --run-dir "<run-dir>"`, where `<build-dir>` is the
`analytics-build` skill's directory beside this one (`${CLAUDE_PLUGIN_ROOT}/skills/analytics-build`
in Claude Code). Run each command as written, the whole command in the call itself, never kept in a shell variable.

## Access boundaries

Offer a check when useful. Name the source, route, what it reads and why, then wait
unless the person already requested that exact check. A saved run, package choice,
source name or listing alone gives no permission. Local files and demos stay local.
No sign-in, route change, sibling search or optional Atlan lookup without separate approval.
Never open credential files.

**If the person skips or declines a check, end that branch.** No tools for the check.
Answer any question directly and stop, even for readiness. No readiness card, next
step, invitation to reconsider or substitute check. For example, "Setup prepares local
tools. The connection is untested, so I can't confirm access to your tables."

## Who is calling

- **A flow called it**: return missing choices or approvals to the caller. Only use the
  approved inputs. A setup check never starts a run. Return the result to the caller.
- **A person called it**: for `connections` show only visible names. If they ask which
  work, offer to test one through [connection checks](references/connect.md) and wait.
  If they want to find sources in a folder, use `files`. Only use `inventory` to analyze
  the contents they asked to read. For a missing source ask "Which warehouse, folder
  or dashboard should I look at?" Stop after the requested result. If they then want
  metrics, hand to `analytics-build`.

## Operations

| Operation | Does | Procedure |
| --- | --- | --- |
| `setup-survey` | After setup approval, list files and find warehouse connectors without testing them | [Setup survey](references/discovery.md) |
| `connections` | Only on request, lists visible connection names without testing them | [Connections, discovery and access](references/discovery.md) |
| `files` | List source names and sizes in one approved folder without opening files | [Folder discovery](references/discovery.md) |
| `discover` | On a chosen warehouse, for a domain or with none: finds the schemas in use and the tables that matter, reads their columns and returns use cases, each with its tables | [Connections, discovery and access](references/discovery.md) |
| `access` | For sources the person named (a dashboard, a list of tables): whether each opens and can be read, and exactly what cannot | [Connections, discovery and access](references/discovery.md) |
| `inventory` | Reads every supplied source in full (models, dashboards, query history, SQL, local data) and says what they cover and could answer | [Inspect and scope](references/inspect-scope.md), section 1 |
| `plan` | Orders the sources to build from: governed metric catalogues and BI reports or models, then query history, then table definitions | [Inspect and scope](references/inspect-scope.md), section 2 |
| `scope` | Selects pages, measures and query-history tables | [Inspect and scope](references/inspect-scope.md), section 2 |
| `candidates` | Lists candidate metric names and the questions they would answer, ranked by relevance to a stated focus or problem. Names only | Below |
| `readiness` | Says whether work can proceed: source readable, data executable, Atlan reachable, published context present | Below |
| `connect` | With approval, test one selected connection using `SELECT 1` | [Connection checks](references/connect.md) |

For `files` or a connection test alone, report the result and stop. No run or saved state.
For an authorized warehouse read, use
`connect` on that one connection, then only the requested operation. Run
`inventory` on a supplied file or folder before `plan`, `scope` and `candidates`; `readiness` and
`connect` can run alone. Query history follows
[query history](references/warehouses/query-history.md); a warehouse's dialect and statements
are in [warehouses](references/warehouses.md), only the section for that warehouse. Reuse a
supplied source and the selected run; never resume another project silently.

### `inventory`

1. Resolve the run with `PROJECT location --workspace "<working-directory>"`, unless a run
   directory was supplied. The resolver creates nothing.
2. Inspect: `PROJECT survey "<absolute-path>"` for a folder or file, a clone only for an explicitly
   selected repository (never run its scripts), and the authorized host tools for a report link.

### `candidates`: names and questions before metrics

The person commits to names, so a wrong focus costs one question and not a generation run.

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
   SQL, run the engine or load its dependencies for this operation.

### `readiness`: one of three answers

| Answer | Means | What the person sees |
| --- | --- | --- |
| `ready` | Sources are readable and, for answers, released context or an executor exists | "Ready" |
| `partial` | Some coverage is held: a missing export, an untested executor, a sign-in not yet done | "Partly ready: <what's missing>. Next: <the one step that unblocks it>." |
| `none` | No readable source and no published context | "Not ready: I have no readable source or confirmed published context. Next: try the demo, which shows how this works on made-up data." (`analytics-demo`) |

Return the value (`ready`, `partial` or `none`) to a caller. Show the person only its wording.

Check only what the caller's goal needs: source access from the inventory; data execution
through `connect` only when live numbers are needed; Atlan access only for an explicitly selected Atlan
destination or answer source, with a failed read following
[connection recovery](../analytics-build/references/auth-recovery.md).

**Buildable is part of readiness, within the approved scope.** A report can be
built from only when the tables it reads exist somewhere a rule can run: a reachable
warehouse, or a bound local database. A report whose data is packed inside the file (an
extract or an embedded sheet) with no table behind it is `none` for building: say "This
dashboard's data is inside the file, so I can't build from it. Name the warehouse table
that holds the same data." A caller never
asks a use-case question about a source that cannot be built.

## What comes back

For a build, `PROJECT journey status` and `PROJECT checklist` read the saved survey.
Return to the caller, or show the person:

- the source types found and their subject, in two or three sentences, and how they
  complement each other;
- two or three analyses the sources could support, phrased as things to learn;
- for `connections`, the list; for `discover`, one line of what was found, then two to
  four use cases, each with one line of what it answers and the tables that power it;
- for `candidates`, the ranked names and questions; for `readiness`, the value to a caller and its
  wording to the person.

Counts alone do not show understanding. Use the inspector's actual count and noun: 110 past
queries are not 110 metrics. Keep file names and diagnostics in details. Distinguish inputs as sample
data, ready to use, needs your review, held back or only partly read. Never invent tables, measures, user
behaviour or findings.

Lead with the result. At most one next step, none after a refusal. No closing offer,
apology, em dash or exclamation mark. Keep it under 80 words and seven lines.
