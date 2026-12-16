# Phase A golden capture

Run the capture from this checkout with the prefilled `.phase-a/uv-cache`, the system interpreters, and a working offline `uv run`. The original baseline starts at `6f07c3a`. The harness drives the shipped helper commands in temporary folders. It leaves the plugin checkout and original wheel cache as the source for later runs.

## Capture and compare

Run `python3 -B tools/tests/phase_a_golden.py selftest` to check the harness without a capture.

Run two fresh captures before recording a baseline. A capture exits nonzero if any required step failed. Independent groups and substeps still run, and the command logs and failure summary are written before exit.

```sh
phase_a_runs=$(mktemp -d /private/tmp/phase-a-baseline.XXXXXXXX)
python3 -B tools/tests/phase_a_golden.py capture "$phase_a_runs/run1" --keep-project "$phase_a_runs/fixit-project"
python3 -B tools/tests/phase_a_golden.py capture "$phase_a_runs/run2" --answers "$phase_a_runs/run1/answers"
python3 -B tools/tests/phase_a_golden.py compare "$phase_a_runs/run1" "$phase_a_runs/run2" --report "$phase_a_runs/comparison.json"
```

`--keep-project` builds the Codex demo directly in the named directory so its database binding and project paths stay usable. Keep that folder locally for the upgrade check. The baseline holds masked text, inventory, receipts and database hashes.

Use `--only static,setup,demo-claude-desktop,demo-codex,own-data,connectors,offline,tamper` to select any subset. Use `--only setup --plans-only` to check all ten setup plans without launching the frozen runtime. Plan generation still uses `uv python find`. The full setup capture verifies all applicable runtime imports in one locked launch and omits PostgreSQL's import on this Mac because libpq is unavailable. The PostgreSQL connector probes still check its registration, distribution and listing.

After matching the two runs, capture into `tools/tests/golden/phase_a/baseline`. To replay the answers on the next checkout, capture to a new directory and compare it to that baseline.

```sh
python3 -B tools/tests/phase_a_golden.py capture tools/tests/golden/phase_a/baseline
python3 -B tools/tests/phase_a_golden.py capture "$phase_a_runs/next" --answers tools/tests/golden/phase_a/baseline/answers
python3 -B tools/tests/phase_a_golden.py compare tools/tests/golden/phase_a/baseline "$phase_a_runs/next" --report "$phase_a_runs/next-comparison.json"
```

The replay uses `answers/<journey>/<gate>.json`. Each record contains the answer and the SHA-256 of the masked canonical prompt bundle. A mismatch writes a replay difference and still submits the saved answer. Each command gets a profile in `transcript.jsonl` and a corresponding `_log/<group>/<step>.txt` with its command, exit code and masked streams. The JSON and Markdown comparison reports list expected changes to the static engine and locked-runtime groups and the runtime's source listing separately.

The two Fixit runs use Claude Desktop and Codex. They build one card per distinct offered measure and merge supporting statements about the same measure. X4 records how late completed jobs relate to all recorded jobs. If X3 returns a source alias refusal, the harness repairs the named cards once and records the refusal and rewritten files in the transcript. The accuracy fixture executes the eight shipped trusted statements in both passes. The harness observes usage events in temporary copies of the helpers with telemetry disabled.

The own-data DuckDB run uses Claude CLI and starts with a folder containing the shipped Fixit CSVs and query log. It exports to a fresh folder before installing the definitions into the project context. The tamper capture records the driver refusal and fix after changing the guardrails in a plugin copy. It separately checks the installed package in a copy of the wheel cache when the locked runtime contains it. The installed-package files, including its command transcript, are expected to change during packaging.

Comparison reports list location-only differences by file and line when engine paths move to the host module or installed package and the filename and surrounding text match. The capture preserves those paths. A change to other content still fails comparison.

## What the capture masks

- Run timestamps: when a stage, check, save or page update happened, when a verified query was run for its witness check, when a catalogue listing was fetched, and the accuracy gold's age window. Dates returned by queries, numeric results and duration estimates in cards stay as written.
- Measured durations: stage and command timings, including uv's "Installed N packages in Xms" (the package count stays).
- Absolute repo, project, input, cache, home and system paths, in full and in their `~/` form. Temporary run, local query, staging and private result-file identifiers become placeholders. The loopback page address becomes a placeholder for its temporary port and access key.
- The engine runtime commit, its shortened runtime directory, and digests computed over masked values: a source's inventory hash (it covers the staged path), the publication-holds digest and each saved query's definition hash (they cover run stamps and local query ids). The files and definitions those digests cover are compared after masking.
- Process IDs.

Nothing else is masked: every number, label, chip, message and file a person could see is compared byte for byte.

Large engine text files are represented by SHA-256 of their masked text. Gate prompt bundles retain their full masked text for line comparisons. Binary files are represented by SHA-256 of their bytes, except the own-data DuckDB file, which is not byte-stable between identical runs; its tables reach the engine outputs, which are compared. Full masked command streams are retained in `transcript.jsonl`; a capture also writes `_log/` with the same streams per step for reading a failure, which the committed baseline and `compare` leave out.

Two fresh captures of `main` at `6f07c3a` compared identical (294 of 294 files) before this baseline was recorded.
