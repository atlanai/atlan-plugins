# Intro, use case, proposal and review (step 0.1)

Read with `SKILL.md`: `<run>`, `RENDER` and `STATUS` are defined there.

Four moves, in this order. Never ask for a persona: one person may do every step, or a team
splits them; a step someone else does is handed over, not skipped silently.

1. **Intro** (one short message, no query run yet): this sets up a Snowflake Cortex agent that
   answers business questions from governed metrics in an Atlan Trident workspace over MCP and
   runs read-only SQL in Snowflake; four stages (Snowflake admin script, OAuth client in Trident,
   builder script, sign-in and first check), each naming who does it. What is needed:
   - **A Snowflake admin connection** for the read-only checks: ACCOUNTADMIN (or an admin role
     that sees every object). A narrower role misses objects: `SHOW` lists only what the role has
     a privilege on, and `SHOW API INTEGRATIONS` needs ACCOUNTADMIN or USAGE.
   - **The Atlan plugin, signed in** (`/mcp`), for the workspace and agent entry checks.
   - **Snowsight or an admin `snow` connection** for the admin: the admin script runs in Snowsight
     (client id and secret pasted there) or automatically through the admin's `snow` connection
     (client id and secret in a private file the person fills in); never in chat.
   - **Later, for the builder:** the Snowflake CLI with a connection whose default role is the
     builder role (added after the admin script). Never use an admin connection for builder steps.

   Then list, without running any query, every Snowflake option the current user has, in one
   table (option, type, account, user, role, status):
   - **Snowflake MCP connectors** exposed in this session: connected, or not authenticated (only
     a sign-in tool is exposed; the person signs in with `/mcp`). Account and role only if shown.
   - **`snow` connections:** `snow connection list --format json`, keeping only name, account,
     user, role (or "none set": the user's default role) and authenticator; never other fields.
     No CLI: say so.
   Say what each channel is for: an MCP connector runs single read-only queries (fine for the
   checks; no session, no DDL); the admin script runs in Snowsight or automatically through an admin `snow` connection (stage 2); the builder script needs a
   `snow` connection with the builder role. Never pick one yourself and never run a query, not
   even read-only, on a connection the person hasn't named.
2. **Two questions**, asked in plain text in one reply (no form): "Which Snowflake option should
   I use for the read-only checks?" (skip it if the person already named one) and "What is the
   agent's use case: which team uses it, what questions it answers, and from which data?" (e.g.
   "Sales ops: pipeline and win rate by region, from SALES_DB"). Nothing else is asked before
   the review. If the answer gives no use case, or too little to write the agent's instructions
   (no team or no purpose), ask for it again in plain text and say why: it becomes the agent's
   instructions (who it serves, what it answers, what it declines), and the instructions can be
   changed later on the agent (`ALTER AGENT … MODIFY LIVE VERSION SET SPECIFICATION`, or
   Snowsight → AI & ML → Agents → Edit). After the answer, run `SELECT CURRENT_USER(), CURRENT_ROLE(),
   CURRENT_SECONDARY_ROLES(), CURRENT_WAREHOUSE()` on the chosen option and show the channel,
   the connection name, the query and what it returned; the name checks in step 3 use the same
   connection.
