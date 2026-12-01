#!/usr/bin/env python3
"""Foundation Analytics Toolkit: the commands the Atlan Analytics skills run, as <noun> <verb>.

    toolkit.py [--folder F] job start --flow <flow.json> [--samples <dir>]   # a skill's stages, questions, chips
    toolkit.py [--folder F] job state                       # stage, open, next question, due chips, tracker
    toolkit.py [--folder F] job tasks --kept yes|no         # whether this session keeps a task list
    toolkit.py [--folder F] question get <id> [--free-text T]
    toolkit.py [--folder F] question choose <option-id> [--evidence E]
    toolkit.py [--folder F] source samples                  # the sample sources on offer
    toolkit.py [--folder F] source add --sample <id>        # open, runtime, survey, load and bind, intent
    toolkit.py [--folder F] metrics configure --sources dashboard|dashboard+history
    toolkit.py [--folder F] milestone show [kind]           # the due chip or card
    toolkit.py [--folder F] answer record --question T
    toolkit.py source open <id> <folder> --samples <dir>    # low level: lay out a sample's working folder
    toolkit.py source requests <id> --run-dir R --samples <dir>

A skill keeps its own data (flow.json, sample folders) and passes their paths in; the toolkit
knows no skill. Every flow command's result ends with `state`. A call the flow does not allow is
refused with the reason, never guessed around. Standard library only; nothing is downloaded.

A sample source is a folder with a demo.json (its dashboard file, database, schema, picker row,
intent, facts and welcome) and its dashboard, CSVs and query history laid out as a project. Preparation
writes the database inside the folder it surveyed, so a run works in a folder of the person's.

The plugin directory holds a plugin for review when a file is over 256 KiB or is binary, so a
sample ships some files in pieces and the working folder gets them whole: a big file as `<file>.part1`,
`<file>.part2`, … joined in order, and a Power BI template as its entries in `<name>.pbit.parts/`,
zipped back into `<name>.pbit`. To change one, edit the whole file, then split it again at line ends.
"""
# Until analytics-build's own refactor, the run's files are still read and written through its
# helpers (project.py, side_view.py) and the metrics engine of metrics-generation; this file is the
# only place that path is written.
import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

sys.dont_write_bytecode = True
SKILLS = Path(__file__).resolve().parents[2]
BUILD = SKILLS / 'analytics-build' / 'scripts'
ENGINE = SKILLS / 'metrics-generation' / 'scripts' / 'analytics_agent.py'
sys.path.insert(0, str(BUILD))
from project import Project, ProjectError  # noqa: E402
import layout  # noqa: E402

MANIFEST = 'demo.json'
FIELDS = ('bi', 'database', 'schema')
PART = re.compile(r'(?P<name>.+)\.part(?P<n>[1-9][0-9]*)')
TEMPLATE_PARTS = '.pbit.parts'
# Power BI writes a template's entries in this order, each but [Content_Types].xml as UTF-16-LE.
TEMPLATE_ORDER = ('[Content_Types].xml', 'Version', 'DataModelSchema', 'Report/Layout', 'Settings', 'Metadata')
UTF8_ENTRIES = ('[Content_Types].xml',)
# The folder of sample sources this call works with: set from --samples or the job.
SAMPLES = None


class DemoError(ValueError):
    pass


class FlowError(Exception):
    """A refusal: the reason goes back to the model, which follows it."""


def samples_dir():
    if SAMPLES is None:
        raise DemoError('No sample folder: pass --samples <dir>, or start the job with it.')
    return Path(SAMPLES)


def demos():
    return sorted(p.name for p in samples_dir().iterdir() if (p / MANIFEST).is_file())


def manifest(demo):
    if demo not in demos():
        raise DemoError(f'No demo named {demo!r}. Choose one of: {", ".join(demos())}.')
    facts = json.loads((samples_dir() / demo / MANIFEST).read_text(encoding='utf-8'))
    missing = [f for f in FIELDS if not facts.get(f)]
    if missing:
        raise DemoError(f'{demo}/{MANIFEST} is missing {", ".join(missing)}.')
    return facts


def files(demo):
    """The demo's files as its working folder holds them: {path: what the skill ships for it}."""
    source = samples_dir() / demo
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


# ---------- running the run's helpers ----------

def run(cmd, python=sys.executable):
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


