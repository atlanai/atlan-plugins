# Setup stages 1 and 2: Inspect and Scope

`PROJECT` is the helper named in [setup](../../analytics-build/references/setup.md). Read this file on entering Inspect.

## 1. Inspect what is available

Reuse the supplied source and the selected run. Without a run, use the helper's `location`
command with `--workspace "<working-directory>"`. An explicit `--run-dir` wins. A configured,
permitted cache can be supplied as `--permitted-cache`. Only when the host already permits it,
`--home-permitted` selects `~/.atlan/analytics/runs/<opaque-id>/`. Otherwise the default is a
private `.atlan-analytics/<opaque-id>/` in the current workspace. The resolver creates nothing.
Preserve existing run locations. Do not change host permissions or read credential config.
Use only the selected sources. State the service and data before an external read.
Ask first before any command that may start sign-in, or a change of account, route or
scope. Only the person can make those choices. A calling flow handles any missing choice.

- **Repository link:** reuse a matching local checkout, or clone the exact requested repo into
  an unused working directory using existing Git authentication. Do not execute its setup scripts.
- **Folder or supported file:** run `PROJECT survey "<absolute-path>"`. Read supplied files in
  place. The survey includes model files, HTML dashboards, query history, SQL and local data.
- **Report/web link:** inspect lightweight metadata through the existing authorized host tools.
  A visible chart is evidence, not its missing SQL. Obtain a supported export when necessary;
  if definitions are unavailable, hold that coverage with one specific next step.
- **A BI service link whose model holds the measures** (a Power BI report, a Tableau
  workbook): the measure formulas are in the model, not on the page. A page read or a
  metadata query (`INFO.VIEW.MEASURES`) returns names without expressions for most roles.
  Use the selected route for the definition files:
  1. the engine's own reader for that service (`powerbi`, `tableau` features), signed in as
     the person: for Power BI the `powerbi-fabric` plug with `with_model: true`, which signs in
     through the person's browser (PKCE) where one can open, else by device code, as
     [Power BI service inputs](../../metrics-generation/modules/metrics/engine/docs/guides/power-bi-service-inputs.md) says.
     It is the only route that brings the report and the model together; every route below
     brings one of them, so name the other as a gap;
  2. the service's definition export through the person's signed-in session (Power BI's
     item definition, TMDL format: the model without the report), saved as a file into the
     run's `sources/` folder by one announced download, then `ENGINE stage-input`;
  3. a supported export the person downloads (`.pbix`, `.pbip`, `.twbx`). A Power BI
     "live connection" `.pbix` holds the report and no model, so the run leaves it out; a
     "report and data" `.pbix` holds both, copies the rows to disk and needs the runtime's `pbix`
     feature. Ask first: "This file holds your report's data as well. Reading it copies those
     rows to this machine. Go ahead?"

  For a **Tableau workbook link**, the available routes are (1) the person's signed-in browser downloads the workbook and every
  published data source it uses; (2) the `tableau-cloud` plug with a Personal Access Token
  the person created; (3) the plug with `TABLEAU_USERNAME` and `TABLEAU_PASSWORD`. A published
  data source that will not download can be located with approval via its lineage page, as
  [the dashboard routes](../../metrics-generation/references/dashboard-agent.md) say. Only one that neither route reaches leaves its sheets without SQL: say "Your
  workbook uses data sources I couldn't locate: <names>. Sheets that use them have no SQL yet."

  Never carry a definition through chat or page text: page readers cap output and collapse
  whitespace, so a copied model differs from the original. Check any staged file against the
  service's copy (size or hash) before surveying it.

For downloads, announce the necessary acquisition once: "To read your dashboard's formulas, I'll
download its definition file once, into a private folder here." A request to use the source covers
necessary acquisition within its scope. Respect host and provider permissions and ask
before starting sign-in. If a page-only request needs a broader full-model download,
ask "You asked about one page, but its formulas are only in the full model file. Can I download
the whole model?" and resolve the missing scope authorization first. Never export more
data simply to obtain page names. If decoding requires a full authorized export, acquire it
once, list pages, then select scope before expensive authoring or checks.

