"""The `metrics` noun: configure the engine, step it one gate at a time, and edit one metric or saved query.

The engine is metrics-generation's and the run's files are analytics-build's: both are calls into another skill,
debt that PR #275 removes."""
import copy
import json
from pathlib import Path
import re

from kit.flow import FlowError
from kit.job import (ENGINE, back_to_open, call, child_refusal, current_stage, guard, jobs_dir, load_job,
                     project, reply, save_job, steps)
from kit.milestone import chip_marks, due_chip
# Calls into analytics-build: the run's own files, read and written through its modules.
from project import Project, ProjectError, mine, query_value  # noqa: E402  (mine: the contract a metric is checked against)
from context_state import digest, ordinary  # noqa: E402
import layout  # noqa: E402


def configure_metrics(folder, sources):
    folder = Path(folder).resolve()
    job = load_job(folder)
    guard(job, 'metrics configure')
    stage = current_stage(job, steps(job, [])[0])   # the stage this command runs in leads on
    run_dir = job.get('run_dir')
    if not run_dir:
        raise FlowError('No source is loaded yet: source add first.')
    if job.get('scope'):
        project(run_dir, 'scope', job['scope'])
    history = sources == 'dashboard+history'
    if history:
        project(run_dir, 'history')
    req = jobs_dir(folder) / f"{job['name']}-engine-request.json"
    req.write_text(json.dumps({'sources': 'all' if history else 'dashboard', 'bi': job.get('bi')}), encoding='utf-8')
    cfg = project(run_dir, 'engine-config', req)
    job['engine_run'] = cfg.get('engine_run')
    job['engine_config'] = cfg.get('config')
    job.pop('engine_prepared', None)
    save_job(folder, job)
    return reply(folder, job, {'status': 'ok', 'config': cfg.get('config'), 'engine_run': cfg.get('engine_run'),
                               'runtime': job.get('runtime')}, stage.get('next'))


def engine_dir(job):
    path = Path(job.get('engine_run') or 'engine')
    return path if path.is_absolute() else Path(job['run_dir']) / path


def engine(job, *args):
    """Return the exit code, display text, JSON result and any refusal. Exit 3 pauses at a gate."""
    proc = call([ENGINE, 'metrics', '--runtime', job['runtime'], *args])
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
    allowed = (0,) if args[0] == 'export' else (0, 3)
    if proc.returncode not in allowed:
        fallback = {'prepare': 'The engine could not prepare the run.', 'advance': 'The engine stopped.',
                    'export': 'The engine could not export the results.'}
        return proc.returncode, '', {}, child_refusal(data, fallback[args[0]])
    return proc.returncode, chip, data, None


def step_metrics(folder, model):
    """Prepare the engine run on first use, then advance it one gate: the gate to answer, or the export when done."""
    folder = Path(folder).resolve()
    job = load_job(folder)
    guard(job, 'metrics step')
    stage = current_stage(job, steps(job, [])[0])   # its `after` is where the job goes once the build exports
    if not job.get('engine_config'):
        raise FlowError('Configure the metrics first: metrics configure --sources <their pick>.')
    run_dir = Path(job['run_dir'])
    edir = engine_dir(job)
    if not job.get('engine_prepared'):
        _, _, _, error = engine(job, 'prepare', '--run', edir, '--config', job['engine_config'], '--approval-mode', 'auto')
        if error:
            raise error
        job['engine_prepared'] = True
        save_job(folder, job)
    code, chip, data, error = engine(job, 'advance', '--run', edir, '--model', model)
    if error:
        raise error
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
    export = run_dir / 'engine-export'
    _, _, _, error = engine(job, 'export', '--run', edir, '--context', export)
    if error:
        raise error
    project(str(run_dir), 'use-engine', edir)
    result['exported'] = str(export)
    result['installed'] = install_export(run_dir, export)
    # Every metric's and saved query's check runs here, on the demo's local data, in one call: a check that fails
    # holds that item and the rest go on, so nothing is left for the model to run by hand.
    try:
        result['checks'] = project(str(run_dir), 'check-all')
    except FlowError as error:
        result['checks'] = {'status': 'error', 'message': str(error)}
        if error.next:
            result['checks']['next'] = error.next
    if result['checks'].get('status') == 'ok' and not result['checks'].get('ran'):
        # A build that checked nothing built nothing usable: the checks ran on an empty context and said "ok"
        # (Desktop session, PR 270 at 102baf7b, 2026-12-03).
        raise FlowError('The build completed, but none of its metrics or saved queries was checked: the context holds '
                        'none. Say so in one line and stop; nothing of this build is ready to use.')
    return reply(folder, job, result, stage.get('after') or None)