# ---------- the flow: a skill's stages, questions and milestones, checked when loaded ----------

CONDITIONS = ('step', 'picked', 'job')
EFFECTS = ('storage.keep_local', 'dashboard.built')
OPTION_SOURCES = ('samples',)
TEXT_SOURCES = ('sample.welcome',)


def load_flow(path):
    path = Path(path).expanduser().resolve()
    try:
        flow = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise FlowError(f'Cannot read the flow {path}: {error}') from None
    problems = check_flow(flow)
    if problems:
        raise FlowError(f'{path.name} is not a valid flow: ' + '; '.join(problems))
    return flow


def check_flow(flow):
    """Every condition, question, effect and source a flow names must be one the toolkit knows."""
    problems = []
    for key in ('job', 'stages', 'questions'):
        if key not in flow:
            problems.append(f'no {key}')
    if problems:
        return problems
    questions = {k: q for k, q in flow['questions'].items() if not k.startswith('_')}

    def cond(c, where):
        kind = c.lstrip('!').partition(':')[0]
        if kind not in CONDITIONS:
            problems.append(f'{where}: unknown condition {c!r} (kinds: {", ".join(CONDITIONS)})')

    for stage in flow['stages'].get('stages', []):
        for c in stage.get('done_when', []) + ([stage['enters_when']] if 'enters_when' in stage else []):
            cond(c, f'stage {stage.get("id")}')
        for c in stage.get('conditions', []):
            cond(c['when'], f'stage {stage.get("id")}')
        for qid in stage.get('questions', []):
            if qid not in questions:
                problems.append(f'stage {stage.get("id")}: no question {qid}')
    for qid, q in questions.items():
        if q.get('options_from') and q['options_from'] not in OPTION_SOURCES:
            problems.append(f'{qid}: unknown options_from {q["options_from"]!r}')
        if q.get('text_from') and q['text_from'] not in TEXT_SOURCES:
            problems.append(f'{qid}: unknown text_from {q["text_from"]!r}')
        if 'composed_by' in q and not isinstance(q['composed_by'], dict):
            problems.append(f'{qid}: composed_by names a helper as {{"helper", "kind"}}')
        for c in (q.get('composed_by') or {}).get('flags_when', {}).values() if isinstance(q.get('composed_by'), dict) else []:
            cond(c, qid)
        for o in options_of(q):
            if o.get('effect') and o['effect'] not in EFFECTS:
                problems.append(f'{qid}.{o["id"]}: unknown effect {o["effect"]!r}')
            for c in [o.get('show_when')] + list(o.get('description_when', {})):
                if c:
                    cond(c, f'{qid}.{o["id"]}')
    return problems


def options_of(q):
    return [o for o in (q.get('options') or []) if isinstance(o, dict)] + list(q.get('extra_options', []))


# ---------- the job record: the flow, the picks and the run, in the working folder ----------

def jobs_dir(folder):
    return Path(folder).resolve() / '.atlan-analytics'


def job_path(folder, name):
    return jobs_dir(folder) / f'{name}-job.json'


def save_job(folder, job):
    p = job_path(folder, job['name'])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(job, indent=1))


def load_job(folder):
    """The one job in this folder, its flow loaded and its samples folder in force."""
    global SAMPLES
    found = sorted(jobs_dir(folder).glob('*-job.json')) if jobs_dir(folder).is_dir() else []
    found = [p for p in found if 'flow' in json.loads(p.read_text())]
    if not found:
        raise FlowError("No job here yet. Start it with your skill's flow: job start --flow <skill-dir>/flow.json.")
    if len(found) > 1:
        raise FlowError(f'More than one job in this folder: {", ".join(p.name for p in found)}. Work in one folder per job.')
    job = json.loads(found[0].read_text())
    if job.get('samples'):
        SAMPLES = job['samples']
    job['_flow'] = load_flow(job['flow'])
    return job


def start(folder, flow_path, samples=None):
    global SAMPLES
    flow = load_flow(flow_path)
    p = job_path(folder, flow['job'])
    job = json.loads(p.read_text()) if p.exists() else None
    if job is None:
        job = adopt(folder, flow) or {'picks': {}, 'answers': []}
    job.update(name=flow['job'], flow=str(Path(flow_path).expanduser().resolve()))
    if samples:
        job['samples'] = str(Path(samples).expanduser().resolve())
        SAMPLES = job['samples']
    save_job(folder, job)
    job['_flow'] = flow
    return {'status': 'resumed' if job['picks'] else 'started', 'job': job['name'], 'state': state(folder, job)}


