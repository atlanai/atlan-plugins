#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
"""Run the packaged Power BI definition extractor, relaunching in the locked runtime if needed.

Use the `.env` beside this script unless `PBI_ENV_FILE` is already set.
"""
import importlib.util
import os
from pathlib import Path
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
os.environ.setdefault("PBI_ENV_FILE", str(HERE / ".env"))
sys.path.insert(0, str(HERE.parents[6]))
import locked_runtime  # noqa: E402

if importlib.util.find_spec("metrics_agent_powerbi") is not None:
    locked_runtime.restore_cwd()
    runpy.run_module("metrics_agent_powerbi.pbi_definition_extract", run_name="__main__")
else:
    try:
        command = locked_runtime.command(Path(__file__), sys.argv[1:])
        env = locked_runtime.environment()
    except ValueError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    sys.exit(subprocess.call(command, env=env))
