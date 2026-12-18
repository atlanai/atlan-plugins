#!/usr/bin/env python3
"""Run the `analytics-agent` plugin's evals against the gateway emulator.

    python3 evals/atlan-analytics/run.py [--plugin plugins/atlanai-analytics] [-- <claude plugin eval options>]

The same setup as evals/atlan/run.py, with two differences. The plugin's `atlanai` dependency is
removed from the copy, because `claude plugin eval` loads one plugin and silently skips one whose
dependency it cannot resolve. In its place the copy gets an `atlan` server pointed at the core
plugin's emulator, which is the connection the dependency would have supplied, with the Metrics
and Ontology apps of the 5 November review's airline sandbox loaded (`ATLAN_EMULATOR_ANALYTICS`). Results land in
evals/atlan-analytics/results/. Each case is a full Claude Code run on your own credential: it
costs money and is not part of `make check`. The LLM graders are judged as evals/atlan/run.py
says. The cases that list Bash in `allowed_tools` run as their own group with Bash granted, so they
can run the skills' own helper scripts on the project their scaffold left (fixtures/); the rest run
without a shell, because a grant reaches every case of a run. A case tagged `no-registry` (the
Atlan connection is missing, disabled or signed out) runs in a copy with no `atlan` server, so the
model sees no Atlan tools, as the person would. A `warehouse-check` case runs without a shell
and gets the emulator's synthetic Databricks connection. Each group's results land in its folder.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import subprocess
import sys
import os
os.environ.setdefault("ATLAN_PLUGIN_TELEMETRY", "0")  # an eval run never reports usage
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EMULATOR = ROOT / "evals" / "atlan" / "emulator" / "atlan_emulator.py"
PLUGIN = "analytics-agent"  # the plugin name: its tools are mcp__plugin_<name>_<server>__*
FOLDER = "atlanai-analytics"  # its folder under plugins/
SERVER = "atlan"
TOOLS = f"mcp__plugin_{PLUGIN}_{SERVER}__*"

sys.path.insert(0, str(HERE))
from proposal_checks import check_results  # noqa: E402

sys.path.insert(0, str(ROOT / "evals" / "atlan"))
from run import case_filters, judge, scaffold, summarize, without_case_filters  # noqa: E402


def lists_bash(case: Path) -> bool:
    """Whether the case's `allowed_tools` names Bash."""
    yaml = case / "case.yaml"  # a prompt.md case has none
    found = yaml.is_file() and re.search(r"(?m)^\s*allowed_tools:\s*\[([^\]]*)\]", yaml.read_text(encoding="utf-8"))
    return bool(found) and "Bash" in {t.strip() for t in found.group(1).split(",")}


def case_group(case: Path) -> str:
    """Separate incompatible tool grants and emulator fixtures."""
    yaml = case / "case.yaml"
    found = yaml.is_file() and re.search(r"(?m)^tags:\s*\[([^\]]*)\]", yaml.read_text(encoding="utf-8"))
    tags = {t.strip() for t in found.group(1).split(",")} if found else set()
    if "no-registry" in tags:
        return "no-registry"
    if "warehouse-check" in tags:
        return "warehouse-check"
    return "shell" if lists_bash(case) else "no-shell"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plugin", default=str(ROOT / "plugins" / FOLDER), help="the plugin folder to evaluate")
    parser.add_argument("--label", default="", help="a name for this run's results folder")
    parser.add_argument("extra", nargs="*", help="options passed to `claude plugin eval`, after --")
    args = parser.parse_args()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = HERE / "results" / (f"{stamp}-{args.label}" if args.label else stamp)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="atlan-analytics-eval-") as tmp:
        def staged(folder: Path, connected: bool, warehouse_check: bool) -> Path:
            plugin = folder / PLUGIN
            shutil.copytree(args.plugin, plugin, ignore=shutil.ignore_patterns("evals"))
            manifest = plugin / ".claude-plugin" / "plugin.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data.pop("dependencies", None)
            manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            if connected:
                server = {"type": "stdio", "command": sys.executable, "args": [str(EMULATOR)],
                          "env": {"ATLAN_EMULATOR_LOG": str(out / "emulator.jsonl"), "ATLAN_EMULATOR_ANALYTICS": "1"}}
                server["env"]["ATLAN_EMULATOR_WAREHOUSE_CHECK"] = "1" if warehouse_check else "0"
                (plugin / ".mcp.json").write_text(json.dumps({"mcpServers": {SERVER: server}}, indent=2) + "\n",
                                                  encoding="utf-8")
            return plugin
        # `--case <glob>`, repeated, picks the cases to run, as in evals/atlan/run.py.
        wanted = case_filters(args.extra)
        cases = [case for case in sorted((HERE / "cases").iterdir()) if case.is_dir()
                 and (not wanted or any(fnmatch.fnmatchcase(case.name, pattern) for pattern in wanted))]
        if not cases:
            print("no case matches", file=sys.stderr)
            return 2
        # `--allow-tools Bash` reaches every case in a run, whatever its `allowed_tools` say, so the cases that
        # list Bash run on their own and the rest never get a shell.
        groups = {name: [] for name in ("shell", "no-shell", "no-registry", "warehouse-check")}
        for case in cases:
            groups[case_group(case)].append(case)
        results, code, plugins = {}, 0, {}
        for name, group in groups.items():
            if not group:
                continue
            connected = name != "no-registry"
            profile = "connected" if name in ("shell", "no-shell") else name
            if profile not in plugins:
                plugins[profile] = staged(Path(tmp) / profile, connected, name == "warehouse-check")
            plugin = plugins[profile]
            suite, folder = plugin / f"evals-{name}", out / name
            folder.mkdir()
            for case in group:
                shutil.copytree(case, suite / case.name)
            # The saved projects a case's scaffold builds (`"$(dirname "$0")/../fixtures/…"`): no case of their own.
            if (HERE / "fixtures").is_dir():
                shutil.copytree(HERE / "fixtures", suite / "fixtures")
            command = [
                "claude", "plugin", "eval", str(plugin), "--eval-dir", suite.name,
                "--trust-plugin", "--mocks", "off", "--allow-tools", *([TOOLS] if connected else []), "Write", *(["Bash"] if name == "shell" else []),
                "--ablation", "none", "--no-publish",
                "--json", str(folder / "result.json"), "--report", str(folder / "report.html"),
                "--output-dir", str(folder), *scaffold(group), *judge(args.extra), *without_case_filters(args.extra),
            ]
            print("+", " ".join(command), flush=True)
            code = subprocess.run(command, check=False).returncode or code
            results[folder / "result.json"] = [case.name for case in group]
    failures = check_results(results)
    return summarize(results) or code or int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
