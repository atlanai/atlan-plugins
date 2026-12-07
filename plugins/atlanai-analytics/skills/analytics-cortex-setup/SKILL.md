---
name: analytics-cortex-setup
description: Set up a Snowflake Cortex agent that answers from Atlan Trident metrics over MCP and runs read-only SQL. Use when asked to plan, run, resume or rewire that setup. Not for metrics or evals (analytics-build) or removing it (analytics-cortex-cleanup).
---

# Set up a Cortex agent on Atlan Trident

Read [shared conventions](../analytics-build/references/conventions.md) first; its **Cortex agent skills** part says what differs here.

You guide the full setup, four stages in order. Each step names who does it (Snowflake admin,
Trident admin, agent builder, agent user); one person may do all of them, or a team splits them.
When a step belongs to someone else, say what it waits for and what is handed over. Ask before
every create, grant or sign-in. Never handle a secret. The integration registers itself with
Atlan (no client secret); only in the fallback (stage 2) does a client secret go from Trident into a
Snowsight worksheet or a private file the person fills in; you never see it.

The setup needs the **Atlan Trident** plugin (`atlanai`, from the public marketplace
`atlanai/atlan-plugins`), signed in, and, for the builder, the Snowflake CLI (`snow`). Never
call it "the Atlan plugin": `/plugin install atlan` from Anthropic's directory installs a
different product (Atlan's data catalog, `atlanhq/agent-toolkit`). If the Trident tools are
missing, give the install for the person's agent and offer to run it after their yes; the
sign-in is always theirs. Claude Code: `claude plugin install atlanai --marketplace
atlanai/atlan-plugins` (in a session: `/plugin install …`, then `/reload-plugins`), then `/mcp` →
`plugin:atlanai:atlan` → **Authenticate**. Other agents: the install table in the marketplace's
README (https://github.com/atlanai/atlan-plugins). Sign-in needs an Atlan Trident account. If
`snow` is missing, say so and stop before the builder steps.

Paths: `<skill>` is this skill's folder. `RENDER` is
`python3 -I "<skill>/scripts/render.py" <values file> <template>`; it fills a template and
refuses bad values (never edit filled SQL by hand to get around it).

`STATUS` is `python3 -I "<skill>/scripts/status.py"`: `check --values <values> [--connection <snow
connection>]` is read-only (one Snowflake call through the builder connection, or the `snow`
connection named, plus local files) and prints every step as done, todo, needs grant, missing
now, skipped or unknown, marking each object created or reused; `mark --values <values> <step>
<status> --by <who> --note <text>` records steps nobody can observe (sign-ins, a fallback OAuth client,
workspace access, checks). Both keep `cortex-trident-progress.json` next to the values file
(names only, never secrets), steps in stage order. `check` needs a `snow` connection: until the
builder connection exists, pass the admin's `snow` connection if the person named one; if the
checks run only on an MCP connector, `mark` the steps from what the read-only queries showed
(with the query as the note).

**Run folder.** Everything this setup writes for one agent lives in `<run>` =
`.atlan-analytics/cortex/<agent-slug>/` at the project root (slug: the `agent` value in lower case, `_` →
`-`; agent `SALES_ANALYST` gives `sales-analyst`). Names and results only, never a secret (the
agent key, and a fallback OAuth client file, stay in
`~/.atlan/agent-credentials/<workspace id>/`):

| File | What | Written |
| --- | --- | --- |
| `use-case.md` | the use-case answer as given, team, questions, what it declines, derived `*_text` values | 0.1 review, after the yes; on use-case changes |
| `cortex-trident-values.json` | names (values file) | 0.1 review, after the yes |
| `cortex-trident-progress.json` | step status (`STATUS`) | every step |
| `log.md` | one line per step: date, step, who, what ran, result | every step |
| `scripts/` | every rendered template (`RENDER … > <run>/scripts/<template>`) | before each run |
| `results/` | outputs worth keeping: check response, role tests, read-backs | after each run |
| `cortex-traces/` | sent-traces list (the traces skill) | each send |

## 0. Start or resume

If `.atlan-analytics/cortex/*/cortex-trident-values.json` exists, this is a return (more than one: list
the agents and ask which). Folders under `.atlan-analytics/cortex/archived/` are setups the cleanup skill
removed: never resume or list them, and an agent name used there is free for a new setup. For
a return: run `STATUS check` (through the builder connection; if it doesn't
exist yet, the admin's `snow` connection the person named, else say so and continue from the
progress file), show the full table (done, waiting on someone else with the handoff and who, the
next step) and continue from there. What Snowflake shows wins over the file: say what changed
("your Cortex agent was dropped since …"). Steps marked unknown: ask the person, then `STATUS mark`.
Update the progress file after every step you guide.

## 0.1 Intro, use case, proposal, review

Four moves in order: a short intro with every Snowflake option listed (no query run), two plain
questions (which option for read-only checks, and the use case), a proposal of names checked
read-only in Snowflake and Trident, and one review table the person edits in one reply. Never
ask for a persona. Existing objects are reused only after the checks, and an existing API
integration only after the person confirms reuse in so many words. Before the intro, read
`references/proposal-and-review.md` and follow it: the generic names, how to write
`intro_prose`, the asking rules and the reuse checks per object are there.

## 1 and 2. Prepare, Snowflake admin script

Stage 1 runs in parallel: the admin's read-only account checks and the workspace (no OAuth client
to make: the integration registers itself with Atlan, read-only scopes). Stage 2 renders
`templates/admin.sql` (database, both roles, API integration, checks), run by hand in Snowsight
or automatically through the admin `snow` connection. Before stage 1, read
`references/admin-stage.md`: the fallback with a Trident API key (`integration-client-secret.sql`,
`admin_run.py`) and the optional trace-content grant are there.

## 3. Agent builder script, agent entry and key

The builder validates the agent's instructions first (each part explained), then
`templates/builder.sql` runs as the builder role with no secondary roles, owners are checked, and
`templates/role-tests.sql` must refuse everything. Then the agent gets its entry and key in
Trident, and Snowflake and Trident names are aligned. Before stage 3, read
`references/builder-stage.md`: the instructions review table, the key minting (Trident or
`aireg`), name conflicts and `align-agent.sql` are there.

## 4. Sign in, check, traces, first question

Builder sign-in in Snowsight only (`templates/sign-in.sql`), the connection and SQL check
(`templates/check.sql`), traces by hand through the `analytics-cortex-traces` skill or automatic
(the choice decides S4.3o), then the handover to `analytics-build` for metrics, naming both roles
and the data grants the agent user role needs. Inviting people and their first questions come
after the setup. Before stage 4, read `references/sign-in-and-handover.md`.

## Rules

- **Manual or automatic, every step but the sign-in.** The only Snowsight-only step is the Trident
  sign-in (stage 4, step 1). For every other step that runs SQL or a command (admin script, content
  grant, builder script, role tests, name alignment, check, agent entry and key, traces, cleanup),
  show the rendered file or the exact command and ask which way it runs: **manually** (the person
  runs it in Snowsight or their own terminal as the role named, then says done; you read the
  result back) or **automatically** (you run it through the connection for that role, after their
  yes). Ask once per step, as a pick list; a yes for one step never covers the next. Read-only
  checks need no ask.
- **Name the connection in the automatic option, and never switch channels silently.** The
  automatic option says which `snow` connection runs it and as which role ("automatically through
  `snow` connection `X`, as `ROLE`"). An MCP connector can't run a create (one statement, fixed
  role, no `USE ROLE`): if the person picked an MCP connector earlier, say so at this step ("your
  MCP connector can only run the checks; automatic needs a `snow` connection") and offer the
  `snow` connection by name, or by hand if there is none. Never fall back to a different
  connection than the one the person chose without saying so first.
- Before each run, show the filled SQL (from `RENDER`) and ask.
- Each create runs as the role this file names; admin steps never run through the builder's
  connection and builder steps never as an admin.
- Read `DESCRIBE API INTEGRATION` only in the filtered form the templates use.
- Every ad-hoc query through the builder connection starts with `USE SECONDARY ROLES NONE;` (its
  default session may carry ALL secondary roles, ACCOUNTADMIN included); the templates and
  scripts already do.
- Report only what ran and what it returned, and add one line per step to `<run>/log.md`.
