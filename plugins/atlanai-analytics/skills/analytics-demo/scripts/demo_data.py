#!/usr/bin/env python3
"""Open a demo that lives in this skill: set up its working folder, then a setup run's requests.

    python3 demo_data.py open <demo> <folder>   # sets up <folder>/.atlan-analytics/demo/<demo>/
    python3 demo_data.py requests <demo> --run-dir <run>   # after the survey: prepare and scope requests

The flow commands (stages, questions and milestones are data in ../flow.json):
    python3 demo_data.py [--folder F] state                 # stage, open, next question, due chips, tracker
    python3 demo_data.py [--folder F] question <id>         # the card, default first; `plain` with no question tool
    python3 demo_data.py [--folder F] choose <option-id>    # record a pick; returns what it leads to (`next`)
    python3 demo_data.py [--folder F] setup <demo>          # open, runtime, survey, load and bind, intent
    python3 demo_data.py [--folder F] build --sources S     # scope, history and the engine configuration
    python3 demo_data.py [--folder F] show [kind]           # the next due chip or card
    python3 demo_data.py [--folder F] answered --question T # record an answered question

Each demo lives in a folder under this skill's assets/: its dashboard, CSVs and query history laid
out as a project, plus demo.json naming the dashboard file, the database to prepare and its schema.
A new demo is that folder (its demo.json carries its picker row and intent) and its facts file in references/
A run works in a folder of the person's, because preparation writes the database inside the folder
it surveyed and the plugin's own folder is not the person's to write in. The run's state is read
and written through the setup helper's Project. Standard library only; nothing is downloaded.

The plugin directory holds a plugin for review when a file is over 256 KiB or is binary, so the
skill ships some files in pieces and the working folder gets them whole: a big file as `<file>.part1`,
`<file>.part2`, … joined in order, and a Power BI template as its entries in `<name>.pbit.parts/`,
zipped back into `<name>.pbit`. To change one, edit the whole file, then split it again at line ends.
"""
import argparse
import io
import json
from pathlib import Path
import re
import sys
import zipfile

sys.dont_write_bytecode = True
SKILLS = Path(__file__).resolve().parents[2]
ASSETS = SKILLS / 'analytics-demo' / 'assets'
sys.path.insert(0, str(SKILLS / 'analytics-build' / 'scripts'))
from project import Project, ProjectError  # noqa: E402
import layout  # noqa: E402

MANIFEST = 'demo.json'
FIELDS = ('bi', 'database', 'schema')
PART = re.compile(r'(?P<name>.+)\.part(?P<n>[1-9][0-9]*)')
TEMPLATE_PARTS = '.pbit.parts'
# Power BI writes a template's entries in this order, each but [Content_Types].xml as UTF-16-LE.
TEMPLATE_ORDER = ('[Content_Types].xml', 'Version', 'DataModelSchema', 'Report/Layout', 'Settings', 'Metadata')
UTF8_ENTRIES = ('[Content_Types].xml',)


class DemoError(ValueError):
    pass


def demos():
    return sorted(p.name for p in ASSETS.iterdir() if (p / MANIFEST).is_file())


def manifest(demo):
    if demo not in demos():
        raise DemoError(f'No demo named {demo!r}. Choose one of: {", ".join(demos())}.')
    facts = json.loads((ASSETS / demo / MANIFEST).read_text(encoding='utf-8'))
    missing = [f for f in FIELDS if not facts.get(f)]
    if missing:
        raise DemoError(f'{demo}/{MANIFEST} is missing {", ".join(missing)}.')
    return facts


def files(demo):
    """The demo's files as its working folder holds them: {path: what the skill ships for it}."""
    source = ASSETS / demo
    shipped = {}
    for path in source.rglob('*'):
        if not path.is_file() or path == source / MANIFEST:
            continue
        relative = path.relative_to(source)
        template = next((p for p in relative.parents if p.name.endswith(TEMPLATE_PARTS)), None)
        part = PART.fullmatch(relative.name)
        if template is not None:
            whole = template.with_name(template.name[:-len('.parts')]).as_posix()
            shipped.setdefault(whole, {})[relative.relative_to(template).as_posix()] = path
        elif part:
            shipped.setdefault(relative.with_name(part['name']).as_posix(), {})[int(part['n'])] = path
        else:
            shipped[relative.as_posix()] = path
    return dict(sorted(shipped.items()))


