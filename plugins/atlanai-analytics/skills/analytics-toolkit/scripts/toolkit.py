#!/usr/bin/env python3
"""Analytics Toolkit: the commands the Atlan Analytics skills run, as <noun> <verb>.

    toolkit.py [--folder F] job start --flow <flow.json> [--samples <dir>]   # a skill's stages, questions, chips
    toolkit.py [--folder F] job state                       # stage, open, next question, due chips, tracker
    toolkit.py [--folder F] job tasks --kept yes|no         # whether this session keeps a task list
    toolkit.py [--folder F] question get <id> [--free-text T] [--options <file>|-]   # --options: a composed card's options
    toolkit.py [--folder F] question choose <option-id> [--evidence E]
    toolkit.py [--folder F] source samples                  # the sample sources on offer
    toolkit.py [--folder F] source add --sample <id>        # open, runtime, survey, load and bind, intent
    toolkit.py [--folder F] metrics configure --sources dashboard|dashboard+history
    toolkit.py [--folder F] metrics step --model <id>       # prepare, then one engine gate per call; export at the end
    toolkit.py [--folder F] milestone show [kind]           # the due chip or card
    toolkit.py [--folder F] answer record --question T
    toolkit.py source open <id> <folder> --samples <dir>    # low level: lay out a sample's working folder
    toolkit.py source requests <id> --run-dir R --samples <dir>
    toolkit.py metrics edit --run-dir R <request.json>       # change one metric or saved query, by definition field

A skill keeps its own data (flow.json, sample folders) and passes their paths in; the toolkit
knows no skill. Their formats: ../schemas/toolkit.schema.json (a flow, and $defs/sample). Every flow command's result ends with `state`. A call the flow does not allow is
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
from kit.flow import FlowError, fill, holds, options_of  # noqa: E402
from kit.job import (SKILLS, MANIFEST, current_stage, facts_file, guard, jobs_dir, load_job, project,  # noqa: E402
                     record_tasks, reply, run, save_job, start, steps)
ENGINE = SKILLS / 'metrics-generation' / 'scripts' / 'analytics_agent.py'


def chip_marks():
    """The marks a chip opens with, from the run's renderer that draws them (visuals.MARKS), never a copy."""
    import visuals  # noqa: E402
    return ''.join(sorted(set(visuals.MARKS.values())))
from project import Project, ProjectError  # noqa: E402
import layout  # noqa: E402

FIELDS = ('bi', 'database', 'schema')
PART = re.compile(r'(?P<name>.+)\.part(?P<n>[1-9][0-9]*)')
TEMPLATE_PARTS = '.pbit.parts'
# Power BI writes a template's entries in this order, each but [Content_Types].xml as UTF-16-LE.
TEMPLATE_ORDER = ('[Content_Types].xml', 'Version', 'DataModelSchema', 'Report/Layout', 'Settings', 'Metadata')
UTF8_ENTRIES = ('[Content_Types].xml',)


class DemoError(ValueError):
    pass


def samples_dir(samples):
    """The folder of sample sources a call works with: --samples, or the job's own."""
    if samples is None:
        raise DemoError('No sample folder: pass --samples <dir>, or start the job with it.')
    return Path(samples)


def demos(samples):
    return sorted(p.name for p in samples_dir(samples).iterdir() if (p / MANIFEST).is_file())


def manifest(samples, demo):
    if demo not in demos(samples):
        raise DemoError(f'No demo named {demo!r}. Choose one of: {", ".join(demos(samples))}.')
    facts = json.loads((samples_dir(samples) / demo / MANIFEST).read_text(encoding='utf-8'))
    missing = [f for f in FIELDS if not facts.get(f)]
    if missing:
        raise DemoError(f'{demo}/{MANIFEST} is missing {", ".join(missing)}.')
    return facts


def files(samples, demo):
    """The demo's files as its working folder holds them: {path: what the skill ships for it}."""
    source = samples_dir(samples) / demo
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


