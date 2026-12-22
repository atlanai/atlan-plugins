# atlan-analytics-engine

The Python engines behind the [Analytics Agent](../../plugins/atlanai-analytics) plugin: the
metrics engine (`metrics_agent`), its connectors (`metrics_agent_databricks`,
`metrics_agent_postgres`, `metrics_agent_powerbi`, `metrics_agent_snowflake`,
`metrics_agent_tableau`) and the eval builder (`eval_builder`).

The plugin installs this package during its own setup, pinned to one version in its
`pyproject.toml` and to one hash in its `uv.lock`, and runs it offline from uv's cache. It is not
meant to be installed or imported on its own.

The instructions the agent reads (skills, gate files, guardrails) stay in the plugin. This
package holds Python code and the data files that code reads: schemas, policies and the BI
compiler's rule tables and regression corpus.

## Releases

After an engine change merges and CI passes on main, GitHub Actions builds the wheel and source
archive, checks them against git and publishes both on this repository's GitHub release
`analytics-engine-v<version>`, with their SHA-256 sums. The next release pull request moves the
plugin's pin to that wheel.

Licensed under [Apache-2.0](LICENSE).
