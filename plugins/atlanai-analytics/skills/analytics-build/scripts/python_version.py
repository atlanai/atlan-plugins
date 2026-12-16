"""A system python3 can be older than the Python installed through uv."""
from pathlib import Path
import sys


def require():
    if sys.version_info >= (3, 11):
        return
    root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(root))
    import locked_runtime

    locked_runtime.require_python()
