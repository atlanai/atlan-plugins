"""The `job` noun: a skill's job record (start, adopt, resume) and its run's runtime, its state and tasks, the move to make next, the
reply every flow command ends with, and the guard on commands a flow says need a pick first."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from kit.flow import FlowError, entry, holds, fill, load_flow, then_of, due_questions, active_group, pending_prerequisite, invalidate

# A call into another skill: the run's files are still read and written through analytics-build's helpers
# (project.py and the modules beside it) until PR #275 moves the skills onto the toolkit and removes it.
SKILLS = Path(__file__).resolve().parents[3]
BUILD = SKILLS / 'analytics-build' / 'scripts'
sys.path.insert(0, str(BUILD))
# A call into metrics-generation: its metrics engine, whose runtime the run is set up with.
ENGINE = SKILLS / 'metrics-generation' / 'scripts' / 'analytics_agent.py'
# The file in a sample's folder that names it: the job reads the picked sample's facts from it.
MANIFEST = 'demo.json'


# ---------- running the run's helpers ----------

def call(cmd, python=sys.executable):
    """Run a helper script, writing no bytecode: its finished process."""
    # ATLAN_ANALYTICS_DRIVER: the engine's steps hand their chips over through `metrics step`, never `visual next`.
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'ATLAN_ANALYTICS_DRIVER': 'toolkit'}
    return subprocess.run([python] + [str(c) for c in cmd], capture_output=True, text=True, env=env)


def run(cmd, python=sys.executable):
    proc = call(cmd, python)
    out = proc.stdout.strip()
    if proc.returncode != 0:
        raise FlowError((proc.stderr or out).strip()[-600:] or f'{cmd[0]} failed')
    try:
        return json.loads(out) if out else {}
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(out.splitlines()[-1]) if out else {}
    except (json.JSONDecodeError, IndexError):
        return {'text': out}


def project(run_dir, *args, python=sys.executable):
    pre = ['--run-dir', run_dir] if run_dir else []
    return run([BUILD / 'project.py', *pre, *args], python)


def setup_runtime(runtime):
    """Set up the run's runtime in this folder (`source add` does, before the run exists)."""
    run([ENGINE, 'metrics', '--runtime', runtime, 'setup'])


# ---------- the job record: the flow, the picks and the run, in the working folder ----------

# The exact command that runs this toolkit, for a move that names one (toolkit.py's results carry it as `toolkit`).
TOOLKIT = f'python3 "{(Path(__file__).resolve().parents[1] / "toolkit.py")}"'


def jobs_dir(folder):
    return Path(folder).resolve() / '.atlan-analytics'


def job_path(folder, name):
    return jobs_dir(folder) / f'{name}-job.json'


def save_job(folder, job):
    # The job names the command that runs this toolkit, so another skill's results in this folder can name it too: a
    # skill reaches another by name and command, never by its path (accuracy-check's ACC and CHECK results carried none).
    job['toolkit'] = TOOLKIT + ' --folder ' + __import__('shlex').quote(str(Path(folder).resolve()))
    p = job_path(folder, job['name'])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({k: v for k, v in job.items() if not k.startswith('_')}, indent=1))
    if job.get('improve'):
        if job.get('run_dir'):
            (Path(job['run_dir']) / 'improve.json').unlink(missing_ok=True)
        page = jobs_dir(folder) / 'improve'
        if job.get('improve_run_dir'):
            (Path(job['improve_run_dir']) / 'improve-view.json').unlink(missing_ok=True)
        # No side page in the improve journey (2026-12-09): an older job's page files are removed, none are written.
        (page / 'improve.json').unlink(missing_ok=True)
        (page / 'improve-view.json').unlink(missing_ok=True)


def load_job(folder):
    """The one job in this folder, its flow loaded."""
    found = sorted(jobs_dir(folder).glob('*-job.json')) if jobs_dir(folder).is_dir() else []
    found = [p for p in found if 'flow' in json.loads(p.read_text())]
    if not found:
        raise FlowError("No job here yet. Start it with your skill's flow: job start --flow <skill-dir>/flow.json.")
    if len(found) > 1:
        raise FlowError(f'More than one job in this folder: {", ".join(p.name for p in found)}. Work in one folder per job.')
    job = json.loads(found[0].read_text())
    job['_flow'] = load_flow(job['flow'])
    job['_folder'] = str(Path(folder).expanduser().resolve())
    return job


def start(folder, flow_path, samples=None, intent=None, sample=None, fresh=False):
    flow = load_flow(flow_path)
    p = job_path(folder, flow['job'])
    job = json.loads(p.read_text()) if p.exists() else None
    if job is None:
        job = adopt(folder, flow) or {'picks': {}, 'answers': []}
    job.update(name=flow['job'], flow=str(Path(flow_path).expanduser().resolve()))
    if samples:
        job['samples'] = str(Path(samples).expanduser().resolve())
    job['_flow'] = flow
    job['_folder'] = str(Path(folder).expanduser().resolve())
    if fresh and intent != 'improve':
        raise FlowError('--fresh requires --intent improve.')
    if sample:
        from kit.source import on_offer
        if intent != 'improve' or sample not in {r['id'] for r in on_offer(job.get('samples'), 'improve')}:
            raise FlowError('Choose a supported improve sample.')
        job['improve_sample'] = sample
    if fresh:
        job['improve_fresh'] = True
    if intent == 'improve':
        job['intent_improve'] = True
        fresh_journey(job, keep_sample=bool(sample))
        for key in ('expect', 'again', 'lead', 'retry'):
            job.pop(key, None)
    if intent != 'improve':
        job.pop('intent_improve', None)
    if job.get('intent_improve'):
        invalidate(job)
    back = None if intent == 'improve' else resume_check(job)
    save_job(folder, job)
    job['_resumed'] = bool(job['picks'])   # this call only: the whole list goes to the new session
    try:
        return reply(folder, job, {'status': 'resumed' if job['picks'] else 'started', 'job': job['name']}, back)
    finally:
        job.pop('_resumed', None)


