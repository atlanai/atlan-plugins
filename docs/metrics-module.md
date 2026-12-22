# Metrics module

Analytics owns the metrics engine source in `python/analytics-engine/src/`. The plugin
installs it as `atlan-analytics-engine` from its lock. Gates, guardrails and runtime guides
stay under the `metrics-generation` skill.

```text
plugins/atlanai-analytics/skills/metrics-generation/
  SKILL.md
  scripts/analytics_agent.py      the dispatcher (ENGINE)
  modules/
    workflow.py
    metrics/
      module.json
      bundled_engine.py
      driver.py
      worker.py
      export.py
      validation.py
      host/                       copies of the helpers and schema the host reads
      engine/
        AGENT_GUARDRAILS.md
        gates/
        docs/guides/               the guides the skills and gates read at runtime
python/analytics-engine/src/
  metrics_agent/                   engine, schemas, policy and regression corpus
  metrics_agent_*/                 connectors
  eval_builder/                     eval engine
```

The engine's contributor docs (design, getting started, versioning, CONTRIBUTING) and the
example plugs no feature installs live in [`docs/metrics-engine/`](metrics-engine/README.md),
outside the plugin folder: the repository keeps them, and the plugin does not ship them. The
Claude plugin directory holds a plugin of more than 512 files for review (`make check` checks it).

## Ownership and extension

Edit the engine, readers, input plugs, gate instructions, schemas, policy and regression corpus
in this tree. All source and test changes are reviewed and released with Analytics.

Register each connector, BI reader and artifact in `python/analytics-engine/src/metrics_agent/_bundled.py`.
The worker exposes only the selected connector registrations to the engine.
The worker and its child stages use the same isolated Python interpreter.

The plugin root contains `pyproject.toml` and `uv.lock`. Setup records the selected features,
the locked wheel hash and the hashes of the retained engine files. Each invocation checks the
receipt and uses local Python 3.11, 3.12 or 3.13 with `uv`. The worker checks the installed Python
files against the wheel's RECORD hashes. After a plugin update, the first
invocation of a tool the person approved at setup downloads its newly locked wheels, and a
failed download is tried again at the next one. Every other invocation is offline. The cache survives invocations, while the interpreter path does not.
An existing run with a different digest requires migration. A new demo can use a separate
folder and leaves the existing run intact.

After reviewing a dependency change, update the plugin manifest and the CI pins in
`engine/constraints.txt`. Run `python3 tools/lock_metrics_runtime.py --exclude-newer YYYY-MM-DD`
using a cutoff at least seven days old. The release pull request pins the engine wheel directly from this
repository's GitHub release. The cutoff applies to packages from PyPI. To verify a lock,
run `python3 tools/lock_metrics_runtime.py --keep-recorded-cutoff`: a current one stays unchanged.

## Customer flow

The plugin owns the interview, customer progress and selected Atlan Trident workspace. It reuses
known source, dialect and connection information. Read the selected asset and generated files
as task steps, without asking conversational permission for each read. Stage a browser
download once into the project's source folder; use that copy for inventory and processing.
Host filesystem controls still apply and may show their own access prompt.

Packaged-runtime initialization is an ordinary task step. The plugin does not add permission
bypass flags, change sandbox settings or create new MCP connections automatically.

Resolve the destination once. A request to save metrics in a chosen Atlan workspace authorizes
in-scope creates and their source links. Show the checked plan as progress and continue, rather
than asking for another publish confirmation. Explicit draft/preview requests defer writes.
Manual review, unknown targets, changed source scope and unauthorized revisions remain decision
points. The shared authorization helper evaluates this scope and makes no Trident calls.

## Execution and publication

The dispatcher runs the module's original runner and authored validators. At a judgment gate,
it returns instruction, prompt and answer paths to the current assistant. The assistant authors
an answer and resumes through the same validator. It never asks the customer to answer a gate.
No engine stage calls a model API or requests a model key.

This is the only generation path for demos, local files, dashboards and complete builds.
The engine builds and validates the whole selected collection in one continuous run. X3
and all later gates remain mandatory; customer choices do not interrupt generation between
cards. Review the completed collection before destination and publication decisions.

The retired shape miner, manual candidate/card-review pipeline and standalone dashboard
SQL/card generator have been removed. `context_contracts.py` retains shared Trident
contracts, privacy, history intake and reconciliation only. Source inventory and legacy
readback remain available; generating a revision requires a main-engine run.

Engine runs use publish: [files] and no observers. Export checks completion hashes and the
output privacy boundary, preserves the metric execution fields, and projects metrics.json,
queries.json and links.json. Actual producer attribution is recorded during generation and
carried into Trident provenance. Failed independent parity holds affected metrics and links.

The existing Trident publisher owns create/revise/reuse, ETags, idempotency, batching and
release readbacks. Its transport is unchanged. A task-scoped authorization record avoids
duplicate conversational prompts without granting host permissions or overriding release policy.

## Development checks