def open_demo(samples, demo, folder):
    """Set up the demo's working folder, or bring an earlier one up to date with this skill: files
    the skill no longer ships are removed, and a database prepared from older CSVs is removed since
    its rows no longer match. Files the person added are never touched."""
    facts = manifest(samples, demo)
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise DemoError(f'{folder} is not a folder. Choose an existing working folder.')
    layout.adopt(folder)
    target = layout.root(folder) / layout.DEMO / demo
    # The files placed last time, kept beside the working folder so its survey never reads them.
    ledger = target.parent / f'.{demo}-files.json'
    existed = target.is_dir()
    shipped = files(samples, demo)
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


def requests(samples, demo, run_dir):
    """Write the setup run's prepare and scope requests from its survey of the working folder, so the
    demo's fixed choices (its own CSVs as `schema.<file>`, the whole dashboard) are never worked out
    again. With the database already prepared, there is no prepare request: bind it."""
    facts = manifest(samples, demo)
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
    csvs = [r for r in files(samples, demo) if r.startswith('data/') and r.endswith('.csv')]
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


def on_offer(samples):
    out = []
    for demo in demos(samples):
        d = manifest(samples, demo)
        if 'picker' in d:
            out.append({'id': demo, **d['picker']})
    return sorted(out, key=lambda d: d.get('order', 99))


def welcome(samples, demo):
    """The sample's welcome: the lines its demo.json ships, the text of its ready question."""
    lines = manifest(samples, demo).get('welcome')
    if not isinstance(lines, list) or not lines:
        raise FlowError(f'No welcome for {demo}: its demo.json needs "welcome" as a list of lines.')
    return '\n'.join(lines)


# ---------- questions: one card shape ----------

def card(qid, header, text, question, options, default=None, native=None, tail=None, multiple=False):
    """The card: `ask_native` for a question tool, `print` for plain chat. Options' ids are the pick to record."""
    shown = options if native is None else native
    body = '\n\n'.join(x for x in (text, question) if x)
    def line(o):  # a suggested question reads "Question? (what answers it)", any other option "Label: description"
        if not o.get('description'):
            return o['label']
        return f"{o['label']} ({o['description']})" if o['label'].endswith('?') else f"{o['label']}: {o['description']}"
    printed = '\n'.join([body] + [line(o) for o in options])
    out = {'id': qid,
           'ask_native': {'header': header, 'question': body + (f'\n\n{tail}' if tail and native is not None else ''),
                          'options': [{'label': o['label'], 'description': o.get('description', '')} for o in shown],
                          **({'multiSelect': True} if multiple else {})},
           'print': printed.replace(' in Other', ''),
           'options': [{'id': o['id'], 'label': o['label']} for o in options]}
    if default:
        out['default'] = default
    return out


def last_answer_card(job):
    """The answer card of the question just answered, drawn again from the run, so the question after an answer
    carries it: with the answer and the next question in one message, the card was dropped (scenario runs ab6, ab7)."""
    run_dir = job.get('run_dir')
    answered = (job.get('answers') or [''])[-1].strip().lower()
    try:
        last = json.loads((Path(run_dir) / 'answer.json').read_text(encoding='utf-8')) if run_dir else {}
    except (OSError, ValueError):
        return None
    if not answered or str(last.get('question') or '').strip().lower() != answered:
        return None
    try:
        drawn = project(run_dir, 'visual', 'answer')
    except FlowError:
        return None
    return (drawn.get('text') or '').split('side view: ')[0].strip() or None