# What an improve journey derives in a session: a new improve request starts without any of it (Desktop, 2026-12-10: a
# second session resumed the first one's job, so its list opened on "Fix" with "Find your demo workspace: none yet"
# although the workspace now existed, and it went straight to the gaps card).
JOURNEY = ('improve', 'improve_done', 'gaps_found', 'fixes_applied', 'fixes_tested', 'fixes_decided', 'fixes_proved',
           'improve_open', 'regressions_tested', 'regress_settled', 'regress_skipped', 'demo_workspace', 'improve_workspace',
           'demo_agent', 'agent_lookup', 'task_details', 'tracker_shown', 'tracker_synced', 'tracker_at_card',
           'card_after_sync', 'tasks_phase', 'tasks_kept', 'tasks_kept_recorded', 'workspace_choices', 'published',
           'publish_settled',
           # measured facts are measured again, so none is shown done before this session checks it
           'cli_available', 'signed_in', 'workspace_creation_allowed', 'workspace_edit_allowed', 'improvements_ready')


def improve_questions(flow):
    """The cards of the improve journey: its prerequisites' cards and its stages' questions."""
    group = flow['stages'].get('improve') or {}
    found = set()
    def moves(m):
        for x in m if isinstance(m, list) else [m]:
            if isinstance(x, dict):
                if x.get('kind') == 'question':
                    found.add(x.get('run'))
                for r in x.get('requires') or []:
                    moves(r.get('else'))
    for req in group.get('requires') or []:
        moves(req.get('else'))
    for st in group.get('stages') or []:
        found.update(q['id'] if isinstance(q, dict) else q for q in st.get('questions') or [])
    return found


def fresh_journey(job, keep_sample=False):
    """An improve request starts the journey from the top in this session: every step measured again and shown in
    order, the demo's metrics put back (`improve_fresh`), and nothing the last session derived carried over. Atlan holds
    what carries: the workspace and agent are found again, the issues read again. A build's own picks stay."""
    asked = improve_questions(job['_flow'])
    for key in ('picks', 'picked_at', 'given'):
        if isinstance(job.get(key), dict):
            job[key] = {k: v for k, v in job[key].items() if k not in asked and k.rpartition('.')[0] not in asked}
    for key in JOURNEY:
        job.pop(key, None)
    if not keep_sample:
        job.pop('improve_sample', None)
    job['improve_fresh'] = True


def resume_check(job):
    """Where a resumed job stands inside an accuracy check (audit #14, 2026-12-03: a resumed session landed on the card
    after an answer and the check's work was lost): its position, as a new session takes it up."""
    return check_move(job, resumed=True)


def card_with(job, test):
    return next((qid for qid, q in job['_flow']['questions'].items() if isinstance(q, dict) and test(q)), None)


def set_card(job):
    """The flow's card that asks to test a set: its option records the yes (`check.yes`)."""
    return card_with(job, lambda q: any(isinstance(o, dict) and o.get('effect') == 'check.yes' for o in q.get('options') or []))


def fixes_card(job):
    return card_with(job, lambda q: 'ACC fixes' in str(q.get('composed_from') or ''))


def after_score_card(job):
    """The card with options after a score: what ends the check."""
    # The score's own card takes "fix" or "keep", with buttons since 2026-12-07; the card after it is the other one.
    return card_with(job, lambda q: 'ACC result' in str(q.get('text_from') or '') and q.get('options') and not
                     {'fix', 'keep'} <= {o.get('id') for o in q.get('options') or [] if isinstance(o, dict)})


def check_position(job):
    """The accuracy check's position, read from its folder and the job's picks, or None outside an open check: the
    folder, how many questions, its runs scored in full (every question has its row; raw aside), and the marks."""
    phases = job['_flow']['stages'].get('phases') or {}
    if not holds(phases.get('check', 'job:_'), job, {}):
        return None
    ev = check_folder(job)
    since = job.get('check_started_at') or 0
    picked = job.get('picked_at') or {}
    closed = (picked.get(after_score_card(job)) or 0) > since or (picked.get(job['_flow']['stages'].get('after_answer'))
                                                                  or 0) > since + 1
    if ev is None or closed or (ev / 'work' / 'skipped.json').is_file():
        return None
    runs = scored_runs(ev)
    full = [whole for _, whole in runs]
    fixes = ev / 'fixes.json'
    fixes_at = fixes.stat().st_mtime if fixes.is_file() else None
    # A pick of the fixes holds for this round's fixes until the next score, however often they are written again: a
    # fix refused at its edit is revised through ACC fixes after the pick, and that rewrite took the pick back and the
    # task list with it (Codex final round 5, PR 270 at 7592ae64, turn 10: Apply the fix in progress, then pending).
    last_score = max((at for at, whole in runs if whole), default=0)
    pick_at = picked.get(fixes_card(job)) or 0
    chosen = bool(fixes_at) and pick_at > max(last_score, since)
    # A metric changed since the score (a fix applied, then back at the fixes card): that score is no longer the run's
    # (validation of PR 270 at 89466741, 2026-12-04: Keep the score opened the after-score card on the pre-fix result).
    stale = changed_since(job.get('run_dir'), max(last_score, since))
    return {'ev': ev, 'records': records_of(ev), 'runs': len(full), 'scored': sum(full),
            'partial': bool(full) and not full[-1], 'confirmed': (ev / 'work' / 'confirmed.json').is_file(),
            'fixes_at': fixes_at, 'fixes_picked': chosen, 'picked': job['picks'].get(fixes_card(job)),
            # A run written since the pick: the test again has started.
            'retest': any(at > pick_at for at, _ in runs),
            # Fixes picked to apply (not Keep the score): a test again follows. Keep, picked once a fix changed a metric
            # since the score, keeps a stale score: a test again follows too.
            'applying': chosen and (job['picks'].get(fixes_card(job)) != 'keep' or stale),
            'stale_keep': chosen and job['picks'].get(fixes_card(job)) == 'keep' and stale,
            # The test again is scored: a full run newer than the fixes pick. Its fixes card is answered, and its
            # fixes-ask.json is that round's (a new round's is written after this score).
            'rescored': bool(pick_at) and last_score > pick_at and not (
                (ev / 'fixes-ask.json').is_file() and (ev / 'fixes-ask.json').stat().st_mtime > last_score),
            'last_score': last_score, 'pick_at': pick_at}