def adopt(folder, flow):
    """A run made before this job file existed: carry on from it, never rebuild."""
    root = jobs_dir(folder)
    for inter in sorted(root.glob('*/interaction.json')):
        try:
            if json.loads(inter.read_text()).get('flow') != flow['job']:
                continue
        except (OSError, json.JSONDecodeError):
            continue
        here = [d.name for d in (root / 'demo').glob('*') if d.is_dir()] if (root / 'demo').is_dir() else []
        picker = next((k for k, q in flow['questions'].items() if q.get('sets') == 'sample'), None)
        picks = {picker: here[0]} if picker and here else {}
        return {'picks': picks, 'answers': [], 'run_dir': str(inter.parent), 'dataset': here[0] if here else None,
                'adopted': True}
    return None


def facts_file(folder, job):
    """The sample's facts, written beside the job for the helpers that read them from a file."""
    demo = job.get('dataset')
    if not demo:
        return None
    p = jobs_dir(folder) / f'{demo}-facts.json'
    facts = manifest(demo).get('facts') or {}
    if not p.exists() or json.loads(p.read_text()) != facts:
        p.write_text(json.dumps(facts, indent=1))
    return p


def on_offer():
    out = []
    for demo in demos():
        d = manifest(demo)
        if 'picker' in d:
            out.append({'id': demo, **d['picker']})
    return sorted(out, key=lambda d: d.get('order', 99))


def welcome(demo):
    md = (samples_dir() / demo / manifest(demo)['welcome']).resolve().read_text()
    part = md.split('## The welcome', 1)[1] if '## The welcome' in md else ''
    m = re.search(r'```\n(.*?)\n```', part, re.S)
    if not m:
        raise FlowError(f'No welcome block for {demo}.')
    return m.group(1)


# ---------- state ----------

def steps(job, warnings):
    run_dir = job.get('run_dir')
    if not run_dir:
        return {}
    if not Path(run_dir).is_dir():
        warnings.append(f'The run folder {run_dir} is gone; start the job again to rebuild it.')
        return {}
    try:
        listed = project(run_dir, 'checklist', '--flow', job['name'])
    except FlowError as error:
        warnings.append(f'The task list could not be read: {error}')
        return {}
    items = listed.get('checklist') or listed.get('steps') or []
    return {i.get('id'): i.get('status') for i in items if isinstance(i, dict)}


def holds(cond, job, done):
    negate = cond.startswith('!')
    kind, _, name = cond.lstrip('!').partition(':')
    if kind == 'step':
        result = done.get(name) == 'completed'
    elif kind == 'job':
        result = bool(job.get(name))
    elif kind == 'picked':
        qid, _, opt = name.rpartition('.') if name.count('.') > 2 else (name, '', '')
        result = job['picks'].get(qid) == opt if opt else name in job['picks']
    else:
        raise FlowError(f'Unknown condition {cond!r}.')
    return result != negate


def state(folder, job=None):
    job = job or load_job(folder)
    flow = job['_flow']
    warnings = []
    done = steps(job, warnings)
    stages = flow['stages']['stages']
    current = None
    for st in stages:
        if st.get('repeat'):
            if holds(st['enters_when'], job, done):
                current = st
            break
        if not all(holds(c, job, done) for c in st.get('done_when', [])):
            current = st
            break
    current = current or stages[-1]
    nxt = next((q for q in current.get('questions', []) if q not in job['picks'] or current.get('repeat')), None)
    due = []
    if job.get('run_dir') and Path(job['run_dir']).is_dir():
        try:
            import side_view  # noqa: E402
            due = [k for k in side_view.due(Path(job['run_dir'])) if k in side_view.STEPS]
        except Exception as error:  # a chip that cannot be worked out is reported, not dropped
            warnings.append(f'Due chips could not be read: {error}')
    out = {'stage': current['id'],
           'open': [c for c in current.get('done_when', []) if not holds(c, job, done)],
           'next_question': nxt, 'due': due, 'allowed': current.get('tools', []),
           'tracker': [{'id': k, 'status': v} for k, v in done.items()],
           'run_dir': job.get('run_dir'), 'sample': job.get('dataset')}
    facts = facts_file(folder, job) if job.get('dataset') and SAMPLES else None
    if facts:
        out['facts'] = str(facts)
    if done and job.get('run_dir') and 'tasks' not in read_interaction(job['run_dir']):
        out['tasks'] = ('Put the tracker above in your task list now, with TaskCreate and TaskUpdate (loading them '
                        'first if they are deferred), then record once whether you keep one: job tasks --kept yes|no.')
    if warnings:
        out['warnings'] = warnings
    return out