def given_options(qid, q, raw):
    """A composed question's options, from the command that composed them: each {label, description}, given an id from
    the flow's `match` (an option whose label starts with it) or its place. The flow fixes the ids and what each leads
    to; the command, the wording it computed (one option per fix, the set's size)."""
    try:
        given = json.loads(sys.stdin.read() if raw == '-' else Path(raw).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise FlowError(f'{qid}: the options are not readable JSON: {error}') from None
    text = given.get('text', '') if isinstance(given, dict) else ''
    given = given.get('options') if isinstance(given, dict) else given
    if not isinstance(given, list) or not given or not all(isinstance(o, dict) and o.get('label') for o in given):
        raise FlowError(f'{qid}: --options is a list of {{label, description}}, as its composing command returns it.')
    known = [o for o in options_of(q) if o.get('match')]
    out = []
    for i, o in enumerate(given, 1):
        oid = next((k['id'] for k in known if o['label'].startswith(k['match'])), str(i))
        out.append({'id': f'{qid}.{oid}', 'label': o['label'], 'description': o.get('description', '')})
    return out, str(text or '')


def get_question(folder, qid, free_text=None, options=None):
    job = load_job(folder)
    questions = job['_flow']['questions']
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}. Questions: {", ".join(k for k in questions if not k.startswith("_"))}.')
    done = steps(job, [])[0]
    stage = current_stage(job, done)
    if qid not in stage.get('questions', []) and qid != job.get('expect'):
        raise FlowError(f'Not now: the job is at {stage["id"]}, which asks {", ".join(stage.get("questions", [])) or "nothing"}.')
    demo = job.get('dataset')
    ctx = {}
    if demo:
        m = manifest(job.get('samples'), demo)
        ctx.update(firm=(m.get('facts') or {}).get('firm'), dashboard_metrics=m.get('dashboard_metrics'))
    if q.get('free_text'):
        if not free_text:
            return reply(folder, job, {'id': qid, 'needs_free_text': q['free_text']},
                         {'kind': 'question', 'run': qid, 'say': 'write the sentence, then question get again with --free-text'})
        ctx['free_text'] = free_text
    if 'composed_by' in q:  # a helper composes it from the run's files
        c = q['composed_by']
        args = [c['helper'], c['kind']]
        if c.get('facts') and demo:
            args += ['--data', facts_file(folder, job)]
        args += c.get('flags', [])
        made = project(job.get('run_dir'), *args)
        if 'options' not in made:  # a message, not a question
            return reply(folder, job, {'id': qid, 'print': made.get('text') or made.get('question', '')},
                         q.get('leads_to') or {'kind': 'stop'})
        known = {o.get('match'): o['id'] for o in options_of(q) if o.get('match')}
        opts = [{'id': f"{qid}.{next((v for k, v in known.items() if o['label'].startswith(k)), i + 1)}",
                 'label': o['label'], 'description': o.get('description', '')} for i, o in enumerate(made['options'])]
        text = fill('\n'.join(q['text']) if isinstance(q.get('text'), list) else q.get('text', ''), ctx).strip()
        result = card(qid, made.get('header', ''), text, made['question'], opts)
        return reply(folder, job, result, wait_for(qid, q))
    if q.get('options_from') == 'given':
        if not options:
            return reply(folder, job, {'id': qid, 'needs_options': q.get('composed_from', 'its composing command')},
                         {'kind': 'question', 'run': qid, 'say': 'run its composing command, then question get again '
                                                                 'with --options - and that command\'s options on stdin'})
        opts, given_text = given_options(qid, q, options)
        job.setdefault('given', {})[qid] = [o['id'].rpartition('.')[2] for o in opts]
        save_job(folder, job)
        # The composing command's own text (the fixes, one block per miss) comes first; the flow's text follows.
        text = '\n\n'.join(x for x in (given_text, fill('\n'.join(q['text']) if isinstance(q.get('text'), list)
                                                           else q.get('text', ''), ctx).strip()) if x)
        result = card(qid, q.get('header', ''), text, q.get('question', ''), opts, multiple=bool(q.get('multiple')))
        return reply(folder, job, result, wait_for(qid, q))
    opts = []
    if q.get('options_from') == 'samples':
        opts += [{'id': f'{qid}.{d["id"]}', 'label': d['label'], 'description': d['description']} for d in on_offer(job.get('samples'))]
    text = q.get('text', '')
    if q.get('text_from') == 'sample.welcome':
        if not demo:
            raise FlowError('Pick a sample first, then ask this.')
        text = welcome(job.get('samples'), demo)
    if isinstance(text, list):
        text = '\n'.join(text)
    for o in options_of(q):
        if o.get('hidden') or (o.get('show_when') and not holds(o['show_when'], job, done)):
            continue
        opts.append({'id': f"{qid}.{o['id']}", 'label': fill(o['label'], ctx), 'description': fill(o['description'], ctx)})
    default = opts[0]['id'] if q.get('default') in (None, 'first') else f"{qid}.{q['default']}"
    opts.sort(key=lambda o: o['id'] != default)
    if q.get('mark_default', True) and not q.get('options_from'):
        opts = [{**o, 'label': o['label'] + (' (Recommended)' if o['id'] == default else '')} for o in opts]
    limit = q.get('max_native_options')
    native = None
    if limit and len(opts) > limit:
        left_out = set(q.get('overflow', []))
        native = [o for o in opts if o['id'].rpartition('.')[2] not in left_out][:limit]
    result = card(qid, q.get('header', ''), fill(text, ctx).strip(), q.get('question', ''), opts, default, native,
                  q.get('overflow_line'))
    answer = last_answer_card(job) if qid == job['_flow']['stages'].get('after_answer') else None
    if answer:
        # The card rides in the question itself: a question tool shows only ask_native, and runs on main and this
        # branch showed the question without the card (scenario run ab10). Plain chat opens with it, as print does.
        result['ask_native']['question'] = answer + '\n\n' + result['ask_native']['question']
        result['print'] = answer + '\n\n' + result['print']
    return reply(folder, job, result, wait_for(qid, q))


