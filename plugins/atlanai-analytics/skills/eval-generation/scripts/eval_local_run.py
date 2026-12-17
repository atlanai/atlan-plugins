"""Build eval sets for talk-to-data agents from warehouse query history."""

from __future__ import annotations

import json
from pathlib import Path

__all__ = ["cli"]


def local_run(work: Path) -> bool:
    """An explicit local binding takes precedence over installed drivers and account settings."""
    try:
        binding = json.loads((work / "run.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False  # New run, not yet bound.
    except (OSError, ValueError):
        return True  # An unreadable binding never authorizes remote checks.
    return not isinstance(binding, dict) or bool(binding.get("local"))
