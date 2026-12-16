#!/usr/bin/env python3
"""Run the shipped eval engine using the plugin's locked project.

    python3 evalgen.py --work <gen>/work <engine command> [args]

Keep each argument separate, including paths with spaces. Exit 2 with a
blocked JSON object means something the person must supply.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPT = Path(__file__).resolve()
ENGINE = SCRIPT.parents[1] / "modules" / "evals" / "engine"
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(SCRIPT.parents[3]))
from eval_builder import local_run  # noqa: E402
import locked_runtime  # noqa: E402

# uv and the engine can both exit with 1 or 2. Forward the engine's diagnostics
# alone, never a package registry URL from the launcher's stderr.
ENGINE_STARTED = "eval-builder started\n"


def _review_dialects(work: Path, args: list[str]) -> set[str]:
    """Only assembling a new spec can run SQL, and only for dialects in this run."""
    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    parser.add_argument("--work", type=Path, default=work)  # A subcommand flag overrides the root.
    parser.add_argument("--approve")
    parser.add_argument("--reject")
    parser.add_argument("--next", action="store_true")
    try:
        flags, _ = parser.parse_known_args(args)
    except argparse.ArgumentError:
        return set()  # The engine reports invalid arguments.
    if flags.approve or flags.reject or flags.next:
        return set()
    try:
        candidates = json.loads((flags.work / "candidates.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()  # Let the engine diagnose missing or malformed inputs.
    if not isinstance(candidates, list):
        return set()
    dialects = set()
    for row in candidates:
        if not isinstance(row, dict):
            continue
        # Match eval_builder.dialect.of: a BI tile wins, then the row, then Snowflake.
        tile = row.get("element")
        dialect = tile.get("dialect", "snowflake") if isinstance(tile, dict) and tile else None
        dialect = dialect or row.get("dialect") or "snowflake"
        if isinstance(dialect, str):
            dialects.add(dialect)
    return dialects


def _features(argv: list[str]) -> list[str]:
    """Local files need only the base project. Binary PBIX is handled by the model reader."""
    index = argv.index("--work")
    args = argv[:index] + argv[index + 2:]
    if not args or "--help" in args or "-h" in args:
        return []
    # Match the engine's last --work, including an override after the subcommand.
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--work", type=Path)
    try:
        flags, _ = parser.parse_known_args(argv)
    except argparse.ArgumentError:
        return []  # The engine will report invalid input.
    if flags.work and local_run(flags.work):
        return []
    inputs = {"--from-files", "--from-sigma", "--from-bi", "--from-powerbi"}
    if args[0] == "build" and not any(arg.partition("=")[0] in inputs for arg in args):
        return ["snowflake"]
    features = []
    if args[0] in {"review", "doctor"} and all(k in os.environ for k in ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER")):
        features.append("snowflake")
    if args[0] == "review" and all(k in os.environ for k in ("DATABRICKS_SERVER_HOSTNAME", "DATABRICKS_HTTP_PATH")):
        features.append("databricks")
    if features and args[0] == "review":
        dialects = _review_dialects(Path(argv[index + 1]), args[1:])
        return [feature for feature in features if feature in dialects]
    return features


def _blocked(message: str) -> int:
    print(json.dumps({"status": "blocked", "message": message}))
    return 2


def main(argv: list[str]) -> int:
    if "--work" not in argv[:-1]:
        return _blocked("Pass --work <gen>/work, the drafting folder SCOPE inputs returns.")
    try:
        features = _features(argv)
        cmd = locked_runtime.command(SCRIPT, ["--run-engine", *argv], features)
    except ValueError as exc:
        return _blocked(str(exc))
    try:
        result = subprocess.run(cmd, env=locked_runtime.environment(), stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
    except OSError:
        return _blocked(locked_runtime.failure())
    _, started, diagnostic = result.stderr.partition(ENGINE_STARTED)
    if not started:
        return _blocked(locked_runtime.failure(result.stderr, features=features))
    sys.stderr.write(diagnostic)
    return result.returncode


def _run_engine(argv: list[str]) -> int:
    locked_runtime.restore_cwd()
    from eval_builder.cli import main as run_engine

    sys.stderr.write(ENGINE_STARTED)
    sys.stderr.flush()
    return run_engine(argv)


if __name__ == "__main__":
    sys.exit(_run_engine(sys.argv[2:]) if sys.argv[1:2] == ["--run-engine"] else main(sys.argv[1:]))
