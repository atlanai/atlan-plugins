"""Standard-library host driver for the maintained Analytics metrics runtime.

Setup records a project snapshot. The worker runs with the plugin lock and only the
features selected for this project. No Atlan Trident transport.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

try:
    from .terminal_io import ATTENDED, relaying, SIGN_IN_TIMEOUT
except ImportError:  # The isolated worker imports this module by its filename.
    from terminal_io import ATTENDED, relaying, SIGN_IN_TIMEOUT

HERE = Path(__file__).resolve().parent
ENGINE = HERE / 'engine'
DESCRIPTOR = HERE / 'module.json'
FEATURES = ('databricks', 'duckdb', 'pbix', 'postgres', 'powerbi', 'snowflake', 'tableau')
sys.path.insert(0, str(HERE.parents[3]))
import locked_runtime


class RuntimeMismatch(ValueError):
    """A runtime built from another version of the module. Its `fix` names the sibling
    folder to set up instead: one per module commit, so an upgrade never needs a made-up name."""

    def __init__(self, reason, root, commit):
        super().__init__(reason)
        self.sibling = Path(root).parent / ('runtime-' + commit[:12])
        self.fix = (f'I\'ll set up a fresh copy of the metric tools in {self.sibling}. '
                    'Earlier projects keep their own tools.')


class NotSetUp(ValueError):
    """A command sent before setup. Its `fix` is the exact setup command: a session told only "I'll set them up
    first" sent `prepare` three more times and gave up (live run, own data from a dashboard, 2026-12-17)."""

    def __init__(self, root):
        super().__init__("The metric tools aren't set up yet. I'll set them up first.")
        script = HERE.parents[1] / 'scripts' / 'analytics_agent.py'
        self.fix = (f'Run `{locked_runtime.python_launcher()} "{script}" metrics --runtime "{root}" setup` (add `--demo` for the bundled '
                    'samples), then send this command again.')


class Busy(ValueError):
    """Another call holds the runtime's lock. Its `fix` is the way on: the call is not broken, so it is not run again
    (Codex final round 13, PR 270 at 1c3b8ac1, turn 3: `source add` sent twice at once, the second refused with "This
    needs fixing before the build can go on.", and the session sent it a third time)."""

    fix = ('Nothing to fix: another call holding these tools is still running, usually the same command sent twice at '
           'once. Its result comes back to that call: wait for it, and never send this one again. Once it has '
           'finished, job status says where the job stands.')


def ordinary(path):
    # One folder has one name: `run/../..` and its plain spelling are the same runtime. With
    # symbolic links refused, removing `..` by text names the folder the filesystem would.
    path = Path(os.path.normpath(Path(path).absolute()))
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('That folder is a shortcut. Pick a regular folder instead.')
    return path