def wait_for(qid, q):
    say = 'ask it; on their reply, question choose <option id>'
    if q.get('typed'):
        say += f'; when they type their own words instead, question choose {qid} --typed "<their words>"'
    return {'kind': 'wait', 'say': say}


def choose(folder, option_id, evidence=None, typed=None):
    job = load_job(folder)
    questions = job['_flow']['questions']
    if typed is not None:  # their own words instead of an option, where the question takes them
        q = questions.get(option_id)
        if q is None or not q.get('typed'):
            raise FlowError(f'{option_id} takes no typed reply; pick one of its options.')
        job['picks'][option_id] = 'typed'
        job.setdefault('typed', {})[option_id] = typed
        job.pop('expect', None)
        save_job(folder, job)
        move = dict(q['typed'])
        move['say'] = move.get('say', '').replace('{typed}', typed)
        return reply(folder, job, {'recorded': option_id, 'typed': typed}, move)
    qid, _, opt = option_id.rpartition('.')
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}.')
    known = {o['id']: o for o in options_of(q)}
    if q.get('options_from') == 'given':
        # The ids the composed card offered; one not on it is refused. A fix's own option leads where the flow says
        # for its kind (`fix`), and several picks of a multiple-choice card are recorded together.
        offered = (job.get('given') or {}).get(qid, [])
        picks = opt.split('+')
        bad = [p for p in picks if p not in offered]
        if bad:
            raise FlowError(f'{qid} offered no option {bad[0]!r}. Options: {", ".join(offered)}.')
        if len(picks) > 1 and not q.get('multiple'):
            raise FlowError(f'{qid} takes one option.')
        known.update({p: known.get(p) or {'id': p, 'leads_to': (known.get('fix') or {}).get('leads_to') or q.get('leads_to')}
                      for p in picks})
        known[opt] = known[picks[0]]   # several picks lead where the first does: apply the fixes picked, in order
    if q.get('options_from') == 'samples':
        known.update({d['id']: {'id': d['id'], 'leads_to': q.get('leads_to'), 'sets': 'sample'} for d in on_offer(job.get('samples'))})
    if known and opt not in known and not ('composed_by' in q and opt.isdigit()):
        raise FlowError(f'{qid} has no option {opt!r}. Options: {", ".join(sorted(known))}.')
    picked = known.get(opt) or known.get(opt.split('+')[0], {})
    job['picks'][qid] = opt
    job.pop('expect', None)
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
    move = picked.get('leads_to') or q.get('leads_to')
    if move and move.get('kind') == 'question':
        job['expect'] = move['run']
    save_job(folder, job)
    return reply(folder, job, {'recorded': option_id}, move)


