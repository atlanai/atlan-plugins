# Read the metrics in the person's Brain

Read at step 2 of the ask, before any search, and for a dashboard of "my metrics" or "my
Brain". Only where the host reads files on the person's own computer (Claude Code, Codex,
Cursor, a desktop session); anywhere else, skip this step and say nothing about it.

## Read the index

Atlan Trident's CLI, `aireg`, writes the metrics a person's Brain holds each time the Brain
syncs: one file per Atlan registry set up on the computer, and only while that Brain holds a
metric. Read every file in that folder, and nothing else on the machine. With a shell, in one
command:

```
cat "${AIREG_HOME:-$HOME/.aireg}"/adapters/atlan/brain/metrics/*.json 2>/dev/null
```

With only a file tool, read the `*.json` files in `~/.aireg/adapters/atlan/brain/metrics/`.

No file is normal (no Brain, or no metric in it): search as the skill says, and say nothing
about the Brain. Never write to these files, and never look for them anywhere else.

Each file reads `{"version": 1, "registry", "origin", "synced_at", "metrics": [{"id", "name",
"description", "release", "from"}]}`. Skip a file whose `version` is not 1 and a metric with no
`id`; any field but those two may be missing, and unknown fields are ignored. `name` is a
display name. The file holds no definition: read it live, below. When several files hold
metrics and this conversation already knows the organization the session is signed in to, use
the file whose `origin` is that organization's Atlan URL; otherwise use them all.

## Pick and read one

A Brain metric is the first candidate when its `name` or `description` measures what the
question asks, by the skill's **A hit is a candidate** rule. Read its definition as the
session's first call, through `mcp__call_read_tool`:

```
registry__get_artifact { "artifact_id": "<its id>", "release_id": "<its release>" }
```

With no `release`, send `"channel": "latest"` in its place. Never read a head. If the
definition does not measure the question, or the read is refused or not found (a Brain from
another organization, a withdrawn release), search as the skill says, unchanged. Otherwise
skip both searches and go on with this metric: its `workspace_id`, `version_id` and release
come back with it.

In **Based on**, end that metric's line with "from your Brain".

## A dashboard of the Brain's metrics

Each metric in the index is a tile, in the index's order, at most 8; say how many were left
out. Read their definitions together, one `registry__get_artifact` each as above, in one
`mcp__call_read_tools` call when listed, and leave out a metric whose read fails. Then run
each through steps 3 and 4 of the ask, as every tile is. With no file,
say "I can't see your Brain's metrics on this computer." and build from the metrics this
conversation used.