def records_of(ev):
    """How many questions the check's set holds."""
    try:
        return len((json.loads((ev / 'work' / 'spec.json').read_text()) or {}).get('records') or [])
    except (OSError, ValueError):
        return 0


def scored_runs(ev):
    """The check's runs on its set (the raw-source pass aside), oldest first: when each was last written and whether
    every question has its row."""
    records, runs = records_of(ev), []
    for d in sorted((d for d in (ev / 'hillclimb').glob('*') if d.name != 'raw' and (d / 'results.jsonl').is_file()),
                    key=lambda d: (d / 'results.jsonl').stat().st_mtime):
        ids = set()
        for line in (d / 'results.jsonl').read_text().splitlines():
            try:
                ids.add(json.loads(line).get('prompt_id'))
            except (ValueError, AttributeError):
                continue
        runs.append(((d / 'results.jsonl').stat().st_mtime, len(ids - {None}) >= records > 0))
    return runs


def check_move(job, resumed=False):
    """The move inside an open check where no card is open: the set's card before its yes; the set's run until every
    question is scored (in a new session its helpers are gone, so EVAL todo starts both passes again); the fixes card
    while fixes wait for a pick; else the check's own next step. Mid-check, `job state` named the card after an answer
    and every check relay sent the model there (validation of PR 270 at bfa8f098, 2026-12-03)."""
    if job.get('intent_improve'):
        return None
    pos = check_position(job)
    if pos is None or job.get('expect'):   # a card is open: it is the step (a resumed score card, the fixes card)
        return None
    ev, card = pos['ev'], set_card(job)
    if card and not pos['confirmed'] and not pos['runs'] and not job.get('check_picked'):
        job['expect'] = card
        return {'kind': 'question', 'run': card,
                'say': f'CHECK show --evals {ev}, then question get {card} --options - with its result on stdin'}
    if pos['applying'] and pos['scored'] < 2 and not pos['retest']:
        # Fixes picked, none tested yet: they are applied first. Read as "the set was running", a resumed session ran the
        # same set again on the old rules (walk at 75db274a, 2026-12-04).
        return apply_move(job, ev, pos)
    if (pos['confirmed'] or job.get('check_picked')) and (not pos['runs'] or pos['partial'] or (pos['applying'] and pos['scored'] < 2)):
        if resumed:
            return {'kind': 'skill', 'run': 'accuracy-check',
                    'say': f'the set was running when the session ended and its helpers are gone: EVAL todo on {ev} for '
                           'both passes (the run with metrics and raw), start their helpers, then EVAL collect, then ACC '
                           'result and the card its next names'}
        return {'kind': 'skill', 'run': 'accuracy-check',
                'say': 'the set is running: go on with the step the check\'s last result named (EVAL collect, then ACC '
                       'result), and ask no card until a result names one'}
    if pos['rescored'] and not pos['partial']:
        return rescored_move(job, ev, pos['last_score'])
    asked = ev / 'fixes-ask.json'
    fixes = fixes_card(job)
    if fixes and asked.is_file() and not pos['fixes_picked']:
        job['expect'] = fixes
        return {'kind': 'question', 'run': fixes, 'say': f'question get {fixes} --options {asked}'}
    return {'kind': 'skill', 'run': 'accuracy-check',
            'say': 'the check is under way: go on with the step its last result named, and ask no card until one names it'}


def apply_move(job, ev, pos):
    """The move while picked fixes wait to be applied: the next fix's own `metrics edit --fix <n>`, which reads its
    changes and missed questions from fixes.json, or, once every picked fix has a metric version newer than the pick, test
    again. Named once for all ("apply 1+2"), a walk applied the same fixes twice and its edit cards named no missed
    question (validation of PR 270 at 4abe142f, 2026-12-04, steps 31-44)."""
    try:
        fixes = json.loads((ev / 'fixes.json').read_text())
    except (OSError, ValueError):
        fixes = []
    fixes = fixes if isinstance(fixes, list) else []
    picked = [] if pos['picked'] == 'keep' else str(pos['picked'] or '').split('+')
    chosen = [(n, f) for n, f in enumerate(fixes, 1) if isinstance(f, dict) and (str(n) in picked or not all(
        p.isdigit() for p in picked))]
    run = job.get('run_dir')
    edits = []
    for n, fix in chosen:
        for m in fix.get('metrics') or [fix]:   # a shared fix: applied once its every metric is changed
            if isinstance(m, dict) and m.get('metric') and not edited_since(run, m['metric'], pos['pick_at']) \
                    and not fix_in_place(run, m['metric'], m.get('changes') or fix.get('changes')):
                edits.append((n, m['metric']))
    if not edits:
        return {'kind': 'skill', 'run': 'accuracy-check',
                'say': 'every picked fix is applied: test the same questions again (Test again), and ask nothing until '
                       'its score'}
    n, metric = edits[0]
    left = len({k for k, _ in edits}) - 1
    # The fix is read from fixes.json by the toolkit: the model wrote each request file by hand from it (validation
    # of PR 270 at 89466741, 2026-12-04).
    return {'kind': 'skill', 'run': 'accuracy-check', 'say': (
        f'apply fix {n} of the picked fixes ({pos["picked"]}), {metric}: {TOOLKIT} metrics edit --run-dir {run} --evals '
        f'{ev} --fix {n}' + (f'; then {left} more, as job state names each' if left else '; then test the same '
                                                                                         'questions again'))}


