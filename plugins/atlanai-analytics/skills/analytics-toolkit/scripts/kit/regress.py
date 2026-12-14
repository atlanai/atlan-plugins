"""Did the applied changes break anything that worked? The agent's other scenarios, answered again and compared with
their previous run question by question: a question right before and wrong now is a regression, the same failure as
before is not. Delegated to accuracy-check with the released context, as `check` is."""
import hashlib
import json
import re
import time
from pathlib import Path
from kit.flow import FlowError
from kit.job import BUILD, skill_command, jobs_dir, reply, run, save_job, load_job, guard
from kit.agent import fixture, find_or_create, listing, sample_config
from kit.account import request
from kit.improvement import issues, facts, term


def regress_state(job):
    return job.get('improve', {}).get('regress')


def changed(job):
    """The changes made: staged here or published, and not undone."""
    return [r for r in issues(job) if (r.get('released_version') or r.get('staged')) and not r.get('undone')]


def scenario_set(job):
    """The agent's scenarios other than the issues' own: the demo's stored set, read from the sample."""
    # The issues' scenarios come from Atlan with their own ids, so a set question is theirs when it asks the same thing.
    said = lambda q: ' '.join(str(q).lower().split())
    own = {r['scenario']['id'] for r in issues(job)} | {said(r['scenario'].get('question')) for r in issues(job)}
    path = Path(job['samples']) / job['improve_sample'] / 'evals' / 'demo-check.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r for r in rows if r['id'] not in own and said(r['question']) not in own]


def meta(head):
    """An artifact's own properties: Atlan nests them under `metadata`."""
    return (head or {}).get('metadata') or head or {}


def slug_of(job):
    return sample_config(job).get('agent_slug') or 'demo-agent'


def experiment(job, key, shown, results, baseline=None, config=None):
    """One run of the scenario set as an Atlan experiment on the agent, its results keyed by dataset record so two runs
    compare question by question; completed once every result is in. Safe to run again: it adds only what's missing."""
    state = job['improve']; ws = state['workspace_id']; slug = slug_of(job)
    body = {'name': f'{slug}-{key}', 'workspace_id': ws, 'display_name': f"{state.get('agent_name') or slug} · {shown}",
            'dataset_id': state['dataset_id'], 'subject_kind': 'agent', 'subject_id': state['agent_id'],
            'experiment_status': 'running', 'config': {'runner': 'atlan-analytics improve', **(config or {})},
            **({'baseline_experiment_id': baseline} if baseline else {})}
    exp = find_or_create('registry:/artifacts/experiment', body, ws)
    # A listing carries the envelope only: the status, a result's case and its scores are in each artifact's metadata.
    status = meta(request('get', 'registry:/artifacts/experiment/' + exp['id'])).get('experiment_status')
    have = {x.get('name') for x in listing('registry:/artifacts/experiment_result', **{'filter[experiment_id][eq]': exp['id']})}
    records = state.setdefault('regress_records', {})
    if any(r['id'] not in records for r in results):
        # An agent this job found, not set up, has its records in Atlan only: Atlan refuses a result without one (live,
        # 2026-12-09, a demo agent set up in another folder: 400 "dataset_record_id is required").
        named = {x.get('name'): x['id'] for x in listing('registry:/artifacts/dataset_record', **{'filter[workspace_id][eq]': ws})}
        records.update({r['id']: named[f"{slug}-{r['id']}"] for r in results if f"{slug}-{r['id']}" in named})
        missing = [r['id'] for r in results if r['id'] not in records]
        if missing:
            raise FlowError('The agent\'s scenario set in Atlan has no record for ' + ', '.join(missing)
                            + '. Run improvement check, which sets it up.', {'kind': 'command', 'run': 'improvement check'})
    for r in results:
        if f"{slug}-{key}-{r['id']}" in have:
            continue
        request('post', 'registry:/artifacts/experiment_result', {
            'name': f"{slug}-{key}-{r['id']}", 'workspace_id': ws, 'experiment_id': exp['id'], 'case_id': r['id'],
            'dataset_record_id': records[r['id']],
            'input': {'question': r['question']},
            'output': {'answer': r.get('answer'), 'sql': r.get('sql')},
            'scores': {'result_match': 1.0 if r['pass'] else 0.0}})
    if status != 'completed':
        right = sum(1 for r in results if r['pass'])
        request('patch', 'registry:/artifacts/experiment/' + exp['id'], {
            'experiment_status': 'completed',
            'summary': {'cases': len(results), 'accuracy': right / len(results) if results else 0, 'right': right}})
    return exp['id']