3. **Proposal and checks** (no questions). Names come first from the session: names the person
   gave, or a naming rule from their instructions or project files (for example a prefix or
   suffix). Apply them and say where each came from ("suffix `_TEAM` from your project
   instructions"). Use the generic names below only for what nothing in the session specifies.
   The person changes any of them in the review:

   | Key | Generic name |
   | --- | --- |
   | `agent_database` / `agent_schema` | `ATLAN_CORTEX_TRIDENT_DB` / `ATLAN_CORTEX_TRIDENT_DB.AGENTS` |
   | `builder_role` / `user_role` | `ATLAN_CORTEX_BUILDER_ROLE` / `ATLAN_CORTEX_USER_ROLE` |
   | `integration` | `ATLAN_CORTEX_TRIDENT_INTEGRATION` |
   | `mcp_server` / `mcp_display_text` | `ATLAN_CORTEX_TRIDENT_MCP` / "Atlan Trident" |
   | `agent` | `ATLAN_CORTEX_ANALYST` |
   | `builder_connection` | `atlan_cortex_builder` |
   | `refresh_seconds` / `model_text` | `1209600` (14 days) / `auto` |

   From the use case derive the rest: `agent_display_text`, `domain_text` (a short noun phrase,
   used in the agent's comment and the first check question: "What can you answer about …?"),
   `workspace_name_text`, and `intro_prose`: the opening of the agent's instructions, which you
   **write** as one or two complete sentences, not slots to fill: who the agent is (its display
   name), which team it serves, what it answers with the use case's examples, and any limit the
   person gave. Write it in the language the team will ask in, read it as a whole, and keep
   only the use case's facts (never invent a domain or a limit). The template follows it with a
   fixed sentence: numbers come from the workspace's governed definitions, and anything they don't
   cover is declined. It may hold quotes and semicolons, but no `$$`, `<% %>`, backslash or line
   break (`RENDER` refuses them). Show it in full in the review row "Agent instructions" (the
   builder validates the whole text in stage 3). The data the agent's SQL reads is not part of this
   setup: don't search for it or ask for it; the Atlan Analytics plugin decides it with the
   metrics and guides its grants to both roles (stage 4, step 6). Warehouse: the
   admin connection's current one unless the use case names another. Logins (`builder_user`,
   `agent_user`): the admin connection's user unless told otherwise. Check every proposed name
   read-only through the admin connection (`SHOW DATABASES|SCHEMAS|ROLES|WAREHOUSES|API
   INTEGRATIONS LIKE …`) and in Trident (`registry__list_workspaces`,
   `registry__get_artifact_counts`, `registry__search_artifacts` kind agent). A proposed name that
   already exists may belong to another team: show what is there and offer reuse or a new name.
   `trident_agent_id` and `agent_key_path` come only at S3.5.
4. **Review** (one table, the person edits it in one reply): per object the proposed name, who
   does it, and one status: **create**, **exists** (say what is there and whether to reuse it,
   validated as in the table below), or **you must collect or do**. Anything you can't check
   yourself is an instruction in the table, not a question: where to go, what to check or
   create, and what to keep for later (the OAuth client: Trident → Settings → Organization →
   API keys, its settings from stage 1; an existing key: use its client id and secret if you
   still have them, otherwise rotate the secret; no key: create one. Either way the client id
   and secret go only into the admin's Snowsight worksheet at stage 2). An existing API
   integration is never "reuse" by default and never makes the OAuth client row "nothing to do":
   the person names the key it uses, checks that key's Workspaces list, and confirms reuse
   explicitly, or a new integration is created (see the table). A general "yes" to the review
   doesn't confirm it. After the person confirms, write
   `<run>/cortex-trident-values.json` (names only, never a secret) and `<run>/use-case.md`, with the
   reused objects in its `"reuse"` list (templates then skip their CREATE, keep every GRANT, and
   cleanup never drops them), and reuse it for every later step and for cleanup.

Asking rules: no forms for names or the use case, plain questions in the reply; never a filler option the person could pick instead of
typing; never ask the person to check something you can't check, tell them where and what. A
pick list fits only a real choice (yes/no, by hand or automatic, with or without content).

Before each run, show the filled SQL (from `RENDER`) and ask. Builder SQL you run through the
builder connection; admin SQL runs the way the person picks (stage 2): in Snowsight, where they
alone paste the client id and secret, or automatically through the admin `snow` connection.

Validate each existing object found in step 3 before relying on it:

| Object (step) | Reuse when | Check (automatic where possible) | Navigate the person when |
| --- | --- | --- | --- |
| Agent database (S1.2) | The team keeps agent objects in one | `STATUS check`: exists; builder role has CREATE SCHEMA on it | Missing grant: give the admin the GRANT line |
| Builder role (S1.3) | A team role already builds agents | It isn't ACCOUNTADMIN, SECURITYADMIN or SYSADMIN (refuse those: the setup needs a least-privilege owner); `SHOW GRANTS TO ROLE` shows CORTEX_USER and the warehouse | Its other grants widen what the agent's objects can do: show them and ask |
| Agent user role (S1.4) | An analyst role should use the agent | `SHOW GRANTS TO ROLE`: what it reads already | Every holder of that role can use the agent: say so and ask |
| OAuth client (S1.6) | A Trident API key for Snowflake exists | Can't be read from here: tell the Trident admin (in the review, not as a question) to open the key and check Kind = Client secret, Act on behalf of users with the redirect URI exactly `https://identity.snowflake.com/oauth2/callback`, Access = Read only, status active, and which workspaces are linked (a linked workspace only adds the key as a member; Viewer at most, or none) | Say both options, not "rotate": use the existing client id and secret if the person still has them; the secret shows once, so if nobody has it, rotate it in Trident (a rotate breaks every integration using the old secret: their admins update them with `ALTER API INTEGRATION … SET API_USER_AUTHENTICATION`, scopes and secret only). A key with write access or a different redirect URI: create a new one |
| API integration (S2.1) | The person explicitly confirms reuse after the checks; never proposed as the default | `STATUS check`: exists, and both roles have USAGE (else "needs grant"); the admin runs the filtered `DESCRIBE API INTEGRATION` from `admin.sql` (or you, read-only, with an admin connection): 8 rows (enabled, provider, allowed prefix, OAUTH2, authorization-code grant, scopes include `contextplane:read`, resource `https://api.atlan.com/mcp/v1`, refresh validity), each with `ok` true. Never read the unfiltered `API_USER_AUTHENTICATION` (it holds the client id). `SHOW GRANTS ON INTEGRATION`: which roles (which other setups) use it already | You can't see which Trident key it uses: in the review, tell the person to find it (in Snowsight, `DESCRIBE API INTEGRATION <name>` shows `OAUTH_CLIENT_ID` inside `API_USER_AUTHENTICATION`; match it to the Client ID on Trident → Settings → Organization → API keys) and to check that key as in the OAuth client row, including its Workspaces list (none, or only this workspace as Viewer; the org root workspace or a writing role: don't reuse). Say what reuse means: the integration is shared with the setups that already hold USAGE, a change or rotate affects them all, and cleanup only revokes this setup's grants. Status in the review: "exists: confirm reuse (key and workspaces checked) or create a new one", and nothing goes into `"reuse"` until the person says reuse in so many words. Settings differ: ask whether to change the shared integration (affects everyone using it) or create a new one |
| Workspace (S2.2) | The person names one | With the Atlan plugin: `registry__list_workspaces` (query = its name) → it exists, its id, and that the person can write there (Builder or Admin); `registry__get_artifact_counts` (workspace_id) → what it holds already | It holds other metrics: the agent searches all of them; ask whether that's intended. Not found or read-only: create a new one (Trident → New workspace, private; nested under a parent if wanted) and record its id |
| Schema, MCP server (S3.1) | An MCP server for that integration exists | Exists, owned by the builder role; `DESCRIBE EXTERNAL MCP SERVER`: URL ends `?tools=search`, uses the chosen integration | `?tools=full` gives the agent write tools: ask, recommend search |
| SQL tool (S3.2) | The procedure exists | Owned by the builder, EXECUTE AS CALLER, the S3.2 checks pass (one SELECT allowed, a DELETE refused) | A different procedure: show its code and ask |
| Agent (S3.3) | An agent exists | `DESCRIBE AGENT`: its tools point at this MCP server and procedure, its instructions name this workspace | Change it with `ALTER AGENT … MODIFY LIVE VERSION SET SPECIFICATION` (keeps grants), never `CREATE OR REPLACE` |
| Trident agent entry and key (S3.5) | An entry for this agent exists | `registry__search_artifacts` (kind agent, workspace) and read it: its description names this Snowflake agent; the key file exists (never opened) | Never mint again just to get a key: the CLI's rotate replaces the existing key. A lost key file: rotate only after the person agrees that anything using the old key stops |
| Builder connection | A snow connection exists | Its default role is the builder role (`STATUS check` prints the role it ran as) | Another role: add a dedicated connection |

Builder connection: `snow connection add … --role <builder_role>`, added after the admin script.
