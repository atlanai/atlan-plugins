"""Make only the requested, shipped metrics sources available to the worker and stages."""
import os
from pathlib import Path
import sys


def activate(features):
    engine = Path(__file__).resolve().parent / "engine"
    sys.path.insert(0, str(engine / "src"))
    from metrics_agent._bundled import SOURCES

    paths = [engine / SOURCES[key] for key in sorted(set(features) & SOURCES.keys())]
    sys.path[1:1] = [str(path) for path in paths]
    # Nested stages start with the same interpreter and must find the same source tree.
    os.environ["PYTHONPATH"] = os.pathsep.join(map(str, [engine / "src", *paths]))
    os.environ["PYTHONSAFEPATH"] = "1"