def read_interaction(run_dir):
    try:
        return json.loads((Path(run_dir) / 'interaction.json').read_text())
    except (OSError, ValueError):
        return {}


def record_tasks(folder, kept):
    job = load_job(folder)
    if not job.get('run_dir'):
        raise FlowError('No run yet: the task list starts once a source is added.')
    project(job['run_dir'], 'journey', 'tasks', '--answer', kept)
    return {'recorded': kept, 'state': state(folder, job)}


# ---------- questions ----------

def fill(text, ctx):
    return re.sub(r'\{(\w+)\}', lambda m: str(ctx.get(m.group(1), m.group(0))), text)


def plain(card):
    lines = ['\n\n'.join(x for x in (card.get('text'), card.get('question')) if x)]
    lines += [f"{o['label']}: {o['description']}" for o in card['options']]
    return '\n'.join(lines)


def get_question(folder, qid, free_text=None):
    job = load_job(folder)
    questions = job['_flow']['questions']
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}. Questions: {", ".join(k for k in questions if not k.startswith("_"))}.')
    demo = job.get('dataset')
    ctx = dict(job.get('check') or {})
    if demo:
        m = manifest(demo)
        ctx.update(firm=(m.get('facts') or {}).get('firm'), dashboard_metrics=m.get('dashboard_metrics'))
    if 'composed_by' in q:  # a helper composes it from the run's files
        c = q['composed_by']
        args = [c['helper'], c['kind']]
        if c.get('facts') and demo:
            args += ['--data', facts_file(folder, job)]
        done = steps(job, [])
        args += [flag for flag, when in c.get('flags_when', {}).items() if holds(when, job, done)]
        return {'id': qid, 'composed': project(job.get('run_dir'), *args),
                'options': [{'id': f"{qid}.{o['id']}", 'leads_to': o.get('leads_to')} for o in options_of(q)] or None,
                'leads_to': q.get('leads_to'), 'state': state(folder, job)}
    opts = []
    if q.get('options_from') == 'samples':
        opts += [{'id': f'{qid}.{d["id"]}', 'label': d['label'], 'description': d['description']} for d in on_offer()]
    text = q.get('text', '')
    if q.get('text_from') == 'sample.welcome':
        if not demo:
            raise FlowError('Pick a sample first, then ask this.')
        text = welcome(demo)
    if isinstance(text, list):
        text = '\n'.join(text)
    if q.get('free_text'):
        if not free_text:
            return {'id': qid, 'needs_free_text': q['free_text'], 'state': state(folder, job)}
        ctx['free_text'] = free_text
    ctx.setdefault('after_answer_text', free_text or '')
    done = steps(job, [])
    for o in options_of(q):
        if o.get('hidden') or (o.get('show_when') and not holds(o['show_when'], job, done)):
            continue
        desc = next((t for c, t in o.get('description_when', {}).items() if holds(c, job, done)), o['description'])
        opts.append({'id': f"{qid}.{o['id']}", 'label': fill(o['label'], ctx), 'description': fill(desc, ctx)})
    default = opts[0]['id'] if q.get('default') in (None, 'first') else f"{qid}.{q['default']}"
    opts.sort(key=lambda o: o['id'] != default)
    if q.get('mark_default', True) and not q.get('options_from'):
        opts = [{**o, 'label': o['label'] + (' (Recommended)' if o['id'] == default else '')} for o in opts]
    card = {'id': qid, 'header': q.get('header', ''), 'text': fill(text, ctx).strip(), 'question': q.get('question', ''),
            'options': opts, 'default': default}
    native = q.get('max_native_options')
    if native and len(opts) > native:
        card['native_options'] = [o for o in opts if not o['id'].endswith('.own_data')][:native]
        card['native_text_tail'] = q.get('overflow_line')
    card['plain'] = plain(card)
    card['state'] = state(folder, job)
    return card