def content(relative, shipped):
    """The bytes the working folder gets for one file."""
    if isinstance(shipped, Path):
        return shipped.read_bytes()
    if relative.endswith('.pbit'):
        names = [n for n in TEMPLATE_ORDER if n in shipped] + sorted(set(shipped) - set(TEMPLATE_ORDER))
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as template:
            for name in names:
                text = shipped[name].read_text(encoding='utf-8')
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                template.writestr(entry, text.encode('utf-8' if name in UTF8_ENTRIES else 'utf-16-le'))
        return buffer.getvalue()
    numbers = sorted(shipped)
    if numbers != list(range(1, len(numbers) + 1)):
        raise DemoError(f'{relative} ships parts {numbers}; a part is missing.')
    return b''.join(shipped[n].read_bytes() for n in numbers)


def open_demo(demo, folder):
    """Set up the demo's working folder, or bring an earlier one up to date with this skill: files
    the skill no longer ships are removed, and a database prepared from older CSVs is removed since
    its rows no longer match. Files the person added are never touched."""
    facts = manifest(demo)
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise DemoError(f'{folder} is not a folder. Choose an existing working folder.')
    layout.adopt(folder)
    target = layout.root(folder) / layout.DEMO / demo
    # The files placed last time, kept beside the working folder so its survey never reads them.
    ledger = target.parent / f'.{demo}-files.json'
    existed = target.is_dir()
    shipped = files(demo)
    wanted = list(shipped)
    try:
        placed = set(json.loads(ledger.read_text(encoding='utf-8'))) if ledger.is_file() else set()
    except ValueError:
        placed = set()
    removed = []
    for relative in sorted(placed - set(wanted)):
        stale = (target / relative).resolve()
        if stale.is_relative_to(target) and stale.is_file():
            stale.unlink()
            removed.append(relative)
    changed, total = [], 0
    for relative in wanted:
        data = content(relative, shipped[relative])
        total += len(data)
        destination = target / relative
        if destination.is_file() and destination.read_bytes() == data:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        changed.append(relative)
    ledger.write_text(json.dumps(wanted), encoding='utf-8')
    database = target / facts['database']
    if existed and database.exists() and any(r.startswith('data/') and r.endswith('.csv') for r in changed + removed):
        database.unlink()
    status = 'created' if not existed else 'refreshed' if changed or removed else 'current'
    return {'status': status, 'demo': demo, 'working_folder': str(target), 'files': len(wanted),
            'bytes': total, 'database_exists': database.exists()}


def requests(demo, run_dir):
    """Write the setup run's prepare and scope requests from its survey of the working folder, so the
    demo's fixed choices (its own CSVs as `schema.<file>`, the whole dashboard) are never worked out
    again. With the database already prepared, there is no prepare request: bind it."""
    facts = manifest(demo)
    run = layout.follow(Path(run_dir).expanduser()).resolve()
    try:
        if not (run / 'run.json').is_file():
            raise ValueError
        project = Project(run)
        state = project.current()
    except ValueError:
        raise DemoError("Survey the demo's working folder into this run first.") from None
    root = Path(state['source_root'])
    if root.parts[-3:] != (layout.ROOT, layout.DEMO, demo):
        raise DemoError(f'This run surveyed {root}, not the {demo} working folder. Open the demo and survey it.')
    surveyed = {s['path']: s for s in state['sources']}
    csvs = [r for r in files(demo) if r.startswith('data/') and r.endswith('.csv')]
    missing = [p for p in csvs + [facts['bi']]
               if p not in surveyed or (p in csvs and surveyed[p]['status'] != 'available')]
    if missing:
        raise DemoError(f'The survey is missing {", ".join(missing)}. Open the demo again, then survey it.')
    database = root / facts['database']
    result = {'status': 'ok', 'prepare': None, 'scope': None, 'bi': facts['bi'],
              'database': str(database), 'schema': facts['schema'], 'tables': len(csvs)}
    if not database.exists():
        project.write(project.root / 'demo-prepare.json', {'database': facts['database'], 'tables': [
            {'source_id': surveyed[p]['source_id'], 'table': facts['schema'] + '.' + Path(p).stem} for p in csvs]})
        result['prepare'] = str(project.root / 'demo-prepare.json')
    if surveyed[facts['bi']]['kind'] == 'powerbi':
        project.write(project.root / 'demo-scope.json', {'source_id': surveyed[facts['bi']]['source_id'], 'pages': ['all']})
        result['scope'] = str(project.root / 'demo-scope.json')
    return result