# ---------- the work between questions ----------

def runtime_python(rt):
    for cand in sorted(Path(rt).glob('**/bin/python3')):
        return str(cand)
    return sys.executable


def chip(folder, job, kind):
    """A chip's lines, split from the renderer's side-view instruction."""
    facts = facts_file(folder, job)
    res = project(job['run_dir'], 'visual', kind, *(['--data', facts] if facts else []))
    if 'text' in res:
        lines, _, side = ('\n' + res.pop('text')).partition('\nside view: ')
        if lines.strip():
            res['show_first'] = lines.strip()
        if side:
            try:
                res['side_view'] = json.loads(side)
            except ValueError:
                res['side_view'] = side
    return res


def add_sample(folder, demo):
    """Open a sample source, set up the engine runtime, survey, load and bind it, and record its intent."""
    folder = Path(folder).resolve()
    job = load_job(folder)
    guard(job, 'source add')
    root = job.get('samples')
    if demo not in demos(root):
        raise FlowError(f'No sample {demo!r}. Samples: {", ".join(demos(root))}.')
    if job.get('run_dir') and Path(job['run_dir']).is_dir() and job.get('dataset') == demo:
        return reply(folder, job, {'status': 'resumed', 'run_dir': job['run_dir']})
    m = manifest(root, demo)
    opened = open_demo(root, demo, folder)
    working = opened['working_folder']
    rt = folder / '.atlan-analytics' / 'runtime'
    run([ENGINE, 'metrics', '--runtime', rt, 'setup'])
    py = runtime_python(rt)
    run_dir = project(None, 'location', '--workspace', folder)['run_dir']
    project(run_dir, 'survey', working)
    project(run_dir, 'journey', job['name'])
    if job.get('tasks_kept_recorded'):
        project(run_dir, 'journey', 'tasks', '--answer', 'yes' if job.get('tasks_kept') else 'no')
    req = requests(root, demo, run_dir)
    if req.get('prepare'):
        project(run_dir, 'prepare', req['prepare'], python=py)
    project(run_dir, 'bind', req['database'], '--schema', req['schema'])
    project(run_dir, 'journey', 'domain', '--answer', m['intent']['focus'])
    project(run_dir, 'journey', 'purpose', '--answer', m['intent']['purpose'])
    job.update(dataset=demo, run_dir=run_dir, working_folder=working, bi=req.get('bi'), scope=req.get('scope'),
               runtime=str(rt), python=py)
    save_job(folder, job)
    shown = chip(folder, job, 'sources')
    return reply(folder, job, {'status': 'ok', 'working_folder': working, 'run_dir': run_dir, 'tables': req.get('tables'),
                               **{k: v for k, v in shown.items() if k in ('show_first', 'side_view')}})


def configure_metrics(folder, sources):
    folder = Path(folder).resolve()
    job = load_job(folder)
    guard(job, 'metrics configure')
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
    job['engine_config'] = cfg.get('config')
    job.pop('engine_prepared', None)
    save_job(folder, job)
    stage = next(s for s in job['_flow']['stages']['stages'] if s['id'] == 'build') if any(
        s['id'] == 'build' for s in job['_flow']['stages']['stages']) else {}
    return reply(folder, job, {'status': 'ok', 'config': cfg.get('config'), 'engine_run': cfg.get('engine_run'),
                               'runtime': job.get('runtime')}, stage.get('next'))


def engine_dir(job):
    path = Path(job.get('engine_run') or 'engine')
    return path if path.is_absolute() else Path(job['run_dir']) / path


