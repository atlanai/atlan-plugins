# Retrieve released context, then reach the data

## Which run is selected

A run is selected when the caller passed its directory, or when the person refers to their
setup. It is also selected without being named when all of these hold: the working folder has
exactly one run (the `existing` list of `PROJECT location --workspace "<working-directory>"`), `PROJECT journey
status` shows it was kept on this machine or saved to Atlan Trident, and one of its metrics or
queries measures the question. A run saved to Atlan Trident still answers from the released
definitions, as below; selecting it gives the answer its card and its next question. Check this before writing any SQL of your own: the same question must not get one
number from the run and another from a fresh guess. With several runs, or none that measures
the question, continue with released context and say "None of the metrics kept on this machine
measures this, so I looked in Atlan Trident."

An answer from a selected run, given to the person, ends on the run's next question instead of a
`Next:` line, as the setup's [ready step 3](../../analytics-build/references/setup/ready.md)
says: `PROJECT question next`, asked as it is given, so the accuracy check and the dashboard stay
one pick away. A helper answering for an accuracy check ends with its JSON instead.

## Explicit local exploration

When the person selected Keep local and asks about that prepared local dataset, answer as
local exploration. Read the selected run's saved definitions, source evidence and execution
binding. Use its read-only `PROJECT execute` with a JSON request containing `sql`, separate
`parameters` and `limit`, and `answer` on the query that answers, as the Ask skill's step 4 says. Preserve the local definition's formula and filters, run fresh SQL,
and apply [explanation checks](answer-checks.md). When the run has no local database and its
checks ran on a warehouse, run the definition through the recorded warehouse query tool
instead. Label the answer "Sample data on this machine" for a local database, or "Local definition,
not yet saved to Atlan Trident" for a warehouse, and cite the local definition and check limitations. No sign-in or publication is needed.
Do not record an Atlan Trident receipt, claim team availability or call a local draft a released
definition. This explicit local route is never a fallback for a missing, withdrawn, rejected
or changed release. Requests for managed/team answers still follow the release path below.

## Released answers

The current harness owns authenticated Atlan calls. Every answer searches and reads fresh
released definitions; local drafts, search snippets and remembered setup answers are not
the definition source. No new agent or eval is required.

For a selected setup run, read `PROJECT status` for its workspace, release IDs and executor.
Search relevant metrics and saved queries in Atlan Trident, fetch complete `registry__get_artifact`
responses at a release, and retain the full definition and release metadata. Prioritize the
selected estate. Use saved queries for detail questions or when they already answer the request.

For a saved-query answer, run `PROJECT answer "<request.json>"`:

```json
{"readbacks": {"workspace_id": "workspace_example", "artifacts": ["complete MCP response objects"]},
 "artifact_id": "sql_query_example", "parameters": {}, "limit": 100,
 "answer": {"question": "<the person's question>", "metrics": ["<the saved query's name>"]}}
```

With `answer` and a selected run, the result hands over the answer card, as `PROJECT execute`
does; a plan for the warehouse names, in its `next`, the `visual answer` call that draws it once
its rows are back.

Replace the illustrative array with actual complete objects. The helper checks the released
revision against the setup receipt, uses its SQL, checks parameter names and selects execution:

- **SQLite or DuckDB:** converts Trident placeholders outside literals/comments into native
  bindings (`:name` or `$name`), executes read-only against the recorded database and returns
  fresh results.
- **Warehouse:** decides once how the inputs reach the recorded tool, by its recorded capability
  and each input's declared type, and returns `binding_mode`:

  | `binding_mode` | `status` | Do |
  |---|---|---|
  | `native` | `execute_in_host` | Send `sql` and pass `parameters` in the tool's `bind_field` |
  | `typed_literal` | `execute_in_host` | Send `sql` exactly as given; it already holds its checked inputs. Add `good_to_know` once per conversation, under **Good to know** |
  | `no_inputs` | `execute_in_host` | Send `sql` |
  | `held` | `held` | Send nothing. Say `say` |
  | `missing` | `needs_input` | Send nothing. Ask `ask`, once |

  This is a query plan, not an answer: report results only after the tool returns them. Never
  write a value into the SQL yourself, never convert placeholders by hand, and never pass free
  text into SQL. Only the helper writes a literal, and only a typed one.

Fill an input only from the person's question or their reply. Never from a check, a sample or
an earlier answer. A question that names no account gets `ask` ("Which account? ...") and
nothing runs. When the person gives an account name, resolve it to its ID with one read-only
lookup on the same table, through this same helper; where the tool takes finished SQL only,
`ask` asks for the ID instead, since a name is free text. A number from an earlier check is
never this answer, unless it is labelled with its time ("from today's 18:05 check") and the
live run was held.

Do not rewrite the released formula or change its dialect to fit a different connection.
A changed release requires source/check review and refreshed MCP receipts. Withdrawn,
rejected, incomplete or mismatched releases stop this path, with no head or local-draft fallback.

For a metric without a suitable saved query, use `PROJECT retrieved "<readbacks.json>"`, construct
SQL preserving the retrieved formula, joins, population, grain and mandatory filters, then
use the recorded local or warehouse executor. Check denominators, join multiplication,
truncation and date basis before answering. Say what could not be measured.
For explanations, exclusions or comparisons, apply [explanation checks](answer-checks.md)
to both saved-query and metric answers. Check all formula components before claiming an
excluded population changes nothing; an unchanged ranking does not establish an unchanged total.

For an ordinary question with no setup run, follow the Ask skill's released-context discovery
and connection steps directly. Do not require setup, a local receipt, local files or DuckDB.
The pure `retrieval.validate(payload)` and `retrieval.query_plan(request, execution)` functions
also support this case without a receipt; callers must supply actual fresh MCP responses.
They do not contact or authenticate to Atlan themselves.

Lead with the result and cite each metric or saved query under **Based on**, as a link to its
page ([definition links](definition-links.md)), never a bare artifact or release id. Retain executed SQL and bounded results; show SQL when asked.
Never claim success from a query plan or failed execution. If no relevant release exists,
say "Nothing saved for your setup measures this." and end with "Next: I can add a metric for it
to your setup. Say yes to start." Setup follow-ups do not silently fall back to an unmanaged
answer.