# ---------- the flow: the demo's tools on top of the helpers above ----------
# stages, questions and milestones are data (flow.json); the skill reads state and calls these.
import subprocess  # noqa: E402

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
BUILD = SKILLS / 'analytics-build' / 'scripts'
ENGINE = SKILLS / 'metrics-generation' / 'scripts' / 'analytics_agent.py'
FLOW = json.loads((SKILL / 'flow.json').read_text())
DATA = {k: FLOW[k] for k in ('stages', 'questions', 'milestones')}


class FlowError(Exception):
    pass


def run(cmd, python=sys.executable):
    import os
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    proc = subprocess.run([python] + [str(c) for c in cmd], capture_output=True, text=True, env=env)
    out = proc.stdout.strip()
    if proc.returncode != 0:
        raise FlowError((proc.stderr or out).strip()[-600:] or f'{cmd[0]} failed')
    try:
        return json.loads(out.splitlines()[-1]) if out else {}
    except (json.JSONDecodeError, IndexError):
        return {'text': out}


def project(run_dir, *args, python=sys.executable):
    pre = ['--run-dir', run_dir] if run_dir else []
    return run([BUILD / 'project.py', *pre, *args], python)




# ---------- the job record: picks and the run, beside the demo's working folder ----------

def job_path(folder):
    return Path(folder).resolve() / '.atlan-analytics' / 'demo-job.json'


def load_job(folder):
    p = job_path(folder)
    if p.exists():
        return json.loads(p.read_text())
    return adopt(folder) or {'picks': {}, 'answers': []}


def adopt(folder):
    """A demo run made before this file existed: carry on from it, never rebuild."""
    root = Path(folder).resolve() / '.atlan-analytics'
    for inter in sorted(root.glob('*/interaction.json')):
        try:
            if json.loads(inter.read_text()).get('flow') != 'demo':
                continue
        except (OSError, json.JSONDecodeError):
            continue
        demos_here = [d.name for d in (root / 'demo').glob('*') if d.is_dir()] if (root / 'demo').is_dir() else []
        job = {'picks': {'demo.setup.pick_demo': demos_here[0] if demos_here else '',
                         'demo.setup.ready_to_build': 'start', 'demo.scope.build_from': 'adopted'},
               'answers': [], 'run_dir': str(inter.parent), 'dataset': demos_here[0] if demos_here else None,
               'adopted': True}
        save_job(folder, job)
        return job
    return None


def save_job(folder, job):
    p = job_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(job, indent=1))


def on_offer():
    out = []
    for manifest in sorted((SKILL / 'assets').glob('*/demo.json')):
        d = json.loads(manifest.read_text())
        if 'picker' in d:
            out.append({'id': manifest.parent.name, **d['picker'], 'facts': d.get('facts'),
                        'dashboard_metrics': d.get('dashboard_metrics')})
    return sorted(out, key=lambda d: d.get('order', 99))


def facts_json(demo):
    return SKILL / manifest(demo)['facts']


def welcome(demo):
    md = facts_json(demo).with_suffix('.md').read_text()
    part = md.split('## The welcome', 1)[1]
    m = re.search(r'```\n(.*?)\n```', part, re.S)
    if not m:
        raise FlowError(f'No welcome block in {facts_json(demo).with_suffix(".md").name}.')
    return m.group(1)


# ---------- state ----------

def steps(job):
    run_dir = job.get('run_dir')
    if not run_dir or not Path(run_dir).is_dir():
        return {}
    try:
        listed = project(run_dir, 'checklist', '--flow', 'demo')
    except FlowError:
        return {}
    items = listed.get('checklist') or listed.get('steps') or []
    return {i.get('id'): i.get('status') for i in items if isinstance(i, dict)}