def choose(folder, option_id, evidence=None):
    job = load_job(folder)
    questions = job['_flow']['questions']
    qid, _, opt = option_id.rpartition('.')
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}.')
    known = {o['id']: o for o in options_of(q)}
    if q.get('options_from') == 'samples':
        known.update({d['id']: {'id': d['id'], 'leads_to': q.get('leads_to'), 'sets': 'sample'} for d in on_offer()})
    if known and opt not in known:
        raise FlowError(f'{qid} has no option {opt!r}. Options: {", ".join(sorted(known))}.')
    picked = known.get(opt, {})
    job['picks'][qid] = opt
    if evidence:
        job.setdefault('evidence', {})[qid] = evidence
    if picked.get('sets') == 'sample':
        job['dataset'] = opt
    effect = picked.get('effect')
    if effect == 'storage.keep_local' and job.get('run_dir'):
        project(job['run_dir'], 'journey', 'keep-local')
    if effect == 'dashboard.built' and job.get('run_dir'):
        job['dashboard_built'] = True
        project(job['run_dir'], 'journey', 'dashboard', '--answer', 'built')
    save_job(folder, {k: v for k, v in job.items() if k != '_flow'})
    return {'recorded': option_id, 'next': picked.get('leads_to') or q.get('leads_to'), 'state': state(folder, job)}


# ---------- the work between questions ----------

def runtime_python(rt):
    for cand in sorted(Path(rt).glob('**/bin/python3')):
        return str(cand)
    return sys.executable


def add_sample(folder, demo):
    """Open a sample source, set up the engine runtime, survey, load and bind it, and record its intent."""
    folder = Path(folder).resolve()
    job = load_job(folder)
    if demo not in demos():
        raise FlowError(f'No sample {demo!r}. Samples: {", ".join(demos())}.')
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
    project(run_dir, 'journey', job['name'])
    req = requests(demo, run_dir)
    if req.get('prepare'):
        project(run_dir, 'prepare', req['prepare'], python=py)
    project(run_dir, 'bind', req['database'], '--schema', req['schema'])
    project(run_dir, 'journey', 'domain', '--answer', m['intent']['focus'])
    project(run_dir, 'journey', 'purpose', '--answer', m['intent']['purpose'])
    job.update(dataset=demo, run_dir=run_dir, working_folder=working, bi=req.get('bi'), scope=req.get('scope'),
               runtime=str(rt), python=py)
    save_job(folder, {k: v for k, v in job.items() if k != '_flow'})
    return {'status': 'ok', 'working_folder': working, 'run_dir': run_dir, 'tables': req.get('tables'),
            'next': 'milestone show sources', 'state': state(folder, job)}


def configure_metrics(folder, sources):
    folder = Path(folder).resolve()
    job = load_job(folder)
    run_dir = job.get('run_dir')
    if not run_dir:
        raise FlowError('No source is loaded yet: source add first.')
    if job.get('scope'):
        project(run_dir, 'scope', job['scope'])
    history = sources == 'dashboard+history'
    if history:
        project(run_dir, 'history')
    req = jobs_dir(folder) / f"{job['name']}-engine-request.json"
    req.write_text(json.dumps({'sources': 'all' if history else 'dashboard', 'bi': job.get('bi')}))
    cfg = project(run_dir, 'engine-config', req)
    job['engine_run'] = cfg.get('engine_run')
    save_job(folder, {k: v for k, v in job.items() if k != '_flow'})
    return {'status': 'ok', 'config': cfg.get('config'), 'engine_run': cfg.get('engine_run'),
            'runtime': job.get('runtime'),
            'next': 'run the metrics engine from this config as metrics-generation/references/metrics-engine.md '
                    'sections 2-3 describe (prepare, then advance the same run through all its gates), then build-check: '
                    'every check on the loaded data. Draw each chip with milestone show.',
            'state': state(folder, job)}


