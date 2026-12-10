"""The `source` noun: the sample sources a skill ships (list, manifest, open, requests) and `source add`.

A sample source is a folder with a demo.json (its dashboard file, database, schema, picker row, intent, facts and
welcome) and its dashboard, CSVs and query history laid out as a project. Every function takes the folder of samples
it reads, `samples`: --samples, or the job's own. Preparation writes the database inside the folder it surveyed, so a
run works in a folder of the person's.

The plugin directory holds a plugin for review when a file is over 256 KiB or is binary, so a
sample ships some files in pieces and the working folder gets them whole: a big file as `<file>.part1`,
`<file>.part2`, … joined in order, and a Power BI template as its entries in `<name>.pbit.parts/`,
zipped back into `<name>.pbit`. To change one, edit the whole file, then split it again at line ends."""
import io
import json
from pathlib import Path
import re
import sys
import zipfile

from kit.flow import FlowError
from kit.job import MANIFEST, guard, load_job, project, reply, save_job, setup_runtime
from kit.milestone import chip
# Calls into analytics-build: the run's layout and project, until PR #275 removes them.
from project import Project  # noqa: E402
import layout  # noqa: E402

FIELDS = ('bi', 'database', 'schema')
PART = re.compile(r'(?P<name>.+)\.part(?P<n>[1-9][0-9]*)')
TEMPLATE_PARTS = '.pbit.parts'
# Power BI writes a template's entries in this order, each but [Content_Types].xml as UTF-16-LE.
TEMPLATE_ORDER = ('[Content_Types].xml', 'Version', 'DataModelSchema', 'Report/Layout', 'Settings', 'Metadata')
UTF8_ENTRIES = ('[Content_Types].xml',)
# The sample's accuracy check set (its questions and trusted SQL), installed by the check, never placed in the working
# folder: the build surveys that folder, and the set's SQL would read as past queries.
EVALS = 'evals'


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
        if relative.parts[0] in (EVALS, 'trident'):
            continue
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


def on_offer(samples, describe_with=None):
    out = []
    for demo in demos(samples):
        d = manifest(samples, demo)
        if describe_with and d.get(describe_with, {}).get('available') is False:
            continue
        if 'picker' in d:
            row = {'id': demo, **d['picker']}
            if describe_with:
                if not isinstance(d.get(describe_with), dict) or not d[describe_with].get('description'):
                    raise FlowError(f'{demo}: demo.json has no {describe_with} description.')
                row['description'] = d[describe_with]['description']
            out.append(row)
    return sorted(out, key=lambda d: d.get('order', 99))


def runtime_python(rt):
    for cand in sorted(Path(rt).glob('**/bin/python3')):
        return str(cand)
    return sys.executable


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
    setup_runtime(rt)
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
