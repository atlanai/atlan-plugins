"""The improve demo's case, using the accuracy check's set, runner and edit path."""
import copy
import json
from pathlib import Path
from kit.flow import FlowError
from kit.job import BUILD, skill_command, jobs_dir, project, reply, run, save_job
from kit.trident import fixture, request, find_or_create, summary as improve_summary


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1))


def local_context(folder, job):
    from kit.source import open_demo, requests
    state = job['improve']
    if job.get('run_dir'):
        return
    opened = open_demo(job['samples'], 'yard', folder)
    root = project(None, 'location', '--workspace', folder)['run_dir']
    project(root, 'survey', opened['working_folder'])
    req = requests(job['samples'], 'yard', root)
    if req.get('prepare'):
        project(root, 'prepare', req['prepare'])
    project(root, 'bind', req['database'], '--schema', req['schema'])
    project(root, 'journey', 'demo')
    records = fixture(job, 'context.json')
    for kind, file in [('metric', 'metrics.json'), ('sql_query', 'queries.json')]:
        dump(Path(root) / 'context' / file, [{k: v for k, v in row.items() if k != 'kind'} for row in records if row['kind'] == kind])
    dump(Path(root) / 'context' / 'published.json', state['artifacts'])
    dump(Path(root) / 'authorization.json', {'workspace_id': state['workspace_id']})
    job.update(run_dir=root, working_folder=opened['working_folder'], dataset='yard')
    save_job(folder, job)


def proposal(job):
    row = next(r for r in fixture(job, 'context.json') if r['name'] == 'Gross Margin')
    example = copy.deepcopy(row['definition']['examples'][1])
    example['question'] = 'Show the offcut left from each contract after paying our crews and suppliers.'
    return {'metric': row['name'], 'kind': 'metric', 'misses': ['demo-08'],
            'rule_now': row['description'],
            'rule_proposed': row['description'] + ' Fixit calls Gross Margin "offcut"; it is not material waste.',
            'changes': [{'path': 'description', 'value': row['description'] + ' Fixit calls Gross Margin "offcut"; it is not material waste.'},
                        {'path': 'examples', 'value': row['definition']['examples'] + [example]}]}


def card_context(job):
    state = job['improve']
    fix = proposal(job)
    before = state.get('before', {})
    return {'agent_link': state.get('agent_link', ''),
            'improve_issue': (state.get('issue') or {}).get('label', '') + (' (preview). The loop runs daily; turn it on in the agent Improve tab.' if (state.get('issue') or {}).get('preview') else '') + (' Scorer publishing was refused; these insights use test-mode judging.' if any(s.get('published') is False for s in state.get('scorers', {}).values()) else ''),
            'improve_diff': 'Gross Margin\nBefore: ' + fix['rule_now'] + '\nAfter: ' + fix['rule_proposed'] +
                            '\nNew example: ' + fix['changes'][1]['value'][-1]['question'],
            'improve_check': 'Check: ' + str(before.get('score_line', 'Not yet measured.'))}


def measured(ev, variant):
    """Use the existing scorer's summary with isolation required; absent evidence is never a pass."""
    return run([BUILD / 'analytics_eval.py', 'summary', '--dir', ev, '--variant', variant, '--require-isolation'])


def apply_fix(folder, job):
    """Reuse ACC's version builder and metrics edit; use the journey's authenticated CLI transport."""
    from kit.metrics import _edit_fix
    state = job['improve']
    if job['picks'].get('demo.improve.fix') != 'apply' or not job.get('improve_before'):
        raise FlowError('Measure the check before the fix, then pick Apply it.')
    path = 'registry:/artifacts/metric/' + state['artifacts']['metric:Gross Margin']
    head = request('get', path)
    fix = proposal(job)
    meta = head.get('metadata', {})
    if head.get('description', meta.get('description')) != fix['rule_proposed']:
        version = skill_command('accuracy-check', 'accuracy', 'version', '--evals', state['evals'],
                                '--run', job['run_dir'], '--metric', fix['metric'],
                                '--head-version', str(head['version_ordinal']))
        if version.get('status') != 'ok':
            raise FlowError('The metric version could not be prepared. ' + version.get('reason', 'Read the current head.'))
        request('post', path + '/versions', version['metadata'], if_match=head['etag'])
        head = request('get', path)
    released = (head.get('current_releases') or {}).get('latest') or {}
    if str(released.get('version_id', '')).removeprefix('ver_') != str(head.get('version_id', '')).removeprefix('ver_'):
        request('post', path + '/releases', {'channel': 'latest'})
    code, edited = _edit_fix(job['run_dir'], folder, state['evals'], 1)
    if code or edited.get('status') not in ('ok', 'no_change'):
        raise FlowError(edited.get('message', 'The local metric edit failed.'))
    # metrics edit persists the job's own bookkeeping; retain it before recording the handoff.
    from kit.job import load_job
    fresh = load_job(folder)
    job.update(fresh)
    return edited


