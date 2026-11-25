# Stage 4: sign in, check, traces, first question, handover

Read with `SKILL.md`: `<run>`, `RENDER` and `STATUS` are defined there.

1. Builder signs in once (any time after the integration exists), in their own Snowsight
   worksheet: `RENDER … sign-in.sql`. It's the Snowflake → Trident sign-in the agent uses, not
   their Trident login. Snowsight only: don't start it through the `snow` CLI or an MCP connector
   (a CLI-started link gives "Error 400 Bad Request" on either account host, even with Snowsight
   logged in; `SYSTEM$FINISH_OAUTH_FLOW` also needs the starting session). The token belongs to the Snowflake user, so it covers all their roles.
   If Trident shows "This request was sent from an untrusted origin" after Allow, check the
   client's three settings above; if they're right, it's on Trident's side: contact Atlan
   support (retrying or changing the integration won't help).
2. Connection and SQL check (builder, as the agent user role): `RENDER … check.sql`. With an
   empty workspace the agent searches Trident and declines without SQL, and a direct call of the
   SQL tool returns a row count. "Connected but no tools" = not signed in.
3. Traces to Trident (builder, needs the agent entry's key). Ask which way, once (by hand runs
   the `cortex-trident-traces` skill, which also asks whether traces carry content):
   - **By hand:** send the check's run and any earlier runs from Snowflake's observability
     events (never from a saved response; the skill asks only whether to include content) (grouped by root Agent span, real timings, a sent list so nothing
     goes twice, no user names) as OTLP/HTTP JSON to Trident's traces endpoint. Never print the
     key; read each trace back under the agent entry.
   - **Automatic (optional):** an in-Snowflake sender on a schedule (network rule, secret,
     external access integration from the Snowflake admin; procedure and task from the builder).
   Remind the team: runs inside Snowflake reach Trident only through one of these, and a harness
   that calls the agent must send its runs from the events (by hand) unless automatic is on.
4. Optional, see the run in Snowflake (builder): `GET_AI_OBSERVABILITY_EVENTS` on the agent.
5. Agent users ask (once the grants are in; it doesn't wait for steps 2–4), either:
   - **Snowflake** (the Cortex agent): Snowsight → AI & ML → Agents, or CoWork. The first time,
     their own sign-in (`sign-in.sql` with the agent user role, or CoWork → Connect). You can't
     do it for them.
   - **Local harness** (a different agent on the same metrics): a coding agent with the Atlan
     plugins, signed in to Atlan (`/mcp`), a Snowflake connection with the agent user role, then
     the Analytics ask skill. For comparing answers, not for testing the Cortex agent.
   Expect a Trident search, then an answer citing a metric or a polite decline.
6. Setup is done. Hand over to the Atlan Analytics plugin for metrics, questions and evals: its
   setup (`analytics-build`, in this plugin) runs as the builder connection and publishes to
   the workspace (name it). Query history and data access are set up there, not here: its source
   survey reads query history or gives the admin its own one-time view script, and it decides
   which tables the metrics read. Name both roles in the handover: the builder role (builds and
   verifies metrics) and the agent user role, which needs SELECT on every table or view the
   published metrics read (narrow secure views where tables hold people, names or IP addresses;
   never PUBLIC), or the Cortex agent finds the metric but its SQL fails.