def publish_baseline(folder, job):
    """Setup's part: the agent's other scenarios as dataset records (their trusted SQL stays local, so no agent can
    read the answer key) and their run before any change, recorded once on the unchanged metrics, as the baseline."""
    state = job['improve']; ws = state['workspace_id']; slug = slug_of(job)
    records = state.setdefault('regress_records', {})
    for r in scenario_set(job):
        if r['id'] not in records:
            rec = find_or_create('registry:/artifacts/dataset_record', {
                'name': f"{slug}-{r['id']}", 'workspace_id': ws, 'dataset_id': state['dataset_id'],
                'input': {'question': r['question']},
                'expected': {'gold_sql_sha256': hashlib.sha256(r['sql'].strip().encode()).hexdigest(),
                             'note': 'trusted SQL kept locally so the agent cannot retrieve it'},
                'source_kind': 'manual'}, ws)
            records[r['id']] = rec['id']
            save_job(folder, job)
    recorded = fixture(job, 'baseline-run.json')
    state['baseline_experiment_id'] = experiment(
        job, 'baseline', 'before your changes', recorded['results'],
        config={'recorded': recorded.get('recorded_at'), 'model': recorded.get('model'), 'note': recorded.get('note')})
    save_job(folder, job)


def previous_run(job):
    """The baseline as Atlan holds it, per scenario: True right, False wrong, read from its experiment's results."""
    state = job['improve']
    found = [x for x in listing('registry:/artifacts/experiment', **{'filter[workspace_id][eq]': state['workspace_id']})
             if x.get('name') == f'{slug_of(job)}-baseline'
             and meta(request('get', 'registry:/artifacts/experiment/' + x['id'])).get('experiment_status') == 'completed']
    if not found:
        raise FlowError('The agent has no baseline run in Atlan. Run improvement check, which sets it up.',
                        {'kind': 'command', 'run': 'improvement check'})
    state['baseline_experiment_id'] = found[0]['id']
    results = [meta(request('get', 'registry:/artifacts/experiment_result/' + x['id']))
               for x in listing('registry:/artifacts/experiment_result', **{'filter[experiment_id][eq]': found[0]['id']})]
    return {x['case_id']: (x.get('scores') or {}).get('result_match') == 1 for x in results if x.get('case_id')}


def start(folder, job):
    if not job.get('fixes_tested'):
        raise FlowError('Prove the changes first.')
    from kit.check import local_context, dump
    state = job['improve']
    if not changed(job):
        # Nothing changed in Atlan, so nothing can have broken.
        state['regress'] = {'scenarios': [], 'previous': {}, 'results': {}, 'attempt': 0}
        regress_facts(job); save_job(folder, job)
        return reply(folder, job, {})
    rows, before = scenario_set(job), previous_run(job)
    missing = [r['id'] for r in rows if r['id'] not in before]
    if missing:
        raise FlowError('The previous run has no result for ' + ', '.join(missing) + '. Record it before comparing.')
    local_context(folder, job)
    path = jobs_dir(folder) / 'evals/sets/regression.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps({**r, 'generated': False}) + '\n' for r in rows))
    loaded = skill_command('accuracy-check', 'check', 'load', '--project', folder, '--run', job['improve_run_dir'], '--file', path)
    if loaded.get('questions') != len(rows) or loaded.get('dropped'):
        raise FlowError('Every scenario needs its trusted answer. Restore the missing answer before checking.')
    ev = loaded['evals']
    dump(Path(ev) / 'work/confirmed.json', {'source': 'regression check after applied demo fixes'})
    state['regress'] = {'evals': ev, 'scenarios': [r['id'] for r in rows], 'questions': {r['id']: r['question'] for r in rows},
                        'previous': {r['id']: before[r['id']] for r in rows}, 'results': {}, 'attempt': 0}
    save_job(folder, job)
    n = len(rows)
    return reply(folder, job, {'show_first': f'Checking your agent\'s other {n} questions against its baseline…',
                               'execution': loaded.get('execution'), 'run': job['improve_run_dir'], 'evals': ev},
                 {'kind': 'skill', 'run': 'accuracy-check',
                  'say': collect_say(job, ev, 'EVAL todo --dir "{ev}" --variant baseline --reps 1', 'toolkit regress collect')})


def outcome(before, after):
    return {(True, True): 'held', (False, False): 'still wrong', (False, True): 'also fixed', (True, False): 'broke'}[(before, after)]