def engine(job, *args):
    """One metrics-engine call: its exit code, its chip, and its last JSON line (exit 3 is a gate, not an error)."""
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    proc = subprocess.run([sys.executable, str(ENGINE), 'metrics', '--runtime', job['runtime'], *[str(a) for a in args]],
                          capture_output=True, text=True, env=env)
    out = proc.stdout
    chip = ''
    if 'side view: ' in out:
        lines = out.split('side view: ')[0].splitlines()
        start = next((i for i, line in enumerate(lines) if line.strip() and line.strip()[0] in chip_marks()), None)
        chip = '\n'.join(lines[start:]).strip() if start is not None else ''
    data = {}
    for line in reversed(out.strip().splitlines()):
        try:
            data = json.loads(line)
            break
        except ValueError:
            continue
    return proc.returncode, chip, data, (proc.stderr or out).strip()[-600:]


def due_chip(run_dir, edir):
    """The chip the run has made due and not yet shown, drawn by the run's own renderer. The engine's step result
    does not always carry it, and its instructions then say to run `visual next`, a command of the run's helper,
    not of this toolkit: a Desktop session ran `toolkit.py visual next`, failed, and showed no chip."""
    try:
        drawn = project(str(run_dir), 'visual', 'next', '--engine-dir', str(edir))
    except FlowError:
        return ''
    raw = drawn.get('text') or drawn.get('show_first') or ''
    chip = raw.split('side view: ')[0].strip()
    if chip and chip[0] in chip_marks():
        return chip
    # A step the side page shows in full comes with one line for the chat, to be shown word for word.
    try:
        view = json.loads(raw.split('side view: ', 1)[1]) if 'side view: ' in raw else drawn
    except ValueError:
        return ''
    return str(view.get('say') or '').strip()


def step_metrics(folder, model):
    """Prepare the engine run on first use, then advance it one gate: the gate to answer, or the export when done."""
    folder = Path(folder).resolve()
    job = load_job(folder)
    guard(job, 'metrics step')
    if not job.get('engine_config'):
        raise FlowError('Configure the metrics first: metrics configure --sources <their pick>.')
    run_dir = Path(job['run_dir'])
    edir = engine_dir(job)
    if not job.get('engine_prepared'):
        code, chip, data, tail = engine(job, 'prepare', '--run', edir, '--config', job['engine_config'], '--approval-mode', 'auto')
        if code not in (0, 3):
            raise FlowError(f'The engine could not prepare the run: {tail}')
        job['engine_prepared'] = True
        save_job(folder, job)
    code, chip, data, tail = engine(job, 'advance', '--run', edir, '--model', model)
    result = {'status': data.get('status') or ('complete' if code == 0 else 'gate'), 'engine_exit': code}
    chip = chip or due_chip(run_dir, edir)
    if chip:
        result['show_first'] = chip
    if code == 3:
        result['gate'] = data.get('gate') or data
        result['relay_engine'] = ("To the person, say what was built, never the engine's steps, gates, "
                                  "statuses or refusals: the chip says what landed. This command hands over each "
                                  "step's chip itself: where the step's instructions say to run `visual`, skip it.")
        return reply(folder, job, result, {'kind': 'command', 'run': f'metrics step --model {model}',
                                           'say': "Answer this step as its instructions say, then run metrics step again."})
    if code != 0:
        raise FlowError(f'The engine stopped: {tail}')
    export = run_dir / 'engine-export'
    code, _, _, tail = engine(job, 'export', '--run', edir, '--context', export)
    if code != 0:
        raise FlowError(f'The engine could not export: {tail}')
    project(str(run_dir), 'use-engine', edir)
    result['exported'] = str(export)
    # Every metric's and saved query's check runs here, on the demo's local data, in one call: a check that fails
    # holds that item and the rest go on, so nothing is left for the model to run by hand.
    try:
        result['checks'] = project(str(run_dir), 'check-all')
    except FlowError as error:
        result['checks'] = {'status': 'error', 'message': str(error)}
    stage = next((s for s in job['_flow']['stages']['stages'] if s['id'] == 'build'), {})
    return reply(folder, job, result, stage.get('after') or None)


