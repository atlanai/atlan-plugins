# Metrics engine: contributor docs

The Python source lives in [`python/analytics-engine/src/`](../../python/analytics-engine/src/).
The Analytics plugin installs the engine from its lock. Gates, guardrails and runtime guides
stay in [`modules/metrics/engine/`](../../plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine/).
These contributor docs live outside the plugin.

| File | What it is |
|---|---|
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to change the engine |
| [getting-started.md](getting-started.md) | Running the engine on each source, step by step |
| [versioning.md](versioning.md) | How the engine and its plug packages are versioned |
| [design/](design/) | Sockets, plugs, writing a plug, declared models, threat model |
| [examples/plugs/](examples/plugs/) | Example plugs no runtime feature installs: `jsonl-trace`, `databricks-direct` |

The guides the skills and gates read at runtime stay with the engine, in its `docs/guides/`.