def collect(folder, job, scored=None):
    """Grade this run against the previous one. A question that broke is answered once more before it counts: one
    wrong answer can be noise. `scored` is the results file's rows, for a caller that holds them."""
    state = regress_state(job)
    ev = Path(state['evals'])
    if scored is None:
        run([BUILD / 'analytics_eval.py', 'summary', '--dir', ev, '--variant', 'baseline'])   # result files: isolation unverifiable (#344)
        scored = scored_rows(ev)
    wanted = state.get('retry') or state['scenarios']
    for sid in wanted:
        found = [r for r in scored if r.get('prompt_id') == sid]
        if not found:
            raise FlowError(f'{sid} has no scored answer.')
        last = found[-1]
        state['results'][sid] = {'pass': last.get('grade', {}).get('pass') == 1, 'answer': last.get('answer'),
                                 'sql': last.get('sql'), 'tool_calls': last.get('tool_calls')}
    broke = [s for s in state['scenarios'] if outcome(state['previous'][s], state['results'][s]['pass']) == 'broke']
    if broke and state['attempt'] == 0:
        state['attempt'] = 1
        state['retry'] = broke
        save_job(folder, job)
        return reply(folder, job, {'retry': broke},
                     {'kind': 'skill', 'run': 'accuracy-check',
                      'say': collect_say(job, ev, f'Answer again once: EVAL todo --dir "{{ev}}" --variant {RETRY} --reps 1 --questions {",".join(broke)}',
                                         'toolkit regress collect')})
    state.pop('retry', None)
    regress_facts(job); save_job(folder, job)
    move = explain_move(job)
    if move:
        return reply(folder, job, {}, move)
    publish_today(folder, job)
    return reply(folder, job, {'lead': moved(job)})


RETRY = 'retry'   # a question answered once more: collect scores only a variant's first answer since #344 (codex-18, 2026-12-14)


def scored_rows(ev):
    """Every scored answer of this check, first answers then the ones asked again, so a question's last row is its latest."""
    paths = list(Path(ev).glob('**/baseline/results.jsonl'))
    if len(paths) != 1:
        raise FlowError('No unambiguous scored results for this check.')
    again = Path(paths[0]).parent.parent / RETRY / 'results.jsonl'
    return [json.loads(line) for p in (paths[0], again) if p.is_file() for line in p.read_text().splitlines() if line.strip()]


def collect_say(job, ev, todo, then):
    """How the accuracy check runs for this stage, every command whole: a model left to fill in `EVAL collect` ran it
    without --run and --via (live, 2026-12-09). Answering agents run in the foreground: since #344 an answer reaches
    collect only as the object the model saves, and background agents left the turn waiting on finish notices that a
    person moving on never let arrive (2026-12-13)."""
    run = job['improve_run_dir']
    variant = RETRY if f'--variant {RETRY}' in todo else 'baseline'
    return (f'Confirmed caller-owned check. Answer from the released snapshot in {run}/context on this machine; do not '
            f'search Atlan Trident. {todo.format(ev=ev)}, then a fresh answering agent per question, all started in one message in the '
            f'foreground (never run_in_background), so each returns its final JSON object as its result in this turn; save '
            f'only that object to the answer_file todo prints for it, then EVAL collect --dir "{ev}" --run "{run}" --via '
            f'local --agent {variant}:<case> for each (follow any judge step it asks for), then EVAL summary --dir "{ev}" --variant {variant}. Context pass only. No set '
            f'or score cards, no ACC result. Then run {then} and follow its next: the result comes with the next card. Do not '
            f'read the expected answers into answering agents.')


def explain_move(job):
    """The declared reasoning point: for each question that broke, which change caused it, if any."""
    state = regress_state(job) or {}
    sid = next((s for s in state.get('scenarios', []) if outcome(state['previous'][s], (state['results'].get(s) or {}).get('pass', state['previous'][s])) == 'broke'
                and 'cause' not in state['results'][s]), None)
    if not sid:
        return None
    reason = next(s['reason'] for s in job['_flow']['stages']['improve']['stages'] if s['id'] == 'regress')
    live = ', '.join(f"issue {r['number']} changed {r['metric']}" for r in changed(job))
    return {'kind': 'command', 'run': f'regress explain --scenario {sid} --issue <number or none> --text -',
            'say': reason['ask'] + f' Changes live: {live}. Read this answer and its tool calls: '
                   + json.dumps(state['results'][sid]) + ' Pass one sentence on stdin, writing nothing to the person: '
                   'the result comes with the next card.'}