def check(folder, job, action):
    state = job['improve']
    if not job.get('improve_issues'):
        raise FlowError('Read the insights and issues before checking.')
    edited = None
    if action == 'apply':
        edited = apply_fix(folder, job)
        state = job['improve']
        action = 'applied'
    if action == 'add':
        if not state.get('evals'):
            local_context(folder, job)
            rows = [json.loads(l) for l in (Path(job['samples']) / 'yard/evals/demo-check.jsonl').read_text().splitlines()]
            case = next(r for r in rows if r['id'] == 'demo-08')
            path = jobs_dir(folder) / 'evals/sets/fixit-offcut.jsonl'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(case) + '\n')
            loaded = skill_command('accuracy-check', 'check', 'load', '--project', folder,
                                   '--run', job['run_dir'], '--file', path)
            if loaded.get('status') != 'ok' or loaded.get('questions') != 1:
                raise FlowError('The one-case check could not load its trusted answer.')
            state['evals'] = loaded['evals']
            state['check'] = {k: loaded[k] for k in ('run', 'evals', 'execution') if k in loaded}
            state['check'].update(context_saved_to=None, context_source='local snapshot', confirmed=True,
                                  context_files=[str(Path(job['run_dir']) / 'context' / name)
                                                 for name in ('metrics.json', 'queries.json')])
            # This journey explicitly authorizes this fixed check, without an extra card.
            dump(Path(state['evals']) / 'work/confirmed.json', {'source': 'improve journey'})
            dump(Path(state['evals']) / 'fixes.json', [proposal(job)])
        state['diff'] = card_context(job)['improve_diff']
        job['check_return'] = {'evals': state['evals'], 'move': {'kind': 'command', 'run': 'trident check before'}}
        job['improve_check_added'] = True
    elif action in ('before', 'after'):
        if not job.get('improve_check_added') or (action == 'after' and not job.get('improve_applied')):
            raise FlowError('Finish the preceding check step first. Run job state.')
        variant = 'baseline' if action == 'before' else 'v1'
        result = measured(state['evals'], variant)
        if result.get('status') in ('blocked', 'refused'):
            raise FlowError('Finish the isolated accuracy check before recording its result.')
        # The report schema is checked here rather than inferring a score from prose.
        summary = result.get('all', {})
        total = summary.get('n')
        correct = summary.get('pass_rate')
        if result.get('rows') != 1 or result.get('isolation_unverified'):
            raise FlowError('The check needs exactly one isolated answer.')
        if total != 1 or correct not in (0, 1):
            raise FlowError('The accuracy runner did not return one complete scored case.')
        if (action == 'before' and correct != 0) or (action == 'after' and correct != 1):
            raise FlowError('This check did not show the expected improvement. Keep its measured result and investigate.')
        if action == 'before' and result.get('classes', {}).get('wrong_result') != 1:
            raise FlowError('The baseline must execute SQL and answer the wrong measure; a tool failure is not evidence for this fix.')
        state[action] = {**result, 'score_line': f'{int(correct)} of {total} right', 'variant': variant}
        job['improve_' + action] = True
    elif action == 'applied':
        from kit.metrics import fix_in_place
        fix = proposal(job)
        if job['picks'].get('demo.improve.fix') != 'apply' or not job.get('improve_before'):
            raise FlowError('Measure the check before the fix, then pick Apply it.')
        if not fix_in_place(job['run_dir'], fix['metric'], fix['changes']):
            raise FlowError('Apply the fix through metrics edit first.')
        head = request('get', 'registry:/artifacts/metric/' + state['artifacts']['metric:Gross Margin'])
        released = head.get('current_releases', {}).get('latest') or {}
        if str(released.get('version_id', '')).removeprefix('ver_') != str(head.get('version_id') or '').removeprefix('ver_') or not released:
            raise FlowError('Release the changed metric to latest before testing again.')
        meta = head.get('metadata', {})
        if (head.get('description', meta.get('description')) != fix['rule_proposed'] or
                fix['changes'][1]['value'][-1] not in meta.get('definition', {}).get('examples', [])):
            raise FlowError('The Trident metric does not contain the fix yet.')
        state['released_version'] = head['version_ordinal']
        job['improve_apply_picked'] = False
        job['check_return'] = {'evals': state['evals'], 'move': {'kind': 'command', 'run': 'trident check after'}}
        job['improve_applied'] = True
    elif action == 'save':
        if not job.get('improve_before') or not job.get('improve_after'):
            raise FlowError('Record both measured results before saving the scenario.')
        if not state.get('dataset_id'):
            state['dataset_id'] = find_or_create('registry:/artifacts/dataset', {'name': 'fixit-scenarios',
                'display_name': 'Fixit scenarios', 'workspace_id': state['workspace_id'],
                'input_key': 'question'}, state['workspace_id'])['id']
            save_job(folder, job)
        dataset = state['dataset_id']
        case = json.loads((jobs_dir(folder) / 'evals/sets/fixit-offcut.jsonl').read_text())
        record = find_or_create('registry:/artifacts/dataset_record', {'name': 'fixit-scenarios-' + case['id'],
            'workspace_id': state['workspace_id'], 'dataset_id': dataset, 'input': {'question': case['question']},
            'expected': {'sql': case['sql']}, 'source_kind': 'manual'}, state['workspace_id'])
        request('post', f'registry:/artifacts/dataset/{dataset}/relationships',
                {'rel_type': 'evaluates', 'to_id': state['agent_id']})
        state['scenario'] = {'record_id': record['id'], 'dataset_id': dataset, 'agent_id': state['agent_id'],
                             'relationship': 'evaluates'}
        job['improve_scenario'] = True
    save_job(folder, job)
    return reply(folder, job, {'status': 'ok', 'improve': improve_summary(state), 'check': state.get('check', {}),
                              **({'show_first': edited['show_first']} if edited and edited.get('show_first') else {})})
