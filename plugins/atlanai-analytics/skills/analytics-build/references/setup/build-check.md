# Setup stages 3 and 4: Build and Check

`PROJECT` is the helper named in [setup](../setup.md). Read this file on entering Build.

## 3. Build candidates

On fresh setup, complete [business focus and purpose](intent.md) before authoring. Reuse saved
answers on resume. Select the smallest useful source scope from those
answers. A specific business question prioritizes its required metric/query and first supported
answer; broader team preparation follows only within the requested scope. Existing publication,
retrieval and execution requirements still apply.

After intent, check connection readiness once when the requested outcome includes team reuse
or saving in Atlan Trident. Use a current-host `registry__list_workspaces` read and record success with
`PROJECT auth` `record_read` as [connection recovery](../auth-recovery.md) describes. A failed
read starts that host's recovery while independent local work continues. Do not mark the
workspace-listing task done until a read succeeds, and do not retry it at every authoring gate.
Local exploration and understanding-only requests do not need this sign-in step.

Use [local source procedures](../project.md#2-bind-data-once) to select an executor independently
of the input: an existing SQLite or DuckDB file, CSV preparation, or an existing read-only warehouse
through [connect](../../../source-survey/references/connect.md). No data connection is needed to preview definitions. Without
execution access, mark SQL untested and preserve source work.
All sources, including the demos and local-only files, use [the metrics engine](../../../metrics-generation/references/metrics-engine.md).
For CSVs, initialize or reuse its pinned runtime, then use that runtime's Python with
`PROJECT prepare` to create a new `.sqlite` database named after its schema. Bind that file, or
an existing SQLite or DuckDB file. With past queries in scope, run `PROJECT history`. Then, for
any local database, write the engine's configuration with `PROJECT engine-config` and a request
file `{"sources": "all"}` or `{"sources": "dashboard"}`, adding `"bi": "<path>"` (relative to
the surveyed folder) when the survey found more than one dashboard file. It configures
`local-files` with the dashboard, the cleaned history and the bound database, takes the dialect
from the binding, and names the history's tables as the engine reads them. It prints `config`
and `engine_run`. Do not write it by hand; only a Power BI project folder (TMDL) is configured
as [the metrics module](../../../metrics-generation/references/metrics-engine.md) describes. When the engine has no compatible SQL-check plug, retain
parse-only evidence and run exact local checks separately.
Do not create a second authoring path because an executor is unavailable.

Reuse the existing survey, scope, business focus and interview answers. Prepare one engine
run under this setup run. Advance through its maintained gates for the complete selected
collection. At X3, continue without an extra user decision: a demo selected its sources,
and own data chose its use cases in step 3. Author all scoped
cards using the returned instructions and continue through the remaining gates. Gate answers
are the assistant's work, not customer choices. After each gate, show what that step
produced with `PROJECT visual next`; the side page shows what it has made. Do not stop for a single-card preview or request permission to
generate the remaining already-selected context.

After completion, export into a fresh `engine-export/` and install the unchanged metric,
query, link, source-receipt and publication-hold files into this run's context as the engine
procedure describes. Source/scope changes require a new engine run. Unsupported items remain
held. No by-hand, legacy-shape or demo-only fallback is available.
After export, select a relevant completed candidate with `PROJECT journey select
--focus <exact-identity>` so review and ready moments reflect the business focus.

After each gate, run `PROJECT visual next` (the engine's result names it) and show what it
prints, again while it says more is due: each chip is what that step produced. The side page
shows the progress. Review the collection after its checks, using
[the presentation flow](presentation.md). Keep Build as the stage while work remains.

## 4. Check the actual revisions

Run `PROJECT check` for local structural validation. It requires no workspace and reports
`schema_checked`, not certification or execution. Use `PROJECT check-query "<request.json>"`
with a candidate `name` and separate `parameters` to execute a saved query's exact SQL on the bound SQLite or DuckDB file. Checks
for metrics use `PROJECT check-metric` with `name`, `example_index` (zero-based) and parameters.
It executes that exact authored SQL example and the calculation composed from the card's
formula, source and mandatory filters, including an empty-population probe. Its `rows` are the
metric's value; `example` holds the authored example's rows, which may be filtered. Both must run;
fix invalid column scope or bindings on the card and rerun. The local helper batches these statements in one bounded worker, retaining each statement's
read-only validation, table scope, parameter bindings, schema check and separate result.
The evidence records example and composition separately. Neither establishes source equivalence or dashboard parity; compare
the source calculation and relevant edge cases separately.
Run `check-query` on every saved query and `check-metric` on every metric: a query left at
`schema_checked` has not run. On local data, `PROJECT check-all` runs them all in one call and names each that failed; run
it, never a script of your own around the single checks. Their request files are `{"name": "<query>", "parameters": {}}`
and `{"name": "<metric>", "example_index": 0, "parameters": {}}`.
For a metric with no dimensions, the check looks for a second row and holds the metric if it
finds one. For a trusted reference for the same filters and period, include `expected_value`
and, if needed, `expected_tolerance` in the check request. For a warehouse check request at
least two rows and keep the reference with the recorded result.

Both types of checks
are bound to definition hashes. On a warehouse the same commands answer `run_on_warehouse` with
the statement to run: run it with the recorded read-only tool, then send the same request again
with `"result": {"rows": [...]}` or `"result": {"error": "<why>"}`, which records it bound to the
definition it checked and the `binding` it ran with. Send the statement as its `binding` says:
`native`, its `parameters` in the tool's `bind_field`; `typed_literal`, the SQL exactly as given.
A check whose inputs cannot reach the tool safely answers `held`: run nothing for it, never
paste its values into the SQL, and report it as needing review ("3 of 20 need your review: your
warehouse tool can't take their inputs safely, so they weren't run."). It is never recorded as
tested. Test representative parameters, excluded populations
and empty denominators. Never treat one parameter sample as exhaustive coverage.
When showing an early local answer or explaining excluded rows, apply
[explanation checks](../../../analytics-ask/references/answer-checks.md). Account for every formula component, including
revenue on rows with no costs; distinguish an unchanged top result from an unchanged total.
Failed items remain held while usable items continue. Source/scope changes archive previous
candidate files and clear publication receipts; re-author/reconcile before continuing.

**Compare with the source, for every metric that has one.** A metric that came from a report
tile is compared with that tile's own statement, run on the same warehouse and the same
filters, not only the representative one. Record each as matching, or as a difference with
its size and the reason, and show the count in the review ("9 of 10 match your report; 1
needs your review"). A difference is news for the person, never something to smooth over. When a
chat SQL tool is the executor, send the comparisons together where the host allows it.

**Say how much of the population the numbers cover.** When a metric counts only rows that
carry some value (a score, an owner, a pod), run one statement for how many rows lack it and
put that in the review as a check result: "212 of 292 accounts have no score yet, so the
tiers cover 80." A gap first seen in a dashboard footer was found too late.

**The pages picked are the selection.** Every page the engine keeps is in scope, so every
statement it compiles is part of the collection and is answered at each gate in full. Never
edit, trim or copy the report file to shrink a run: the pages are recorded with `ENGINE pages`,
as [the dashboard branch](dashboard-flow.md) says, and the engine leaves the rest out.

The engine's X3 whole-card review and later consistency checks own semantic review for the
full collection. Repair source bindings, descriptions, grain or dimensions in that same run;
then revalidate, export and rerun checks on changed revisions. SQL execution alone is not
semantic review or dashboard parity.

Save progress and candidate evidence at meaningful phase changes, then refresh
[the checklist](checklist.md) from `PROJECT checklist`.

**After the checks, in the discovery branch only**, and before the save question:
[offer a dashboard](intent.md), once, when none was part of this build. Adding one starts a
new engine run with the dashboard as a source, as any source change does.
