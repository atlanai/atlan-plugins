"""Run a shipped Analytics entry point from the plugin's frozen Python project.

Keep the project independent of the working folder. uv owns each invocation's
isolated interpreter. Only the wheel cache, never that interpreter path, is reusable.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
FEATURES = {
    "duckdb": "building metrics on your data",
    "databricks": "direct Databricks access",
    "pbix": "Power BI files (.pbix)",
    "postgres": "direct PostgreSQL access",
    "powerbi": "Power BI workspaces",
    "snowflake": "direct Snowflake access",
}
EXTRAS = frozenset(FEATURES)
_CWD = "ATLAN_ANALYTICS_CWD"
_HOST_PATH = "ATLAN_ANALYTICS_HOST_PATH"
_UV_HELP = "Analytics Agent needs uv on PATH. See https://docs.astral.sh/uv/getting-started/installation/ and retry."
_PROJECT_HELP = "The Analytics Agent package is incomplete. Refresh the plugin before retrying."
PYTHON_HELP = "No Python 3.11, 3.12 or 3.13 is available to uv. Type /analytics-agent:setup."
LIBPQ_HELP = "PostgreSQL needs the system libpq library. Make it available and retry setup."


def preflight() -> str | None:
    """Check local prerequisites without creating an environment or resolving packages."""
    if not shutil.which("uv"):
        return _UV_HELP
    for name in ("pyproject.toml", "uv.lock"):
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            return _PROJECT_HELP
    return None


def libpq_available() -> bool:
    """Look for libpq the way psycopg does, so PostgreSQL can be refused before anything downloads."""
    import ctypes.util
    if sys.platform == "win32":
        return ctypes.util.find_library("libpq.dll") is not None
    if sys.platform != "darwin":
        return ctypes.util.find_library("pq") is not None
    if ctypes.util.find_library("libpq.dylib"):
        return True
    # Homebrew keeps libpq outside the standard places; psycopg then asks pg_config.
    try:
        result = subprocess.run(["pg_config", "--libdir"], stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    libdir = result.stdout.strip()
    return not result.returncode and bool(libdir) and (Path(libdir) / "libpq.dylib").is_file()


def source_names() -> set[str]:
    """The package sources uv.lock downloads from, without any credentials in their URLs."""
    # Setup shows this before a supported Python exists, so it cannot use tomllib.
    names = set()
    try:
        lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
        for url in set(re.findall(r"""\b(?:registry|url) = ["']([^"']+)["']""", lock)):
            parts = urlsplit(url)
            host = parts.hostname or ""
            names.add("PyPI" if host in ("pypi.org", "files.pythonhosted.org")
                      else "GitHub" if host == "github.com"
                      else f"{host}:{parts.port}" if parts.port else host)
    except (OSError, ValueError):
        names = set()
    return names - {""}


def package_sources() -> str:
    """The same sources in words, for setup's question and the download messages."""
    names = source_names()
    if not names:
        return "the package index in uv.lock"
    return " and ".join(sorted(names, key=lambda name: (name != "PyPI", name)))


def decode_utf8(value: bytes | str, *, errors: str = "strict") -> str:
    return value.decode("utf-8", errors=errors) if isinstance(value, bytes) else value


# Any of these means a Mac has the developer tools. Without them its /usr/bin/python3 only asks to install them.
MAC_TOOLS = ("/var/db/xcode_select_link", "/Library/Developer/CommandLineTools", "/Applications/Xcode.app")


def _python3_is_a_prompt() -> bool:
    return sys.platform == "darwin" and not any(os.path.lexists(path) for path in MAC_TOOLS)


def _host_path() -> str:
    """The PATH the host runs commands with. Each uv run adds its interpreter's folder first for its child,
    so the first launch records the PATH without it for the ones inside."""
    if _HOST_PATH in os.environ:
        return os.environ[_HOST_PATH]
    paths = os.get_exec_path()
    if os.environ.get("UV_RUN_RECURSION_DEPTH") and paths and Path(paths[0]) == Path(sys.executable).parent:
        paths = paths[1:]
    return os.pathsep.join(paths)


