"""Stop a helper on a Python older than 3.11 with one line that says which Python to use.

A Mac's own python3 is 3.9: the first call ended in a TypeError traceback, and a check started on it lost its chip
(the dry runs, 2026-11-25). Written for any Python 3, so every helper a session may run first can import it.
"""
import json
import shutil
import sys


def require():
    if sys.version_info >= (3, 11):
        return
    usable = shutil.which('python3.12') or shutil.which('python3.11')
    print(json.dumps({'status': 'blocked',
                      'message': 'These helpers need Python 3.11 or later; this one is %d.%d.' % sys.version_info[:2],
                      'fix': ('Run them with %s.' % usable) if usable else
                             'Make Python 3.11 or 3.12 and uv available on PATH, then try again.'}))
    raise SystemExit(2)