def show_milestone(folder, kind=None):
    job = load_job(folder)
    if not job.get('run_dir'):
        raise FlowError('Nothing has run yet, so there is no chip to show.')
    facts = facts_file(folder, job)
    res = project(job['run_dir'], 'visual', kind or 'next', *(['--data', facts] if facts else []))
    if 'text' in res:  # the renderer prints the chip's lines, then its side-view instruction
        lines, _, side = res.pop('text').partition('\nside view: ')
        res['show_first'] = lines.strip()
        if side:
            try:
                res['side_view'] = json.loads(side)
            except ValueError:
                res['side_view'] = side
    return {**res, 'state': state(folder, job)}


def record_answer(folder, text):
    job = load_job(folder)
    job['answers'].append(text)
    save_job(folder, {k: v for k, v in job.items() if k != '_flow'})
    if job.get('run_dir'):
        project(job['run_dir'], 'journey', 'asked')
    return {'recorded': text, 'next': 'question get ' + (job['_flow']['stages']['stages'][-1].get('questions') or [''])[0],
            'state': state(folder, job)}


# ---------- the command line: <noun> <verb> ----------

def parser():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--folder', default='.', help='The working folder the job lives in')
    nouns = p.add_subparsers(dest='noun', required=True)

    def verbs(noun, help_):
        return nouns.add_parser(noun, help=help_).add_subparsers(dest='verb', required=True)

    job = verbs('job', "A skill's job: its flow, picks and run")
    s = job.add_parser('start', help="Start or resume the job from a skill's flow.json")
    s.add_argument('--flow', required=True); s.add_argument('--samples')
    job.add_parser('state', help='Stage, what is open, the next question, due chips, the tracker')
    t = job.add_parser('tasks', help='Record whether this session keeps a task list')
    t.add_argument('--kept', required=True, choices=('yes', 'no'))
    question = verbs('question', 'Questions as cards, and the picks')
    g = question.add_parser('get', help='The card for a question id, default first, with plain lines')
    g.add_argument('id'); g.add_argument('--free-text')
    c = question.add_parser('choose', help='Record a pick; refuses an unknown option; returns where it leads')
    c.add_argument('option'); c.add_argument('--evidence')
    source = verbs('source', 'Sample sources')
    source.add_parser('samples', help='The sample sources on offer')
    a = source.add_parser('add', help='Open, runtime, survey, load and bind a sample, and record its intent')
    a.add_argument('--sample', required=True)
    o = source.add_parser('open', help="Lay out a sample's working folder")
    o.add_argument('sample'); o.add_argument('target'); o.add_argument('--samples', required=True)
    r = source.add_parser('requests', help="A setup run's prepare and scope requests for a sample")
    r.add_argument('sample'); r.add_argument('--run-dir', required=True); r.add_argument('--samples', required=True)
    metrics = verbs('metrics', 'Metrics')
    m = metrics.add_parser('configure', help="Scope, history and the engine's configuration")
    m.add_argument('--sources', required=True, choices=('dashboard', 'dashboard+history'))
    milestone = verbs('milestone', 'What the person sees when work lands')
    v = milestone.add_parser('show', help='Draw the due chip or card')
    v.add_argument('kind', nargs='?')
    answer = verbs('answer', 'Answered questions')
    w = answer.add_parser('record', help='Record an answered question')
    w.add_argument('--question', required=True)
    return p


def main(argv=None):
    global SAMPLES
    args = parser().parse_args(argv)
    f = args.folder
    try:
        if getattr(args, 'samples', None):
            SAMPLES = args.samples
        cmd = (args.noun, args.verb)
        if cmd == ('job', 'start'): result = start(f, args.flow, args.samples)
        elif cmd == ('job', 'state'): result = state(f)
        elif cmd == ('job', 'tasks'): result = record_tasks(f, args.kept)
        elif cmd == ('question', 'get'): result = get_question(f, args.id, args.free_text)
        elif cmd == ('question', 'choose'): result = choose(f, args.option, args.evidence)
        elif cmd == ('source', 'samples'):
            load_job(f)
            result = {'samples': on_offer()}
        elif cmd == ('source', 'add'): result = add_sample(f, args.sample)
        elif cmd == ('source', 'open'): result = open_demo(args.sample, args.target)
        elif cmd == ('source', 'requests'): result = requests(args.sample, args.run_dir)
        elif cmd == ('metrics', 'configure'): result = configure_metrics(f, args.sources)
        elif cmd == ('milestone', 'show'): result = show_milestone(f, args.kind)
        else: result = record_answer(f, args.question)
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