def show_milestone(folder, kind=None):
    job = load_job(folder)
    if not job.get('run_dir'):
        raise FlowError('Nothing has run yet, so there is no chip to show.')
    return reply(folder, job, chip(folder, job, kind or 'next'))


def record_answer(folder, text):
    job = load_job(folder)
    job['answers'].append(text)
    if job.get('run_dir'):
        project(job['run_dir'], 'journey', 'asked')
    after = job['_flow']['stages'].get('after_answer')
    if after:
        job['expect'] = after
    save_job(folder, job)
    return reply(folder, job, {'recorded': text}, {'kind': 'question', 'run': after} if after else None)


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
    g.add_argument('--options', help="a composed card's options: a JSON file, or - for stdin")
    c = question.add_parser('choose', help='Record a pick; refuses an unknown option; returns where it leads')
    c.add_argument('option', help='<question id>.<option id>, or the question id with --typed')
    c.add_argument('--evidence'); c.add_argument('--typed', help='their own words, where the question takes them')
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
    st = metrics.add_parser('step', help='Prepare the engine run, then advance it one gate; export when it completes')
    st.add_argument('--model', required=True, help='your own model id, as the engine records it')
    ed = metrics.add_parser('edit', help='Change one metric or saved query by definition field; re-check it and hand over the edit card',
                            description=EDIT_REQUEST)
    ed.add_argument('--run-dir', required=True)
    ed.add_argument('request', help='a JSON file outside the run')
    milestone = verbs('milestone', 'What the person sees when work lands')
    v = milestone.add_parser('show', help='Draw the due chip or card')
    v.add_argument('kind', nargs='?')
    answer = verbs('answer', 'Answered questions')
    w = answer.add_parser('record', help='Record an answered question')
    w.add_argument('--question', required=True)
    return p


# A shared domain command in its own module beside this one (edit_metric.py), reached as `metrics edit`.
EDIT_REQUEST = ('The request file is {"name", "changes": [{"path", "value"}], "before", "after"}: path is a field of the '
                "metric's or saved query's definition (formula, source.sql, mandatory_filters, a query's sql, description), "
                'before and after the rule in plain words. A passing check keeps the change and hands over the edit card in '
                'show_first; a failing check restores the old rule. On a warehouse it returns run_on_warehouse with sql: run '
                'it, then edit again with {"name", "result"} (the rows, or {"error": ...}).')


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser().parse_args(argv)
    f = args.folder
    try:
        cmd = (args.noun, args.verb)
        if cmd == ('metrics', 'edit'):   # prints its own result: the edit card, or blocked with the reason
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import edit_metric
            return edit_metric.main(['--run-dir', args.run_dir, args.request])
        if cmd == ('job', 'start'): result = start(f, args.flow, args.samples)
        elif cmd == ('job', 'state'):
            job = load_job(f)
            result = reply(f, job, {})
        elif cmd == ('job', 'tasks'): result = record_tasks(f, args.kept)
        elif cmd == ('question', 'get'): result = get_question(f, args.id, args.free_text, args.options)
        elif cmd == ('question', 'choose'): result = choose(f, args.option, args.evidence, args.typed)
        elif cmd == ('source', 'samples'):
            job = load_job(f)
            result = reply(f, job, {'samples': on_offer(job.get('samples'))})
        elif cmd == ('source', 'add'): result = add_sample(f, args.sample)
        elif cmd == ('source', 'open'): result = open_demo(args.samples, args.sample, args.target)
        elif cmd == ('source', 'requests'): result = requests(args.samples, args.sample, args.run_dir)
        elif cmd == ('metrics', 'configure'): result = configure_metrics(f, args.sources)
        elif cmd == ('metrics', 'step'): result = step_metrics(f, args.model)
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