def python_launcher() -> str:
    if sys.platform != "win32":
        found = shutil.which("python3", path=_host_path())
        if found and not (found == "/usr/bin/python3" and _python3_is_a_prompt()):
            return "python3"
    return 'uv run --no-project --no-config --offline --no-python-downloads --python ">=3.11,<3.14"'


class MissingPython(ValueError):
    """uv could not find an installed interpreter in the supported range."""


def installed_python() -> str:
    """Find an existing interpreter without using the caller's project or fetching Python."""
    uv = shutil.which("uv")
    if not uv:
        raise ValueError(_UV_HELP)
    try:
        result = subprocess.run(
            [str(Path(uv).absolute()), "python", "find", "--system", "--no-project", "--no-config",
             "--offline", "--no-python-downloads", ">=3.11,<3.14"],
            cwd=ROOT, env=environment(), stdin=subprocess.DEVNULL, capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(failure()) from None
    if result.returncode:
        detail = decode_utf8(result.stderr or "", errors="replace").lower()
        if any(marker in detail for marker in ("no interpreter found", "no matching python",
                                               "no python installation found")):
            raise MissingPython(PYTHON_HELP)
        raise ValueError(failure(result.stderr))
    try:
        path = Path(decode_utf8(result.stdout).strip())
    except UnicodeDecodeError:
        raise ValueError(failure()) from None
    if not path.is_absolute() or not path.is_file():
        raise ValueError(failure())
    return str(path)


def require_python(python=None) -> None:
    """On older system Python, launch this bundled CLI once with a supported local Python."""
    if sys.version_info >= (3, 11):
        return
    # project.py is also imported by the toolkit. Restart the original bundled entry
    # point once, before it reads stdin, creates a job or starts any project work.
    entry = Path(getattr(sys.modules['__main__'], '__file__', None) or '').resolve()
    fix = PYTHON_HELP
    if (entry.suffix == '.py' and ROOT / 'skills' in entry.parents
            and not os.environ.get('ATLAN_ANALYTICS_RELAUNCHED')):
        try:
            python = python or installed_python()
            env = dict(os.environ, ATLAN_ANALYTICS_RELAUNCHED='1')
            raise SystemExit(subprocess.call([python, '-E', '-s', '-B', str(entry), *sys.argv[1:]], env=env))
        except ValueError as error:
            fix = str(error)
        except OSError:
            fix = failure()
    print(json.dumps({'status': 'blocked',
                      'message': 'These helpers need Python 3.11 or later. The current version is %d.%d.' % sys.version_info[:2],
                      'fix': fix}))
    raise SystemExit(2)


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
    if (not script.is_relative_to(ROOT / "skills") or script.is_relative_to(ROOT / "skills/setup")
            or script.suffix != ".py" or not script.is_file()):
        raise ValueError("Choose a bundled Analytics Agent script.")
    argv = _command(features) + [str(script), *map(str, args)]
    refresh(features)
    return argv


def metrics_features(features, *, demo=False) -> list[str]:
    """Samples use SQLite. Real metric projects also need the local DuckDB engine."""
    selected = set(features)
    if not selected <= EXTRAS | {"tableau"}:
        raise ValueError("Unknown Analytics Agent feature.")
    if not demo:
        selected.add("duckdb")
    return sorted(selected)


def _project_args() -> list[str]:
    problem = preflight()
    if problem:
        raise ValueError(problem)
    return [
        "uv", "run", "--directory", str(ROOT), "--project", str(ROOT),
        "--frozen", "--isolated", "--no-dev", "--no-build", "--no-config", "--no-python-downloads",
    ]


def _extras(features) -> list[str]:
    # Tableau's connector needs only Python's standard library.
    selected = set(features) - {"tableau"}
    if not selected <= EXTRAS:
        raise ValueError("Unknown Analytics Agent feature.")
    return [item for feature in sorted(selected) for item in ("--extra", feature)]


def _command(features) -> list[str]:
    """Every launch of the plugin's tools stays offline. Only setup and refresh() contact a package source."""
    return _project_args() + ["--offline"] + _extras(features)


class CacheMiss(ValueError):
    """The frozen project needs a wheel missing from the local cache."""


def _probe(argv, features, *, verify=False, timeout=300) -> dict[str, str]:
    script = ROOT / "runtime_check.py"
    if not script.is_file() or script.is_symlink():
        raise ValueError(_PROJECT_HELP)
    online = "--offline" not in argv
    args = sorted(set(features) - {"tableau"})
    if online:
        args = ["--prime"]
    elif verify:
        args.insert(0, "--verify")
    try:
        result = subprocess.run(
            [*argv, str(script), *args], env=environment(),
            stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(failure()) from None
    if result.returncode:
        group = decode_utf8(result.stdout or "", errors="replace").strip()
        if group == "libpq":
            raise ValueError(LIBPQ_HELP)
        if group in EXTRAS | {"core"}:
            task = FEATURES.get(group, "demos and local evaluations")
            raise ValueError(f"The tools for {task} could not load. Check system requirements and retry setup.")
        code = failure_code(result.stderr)
        if code == "runtime_network":
            if online:
                raise ValueError(f"Setup could not fetch a package from {package_sources()}. "
                                 "Check network access and retry setup.")
            raise CacheMiss(message(code, features=features))
        raise ValueError(message(code))
    if online:
        return {}
    try:
        info = json.loads(decode_utf8(result.stdout or "{}"))
    except ValueError:
        raise ValueError(failure()) from None
    if not isinstance(info, dict) or not all(isinstance(info.get(key), str)
                                             for key in ("python", "platform", "machine")):
        raise ValueError(failure())
    return {key: info[key] for key in ("python", "platform", "machine")}


def prepare(features) -> dict[str, str]:
    """Only the user-invoked setup skill may populate the cache. Its target is fixed."""
    _probe(_project_args() + _extras(features), features)
    # An ephemeral or disabled cache must never be reported as ready.
    try:
        return inspect_cache(features)
    except CacheMiss:
        raise ValueError("Setup could not reuse the packages offline. Check that uv can keep a local cache.") from None


def inspect_cache(features) -> dict[str, str]:
    return _probe(_command(features), features, verify=True)


def summary_path() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME", ""))
    if not base.is_absolute():
        if sys.platform == "darwin":
            base = Path.home() / "Library/Caches"
        elif os.name == "nt" and Path(os.environ.get("LOCALAPPDATA", "")).is_absolute():
            base = Path(os.environ["LOCALAPPDATA"])
        else:
            base = Path.home() / ".cache"
    return base / "atlan/analytics-agent/setup.json"


def _groups(names) -> bool:
    return isinstance(names, list) and set(names) <= EXTRAS


def read_summary(path) -> dict:
    """What setup prepared on this computer. Its values only ever select this plugin's own fixed package groups."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data["fingerprint"], str) or not _groups(data["features"]):
            return {}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {}
    try:
        approved = data["approved"]
        if not _groups(approved["features"]) or not isinstance(approved["sources"], list):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        data.pop("approved", None)
    return data


def save_summary(path, data) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, sort_keys=True)
    try:
        os.replace(tmp.name, path)
    except OSError:
        os.unlink(tmp.name)
        raise


def approve(summary, features) -> dict:
    """Record a yes to downloading these tools now and their later versions, from the sources setup named.
    Earlier tools stay approved only if their yes already covered every one of these sources."""
    sources, earlier = source_names(), summary.get("approved", {"features": [], "sources": []})
    kept = earlier["features"] if sources <= set(earlier["sources"]) else []
    return {"features": sorted({*kept, *features}), "sources": sorted(sources)}


def refresh_approved(summary, features=()) -> bool:
    approved, sources = summary.get("approved"), source_names()
    return bool(approved and sources) and sources <= set(approved["sources"]) and set(features) <= set(approved["features"])


_refresh_tried = set()


def refresh(features) -> None:
    """Before a tool's first use after a plugin update, fetch the version the update pins, if setup covered that."""
    wanted, path, current = set(features) - {"tableau"}, summary_path(), fingerprint()
    summary = read_summary(path)
    if summary.get("fingerprint") == current and wanted <= set(summary["features"]):
        return
    # A launch can check its tools and then build its command. One failed download is enough for both.
    attempt = (current, frozenset(wanted))
    if attempt in _refresh_tried or not refresh_approved(summary, wanted):
        return
    _refresh_tried.add(attempt)
    try:
        try:
            info = _probe(_command(wanted), wanted)
        except CacheMiss:
            print(f"Preparing Analytics Agent's tools for the updated plugin, from {package_sources()}.", file=sys.stderr)
            # Shorter than setup's own limit: some callers stop a launch after two minutes.
            _probe(_project_args() + _extras(wanted), wanted, timeout=90)
            info = _probe(_command(wanted), wanted)
        latest = read_summary(path) or summary
        ready = set(latest["features"]) if latest["fingerprint"] == current else set()
        save_summary(path, {**latest, **info, "fingerprint": current, "features": sorted(ready | wanted)})
    except OSError:
        return
    except ValueError as error:
        if str(error) == FAILURES["runtime_integrity"]:
            raise
        # Otherwise the offline launch that follows says what is missing and how to repair it.


def check_ready(features) -> str | None:
    try:
        refresh(features)
        _probe(_command(features), features)
    except ValueError as exc:
        return str(exc)
    return None


def check_attended(features) -> str | None:
    """Check the frozen environment before a command that streams live sign-in prompts."""
    return check_ready(features)


def environment() -> dict[str, str]:
    """Do not inherit another project's Python imports or virtual environment."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")}
    env[_CWD] = os.getcwd()
    env[_HOST_PATH] = _host_path()
    # Children write UTF-8 to pipes, as their callers read them, also on Windows.
    env.setdefault("PYTHONUTF8", "1")
    return env


def restore_cwd() -> None:
    """Resolve the caller's relative data paths only after uv selects the plugin project."""
    directory = os.environ.pop(_CWD, None)
    if directory:
        os.chdir(directory)


FAILURES = {
    "runtime_start_failed": (
        "Analytics Agent could not start its locked tools. "
        "Type /analytics-agent:setup to check Python and the local packages."
    ),
    "runtime_uv_crash": (
        "uv crashed while starting the Analytics Agent tools. "
        "Update uv using your environment's approved installation method, then retry."
    ),
    "runtime_network": "Some local tools are missing. Type /analytics-agent:setup, then resume this task.",
    "runtime_integrity": "A package did not match its locked hash. Stop setup and report the mismatch.",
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
    if "hash mismatch" in detail or "does not match the expected hash" in detail:
        return "runtime_integrity"
    if any(marker in detail for marker in (
        "no wheels with a matching", "no wheel with a matching", "no compatible wheel",
        "doesn't have a source distribution or wheel for the current platform",
        "is not available as a wheel", "has no binary distribution",
    )):
        return "runtime_wheel"
    if any(marker in detail for marker in (
        "network connectivity is disabled", "network is unreachable", "not found in the cache",
        "error sending request for url", "failed to download", "failed to fetch",
        "failed to lookup address information", "dns error", "could not resolve host",
        "connection refused", "connection timed out", "proxy connect", "proxy denied",
    )):
        return "runtime_network"
    return "runtime_start_failed"


def message(code, *, features=()) -> str:
    """Describe the task without asking people to pass internal feature names."""
    if code == "runtime_network":
        groups = set(features) & EXTRAS
        if len(groups) > 1:
            groups.discard("duckdb")
        if "powerbi" in groups:
            groups.discard("pbix")
        if groups:
            tasks = " and ".join(FEATURES[group] for group in sorted(groups))
            return f"Local tools are missing for {tasks}. Type /analytics-agent:setup, then resume this task."
    return FAILURES.get(code, FAILURES["runtime_start_failed"])


def failure(stderr: str | bytes | None = None, *, features=()) -> str:
    # Never echo uv's raw diagnostics, which may include authenticated package index URLs.
    return message(failure_code(stderr), features=features)
