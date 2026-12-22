"""Preview, explicitly prepare or check the Analytics Agent package cache."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
import locked_runtime

BASIC = {"demo", "local-evals", "core"}  # Keep older helper invocations working.
CHOICES = sorted(locked_runtime.EXTRAS | BASIC | {"all"})
PYTHON_DOWNLOAD = "Python 3.13, from the builds uv uses, on GitHub; about 17 to 30 MB"


def features(names):
    selected = set(names)
    if not selected or not selected.issubset(CHOICES):
        raise ValueError("Choose a listed package group.")
    if "all" in selected:
        return sorted(locked_runtime.EXTRAS)
    selected.difference_update(BASIC)
    if "powerbi" in selected:
        selected.add("pbix")
    return locked_runtime.metrics_features(selected) if selected else []


def usable(names, groups):
    """PostgreSQL is the one connector with a system library. Check it before anything downloads:
    leave it out of "all" with its reason, and refuse it when it was asked for by name."""
    if "postgres" not in groups or locked_runtime.libpq_available():
        return groups, []
    if "all" not in names:
        raise ValueError(locked_runtime.LIBPQ_HELP)
    skipped = [{"tools_for": locked_runtime.FEATURES["postgres"], "reason": locked_runtime.LIBPQ_HELP}]
    return [name for name in groups if name != "postgres"], skipped


def capabilities(groups):
    # The summary describes locally available tools. It says nothing about account access.
    return ["demos and local evaluations", *(locked_runtime.FEATURES[name] for name in groups)]


def plan(groups, skipped=(), *, missing_python=False):
    result = {"status": "plan", "tools_for": capabilities(groups), "source": "the package indexes in uv.lock",
              "lock": "uv.lock", "wheels_only": True,
              "system_requirements": ["libpq"] if "postgres" in groups else []}
    if sys.version_info >= (3, 11):
        import tomllib

        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        packages = project["dependencies"].copy()
        for name in groups:
            packages.extend(project["optional-dependencies"][name])
        result.update(source=locked_runtime.package_sources(), direct_packages=packages)
    if missing_python:
        result["python_download"] = PYTHON_DOWNLOAD
    return {**result, "skipped": list(skipped)} if skipped else result


def download_python():
    env = locked_runtime.environment()
    try:
        result = subprocess.run(["uv", "run", "--no-project", "--no-config", "--python", "3.13", "python", "-c", "pass"],
                                env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise ValueError("Setup could not fetch Python 3.13. Check network access to GitHub and retry setup.") from None
    except OSError:
        raise ValueError("Setup could not start uv. Check that uv is on PATH and retry setup.") from None
    if result.returncode:
        if env.get("UV_PYTHON_DOWNLOADS") == "never":
            raise ValueError("Python 3.13 downloads are disabled by UV_PYTHON_DOWNLOADS=never. "
                             "Please ask your administrator to make a supported Python available to uv.")
        if locked_runtime.failure_code(result.stderr) == "runtime_uv_crash":
            raise ValueError(locked_runtime.failure(result.stderr))
        raise ValueError("Setup could not fetch Python 3.13. Check network access to GitHub and retry setup.")


def summary_path():
    base = Path(os.environ.get("XDG_CACHE_HOME", ""))
    if not base.is_absolute():
        if sys.platform == "darwin":
            base = Path.home() / "Library/Caches"
        elif os.name == "nt" and Path(os.environ.get("LOCALAPPDATA", "")).is_absolute():
            base = Path(os.environ["LOCALAPPDATA"])
        else:
            base = Path.home() / ".cache"
    return base / "atlan/analytics-agent/setup.json"


def read_summary(path):
    # A previous selection is for offline status only. Never feed it to prepare().
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(data, dict) and isinstance(data.get("features"), list)
                and set(data["features"]) <= locked_runtime.EXTRAS):
            return data
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return {}


def save_summary(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, sort_keys=True)
    os.replace(tmp.name, path)


def run(args):
    problem = locked_runtime.preflight()
    if problem:
        raise ValueError(problem)
    try:
        python = locked_runtime.installed_python()
    except locked_runtime.MissingPython:
        python = None
        if args.status:
            raise
    if python:
        locked_runtime.require_python(python)
    if args.plan:
        return plan(*usable(args.plan, features(args.plan)), missing_python=python is None)

    path = summary_path()
    previous = read_summary(path)
    fingerprint = locked_runtime.fingerprint()
    if args.status:
        if previous and previous.get("fingerprint") != fingerprint:
            return {"status": "stale", "reason": "Packages changed. Type /analytics-agent:setup to review them."}
        groups = sorted(set(previous.get("features", [])))
        info = locked_runtime.inspect_cache(groups)
        return {"status": "ready", "tools_for": capabilities(groups), "recorded": bool(previous), **info}

    # Verify just this task. An old selection could omit this connector, or include
    # an unrelated connector with a missing system library.
    names = args.check or args.apply
    groups, skipped = usable(names, features(names))
    if args.check:
        if python is None:
            return plan(groups, skipped, missing_python=True)
        try:
            info = locked_runtime.inspect_cache(groups)
        except locked_runtime.CacheMiss:
            return plan(groups, skipped)
    else:
        if python is None:
            download_python()
            locked_runtime.require_python()
        info = locked_runtime.prepare(groups)

    # A warm cache needs no apply. Record successful verification either way, so a
    # new lock or a previously unrecorded connector is reflected in the next status.
    identity = {"fingerprint": fingerprint, **info}
    known = set(groups)
    if all(previous.get(key) == value for key, value in identity.items()):
        known.update(previous["features"])
    summary = {**identity, "features": sorted(known)}
    if summary != previous:
        save_summary(path, summary)
    result = {"status": "ready", "tools_for": capabilities(groups), **info}
    return {**result, "skipped": skipped} if skipped else result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", nargs="+", choices=CHOICES)
    action.add_argument("--plan", nargs="+", choices=CHOICES)
    action.add_argument("--apply", nargs="+", choices=CHOICES)
    action.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = run(args)
    except ValueError as exc:
        result = {"status": "blocked", "reason": str(exc)}
    except OSError:
        result = {"status": "blocked", "reason": "Check access to the plugin and your user cache, then retry."}
    print(json.dumps(result))
    return 0 if result["status"] in ("plan", "ready") else 2


if __name__ == "__main__":
    sys.exit(main())
