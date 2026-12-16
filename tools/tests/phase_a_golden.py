#!/usr/bin/env python3
"""Capture the Analytics Agent's Phase A contract through its offline helpers."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from phase_a_golden_cases import (
    COMMAND_TAP, CONNECTOR_PROBE, EVENT_TAP, PACKAGE_PROBE, batches, eval_question, gate_answer, read_jsonl,
    repair_cards,
)

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins/atlanai-analytics"
CACHE = ROOT / ".phase-a/uv-cache"
HOME_DIR = Path.home()
PATH = os.pathsep.join(map(str, (HOME_DIR / ".local/bin", "/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin")))
PYTHON = "python3"
MODEL = "phase-a-fixture"
PROFILES = {
    "claude-desktop": {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "claude-desktop"},
    "claude-cli": {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli"},
    "codex": {"CODEX_SANDBOX": "seatbelt"},
}
CHOICES = ("demo", "local-evals", "core", "duckdb", "pbix", "powerbi", "databricks", "snowflake", "postgres", "all")
CONNECTORS = ("databricks", "powerbi", "snowflake", "tableau", "postgres")
GROUPS = ("static", "setup", "demo-claude-desktop", "demo-codex", "own-data", "connectors", "offline", "tamper")
# These may move during packaging. The report lists each changed path even when allowed.
PACKAGE_TAMPER = "tamper/installed-package"
EXPECTED_CHANGES = ("static/engine-source.json", "runtime-source", "static/runtime-lock.json", PACKAGE_TAMPER)
TEXT_LIMIT = 16_384

MASKS = {
    # The generated timestamps belong to the run, not to observations in Fixit's data.
    "timestamps": (
        "created_at", "updated_at", "generated_at", "started_at", "finished_at", "scored_at",
        "completed_at", "check_started_at", "started", "finished", "timestamp", "quiet_from",
        "saved_at", "captured_at", "opened_at", "ran_at", "waited_at", "frozen_at", "ts", "at",
        # The side page's state stamp and the accuracy gold's age window follow the run clock.
        "updated", "oldest_ran_at", "newest_ran_at",
        # When each verified query was run for its witness check.
        "executed_at",
        # When a catalogue listing was fetched during a stage.
        "fetched_at",
    ),
    # Engine elapsed times measure this invocation, never durations in a result row or estimate on a card.
    "durations": r"(?P<key>\b(?:elapsed|elapsed_ms|elapsed_s|duration_ms|duration_s|latency_s|latency_s_median|wall_s)"
                 r"[\"']?\s*[:=]\s*)-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?",
    # Repo, cache, interpreter, HOME, sandbox temp paths and allocated run folders vary by launch.
    "absolute paths and temporary names": r"(?<![\w-])(?:run_[0-9a-f]{16}|local_[0-9a-f]{32})\b|"
                                         # A private result file is named by a random id per call.
                                         r"(?<=/results/bind-)[0-9a-f]{12}(?=\.json)|"
                                         r"(?<=/)(?:\.atlan-prepare-|\.tmp)[a-zA-Z0-9_-]{4,}(?=/|\b)",
    # A loopback side page's ephemeral address includes its access key. Never retain that key.
    "temporary loopback endpoints": r"http://127\.0\.0\.1:\d+/(?P<key>[A-Za-z0-9_-]{16,64})(?=/|[?\s\"'<#]|$)",
    # Only the engine runtime identity, its abbreviated directory, and downstream digests of masked bytes.
    # A source inventory hash covers its staged path, and the holds digest covers a file with run stamps;
    # both files themselves are compared after masking.
    "runtime commit and derived digests": r"(?P<key>\b(?:commit|engine_commit|source_sha256|inventory_hash|publication_holds_sha256)[\"']?\s*[:=]\s*)"
                                          r"(?P<value>[\"']?[a-f0-9]{64}[\"']?)",
    # PID values are meaningful only on the machine where a helper was launched.
    "process ids": r"(?P<key>\b(?:pid|ppid|process_id)[\"']?\s*[:=]\s*)\d+",
}

CLOCK_KEYS = frozenset(MASKS["timestamps"])
CLOCK_FIELD = re.compile(r"(?P<key>\b(?:" + "|".join(MASKS["timestamps"]) + r")"
                         r"[\"']?\s*[:=]\s*)(?:\"[^\"]+\"|\d{9,}(?:\.\d+)?)")
CLOCK = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?$")
ELAPSED = re.compile(r"(\b(?:took|elapsed) )\d+(?:\.\d+)?(s\b| seconds?\b)", re.I)
# uv reports how long it took to link the environment; the package count stays.
# Digests over a staged path, a file with run stamps or a definition naming the run's local query ids;
# the files and definitions themselves are compared after masking.
DERIVED_KEYS = frozenset({"inventory_hash", "publication_holds_sha256", "definition_hash"})
DERIVED_FIELD = re.compile(r"(?P<key>\b(?:inventory_hash|publication_holds_sha256|definition_hash)[\"']?\s*[:=]\s*)\"[a-f0-9]{64}\"")
UV_TIMING = re.compile(r"((?:Installed|Uninstalled|Resolved|Prepared|Audited) \d+ packages? in )\d+(?:\.\d+)?(ms|s)\b")
REPORT_NAMES = ("_comparison.json", "_comparison.md")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dump(value, pretty=True):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2 if pretty else None,
                      separators=None if pretty else (",", ":")) + "\n"


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def environment(profile, cache=CACHE):
    # BROWSER=true: in a terminal host the side page opens the system browser once per run; `true`
    # reports success without opening a tab, so the helper's output is the same as with a browser.
    return {"HOME": str(HOME_DIR), "PATH": PATH, "UV_CACHE_DIR": str(cache), "BROWSER": "true",
            "UV_OFFLINE": "1", "ATLAN_PLUGIN_TELEMETRY": "0", "TZ": "UTC", "LANG": "C.UTF-8", **PROFILES[profile]}


class Mask:
    def __init__(self, temporary, out, project=None):
        self.paths = {str(ROOT): "<REPO>", str(temporary): "<TEMP>", str(out): "<OUT>",
                      str(CACHE): "<CACHE>", str(HOME_DIR): "<HOME>",
                      tempfile.gettempdir().rstrip("/"): "<SYSTEM-TEMP>",
                      "/private/tmp": "<SYSTEM-TEMP>", "/opt/homebrew": "<SYSTEM>",
                      "/usr/local": "<SYSTEM>", "/usr/bin": "<SYSTEM>/bin",
                      "/Library/Developer": "<SYSTEM>/Developer"}
        if project is not None:
            self.paths[str(project)] = "<PROJECT>"
        self.commits = set()
        self.digests = {}

    def text(self, text):
        for source, replacement in sorted(self.paths.items(), key=lambda pair: -len(pair[0])):
            spellings = {source, source.replace(" ", "%20"), source.replace(" ", r"\ ")}
            # Helpers print paths under HOME in their ~/ form too.
            if source.startswith(str(HOME_DIR) + "/"):
                spellings.add("~" + source[len(str(HOME_DIR)):])
            for spelling in spellings:
                text = text.replace(spelling, replacement)
        for commit in sorted(self.commits):
            text = text.replace("runtime-" + commit[:12], "runtime-<COMMIT>")
            text = text.replace(commit, "<COMMIT>")
        text = re.sub(r"(?<=/runtime-)[0-9a-f]{12}\b", "<COMMIT>", text)
        for digest, normalized in self.digests.items():
            text = text.replace(digest, normalized)
        text = re.sub(r"/(?:Users|home)/[^/\s\"'<>]+(?=/)", "<HOME>", text)
        text = re.sub(MASKS["absolute paths and temporary names"],
                      lambda m: "<RUN>" if m[0].startswith("run_") else
                      "<LOCAL-QUERY>" if m[0].startswith("local_") else "<TEMP-NAME>", text)
        text = re.sub(MASKS["temporary loopback endpoints"], "http://127.0.0.1:<PORT>/<PAGE-KEY>", text)
        text = CLOCK_FIELD.sub(self.timestamp, text)
        text = DERIVED_FIELD.sub(lambda m: m["key"] + '"<DERIVED>"', text)
        for name, marker in (("durations", "<DURATION>"), ("process ids", "<PID>")):
            text = re.sub(MASKS[name], lambda m: m["key"] + json.dumps(marker), text)
        text = UV_TIMING.sub(r"\1<DURATION>\2", text)
        return ELAPSED.sub(r"\1<DURATION>\2", text)

    @staticmethod
    def timestamp(match):
        value = match[0][len(match["key"]):].strip('"')
        if CLOCK.fullmatch(value) or re.fullmatch(r"\d{9,}(?:\.\d+)?", value):
            return match["key"] + '"<TIME>"'
        return match[0]

    def value(self, obj):
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, list):
            return [self.value(item) for item in obj]
        if isinstance(obj, dict):
            return {self.text(key): self.field(key, value) for key, value in obj.items()}
        return obj

    def field(self, key, value):
        if key in CLOCK_KEYS and (isinstance(value, str) and CLOCK.fullmatch(value)
                                 or type(value) in (int, float) and 10**8 < value < 10**11):
            return "<TIME>"
        if key in DERIVED_KEYS and isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value):
            return "<DERIVED>"
        if type(value) in (int, float):
            for name, marker in (("durations", "<DURATION>"), ("process ids", "<PID>")):
                if re.fullmatch(MASKS[name], f"{key}: {value}"):
                    return marker
        if key == "picked_at" and isinstance(value, dict):
            return {k: self.field("at", v) for k, v in value.items()}
        return self.value(value)


@dataclass
class Result:
    step: str
    profile: str
    argv: list[str]
    code: int
    stdout: str
    stderr: str

    def json_output(self):
        try:
            return json.loads(self.stdout)
        except ValueError:
            return None

    def transcript(self, mask):
        obj = self.json_output()
        return {"step": self.step, "profile": self.profile, "argv": mask.value(self.argv),
                "exit_code": self.code, "stdout_json": mask.value(obj), "stderr": mask.text(self.stderr),
                **({"stdout_text": mask.text(self.stdout)} if obj is None and self.stdout else {})}

    def log(self, mask):
        obj = self.json_output()
        stdout = mask.text(self.stdout) if obj is None else dump(mask.value(obj))
        return (f"{shlex.join(mask.value(self.argv))}\nexit code: {self.code}\n"
                f"stdout\n{stdout}\nstderr\n{mask.text(self.stderr)}")


class StepError(ValueError):
    pass


def plugin_files(plugin):
    return sorted(p for p in plugin.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                  and p.suffix not in (".pyc", ".pyo") and p.name != ".DS_Store")


def static_group(path):
    name = path.as_posix()
    if path.name == "plugin.json" or name.endswith("/agents/openai.yaml") or any(
            part in (".claude-plugin", ".codex-plugin", ".cursor-plugin", ".cortex-plugin") for part in path.parts):
        return "manifests"
    if "/gates/" in name or path.name == "AGENT_GUARDRAILS.md":
        return "gates-and-guardrails"
    if path.name in ("side_page.html", "flow.json"):
        return path.name.split(".")[0]
    if path.name.startswith(("usage_", "telemetry_")):
        return "telemetry"
    if "/analytics-build/scripts/" in "/" + name:
        return "analytics-build-scripts"
    if "/engine/" in name:
        return "engine-source"
    if path.suffix == ".md" and (path.name == "SKILL.md" or "references" in path.parts):
        return "skill-and-reference-markdown"
    if path.name in ("uv.lock", "pyproject.toml"):
        return "runtime-lock"
    return "other"


class Capture:
    def __init__(self, out, temp, answers, keep):
        self.out, self.temp, self.answers, self.keep = out, temp, answers, keep
        self.mask = Mask(temp, out, keep / "project" if keep else None)
        self.results = []
        self.failures = []
        self.selected = []
        self.artifacts = {}
        self.group = None
        self.profile = None

    def save(self, path, value):
        self.artifacts[self.out / path] = value

    def call(self, step, *args, data=None, codes=(0,), cwd=None, cache=CACHE, json_only=False):
        argv = list(map(str, args))
        try:
            proc = subprocess.run(argv, cwd=cwd or self.work, env=environment(self.profile, cache), input=data,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=330)
            result = Result(f"{self.group}/{step}", self.profile, argv, proc.returncode, proc.stdout, proc.stderr)
        except subprocess.TimeoutExpired as exc:
            result = Result(f"{self.group}/{step}", self.profile, argv, 124,
                            (exc.stdout or b"").decode("utf-8", "replace"),
                            (exc.stderr or b"").decode("utf-8", "replace") + "\n" + str(exc))
        except OSError as exc:
            result = Result(f"{self.group}/{step}", self.profile, argv, 127, "", str(exc))
        self.results.append(result)
        write(self.out / "_log" / (result.step + ".txt"), result.log(self.mask))
        if result.code not in codes or json_only and result.json_output() is None:
            raise StepError(f"{result.step} exited {result.code}; see _log/{result.step}.txt")
        return result

    def python(self, step, script, *args, **kwargs):
        return self.call(step, PYTHON, "-B", script, *args, **kwargs)

    def json(self, step, script, *args, **kwargs):
        return self.python(step, script, *args, json_only=True, **kwargs).json_output()

    def locked(self, step, plugin, features, *args, **kwargs):
        extras = [item for feature in sorted(set(features) - {"tableau"}) for item in ("--extra", feature)]
        return self.call(step, "uv", "run", "--directory", plugin, "--project", plugin, "--frozen", "--isolated",
                         "--no-dev", "--no-build", "--no-config", "--no-python-downloads", "--offline",
                         *extras, *args, **kwargs)

    def isolated(self, step, action):
        try:
            return action()
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            self.failures.append({"group": self.group, "step": step, "error": self.mask.text(str(exc))})
            print(f"{self.group}/{step} failed. See capture.json and _log.", file=sys.stderr)
            return None

    def run(self, group):
        self.group = group
        self.selected.append(group)
        self.profile = group.removeprefix("demo-") if group.startswith("demo-") else "claude-cli"
        # The kept project gets the same folder name as every other run, since cards name the folder.
        self.work = (self.keep / "project" if self.keep and group == "demo-codex" else self.temp / group / "project")
        function = demo if group.startswith("demo-") else CAPTURES[group]
        self.mask.paths[str(self.work)] = "<PROJECT>"

        def start():
            self.work.mkdir(parents=True, exist_ok=False)
            function(self)

        self.isolated("capture", start)

    def finish(self):
        for result in self.results:
            write(self.out / "_log" / (result.step + ".txt"), result.log(self.mask))
        package_results = [result for result in self.results if result.step.startswith(PACKAGE_TAMPER + "/")]
        commands = [result for result in self.results if not result.step.startswith(PACKAGE_TAMPER + "/")]
        write(self.out / "transcript.jsonl", "".join(dump(result.transcript(self.mask), False) for result in commands))
        if package_results:
            write(self.out / PACKAGE_TAMPER / "transcript.jsonl",
                  "".join(dump(result.transcript(self.mask), False) for result in package_results))
        for path, value in self.artifacts.items():
            write(path, self.mask.text(value) if isinstance(value, str) else dump(self.mask.value(value)))
        files = Counter(label for path in self.out.rglob("*") if path.is_file()
                        if not package_tamper_path(path.relative_to(self.out).as_posix())
                        for label in behaviours_of(path.relative_to(self.out).as_posix()))
        write(self.out / "capture.json", dump({"groups": self.selected, "failures": self.failures,
                                               "commands": len(commands), "files_by_behaviour": dict(files)}))


def static(c):
    groups = {}
    for path in plugin_files(PLUGIN):
        relative = path.relative_to(PLUGIN)
        groups.setdefault(static_group(relative), {})[relative.as_posix()] = sha(path.read_bytes())
    for name, files in groups.items():
        c.save(f"static/{name}.json", files)


def setup(c):
    script = PLUGIN / "skills/setup/scripts/prepare.py"
    for name in CHOICES:
        def plan():
            c.save(f"setup/plans/{name}.json", c.json(f"plan-{name}", script, "--plan", name))
        c.isolated(f"plan-{name}", plan)

    def verify():
        features = ("duckdb", "databricks", "pbix", "powerbi", "snowflake")
        result = c.locked("verify", PLUGIN, features, PLUGIN / "runtime_check.py", "--verify", *features,
                          json_only=True)
        c.save("setup/verify.json", {"result": result.json_output(), "excluded_imports": ["postgres (libpq)"]})
    if not c.plans_only:
        c.isolated("verify", verify)


def connectors(c):
    module = PLUGIN / "skills/metrics-generation/modules/metrics"
    for features in ((), *((name,) for name in CONNECTORS), CONNECTORS):
        name = "all" if len(features) > 1 else features[0] if features else "none"
        def probe():
            result = c.locked(name, PLUGIN, features, "python", "-B", "-c", CONNECTOR_PROBE, module, *features,
                              json_only=True)
            c.save(f"connectors/{name}.json", result.json_output())
        c.isolated(name, probe)


def copy_plugin(c, tap=False):
    copy = c.temp / c.group / "plugin"
    shutil.copytree(PLUGIN, copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    c.mask.paths[str(copy)] = "<REPO>/plugins/atlanai-analytics"
    events = c.temp / c.group / "events.jsonl"
    if tap:
        tap_script = copy / "skills/analytics-build/scripts/usage_events.py"
        with tap_script.open("a", encoding="utf-8") as output:
            output.write(EVENT_TAP.format(path=str(events)))
        toolkit_job = copy / "skills/analytics-toolkit/scripts/kit/job.py"
        with toolkit_job.open("a", encoding="utf-8") as output:
            output.write(COMMAND_TAP.format(path=str(events.with_name("children.jsonl"))))
    return copy, events


def copy_cache(target):
    shutil.copytree(CACHE, target, symlinks=True)
    for link in target.rglob("*"):
        if link.is_symlink():
            original = link.readlink()
            if original.is_absolute() and original.is_relative_to(CACHE):
                link.unlink()
                link.symlink_to(os.path.relpath(target / original.relative_to(CACHE), link.parent))


def offline(c):
    def start(name, cache):
        folder = c.work / name
        folder.mkdir()
        skill = PLUGIN / "skills/analytics-demo"
        result = c.python(name, PLUGIN / "skills/analytics-toolkit/scripts/toolkit.py",
                          "--folder", folder, "job", "start", "--flow", skill / "flow.json",
                          "--samples", skill / "assets", cache=cache, codes=(0, 2), json_only=True)
        c.save(f"offline/{name}.json", {"stdout": result.json_output(), "exit_code": result.code,
                                         "stderr": result.stderr, "stdout_is_one_json_value": True})
        if result.json_output().get("status") not in ("refused", "error", "blocked", "BLOCKED"):
            raise StepError(f"{name} did not exercise the failed-install message")

    empty = c.work / "empty-cache"
    empty.mkdir()
    c.isolated("empty-cache", lambda: start("empty", empty))

    def corrupt():
        cache = c.work / "corrupt-cache"
        copy_cache(cache)
        # uv stores unpacked wheels in archive-v0. Break this wheel's installation metadata
        # in the copy so the failure occurs before imports, even though the package is still listed.
        wheels = sorted(p for p in (cache / "archive-v0").glob("*/sqlglot-*.dist-info") if p.is_dir())
        if len(wheels) != 1:
            raise StepError(f"Expected one cached sqlglot wheel, found {len(wheels)}")
        record = wheels[0] / "RECORD"
        record.unlink()
        record.mkdir()
        start("corrupt", cache)
    c.isolated("corrupt-cache", corrupt)


def tamper(c):
    plugin, _ = copy_plugin(c)
    runtime = c.work / "runtime"
    module = plugin / "skills/metrics-generation"
    script = module / "scripts/analytics_agent.py"
    ready = c.json("setup", script, "metrics", "--runtime", runtime, "setup", "--demo")
    c.mask.commits.add(ready["commit"])

    def refuse(name, cache=CACHE):
        result = c.python(name + "/discover", script, "metrics", "--runtime", runtime, "discover",
                          cache=cache, codes=(2,), json_only=True)
        refusal = result.json_output()
        c.save(f"tamper/{name}/refusal.json", {"exit_code": result.code, "stdout": refusal})
        must(refusal.get("status") == "BLOCKED" and refusal.get("fix") and
             re.search(r"changed|another version|integrity|modified", refusal.get("reason", ""), re.I),
             f"The driver did not explain the {name} tamper refusal and its fix")

    def plugin_file():
        entry = module / "modules/metrics/engine/AGENT_GUARDRAILS.md"
        original = entry.read_bytes()
        try:
            entry.write_bytes(original + b"\n<!-- Phase A tamper fixture -->\n")
            refuse("plugin-file")
        finally:
            entry.write_bytes(original)

    def installed_package():
        result = c.locked("installed-package/probe", plugin, ready["features"], "python", "-B", "-c", PACKAGE_PROBE)
        package = json.loads(result.stdout)
        if package is None:
            c.save(PACKAGE_TAMPER + "/refusal.json", {"skipped": "no installed engine package"})
            return
        cache = c.work / "package-cache"
        copy_cache(cache)
        candidates = [path for path in (cache / "archive-v0").glob("*/" + package["file"])
                      if path.is_file() and path.resolve().is_relative_to(cache)
                      and sha(path.read_bytes()) == package["sha256"]]
        must(len(candidates) == 1, f"Expected one cached installed engine file, found {len(candidates)}")
        with candidates[0].open("ab") as output:
            output.write(b"\n# Phase A tamper fixture\n")
        refuse("installed-package", cache)

    c.isolated("plugin-file", plugin_file)
    c.isolated("installed-package", installed_package)


def must(condition, message):
    if not condition:
        raise StepError(message)


def kinds(value):
    if isinstance(value, list):
        types = {dump(kinds(item), False) for item in value}
        return [json.loads(item) for item in sorted(types)]
    if isinstance(value, dict):
        return {key: kinds(item) for key, item in value.items()}
    return type(value).__name__


class Journey:
    def __init__(self, c):
        self.c = c
        self.plugin, self.events = copy_plugin(c, tap=True)
        self.skills = self.plugin / "skills"
        self.sample = self.skills / "analytics-demo"
        self.toolkit = self.skills / "analytics-toolkit/scripts/toolkit.py"
        self.project = self.skills / "analytics-build/scripts/project.py"
        self.eval = self.project.with_name("analytics_eval.py")
        self.metrics = self.skills / "metrics-generation/scripts/analytics_agent.py"
        self.folder = c.work
        self.run = self.engine = None
        self.runtime = self.folder / ".atlan-analytics/runtime"
        self.gates = []
        self.page_attempted = False
        self.children = self.events.with_name("children.jsonl")

    def save(self, name, value):
        self.c.save(f"{self.c.group}/{name}", value)

    def kit(self, step, *args, data=None):
        offset = len(self.c.results)
        try:
            result = self.c.json(step, self.toolkit, "--folder", self.folder, *args, data=data)
        finally:
            if self.children.is_file():
                children = read_jsonl(self.children.read_text(encoding="utf-8"))
                self.children.unlink()
                rows = [Result(f"{self.c.group}/{step}/helper-{i:02d}", self.c.profile, **data)
                        for i, data in enumerate(children, 1)]
                self.c.results[offset:offset] = rows
        must(result.get("status") not in ("blocked", "refused", "error"),
             f"{step}: {result.get('reason') or result.get('message')}")
        return result

    def project_json(self, step, *args, data=None):
        return self.c.json(step, self.project, "--run-dir", self.run, "--full", *args, data=data)

    def project_text(self, step, *args):
        return self.c.python(step, self.project, "--run-dir", self.run, *args)

    def prompt(self, card, pick=None, *, text=None, options=None):
        args = ["question", "get", card]
        if text:
            args.extend(("--free-text", text))
        if options:
            args.extend(("--options", options))
        self.kit(f"card/{card}-{len(self.c.results):03d}", *args)
        if pick:
            return self.kit(f"pick/{card}-{pick}-{len(self.c.results):03d}", "question", "choose", f"{card}.{pick}")
        return None

    def milestones(self, result):
        for index in range(12):
            next_move = result.get("next") or {}
            argv = shlex.split(next_move.get("run", ""))
            if next_move.get("kind") != "command" or argv[:2] != ["milestone", "show"]:
                return result
            result = self.kit(f"visuals/milestone-{len(self.c.results):03d}-{index}", *argv)
        raise StepError("The flow repeatedly returned the same pending milestone")

    def driver(self, step, verb, *args, codes=(0,)):
        return self.c.python(step, self.metrics, "metrics", "--runtime", self.runtime, verb, *args,
                             codes=codes, json_only=True)

    def answer_gate(self, gate, code):
        gate_id = gate["id"]
        seen = next((entry for entry in self.gates if entry["gate"] == gate_id), None)
        if seen is not None:
            must(gate_id == "x3" and gate.get("repair") and "repair" not in seen,
                 f"Gate {gate_id} paused again after its recorded answer or repair")
            seen["repair"] = self.repair_gate(gate)
            return
        prompt = Path(gate["prompt"])
        bundle = read(prompt)
        folder = self.c.group
        record = Path(folder) / (gate_id + ".json")
        self.register_runtime()
        digest = sha(dump(self.c.mask.value(bundle), False).encode("utf-8"))
        if self.c.answers:
            previous = read(self.c.answers / record)
            answer = previous["answer"]
            replay = {"recorded_bundle_sha256": previous["bundle_sha256"],
                      "bundle_changed": digest != previous["bundle_sha256"]}
            if replay["bundle_changed"]:
                self.c.save(f"{folder}/replay/{gate_id}.json", replay)
        else:
            dialect = read(self.engine / "run_inputs.json")["dialect"] if gate_id == "x3" else "sqlite"
            answer = gate_answer(gate_id, bundle, dialect=dialect)
        self.c.save(f"answers/{record.as_posix()}", {"bundle_sha256": digest, "answer": answer})
        entry = {"gate": gate_id, "exit_code": code,
                 "instructions": gate["instructions"], "drafts_wait": []}
        self.gates.append(entry)
        if gate_id == "x3":
            entry["define_split"] = self.project_json(f"gates/{gate_id}-split", "split", "--engine-dir", self.engine)
        pattern = gate["answers"]
        for index, payload in enumerate(batches(answer, "*" in pattern), 1):
            target = Path(pattern.replace("*", f"{index:03d}"))
            must(target.resolve().is_relative_to(self.engine.resolve()), "Gate answer destination escaped the engine run")
            write(target, dump(payload))
        if gate.get("after_each_batch"):
            for index in range(1, 5):
                wait = self.project_text(f"gates/{gate_id}-wait-{index}", "drafts",
                                         "--engine-dir", self.engine, "--wait", "--timeout", 1)
                value = wait.json_output()
                entry["drafts_wait"].append(value if value is not None else wait.stdout)
                if not isinstance(value, dict) or value.get("event") in ("answered", "ready", "again", "done", "closed"):
                    break

    def repair_gate(self, gate):
        path = Path(gate["repair"]).resolve()
        must(path.is_relative_to(self.engine.resolve()), "Gate repair bundle escaped the engine run")
        bundle = read(path)
        repaired = repair_cards(bundle)
        pending = {}
        for filename in bundle["files"]:
            target = Path(filename).resolve()
            must(target.is_relative_to(self.engine.resolve() / "answers/x3"),
                 "Gate repair destination escaped the X3 answers folder")
            payload = read(target)
            if any(card["name"] in repaired for card in payload["metrics"]):
                pending[target] = {"metrics": [repaired.pop(card["name"], card) for card in payload["metrics"]]}
        must(not repaired, "X3 repair named cards outside the recorded answer files")
        for target, payload in pending.items():
            write(target, dump(payload))
        summary = {"bundle": str(path), "rewritten": [str(target) for target in pending],
                   "faults": {task["name"]: task["faults"] for task in bundle["tasks"]}}
        self.c.results.append(Result(f"{self.c.group}/gates/x3-repair", self.c.profile, [], 0, dump(summary), ""))
        return summary

    def register_runtime(self):
        path = self.runtime / "runtime.json"
        if path.is_file():
            self.c.mask.commits.add(read(path)["commit"])

    def advance(self, toolkit):
        for index in range(16):
            if toolkit:
                output = self.kit(f"metrics/step-{index:02d}", "metrics", "step", "--model", MODEL)
                code = output["engine_exit"]
            else:
                result = self.driver(f"metrics/advance-{index:02d}", "advance", "--run", self.engine,
                                     "--model", MODEL, codes=(0, 3))
                code, output = result.code, result.json_output()
            if code == 0:
                if toolkit:
                    self.save("export/toolkit.json", output)
                return output
            must(code == 3 and output.get("gate"), f"Metrics paused without an answerable gate at step {index}")
            self.answer_gate(output["gate"], code)
        raise StepError("Metrics did not finish within 16 gate advances")

    def execute(self, step, sql, question=None):
        file = self.folder / "answer-request.json"
        value = {"sql": sql, "limit": 1000}
        if question:
            value["answer"] = {"question": question, "metrics": ["Total Jobs"]}
        write(file, dump(value))
        return self.project_json(step, "execute", file)

    def views(self):
        self.page_attempted = True
        info = self.project_json("visuals/view", "view")
        url = info.get("url")
        must(url and re.fullmatch(r"http://127\.0\.0\.1:\d+/[A-Za-z0-9_-]+/", url),
             f"Side page unavailable: {info.get('error') or info.get('next')}")
        # The only HTTP read in the harness is the loopback address just issued by PROJECT view.
        program = (
            "import http.client,sys,urllib.parse; u=urllib.parse.urlsplit(sys.argv[1]); "
            "c=http.client.HTTPConnection('127.0.0.1',u.port,timeout=10); "
            "c.request('GET',u.path + sys.argv[2]); r=c.getresponse(); "
            "assert r.status==200,r.status; sys.stdout.buffer.write(r.read()); c.close()"
        )
        page = self.c.call("visuals/side-page", PYTHON, "-B", "-c", program, url, "")
        self.save("visuals/side-page.html", page.stdout)
        snap = self.c.call("visuals/side-page-state", PYTHON, "-B", "-c", program, url, "state")
        self.save("visuals/side-page-state.json", json.loads(snap.stdout))

    def dashboard(self):
        result = self.project_json("visuals/dashboard", "dashboard-page", "-", data=dump({
            "title": "Fixit & Co. job profit", "file": "fixit-job-profit-dashboard.html",
            "breakdown": {"metric": "Total Jobs", "by": "Job type", "order": "desc", "title": "Jobs by type"},
        }))
        self.save("visuals/dashboard.html", Path(result["file"]).read_text(encoding="utf-8"))
        return result

    def close(self):
        if self.run and (self.page_attempted or (self.run / "view/server.json").exists()):
            self.c.isolated("visuals/stop", lambda: self.project_json("visuals/stop", "view", "--stop"))
        if self.gates:
            self.save("gates/pauses.json", self.gates)
        if self.events.is_file():
            self.save("telemetry/events.jsonl", self.events.read_text(encoding="utf-8"))
        if self.engine and self.engine.is_dir():
            self.c.isolated("engine-files", self.engine_files)

    def engine_files(self):
        self.register_runtime()
        files = []
        roots = [(self.engine, "engine"), (self.run / "engine-export", "export")]
        if self.c.group == "own-data":
            # Also capture the survey, history and installed definitions in the own-data context.
            roots.append((self.run / "context", "context"))
        for root, group in roots:
            for file in sorted(root.rglob("*")):
                if file.is_file() and not file.is_symlink() and "__pycache__" not in file.parts:
                    files.append((file, f"{group}/{file.relative_to(root).as_posix()}"))
        files.extend((file, f"project/{file.name}") for file in sorted(self.run.glob("engine*-config.json")))
        contents = {name: file.read_bytes() for file, name in files}
        # Recompute checksums of text whose only changes are masked paths/times, preserving
        # the relationship between receipts and their referenced file.
        for _ in range(4):
            for name, data in sorted(contents.items()):
                text = as_text(data)
                if text is not None:
                    masked = self.c.mask.text(text).encode()
                    if masked != data:
                        self.c.mask.digests[sha(data)] = sha(masked)
                        try:
                            compact = dump(json.loads(text), False).rstrip("\n").encode()
                            norm = dump(self.c.mask.value(json.loads(text)), False).rstrip("\n").encode()
                            if compact != norm:
                                self.c.mask.digests[sha(compact)] = sha(norm)
                        except ValueError:
                            pass
        receipt = {}
        for name, data in contents.items():
            text = as_text(data)
            if text is None or (len(data) > TEXT_LIMIT and not re.fullmatch(r"engine/\w+_prompt\.json", name)):
                masked = data if text is None else self.c.mask.text(text).encode()
                receipt[name] = {"sha256": sha(masked), "encoding": "binary" if text is None else "masked text"}
            else:
                self.save(f"files/{name}", text)
        self.save("files/content-digests.json", receipt)
        source = self.runtime / "source"
        if source.is_dir():
            paths = [p.relative_to(source).as_posix() for p in plugin_files(source)]
            self.save("runtime-source/listing.json", paths)
        for name in ("metrics.json", "queries.json", "links.json", "metrics-source.json", "publication-holds.json"):
            for root in (self.run / "engine-export", self.run / "context"):
                path = root / name
                if path.is_file():
                    self.save(f"export/types/{name}", kinds(read(path)))
                    break
        for name, path in (("runtime", self.runtime / "runtime.json"), ("module", self.engine / "module.json")):
            if path.is_file():
                self.save(f"export/receipts/{name}.json", read(path))


def as_text(data):
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def demo(c):
    j = Journey(c)
    try:
        result = j.milestones(j.kit("job/start", "job", "start", "--flow", j.sample / "flow.json",
                                    "--samples", j.sample / "assets"))
        must(result["next"]["run"] == "demo.setup.pick_demo", "Unexpected first Fixit card")
        j.kit("job/tasks", "job", "tasks", "--kept", "no" if c.profile == "codex" else "yes")
        result = j.prompt("demo.setup.pick_demo", "yard")
        must(result["next"]["run"] == "demo.setup.ready_to_build", "Unexpected Fixit welcome card")
        result = j.prompt("demo.setup.ready_to_build", "start")
        must(result["next"]["run"] == "source add --sample yard", "Unexpected Fixit source action")
        result = j.kit("source/add", *shlex.split(result["next"]["run"]))
        j.run = Path(result["run_dir"])
        j.milestones(result)
        result = j.prompt("demo.scope.build_from", "dashboard_and_history",
                          text="The dashboard gives Fixit four measures, and its past queries cover more ways to read the work.")
        args = shlex.split(result["next"]["run"])
        must(args == ["metrics", "configure", "--sources", "dashboard+history"], "Unexpected source configuration")
        result = j.kit("metrics/configure", *args)
        j.runtime, j.engine = Path(result["runtime"]), Path(result["engine_run"])
        j.milestones(j.advance(toolkit=True))
        must(len(read(j.engine / "metric_cards.json")["metrics"]) > 1
             and len(read(j.engine / "verified_queries.json")["objects"]) > 1
             and read(j.engine / "metric_relationships.json")["edges"],
             "The demo did not build multiple metrics, saved queries and a relationship")
        j.prompt("demo.save.where_to_keep", "local")
        j.prompt("demo.ask.ready")
        question = "How many jobs are there?"
        j.kit("pick/ready-typed", "question", "choose", "demo.ask.ready", "--typed", "-", data=question)
        j.execute("ask/execute", "SELECT COUNT(*) AS jobs FROM site.projects", question)
        j.milestones(j.kit("ask/record", "answer", "record", "--question", "-", data=question))
        after = "Fixit can also break those jobs down by the type of work."
        j.prompt("demo.ask.after_answer", "dashboard", text=after)
        dashboard = c.isolated("visuals/dashboard", j.dashboard)
        if dashboard:
            j.kit("pick/dashboard-built", "question", "choose", "demo.ask.after_answer.dashboard_built")
        c.isolated("visuals/side-page", j.views)
        j.prompt("demo.ask.after_answer", "check", text=after)
        c.isolated("accuracy", lambda: accuracy(j))
        j.save("project/layout.json", {"location": "<PROJECT>", "layout": ".atlan-analytics"})
        database = j.folder / ".atlan-analytics/demo/yard/data/site.sqlite"
        if database.is_file():
            j.save("project/database.json", {"sha256": sha(database.read_bytes()), "format": "sqlite"})
    finally:
        j.close()
        if c.keep and c.keep / "project" == j.folder:
            for path in j.folder.glob(".atlan-analytics/*-job.json"):
                job = path.read_text(encoding="utf-8").replace(str(j.plugin), str(PLUGIN))
                write(path, job)


def accuracy(j):
    script = j.skills / "accuracy-check/scripts/check.py"
    acc = script.with_name("accuracy.py")
    args = ("--project", j.folder, "--run", j.run)
    start = j.c.json("accuracy/start", script, "start", *args, "--questions", 8)
    options = j.folder / "check-start.json"
    write(options, dump(start))
    j.prompt("demo.check.pick_set", "existing", options=options)
    loaded = j.c.json("accuracy/load", script, "load", *args, "--file", start["load"])
    ev = Path(loaded["evals"])
    must(loaded["questions"] == 8 and not loaded["dropped"], "The shipped set did not load all eight trusted queries")
    if not loaded["confirmed"]:
        options = j.folder / "check-show.json"
        write(options, dump(j.c.json("accuracy/show", script, "show", "--evals", ev)))
        j.prompt("demo.check.run_set", "test", options=options)
        j.c.json("accuracy/confirm", script, "confirm", "--evals", ev)
    trusted = {row["id"]: row for row in read_jsonl(Path(start["load"]).read_text(encoding="utf-8"))}
    # This deliberately uses known SQL as both synthetic respondents' SQL. It checks
    # execution, collection and scoring, without claiming a model earned the result.
    for variant in ("raw", "baseline"):
        todo = j.c.json(f"accuracy/{variant}-todo", j.eval, "todo", "--dir", ev, "--variant", variant)
        flags = []
        for case in todo["todo"]:
            case_id = case["case_id"]
            sql = trusted[case_id]["sql"]
            rows = j.execute(f"accuracy/{variant}-{case_id}", sql)["rows"]
            write(Path(case["answer_file"]), dump({"answer": dump(rows, False).strip(), "sql": sql, "used_context_ids": []}))
            flags.extend(("--agent", f"{variant}:{case_id}"))
        j.c.json(f"accuracy/{variant}-collect", j.eval, "collect", "--dir", ev, "--run", j.run, "--via", "local", *flags)
        summary = j.c.json(f"accuracy/{variant}-summary", j.eval, "summary", "--dir", ev, "--variant", variant)
        j.save(f"accuracy/{variant}.json", summary)
        must(summary["all"]["n"] == 8 and summary["all"]["pass_rate"] == 1.0,
             f"Trusted SQL did not score 8 of 8 ({variant})")
    result = j.c.json("accuracy/result", acc, "result", "--evals", ev, "--generated")
    j.save("accuracy/result.json", result)
    must(result["all_right"] and result["questions"] == 8, "Accuracy result did not report all eight answers correct")
    j.prompt("demo.check.after_score", "done", options=ev / "result.json",
             text="Next, try a question that asks why one type of job loses margin.")
    j.prompt("demo.wrap.close")


def own_data(c):
    j = Journey(c)
    try:
        source = j.folder / "fixit-files"
        assets = j.sample / "assets/yard"
        for file in sorted((assets / "data").glob("*.csv")) + [assets / "history/querylog.jsonl"]:
            target = source / file.relative_to(assets)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
        j.c.json("source/open", j.toolkit, "source", "open", "yard", source, "--samples", j.sample / "assets")
        j.run = Path(j.c.json("project/location", j.project, "location", "--workspace", j.folder)["run_dir"])
        survey = j.project_json("source/survey", "survey", source)
        j.project_json("journey/tasks", "journey", "tasks", "--answer", "yes")
        j.project_json("journey/domain", "journey", "domain", "--answer", "Job margin")
        j.project_json("journey/purpose", "journey", "purpose", "--answer", "See which jobs lose margin and why")
        surveyed = survey.get("sources") or read(j.run / "run.json")["sources"]
        request_path = j.folder / "prepare.json"
        write(request_path, dump({"database": "fixit.duckdb", "tables": [
            {"source_id": row["source_id"], "table": "site." + Path(row["path"]).stem}
            for row in surveyed if row["kind"] == "data_file" and row["status"] == "available"]}))
        result = j.project_json("source/prepare", "prepare", request_path)
        j.project_json("source/bind", "bind", result["database"])
        j.project_json("source/history", "history")
        config = j.folder / "engine-request.json"
        write(config, dump({"sources": "all"}))
        configured = j.project_json("metrics/configure", "engine-config", config)
        j.engine = Path(configured["engine_run"])
        j.driver("metrics/setup", "setup")
        j.driver("metrics/prepare", "prepare", "--run", j.engine, "--config", configured["config"])
        j.project_text("visuals/next", "visual", "next", "--engine-dir", j.engine)
        j.advance(toolkit=False)
        export = j.run / "engine-export"
        j.driver("metrics/export", "export", "--run", j.engine, "--context", export)
        j.project_json("metrics/use-engine", "use-engine", j.engine)
        j.c.json("metrics/install-export", "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); "
                 "from kit.metrics import install_export; print(json.dumps(install_export(*sys.argv[2:])))",
                 j.toolkit.parent, j.run, export)
        j.project_json("metrics/check-all", "check-all")
        j.project_json("journey/local", "journey", "keep-local")
        j.execute("ask/execute", "SELECT COUNT(*) AS jobs FROM site.projects", "How many jobs are there?")
        j.project_json("journey/asked", "journey", "asked")
        c.isolated("eval-generation", lambda: eval_generation(j))
        # A DuckDB file is not byte-stable between identical runs; its tables reach the engine outputs,
        # which are compared.
        j.save("project/database.json", {"format": "duckdb", "exists": Path(result["database"]).is_file()})
    finally:
        j.close()


def eval_generation(j):
    scope = j.skills / "eval-generation/scripts/scope.py"
    evalgen = scope.with_name("evalgen.py")
    result = j.c.json("evals/inputs", scope, "inputs", "--project", j.folder, "--run", j.run,
                      "--use-case", "Fixit job profitability")
    gen = Path(result["gen"])
    work = gen / "work"
    j.c.python("evals/init", evalgen, "--work", work, "init", "--local")
    j.c.python("evals/build", evalgen, "--work", work, "build", "--from-files", result["src"],
               "--dialect", result["dialect"], "--limit", "100")
    j.c.json("evals/pick", scope, "pick", "--gen", gen, "--limit", "8")
    answers = read(work / "answers.json")
    for row in read(work / "candidates.json"):
        if text := eval_question(row):
            answers[row["id"]].update(question_natural=text, question_spec=text)
        else:
            answers[row["id"]].update(answerable=False, decisions=["The fixture has no checked question for this SQL."])
    write(work / "answers.json", dump(answers))
    j.c.json("evals/wait", scope, "wait", "--gen", gen, "--wait", 1)
    j.c.python("evals/review", evalgen, "--work", work, "review", "--name", "fixit-offline")
    result = j.c.json("evals/emit", scope, "emit", "--gen", gen, "--name", "fixit-offline")
    j.save("evals/result.json", result)
    sets = j.folder / ".atlan-analytics/evals/sets"
    j.save("evals/set.jsonl", (sets / "fixit-offline.jsonl").read_text(encoding="utf-8"))


CAPTURES = {"static": static, "setup": setup, "connectors": connectors, "offline": offline,
            "tamper": tamper, "own-data": own_data}


def capture(args):
    begin = time.monotonic()
    selected = list(dict.fromkeys((args.only or ",".join(GROUPS)).split(",")))
    must(all(group in GROUPS for group in selected), "Unknown capture group. Choose from " + ", ".join(GROUPS))
    must(not args.plans_only or selected == ["setup"], "--plans-only requires --only setup")
    out = args.out.expanduser().resolve()
    keep = args.keep_project.expanduser().resolve() if args.keep_project else None
    must(not (keep and (keep.exists() or keep.is_relative_to(out) or out.is_relative_to(keep))),
         "--keep-project needs a new directory outside the capture output")
    must(not keep or "demo-codex" in selected, "--keep-project requires the demo-codex capture")
    must(not out.exists() or out.is_dir() and not any(out.iterdir()), "Capture output must be a new or empty directory")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="phase-a-") as temporary:
        c = Capture(out, Path(temporary).resolve(), args.answers, keep)
        c.plans_only = args.plans_only
        for group in selected:
            c.run(group)
        c.finish()
    counts = Counter(path.relative_to(out).parts[0] for path in out.rglob("*") if path.is_file())
    print(dump({"seconds": round(time.monotonic() - begin, 2), "files_by_group": dict(counts),
                "failed_steps": len(c.failures)}, False), end="")
    return int(bool(c.failures))


def group_of(path):
    parts = path.split("/")
    if parts[0] in ("answers", "_log") and len(parts) > 1:
        return parts[1]
    return parts[0]


def behaviours_of(path):
    parts = path.split("/")
    if parts[0] == "answers":
        return ("3 gates and drafts",)
    if parts[0] == "transcript.jsonl":
        return ("2 helper transcript and chips",)
    group = group_of(path)
    if group == "static":
        return ("6 host manifests and static files",)
    fixed = {"setup": "7 setup", "connectors": "5b connectors", "offline": "8 failed install",
             "tamper": "9 tamper refusal"}
    if group in fixed:
        return (fixed[group],)
    badges = {"visuals": "1 rendered side page and dashboard", "gates": "3 gates and drafts",
              "export": "12 definitions and receipts", "telemetry": "13 telemetry", "project": "10 older project"}
    journey = {"demo-claude-desktop": "4 Fixit demo", "demo-codex": "4 Fixit demo", "own-data": "5 DuckDB own data"}
    if group in journey:
        return (journey[group], *[label for part, label in badges.items() if part in parts])
    return ("capture metadata",)


def package_tamper_path(path):
    return path.removeprefix("_log/").startswith(PACKAGE_TAMPER + "/")


def expected_change(path):
    return package_tamper_path(path) or path in EXPECTED_CHANGES or any(
        group in path.split("/") for group in EXPECTED_CHANGES)


def inventory(root):
    must(root.is_dir(), f"Capture directory does not exist: {root}")
    # _log holds the same masked command streams as transcript.jsonl, for reading a failure;
    # the committed baseline leaves it out, so comparisons do too.
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*")
            if p.is_file() and p.name not in REPORT_NAMES and p.relative_to(root).parts[0] != "_log"}


ENGINE_PATH = re.compile(
    r"(?<![\w/<>.-])(?:[\w<>.-]*/)*"
    r"(?:modules/metrics/(?:engine|host)/|runtime(?:-[\w<>-]+)?/source/|"
    r"(?:site-packages/|archive-v0/[\w-]+/)(?:metrics_agent|atlan_analytics_engine)/)"
    r"(?:[\w<>.-]+/)*(?P<file>[\w.-]+\.(?:json|md|py|toml|yaml|yml))\b"
)


def location_differences(before, after):
    old, new = as_text(before), as_text(after)
    if old is None or new is None:
        return []
    old_lines, new_lines = old.splitlines(keepends=True), new.splitlines(keepends=True)
    if len(old_lines) != len(new_lines):
        return []
    result = []
    for line, (left, right) in enumerate(zip(old_lines, new_lines), 1):
        if left == right:
            continue
        old_paths, new_paths = list(ENGINE_PATH.finditer(left)), list(ENGINE_PATH.finditer(right))
        if not old_paths or len(old_paths) != len(new_paths):
            return []
        if any(a["file"] != b["file"] for a, b in zip(old_paths, new_paths)):
            return []
        if ENGINE_PATH.sub(r"\g<file>", left) != ENGINE_PATH.sub(r"\g<file>", right):
            return []
        result.append({"line": line, "before": left.rstrip("\r\n"), "after": right.rstrip("\r\n")})
    return result


def comparison(baseline, new):
    before, after = inventory(baseline), inventory(new)
    states = ("identical", "different", "location_only", "missing", "added")
    by_group = {}
    by_behaviour = {}
    all_counts = dict.fromkeys(states, 0)
    changes, expected, locations = [], [], []
    for path in sorted(before.keys() | after.keys()):
        lines = []
        if path not in after:
            status = "missing"
        elif path not in before:
            status = "added"
        else:
            old, new_bytes = before[path].read_bytes(), after[path].read_bytes()
            status = "identical" if old == new_bytes else "different"
            if status == "different" and (lines := location_differences(old, new_bytes)):
                status = "location_only"
        known = status not in ("identical", "location_only") and expected_change(path)
        buckets = [(by_group, group_of(path)), *((by_behaviour, name) for name in behaviours_of(path))]
        for mapping, name in buckets:
            group = mapping.setdefault(name, {**dict.fromkeys(states, 0), "expected": 0})
            group[status] += 1
            group["expected"] += int(known)
        all_counts[status] += 1
        if status != "identical":
            entry = {"file": path, "status": status}
            if lines:
                locations.append({**entry, "lines": lines})
            else:
                (expected if known else changes).append(entry)
    for group in [*by_group.values(), *by_behaviour.values()]:
        unknown = group["different"] + group["missing"] + group["added"] - group["expected"]
        group["verdict"] = ("different" if unknown else "expected changes" if group["expected"]
                            else "location only" if group["location_only"] else "identical")
    failures = {
        name: read(root / "capture.json").get("failures", []) for name, root in (("baseline", baseline), ("new", new))
        if (root / "capture.json").is_file()
    }
    return {"files_compared": sum(all_counts[k] for k in ("identical", "different", "location_only")), **all_counts,
            "unexpected_differences": changes, "expected_differences": expected, "location_only_differences": locations,
            "expected_groups": list(EXPECTED_CHANGES), "by_behaviour": by_behaviour, "by_group": by_group,
            "masks": list(MASKS), "capture_failures": failures,
            "passed": not changes and not any(failures.values())}


def markdown(report):
    summary = (f'{report["files_compared"]} files compared. {report["identical"]} identical, '
               f'{report["different"]} different, {report["location_only"]} location only, '
               f'{report["missing"]} missing, {report["added"]} added. '
               f'{len(report["unexpected_differences"])} unexpected differences and '
               f'{len(report["expected_differences"])} expected changes.')
    table = ["| Behaviour | Identical | Different | Location only | Missing | Added | Expected | Verdict |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for name, item in sorted(report["by_behaviour"].items(), key=lambda row: (
            int(row[0].split(" ", 1)[0].rstrip("b")) if row[0][0].isdigit() else 99, row[0])):
        table.append("| " + " | ".join(map(str, [name, *(item[k] for k in
                     ("identical", "different", "location_only", "missing", "added", "expected", "verdict"))])) + " |")
    locations = []
    for item in report["location_only_differences"]:
        locations.extend(["", f'### {item["file"]}', ""])
        for line in item["lines"]:
            locations.extend([f'Line {line["line"]}', "", "    - " + line["before"], "    + " + line["after"], ""])
    failed = sum(map(len, report["capture_failures"].values()))
    return "\n".join(["# Phase A comparison", "", summary, f"Failed capture steps across both runs: {failed}.",
                      "", *table, "", "## Location only", *locations,
                      "", "Masks applied during capture.", "", *("- " + name for name in report["masks"]), ""])


def compare(args):
    baseline, new = args.baseline.resolve(), args.new.resolve()
    report = comparison(baseline, new)
    report_file = args.report.resolve() if args.report else new / REPORT_NAMES[0]
    summary_file = report_file.with_suffix(".md")
    must(summary_file != report_file, "--report must name a JSON file, not a Markdown file")
    write(report_file, dump(report))
    write(summary_file, markdown(report))
    print(markdown(report), end="")
    return int(not report["passed"])


class HostTests(unittest.TestCase):
    def test_masks_leave_user_values(self):
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            mask = Mask(temp, temp / "out")
            commit = "a" * 64
            mask.commits.add(commit)
            value = {"path": str(ROOT / "example" / ("run_" + "b" * 16)),
                     "created_at": "2026-12-16T09:12:13Z", "duration_s": 0.12,
                     "estimate": "About 13 min", "rows": [[17, "2026-10-22", "Friday", 0.12]],
                     "date": "2026-10-22", "runtime": f"runtime-{commit[:12]}", "pid": 429,
                     "url": "http://127.0.0.1:4321/abcdefghijklmnop/"}
            self.assertEqual(mask.value(value), {
                **value, "path": "<REPO>/example/<RUN>", "created_at": "<TIME>",
                "duration_s": "<DURATION>", "runtime": "runtime-<COMMIT>", "pid": "<PID>",
                "url": "http://127.0.0.1:<PORT>/<PAGE-KEY>/"})
            self.assertIn('rows: 12', mask.text('rows: 12'))
            self.assertEqual(mask.text('timestamp: "2026-10-22"'), 'timestamp: "2026-10-22"')

    def test_comparison_exposes_expected_missing_and_content_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = (Path(folder) / name for name in ("first", "second"))
            for root in (first, second):
                write(root / "setup/plan.json", "identical")
                write(root / "demo-codex/chip.txt", "10 jobs" if root == first else "11 jobs")
                write(root / "static/engine-source.json", root.name)
            write(first / "offline/refusal.json", "only baseline")
            write(second / "tamper/refusal.json", "only new")
            report = comparison(first, second)
            self.assertEqual((report["identical"], report["different"], report["missing"], report["added"]), (1, 2, 1, 1))
            self.assertEqual(len(report["unexpected_differences"]), 3)
            self.assertEqual(report["expected_differences"], [{"file": "static/engine-source.json", "status": "different"}])
            self.assertFalse(report["passed"])
            self.assertEqual(comparison(first, first)["by_behaviour"]["7 setup"]["verdict"], "identical")

    def test_child_environment_is_exact(self):
        expected = {"HOME", "PATH", "UV_CACHE_DIR", "BROWSER", "UV_OFFLINE", "ATLAN_PLUGIN_TELEMETRY", "TZ", "LANG"}
        for name, values in PROFILES.items():
            actual = environment(name)
            self.assertEqual(set(actual), expected | values.keys())
            self.assertEqual({k: actual[k] for k in values}, values)
            self.assertEqual(actual["UV_OFFLINE"], "1")
            self.assertEqual(actual["ATLAN_PLUGIN_TELEMETRY"], "0")

    def test_fixture_answers_cover_tasks_with_numbered_batches(self):
        row = {"vq_id": "fixture-projects", "tables": ["site.projects"], "filters": [],
               "group_by": [], "aggregates_found": [{"expression": "COUNT(*)"}],
               "sql": "SELECT COUNT(*) FROM site.projects"}
        proposal = gate_answer("x1", {"tasks": [{"queries": [row]}]})
        self.assertEqual(proposal["statements"][0]["metrics"][0]["name"], "Total Jobs")
        self.assertEqual(batches(proposal, True), [proposal])
        first, second = (row | {"name": "fixture_projects", "vq_id": ident} for ident in ("a", "b"))
        described = gate_answer("m2", {"tasks": [{"queries": [first, second]}]})["queries"]
        self.assertEqual(len({value["name"] for value in described}), 2)
        self.assertTrue(all("_" not in value["question"] for value in described))

    def test_fixture_uses_a_spoken_source_alias(self):
        task = {"name": "Total Jobs", "merged": {
            "entity": "SITE.SITE.PROJECTS", "definition": "The number of jobs recorded.",
            "expression": "COUNT(*)", "grain": "SITE.SITE.PROJECTS.project_id", "aggregation": "count"},
            "sources": [{"vq_id": "fixture-projects"}]}
        card = gate_answer("x3", {"tasks": [task]})["metrics"][0]
        self.assertEqual(card["source"]["alias"], "Recorded Jobs")
        self.assertEqual(card["output"]["alias"], "total_jobs")
        refused = {**card, "source": {**card["source"], "alias": "projects"}}
        repair = {"tasks": [{"name": "Total Jobs", "card_as_written": refused,
                             "faults": [{"field": "", "problem": "source.alias 'projects' is a technical handle."}]}]}
        self.assertEqual(repair_cards(repair), {"Total Jobs": card})

    def test_comparison_lists_only_engine_path_moves_as_locations(self):
        old = "<REPO>/plugin/modules/metrics/engine/src/metrics_agent/data/schemas/card.schema.json"
        new = "<REPO>/plugin/modules/metrics/host/schemas/card.schema.json"
        with tempfile.TemporaryDirectory() as folder:
            first, second = (Path(folder) / name for name in ("first", "second"))
            name = "demo-codex/gates/pauses.json"
            write(first / name, f'First line\n"Load {old}."\n')
            write(second / name, f'First line\n"Load {new}."\n')
            report = comparison(first, second)
            self.assertTrue(report["passed"])
            self.assertEqual(report["location_only_differences"][0]["lines"], [
                {"line": 2, "before": f'"Load {old}."', "after": f'"Load {new}."'}])
            installed = "<TEMP>/run/lib/python3.13/site-packages/metrics_agent/data/schemas/card.schema.json"
            write(second / name, f'First line\n"Load {installed}."\n')
            self.assertTrue(comparison(first, second)["passed"])
            write(second / name, f'First line\n"Skip {new}."\n')
            self.assertFalse(comparison(first, second)["passed"])
            write(second / name, f'First line\n"Load {new.replace("card.schema", "other.schema")}."\n')
            self.assertFalse(comparison(first, second)["passed"])

    def test_tamper_without_installed_engine_skips_only_package(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            capture = Capture(root / "out", root / "temp", None, None)
            refusal = {"status": "BLOCKED", "reason": "This project was built with another version of the plugin.",
                       "fix": "Set up a fresh copy."}
            with patch.object(capture, "json", return_value={"status": "ready", "commit": "fixture", "features": []}), \
                    patch.object(capture, "python", return_value=Result("", "", [], 2, dump(refusal), "")), \
                    patch.object(capture, "locked", return_value=Result("", "", [], 0, "null", "")), \
                    patch(__name__ + ".copy_cache") as copied:
                capture.run("tamper")
            self.assertEqual(capture.failures, [])
            self.assertEqual(capture.artifacts[capture.out / "tamper/plugin-file/refusal.json"]["stdout"], refusal)
            path = "tamper/installed-package/refusal.json"
            self.assertEqual(capture.artifacts[capture.out / path], {"skipped": "no installed engine package"})
            self.assertTrue(expected_change(path))
            copied.assert_not_called()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    take = commands.add_parser("capture")
    take.add_argument("out", type=Path)
    take.add_argument("--keep-project", type=Path)
    take.add_argument("--answers", type=Path)
    take.add_argument("--only", help="Comma-separated groups. Default: " + ", ".join(GROUPS))
    take.add_argument("--plans-only", action="store_true", help="Skip the uv runtime probe when capturing setup plans")
    diff = commands.add_parser("compare")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("new", type=Path)
    diff.add_argument("--report", type=Path)
    commands.add_parser("selftest")
    args = parser.parse_args()
    if args.command == "selftest":
        return int(not unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(HostTests)).wasSuccessful())
    try:
        return (capture if args.command == "capture" else compare)(args)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
