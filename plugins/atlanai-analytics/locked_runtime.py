"""Run a shipped Analytics entry point from the plugin's frozen Python project.

Keep the project independent of the working folder. uv owns each invocation's
isolated interpreter. Only the wheel cache, never that interpreter path, is reusable.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent
EXTRAS = frozenset({"duckdb", "snowflake", "powerbi", "pbix", "databricks", "postgres"})
_CWD = "ATLAN_ANALYTICS_CWD"
_UV_HELP = "Analytics Agent needs uv on PATH. See https://docs.astral.sh/uv/getting-started/installation/ and retry."
_PROJECT_HELP = "The Analytics Agent package is incomplete. Refresh the plugin before retrying."


def preflight() -> str | None:
    """Check local prerequisites without creating an environment or resolving packages."""
    if not shutil.which("uv"):
        return _UV_HELP
    for name in ("pyproject.toml", "uv.lock"):
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            return _PROJECT_HELP
    return None


def fingerprint() -> str:
    digest = hashlib.sha256()
    for name in ("pyproject.toml", "uv.lock"):
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(_PROJECT_HELP)
        digest.update(hashlib.sha256(path.read_text(encoding="utf-8").encode()).digest())
    return digest.hexdigest()


def command(script: Path, args, features=()) -> list[str]:
    """Select extras by fixed name and execute a Python file inside this plugin."""
    problem = preflight()
    if problem:
        raise ValueError(problem)
    script = Path(script).resolve()
    if not script.is_relative_to(ROOT / "skills") or script.suffix != ".py" or not script.is_file():
        raise ValueError("Choose a bundled Analytics Agent script.")
    # Tableau's connector needs only Python's standard library.
    selected = set(features) - {"tableau"}
    if not selected <= EXTRAS:
        raise ValueError("Unknown Analytics Agent feature.")
    return [
        "uv", "run", "--directory", str(ROOT), "--project", str(ROOT),
        "--frozen", "--isolated", "--no-dev", "--no-build", "--no-config", "--no-python-downloads",
        *(item for feature in sorted(selected) for item in ("--extra", feature)),
        str(script), *map(str, args),
    ]


def environment() -> dict[str, str]:
    """Do not inherit another project's Python imports or virtual environment."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")}
    env[_CWD] = os.getcwd()
    return env


def restore_cwd() -> None:
    """Resolve the caller's relative data paths only after uv selects the plugin project."""
    directory = os.environ.pop(_CWD, None)
    if directory:
        os.chdir(directory)


def failure() -> str:
    # uv's raw diagnostics may include an authenticated package index URL.
    return ("Analytics Agent could not start its locked tools. Check that uv can find Python 3.11 or 3.12. "
            "First use needs access to PyPI unless the required wheels are cached. "
            "See https://docs.astral.sh/uv/getting-started/installation/ and retry.")
