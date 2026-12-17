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

Each release is built from the tag `analytics-engine-v<version>` in this repository by GitHub
Actions, with trusted publishing and build attestations. A version is never re-uploaded: a fix is
a new version, and the plugin moves its pin and lock to it.

Licensed under [Apache-2.0](LICENSE).