# The files the engine's export installs into the run's context, unchanged (metrics-generation's export procedure).
EXPORTED = ('metrics.json', 'queries.json', 'links.json', 'metrics-source.json', 'publication-holds.json')
# Candidate state: what the context holds once a build has been installed, checked or saved.
CANDIDATES = ('metrics.json', 'queries.json', 'links.json')


def install_export(run_dir, export):
    """Install the export's files into the run's context unchanged, when the context holds no candidate or publication
    state; the same files again are already installed. `use-engine` only records the run: the model copied the files
    by hand (Desktop session, PR 270 at 102baf7b, 2026-12-03). Anything else there is refused, never overwritten."""
    run_dir, export = Path(run_dir), Path(export)
    context = run_dir / 'context'
    missing = [n for n in EXPORTED if not (export / n).is_file()]
    if missing:
        raise FlowError(f'The export is missing {", ".join(missing)}: run metrics step again.')
    if all((context / n).is_file() and (context / n).read_bytes() == (export / n).read_bytes() for n in EXPORTED):
        return list(EXPORTED)
    held = [n for n in CANDIDATES if (context / n).is_file()]
    checks = context / 'candidate-checks.json'
    if checks.is_file() and json.loads(checks.read_text(encoding='utf-8') or '{}'):
        held.append('candidate-checks.json')
    run_state = run_dir / 'run.json'
    if run_state.is_file() and (json.loads(run_state.read_text(encoding='utf-8')) or {}).get('publication'):
        held.append('a save to Atlan Trident')
    if held:
        raise FlowError(f'The context already holds an earlier build ({", ".join(held)}), so this export was not installed '
                        'over it. Carry on from that build (job state), or start the demo again in a new folder to build anew.')
    context.mkdir(parents=True, exist_ok=True, mode=0o700)
    for n in EXPORTED:
        (context / n).write_bytes((export / n).read_bytes())
        (context / n).chmod(0o600)   # as the run's own store writes its files
    return list(EXPORTED)


# ---------- metrics edit: change one metric or saved query in a run, by definition field ----------
# The request is {"name", "changes": [{"path": "<definition field, dotted>", "value"}]}, with each rule in plain words as
# "before" and "after" for the card the result hands over ("note", "added" and "removed" as the card takes them). The old
# definition is kept beside the run. A passing check updates the engine's copies and a failing check restores the old
# rule.

def edit(run_dir, request, folder=None, evals=None, misses=None, fix=None, toolkit=None):
    """`metrics edit`: prints one JSON object, the edit card or blocked with the reason (exit 2). In a job with an open
    card, a finished change leads back to it (demo-off-script turn 11: a string `next` ended the turn on the model's
    own summary). With `fix` (and `evals`), the request is fix n of <evals>/fixes.json, read here: the model built each
    fix's request file by hand from fixes.json (validation of PR 270 at 89466741, 2026-12-04)."""
    if fix is not None:
        code, result = _edit_fix(run_dir, folder, evals, fix)
    else:
        try:
            asked = json.loads(Path(request).read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError) as exc:
            code, result = _blocked(exc, folder, evals)
        else:
            code, result = _edit_one(run_dir, asked, folder, evals, misses)
    print(json.dumps({**result, **({'toolkit': toolkit} if toolkit else {})}))
    return code


