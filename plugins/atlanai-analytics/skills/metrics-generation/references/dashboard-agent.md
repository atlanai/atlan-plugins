# Dashboard through the metrics module

All Power BI and Tableau projects, including local-only setup and demos, use the maintained
metrics module. Existing saved dashboard jobs stay readable as source evidence; new generation
or revisions use a new main-engine run. Keep identification, evidence and progress in
native chat. No additional MCP server is installed.

1. **Identify and capture.** Reuse the supplied original file when there is one. Keep the
   source URL, title and identity. Before connecting, starting sign-in or opening a
   browser, explain which service will be contacted, which report, model or data sources
   will be downloaded and why. Ask for that route unless the person already approved it.
   A pasted link identifies the report. It does not approve sign-in, probing a warehouse
   or switching routes. On decline, stop and accept a local export.
   - **Power BI link: the `powerbi-fabric` plug first.** It is the only route that brings
     the report and its semantic model together, so metrics stay tied to the visuals.
     One command, `ENGINE powerbi-report`, sets up the runtime's `powerbi` feature when
     missing, writes the settings (the report URL in `targets`, `with_model: true`), prepares,
     signs in as the person and fetches. Run it as a background command, then wait for it in the
     same turn, never in a terminal tab: see [the metrics module](metrics-engine.md#power-bi-from-a-report-link).
     The plug signs in through their own browser (authorization code with PKCE: single
     sign-on, nothing to copy) where one can open on this machine, and by device code where
     none can, such as an SSH or cloud session; `--sign-in` overrides it. A token or service principal already set in the environment is
     used without either.
   - **Browser capture: the fallback** when the plug cannot run (a session with no shell to
     run the command in, or a Viewer role that only permits browser downloads). Require
     approval for browser capture. Never use it to bypass a refusal. Follow
     [Power BI capture](dashboard/powerbi-capture.md). A browser route
     brings the report or the model, rarely both; name what is missing.
   - **Tableau link: the browser first.** The person needs no token. Through their signed-in
     browser, download the workbook (**Download > Tableau Workbook**) and every published data
     source it uses (**Download** on each), with the steps in the customer-access guide's
     browser route (`modules/metrics/engine/docs/guides/customer-access.md`). It needs an
     Explorer or Creator seat with download rights.
     Second, the `tableau-cloud` plug with a Personal Access Token: when the browser cannot
     be used, or a data source download is refused. The person creates the token in Tableau
     (My Account Settings) and keeps its secret out of chat and files, for example in the
     system keychain. Third, the plug with `TABLEAU_USERNAME` and `TABLEAU_PASSWORD`: Tableau
     Server, or a Tableau Cloud user without single sign-on or multi-factor authentication.
     A connected app or a supplied JWT already set in the environment is used as it is.
     Either way, take the workbook and every published data source it reads.
   - **A published data source that will not download** (its Download greyed out or refused)
     does not stop the build, and asks nothing yet. The workbook keeps its own copy of that
     data source's tables, joins and fields; only where the tables live is missing. Read it
     from the data source's page in the same browser: **Lineage**, then **Tables and Objects**
     lists each upstream table with its database. Only with permission to query that
     warehouse for these tables, find each table's schema
     with one metadata statement, then write `<data source name>.lineage.json` beside the
     staged workbook:

     ```json
     {"datasource": "<its name>", "connection": "snowflake", "database": "<DB>",
      "schema": "<SCHEMA>", "tables": ["<TABLE>", "<OTHER_SCHEMA>.<TABLE>"],
      "source": "Tableau lineage page, upstream tables, checked on the warehouse"}
     ```

     The reader rebuilds the data source from the workbook's copy and says so in its notes.
     Write only tables the lineage page lists and the warehouse reads. Ask the person only
     when there is no lineage page (the site has no Data Management) or a listed table does
     not read: then offer the token route, the data source's file from its owner, or building
     from the tables. Name what is missing, never the person's account, while another route
     still works.

   The existing dashboard helper may identify or inventory a Power BI download, and retain
   capture evidence. Its retired translator and card exporter are unavailable. A missing
   file is a named gap, not a reason to infer definitions from chart values.
2. **Reuse the interview.** Use the already selected workspace, purpose, table scope,
   warehouse connection and approval mode. Propose missing physical mappings from actual
   lineage. Ask only for unresolved choices. Auto mode applies to local steps. It never
   approves a new connection or sharing a plan.
3. **Run generation.** Follow [the metrics module](metrics-engine.md) with BI inputs and any
   selected history inputs, keeping original filters, security scope and source refresh
   evidence. The original reader/compiler produces SQL, and the assistant answers the
   original reviewed gates. Unsupported constructs remain named gaps. The module exports
   the existing context files; it makes no Atlan Trident calls.
4. **Check dashboard parity independently.** When exact source values are reachable, compare
   them against the generated SQL for the same filter, security and snapshot scope. Use
   `ENGINE parity-plan` and the private evidence contract in the metrics-module reference,
   then `ENGINE export --parity` to apply the existing result comparator. Store the query,
   both results and scope under the private engine run's `parity/`, separate from context.
   Missing references or different snapshots are unmeasured, not failed accuracy. Show
   "<passed> of <compared> match your dashboard's numbers. <N> couldn't be compared with it
   yet." The engine's SQL witness is a separate check.
   A genuine mismatch must be corrected or the metric held before saving; never relabel
   it as a snapshot gap. Do not feed reference result values into authored definitions.
5. **Publish.** Continue at metrics workflow section 4 and its existing publication contract.
   Review usable metrics, held items and evidence limitations. Preserve the existing
   create/revise/reuse behavior and release readbacks. Local export is not publication;
   an unreleased head is not released context. Record parity limitations with the published
   definitions through the adapter's extension fields, without rewriting the engine output.
6. **Build and evaluate.** Continue with agent setup and independent eval-set creation. Gold
   must be independently trusted, not the converter's SQL reused as its own answer key.
   Keep dashboard parity, engine verification and held-out answering accuracy separate.
   Missing independent gold or an isolated runner means Not run; never fabricate a score.
7. **Ask.** After actual save/release, use the existing ask skill with released definitions
   and fresh warehouse reads. Offer up to three questions supported by the usable context.
   A local-only project stays explicitly provisional. Unknown parity does not prevent a
   fresh warehouse answer; preserve its limitation and source cutoff.

Metrics-only requests stop after metric publication. They do not create an agent or eval set.