def holds(cond, job, done):
    kind, _, name = cond.partition(':')
    if kind == 'step':
        return done.get(name) == 'completed'
    if kind == 'picked':
        qid, _, opt = name.rpartition('.') if name.count('.') > 2 else (name, '', '')
        if opt:
            return job['picks'].get(qid) == opt
        return name in job['picks']
    return False


def state(folder, job=None):
    job = job or load_job(folder)
    done = steps(job)
    current = None
    for st in DATA['stages']['stages']:
        if st.get('repeat'):
            if all(holds(c, job, done) for c in [st['enters_when']]):
                current = st
            break
        if not all(holds(c, job, done) for c in st.get('done_when', [])):
            current = st
            break
    current = current or DATA['stages']['stages'][-1]
    nxt = None
    for q in current.get('questions', []):
        if q not in job['picks'] or current.get('repeat'):
            nxt = q
            break
    if current['id'] == 'setup' and 'demo.setup.ready_to_build' in job['picks'] and job['picks']['demo.setup.ready_to_build'] == 'start':
        nxt = None
    due = []
    if job.get('run_dir'):
        try:
            sys.path.insert(0, str(BUILD))
            import side_view  # noqa: E402
            due = [k for k in side_view.due(Path(job['run_dir'])) if k in side_view.STEPS]
        except Exception:
            due = []
    return {'stage': current['id'],
            'open': [c for c in current.get('done_when', []) if not holds(c, job, done)],
            'next_question': nxt, 'due': due,
            'allowed': current.get('tools', []),
            'tracker': [{'id': k, 'status': v} for k, v in done.items()],
            'run_dir': job.get('run_dir'), 'dataset': job.get('dataset')}


# ---------- questions ----------

def fill(text, ctx):
    return re.sub(r'\{(\w+)\}', lambda m: str(ctx.get(m.group(1), m.group(0))), text)


def plain(card):
    lines = [x for x in (card.get('text'), card.get('question')) if x]
    lines = ['\n\n'.join(lines)]
    lines += [f"{o['label']}: {o['description']}" for o in card['options']]
    return '\n'.join(lines)


def question(folder, qid, free_text=None):
    job = load_job(folder)
    q = DATA['questions'].get(qid)
    if q is None:
        raise FlowError(f'No question {qid}. Questions: {", ".join(k for k in DATA["questions"] if not k.startswith("_"))}.')
    demo = job.get('dataset')
    ctx = {}
    if demo:
        m = manifest(demo)
        ctx = {'firm': json.loads(facts_json(demo).read_text()).get('firm'),
               'dashboard_metrics': m.get('dashboard_metrics')}
    if 'composed_by' in q:  # a helper composes it from the run's files
        kind = q['composed_by'].split()[2]
        args = ['question', kind]
        if demo and kind in ('save', 'ready'):
            args += ['--data', facts_json(demo)]
        res = project(job.get('run_dir'), *args)
        return {'id': qid, 'composed': res, 'options_lead_to': q.get('options') or q.get('leads_to')}
    if qid == 'demo.setup.pick_demo':
        opts = [{'id': f'{qid}.{d["id"]}', 'label': d['label'], 'description': d['description']} for d in on_offer()]
        opts += [{'id': f'{qid}.{o["id"]}', 'label': o['label'], 'description': o['description']} for o in q['extra_options']]
        card = {'id': qid, 'header': q['header'], 'text': q['text'].rsplit(' Which', 1)[0], 'question': q['question'],
                'options': opts, 'default': opts[0]['id']}
    elif qid == 'demo.setup.ready_to_build':
        if not demo:
            raise FlowError('Pick a demo first: DEMO choose demo.setup.pick_demo.<demo>.')
        card = {'id': qid, 'header': q['header'], 'text': welcome(demo), 'question': '',
                'options': [{'id': f"{qid}.{o['id']}", 'label': o['label'], 'description': o['description']} for o in q['options']],
                'default': f"{qid}.{q['default']}"}
    else:
        text = q.get('text', '')
        if isinstance(text, list):
            text = '\n'.join(text)
        if q.get('free_text'):
            if not free_text:
                return {'id': qid, 'needs_free_text': q['free_text']}
            ctx['free_text'] = free_text
        ctx.setdefault('after_answer_text', free_text or '')
        checked = (job.get('check') or {})
        opts = []
        for o in q['options']:
            if o.get('when') == 'no check yet' and checked:
                o = {**o, 'description': o.get('description_after_check', o['description'])}
            if o.get('when') == 'no dashboard yet' and job.get('dashboard_built'):
                continue
            if o.get('when') == 'dashboard built' and not job.get('dashboard_built'):
                continue
            opts.append({'id': f"{qid}.{o['id']}", 'label': fill(o['label'], ctx), 'description': fill(o['description'], ctx)})
        default = f"{qid}.{q['default']}"
        opts.sort(key=lambda o: o['id'] != default)
        if q.get('mark_default', True):
            opts = [{**o, 'label': o['label'] + (' (Recommended)' if o['id'] == default else '')} for o in opts]
        card = {'id': qid, 'header': q.get('header', ''), 'text': fill(text, ctx).strip(), 'question': q['question'],
                'options': opts, 'default': default}
        native = q.get('max_native_options')
        if native and len(opts) > native:
            card['native_options'] = [o for o in opts if not o['id'].endswith('.own_data')][:native]
            card['native_text_tail'] = q.get('overflow_line')
    card['plain'] = plain(card)
    return card