`PROJECT acquisition "<request.json>"` takes `url`, `revision` and `access_scope`. It checks
the local receipt and file hash. `reused` supplies the matching path; `needs_download` names a
run-local acquisitions directory. Use existing authorized host tools to download there, then
repeat with `file` to record the receipt. No helper fetches a URL or stores signed URLs or
credentials. Without a trustworthy revision/access scope, do not claim cross-session cache
validity. Local files are never copied merely to use this cache. Keep run files private and
clean up only explicitly selected owned outputs, never source files.

Settle whether each source can be built from before returning, as the skill's `readiness`
section defines it: the tables a report reads must resolve in a reachable warehouse or a bound
local database. Return that with the inventory, so no use-case question is asked about a
source that cannot be built.

Before authoring, give a short business summary: observed source types and subject, what
the project appears to be about, and two or three analyses those sources could support.
Explain how the sources complement each other; counts alone do not show understanding.
Keep this summary with the first native question, not only in collapsible commentary.
Distinguish inputs as sample data, ready to use, needs your review, held back or only partly
read; keep filenames
and diagnostics in details. Models provide declared definitions; relevant query
history adds actual query patterns, dimensions, joins and missing measures. A data extract is
an executor/schema source, not a replacement for available history. Use released workspace context only for an
approved Atlan lookup.

Refresh [the checklist](../../analytics-build/references/setup/checklist.md) so the survey step shows its source count before the build starts.
The caller owns the conversation: `analytics-build` asks its opening questions before any
data is read, and asks which use cases to build before authoring. Use the domain the caller
passed to select relevant source coverage.

When the survey exposes a declared measure relevant to that focus, show it after the intent
checkpoint and before generation: its actual name, calculation, source and known population. Label it "Found in your
sources. No SQL written or tested yet." where appropriate. Missing lineage is
an explicit limit, not a guessed table mapping. This first look does not certify a candidate,
replace the engine's authored gates or satisfy the later checked publication preview.

When the supplied schema shows a table with measure-name and SQL columns, such as a
`DIM_MEASURE` with `MEASURE_NAME` and `EXACT_SQL`, offer it as a governed metric catalogue
before query history. Confirm who owns the definitions and whether that SQL already applies
the required filters. For Snowflake, set `settings.snowflake-direct.metric_catalogue` to the
confirmed fully qualified table and include `snowflake-direct` in `inputs.bi`. A local
`DIM_MEASURE.csv` or a `.metric-catalogue.csv` or `.metric-catalogue.json` extract can be
surveyed as a model source.

## 2. Scope the report and evidence

**Order the sources first (`plan`).** Return the sources to build from as one short list, in
this order, each with what it adds and its scope:

| Order | Source | What it adds |
| --- | --- | --- |
| 1 | Dashboards and models | The rules your team already agreed on: measures, filters, joins |
| 2 | Past queries | What people actually ask: the breakdowns and measures the dashboards miss |
| 3 | Table definitions | Columns and types, so every rule can be tested |

Leave out a level that has no buildable source, and say so in one clause, such as "No
dashboard here, so this starts from past queries." The caller shows
this list and decides whether to ask about it. A report is scoped whole, with
`pages: ["all"]`, unless the person narrowed it in their own words. Only requested query history is scoped
to the tables the report's measures are computed on, never the whole warehouse; leave out a
shared lookup table (accounts, users, dates) when it alone would match most of the history.

For parsed Power BI inventories, run `PROJECT scope "<selection.json>"` with `source_id` and
optional `pages` (exact IDs or unique labels). `pages: ["all"]` selects ordinary visible pages;
repeat for each selected report in a folder; scopes are retained by source ID.
hidden, tooltip and drill-through pages are listed separately and can be selected explicitly.
For one page, state the selection without a picker. Honor a named page or page-specific URL.
Otherwise state the All default and allow a narrower selection before authoring. Do not ask
the person to re-select a page already supplied. BIM/model-only exports have measure scope.

The helper retains report/page/visual contexts separately, deduplicates base measures and
includes referenced supporting measures. It holds unresolved references; never expand to the
entire model to hide a missing reference. Confirm implicit aggregations, dynamic field
parameters and unsupported layouts through the source reader. All does not merge different
pages' filters into one metric. Preserve each scoped variant as context or a saved query.

Map selected semantic tables to evidenced physical relations. Supply `history_tables` in
the scope request when narrowing history; the helper refuses unscoped mining after an explicit
page selection. Review broader joins separately. For other formats use the same scope rules
with [source readers](../../metrics-generation/references/metrics/sources.md), retaining held coverage instead of inventing a parser.