def explain(folder, job, sid, issue, text):
    state = regress_state(job) or {}
    result = state.get('results', {}).get(sid)
    if not result or outcome(state['previous'][sid], result['pass']) != 'broke':
        raise FlowError('Explain only a question that was right before and is wrong now.')
    if not text or '\n' in text.strip() or len(text.split()) > 20 or not text.strip().endswith('.'):
        raise FlowError('Give one plain sentence of at most 20 words ending in a full stop.',
                        {'kind': 'command', 'run': f'regress explain --scenario {sid} --issue {issue} --text -',
                         'say': 'Shorten it to one sentence of at most 20 words and pass it on stdin. Retry silently.'})
    numbers = {str(r['number']): r for r in changed(job)}
    if issue not in numbers and issue != 'none':
        raise FlowError(f'--issue is the number of a live change ({", ".join(numbers) or "none live"}) or none.')
    result['cause'] = None if issue == 'none' else int(issue)
    result['why'] = text.strip()
    if issue != 'none':
        numbers[issue]['regression'] = {'scenario': sid, 'question': state['questions'][sid], 'why': text.strip()}
    regress_facts(job); save_job(folder, job)
    move = explain_move(job)
    if move:
        return reply(folder, job, {}, move)
    publish_today(folder, job)
    return reply(folder, job, {'lead': moved(job)})


def skip(folder, job):
    """Stop here, picked after the proof: the other questions are not checked, and the closing says so."""
    job['regress_skipped'] = True
    job.setdefault('task_details', {})['regress'] = 'skipped'
    regress_facts(job); save_job(folder, job)
    return reply(folder, job, {})


def publish_today(folder, job):
    """This run, as answered by fresh agents on the released metric versions, as an experiment against the baseline."""
    state = regress_state(job)
    if not state or state.get('experiment_id') or not state.get('scenarios'):
        return
    slug = slug_of(job)
    if not state.get('today'):
        # Named once and kept: a retry after a failed write fills the same run in, never a new after-N each time.
        runs = [x for x in listing('registry:/artifacts/experiment', **{'filter[workspace_id][eq]': job['improve']['workspace_id']})
                if str(x.get('name', '')).startswith(f'{slug}-after-')]
        state['today'] = len(runs) + 1
        save_job(folder, job)
    n = state['today']
    results = [{'id': s, 'question': state['questions'][s], 'pass': state['results'][s]['pass'],
                'answer': state['results'][s].get('answer'), 'sql': state['results'][s].get('sql')} for s in state['scenarios']]
    state['experiment_id'] = experiment(job, f'after-{n}', f'after your changes, run {n}', results,
                                        baseline=job['improve'].get('baseline_experiment_id'))
    save_job(folder, job)


def regress_facts(job):
    state = regress_state(job) or {}
    results = state.get('results', {})
    graded = bool(state) and all(s in results for s in state.get('scenarios', [])) and not state.get('retry')
    explained = all('cause' in results[s] for s in state.get('scenarios', [])
                    if s in results and outcome(state['previous'][s], results[s]['pass']) == 'broke')
    job['regressions_tested'] = graded and explained
    job['regress_settled'] = job['regressions_tested'] or bool(job.get('regress_skipped'))
    facts(job)


def moved(job):
    """The other questions before your changes (the baseline run) and after (the run just made), as the proof's card,
    then each question whose result moved."""
    from kit.check import bars
    state = regress_state(job) or {}
    sids = state.get('scenarios', [])
    if not sids:
        return ''
    before = sum(1 for s in sids if state['previous'][s])
    after = sum(1 for s in sids if state['results'][s]['pass'])
    lines = [bars(before, after, len(sids), f"your agent's other {len(sids)} questions"), '']
    for s in sids:
        r, q = state['results'][s], state['questions'][s]
        kind = outcome(state['previous'][s], r['pass'])
        cause = next((x for x in issues(job) if x['number'] == r.get('cause')), None)
        if kind == 'broke' and cause:
            lines.append(f'Broke after the {term(cause["title"])} change: "{q}" {r.get("why", "")}'.rstrip())
        elif kind == 'broke':
            lines.append(f'Wrong now, not from your changes: "{q}" {r.get("why", "")}'.rstrip())
        elif kind == 'still wrong':
            lines.append(f'Wrong both times: "{q}"')
        elif kind == 'also fixed':
            lines.append(f'Right now, wrong before: "{q}"')
    if not any(outcome(state['previous'][s], state['results'][s]['pass']) == 'broke' for s in sids):
        lines.append('Nothing broke.')
    lines.append('Before is its last recorded run, published when the demo was set up.')
    return '\n'.join(lines)


def execute(folder, verb, scenario=None, issue=None, text=None):
    job = load_job(folder); guard(job, 'regress ' + verb)
    if verb == 'start':
        return start(folder, job)
    if verb == 'skip':
        return skip(folder, job)
    if not regress_state(job):
        raise FlowError('Run regress start first.')
    if verb == 'collect':
        return collect(folder, job)
    return explain(folder, job, scenario, str(issue), text)