def fix_requests(ev, n):
    """Fix n of <ev>/fixes.json as `metrics edit` requests, one per metric it changes, with the misses it is for:
    [(request, misses)]."""
    try:
        fixes = json.loads((Path(ev) / 'fixes.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ProjectError(f'No fixes to apply in {Path(ev) / "fixes.json"}: write them with ACC fixes first.') from exc
    fixes = fixes if isinstance(fixes, list) else []
    if not 1 <= int(n) <= len(fixes) or not isinstance(fixes[int(n) - 1], dict):
        raise ProjectError(f'No fix {n} in {Path(ev) / "fixes.json"}: it holds {len(fixes)}.')
    f = fixes[int(n) - 1]
    each = [m for m in (f.get('metrics') or [f]) if isinstance(m, dict) and m.get('metric')]
    if not each or not all(m.get('changes') for m in each):
        raise ProjectError(f'Fix {n} changes no metric here (kind {f.get("kind")}): it is not applied with metrics edit.')
    return [({'name': m['metric'], 'changes': m['changes'], 'before': m.get('rule_now') or f.get('rule_now') or '',
              'after': m.get('rule_proposed') or f.get('rule_proposed') or ''}, [str(x) for x in f.get('misses') or []])
            for m in each]


def _edit_fix(run_dir, folder, evals, n):
    """Fix n applied, each metric it names in turn; stops at the first that is not kept. The last result, with
    `applied` naming each metric's status when there were several."""
    if not evals:
        return 2, {'status': 'blocked', 'message': '--fix needs --evals, the eval folder whose fixes.json holds it.'}
    try:
        asks = fix_requests(evals, n)
        run_dir = run_dir or load_job_or_none(folder).get('run_dir')
        if not run_dir:
            raise ProjectError('No run to edit: pass --run-dir.')
    except (ProjectError, ValueError) as exc:
        return _blocked(exc, folder, evals, n)
    done = []
    for asked, misses in asks:
        code, result = _edit_one(run_dir, asked, folder, evals, ','.join(misses), n)
        done.append({'name': asked['name'], 'status': result.get('status')})
        if code or result.get('status') not in ('ok', 'no_change'):
            break
    if len(asks) > 1:
        result['applied'] = done
    return code, result


def _blocked(exc, folder, evals, n=None):
    blocked = {"status": "blocked", "message": str(exc)}
    if evals:   # a fix of a check: the way on, never the same edit again (Codex final round 4, PR 270 at 66e6706a)
        blocked['next'] = refused_fix(folder, Path(evals), n)
    return 2, blocked


def _edit_one(run_dir, asked, folder=None, evals=None, misses=None, n=None):
    """One request run: (exit code, result)."""
    try:
        run = Project(layout.follow(run_dir))
        if evals:   # a fix of a check: the card shows the missed question, not the rule words the model wrote
            asked = {**asked, **missed_words(Path(evals), [m.strip() for m in str(misses or '').split(',') if m.strip()])}
        result = edit_metric(run, asked)
        if result.get('status') == 'no_change':
            result['next'] = ({'kind': 'skill', 'run': 'accuracy-check', 'say': (
                'this fix is already in place: apply the next picked fix, as job state names it with its command; with '
                'none left, test the same questions again')} if evals else
                back_to_open(load_job_or_none(folder), 'Nothing changed: question get the open card again.') or
                'Nothing changed: say so in one line.')
            return 0, result
        if evals and result.get('status') == 'ok' and (not result.get('computed', True)
                                                           or len(set(map(str, result.get('checked') or [0, 1]))) == 1):
            # A declared reasoning point: the change moved no number the check can see, so it may not touch the miss.
            fixes = fixes_card(folder)
            result['next'] = {'kind': 'judgement', 'say': (
                'Check the change addresses the miss: compare the miss\'s trusted SQL with the metric\'s new definition. '
                'Say so in one line, or go back to the fixes card' + (f' (question get {fixes} --options '
                f'{Path(evals) / "fixes-ask.json"})' if fixes else '') + '.'),
                # Then the way on (validation of PR 270 at bfa8f098: the judgement named none).
                'then': {'kind': 'skill', 'run': 'accuracy-check',
                         'say': 'apply the next picked fix, in order, as job state names it with its command; with '
                                'none left, test the same questions again'}}
            return 0, result
        if result.get('status') == 'ok' and folder is not None:
            try:
                job = load_job(folder)
            except FlowError:
                job = {}
            back = back_to_open(job, DONE + ' Then finish what the move that led here says, and question get '
                                f"{job.get('expect')} as it says.")
            result['next'] = back or result['next']
        return 0, result
    except (ProjectError, ValueError, OSError) as exc:
        return _blocked(exc, folder, evals, n)


def load_job_or_none(folder):
    try:
        return load_job(folder) if folder is not None else {}
    except FlowError:
        return {}


def refused_fix(folder, ev, n=None):
    """Where a fix's refused edit leads: the same request fails the same way, so revise the fix, go on with the next
    picked one, or, with none left, back to the fixes card."""
    fixes = fixes_card(folder)
    card = (f'question get {fixes} --options {ev / "fixes-ask.json"}' if fixes else
            f'ask {ev / "fixes-ask.json"} again as one multiple-choice question')
    return {'kind': 'skill', 'run': 'accuracy-check', 'say': (
        'The old rule stays, and this same edit is refused again as it is. Revise this fix: correct its changes as the '
        'message says, write the fixes again with ACC fixes, then '
        + (f'metrics edit --evals {ev} --fix {n} again' if n else 'metrics edit with the corrected changes')
        + '. Or apply the next picked fix with metrics edit --evals <the eval folder> --fix <its number>, in order; with '
        f'none left, the fixes card again: {card}.')}


# A change to these fields moves no computed value: words, examples and the engine's own notes.
UNCOMPUTED = ('description', 'display_name', 'examples', 'extensions')


def missed_words(ev, misses):
    """The edit card's before and after for a fix of a check: each missed question with its known answer and the
    agent's last answer, and the after "on the next test". A fix's card showed the metric's total before and after,
    unchanged, for a miss the total never showed (audit #6, 2026-12-03)."""
    spec = json.loads((ev / 'work' / 'spec.json').read_text(encoding='utf-8')) if (ev / 'work' / 'spec.json').is_file() else {}
    number = {str(r.get('id')): (n, r.get('question') or '') for n, r in enumerate(spec.get('records') or [], 1)}
    runs = sorted((d for d in (ev / 'hillclimb').glob('*') if d.name != 'raw' and (d / 'answers').is_dir()),
                  key=lambda d: d.stat().st_mtime)
    lines = []
    for case in misses:
        n, question = number.get(case, (case, ''))
        gold = ev / 'eval' / 'gold' / f'{case}.json'
        rows = (json.loads(gold.read_text(encoding='utf-8')) or {}).get('rows') if gold.is_file() else None
        known = ', '.join(_cell(x) for x in rows[0]) if rows and isinstance(rows[0], list) else 'not recorded'
        said = runs[-1] / 'answers' / f'{case}_rep0.json' if runs else None
        got = str((json.loads(said.read_text(encoding='utf-8')) or {}).get('answer') or '').strip() if said and said.is_file() else ''
        said = clipped(got) or 'nothing'
        lines.append(f'Question {n}' + (f', "{question}"' if question else '') + f': known answer {known}; your agent '
                     f'answered {said}' + ('' if said.endswith('…') else '.'))
    return {'before': ' '.join(lines), 'after': 'On the next test.'} if lines else {}


def clipped(text, limit=160):
    """An answer cut to `limit` characters at a word, with an ellipsis: cut mid-word it read "including venue facili."
    (Codex improve loop at aa79bcd8, turn 10)."""
    text = ' '.join(str(text).split()).rstrip('.')
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(' ', 1)[0] if ' ' in text[:limit + 1] else text[:limit]
    return cut.rstrip(' ,;:.') + '…'


def _cell(value):
    """One value as a person reads it, as the check's report reads it: a share to three figures, separators."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 'none' if value is None else str(value)
    if float(value).is_integer():
        return f'{int(value):,}'
    return f'{value:.3g}' if abs(value) < 1 else f'{value:,.2f}'.rstrip('0').rstrip('.')


def check_fixes(run_dir, fixes, card):
    """Each metric the check's fixes change, checked as `metrics edit` checks it, before the fixes card offers them: a
    fix whose new rule fails its test is refused here, naming why. Offered and picked, it was refused at the edit, and the
    model sent the same edit again (Codex final round 4, PR 270 at 66e6706a, 2026-12-03: an example's group_by named a
    dimension the metric does not declare). `ACC fixes` makes the same check when it writes them, so this one is the
    backstop for fixes written by hand."""
    try:
        listed = json.loads(Path(fixes).read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return   # no fixes file beside the card: `metrics edit` still checks each change before it keeps it
    problem = mine.fix_problem(listed if isinstance(listed, list) else [], *_context(Project(layout.follow(run_dir))))
    if problem:
        n, reason = problem
        raise FlowError(reason, {'kind': 'skill', 'run': 'accuracy-check', 'say': f'correct fix {n}\'s changes as the '
                                 f'reason says, write the fixes again with ACC fixes, then question get {card} with its '
                                 'output on stdin'})


def _context(run):
    """The run's metrics and saved queries, as `metrics edit` selects from them."""
    return tuple(run.read(run.context / file) if (run.context / file).is_file() else []
                 for file in ('metrics.json', 'queries.json'))


def fixes_card(folder):
    """The job's card that asks which fixes to apply, or None."""
    try:
        job = load_job(folder) if folder is not None else None
    except FlowError:
        return None
    return next((qid for qid, q in ((job or {}).get('_flow') or {}).get('questions', {}).items()
                 if isinstance(q, dict) and 'ACC fixes' in str(q.get('composed_from') or '')), None)


def _select(run, name):
    names = []
    for kind, file in (('metric', 'metrics.json'), ('sql_query', 'queries.json')):
        path = run.context / file
        bodies = run.read(path) if path.is_file() else []
        for body in bodies:
            if name and (name in (body.get('name'), body.get('display_name')) or
                         kind == 'sql_query' and name == 'sql_query:' + body['name']):
                return kind, path, bodies, body
            names.append(body.get('name', ''))
    raise ProjectError('Select a metric or saved query in this run by name: ' + ', '.join(names) + '.')


def edit_metric(run, request):
    """Change one metric or query by definition field, as a proposal's changes name them. The
    old definition is kept beside the run and the new one must pass its check, or nothing changes."""
    name, changes = request.get('name', ''), [{**c, 'path': _field(c.get('path'))} for c in request.get('changes') or []
                                              if isinstance(c, dict)]
    kind, path, bodies, body = _select(run, name)
    metric = kind == 'metric'
    waiting = run.root / (PENDING if metric else 'edit-pending-query-%s.json' % digest(body['name']))
    if 'result' in request and not changes:
        return _finish_on_warehouse(run, kind, path, bodies, body, waiting, request['result'])
    if not changes:
        raise ProjectError('Name at least one change: {"path": "<definition field, dotted>", "value": ...}.')
    if not metric and waiting.exists():
        raise ProjectError("Send the saved query's pending warehouse result before editing it again.")
    old = body['definition']
    was = _checked(run, kind, body)
    checks = run.context / 'candidate-checks.json'
    prior = (run.read(checks) if not metric and checks.exists() else {}).get('sql_query:' + body['name'])
    old_text = {k: body.get(k) for k in ('description', 'display_name') if metric or k in body}
    version = int((old.get('version') if metric else
                   ((old.get('extensions') or {}).get('atlan_analytics') or {}).get('edit_version')) or 1)
    body['definition'] = copy.deepcopy(old)
    _apply_changes(body, changes, kind, version)
    if _unversioned(body['definition']) == _unversioned(old) and all(body.get(k) == v for k, v in old_text.items()):
        # The same change again keeps its version: a repeat made a new version and showed "Definition changed" for a
        # definition that had not (validation of PR 270 at 4abe142f, 2026-12-04, steps 40-44).
        return {'status': 'no_change', 'name': body['name'], 'version': version,
                'message': f'{body["name"]} already has this definition: nothing changed, and no new version.'}
    # Old versions live beside the run, never in it: an agent answering from the run must not
    # find the old rule there.
    kept = _version_file(run, kind, body['name'], version)
    _keep(kept, {**old_text, 'definition': old})
    run.write(path, bodies)
    try:
        checked = (run.check_metric if metric else run.check_query)({'name': body['name']})
    except ValueError as error:
        _restore_rule(body, old, old_text)
        run.write(path, bodies)
        if not metric:
            _restore_query_check(run, body['name'], prior)
        raise ProjectError(f'The new rule failed its test, so the old rule stays: {error}')
    if isinstance(checked, dict) and checked.get('status') == 'run_on_warehouse':
        # A warehouse check only names its statement: the change waits for its rows before it counts or shows a card.
        run.write(waiting, {'name': body['name'], 'was': was, 'kept': str(kept), 'old_text': old_text,
                            'version': version, 'changes': changes, **({} if metric else {'prior_check': prior}),
                            'words': {k: request[k] for k in CARD_WORDS if request.get(k)}})
        again = "this metric's name again" if metric else '"name": ' + json.dumps('sql_query:' + body['name'])
        return {'status': 'run_on_warehouse', 'name': body['name'], 'version': version + 1, 'sql': checked.get('sql'),
                'next': f'Run `sql` with the warehouse\'s read-only tool, then send {again} with "result": '
                        'the rows it returned, or {"error": "<the tool\'s message>"}. The new rule counts, and its card '
                        'shows, only once it has run; a failure puts the old rule back.'}
    _mirror_edit(run, kind, body, changes, kept, version)
    computed = any(c['path'].split('.')[0] not in UNCOMPUTED for c in changes)
    return {**_edit_card(run, kind, body, request, old_text, was, computed), 'status': 'ok', 'name': body['name'],
            'version': version + 1, 'previous': str(kept), 'changed': [c['path'] for c in changes], 'next': DONE,
            'computed': computed, 'checked': [was, _checked(run, kind, body)]}


def fix_in_place(run_dir, name, changes):
    """Whether a metric or saved query of the run already holds a fix's changes: applied again it would change nothing.
    A fix picked again after it was applied wrote no new version, and job state named it forever (validation of PR 270
    at 89466741, 2026-12-04)."""
    context = Path(run_dir or '') / 'context'
    for kind, file in (('metric', 'metrics.json'), ('sql_query', 'queries.json')):
        try:
            bodies = json.loads((context / file).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        body = next((b for b in bodies if isinstance(b, dict) and name in (b.get('name'), b.get('display_name'))), None)
        if body is None or not changes:
            continue
        after = copy.deepcopy(body)
        try:
            _apply_changes(after, [{**c, 'path': _field(c.get('path'))} for c in changes if isinstance(c, dict)], kind, 0)
        except (ProjectError, AttributeError, TypeError):
            return False
        return _unversioned(after.get('definition')) == _unversioned(body.get('definition')) and all(
            after.get(k) == body.get(k) for k in ('description', 'display_name'))
    return False


def _unversioned(definition):
    """A definition without the version an edit bumps, to compare two by what they say."""
    out = copy.deepcopy(definition or {})
    out.pop('version', None)
    ((out.get('extensions') or {}).get('atlan_analytics') or {}).pop('edit_version', None)
    return out


# What a finished change tells the session: a reply named the old version's file (2026-11-27).
DONE = ('Show `show_first`: it is the change. Then, in a line or two, anything the person must decide about it. The '
        'old version is kept on this machine for history: never its file or path.')
# A rule change on a warehouse, waiting for its statement's rows; and the card's own words a request may carry.
PENDING = 'edit-pending.json'
CARD_WORDS = ('before', 'after', 'note', 'added', 'removed')


def _finish_on_warehouse(run, kind, path, bodies, body, waiting, result):
    """Record the rows the new rule's statement returned on the warehouse: the change then counts and its card shows, or
    the statement failed and the old rule comes back. A change saved before it ran showed its old number on both sides
    of its card (2026-11-26)."""
    pending = run.read(waiting) if waiting.exists() else {}
    if pending.get('name') != body['name']:
        raise ProjectError('No rule change is waiting for its warehouse result: send the change first.')
    kept = _version_file(run, kind, body['name'], int(pending['version']))
    checked = (run.check_metric if kind == 'metric' else run.check_query)({'name': body['name'], 'result': result})
    if not (isinstance(checked, dict) and checked.get('passed')):
        record = run.read(run.context / 'candidate-checks.json').get(kind + ':' + body['name']) or {}
        _restore_rule(body, run.read(kept)['definition'], pending.get('old_text') or {})
        run.write(path, bodies)
        if kind == 'sql_query':
            _restore_query_check(run, body['name'], pending.get('prior_check'))
        waiting.unlink()
        why = '; '.join(str(e) for e in record.get('errors') or []) or 'it did not pass'
        raise ProjectError(f'The new rule failed its test on the warehouse, so the old rule stays: {why}')
    _mirror_edit(run, kind, body, pending['changes'], kept, pending['version'])
    waiting.unlink()
    return {**_edit_card(run, kind, body, pending.get('words') or {}, pending.get('old_text') or {}, pending.get('was')),
            'status': 'ok', 'name': body['name'], 'version': pending['version'] + 1, 'previous': str(kept),
            'changed': [c['path'] for c in pending['changes']], 'next': DONE}


def _field(path):
    """A field named from the metric ("definition.formula") or from its definition ("formula"): the definition's own.
    Named from the metric, an edit nested a second definition inside the first (dry run F, 2026-11-25)."""
    path = str(path or '')
    return path[len('definition.'):] if path.startswith('definition.') else path


def _checked(run, kind, body):
    """The checked number for the current definition. Recheck locally when an older check kept no value."""
    path = run.context / 'candidate-checks.json'
    name = body['name']
    for attempt in (0, 1):
        check = (run.read(path) if path.exists() else {}).get(kind + ':' + name) or {}
        if check.get('definition_hash') != digest(body.get('definition') or {}) or kind == 'sql_query' and check.get('errors'):
            check = {}
        rows = (check.get('composition') or {}).get('rows') or []
        if kind == 'sql_query':
            if 'checked_value' in check:
                return check['checked_value']
            value = query_value(rows)
        else:
            value = next((v for v in (rows[0] if rows and isinstance(rows[0], list) else [])
                          if isinstance(v, (int, float)) and not isinstance(v, bool)), None)
        if value is not None or attempt:
            return value
        try:
            (run.check_metric if kind == 'metric' else run.check_query)({'name': name})
        except ValueError:
            return None


def _edit_card(run, kind, body, request, old_text, was, computed=True):
    """The card that shows the change, with the edit's own result: one number before and after, and each rule in the
    plain words the request gives (else the metric's description, when the change rewrote it)."""
    import side_view
    now = _checked(run, kind, body)
    if was is None or now is None:
        return {}
    label = body.get('display_name') or body['name']
    words = {k: request[k].strip() for k in ('before', 'after') if isinstance(request.get(k), str) and request[k].strip()}
    if not words and old_text.get('description') != body.get('description'):
        words = {'before': old_text.get('description') or '', 'after': body.get('description') or ''}
    extra = {k: request[k] for k in ('note', 'added', 'removed') if request.get(k)}
    # The value arrow only where a computed field changed: a description's change showed "X → X" (audit #6).
    data = {'metric': label, 'values': [[label, was, now] if computed else [label, '', '']],
            **{k: v for k, v in words.items() if v}, **extra}
    return side_view.lifted(side_view.handed(side_view.show_card(run.root, 'edit', data)))

# Where the engine keeps its own copy of a definition field (its card names a few differently).
CARD_FIELD = {'source.sql': 'sql', 'source.entity': 'entity', 'source.alias': 'alias'}

def _version_file(run, kind, name, version):
    # Query names can include dots and underscores. Keep them distinct in revision history.
    if kind == 'metric':
        slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    else:
        slug = re.sub(r'[^a-z0-9_.-]', '-', name)
    folder = 'metric-versions' if kind == 'metric' else 'query-versions'
    return ordinary(run.root.parent / folder / run.root.name / f'{slug}-v{version}.json')

def _keep(path, value):
    # Beside the run under .atlan-analytics/, outside the run's guarded store on purpose.
    path = ordinary(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1), encoding='utf-8')

def _apply_card(card, changes):
    """Carry definition-field changes onto an engine card, which names a few fields differently."""
    if not isinstance(card, dict):
        return
    for change in changes:
        path = change['path'].removeprefix('extensions.metrics_agent.card.')
        field = CARD_FIELD.get(path, path)
        if '.' not in field and field in card:
            card[field] = change['value']


def _restore_query_check(run, name, prior):
    import progress
    path = run.context / 'candidate-checks.json'
    if path.is_file():
        checks = run.read(path)
        key = 'sql_query:' + name
        if prior is None:
            checks.pop(key, None)
        else:
            checks[key] = prior
        run.write(path, checks)
        progress.update_checks(run)


def _restore_rule(body, definition, old_text):
    body['definition'] = definition
    for key in ('description', 'display_name'):
        body.pop(key, None)
    body.update(old_text)


def _apply_query_fields(query, changes):
    """The fields on a verified query that its exported saved query shares."""
    if isinstance(query, dict):
        for change in changes:
            if change['path'] in ('sql', 'question', 'description'):
                query[change['path']] = change['value']


def _apply_changes(body, changes, kind, version):
    """Apply the same definition edits to the checked candidate and its engine export."""
    definition = body.setdefault('definition', {})
    for change in changes:
        keys = change['path'].split('.')
        if not all(keys) or keys[0] in ('version', 'spec_version'):
            raise ProjectError('A change names a definition field, description or display_name, never version or spec_version.')
        node = body if keys in (['description'], ['display_name']) else definition
        for key in keys[:-1]:
            node = node.setdefault(key, {})
            if not isinstance(node, dict):
                raise ProjectError('A dotted change must name a field inside a definition object.')
        node[keys[-1]] = change.get('value')
    if kind == 'metric':
        definition['version'] = version + 1
        _apply_card(((definition.get('extensions') or {}).get('metrics_agent') or {}).get('card'), changes)
    else:
        # Saved queries allow local edit revisions in extensions, not at the top of the typed definition.
        extensions = definition.setdefault('extensions', {})
        if not isinstance(extensions, dict) or not isinstance(extensions.setdefault('atlan_analytics', {}), dict):
            raise ProjectError('The saved query extensions must be objects.')
        extensions['atlan_analytics']['edit_version'] = version + 1
        engine = extensions.get('metrics_agent')
        _apply_query_fields(engine.get('evidence') if isinstance(engine, dict) else None, changes)


def _mirror_edit(run, kind, body, changes, kept, version):
    """Carry checked changes to the matching engine export and its metric card or verified query."""
    metric = kind == 'metric'
    before = {}
    export = run.root / 'engine-export' / ('metrics.json' if metric else 'queries.json')
    if export.is_file():
        bodies = run.read(export)
        for item in bodies:
            if item.get('name') == body['name']:
                before['export'] = copy.deepcopy(item)
                _apply_changes(item, changes, kind, version)
        if metric or 'export' in before:
            run.write(export, bodies)
    cards = run.root / 'engine' / 'metric_cards.json'
    if metric and cards.is_file():
        doc = run.read(cards)
        for card in doc.get('metrics') or []:
            if body['name'] in (card.get('name'), card.get('display_name')):
                before['card'] = copy.deepcopy(card)
                _apply_card(card, changes)
        run.write(cards, doc)
    elif not metric:
        _mirror_queries(run, body, changes, before)
    if before:
        _keep(kept.with_name(kept.stem + '-engine.json'), before)


def _mirror_queries(run, body, changes, before):
    from run_facts import RunFacts
    engine = RunFacts(run.root).engine
    if not engine.is_relative_to(run.root):
        return
    ext = (body['definition'].get('extensions') or {}).get('metrics_agent') or {}
    evidence = ext.get('evidence') if isinstance(ext, dict) else None
    query_id = (ext.get('vq_id') if isinstance(ext, dict) else None) or (evidence.get('vq_id') if isinstance(evidence, dict) else None)
    field, match = ('vq_id', query_id) if query_id else ('name', body['name'])
    for file in ('verified_queries.json', 'verified_queries.bi.json', 'verified_queries.history.json'):
        path = engine / file
        if path.is_file():
            layer = run.read(path)
            for query in layer.get('objects') or []:
                if query.get(field) == match:
                    before[file] = copy.deepcopy(query)
                    _apply_query_fields(query, changes)
                    run.write(path, layer)
                    break
