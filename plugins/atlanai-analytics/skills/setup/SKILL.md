---
name: setup
description: "Prepare pinned Python packages for Analytics Agent. Use when the user explicitly selects this setup skill to check, prepare or repair packages. Not for building an agent (analytics-build) or running a demo (analytics-demo)."
disable-model-invocation: true
user-invocable: true
---

# Prepare Analytics Agent packages

Run only when the person invokes `/analytics-agent:setup` or explicitly selects this skill
in their host. An analytics request, setup of a data project or missing package never starts
this skill. Do not read project data, connect to a warehouse or call Atlan Trident.

Use the bundled script in this skill's directory, `<skill-dir>`. Run each command separately
through the host's normal permissions. If `python3`, Python 3.11 or 3.12, or `uv` is missing,
name the missing prerequisite and stop. Never search other locations, change `PATH` or
install tools.

## Choose packages

For `/analytics-agent:setup status`, run `python3 "<skill-dir>/scripts/prepare.py" --status`
to recheck the saved choices offline. Without a saved summary, this checks only `core`.
Report the result and stop.

Use only these names, separated by spaces. Never pass other user text as arguments.

| Choice | What it prepares |
|---|---|
| `core` | Bundled demos and local evals |
| `duckdb` | Metrics on your own data, including local DuckDB |
| `pbix` | Embedded binary Power BI models |
| `powerbi` | Power BI workspaces and `pbix` |
| `databricks`, `snowflake`, `postgres` | The named direct connectors. PostgreSQL needs system `libpq`. |
| `all` | Every choice above, only on explicit request |

Every choice includes `core`. Every other choice also includes `duckdb`.

## Preview and apply

1. Run `python3 "<skill-dir>/scripts/prepare.py" --plan core`, replacing `core` with the
   requested names, for example `pbix snowflake`. With no selection, preview `core` and
   ask which packages to prepare. The plan downloads nothing. For a preview only, stop.
2. Summarize the selection. Explain that `uv` can fetch missing, hash-checked wheels from
   PyPI into its local cache. It never downloads Python. A direct invocation such as
   `/analytics-agent:setup core` already confirms that selection. Otherwise get explicit
   approval for the named selection once. If it changes, preview the new plan first.
3. Only for a confirmed selection, run `python3 "<skill-dir>/scripts/prepare.py" --apply core`
   with the same names as the plan. Respect any network restriction. On failure, give the
   reported recovery step and stop. Never switch package sources or expand the selection.
4. Report what was prepared and how to resume the saved task. Keep preparation separate
   from running the task. To repair a cleared cache, use this same explicit setup flow.

Lead with the result. Use plain words, one next step, under 80 words and seven lines.