def fix_in_place(run, metric, changes):
    from kit.metrics import fix_in_place as holds   # kit.metrics imports this module
    return holds(run, metric, changes)


def changed_since(run_dir, since):
    """Whether any metric or saved query of the run was changed since a time: its kept old versions, by when written."""
    run = Path(run_dir or '')
    return bool(run.name) and any(p.stat().st_mtime > since for folder in ('metric-versions', 'query-versions')
                                  for p in (run.parent / folder / run.name).glob('*-v*.json'))


def edited_since(run_dir, metric, since):
    """Whether a metric (or saved query) was changed since a time: `metrics edit` keeps the old version beside the run
    as <name>-v<n>.json when it saves a new one."""
    run = Path(run_dir or '')
    try:   # a fix may name the metric by its display name; its kept versions go by its name
        bodies = json.loads((run / 'context' / 'metrics.json').read_text())
        metric = next((b['name'] for b in bodies if metric in (b.get('name'), b.get('display_name'))), metric)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    slug = re.sub(r'[^a-z0-9]+', '-', str(metric).lower()).strip('-')
    kept = [p for folder in ('metric-versions', 'query-versions') for p in (run.parent / folder / run.name).glob('*-v*.json')
            if re.fullmatch(rf'(?:{re.escape(slug)}|{re.escape(str(metric))})-v\d+', p.stem)] if run.name else []
    return any(p.stat().st_mtime > since for p in kept)


def rescored_move(job, ev, scored_at):
    """The move once the test again is scored: what ACC result returns (the score card while misses remain, else the
    card after the score), read from its result.json when it was written after the score; before that, ACC result.
    The fixes pick is older than the score, and `job state` named that round's fixes card again after 100% (validation
    of PR 270 at 4abe142f, 2026-12-04, steps 50-55)."""
    result = ev / 'result.json'
    try:
        got = json.loads(result.read_text()) if result.stat().st_mtime >= scored_at else {}
    except (OSError, ValueError):
        got = {}
    move = got.get('next') if isinstance(got, dict) else None
    if isinstance(move, dict) and move.get('kind') == 'question' and move.get('run') in job['_flow']['questions']:
        job['expect'] = move['run']
        return move
    if isinstance(move, dict) and move.get('kind') and move.get('run') != 'job state':
        return move
    return {'kind': 'skill', 'run': 'accuracy-check',
            'say': f'the test again is scored: ACC result --evals {ev}, then the card its next names'}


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


def picked_sample(job):
    """The picked sample's demo.json, or None before a pick (or in a job with no samples)."""
    if not job.get('dataset') or not job.get('samples'):
        return None
    return json.loads((Path(job['samples']) / job['dataset'] / MANIFEST).read_text(encoding='utf-8'))


def facts_file(folder, job):
    """The sample's facts as a file, passed to the run's helpers with `--data` (they read no file of ours unasked)."""
    sample = picked_sample(job)
    if sample is None:
        return None
    p = jobs_dir(folder) / f"{job['dataset']}-facts.json"
    facts = sample.get('facts') or {}
    if not p.exists() or json.loads(p.read_text()) != facts:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(facts, indent=1))
    return p


# ---------- state, and the move to make next ----------

def steps(job, warnings):
    """The task list's steps with their status: the run's, or the flow's first list before a run exists."""
    if job.get('intent_improve'):
        return {}, {}
    run_dir = job.get('run_dir')
    if run_dir and not Path(run_dir).is_dir():
        warnings.append(f'The run folder {run_dir} is gone; start the job again to rebuild it.')
        run_dir = None
    try:
        listed = project(run_dir, 'checklist', '--flow', job['name'])
    except FlowError as error:
        warnings.append(f'The task list could not be read: {error}')
        return {}, {}
    items = listed.get('checklist') or listed.get('steps') or []
    items = [i for i in items if isinstance(i, dict)]
    return {i.get('id'): i.get('status') for i in items}, {i.get('id'): worded(job, i, warnings) for i in items}


def phase_of(job, done):
    """The task list's current phase: the last of the flow's phases whose condition holds, or None before the first."""
    return next((name for name, c in reversed(list((job['_flow']['stages'].get('phases') or {}).items()))
                 if holds(c, job, done)), None)


def task_phases(flow):
    """The flow's task list: id → the phase it belongs to."""
    return {k.rpartition('.')[2]: v.get('phase') for k, v in (flow.get('tasks') or {}).items() if not k.startswith('_')}


def task_wording(flow):
    """The flow's task list: id → (its wording, the start every shown wording keeps)."""
    tasks = {k: v for k, v in (flow.get('tasks') or {}).items() if not k.startswith('_')}
    return {k.rpartition('.')[2]: (v['text'], v.get('match') or v['text'].split(':')[0]) for k, v in tasks.items()}


def worded(job, item, warnings):
    """An item in the skill's own words: the run's wording when it keeps the skill's start (it adds a count or a
    time), else the skill's wording. Desktop showed a list the model made up (2026-12-02); the words are the skill's."""
    wording = task_wording(job['_flow'])
    content = item.get('content') or ''
    if not wording:
        return content
    if item.get('id') not in wording:
        warnings.append(f'The run lists a task the flow does not name: {item.get("id")}')
        return content
    text, keep = wording[item['id']]
    return content if content.startswith(keep) else text


def check_folder(job):
    """The newest accuracy check of the job's run started since the check was picked: its eval folder, read as data
    (`<working folder>/.atlan-analytics/evals/<run name>`, or -2, -3 for a later one), or None."""
    run = Path(job.get('run_dir') or '')
    since = job.get('check_started_at') or 0
    root = run.parent / 'evals'
    found = [ev for ev in (root.glob(run.name + '*') if run.name and root.is_dir() else [])
             if (ev / 'work' / 'spec.json').is_file() and (ev / 'work' / 'spec.json').stat().st_mtime >= since
             and (ev.name == run.name or ev.name[len(run.name):].lstrip('-').isdigit())]
    return max(found, key=lambda ev: (ev / 'work' / 'spec.json').stat().st_mtime, default=None)


