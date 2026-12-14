#!/usr/bin/env python3
"""Run the shipped eval engine using the plugin's locked project.

    python3 evalgen.py --work <gen>/work <engine command> [args]

Keep each argument separate, including paths with spaces. Exit 2 with a
blocked JSON object means something the person must supply.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPT = Path(__file__).resolve()
ENGINE = SCRIPT.parents[1] / "modules" / "evals" / "engine"
sys.path.insert(0, str(SCRIPT.parents[3]))
import locked_runtime  # noqa: E402

# uv and the engine can both exit with 1 or 2. Forward the engine's diagnostics
# alone, never a package registry URL from the launcher's stderr.
ENGINE_STARTED = "eval-builder started\n"


def _features(argv: list[str]) -> list[str]:
    """Local files need only the base project. Binary PBIX is handled by the model reader."""
    index = argv.index("--work")
    args = argv[:index] + argv[index + 2:]
    if not args or "--help" in args or "-h" in args:
        return []
    inputs = {"--from-files", "--from-sigma", "--from-bi", "--from-powerbi"}
    if args[0] == "build" and not any(arg.partition("=")[0] in inputs for arg in args):
        return ["snowflake"]
    features = []
    if args[0] in {"review", "doctor"} and all(k in os.environ for k in ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER")):
        features.append("snowflake")
    if args[0] == "review" and all(k in os.environ for k in ("DATABRICKS_SERVER_HOSTNAME", "DATABRICKS_HTTP_PATH")):
        features.append("databricks")
    return features


def _blocked(message: str) -> int:
    print(json.dumps({"status": "blocked", "message": message}))
    return 2


def main(argv: list[str]) -> int:
    if "--work" not in argv[:-1]:
        return _blocked("Pass --work <gen>/work, the drafting folder SCOPE inputs returns.")
    try:
        cmd = locked_runtime.command(SCRIPT, ["--run-engine", *argv], _features(argv))
    except ValueError as exc:
        return _blocked(str(exc))
    try:
        result = subprocess.run(cmd, env=locked_runtime.environment(), stderr=subprocess.PIPE,
                                text=True, errors="replace")
    except OSError:
        return _blocked(locked_runtime.failure())
    _, started, diagnostic = result.stderr.partition(ENGINE_STARTED)
    if not started:
        return _blocked(locked_runtime.failure(result.stderr))
    sys.stderr.write(diagnostic)
    return result.returncode


def _run_engine(argv: list[str]) -> int:
    locked_runtime.restore_cwd()
    sys.path.insert(0, str(ENGINE))
    from eval_builder.cli import main as run_engine

    sys.stderr.write(ENGINE_STARTED)
    sys.stderr.flush()
    return run_engine(argv)


if __name__ == "__main__":
    sys.exit(_run_engine(sys.argv[2:]) if sys.argv[1:2] == ["--run-engine"] else main(sys.argv[1:]))
