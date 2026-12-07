# Stage 3: agent builder script, agent entry and key

Read with `SKILL.md`: `<run>`, `RENDER` and `STATUS` are defined there.

**Instructions first (the builder validates them before the final script).** The template holds
generic instructions: the opening is `intro_prose` (written from the use case, see 0.1 step 3), then the
configured names (workspace and its id, MCP server, `RUN_READONLY_SQL`), then the success
criterion and the fixed steps (search Trident metrics → read the definition → one SELECT → run
it → answer from its result; decline when nothing fits or the workspace is empty; stop on a
table the person can't read). `RENDER` the script, show the builder only the `instructions:`
block (orchestration and response) and ask for a yes or edits.

Start with one sentence on what the instructions are: the text the Cortex agent reads on every
question, deciding who it serves, where it looks, what it may run, when it declines and how it
answers. Then, beside each part, say what it is for and what the builder validates (they can't
validate what they don't know the purpose of):

| Part | What it is for | What to validate |
| --- | --- | --- |
| Opening (`intro_prose`, written by you from the use case) | Who your Cortex agent is and serves and which questions it takes; the fixed sentence after it declines what the workspace's definitions don't cover | The team, questions and any limit are theirs, it reads as natural prose in the team's language, and the scope is as wide or narrow as intended |
| Workspace name and id | The only place your Cortex agent looks for metrics | It's the workspace the metrics will be published to |
| Tools (MCP server, `RUN_READONLY_SQL`) | What your Cortex agent may call: Trident search and read only, one read-only query as the person asking | Read-only: no write tools named |
| Success criterion | The bar for an answer: a governed definition, a query it ran, both shown | That this is the bar the team wants |
| Steps 1–3 (find, read) | Answers come from published definitions, not your Cortex agent's own formulas | That answers should only come from published metrics |
| Decide / decline | When it picks between two metrics, asks one question, or declines (nothing fits, empty workspace) | The decline behaviour fits the team (this is where "nothing to decline" questions land) |
| Steps 4–6 (SQL, run, answer) | One query, the definition unchanged, numbers only from its result; stops when the person's role can't read a table | Nothing to change normally; the stop is what users see before data grants exist |
| Response | The answer format users see | Order and content (total first, definition, assumptions, SQL, artifact ids) |
| Model | Which model runs your Cortex agent; `auto` is the account default and can be a larger, costlier one | Keep `auto` or name a model |

Point out any filled sentence that reads badly and propose a fix. Edits to the opening: rewrite `intro_prose` (and `domain_text` if needed) and render again; edits to the steps change the agent later with
`ALTER AGENT … MODIFY LIVE VERSION SET SPECIFICATION` (never hand-edit the filled SQL). Only after
the yes is the rendered file the final script.

`RENDER <values> <skill>/templates/builder.sql`, then ask manual or automatic (Rules): the builder
runs the file in Snowsight as the builder role with no secondary roles, or you run
`snow sql -c <builder connection> -f <filled file>` after a yes. It stops unless the session is
the builder role with no secondary roles. Read the owner checks at the end: every object must
be owned by the builder role. Then `RENDER … role-tests.sql` and run it the same way (manual or automatic) and report each
negative test; any "ALLOWED" means a role is too broad: tell the admin.

Model: the template uses `model_text` (`auto` uses the account's default model, which can be
a larger, costlier one; name a model to control cost).

Then register the agent in Trident (after a yes): an agent entry in the workspace with the
agent's display name and a description naming the Snowflake agent
(`<agent_database>.<agent_schema>.<agent>`), its MCP server and the owning team (only these
facts and the use case; never wording copied from other entries in the workspace), through the
Atlan Trident plugin's agent-authoring skill (`atlanai:atlan-author-agents`) or Trident → Agents. Mint
its key into a private file outside any repository, one of two ways:
- **Trident (default):** the agent → Settings → Identity → Rotate API key. It is shown once; the
  person saves it into the file themselves.
- **`aireg`, optional:** only if `aireg --version` works and the person is signed in (`aireg auth
  list`). More than one registry signed in: ask which one (its account owns the entry) and pass
  `--registry <name>` on every call. Before creating, search the workspace for an agent entry of
  that name. After a yes, with a new file path that doesn't exist yet (umask 077; stdout discarded,
  stderr shown only through a filter that drops secret-looking lines, so errors stay visible):
  - a new entry and its key in one call: `aireg atlan api post /agent/v1/agents --input <agent.json>
    --output-file <file> --output-field identity` (agent.json: name, workspace_id, description;
    no secrets in it);
  - a key for an entry that already exists: `echo '{"credential_kind":"api_key"}' | aireg atlan api
    post /agent/v1/agents/<agent id>/identity/rotate --input - --output-file <file>`.
  The key goes straight into the file and is never shown. Rotate
  replaces any existing key: never run it on an agent whose key is in use without the person's yes.
  On a failure, search the registry again before retrying, so nothing is created twice.
  A "conflict" on create, with nothing found by the search, means an archived entry (for example
  from an earlier cleanup) still holds that name: the search doesn't show archived entries. Say
  so and propose a new name only, in the naming the session uses; never offer to restore,
  un-archive or delete the archived entry. Show the proposed name and wait for the person to
  confirm it or give their own; "use a new name" is not a confirmation of a specific name. Create
  only after that, then read the new entry back.
  Not installed: use the Trident way; don't install it for this.
Then record the agent id (not the key) in the
values file for cleanup, and the entry's name as `trident_agent_name_text`.

**Names must match.** If the Trident entry's name differs from `agent_display_text` (for example
after a name conflict), say so as part of this step: Snowsight and CoWork would show one name and
Trident another. Propose aligning Snowflake to the entry's name: the new `agent_display_text`
and an `intro_prose` rewritten with it (show the full new opening). After the person confirms
the wording, `RENDER <values> <skill>/templates/align-agent.sql` with the new values in a copy,
show what it changes (profile display name and the whole live specification, which differs
only in the opening; the agent, its grants and history stay) and ask. After a yes run it through
the builder connection, check the `SHOW AGENTS` profile, and only then write the new values to
the values file and `use-case.md` and log the step. If the person keeps different names, record
that in `use-case.md`.

Handoff: "agent ready" → agent users.