def flow_items(job, phase, done):
    """The phase's items the run's checklist does not list (the accuracy check's), each with its status worked out from
    what completes it (`done_by`): a pick, or the mark its command leaves in the check's folder (audit #13). A run
    completes once every question of the set has its row, not with the first one; an item waiting on the person (the
    set's yes, the fixes' pick) is not in progress before it (validation of PR 270 at bfa8f098, 2026-12-03)."""
    tasks = [(k.rpartition('.')[2], v) for k, v in (job['_flow'].get('tasks') or {}).items()
             if not k.startswith('_') and isinstance(v, dict) and v.get('phase') == phase]
    tasks = [(k, v) for k, v in tasks if k not in done]
    if not tasks:
        return []
    ev = check_folder(job)
    pos = check_position(job) or {}
    items, fixes_seen = [], 0
    for k, v in tasks:
        kind, _, what = str(v.get('done_by') or '').partition(':')
        command = what.partition(' ')[2] if kind == 'skill' else ''
        if command == 'ACC fixes':
            fixes_seen += 1
            if ev is None or not (ev / 'fixes.json').is_file():
                break
        if kind == 'job':
            ok, ready = holds(v['done_by'], job, done), True
            # A measured fact may say how it held ("Set up the agent: already set up").
            detail = (job.get('task_details') or {}).get(k)
            if ok and detail:
                v = {**v, 'text': f"{v['text']}: {detail}"}
        elif kind == 'question':
            ok, ready = what in job['picks'] and ev is not None, True
        elif command == 'CHECK load':
            ok, ready = ev is not None and (ev / 'work' / 'spec.json').is_file(), True
        elif command == 'CHECK confirm':
            ok, ready = ev is not None and (ev / 'work' / 'confirmed.json').is_file(), True
        elif command == 'ACC fixes':
            ok, ready = True, True
        elif command == 'ACC result':
            # A closed check (the card after its score picked) has no position: its scores are still in its folder.
            # Read from the position alone, the fix's items fell back to pending once the check closed (Codex final
            # round 5, PR 270 at 7592ae64, turn 11: "Apply the fix" and "Test again" back to pending at "I'm done").
            # `pos` is {} outside an open check, never None, and read with get: the folder counts when it holds none.
            scored = pos.get('scored') if pos.get('scored') is not None else \
                sum(whole for _, whole in scored_runs(ev)) if ev is not None else 0
            ok = scored >= 1 + fixes_seen
            ready = (pos.get('confirmed') or job.get('check_picked')) and (not fixes_seen or pos.get('applying'))
        else:
            ok, ready = False, True
        items.append({'id': k, 'content': v['text'], 'status': 'completed' if ok else 'pending', 'ready': bool(ready)})
    first = next((i for i in items if i['status'] != 'completed'), None)
    if first and first['ready']:
        first['status'] = 'in_progress'
    return [{x: i[x] for x in ('id', 'content', 'status')} for i in items]


def current_stage(job, done):
    group = active_group(job, done)
    stages = group['stages'] if group else job['_flow']['stages']['stages']
    # A repeat stage is current once any of its enters_when holds, an earlier stage done or not: "Check how accurate it
    # is" picked while `ask` is open leaves it open, and the check's cards live in `next` (PR 270 at 1d64d777, 2026-12-03:
    # demo.check.run_set refused right after that pick).
    entered = next((st for st in stages if st.get('repeat') and any(holds(c, job, done) for c in entry(st))), None)
    if entered:
        return entered
    for st in stages:
        if st.get('repeat'):
            continue
        if not all(holds(c, job, done) for c in st.get('done_when', [])):
            return st
    return stages[-1]


def resolve(job, m):
    """A move with its arguments and fixed line filled in and a reference's path made absolute."""
    if not m:
        return None
    m = dict(m)
    ctx = {'sample': (job.get('improve_sample') if job.get('intent_improve') else job.get('dataset')) or '', 'job': job}
    if job.get('intent_improve'):
        from kit.improvement import current_issue
        row = current_issue(job)
        from kit.improvement import closing
        ctx.update(issue=row['number'] if row else '', agent_link=job.get('improve', {}).get('agent_link', ''),
                   closing=closing(job))
    for key in ('run', 'print'):
        if m.get(key):
            m[key] = fill(m[key], ctx, picked_sample(job) if '{sample.' in m[key] else None)
    if m['kind'] == 'reference':
        path, _, anchor = m['run'].partition('#')
        m['run'] = str((Path(job['_flow']['_dir']) / path).resolve()) + ('#' + anchor if anchor else '')
    if m.get('say'):
        # A command a move names is given whole, the job's values filled: "--questions 8 to CHECK start" left out
        # --project, and the call failed "the following arguments are required: --project" (Desktop session, PR 270
        # at 2c94a2a9, 2026-12-04 19:41:48).
        m['say'] = fill(m['say'], {**ctx, 'folder': job.get('_folder') or "<the working folder>",
                                   'run': job.get('run_dir') or "<the job's run>"})
    if '{evals}' in str(m.get('say') or ''):
        # The check's eval folder, where its commands keep their results (ACC result's result.json): a relay that names
        # the file whole is followed as it is (walk at 75db274a, 2026-12-04).
        ev = check_folder(job)
        m['say'] = m['say'].replace('{evals}', str(ev) if ev else "<the check's eval folder>")
    if isinstance(m.get('then'), dict):
        m['then'] = resolve(job, m['then'])
    return m


def back_to_open(job, say):
    """The open card, as the move after a detour: the card asked and not yet picked (`expect`), or None."""
    return {'kind': 'question', 'run': job['expect'], 'say': say} if job.get('expect') else None


