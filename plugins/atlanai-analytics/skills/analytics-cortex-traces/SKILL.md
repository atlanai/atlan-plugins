---
name: analytics-cortex-traces
description: Send a Cortex agent's runs to Atlan Trident as traces under its agent entry, from Snowflake's observability events. Use when Cortex runs should show in Trident. Not for setting up the agent (analytics-cortex-setup) or scoring evals (accuracy-check).
---

# Send Cortex agent traces to Trident

Read [shared conventions](../analytics-build/references/conventions.md) first; its **Cortex agent skills** part says what differs here.

Snowflake keeps a trace of every run of the agent; Trident only has what you send it. This
skill sends runs by hand, under the agent entry registered in setup (guide S3.5, S4.3). If the
team set up automatic sending (guide S4.3o), don't send by hand: the same run would appear twice.

`<skill>` is this skill's folder. `TRACES` is `python3 -I "<skill>/scripts/traces.py" --values <values file>`.
The values file is the setup's `.atlan-analytics/cortex/<agent-slug>/cortex-trident-values.json` (more than one
agent: ask which; never one under `.atlan-analytics/cortex/archived/`, a removed setup) plus three keys (ask for any that
are missing as short open questions with an example in brackets, the person types the answer;
then write them): `trident_agent_id` (from S3.5), `agent_key_path` (the key file
minted at S3.5; never open or print it), `builder_connection` (snow CLI connection with the
builder role). The script keeps a sent list in `cortex-traces/` next to the values file.

## 1. List the runs, ask only about content

Runs always come from Snowflake's events: don't ask where they come from. Run `TRACES list` (read-only),
show the unsent runs, and ask one question: **with or without content.** Explain before asking:

| | Without content (default) | With content |
|---|---|---|
| What the trace shows | Each step, the tools called and their status, the model, tokens, real start and end times | The same, plus the question and answer (on the run), each step's chosen arguments and the response text, and each Trident call's real tool name, arguments and result. Never the agent's instructions, tool descriptions or full message history |
| What it needs | Nothing beyond owning your Cortex agent | The optional setup grant (guide S1.3o, `analytics-cortex-setup` template `trace-content.sql`): a role with the account-level privilege `READ UNREDACTED AI OBSERVABILITY EVENTS TABLE`, granted by ACCOUNTADMIN (ACCOUNTADMIN itself already reads unredacted events). It lets that role read every conversation of every agent it can monitor, so grant it only to the role that reviews traces |
| Who can then read it | Workspace members see how your Cortex agent worked | Workspace members also read people's questions and the data in the answers |

Recommend without content unless the workspace's members may see the questions and data,
and say that granting `READ UNREDACTED` is a Snowflake admin's change (ask before proposing
the grant). When the person wants content and the grant is missing, render it
(`analytics-cortex-setup` `RENDER <values> <setup skill>/templates/trace-content.sql >
<run>/scripts/trace-content.sql`), show it, explain what it allows, and ask once which way it runs
(a pick list): **in Snowsight** (the admin pastes and runs it, then says done) or **automatically**
(only when the admin is the person at the keyboard and named an admin `snow` connection: after a
yes, `python3 -I "<setup skill>/scripts/admin_run.py" run <values> <admin connection>
<run>/scripts/trace-content.sql`, which needs no OAuth client file for this script). Never run it
through the builder connection. Then check the grant (`SHOW GRANTS TO ROLE <builder role>`) and
log it in `<run>/log.md`.

## 2. Dry run, then send

`TRACES list [--since <ISO time>] [--until <ISO time>]`, then `TRACES backfill --runs <ids> [--content]`.

It prints the trace outline (span, type, duration, content yes/no) and sends nothing. Show it,
say where it goes (workspace and agent ids) and what it contains, and add `--yes` only after the
person approves that concrete list. `--content` stops when the events hold no content (the role
lacks `READ UNREDACTED`); report that, don't work around it (never switch to an admin connection
to get content without the person's explicit yes).

## 3. Read back

Read each sent trace with the Atlan Trident plugin (`extension__agent__list_traces` through
`mcp__call_read_tool`, arguments `subject_id` = the agent id and `window_days` covering the run's
start, since traces keep Snowflake's times): complete, status ok, span count and timings as in the
outline. An empty list or "trace not found" right after a 200 can be ingestion lag (seen: about 10 to 15
minutes): retry every few minutes for up to 15 minutes before reporting it missing, and don't resend
meanwhile.

## Rules

- Sending is manual or automatic after a yes, like every step but the sign-in: the person runs the
  shown `TRACES backfill … --yes` command in their terminal, or you run it.
- Never print, copy or log the agent's key; it is read only inside the script.
- Snowflake user names and ids are never sent.
- Runs already in the sent list are skipped; report them as already sent.
- Report only what was sent and what the read-back showed.
