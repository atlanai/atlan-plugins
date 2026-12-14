"""A system python3 can be older than the Python installed through uv."""
import json
import os
from pathlib import Path
import subprocess
import sys


def require():
    if sys.version_info >= (3, 11):
        return
    root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(root))
    import locked_runtime

    # project.py is also imported by the toolkit. Restart the original bundled entry
    # point once, before it reads stdin, creates a job or starts any project work.
    entry = Path(getattr(sys.modules['__main__'], '__file__', None) or '').resolve()
    fix = locked_runtime.PYTHON_HELP
    if (entry.suffix == '.py' and root / 'skills' in entry.parents
            and not os.environ.get('ATLAN_ANALYTICS_RELAUNCHED')):
        try:
            python = locked_runtime.installed_python()
            env = dict(os.environ, ATLAN_ANALYTICS_RELAUNCHED='1')
            raise SystemExit(subprocess.call([python, '-E', '-s', '-B', str(entry), *sys.argv[1:]], env=env))
        except ValueError as error:
            fix = str(error)
        except OSError:
            fix = locked_runtime.failure()
    print(json.dumps({'status': 'blocked',
                      'message': 'These helpers need Python 3.11 or later. The current version is %d.%d.' % sys.version_info[:2],
                      'fix': fix}))
    raise SystemExit(2)
