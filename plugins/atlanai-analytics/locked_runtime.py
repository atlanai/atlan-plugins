"""Run a shipped Analytics entry point from the plugin's frozen Python project.

Keep the project independent of the working folder. uv owns each invocation's
isolated interpreter. Only the wheel cache, never that interpreter path, is reusable.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent
EXTRAS = frozenset({"duckdb", "snowflake", "powerbi", "pbix", "databricks", "postgres"})
_CWD = "ATLAN_ANALYTICS_CWD"
_UV_HELP = "Analytics Agent needs uv on PATH. See https://docs.astral.sh/uv/getting-started/installation/ and retry."
_PROJECT_HELP = "The Analytics Agent package is incomplete. Refresh the plugin before retrying."
PYTHON_HELP = "Make Python 3.11 or 3.12 available to uv, then retry."


def preflight() -> str | None:
    """Check local prerequisites without creating an environment or resolving packages."""
    if not shutil.which("uv"):
        return _UV_HELP
    for name in ("pyproject.toml", "uv.lock"):
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            return _PROJECT_HELP
    return None


def installed_python() -> str:
    """Find an existing interpreter without using the caller's project or fetching Python."""
    uv = shutil.which("uv")
    if not uv:
        raise ValueError(_UV_HELP)
    try:
        result = subprocess.run(
            [str(Path(uv).absolute()), "python", "find", "--system", "--no-project", "--no-config",
             "--offline", "--no-python-downloads", ">=3.11,<3.13"],
            cwd=ROOT, env=environment(), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, errors="replace", timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(failure()) from None
    if result.returncode:
        if failure_code(result.stderr) == "runtime_uv_crash":
            raise ValueError(failure(result.stderr))
        raise ValueError(PYTHON_HELP)
    path = Path(result.stdout.strip())
    if not path.is_absolute() or not path.is_file():
        raise ValueError(PYTHON_HELP)
    return str(path)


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
    script = Path(script).resolve()
    if not script.is_relative_to(ROOT / "skills") or script.suffix != ".py" or not script.is_file():
        raise ValueError("Choose a bundled Analytics Agent script.")
    return _command(features) + [str(script), *map(str, args)]


def _command(features) -> list[str]:
    problem = preflight()
    if problem:
        raise ValueError(problem)
    # Tableau's connector needs only Python's standard library.
    selected = set(features) - {"tableau"}
    if not selected <= EXTRAS:
        raise ValueError("Unknown Analytics Agent feature.")
    return [
        "uv", "run", "--directory", str(ROOT), "--project", str(ROOT),
        "--frozen", "--isolated", "--no-dev", "--no-build", "--no-config", "--no-python-downloads",
        *(item for feature in sorted(selected) for item in ("--extra", feature)),
    ]


def check_attended(features) -> str | None:
    """Check the frozen environment before a command that streams live sign-in prompts."""
    try:
        result = subprocess.run(
            _command(features) + ["--", "python", "-c", "pass"], env=environment(),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
        )
    except OSError:
        return failure()
    return failure(result.stderr) if result.returncode else None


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


FAILURES = {
    "runtime_start_failed": (
        "Analytics Agent could not start its locked tools. "
        "Check that uv can find Python 3.11 or 3.12, then retry."
    ),
    "runtime_uv_crash": (
        "uv crashed while starting the Analytics Agent tools. "
        "Update uv using your environment's approved installation method, then retry."
    ),
    "runtime_network": (
        "uv could not reach the package source for an uncached wheel. "
        "Use an approved connection to the package source or a cache with the required wheels."
    ),
    "runtime_wheel": (
        "A locked dependency has no compatible wheel for this OS, CPU architecture or Python version. "
        "Retry in an environment supported by that feature."
    ),
}


def failure_code(stderr: str | bytes | None = None) -> str:
    """Classify known uv diagnostics before returning any user-facing text."""
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    detail = (stderr or "").lower()
    if "panicked at" in detail and ("tokio executor failed" in detail or "uv/src/" in detail.replace("\\", "/")):
        return "runtime_uv_crash"
    if any(marker in detail for marker in (
        "no wheels with a matching", "no wheel with a matching", "no compatible wheel",
        "doesn't have a source distribution or wheel for the current platform",
        "is not available as a wheel", "has no binary distribution",
    )):
        return "runtime_wheel"
    if any(marker in detail for marker in (
        "network connectivity is disabled", "network is unreachable",
        "failed to lookup address information", "dns error", "could not resolve host",
        "connection refused", "connection timed out", "proxy connect", "proxy denied",
    )):
        return "runtime_network"
    return "runtime_start_failed"


def failure(stderr: str | bytes | None = None) -> str:
    # Never echo uv's raw diagnostics, which may include authenticated package index URLs.
    return FAILURES[failure_code(stderr)]