def leads(qid, opt):
    q = DATA['questions'][qid]
    if qid == 'demo.setup.pick_demo':
        return 'load analytics-build' if opt == 'own_data' else q['leads_to']
    if 'options' in q and isinstance(q['options'], list):
        return next((o.get('leads_to') for o in q['options'] if o['id'] == opt), None)
    if isinstance(q.get('options'), dict):
        return (q['options'].get(opt) or {}).get('leads_to')
    return q.get('leads_to')


def choose(folder, option_id, evidence=None):
    qid, _, opt = option_id.rpartition('.')
    if qid not in DATA['questions']:
        raise FlowError(f'No question {qid}.')
    job = load_job(folder)
    job['picks'][qid] = opt
    if evidence:
        job.setdefault('evidence', {})[qid] = evidence
    if qid == 'demo.setup.pick_demo' and opt != 'own_data':
        if opt not in {d['id'] for d in on_offer()}:
            raise FlowError(f'No demo {opt}. Demos: {", ".join(d["id"] for d in on_offer())}.')
        job['dataset'] = opt
    if qid == 'demo.save.where_to_keep' and opt == 'local' and job.get('run_dir'):
        project(job['run_dir'], 'journey', 'keep-local')
    if qid == 'demo.ask.after_answer' and opt == 'dashboard_built' and job.get('run_dir'):
        job['dashboard_built'] = True
        project(job['run_dir'], 'journey', 'dashboard', '--answer', 'built')
    save_job(folder, job)
    return {'recorded': option_id, 'next': leads(qid, opt), 'state': state(folder, job)}


# ---------- the deterministic work between questions ----------

def runtime_python(rt):
    for cand in sorted(Path(rt).glob('**/bin/python3')):
        return str(cand)
    return sys.executable


def setup(folder, demo):
    folder = Path(folder).resolve()
    job = load_job(folder)
    if job.get('run_dir') and Path(job['run_dir']).is_dir() and job.get('dataset') == demo:
        return {'status': 'resumed', 'run_dir': job['run_dir'], 'state': state(folder, job)}
    m = manifest(demo)
    opened = open_demo(demo, folder)
    working = opened['working_folder']
    rt = folder / '.atlan-analytics' / 'runtime'
    run([ENGINE, 'metrics', '--runtime', rt, 'setup'])
    py = runtime_python(rt)
    run_dir = project(None, 'location', '--workspace', folder)['run_dir']
    project(run_dir, 'survey', working)
    project(run_dir, 'journey', 'demo')
    req = requests(demo, run_dir)
    if req.get('prepare'):
        project(run_dir, 'prepare', req['prepare'], python=py)
    project(run_dir, 'bind', req['database'], '--schema', req['schema'])
    project(run_dir, 'journey', 'domain', '--answer', m['intent']['focus'])
    project(run_dir, 'journey', 'purpose', '--answer', m['intent']['purpose'])
    job.update(dataset=demo, run_dir=run_dir, working_folder=working, bi=req.get('bi'), scope=req.get('scope'),
               runtime=str(rt), python=py)
    save_job(folder, job)
    return {'status': 'ok', 'working_folder': working, 'run_dir': run_dir, 'tables': req.get('tables'),
            'next': 'DEMO show sources', 'state': state(folder, job)}


