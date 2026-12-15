"""Executed only in the isolated module environment. Engine stages use the maintained common contracts."""
import argparse
import base64
import contextlib
import dataclasses
import hashlib
from importlib import metadata
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import traceback

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from driver import locked_runtime, ordinary, runtime_features, snapshot, write
from terminal_io import Transcript, relaying, run as run_with_terminal


def load(path):
    return json.loads(ordinary(path).read_text(encoding='utf-8'))


def digest(path):
    with ordinary(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def stage_input(source, destination, source_id=None):
    """Read the selected asset once, then keep all further processing in the project."""
    source, destination = ordinary(source), ordinary(destination)
    if not source.exists():
        raise ValueError('I can\'t find that file or folder.')
    if source == destination or (source.is_dir() and destination.is_relative_to(source)):
        raise ValueError('Keep the private capture directory outside the selected source.')
    if source_id is not None and (not isinstance(source_id, str) or not source_id.strip()
                                  or any(ord(c) < 32 for c in source_id)):
        raise ValueError('Use a nonempty stable source identity from the selected asset metadata.')
    namespace = 'asset-' + hashlib.sha256(source_id.encode()).hexdigest()[:24] if source_id is not None else None

    def relative(path):
        if source.is_file():
            name = namespace + source.suffix.lower() if namespace else source.name
            return Path(name + ('.manifest.json' if path != source else ''))
        return (Path(namespace) if namespace else Path()) / path.relative_to(source)

    files = [source] if source.is_file() else sorted(p for p in source.rglob('*') if p.is_file() or p.is_symlink())
    for path in files:
        ordinary(path)
        if path.name == 'staged-input.json':
            raise ValueError('The selected source uses the reserved capture manifest name.')
        if any(part in ('.git', '.aws', '.ssh') for part in path.relative_to(source.parent if source.is_file() else source).parts):
            raise ValueError('That folder holds repository or credential files. Pick the folder that holds only the dashboard files.')
        if path.name == '.env' or path.name.startswith('.env.') or path.suffix.lower() in ('.pem', '.key', '.p12', '.pfx', '.keychain'):
            raise ValueError('That folder holds credential files, so I won\'t read it. Pick a folder with only the dashboard files.')
    sidecar = source.with_name(source.name + '.manifest.json')
    if source.is_file() and sidecar.is_file():
        ordinary(sidecar)
        files.append(sidecar)
    if not files:
        raise ValueError('That folder is empty.')
    marker = destination / 'staged-input.json'
    if destination.exists() and any(destination.iterdir()):
        if (not marker.is_file() or load(marker).get('source_id') != source_id
                or (source_id is None and load(marker).get('source') != str(source))):
            raise ValueError('Use an empty capture directory or resume the same selected source.')
        recorded = {item['path']: item['sha256'] for item in load(marker)['files']}
        selected = {relative(path).as_posix(): digest(path)
                    for path in files}
        captured = {path.relative_to(destination).as_posix() for path in destination.rglob('*')
                    if path.is_file() and path != marker}
        if selected != recorded or captured != set(recorded):
            raise ValueError('The file changed since I first read it. I\'ll read it again as a new source.')
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    records = []
    for path in files:
        rel = relative(path)
        target = ordinary(destination / rel)
        if target.exists() and digest(target) != digest(path):
            raise ValueError('The file changed since I first read it. I\'ll read it again as a new source.')
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(path, target)
            target.chmod(0o600)
        records.append({'path': rel.as_posix(), 'sha256': digest(target)})
    write(destination / 'staged-input.json', {'source': str(source), 'source_id': source_id, 'files': records})
    return {'status': 'staged', 'path': str(destination / relative(source) if source.is_file() else destination / namespace if namespace else destination),
            'files': len(records), 'remote_writes': False}


def engine_identity():
    data, sha = snapshot()
    changed = "The metric tools on this machine were changed. I'll set up a fresh copy."
    try:
        dist = metadata.distribution('atlan-analytics-engine')
        files = dist.files
        if dist.version != data['package']['version'] or not files:
            raise ValueError(changed)
        # Every packaged file, data included, as the source comparison covered; RECORD and
        # the installer's own files under .dist-info carry no hash.
        files = [file for file in files if not file.parts[0].endswith('.dist-info')]
        module_file = 'metrics_agent/__init__.py'
        if module_file not in {file.as_posix() for file in files}:
            raise ValueError(changed)
        for file in files:
            if file.hash is None or file.hash.mode != 'sha256':
                raise ValueError(changed)
            with dist.locate_file(file).open('rb') as handle:
                hashed = hashlib.file_digest(handle, 'sha256').digest()
            if base64.urlsafe_b64encode(hashed).rstrip(b'=').decode() != file.hash.value:
                raise ValueError(changed)
        import metrics_agent

        installed = dist.locate_file(module_file).resolve()
        if Path(metrics_agent.__file__).resolve() != installed:
            raise ValueError(changed)
    except (ImportError, OSError) as exc:
        raise ValueError(changed) from exc
    return data['commit'], sha


def discover():
    from metrics_agent import interview as setup
    from metrics_agent import plugs
    detected = setup.detect()
    return {'status': 'ok', 'module': 'metrics', 'plugs': plugs.listing(),
            'requirements': [{'plug': p.name, 'kind': p.kind, 'custody': p.custody,
                              'custodian': p.custodian,
                              'credential_routes': [dataclasses.asdict(r) for r in p.routes()],
                              'setup_questions': {role: [dataclasses.asdict(q) for q in questions]
                                                  for role, questions in
                                                  (getattr(p.cls, 'setup_questions', {}) or {}).items()}}
                             for p in detected.plugs.values()],
            'note': 'Reuse known answers. Credentials remain in the environment; these are variable names only.'}


def local_config(path):
    from metrics_agent import run_config
    doc = run_config.load(path)
    if doc['publish'] != ['files'] or doc.get('observers'):
        raise ValueError('This module requires publish: [files] and no observers. The plugin owns publication.')
    return doc


def optional_readers_missing(doc):
    """Requirements for BI files this runtime cannot read, named before the run starts.

    A `.pbix` model is read through the optional `pbix` feature. Without it the run used to
    stop at its BI stage with a missing-module error, after the history lane had run. A
    `.pbix` that holds no model (a live-connection report) needs no reader: the run leaves it
    out and says why."""
    import importlib.util
    out = []
    for plug, settings in (doc.get('settings') or {}).items():
        bi = (settings or {}).get('bi') if isinstance(settings, dict) else None
        if not bi or not str(bi).lower().endswith('.pbix'):
            continue
        from metrics_agent import readers
        path = Path(str(bi)).expanduser()
        if readers.model_gap(path) is None and importlib.util.find_spec('pbixray') is None:
            out.append(f'Reading {path.name} needs the pbix feature. Run metrics setup with --feature pbix.')
    return '\n'.join(out)


def prepare(run, config, runtime, approval_mode='auto', carry_from=None):
    from metrics_agent import interview as setup
    run, config = ordinary(run), ordinary(config)
    doc = local_config(config)
    if (run / 'module.json').exists():
        state(run, runtime)
        receipt = load(run / 'module.json')
        if receipt['config_sha256'] != digest(config) or receipt['approval_mode'] != approval_mode:
            raise ValueError('Your build settings changed after this build started. Review them and I\'ll start a new one.')
        return {'status': 'prepared', 'run': str(run), 'reused': True}
    # The pages a person chose can be recorded before the build is prepared (`pages`).
    if run.exists() and any(p.name != 'page_scope.json' for p in run.iterdir()):
        raise ValueError('Use a new module run directory; existing engine runs require an explicit migration.')
    missing = optional_readers_missing(doc)
    if missing:
        return {'status': 'NEEDS_CONTEXT', 'requirements': missing,
                'fix': 'I\'ll set up the metric tools again with what this source needs, then start the build.'}
    # check_file performs the original plug/session checks, but never asks the setup interview.
    messages = io.StringIO()
    stream = Transcript(messages, sys.stderr) if relaying() else messages
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        code = setup.check_file(config, out=messages)
    if code:
        # Access/credential checks may name environment variables, not their values.
        return {'status': 'NEEDS_CONTEXT', 'requirements': messages.getvalue(),
                'fix': 'Fix these settings, or build without testing on your data. Untested metrics can still be saved.'}
    run.mkdir(parents=True, mode=0o700, exist_ok=True)
    # JSON is valid YAML. Keep resolved absolute input paths from the approved configuration.
    write(run / 'run.yml', doc)
    commit, sha = engine_identity()
    write(run / 'module.json', {'module': 'metrics', 'commit': commit, 'source_sha256': sha,
                               'config_sha256': digest(config), 'run_config_sha256': digest(run / 'run.yml'),
                               'runtime': str(runtime), 'status': 'prepared', 'approval_mode': approval_mode})
    out = {'status': 'prepared', 'run': str(run), 'commit': commit, 'config': str(run / 'run.yml')}
    if carry_from:
        out['carried'] = carry(ordinary(carry_from), run, commit)
    return out


# The gates whose answers a later run over the same sources can reuse as they are, and the two
# that answer per statement, whose answers go to `carried-*.json` so the run asks only about the
# statements they do not cover. The merge, the cards and the links are never carried: a run that
# adds sources must merge everything again, or a duplicate across the sources survives.
WHOLE = ('a3b', 'c3')
PER_STATEMENT = {'m2': 'queries', 'x1': 'statements'}


def carry(source, run, commit):
    """Copy an earlier run's gate answers into this new run: the dashboard's statements keep their ids."""
    receipt = load(source / 'module.json') if (source / 'module.json').is_file() else None
    if not receipt or receipt.get('commit') != commit:
        raise ValueError('Carry answers only from a run on this same runtime; prepare without --carry-from.')
    counts = {}
    for gate in WHOLE:
        for f in sorted((source / 'answers' / gate).glob('*.json')):
            write(run / 'answers' / gate / f.name, load(f))
            counts[gate] = counts.get(gate, 0) + 1
    for gate, key in PER_STATEMENT.items():
        rows = []
        for f in sorted((source / 'answers' / gate).glob('*.json')):
            doc = load(f)
            rows += [r for r in (doc.get(key) or []) if isinstance(r, dict)] if isinstance(doc, dict) else []
        if rows:
            write(run / 'answers' / gate / f'carried-{source.name}.json', {key: rows})
            counts[gate] = len(rows)
    return counts


def state(run, runtime):
    run = ordinary(run)
    receipt = load(run / 'module.json')
    commit, sha = engine_identity()
    if receipt['commit'] != commit or receipt['source_sha256'] != sha or receipt['runtime'] != str(runtime):
        raise ValueError('This project has to continue with the tools it was built with.')
    if receipt['run_config_sha256'] != digest(run / 'run.yml'):
        raise ValueError('Your build settings changed after this build started. Review them and I\'ll start a new one.')
    local_config(run / 'run.yml')
    return run, receipt


# What each gate's answer file holds at its top level, so the author does not have to read the
# ingest to find out. The keys are the ones each ingest reads; the item fields are in the
# prompt's own `fields`, and the gates whose ingest validates against a schema name it.
ANSWER_SHAPES = {
    'a3b': {'findings': [], 'rules': []},
    'c3': {'items': []},
    'm2': {'queries': []},
    'x1': {'statements': []},
    'x2': {'metrics': []},
    'x3': {'metrics': []},
    'x4': {'relationships': []},
}
ANSWER_SCHEMAS = {'x3': 'authored_metric_cards.schema.json', 'x4': 'metric_relationships.schema.json'}


def answer_contract(run, gate):
    """The answer's top-level shape, the prompt's field list and the validating schema, if any."""
    contract = {}
    if gate in ANSWER_SHAPES:
        contract['answer_shape'] = ANSWER_SHAPES[gate]
    try:
        fields = load(run / f'{gate}_prompt.json').get('fields')
    except (OSError, ValueError):
        fields = None
    if fields:
        contract['answer_fields'] = fields
    if gate in ANSWER_SCHEMAS:
        # The plugin's byte-identical copy: the installed package lives in uv's per-run
        # environment, which is gone before the subagent reads the path.
        schema = Path(__file__).resolve().parent / 'host' / ANSWER_SCHEMAS[gate]
        if schema.is_file():
            contract['answer_schema'] = str(schema)
    return contract


BATCHED_GATES = ('m2', 'x1', 'x2', 'x3')
# Each step for what it does: the app shows a subagent's name to the person, so it is never a gate's.
STEP_NAMES = {'m2': 'Write each question', 'x1': 'Find metrics and saved queries',
              'x2': 'Merge duplicate metrics', 'x3': 'Add detailed information to each metric and saved query'}


# The other authored gates, as the person would name them: short enough to write in the session that talks to them.
OTHER_STEP_NAMES = {'a3b': "Check each tile's SQL", 'c3': "Write each tile's question", 'x4': 'Link related metrics'}


def authored_step(gate):
    """How an authored gate outside the batched steps is written, and its name in the person's words. Runs that
    handed these to subagents the session waited on, named for the gate's id, kept waiting through the batched
    steps too, so no chip came while they ran."""
    if gate not in OTHER_STEP_NAMES:
        return None
    name = OTHER_STEP_NAMES[gate]
    return {'name': name,
            'say': (f'Write this gate in this session, as `{name}`. Say nothing in the chat about who writes it or how '
                    f'big it is.')}


# The command the person's shell runs: Windows has no python3, so name this version through its py launcher.
PYTHON = f'py -{sys.version_info[0]}.{sys.version_info[1]}' if sys.platform == 'win32' else 'python3'


def batch_progress(run, gate):
    """What the person sees while a batched gate is answered: each saved file on the side page as it lands, and
    in the chat, the step's chip when the step ends."""
    project = Path(__file__).resolve().parents[3] / 'analytics-build' / 'scripts' / 'project.py'
    if gate not in BATCHED_GATES or not project.is_file() or not (run.parent / 'run.json').is_file():
        return None
    wait = f'{PYTHON} "{project}" --run-dir "{run.parent}" drafts --engine-dir "{run.name}" --wait'
    # Where the Analytics Toolkit drives the build, its `metrics step` hands over each step's chip: a say naming `visual
    # next` sent a Codex run to `toolkit.py visual next`, which no toolkit noun takes (validation of PR 270 at bfa8f098).
    toolkit = os.environ.get('ATLAN_ANALYTICS_DRIVER') == 'toolkit'
    shown = ("When a step ends, the toolkit's `metrics step` hands over its chip: run no `visual` command. " if toolkit else
             'When a step ends, run `visual next` first (it is quick) and show what it gives in the same '
             'message that starts the next step\'s subagent. When something is ready to show, run `visual '
             'next`. ')
    shares = ({'split': f'{PYTHON} "{project}" --run-dir "{run.parent}" split --engine-dir "{run.name}"'}
              if gate == 'x3' else {})
    # Every host waits for the build in one turn (the team, 2026-11-19): a turn that ends without words is sent back for
    # them, in the desktop app and in Claude Code's terminal alike, while a turn that keeps going is not.
    return {'wait': wait, 'name': STEP_NAMES[gate], **shares,
            'say': (f'A fresh subagent named `{STEP_NAMES[gate]}`, started in the background (never one this session '
                    'waits on), writes this gate in numbered batch files, runs no drafts command and never advances '
                    'the engine'
                    + ('; first run `split`, which shares the metrics among up to five subagents and gives each its '
                       'brief. ' if shares else '. ') +
                    'The session that talks to the person stays in one turn while the build runs: it runs `wait` in '
                    'the foreground (a ten-minute timeout, or `--timeout` under a shorter limit), does what each line it '
                    'prints says, and runs it again in the same message. On a batch, set the task list to `task_list`. '
                    + shown + 'When every answer is saved or every share is back, advance once: this session is the only '
                    'one that advances. On a quiet spell, check the subagents. It never '
                    'ends the turn between waits (a turn that ends without words '
                    'is sent back for them) and writes nothing of its own between chips, apart from the line a quiet '
                    'spell hands over where there is no task list, a problem, or an answer when asked: a step\'s own chip names the '
                    'step that starts, so no line of yours names it again; never that the step is still running; never '
                    'the engine\'s results or counts (accepted, cards, pairs, a check\'s own name), nor your own '
                    'tooling (scripts, retries, setup). The app shows each command\'s description to the person: '
                    'describe each as what it does for them ("Showing what\'s new", "Building your agent"), never a '
                    'chip, the engine, a gate, a folder or a record. The side page shows each batch as it lands, so no '
                    'batch goes in the chat. With no background subagent, write the gate in that session'
                    + ('.' if toolkit else ' and run `visual next` once the gate is accepted.'))}


def last_stage_output(text):
    """The engine's output from the last stage it ran: the one that paused or failed.
    The whole run's output stays in engine.log."""
    start = text.rfind('\n=== ')
    return text[start + 1:] if start >= 0 else text


def blocked_reason(run):
    """The message the blocked stage recorded on the manifest, when it recorded one."""
    try:
        stages = load(run / 'manifest.json').get('stages') or []
    except (OSError, ValueError):
        return None
    failed = next((s for s in reversed(stages) if s.get('verdict') == 'blocked'), None)
    if failed and failed.get('notes'):
        return f"{failed.get('stage')}: {failed['notes']}"
    return None


def advance(run, runtime, model):
    run, receipt = state(run, runtime)
    env = dict(os.environ, METRICS_AGENT_MODEL=model)
    # Never pass publishing flags or a second interview. Upstream owns stage order and resume.
    proc = run_with_terminal([sys.executable, '-P', '-m', 'metrics_agent.cli', 'run', '--run', str(run),
                              '--config', str(run / 'run.yml')], env=env)
    log = run / 'engine.log'
    ordinary(log)
    with log.open('a', encoding='utf-8') as handle:
        os.chmod(log, 0o600)
        handle.write(proc.stdout + proc.stderr)
    receipt['status'] = 'complete' if proc.returncode == 0 else 'paused' if proc.returncode == 3 else 'blocked'
    receipt.pop('outputs', None)
    result = {'status': receipt['status'], 'run': str(run), 'log': str(log), 'engine_exit': proc.returncode,
              'approval_mode': receipt['approval_mode']}
    if proc.returncode == 0:
        receipt['producer'] = 'metrics-agent/' + model
        outputs = ['verified_queries.json', 'metric_cards.json', 'metric_relationships.json']
        for evidence in ('verify_report.json', 'question_units.json'):
            if (run / evidence).is_file():
                outputs.append(evidence)
        receipt['outputs'] = {name: digest(run / name) for name in outputs}
    elif proc.returncode == 3:
        from metrics_agent.stages.run import GATES
        # The runner's pause message is authoritative, including refused ingests. A pause at
        # consistency/tracing is deliberately not represented as an ordinary authored gate.
        match = re.search(r'waiting at the (\w+) gate|\b(\w+)_ingest refused', proc.stderr)
        gate = next((g for g in match.groups() if g), '') if match else ''
        if gate in GATES:
            _, relative, _, skill = GATES[gate]
            result['gate'] = {'id': gate, 'prompt': str(run / f'{gate}_prompt.json'),
                              'instructions': str(runtime / 'source/gates' / skill / 'GATE.md'),
                              'answers': str(run / 'answers' / relative), 'requires_user_approval': False}
            result['gate'].update(answer_contract(run, gate))
            if gate == 'x3' and (run / 'x3_repair.json').is_file():
                result['gate']['repair'] = str(run / 'x3_repair.json')
            progress = batch_progress(run, gate)
            if progress:
                result['gate']['after_each_batch'] = progress
            elif authored_step(gate):
                result['gate'].update(authored_step(gate))
        result['feedback'] = last_stage_output(proc.stderr)
    else:
        result['reason'] = (blocked_reason(run)
                            or 'The build stopped partway. I\'ll read the log on this machine and fix the cause.')
        result['feedback'] = last_stage_output(proc.stderr)
    receipt['last_result'] = result
    write(run / 'module.json', receipt)
    return result, 3 if proc.returncode == 3 else 0 if proc.returncode == 0 else 2


def own_message(exc):
    """The message of an error this module or the core engine wrote itself, else None.

    A plain ValueError and the core's own errors (`metrics_agent.*`, such as a run
    configuration's ConfigError) carry text the engine authored: the setting, the file, what
    to change. Anything else can come from a connector and carry a connection string or a
    source row, so only its type is said."""
    module = (type(exc).__module__ or '').split('.')[0]
    if type(exc) is ValueError or (isinstance(exc, ValueError) and module == 'metrics_agent'):
        return str(exc)[:600] or None
    return None


def main():
    locked_runtime.restore_cwd()
    parser = argparse.ArgumentParser()
    parser.add_argument('--feature', action='append', default=[])
    parser.add_argument('--extract-args', nargs=argparse.REMAINDER)
    parser.add_argument('command', choices=('discover', 'stage-input', 'prepare', 'advance', 'status', 'parity-plan',
                                             'export', 'powerbi-extract'))
    for name in ('runtime', 'run', 'config', 'model', 'context', 'parity', 'source', 'destination', 'source-id', 'carry-from'):
        parser.add_argument('--' + name)
    parser.add_argument('--approval-mode', choices=('ask', 'auto'), default='auto')
    args = parser.parse_args()
    runtime = ordinary(args.runtime)
    try:
        from bundled_engine import activate
        features = runtime_features(runtime, snapshot()[1])
        if args.feature != features:
            raise ValueError('The selected metric tools changed. Start this step again.')
        activate(features)
        engine_identity()
        code = 0
        if args.command == 'powerbi-extract':
            if 'powerbi' not in features or not args.extract_args:
                raise ValueError('Select the Power BI connector and provide a workspace link.')
            from metrics_agent_powerbi import pbi_definition_extract as extractor
            sys.argv = [extractor.__file__, *args.extract_args]
            return extractor.main()
        if args.command == 'discover':
            result = discover()
        elif args.command == 'stage-input':
            result = stage_input(args.source, args.destination, args.source_id)
        elif args.command == 'prepare':
            result = prepare(args.run, args.config, runtime, args.approval_mode, args.carry_from)
            code = 2 if result['status'] == 'NEEDS_CONTEXT' else 0
        elif args.command == 'advance':
            result, code = advance(args.run, runtime, args.model)
        else:
            run, receipt = state(args.run, runtime)
            if args.command == 'status':
                result = receipt.get('last_result') or {'status': receipt['status'], 'run': str(run)}
            else:
                if receipt['status'] != 'complete' or not receipt.get('outputs'):
                    raise ValueError('The build isn\'t finished yet, so there\'s nothing to save.')
                if any(digest(run / name) != sha for name, sha in receipt['outputs'].items()):
                    raise ValueError('The results changed after the build finished. I\'ll check them again before saving.')
                if args.command == 'parity-plan':
                    from validation import plans
                    result = {'format': 1, 'outputs': receipt['outputs'],
                              'plans': plans(load(run / 'metric_cards.json'))}
                else:
                    from export import export_context
                    result = export_context(run, ordinary(args.context), receipt,
                                            load(args.parity) if args.parity else None)
        print(json.dumps(result))
        return code
    except (ValueError, OSError, KeyError, RuntimeError) as exc:
        # Do not echo connector exceptions, connection strings or raw source rows to chat.
        diagnostic = runtime / 'last-error.json'
        reason = own_message(exc)
        write(diagnostic, {'type': type(exc).__name__, **({'message': reason} if reason else {}),
                           'frames': [
            {'file': Path(frame.filename).name, 'line': frame.lineno, 'function': frame.name}
            for frame in traceback.extract_tb(exc.__traceback__)]})
        print(json.dumps({'status': 'BLOCKED', 'reason': reason or
                          f'Building metrics stopped with an error ({type(exc).__name__}).',
                          'diagnostic': str(diagnostic), 'fix': 'I\'ll fix the cause. No check is skipped.'}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