def write(path, value):
    path = ordinary(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as handle:
        os.chmod(handle.name, 0o600)
        json.dump(value, handle, ensure_ascii=False, indent=1)
        handle.write('\n')
    os.replace(handle.name, path)


if os.name == 'nt':
    import msvcrt

    def try_lock(handle):
        # msvcrt locks bytes from the current position; lock the first byte, even past EOF.
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def unlock(handle):
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def try_lock(handle):
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def unlock(handle):
        fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def operation_lock(root):
    # A process lock is released on a crash, unlike a sentinel file that could strand the
    # next resume indefinitely.
    root = ordinary(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = ordinary(root / '.operation.lock')
    with path.open('a', encoding='utf-8') as handle:
        os.chmod(path, 0o600)
        if not try_lock(handle):
            raise Busy('Another metrics build is using these tools. I\'ll carry on once it finishes.')
        try:
            yield
        finally:
            unlock(handle)


def snapshot():
    """The locked package and owned engine files, hashed for runtime isolation."""
    import tomllib

    name = 'atlan-analytics-engine'
    lock = tomllib.loads((locked_runtime.ROOT / 'uv.lock').read_text(encoding='utf-8'))
    engines = [item for item in lock.get('package', []) if item['name'] == name]
    if len(engines) != 1 or len(engines[0].get('wheels', [])) != 1:
        raise ValueError('Metrics engine source is incomplete.')
    engine = engines[0]
    digest = engine['wheels'][0].get('hash', '')
    if not engine.get('version') or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise ValueError('Metrics engine source is incomplete.')
    package = {'name': name, 'version': engine['version'], 'sha256': digest.removeprefix('sha256:')}
    descriptor = json.loads(DESCRIPTOR.read_text(encoding='utf-8'))
    files = {}
    for path in sorted(ENGINE.rglob('*')):
        if not path.is_file():
            continue
        relative = path.relative_to(ENGINE)
        if any(part in ('tests', '__pycache__', 'build', 'dist', '.pytest_cache', '.venv', 'venv', '.git', '.mypy_cache', '.ruff_cache') or
               part.endswith('.egg-info') for part in relative.parts) or path.suffix in ('.pyc', '.pyo'):
            continue
        if relative.parts[0] == 'scripts' or relative.as_posix() in ('pytest.ini', 'requirements-dev.txt'):
            continue
        if path.is_symlink():
            raise ValueError('Engine source must contain ordinary files.')
        text = path.read_text(encoding='utf-8')
        files[relative.as_posix()] = {'text': text, 'sha256': hashlib.sha256(text.encode()).hexdigest()}
    identity = {name: item['sha256'] for name, item in files.items()}
    identity['runtime'] = locked_runtime.fingerprint()
    identity['package'] = package
    sha = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return {'format': 2, 'commit': sha, 'packages': descriptor['packages'],
            'gate_skills': descriptor['gate_skills'], 'files': files, 'package': package}, sha


def unpack(root):
    data, sha = snapshot()
    root = ordinary(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, item in data['files'].items():
        target = ordinary(root / name)
        if target.exists():
            if target.read_text(encoding='utf-8') != item['text']:
                raise ValueError('The metric tools in this folder are out of date. I\'ll set up a fresh copy in a new folder.')
            continue
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with target.open('x', encoding='utf-8') as handle:
            os.chmod(target, 0o600)
            handle.write(item['text'])
    return data, sha


def setup(root, features, *, demo=False, new_run=False):
    """Bind the project to this engine. Only a fresh job can choose a sibling on upgrade."""
    try:
        with operation_lock(root):
            return _setup(root, features, demo=demo)
    except RuntimeMismatch as mismatch:
        if not new_run or mismatch.sibling == ordinary(root):
            raise
        with operation_lock(mismatch.sibling):
            return _setup(mismatch.sibling, features, demo=demo)


def _features(names):
    if not isinstance(names, (list, tuple)) or any(name not in FEATURES for name in names):
        raise ValueError('Unknown runtime feature.')
    return sorted(set(names))


def runtime_features(root, commit):
    """Read only validated extras from this project's receipt, never an executable path."""
    path = ordinary(root / 'runtime.json')
    if not path.is_file():
        raise NotSetUp(root)
    receipt = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(receipt, dict) or receipt.get('module') != 'metrics'
            or receipt.get('commit') != commit or receipt.get('source_sha256') != commit):
        raise RuntimeMismatch('This project was built with another version of the plugin.', root, commit)
    return _features(receipt.get('features'))


def _setup(root, features, *, demo=False):
    root = ordinary(root)
    requested = set(locked_runtime.metrics_features(_features(features), demo=demo))
    problem = locked_runtime.preflight()
    if problem:
        return {'status': 'BLOCKED', 'reason': problem, 'runtime': str(root)}
    _, sha = snapshot()
    path = ordinary(root / 'runtime.json')
    previous = runtime_features(root, sha) if path.exists() else None
    if demo and previous and not requested.issuperset(previous):
        # A new sample launched in a working project needs neither its connectors nor DuckDB.
        raise RuntimeMismatch('The sample needs its own metric tools.', root, sha)
    # A later operation can add a connector without dropping the ones used by existing runs.
    selected = sorted(requested.union(previous or []))
    # The receipt records the chosen features, not whether their wheels are still available.
    problem = locked_runtime.check_ready(selected)
    if problem:
        return {'status': 'BLOCKED', 'reason': problem, 'runtime': str(root)}
    if previous != selected:
        unpack(root / 'source')
        write(path, {'module': 'metrics', 'commit': sha, 'source_sha256': sha, 'features': selected})
    return {'status': 'ready', 'runtime': str(root), 'features': selected, 'commit': sha,
            'reused': previous == selected}


def invoke(root, command, args):
    with operation_lock(root):
        return _invoke(root, command, args)


def _invoke(root, command, args):
    root = ordinary(root)
    _, sha = snapshot()
    features = runtime_features(root, sha)
    # Gate instructions are part of the pinned implementation too, not mutable runtime
    # prompts that can drift independently from the validators.
    unpack(root / 'source')
    selection = [arg for name in features for arg in ('--feature', name)]
    argv = locked_runtime.command(HERE / 'worker.py', [command, '--runtime', str(root), *selection, *args],
                                  features=features)
    # A terminal, or an attended background command: the person sees sign-in prompts as they come.
    interactive = command == 'prepare' and relaying()
    try:
        if interactive or command == 'powerbi-extract':
            problem = locked_runtime.check_attended(features)
            if problem:
                return {'status': 'BLOCKED', 'reason': problem}, 2
        if command == 'powerbi-extract':
            # The standalone extractor owns its terminal prompts, stdout and exit status.
            return None, subprocess.run(argv, env=locked_runtime.environment()).returncode
        proc = subprocess.run(argv, env=locked_runtime.environment(), stdout=subprocess.PIPE,
                              stderr=None if interactive else subprocess.PIPE,
                              timeout=SIGN_IN_TIMEOUT if interactive and command == 'prepare' else None)
    except subprocess.TimeoutExpired:
        return {'status': 'BLOCKED', 'reason': 'Sign-in timed out.',
                'fix': "I'll start again. Finish signing in within 15 minutes."}, 2
    except OSError:
        return {'status': 'BLOCKED', 'reason': locked_runtime.failure()}, 2
    if proc.returncode in (0, 2, 3):
        try:
            response = json.loads(locked_runtime.decode_utf8(proc.stdout))
        except ValueError:
            response = None
        if isinstance(response, dict):
            return response, proc.returncode
    # Launcher errors can contain package-source URLs. Do not log or echo either stream.
    return {'status': 'BLOCKED', 'reason': locked_runtime.failure(proc.stderr, features=features)}, 2


GUID = re.compile(r'^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$')


def powerbi_report(link):
    """The canonical report address and stable source id of a Power BI Service report link.
    A page, a query string or a trailing slash is dropped: the fetch reads the whole report."""
    from urllib.parse import urlsplit  # noqa: PLC0415
    parts = urlsplit(str(link or '').strip())
    host = (parts.hostname or '').lower()
    if parts.scheme != 'https' or not (host == 'powerbi.com' or host.endswith('.powerbi.com')):
        raise ValueError('That isn\'t a Power BI report link. Open the report in Power BI and copy its address.')
    segments = [s for s in parts.path.split('/') if s]
    lower = [s.lower() for s in segments]
    if 'groups' not in lower or lower.index('groups') + 1 >= len(segments):
        raise ValueError('That isn\'t a Power BI report link. Open the report in Power BI and copy its address.')
    at = lower.index('groups')
    workspace = segments[at + 1]
    report = segments[at + 3] if len(segments) > at + 3 and lower[at + 2] == 'reports' else None
    if not GUID.match(workspace):
        raise ValueError('That report is in My workspace, which can\'t be read directly. '
                         'Take it from the browser instead.')
    if report is None or not GUID.match(report):
        raise ValueError('That link opens a workspace, not one report. Pick the report and copy its address.')
    workspace, report = workspace.lower(), report.lower()
    return (f'https://app.powerbi.com/groups/{workspace}/reports/{report}',
            f'powerbi:{workspace}:{report}')


def powerbi_config(target, dialect, sign_in=None):
    """The run settings for one Power BI report fetched with its semantic model."""
    settings = {'targets': [target], 'with_model': True}
    if sign_in:
        settings['sign_in'] = sign_in
    return {'version': 1, 'scope': 'powerbi-report', 'dialect': dialect, 'mode': 'standalone',
            'inputs': {'history': [], 'schema': [], 'bi': ['powerbi-fabric'], 'sql_check': None},
            'settings': {'powerbi-fabric': settings}, 'witness_mode': 'parse',
            'publish': ['files'], 'observers': []}


def sign_in_seen(log_text):
    """What the fetch's own log says about the sign-in: `signed_in` after a new sign-in,
    `saved` when an earlier one was reused, `not_shown` otherwise."""
    if 'Signed in.' in log_text:
        return 'signed_in'
    if 'Using your saved Power BI sign-in.' in log_text:
        return 'saved'
    return 'not_shown'


def fetch_powerbi(root, run, link, dialect, model, features=(), approval_mode='auto', sign_in=None,
                  config=None):
    """One command for a Power BI report link: set up the runtime with the `powerbi` feature
    when missing, write the run settings, prepare, and advance to the first step that needs an
    answer. Meant to run as a background command while the person is in the conversation:
    the sign-in opens in their browser and answers on this machine with no terminal, and each
    engine line is relayed as it comes. Running it again resumes the same build."""
    target, source_id = powerbi_report(link)
    dialect = str(dialect or '').strip().lower()
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', dialect):
        raise ValueError('Name the warehouse\'s SQL dialect, for example snowflake.')
    run = ordinary(run)
    config = ordinary(config) if config else ordinary(run.parent / 'private' / 'engine-config.json')
    doc = powerbi_config(target, dialect, sign_in)
    if config.is_file() and json.loads(config.read_text(encoding='utf-8')) != doc:
        raise ValueError('This build was started with other settings. Start a new build for this report.')
    ready = setup(root, sorted({'powerbi', *features}))
    if ready.get('status') != 'ready':
        return ready, 2
    if not config.is_file():
        write(config, doc)
    os.environ[ATTENDED] = '1'
    prepared, code = invoke(root, 'prepare', ['--run', str(run), '--config', str(config),
                                              '--approval-mode', approval_mode])
    if code or prepared.get('status') != 'prepared':
        return prepared, code or 2
    log = run / 'engine.log'
    start = log.stat().st_size if log.is_file() else 0
    result, code = invoke(root, 'advance', ['--run', str(run), '--model', model])
    try:
        with log.open('rb') as handle:
            handle.seek(start)
            text = handle.read().decode('utf-8', 'replace')
    except OSError:
        text = ''
    result.update({'sign_in': sign_in_seen(text), 'source_id': source_id, 'report': target,
                   'runtime': str(ordinary(root)), 'engine_run': str(run), 'config': str(config)})
    return result, code


PAGE_SCOPE = HERE / 'host' / 'page_scope.py'


def _page_scope():
    """The engine's own page matching (stdlib only), so this host and the engine's A2 decide
    the same way what a pick means."""
    import importlib.util  # noqa: PLC0415
    spec = importlib.util.spec_from_file_location('metrics_page_scope', PAGE_SCOPE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record_pages(run, pages=None, every=False):
    """Write the pages the person chose to `<run>/page_scope.json`. run.yml cannot change once
    the report is fetched, so the pick is its own record, which the engine's A2 reads."""
    import datetime  # noqa: PLC0415
    names = [str(p).strip() for p in pages or [] if str(p or '').strip()]
    if every and names:
        raise ValueError('Name some pages or every page, not both.')
    if not every and not names:
        raise ValueError('Name the pages the person chose, or every page.')
    if len(names) > 200 or any(len(n) > 300 or any(ord(c) < 32 for c in n) for n in names):
        raise ValueError('Those page names can\'t be read. Use the names the report shows.')
    doc = {'contract_version': '1.0', 'pages': [] if every else list(dict.fromkeys(names)),
           'all': bool(every),
           'recorded_at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')}
    run = ordinary(run)
    write(run / 'page_scope.json', doc)
    return doc


def _a2_scope(run):
    """What the engine's A2 last ran with: (whether it ran, the digest of its pages)."""
    try:
        stages = json.loads((run / 'manifest.json').read_text(encoding='utf-8')).get('stages') or []
    except (OSError, ValueError):
        return False, None
    entry = next((s for s in reversed(stages) if s.get('stage') == 'a2_question_units'), None)
    if not entry:
        return False, None
    return True, str((entry.get('counts') or {}).get('page_scope') or 'none')


def _scope_summary(run):
    try:
        doc = json.loads((run / 'question_units.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    scope = doc.get('page_scope')
    if not isinstance(scope, dict):
        return None
    return {**scope, 'tiles': len(doc.get('units') or [])}


def scope_pages(root, run, pages=None, every=False, model=None):
    """Record the person's pages and, when the build already read the report with other pages,
    advance it once so it rebuilds from these before anyone answers its first step. A build
    not yet at the report reads them when it gets there."""
    run = ordinary(run)
    doc = record_pages(run, pages, every)
    result = {'status': 'recorded', 'pages': doc['pages'], 'all': doc['all'],
              'record': str(run / 'page_scope.json')}
    ran, before = _a2_scope(run)
    if not ran or not (run / 'module.json').is_file():
        result['next'] = 'The build reads these pages when it reaches the report\'s tiles.'
        return result, 0
    if _page_scope().digest(doc) == before:
        result['scope'] = _scope_summary(run)
        result['next'] = 'The build already covers these pages.'
        return result, 0
    if not model:
        result['next'] = 'Advance the build once (with --model) before answering its next step: it rebuilds from these pages.'
        return result, 0
    try:
        advanced, code = invoke(root, 'advance', ['--run', str(run), '--model', model])
    except (ValueError, OSError) as exc:
        # The pick is saved either way: the build's next advance rebuilds from it.
        why = str(exc) if isinstance(exc, ValueError) else 'The metric tools couldn\'t be reached.'
        result['next'] = (f'{why} Advance the build once it is free, before answering its next step: it then '
                          'rebuilds from these pages.')
        return result, 0
    advanced.update({'pages': doc['pages'], 'all': doc['all'], 'record': result['record'],
                     'scope': _scope_summary(run)})
    return advanced, code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    configure = commands.add_parser('setup')
    configure.add_argument('--feature', action='append', choices=FEATURES, default=[])
    configure.add_argument('--demo', action='store_true', help='Use the SQLite samples without DuckDB.')
    configure.add_argument('--new-run', action='store_true', help='Allow a new job to use this release beside an older one.')
    commands.add_parser('discover')
    stage = commands.add_parser('stage-input')
    stage.add_argument('--source', required=True)
    stage.add_argument('--source-id', help='Stable source-system asset key, independent of download filename.')
    stage.add_argument('--destination', required=True)
    prepare = commands.add_parser('prepare')
    prepare.add_argument('--run', required=True)
    prepare.add_argument('--config', required=True)
    prepare.add_argument('--approval-mode', choices=('ask', 'auto'), default='auto')
    prepare.add_argument('--carry-from', help='An earlier run over the same dashboard: its answers are reused and only '
                         'new statements are asked about')
    extract = commands.add_parser('powerbi-extract', help='Fetch workspace definitions using the Power BI connector.')
    extract.add_argument('link', help='Power BI workspace or report link.')
    extract.add_argument('options', nargs=argparse.REMAINDER, help='Additional Power BI extraction options.')
    report = commands.add_parser('powerbi-report', help='Set up, prepare and fetch one Power BI report link.')
    report.add_argument('--link', required=True)
    report.add_argument('--run', required=True)
    report.add_argument('--dialect', required=True)
    report.add_argument('--model', required=True)
    report.add_argument('--feature', action='append', choices=FEATURES, default=[])
    report.add_argument('--approval-mode', choices=('ask', 'auto'), default='auto')
    report.add_argument('--sign-in', choices=('browser', 'device'))
    report.add_argument('--config')
    scope = commands.add_parser('pages', help='Record the report pages the person chose; the build covers only those.')
    scope.add_argument('--run', required=True)
    scope.add_argument('--page', action='append', default=[], help='A chosen page, by the name the report shows.')
    scope.add_argument('--all', action='store_true', help='Every page: nothing is left out.')
    scope.add_argument('--model', help='The model answering the build, to rebuild from these pages at once.')
    for name in ('advance', 'status', 'parity-plan', 'export'):
        sub = commands.add_parser(name)
        sub.add_argument('--run', required=True)
        if name == 'advance':
            sub.add_argument('--model', required=True)
        if name == 'export':
            sub.add_argument('--context', required=True)
            sub.add_argument('--parity')
    args = parser.parse_args(argv)
    try:
        if args.command == 'setup':
            result = setup(args.runtime, args.feature, demo=args.demo, new_run=args.new_run)
            code = 2 if result['status'] == 'BLOCKED' else 0
        elif args.command == 'pages':
            result, code = scope_pages(args.runtime, args.run, args.page, args.all, args.model)
        elif args.command == 'powerbi-extract':
            result = setup(args.runtime, ['powerbi'])
            if result['status'] == 'ready':
                result, code = invoke(args.runtime, args.command, ['--extract-args', args.link, *args.options])
                if result is None:
                    return code
            else:
                code = 2
        elif args.command == 'powerbi-report':
            result, code = fetch_powerbi(args.runtime, args.run, args.link, args.dialect, args.model,
                                         args.feature, args.approval_mode, args.sign_in, args.config)
        else:
            forwarded = []
            for name in ('run', 'config', 'model', 'context', 'approval_mode', 'parity', 'source', 'destination', 'source_id',
                         'carry_from'):
                if hasattr(args, name) and getattr(args, name) is not None:
                    forwarded += ['--' + name.replace('_', '-'), str(getattr(args, name))]
            result, code = invoke(args.runtime, args.command, forwarded)
    except (ValueError, OSError, KeyError) as exc:
        result, code = {'status': 'BLOCKED', 'reason': str(exc),
                        'fix': getattr(exc, 'fix', None)
                        or 'This needs fixing before the build can go on.'}, 2
    if args.command in ('prepare', 'advance', 'export', 'powerbi-report') and code in (0, 3):
        result.update(_hand_over(args.run, args.command))
    print(json.dumps(result, ensure_ascii=False))
    if result.get('show_first'):
        # A session filtered this result to a few keys and lost the step it was told (validation run G, 2026-11-25).
        print('show_first, as in this result (show it once):\n' + result['show_first'], file=sys.stderr)
    if args.command in ('powerbi-report', 'pages') and code == 3:
        # It runs as a background task the app watches, which shows a non-zero exit as "failed": a pause at the first
        # gate is this command's normal end (0.9.76's live run showed "failed" the moment sign-in worked). The result's
        # `status` and `gate` still say it paused.
        return 0
    return code


def _hand_over(run, command):
    """Metrics mode follows the engine directly. A guided build hands its chips to the foreground wait when running."""
    fields = {}
    try:
        engine = Path(run).resolve()
        folder = engine.parent
        guided = (folder / 'run.json').is_file()
        if guided:
            wait = ("In the session that talks to the person (a helper ignores this): run `PROJECT drafts --wait` "
                    "now, in this same turn. It hands over what this step made, as the chip to show, and names the "
                    "next helper to start. The chip is the update: add no words of your own about the step, the "
                    "engine or its files.")
            fields['visual'] = wait
        elif command == 'powerbi-report' or not (folder / 'state.json').is_file():
            return fields

        build = Path(__file__).resolve().parents[3] / 'analytics-build' / 'scripts'
        sys.path.insert(0, str(build))
        import side_view
        if not guided:
            return side_view.handed(side_view.show_metrics_due(folder, engine))
        if not side_view.waiting(folder):
            shown = side_view.show_due(folder, run)
            if shown:
                fields.update(show_first=shown, visual=side_view.SHOW_FIRST + ' Then, ' + wait)
    except Exception:  # noqa: BLE001 - an unreadable moment never blocks the engine
        pass
    return fields