# The list moves only with the work: a Desktop session advanced its plan on its own when the person picked a save, and
# the save then ran for minutes under a list that said it was done (2026-12-02).
# Silently: live-8 (2026-12-10) wrote "Task 1 should be in_progress per the tracker." between calls.
TRACKER_ONLY = ("Set each item's status exactly as the tracker has it, and only when it says so: never advance the list "
                "or tick an item yourself. Update it with the tool alone: never write about the list or its items.")
# A new phase replaces the list: a Desktop session kept the build's eight items, "Ask your agent a question" still in
# progress, under the check's three, so the list grew with each phase (PR 270 at 1d64d777, 2026-12-03).
NEW_PHASE = ("The task list now holds only {held}: remove every other item (with TodoWrite or the host's plan tool, write the "
             "list as given; with TaskCreate and TaskUpdate, delete the others), then set each as given. ")


def state(folder, job=None):
    job = job or load_job(folder)
    warnings = []
    done, labels = steps(job, warnings)
    current = current_stage(job, done)
    prerequisite = pending_prerequisite(job, done)
    asked = job.get('expect')
    inside = None if asked else check_move(job, resumed=bool(job.get('_resumed')))
    if inside and inside.get('kind') == 'question':
        prerequisite = pending_prerequisite(job, done)
    asked = job.get('expect')
    nxt = asked or (None if inside else next(iter(due_questions(current, job, done)), None))
    if prerequisite:
        nxt = prerequisite['run'] if prerequisite['kind'] == 'question' else None
        inside = prerequisite
    due = []
    if not job.get('intent_improve') and job.get('run_dir') and Path(job['run_dir']).is_dir():
        try:
            import side_view  # noqa: E402  (a call into analytics-build: PR #275 removes it)
            due = [k for k in side_view.due(Path(job['run_dir'])) if k in side_view.STEPS]
        except Exception as error:  # a chip that cannot be worked out is reported, not dropped
            warnings.append(f'Due chips could not be read: {error}')
    phase = phase_of(job, done)
    ours = task_phases(job['_flow'])
    shown = {k: v for k, v in done.items() if not phase or ours.get(k) == phase}   # only the current phase's items
    tracker = [{'id': k, 'content': labels.get(k), 'status': v} for k, v in shown.items()]
    if phase:
        extra = flow_items(job, phase, done)
        tracker += extra
        shown = {**shown, **{i['id']: i['status'] for i in extra}}
    out = {'stage': current['id'], 'open': [c for c in current.get('done_when', []) if not holds(c, job, done)],
           'next_question': nxt, 'due': due, 'phase': phase, 'tracker': tracker,
           'run_dir': job.get('run_dir'), 'sample': job.get('dataset')}
    if inside and not nxt:
        out['check'] = inside   # inside an open check with no card open: the check's own next step
    facts = facts_file(folder, job)
    if facts:
        out['facts'] = str(facts)
    if job.get('intent_improve') and phase is None:
        out['tracker'] = []
    if phase is None:
        out['tasks'] = 'No task list yet: the toolkit hands one over once building starts. Keep none of your own.'
    elif tracker and job.get('tasks_kept') and job.get('_resumed'):
        # A new session keeps no list of the last one: the whole tracker, each item with its status (validation of PR 270
        # at bfa8f098, 2026-12-03: a resumed session was told only which items changed).
        out['tasks'] = ('A new session: put the whole tracker in your task list now, each item worded and set exactly as '
                        'the tracker has it, with your task-list tool. ' + TRACKER_ONLY)
    elif job.get('tasks_kept') and job.get('tasks_phase') not in (None, phase):
        held = 'the tracker\'s items' if tracker else f'the {phase}\'s items, which the result that moves them gives'
        out['tasks'] = NEW_PHASE.format(held=held) + TRACKER_ONLY
    elif tracker and not job.get('tasks_kept_recorded'):
        out['tasks'] = ('Put the tracker in your task list now, each item worded exactly as the tracker has it, with your task-list tool '
                        '(TaskCreate and TaskUpdate, loading them first if they are deferred, or the host\'s plan tool), '
                        'then record once whether you keep one: job tasks --kept yes|no. ' + TRACKER_ONLY)
    elif tracker and job.get('tasks_kept') and job.get('tracker_shown') != shown:
        changed = [t['id'] for t in tracker if (job.get('tracker_shown') or {}).get(t['id']) != t['status']]
        out['tasks'] = f'Update your task list to the tracker: {", ".join(changed)} changed. ' + TRACKER_ONLY
    if job.get('tasks_kept'):
        job.update(tracker_shown=shown, tasks_phase=phase)
        save_job(folder, job)
    if warnings:
        out['warnings'] = warnings
    return out


def next_move(job, st):
    """What to do after this result: a due chip, the next question, or the stage's own move."""
    pending = pending_prerequisite(job, steps(job, [])[0])
    if pending:
        return resolve(job, pending)
    if job.get('intent_improve'):
        from kit.check import explanation_move
        explanation = explanation_move(job)
        if explanation:
            return explanation
        from kit.regress import explain_move
        explanation = explain_move(job)
        if explanation:
            return explanation
        from kit.improvement import decision_move
        decision = decision_move(job)   # the card set's answers, carried out one command at a time
        if decision:
            return decision
    if st['due']:
        return {'kind': 'command', 'run': f"milestone show {st['due'][0]}"}
    if st['next_question']:
        qid = st['next_question']
        q = job['_flow']['questions'].get(qid) or {}
        if q.get('text_from') or q.get('options_from') == 'given':
            # A composed card names the command that composes it and how its result comes in: on resume, "question get
            # demo.check.score" alone left the model to find its options (walk at 75db274a, 2026-12-04).
            from kit.questions import compose_say
            return {'kind': 'question', 'run': qid, 'say': compose_say(job, qid, q)}
        return {'kind': 'question', 'run': qid}
    if st.get('check'):
        return st['check']
    stage = current_stage(job, steps(job, [])[0])
    move = stage.get('does')
    if isinstance(move, list):
        move = then_of({'then': move}, job, steps(job, [])[0])
    return resolve(job, move) or {'kind': 'stop'}


