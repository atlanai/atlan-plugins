# Stage 4: sign in, check, traces, first question, handover

Read with `SKILL.md`: `<run>`, `RENDER` and `STATUS` are defined there.

1. Builder signs in once (any time after the integration exists), in their own Snowsight
   worksheet: `RENDER … sign-in.sql`. It's the Snowflake → Trident sign-in the agent uses, not
   their Trident login. Snowsight only: don't start it through the `snow` CLI or an MCP connector
   (a CLI-started link gives "Error 400 Bad Request" on either account host, even with Snowsight
   logged in; `SYSTEM$FINISH_OAUTH_FLOW` also needs the starting session). The token belongs to the Snowflake user, so it covers all their roles.
   Atlan's consent screen names the client `SNOWFLAKE_MCP_CLIENT_<account>_<number>` under a red
   "Not made or reviewed by Atlan" banner: expected for a self-registered client, say so before
   they open the link. It should list only "Read your workspaces, assets and their content"
   (`contextplane:read`); any write option means the integration's scopes are wrong: Don't allow.
   Access ends after 90 days, or 30 days without use: then sign in again the same way.
   If Trident shows "This request was sent from an untrusted origin" after Allow (fallback client),
   check the client's three settings in `references/admin-stage.md`; if they're right, it's on Trident's side: contact Atlan
   support (retrying or changing the integration won't help).
2. Connection and SQL check (builder, as the agent user role): `RENDER … check.sql`. With an
   empty workspace the agent searches Trident and declines without SQL, and a direct call of the
   SQL tool returns a row count. "Connected but no tools" = not signed in.
3. Traces to Trident (S4.3, builder, needs the agent entry's key). Ask which way, once (by hand
   runs the `analytics-cortex-traces` skill, which also asks whether traces carry content), and
   write the answer to the values file as `"trace_sending_text": "by hand"` or `"automatic"`.
   `STATUS` shows S4.3o (automatic sending) as skipped after "by hand" and as todo after
   "automatic". The person can come back later to automate: change the value, and `STATUS mark`
   S4.3o done once the schedule runs.
   - **By hand:** read the check's run and any earlier runs from Snowflake's observability
     events (`GET_AI_OBSERVABILITY_EVENTS`; never from a saved response; the skill asks only
     whether to include content), grouped by root Agent span, real timings, a sent list so
     nothing goes twice, no user names, and send them as OTLP/HTTP JSON to Trident's traces
     endpoint. Never print the key; read each trace back under the agent entry.
   - **Automatic (optional, S4.3o):** an in-Snowflake sender on a schedule (network rule, secret,
     external access integration from the Snowflake admin; procedure and task from the builder).
     The setup describes it but has no template for it yet: say so, and send by hand until it runs.
   Remind the team: runs inside Snowflake reach Trident only through one of these, and a harness
   that calls the agent must send its runs from the events (by hand) unless automatic is on.
4. Setup is done. Hand over to the Atlan Analytics plugin for metrics, questions and evals: its
   setup (`analytics-build`, in this plugin) runs as the builder connection and publishes to
   the workspace (name it). Query history and data access are set up there, not here: its source
   survey reads query history or gives the admin its own one-time view script, and it decides
   which tables the metrics read. Name both roles in the handover: the builder role (builds and
   verifies metrics) and the agent user role, which needs SELECT on every table or view the
   published metrics read (narrow secure views where tables hold people, names or IP addresses;
   never PUBLIC), or the Cortex agent finds the metric but its SQL fails.
   Not part of the setup, name them in the handover as what comes after: inviting people to the
   workspace, and each agent user's first sign-in (`sign-in.sql` with the agent user role, or
   CoWork → Connect) and question.