def build(folder, sources):
    folder = Path(folder).resolve()
    job = load_job(folder)
    run_dir = job.get('run_dir')
    if not run_dir:
        raise FlowError('No demo is set up yet: DEMO setup <demo> first.')
    if job.get('scope'):
        project(run_dir, 'scope', job['scope'])
    history = sources == 'dashboard+history'
    if history:
        project(run_dir, 'history')
    req = folder / '.atlan-analytics' / 'demo-engine-request.json'
    req.write_text(json.dumps({'sources': 'all' if history else 'dashboard', 'bi': job.get('bi')}))
    cfg = project(run_dir, 'engine-config', req)
    job['engine_run'] = cfg.get('engine_run')
    save_job(folder, job)
    return {'status': 'ok', 'config': cfg.get('config'), 'engine_run': cfg.get('engine_run'),
            'runtime': job.get('runtime'),
            'next': 'run the metrics engine from this config as metrics-generation/references/metrics-engine.md '
                    'sections 2-3 describe (prepare, then advance the same run through all its gates), then build-check: '
                    'every check on the loaded data. Draw each chip with DEMO show.',
            'state': state(folder, job)}


def show(folder, kind=None):
    job = load_job(folder)
    if not job.get('run_dir'):
        raise FlowError('No run yet.')
    res = project(job['run_dir'], 'visual', kind or 'next')
    return {**res, 'state': state(folder, job)}


def answered(folder, text):
    job = load_job(folder)
    job['answers'].append(text)
    save_job(folder, job)
    if job.get('run_dir'):
        project(job['run_dir'], 'journey', 'asked')
    return {'recorded': text, 'next': 'DEMO question demo.ask.after_answer', 'state': state(folder, job)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--folder', default='.', help='The working folder the flow commands act in')
    sub = parser.add_subparsers(dest='command', required=True)
    place = sub.add_parser('open')
    place.add_argument('demo')
    place.add_argument('folder')
    ask = sub.add_parser('requests')
    ask.add_argument('demo')
    ask.add_argument('--run-dir', required=True)
    sub.add_parser('datasets', help='The demos on offer, for the picker')
    sub.add_parser('state', help='Where the job stands: stage, open, next question, due chips, tracker')
    q = sub.add_parser('question', help='The card for a question id, default first, with plain lines')
    q.add_argument('id'); q.add_argument('--free-text')
    c = sub.add_parser('choose', help='Record a pick; returns what it leads to')
    c.add_argument('option'); c.add_argument('--evidence')
    s = sub.add_parser('setup', help='Open, runtime, survey, load and bind, intent: in one call')
    s.add_argument('demo')
    b = sub.add_parser('build', help="Scope, history and the engine's configuration")
    b.add_argument('--sources', required=True, choices=('dashboard', 'dashboard+history'))
    v = sub.add_parser('show', help='Draw the next due chip or card')
    v.add_argument('kind', nargs='?')
    a = sub.add_parser('answered', help='Record an answered question')
    a.add_argument('--question', required=True)
    args = parser.parse_args()
    try:
        cmd = args.command
        if cmd == 'open': result = open_demo(args.demo, args.folder)
        elif cmd == 'requests': result = requests(args.demo, args.run_dir)
        elif cmd == 'datasets': result = {'datasets': on_offer()}
        elif cmd == 'state': result = state(args.folder)
        elif cmd == 'question': result = question(args.folder, args.id, args.free_text)
        elif cmd == 'choose': result = choose(args.folder, args.option, args.evidence)
        elif cmd == 'setup': result = setup(args.folder, args.demo)
        elif cmd == 'build': result = build(args.folder, args.sources)
        elif cmd == 'show': result = show(args.folder, args.kind)
        else: result = answered(args.folder, args.question)
        print(json.dumps(result, ensure_ascii=False))
    except FlowError as error:
        print(json.dumps({'status': 'refused', 'reason': str(error)}))
        return 0
    except (DemoError, ProjectError, OSError, ValueError) as error:
        print(json.dumps({'status': 'error', 'message': str(error)}))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