Run make check and make validate at the repository root. The standard suite covers source
identity, workflow authorization, projection fidelity and variant packaging. Runtime acceptance
adds synthetic source staging, every authored gate, resume, producer provenance, publication
planning and independent parity. It makes no model or Trident calls.

Choose a fresh private directory for runtime acceptance. The target records its own runtime.
Only the two connector conformance tests need the extra packages in
`tools/tests/analytics-conformance.txt`. They stay outside the plugin.

```sh
make test-metrics-runtime METRICS_RUNTIME=/absolute/private/runtime
```

The ported engine test suite and its generated fixtures are omitted from this repository.
Plugin-level regression tests and runtime acceptance remain in tools/tests. Maintain those
checks with behavior changes; the source plugs and their common socket contracts remain intact.

Python 3.11 to 3.13 on macOS, Linux and Windows are supported by the current runtime. Live model behavior
evals and external warehouse checks are separate from the offline suite. Never use eval gold
as metric-generation context.

## Structured publication holds

The adapter reads the completed C4 report, whose compiler_review warnings identify SQL the
reviewer called wrong. C4 has already matched findings to the current compile, so a stale
finding on replaced SQL does not become a publication hold. The completion receipt binds the
report alongside the verified layer and metric artifacts. Missing warehouse access, a
parse-only label and review prose do not by themselves hold an item.

Export writes publication-holds.json against those completed output hashes. Each held query
has its query ID, source ID, SQL digest, status, reason and review detail. Metrics derived
from a held query and dependent metrics are held too. Their sources and links are excluded
from the publishable files. Independent parity failures continue to create holds.

CONTEXT check, task authorization and the resumable publisher enforce the same manifest. A held
item or link reintroduced after export is refused. The publisher checks again before returning
a call, and a changed manifest invalidates the reviewed plan. Trident transport is unchanged.

Repair rejected SQL through the engine's gates, advance and export into a fresh context. Never
remove a hold by changing descriptions, editing the manifest or deleting evidence. A completed
older run with a C4 report needs an advance to bind that report before a new export. Existing
unstructured engine contexts must be exported again; legacy hand-authored contexts keep their
existing path. Held-only runs stop with their reasons and make no publication calls.


Required member selections are checked against the completed source units and SQL independently
of review severity. An uncaptured selection or an unproved SQL restriction creates a
required_filter_missing hold. A reader-declared per-member variant may remain eligible when
its SQL groups by every required source key. Ordinary optional blank filters do not create
member requirements. Source-unit evidence is bound into the completion receipt alongside C4.
After updating the engine instructions, start a new run with the new runtime; resume older
runs with their original plugin/runtime before exporting their evidence.


## Stable source identity and current eligibility

Source staging accepts a stable source-system key through --source-id. It names the captured
asset from that key while preserving its format, custody sidecar and immutable content hashes.
The download filename can change and the same report keeps its reader identities. Different
source keys remain distinct, and changed bytes require a new capture directory. Local files
without a source-system identity retain their existing filename behavior; do not infer identity
by stripping browser suffixes. Report titles remain display context, not identity keys.

Format 2 publication manifests record eligibility check versions. All publication entry points
refuse older or incomplete check sets even when their manifest digest is internally consistent.
Rerun with the current plugin/runtime from the selected source, preserving the user's answers.
The source-stage contracts and Trident transport remain unchanged.

X3 rejects nested aggregates in one query scope, aggregate/window expressions in row filters
and windows inside aggregates. Separate subqueries and valid grouped window calculations are
accepted. Export repeats aggregation validation so older invalid card layers cannot obtain
current eligibility evidence. Focused synthetic tests cover rejection, repair, stable reader
identities across renamed downloads and outdated publication contexts. Warehouse execution
and independent parity remain separate checks.

## Interactive connector sign-in

Run preparation and advancement with a real host terminal when Power BI or Snowflake needs
a device code, browser sign-in or terminal MFA. The wrapper relays prompts immediately and
keeps stdout reserved for its JSON response. Interactive operations time out after 15 minutes.
Unattended Power BI runs still require environment credentials. Tableau's native environment
credential routes do not use interactive terminal sign-in. Never paste credentials into chat.

## Native Snowflake history

The Snowflake input defaults to native Account Usage when no shape table is selected. It
aggregates successful SELECTs over a bounded window, preserving exact SQL and session
database/schema, with execution counts, distinct-user counts and a representative query ID.
The core keeps session schemas distinct when folding common history records. User names are
not exported. The package policy defaults to 90 days and 5,000 SQL/context groups; overflow
blocks before any partial result is admitted. The existing shape-table route remains available.
Absolute run window dates make the interval reproducible; the UTC end bound is exclusive.

## Maintained Databricks input

The optional Databricks feature installs `packages/metrics-agent-databricks`, supporting
browser OAuth, environment tokens, legacy connection DSNs, native workspace-scoped history,
Unity Catalog column metadata and read-only SQL verification. No new third-party dependency
is added: the existing constrained SQL connector is reused. The SQL-only example remains
separate for compatibility. History masking, missing namespace context and overflow block
explicitly; no historical catalog/schema is guessed. Existing Trident publication is unchanged.
