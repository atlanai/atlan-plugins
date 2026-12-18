"""Check imports in the isolated interpreter without loading project data or signing in."""
from __future__ import annotations

import importlib
import importlib.util
import json
import platform
import sys

IMPORTS = {
    "core": ("jsonschema", "yaml", "sqlglot"),
    "duckdb": ("duckdb",),
    "databricks": ("databricks.sdk", "databricks.sql"),
    "pbix": ("pbixray",),
    "postgres": ("psycopg",),
    "powerbi": ("azure.identity",),
    "snowflake": ("snowflake.connector",),
}


def main(features, *, verify=False):
    for feature in ("core", *features):
        try:
            for module in IMPORTS[feature]:
                # Verify imports once at setup and on explicit status checks. A normal
                # preflight need not load pandas or start a second warehouse driver.
                # PostgreSQL also depends on the host's libpq, which can change independently.
                if verify or feature == "postgres":
                    importlib.import_module(module)
                elif importlib.util.find_spec(module.partition(".")[0]) is None:
                    raise ImportError
        except Exception as exc:
            # uv reports package resolution errors separately. Never print an import traceback.
            print("libpq" if feature == "postgres" and "libpq" in str(exc).lower() else feature)
            return 1
    print(json.dumps({"python": platform.python_version(), "platform": sys.platform,
                      "machine": platform.machine()}))
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--prime"]:
        # The only online invocation fills the cache without importing any packages.
        sys.exit(0)
    verify = sys.argv[1:2] == ["--verify"]
    sys.exit(main(sys.argv[2:] if verify else sys.argv[1:], verify=verify))
