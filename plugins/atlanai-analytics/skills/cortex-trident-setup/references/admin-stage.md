# Stages 1 and 2: prepare, Snowflake admin script

Read with `SKILL.md`: `<run>`, `RENDER` and `STATUS` are defined there.

| Who | Step | How |
| --- | --- | --- |
| Snowflake admin | Check account, Cortex models, existing integrations | Read-only: `SELECT CURRENT_ACCOUNT_NAME(), CURRENT_REGION(); SHOW PARAMETERS LIKE 'CORTEX_ENABLED_CROSS_REGION' IN ACCOUNT; SHOW API INTEGRATIONS;` |
| Trident admin or any member | OAuth client | Trident → Settings → Organization → API keys → New API key: Kind **Client secret**; **Act on behalf of users** on, redirect URI exactly `https://identity.snowflake.com/oauth2/callback`; Access **Read only**; Attribute traces to users off; **No workspace** (a linked workspace only adds the key as a member; if ever linked, Viewer only). The secret shows once: hand it to the Snowflake admin through a secure channel |
| Agent builder | Workspace | Reuse one the person names (check it as in 0.1) or create one in Trident (any member can; private; optionally nested under a parent workspace); record its id in the values file |

Handoff: client id and secret → Snowflake admin. Workspace id → builder values.

## 2. Snowflake admin: one script

`RENDER <values> <skill>/templates/admin.sql` writes the admin script (database, both roles,
API integration, checks). Ask once which way it runs (a pick list: by hand or automatic):

- **By hand (default):** the admin runs it in a Snowsight worksheet as ACCOUNTADMIN (or the
  organization's admin role), pastes the client id and secret into the integration section,
  runs all, and closes the worksheet without saving.
- **Automatic:** only when the admin is the person at the keyboard and named an admin `snow`
  connection. `ADMIN` is `python3 -I "<skill>/scripts/admin_run.py"`. `ADMIN init <values>`
  creates the OAuth client file next to the agent's key
  (`~/.atlan/agent-credentials/<workspace id>/<integration>.oauth.env`, mode 600; `ADMIN path`
  prints it). Tell the person the path and that they fill in `ATLAN_CLIENT_ID` and
  `ATLAN_CLIENT_SECRET` themselves (e.g. `open -e <path>`); never open, print or edit it, and
  never ask for the values in chat. `ADMIN check <values>` says filled in or empty. Then show the
  rendered script and, after a yes, `ADMIN run <values> <admin connection> <run>/scripts/admin.sql`:
  it fills the client from the file in memory, sends the SQL on stdin and masks both values in
  the output. Tell the person where to update the file: after a rotate of the key's secret in
  Trident, the new secret goes into the same file (the integration itself is then changed by the
  admin with `ALTER API INTEGRATION … SET API_USER_AUTHENTICATION`), and cleanup removes the file
  with the agent's key. A reused integration needs no file.

Then you read the
checks yourself (they print no secrets) and confirm owners and grants. Record the admin stage
right away: `STATUS check --connection <admin snow connection>` if the person named one, else
`STATUS mark` S1.2, S1.3, S1.4 and S2.1 done from the read-back (by: Snowflake admin).

Optional, only if the team wants trace content (questions, answers, tool arguments, results) in
Snowflake and in traces sent to Trident: `RENDER … trace-content.sql` for the admin (guide S1.3o).
Ask first and explain: it is account-level, the builder role then reads every conversation of
every agent it can monitor, and whatever is sent to Trident with content is readable by every
workspace member. Never grant it to PUBLIC. Ask which way it runs, as for the admin script:
in Snowsight, or automatically with `ADMIN run <values> <admin connection> <run>/scripts/trace-content.sql`
after a yes (no OAuth client file needed).

Handoff: role names and integration name → builder (USAGE on the integration is granted), and
the integration name → agent users, who can sign in (stage 4, step 1) while stage 3 runs.
