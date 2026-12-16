# Through a CLI

Follow step 3 of `connect.md` first. For a standalone check, use the explicitly approved
profile for this call only. Do not read or create a project record. For a build, use the
approved profile in `warehouse.profile`. Use the read-only statements in `warehouses.md`.

- **Snowflake:** `snow sql -c <connection> --format json -q "<statement>"`. The check is
  `SELECT 1`.
- **Databricks:** the Statement Execution API through the CLI:
  `databricks api post /api/2.0/sql/statements -p <profile> --json '{"warehouse_id": "<id>",
  "statement": "<statement>", "wait_timeout": "50s", "format": "JSON_ARRAY", "disposition":
  "INLINE"}'`. Use the chosen warehouse id. If missing, ask for it.
  Poll a `PENDING` statement with
  `databricks api get /api/2.0/sql/statements/<statement_id> -p <profile>`.

For the history pull, redirect the output to `<context-dir>/querylog.raw.json`, then run
`CONTEXT querylog <context-dir>/querylog.raw.json <context-dir>/querylog.jsonl`. It prints counts,
never the rows.