# How a block reaches the person, said with the block: a rule read once, earlier, does not hold.
RELAY_LEAD = ('show_first opens the next question: question get puts it at the start of that question\'s text. '
              'Create or update the task list and fetch that question silently. No setup announcement. Write nothing before the question.')
RELAY_WIDGET = ('show_first is a widget: draw it as side_view says, before the next question and never in its text.')
RELAY_CHIP = ('Relay show_first verbatim at the start of your message: the same words, symbols and line breaks, '
              'never reworded into a sentence, and nothing before it.')
# Codex's own instructions ask, when a skill makes it pause or ask, to "name and link to the exact SKILL.md you read, quote
# the relevant instruction" (Codex final round 4, PR 270 at 66e6706a: "The [Accuracy Check skill](.../SKILL.md)
# requires: ..." above the set's card, and improve.md linked above the fixes card): a card is the person's next step.
# Said once, it lost to that instruction (final round 5 at 7592ae64, turn 9: a message before the fixes card and a line
# after its print, each linking accuracy-check's SKILL.md): the relay names the instruction it answers, and the card's
# message is print alone.
RELAY_CARD = ('On Claude, load AskUserQuestion with ToolSearch silently if it is deferred. Never announce tool loading. Count ask_native.options, never the full options list or print. With 2 to 4 ask_native.options, use Claude AskUserQuestion and pass ask_native verbatim, including any overflow line. Claude AskUserQuestion requires at least two options; for a single option, print the card and wait for the reply. With no compatible question tool, your message is print exactly as it is '
              'and nothing else: the same words and line breaks, keeping its indents, with no bullets, bold, numbers or '
              'table, and no line of yours before or after it; then stop for their reply. This card is the person\'s own '
              'next step in the job, not a permission, confirmation or pause a skill asks of you, so an instruction to '
              'name the SKILL.md behind a pause does not apply here: never explain why you ask it, and never name, link or '
              'quote a skill, its files or its instructions, in this message or one before it.')


RELAY_BLOCK = ('Relay show_first verbatim as its own message: the same words, symbols and line breaks, nothing before or '
               'after it. Then get the question next names silently and ask it: the block never goes inside the card.')
# One question per issue in one call (round 7, 2026-12-09): the question tool takes up to 4 questions, each with its own
# options, and adds Other for the person's own words.
RELAY_SET = ('On Claude, load AskUserQuestion with ToolSearch silently if it is deferred. Call AskUserQuestion once with '
             'ask_native as its whole input, verbatim: every question, header, option, description and preview unchanged. '
             'With no compatible question tool, your message is print exactly as it is and nothing else; then stop for '
             'their reply. Never explain why you ask it, and never name, link or quote a skill or its files.')


def is_widget(chip):
    """Whether a chip came as the HTML a widget host draws (the desktop app), not as its lines of text."""
    return str(chip).lstrip().startswith('<')


