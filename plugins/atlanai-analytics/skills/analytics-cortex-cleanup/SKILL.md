---
name: analytics-cortex-cleanup
description: Remove a Cortex agent setup made with analytics-cortex-setup, item by item after a yes, keeping what existed before. Use when a test or POC Cortex setup should be taken down. Not for setting one up (analytics-cortex-setup).
---

# Remove a Cortex agent setup

Read [shared conventions](../analytics-build/references/conventions.md) first; its **Cortex agent skills** part says what differs here.

Removal is destructive and other teams may rely on the same objects, so **the person decides
every item**. You prepare and explain, then run each removal yourself only after the person's
explicit yes for that item (a yes for one item never covers the next), and verify it. Where no
tool can do it (the OAuth client, CoWork), hand over the exact step. If the person prefers to run
something themselves, give them the exact step instead.

`<setup>` is the `analytics-cortex-setup` skill's folder. `STATUS` is
`python3 -I "<setup>/scripts/status.py"`, `RENDER` is `python3 -I "<setup>/scripts/render.py"`.
Use the setup's run folder `.atlan-analytics/cortex/<agent-slug>/` (more than one: ask which): its
`cortex-trident-values.json` and `cortex-trident-progress.json`; rendered scripts go to its `scripts/`
and each removal adds a line to its `log.md`. Folders under `.atlan-analytics/cortex/archived/` are setups
already cleaned up: never pick one. The folder itself stays as the record; once the cleanup is
done it moves to the archive (step 4), unless the person asks to delete it.

## 1. Show what exists and where it came from

Run `STATUS check --values <values>` (read-only). It refreshes the progress file's `objects`:
each object's name, step, origin (**created** by this setup or **existing** before it, from the
values file's `reuse` list) and whether it is present now. Show it as one table, plus the Trident
items (agent entry and its key, OAuth client, workspace) and local items (builder connection,
agent key file, sent-traces list).

## 2. Ask the scope, then what to keep (one round of questions)

1. **Scope:**
   - **Only what this setup created** (recommended): existing objects are left out of the
     removal script entirely.
   - **Everything, including what existed before:** say plainly which existing objects that
     adds and that other agents, people or teams may use them; ask them to confirm per object.
2. **Keep anyway:** list the objects in scope and let the person untick any (for example a
   workspace they will reuse). Record them in the values file's `"keep"` list: they never
   appear in the removal steps.

## 3. Remove, one item at a time (credentials first)

`RENDER <values> "<this skill>/templates/cleanup-admin.sql" --scope=created|all` writes the
Snowflake part. Show the whole list, **Will be removed** and **Kept**, then go item by item: say
what it removes and its effect, ask, run, verify.

1. **Trident agent entry** (you, Atlan Trident plugin): `registry__archive_artifact` on its id. Archiving
   also tears down its key and client secret, best-effort. For an agent whose key was shared or
   used in production, have the person Revoke credentials first (the agent → Settings → Identity):
   it reports whether the identity provider revoked it. Read it back: `artifact_status` archived.
2. **OAuth client (Trident API key)** (the person, in Trident; neither the gateway nor the
   registry REST API has a route for organization API keys, so this step is always manual). Ask
   the key's display name (the values file doesn't keep it), then hand over the exact step:
   Trident → Settings → Organization → API keys → the key by name → Revoke. Revoking stops every
   Snowflake sign-in through it, for every integration using it: say which integrations this
   setup made and that they are dropped (or not yet). Wait for the person's "done", then
   `STATUS mark … S1.6` with the key's name and "revoked by <who>" (you cannot read it back; say
   so). When the person extends the scope to a reused key after step 2, come back to this item. When the client is kept, each person can withdraw their own sign-in to it
   instead: list `GET /registry/v1/users/me/oauth-grants` (match `client_id`), then
   `POST /registry/v1/users/me/oauth-grants/<grant id>/revoke`, run by that person (`aireg atlan
   api`; a delegated agent is refused).
3. **Snowflake CoWork** (the person): remove the agent from CoWork if it was added.
4. **Snowflake** (you, through the admin's connection): ask which `snow` connection has the admin
   role (never the builder's), show the rendered script, and after a yes run it with
   `snow sql -c <admin connection> -f <rendered file>`. It drops the integration, the database (or,
   for an existing database, only what the setup made inside it) and the roles in scope, and ends
   with SHOW statements that must return nothing. Commented REVOKE lines for existing roles: ask
   line by line, run only the ones the person approves. Ask first whether it runs manually (the
   admin runs the script in Snowsight or their terminal, then says done; you check with the SHOW
   statements) or automatically (you, after a yes), as for every step here.
5. **Trident content** (you, Atlan Trident plugin, after a yes per item): other artifacts the setup made
   in the workspace (`registry__get_artifact_counts` with its `workspace_id`, then archive each).
   **The workspace itself** only if in scope and not kept. The gateway has no workspace tool, so
   use the registry REST route through `aireg`:
   - Check first, read-only: `aireg atlan api get /registry/v1/workspaces/<id>` (its name, parent,
     `kind`; refuse a `user_default` or `org_default` workspace), the active artifact count, and
     child workspaces (`aireg atlan api get "/registry/v1/workspaces?limit=500"`, rows whose
     `parent_id` is this id). Archiving takes the **whole subtree**: name every child.
   - Say the effect: hidden, reversible, access kept, renamed `<name>-<id tail>` (the name is free
     for reuse), archived artifacts stay inside it as the record. A DELETE route also exists; use
     it only if the person asks for permanent removal.
   - Run (automatically after a yes, or the person runs it in their terminal):
     `aireg atlan api post /registry/v1/workspaces/<id>/archive` (add `--registry <name>` when more
     than one is declared). Read back with the GET above: `workspace_status` archived.
6. **Local** (you, after a yes): `snow connection remove <builder connection>`, delete the agent
   key file and, if the setup ran the admin script automatically, the OAuth client file
   (`python3 -I "<setup skill>/scripts/admin_run.py" path <values>`; only when the OAuth client itself
   is removed or its integration dropped; never open either) and `cortex-traces/`.

Say what can't be removed: Snowflake's agent traces (Snowflake's retention), query history of
the setup statements, Trident's audit records, and traces already sent to Trident (they go
with the agent entry's archive, as far as Trident shows).

## 4. Verify and record

After each item, run `STATUS check` again and read the Trident items back
(`registry__search_artifacts` for the agent entry). Report each item as gone or still present;
never call the cleanup done while anything in scope is present. Record what was removed with
`STATUS mark <step> todo --note "REMOVED <date>: …"` (STATUS has no removed status; steps
nobody can read back, such as the OAuth client, say who did it), and a kept existing object
with `done --note "KEPT …"`. Keep the progress file as the record.

**Archive the run folder** once nothing in scope is present (every item gone, kept ones marked
KEPT, the person's manual steps confirmed): add a closing line to `log.md`, then move the folder
to `.atlan-analytics/cortex/archived/<agent-slug>-<YYYY-MM-DD>/` (today's date) and say where it went. The
setup and traces skills skip that folder, so a new setup with the same agent name starts fresh.
Remove the agent's credentials folder `~/.atlan/agent-credentials/<workspace id>/` only if it is
now empty. A cleanup that stops with anything in scope still present leaves the folder in place,
so the next run resumes it.
