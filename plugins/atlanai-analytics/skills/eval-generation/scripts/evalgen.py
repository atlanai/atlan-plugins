#!/usr/bin/env python3
"""evalgen.py: the eval engine as one command.

    python3 evalgen.py --work <gen>/work <engine command> [args]

Sets up the engine's own interpreter (setup_runtime.py, reused once it is ready) in the eval folder's
`runtime`, beside `gen/`, then runs `eval_builder.cli` on it with the engine on its path. Its exit code
is the engine's. One script, so a run never builds the command as a string: written as `E="env
PYTHONPATH=... python -m ..."` and run as "$E", zsh read the whole string as one program name ("no such
file or directory: env PYTHONPATH=...", Desktop session, PR 270 at 1c3b8ac1, 2026-12-04).
Exit 2 with a `blocked` JSON object means something the person must supply.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ENGINE = HERE.parent / "modules" / "evals" / "engine"
sys.path.insert(0, str(HERE))
import setup_runtime  # noqa: E402


def runtime_of(work: str) -> pathlib.Path:
    """The engine's runtime folder for a drafting folder's `work`: `<evals>/runtime`, with `work` at `<evals>/gen/<run>/work`."""
    return pathlib.Path(work).expanduser().resolve().parents[2] / "runtime"


def command(python: str, argv: list[str]) -> tuple[list[str], dict]:
    """The engine's argv and environment: its interpreter, `-m eval_builder.cli`, and the engine on PYTHONPATH."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(x for x in (str(ENGINE), env.get("PYTHONPATH", "")) if x)
    return [python, "-m", "eval_builder.cli", *argv], env


def main(argv: list[str]) -> int:
    if "--work" not in argv[:-1]:
        print(json.dumps({"status": "blocked", "message": "Pass --work <gen>/work, the drafting folder SCOPE inputs returns."}))
        return 2
    ready = setup_runtime.setup(runtime_of(argv[argv.index("--work") + 1]))
    if ready["status"] != "ready":
        print(json.dumps(ready))
        return 2
    cmd, env = command(ready["python"], argv)
    return subprocess.run(cmd, env=env).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