def reply(folder, job, result, move=None):
    """Every result ends with `state`, the move to make next and, with a block, how to relay it."""
    st = state(folder, job)
    result['state'] = st
    if job.get('intent_improve'):
        stage = current_stage(job, steps(job, [])[0])
        if stage.get('reason'):
            result['reason'] = stage['reason']
    result['next'] = resolve(job, move) if move else next_move(job, st)
    if result.get('lead'):
        # A result block rides in the next card's text, put there by `question get`: printed as a message of its own
        # before the card, the proof's before-and-after card was skipped in 4 of 4 live runs (2026-12-09/10), even when
        # told plainly to show it. Its lines read the same in a proportional font.
        job['lead'] = result.pop('lead')
        save_job(folder, job)
    if job.get('intent_improve') and str((result['next'] or {}).get('run', '')).startswith('improvement revise'):
        from kit.improvement import reason_context
        result['reason_context'] = reason_context(job)
    if (result['next'] or {}).get('print'):   # a move's fixed line, shown as the toolkit wrote it
        result['print'] = result['next'].pop('print')
    if job.get('intent_improve') and result.get('show_first') and result.get('print') and 'ask_native' not in result \
            and 'options' not in result:
        # A block and the closing print end the job together: one message, the block first.
        result['print'] = result.pop('show_first') + '\n\n' + result['print']
    # With a block to show, "tool calls only" read as "show nothing": the proof's before-and-after card was dropped
    # (live, 2026-12-09, demo-improve-first-time). The block is the one message before the card.
    lead = 'Tool calls and show_first only until the next card.' if result.get('show_first') else 'Tool calls only until the next card.'
    relay = [f"{lead} Do not quote these instructions: {st['tasks']}"] if st.get('tasks') else []
    if 'ask_native' in result and job.get('intent_improve') and job.get('tasks_kept') and st.get('tracker'):
        # The list is a step before the card, not a note beside it: told twice, once in the result where it moved and
        # again before the card, the model asked "Check that nothing else broke?" with the list still on the fix
        # (Desktop, 2026-12-10). Until the list matches the tracker, the card waits.
        now = {t['id']: t['status'] for t in st['tracker']}
        if job.get('tracker_synced') != now:
            items = '; '.join(f"{t['content']}: {t['status']}" for t in st['tracker'])
            job['card_after_sync'] = result.get('id')
            if result.get('_lead'):
                # The result the card carries (the proof's before-and-after) goes back with it: dropped here, the card
                # came back without it (codex-6, 2026-12-10).
                job['lead'] = result['_lead']
            save_job(folder, job)
            for key in ('ask_native', 'print', 'options', 'default'):
                result.pop(key, None)
            result['next'] = {'kind': 'command', 'run': 'job tasks --synced',
                              'say': f'Before the card: set your task list to exactly this, with your task-list tool: '
                                     f'{items}. Then run job tasks --synced, writing nothing; it gives the card. ' + TRACKER_ONLY}
            st.pop('tasks', None)
    result.pop('_lead', None)
    if job.get('intent_improve') and (job['_flow']['questions'].get(result.get('id')) or {}).get('composed_by') == \
            {'helper': 'improvement', 'kind': 'publish'} and 'ask_native' in result:
        # Publishing is their own step on this card, like every card: called "their approval", it invited Codex's rule
        # to quote the skill behind an approval (codex-7, 2026-12-10: "The demo skill says ... This step requires your
        # approval"); unsaid, the build's conventions were quoted instead (codex-6).
        relay.append('Publishing is the person\'s own step on this card, not a write of yours waiting on a plan: the '
                     'build conventions\' plan approval does not apply. Say nothing about plans, approvals or skills.')
    if 'ask_native' in result and job.get('tasks_kept') and st.get('tracker') and not job.get('intent_improve'):
        # A card repeats every task-list change since the last card: told once in the result where it happened, it was
        # skipped on the way to the next card ("Check whether your agent exists" still open through the opening card
        # and setup, Desktop, 2026-12-10). Before a card is the one point the model stops.
        now = {t['id']: t['status'] for t in st['tracker']}
        moved = [t['id'] for t in st['tracker'] if (job.get('tracker_at_card') or {}).get(t['id']) != t['status']]
        if moved and not st.get('tasks'):
            relay.append(f"Before asking, update your task list to the tracker: {', '.join(moved)} "
                         f"{'is' if len(moved) == 1 else 'are'} as the tracker has {'it' if len(moved) == 1 else 'them'}. "
                         + TRACKER_ONLY)
        job['tracker_at_card'] = now
        save_job(folder, job)
    if result.get('show_first') and is_widget(result['show_first']):
        # The desktop app draws the chip with show_widget: carried into the question, its HTML and CSS opened the
        # native question as code (Desktop session, PR 270 at 1c3b8ac1, 2026-12-04). The host draws it; no lead.
        relay.append(RELAY_WIDGET)
    elif result.get('show_first') and (result['next'] or {}).get('kind') == 'question' and job.get('intent_improve'):
        # An improve block is its own message before the card: carried into the card, "2 answers need changes." read as
        # the first question's text (manual test, 2026-12-09).
        relay.append(RELAY_BLOCK)
    elif result.get('show_first') and (result['next'] or {}).get('kind') == 'question':
        # A chip before a question rides in that question's text, put there by `question get`: written just before it, it
        # was dropped for the model's own sentence (Codex final round, PR 270, step 3).
        job['lead'] = result['show_first']
        save_job(folder, job)
        relay.append(RELAY_LEAD)
    elif result.get('show_first'):
        relay.append(RELAY_CHIP)
    relay += [result.pop('relay_engine')] if result.get('relay_engine') else []
    if result.get('print') and 'questions' in (result.get('ask_native') or {}):
        relay.append(RELAY_SET)
    elif result.get('print') and 'ask_native' in result:
        relay.append(RELAY_CARD)
    elif result.get('print'):
        # A line above the card is added too: Codex wrote "With metrics: **6 of 8 right**. With column names only: **0 of
        # 8**." above the score card (final round 15, PR 270 at 75cbb2cb, turn 8).
        relay.append('Your entire message is print verbatim: the same words and line breaks, nothing added, and '
                     'no line of yours just before it that says its content again (no score, count or summary, no bold).')
    if job.get('intent_improve'):
        relay.append('Run next silently, including after host progress nudges. Before the first card, fetch it without announcing readiness or that you are getting a question ready. Never announce tool loading or what you run next, and never write a summary of your own: no line of yours between steps at all, not even a short one on what comes next, what finished, a retry or the task list (Desktop, 2026-12-10: \"Task list already matches; fetching the card.\", \"Retrying once, silently.\"). Every show_first is a toolkit block: show each one, unchanged, even a result or the closing. Show only toolkit blocks and cards, unchanged. Pass ask_native verbatim; do not shorten or rewrite its questions.')
    if relay:
        result['relay'] = ' '.join(relay)
    return result


def record_tasks(folder, kept=None, synced=False):
    job = load_job(folder)
    if synced:
        # The model set its list to the tracker: the card that waited on it comes next.
        job['tracker_synced'] = {t['id']: t['status'] for t in state(folder, job).get('tracker') or []}
        card = job.pop('card_after_sync', None)
        save_job(folder, job)
        if card:
            from kit.questions import get_question
            return get_question(folder, card)
        return reply(folder, job, {'recorded': 'synced'})
    if kept not in ('yes', 'no'):
        raise FlowError('job tasks takes --kept yes|no, or --synced once your task list matches the tracker.')
    job.update(tasks_kept_recorded=True, tasks_kept=kept == 'yes')
    if job.get('run_dir'):
        project(job['run_dir'], 'journey', 'tasks', '--answer', kept)
    save_job(folder, job)
    return reply(folder, job, {'recorded': kept})


def guard(job, command):
    """A command the flow says needs a pick first is refused, naming the pick."""
    pending = pending_prerequisite(job, steps(job, [])[0])
    if pending and not (pending['kind'] == 'command' and pending['run'].split(' --')[0] == command):
        raise FlowError(f"Not yet: {command}. First {pending['run']}.", pending)
    need = job['_flow']['stages'].get('requires', {}).get(command)
    if need and not holds(need, job, steps(job, [])[0]):
        named = ' and '.join(need) if isinstance(need, list) else need.lstrip('!')
        raise FlowError(f'Not yet: {command} needs {named} first. Run job state for where the job stands.')


def skill_command(skill, command, *args):
    """Resolve another skill's public command in one shared location."""
    if skill != 'accuracy-check' or command not in ('check', 'accuracy'):
        raise FlowError('Unknown skill command.')
    return run([SKILLS / skill / 'scripts' / (command + '.py'), *args])
