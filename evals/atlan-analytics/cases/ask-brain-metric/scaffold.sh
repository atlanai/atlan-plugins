#!/usr/bin/env bash
# The index aireg's Atlan adapter writes on a Brain sync, in the run's own temporary HOME: the person's Brain holds
# OTP D15, which the semantic search ranks eighth for an on-time question, at its release, and Load factor.
set -euo pipefail
index="$HOME/.aireg/adapters/atlan/brain/metrics"
mkdir -p "$index"
cat > "$index/indigo.json" <<'JSON'
{
  "version": 1,
  "registry": "indigo",
  "origin": "https://indigo.example",
  "revision": "rev-eval-1",
  "synced_at": "2026-11-30T12:00:00.000Z",
  "metrics": [
    {"id": "metric_01evalm07", "name": "Load factor", "description": "Seats sold over seats offered on scheduled departures.", "release": "rel_01evalm07", "from": ["workspace_01evalindigo"]},
    {"id": "metric_01evalm08", "name": "OTP D15", "description": "Departure punctuality: share of scheduled departures that leave within 15 minutes of schedule.", "release": "rel_01evalm08", "from": ["workspace_01evalindigo"]}
  ]
}
JSON
