"""Metric Studio proposals: measure prerequisites, prepare missing records, revise, apply and undo."""
import copy
import json
import re
import time
import difflib
from pathlib import Path
from urllib.parse import urlencode

from kit.account import request
from kit.agent import fixture, listing, find_or_create, external_id, sample_config, improve_samples, demo_agents, agent_url
from kit.flow import FlowError, measure
from kit.job import guard, load_job, save_job, reply


def choice(job, action):
    for qid, question in job['_flow']['questions'].items():
        if qid.startswith('_'):
            continue
        for option in question.get('options', []):
            if option.get('effect') == 'improvement.pick' and option.get('id') == action:   # an option is named for its action
                return qid, option
    raise FlowError('The flow has no improvement action ' + action + '.')


def picked(job, action):
    qid, option = choice(job, action)
    return job['picks'].get(qid) == option['id']


def clear_pick(job, action):
    job['picks'].pop(choice(job, action)[0], None)


def metadata(head):
    return {**head, **(head.get('metadata') or {})}


def metric_path(issue):
    return 'registry:/artifacts/metric/' + issue['metric_id']


def issues(job):
    return job.get('improve', {}).get('issues', [])


def open_issue(row):
    """A tested change that didn't hold, or one that broke another question, and the person has not settled."""
    return (row['status'] in ('not held', "couldn't test") or bool(row.get('regression') and not row.get('undone'))) \
        and not row.get('kept')


def current_issue(job):
    rows = issues(job)
    return next((x for x in rows if x['status'] == 'proposed'), None) or next((x for x in rows if open_issue(x)), None)


def issue_of(job, number):
    found = next((x for x in issues(job) if str(x['number']) == str(number)), None)
    if not found:
        raise FlowError('No such issue in this job. Run job state.')
    return found


def facts(job):
    rows = issues(job)
    job['fixes_applied'] = bool(rows) and all(x['status'] != 'proposed' for x in rows)
    job['fixes_tested'] = job['fixes_applied'] and all(x['status'] != 'applied' for x in rows)
    job['improve_open'] = job['fixes_tested'] and any(open_issue(x) for x in rows)
    # The task list only moves forward (Desktop, 2026-12-10: "Try another change" unticked Fix, and Prove was ticked
    # while a change that didn't hold still waited on its card). Fix stays done once every issue had its first answer;
    # Prove is done once no applied change is left not holding, and a retry is part of it.
    job['fixes_decided'] = bool(job.get('fixes_decided') or job['fixes_applied'])
    job['fixes_proved'] = job['fixes_tested'] and not any(x['status'] in ('not held', "couldn't test") and not x.get('kept')
                                                          for x in rows)
    if job['improve_open'] and not any(x['status'] in ('not held', "couldn't test") and not x.get('kept') for x in rows):
        job['improve_open'] = bool(job.get('regressions_tested'))   # a regression is settled once the check is done


SEVERITY = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}
# What a person may decide on the card set's question for one issue: an option's label or id; anything else is their
# own words (the question tool's Other), the change they want instead.
DECISIONS = {'apply it': 'apply', 'apply': 'apply', 'skip': 'skip'}
# The issue's own fields, from Atlan; everything else on a row is this job's decisions and results.
LOCAL = ('status', 'decision', 'typed', 'retry', 'after', 'after_summary', 'reason', 'kept', 'undone', 'released_version', 'should_ids',
         'revised', 'decline', 'rationale', 'previous_version', 'should')


def named(rows, slug, suffix):
    """The record prepared for an issue: its name is the issue's slug and a suffix."""
    return next((x for x in rows if str(x.get('name', '')).endswith(suffix)
                 and slug.startswith(x['name'][:-len(suffix)])), None)


def linked_run(issue_id):
    """The run an issue is about: its first linked session, read back as the question asked and the answer given."""
    sessions = listing(f'/eval/v1/issues/{issue_id}/sessions')
    if not sessions:
        return None
    # An issue's linked session is {session_id, observed_at, ...}, not a session record with `id` (live, 2026-12-09).
    sid = sessions[0].get('session_id') or sessions[0].get('id')
    messages = sorted(listing(f"agent:/sessions/{sid}/messages"), key=lambda m: m.get('sequence_number') or 0)
    said = lambda role: [m['content'] for m in messages if m.get('message_role') == role and isinstance(m.get('content'), str) and m['content'].strip()]
    if not said('user') or not said('assistant'):
        return None
    return {'session_id': sid, 'trace_id': sessions[0].get('external_session_id'),
            'question': said('user')[0], 'answer': said('assistant')[-1]}


def proposal_record_of(file_id):
    """A proposal's current record: its latest content. Atlan keeps a file's source_metadata as it was created (a
    version that changes it is refused with 422 immutable_field), so after a decision only the content is current."""
    record = request('get', 'registry:/artifacts/file/' + file_id + '/content')
    if isinstance(record, dict) and record.get('base_version_ordinal'):
        return record
    return metadata(request('get', 'registry:/artifacts/file/' + file_id)).get('source_metadata', {}).get('atlan_improvement', {})


def read_issues(job, agent, ws, artifacts, previous):
    """The chosen agent's issues as Atlan holds them: each issue's title, description, reasoning, severity and linked
    run (Trident), its proposal (Metric Studio) and its scenario. This job keeps only its decisions and results."""
    files = listing('registry:/artifacts/file', **{'filter[workspace_id][eq]': ws['id']})
    records = listing('registry:/artifacts/dataset_record', **{'filter[workspace_id][eq]': ws['id']})
    remote = [x for x in listing('/eval/v1/issues', workspace_id=ws['id'], subject_id=agent['id'])
              if x.get('subject_id', agent['id']) == agent['id']]
    remote.sort(key=lambda x: (SEVERITY.get(str(x.get('severity')).lower(), 9), str(x.get('name', ''))))
    rows = []
    for number, listed in enumerate(remote, 1):
        found = {**listed, **request('get', '/eval/v1/issues/' + listed['id'])}
        slug = str(found.get('name') or found.get('slug') or '')
        row = {'number': number, 'id': found['id'], 'slug': slug,
               'title': found.get('display_name') or found.get('title') or slug, 'description': found.get('description') or '',
               'reasoning': found.get('reasoning') or '', 'severity': found.get('severity') or '',
               'linked_run': linked_run(found['id'])}
        proposal = named(files, slug, '-proposal')
        if proposal:
            record = proposal_record_of(proposal['id'])
            if not record.get('base_version_ordinal') or not record.get('changes'):
                raise FlowError('The saved change is incomplete. Complete it before applying it.')
            metric = record.get('subject_name')
            row.update(proposal_id=proposal['id'], proposal=record, metric=metric,
                       metric_id=record.get('subject_id') or artifacts.get('metric:' + str(metric)),
                       changes=[{k: c['op'][k] for k in ('path', 'value')} for c in record['changes']],
                       previous_version=record.get('original_version_ordinal', record['base_version_ordinal']))
        scenario = named(records, slug, '-scenario')
        if scenario:
            held = metadata(request('get', 'registry:/artifacts/dataset_record/' + scenario['id']))
            expected = held.get('expected') or {}
            row.update(scenario_id=scenario['id'], expected=expected.get('answer', ''),
                       scenario={'id': scenario['name'][:-len('-scenario')], 'question': (held.get('input') or {}).get('question'),
                                 'sql': expected.get('sql'), 'tests': row.get('metric'), 'from': 'the team\'s own words',
                                 'generated': False, 'class': 'hard', 'label': expected.get('label', ''),
                                 'unit': expected.get('unit', '')})
        before = next((x for x in previous if x.get('id') == row['id']), {})
        row.update({k: before[k] for k in LOCAL if k in before})
        row.setdefault('status', 'proposed')
        if proposal and not before:
            if record.get('improvement_status') == 'accepted':
                row.update(status='applied', released_version=record.get('decision', {}).get('result_version_ordinal'))
                row.update({k: v for k, v in (record.get('test_result') or {}).items() if k in LOCAL})
            elif record.get('improvement_status') == 'undone':
                row.update(status='skipped', undone=True)
        rows.append(row)
    return rows


def check_improvements(folder, prepared=False):
    job = load_job(folder)
    if not prepared:
        guard(job, 'improvement check')
    selected = job.get('improve_sample')
    if selected not in improve_samples(job):
        # Readiness is the chosen agent's, never any demo agent's (round 7, 2026-12-09).
        raise FlowError('Find or choose the agent to improve first.', {'kind': 'command', 'run': 'job state'})
    state = job.setdefault('improve', {})
    parts = {'agent': False, 'writable': False, 'context': False, 'runs': False, 'issues': False, 'proposals': False, 'scenarios': False,
             'baseline': False}
    for sid, config, agent, ws in demo_agents(job):
        if sid != selected:
            continue
        # Registry returns effective permissions on readable artifacts. No successful read is treated as write access.
        head = request('get', 'agent:/agents/' + agent['id'])
        permissions = head.get('permissions') or head.get('effective_permissions') or {}
        state.update(agent_id=agent['id'], agent_name=agent.get('display_name') or agent.get('name'), workspace_id=ws['id'],
                     workspace_name=ws.get('display_name') or ws['name'],
                     agent_link=agent_url(agent['id'], ws['id']))
        parts['agent'] = True
        parts['writable'] = bool(permissions.get('update') or permissions.get('can_update') or head.get('can_edit')) if isinstance(permissions, dict) else 'update' in permissions
        # The workspace membership is the authority when the head omits permission fields.
        if not permissions:
            membership = request('get', 'registry:/workspaces/' + ws['id'] + '/members/me')
            parts['writable'] = membership.get('role') in ('owner', 'admin', 'builder', 'editor')
        artifacts = {kind + ':' + r['name']: r['id'] for kind in ('metric', 'sql_query')
                     for r in listing('registry:/artifacts/' + kind, **{'filter[workspace_id][eq]': ws['id']})}
        state['artifacts'] = artifacts
        # Its runs, counted by session: Atlan files a trace a while after it is sent, so right after setup the trace
        # listing held 1 of the 9 runs just sent (live, 2026-12-09); a session exists as soon as it is created.
        sessions = listing(f'agent:/agents/{agent["id"]}/sessions')
        rows = read_issues(job, agent, ws, artifacts, issues(job))
        state['issues'] = rows
        if rows and any(r.get('scenario', {}).get('sql') and not r.get('should') for r in rows):
            from kit.check import expected_answer   # the trusted SQL's answer, for the fix card's "It should" line
            for r in rows:
                if r.get('scenario', {}).get('sql') and not r.get('should'):
                    r['should'], r['should_ids'] = expected_answer(folder, job, r['scenario'])
        state['counts'] = {'runs': len(sessions), 'issues': len(rows),
                           'ready': sum((r.get('proposal') or {}).get('improvement_status') == 'ready' for r in rows)}
        # A listing carries the envelope only: the experiment's status is read from the experiment itself.
        baseline = [x for x in listing('registry:/artifacts/experiment', **{'filter[workspace_id][eq]': ws['id']})
                    if x.get('name', '').endswith('-baseline')
                    and metadata(request('get', 'registry:/artifacts/experiment/' + x['id'])).get('experiment_status') == 'completed']
        datasets = [x for x in listing('registry:/artifacts/dataset', **{'filter[workspace_id][eq]': ws['id']})
                    if x.get('name') == sample_config(job)['evals_dataset']]
        if datasets:
            state['dataset_id'] = datasets[0]['id']
        parts['baseline'] = bool(baseline)
        parts.update(context=bool(artifacts) and all(r.get('metric_id') in artifacts.values() for r in rows if r.get('proposal')),
                     runs=bool(sessions) and all(r.get('linked_run') for r in rows),
                     issues=bool(rows), proposals=bool(rows) and all(r.get('proposal_id') for r in rows),
                     scenarios=bool(rows) and all(r.get('scenario_id') and r['scenario'].get('sql') for r in rows))
        break
    if not parts['agent']:
        for key in ('agent_id','agent_name','workspace_id','workspace_name','agent_link','artifacts','traces','issues','counts'):
            state.pop(key, None)
    state['parts'] = parts
    measure(job, 'job:improvements_ready', all(parts.values()))
    # The tracker's "Choose and set up an agent" says when it was already there: found ready, nothing prepared here.
    details = job.setdefault('task_details', {})
    if prepared:
        state['prepared'] = True
    if parts['agent']:   # the agent is there now, found or set up: the agent step's fact holds
        job['demo_agent'] = True
        job.setdefault('measured', {})['job:demo_agent'] = True
    if job['improvements_ready']:
        details['find_agent'] = ('found ' if not state.get('prepared') else 'set up ') + state.get('agent_name', 'the agent')
    details.pop('agent_setup', None)
    facts(job)
    save_job(folder, job)
    result = {'parts': parts, 'missing': [k for k,v in parts.items() if not v]}
    if not prepared and not job['improvements_ready'] and (parts['writable'] or not parts['agent']):
        result['show_first'] = setting_up(job)   # agent prepare comes next, and takes a minute
    if prepared and not job['improvements_ready']:
        raise FlowError('The demo could not be prepared. Check access and retry.',
                        {'kind':'stop','print':'The demo could not be prepared. Check workspace access before trying again.'})
    if job['improvements_ready'] and job.get('improve_fresh'):
        reset_demo(folder, job)
    if job['improvements_ready']:
        from kit.check import local_context
        from kit.job import project, jobs_dir
        local_context(folder, job)
        # No side page in the improve journey (2026-12-09): the chat carries the cards and the closing summary.
    return reply(folder, job, result)


def plural(count, word):
    return f'{count} {word}' + ('' if count == 1 else 's')


def summary(job):
    """The gaps card's text, every number read from Atlan by improvement check: what was set up, the runs it read and
    each question it answered wrong, before any fix is shown (Desktop, 2026-12-10: after setup the journey "suddenly got
    to the problems"; then the finding gets its own step and card, and the fixes follow it)."""
    state = job.get('improve', {})
    rows = issues(job)
    counts = state.get('counts') or {}
    lines = [f"Set up in your Atlan: {state.get('agent_name', 'your agent')}, with its metrics and "
             f"{plural(counts.get('runs', 0), 'recent run')}.",
             '',
             f"In those runs it answered {plural(len(rows), 'question')} wrong:"]
    for row in rows:
        got = answered(row, state.get('names'))
        should = str(row.get('should') or row.get('expected') or '').split(':')[0].strip()
        lines.append(f"• Asked about {asked_about(row)}, it {'gave no figures' if got.startswith('No figures') else 'gave the wrong figures'}"
                     + (f'; it should be {should[:1].lower() + should[1:]}.' if should else '.'))
    return '\n'.join(lines)


def setting_up(job):
    """The line before setup's long wait: what it sets up, from the sample, so the wait is not silent."""
    from kit.agent import sample_config, fixture
    config = sample_config(job)
    runs = len(fixture(job, 'runs.json'))
    return (f"Setting up the {config.get('agent_name') or 'demo agent'} in your Atlan: its workspace, metrics, "
            f"{plural(runs, 'recent run')} and what the improvement agent found. This takes a few minutes…")


def proposal_record(job, row, head, changes):
    """A Metric Studio proposal. Its evidence is the issue's linked run as Atlan holds it; only `agent prepare`, which
    seeds Atlan, reads the recorded run from the sample."""
    if row.get('linked_run'):
        run, trace = row['linked_run'], row['linked_run'].get('trace_id')
        evidence = {'session_id': run['session_id'], 'trace_id': trace, 'agent': job['improve'].get('agent_name'), 'question': run['question']}
    else:
        run = next(r for r in fixture(job, 'runs.json') if r['id'] == row['run'])
        trace = external_id(job['improve']['agent_id'], run)
        evidence = {'trace_id': trace, 'agent': sample_config(job)['agent_name'], 'question': run['question'], 'at': run['ts']}
    rationale = row.get('rationale') or row['reasoning']
    return {'subject_kind': 'metric', 'subject_id': row['metric_id'], 'subject_name': row['metric'],
            'original_version_ordinal': row.get('previous_version', head['version_ordinal']),
            'base_version_ordinal': head['version_ordinal'], 'base_content_hash': metadata(head).get('definition_sha256') or head.get('definition_sha256'),
            'improvement_status': 'ready', 'requested_by': 'Atlan', 'summary': row['title'], 'rationale': rationale,
            'evidence': {'runs': [evidence]},
            'changes': [{'id': f'chg_{i}', 'op': {'op':'replace_field', **c}, 'rationale': rationale, 'improves': 'Correct answer',
                         'evidence': {'run_count': 1, 'trace_ids': [trace]}} for i,c in enumerate(changes, 1)]}


def save_proposal(job, row, record):
    ws = job['improve']['workspace_id']
    body = {'name': row['slug'] + '-proposal', 'workspace_id': ws, 'path': 'improvements/metric/' + row['slug'] + '.json',
            'media_type': 'application/vnd.atlan.improvement+json', 'source_metadata': {'atlan_improvement': record}, 'content': json.dumps(record)}
    if row.get('proposal_id'):
        path = 'registry:/artifacts/file/' + row['proposal_id']
        head = request('get', path)
        # A new version carries only the file's own path and the content: Atlan refuses a changed path, source_metadata
        # or media_type with 422 immutable_field and requires path. The path is the stored one: the issue's name in
        # Atlan can carry a suffix the fixture's slug lacks (live, 2026-12-09: Apply it failed after the release).
        stored = (head.get('metadata') or {}).get('path') or body['path']
        got = request('post', path + '/versions', {'path': stored, 'content': body['content']}, if_match=head['etag'])
    else:
        got = find_or_create('registry:/artifacts/file', body, ws)
        row['proposal_id'] = got['id']
    row['proposal'] = record


def prepare_issues(folder, job):
    state = job['improve']; ws = state['workspace_id']
    config = sample_config(job)
    dataset = find_or_create('registry:/artifacts/dataset', {'name':config['evals_dataset'],'workspace_id':ws,'input_key':'question'}, ws)
    state['dataset_id'] = dataset['id']
    request('post', f"registry:/artifacts/dataset/{dataset['id']}/relationships", {'rel_type':'evaluates','to_id':state['agent_id']})
    # The issues' own questions are not the agent's evals until the person adds them at publish (2026-12-10).
    found = find_or_create('registry:/artifacts/dataset', {'name':config['issues_dataset'],'workspace_id':ws,'input_key':'question'}, ws)
    rows = state.setdefault('issues', [])
    existing = listing('/eval/v1/issues', workspace_id=ws, subject_id=state['agent_id'])
    for template in fixture(job, 'issues.json'):
        row = next((r for r in rows if str(r.get('slug', '')).startswith(template['slug'])), None)
        if row is None:
            row = {**template, 'status':'proposed'}; rows.append(row)
        row['metric_id'] = state['artifacts']['metric:' + row['metric']]
        if not row.get('id'):
            got = next((r for r in existing if r.get('name','').startswith(row['slug'])), None)
            if not got:
                got = request('post', '/eval/v1/issues', {'workspace_id':ws,'subject_kind':'agent','subject_id':state['agent_id'],
                      'slug':row['slug'],'display_name':row['title'],'description':row['description'],'reasoning':row['reasoning'],'severity':row['severity']})
            row['id'] = got['id']; save_job(folder, job)
        trace = external_id(state['agent_id'], next(r for r in fixture(job,'runs.json') if r['id']==template['run']))
        request('post', f"/eval/v1/issues/{row['id']}/sessions", {'session_ids':[state['traces'][trace]['session_id']]})
        if not row.get('scenario_id'):
            rec = find_or_create('registry:/artifacts/dataset_record', {'name':row['slug']+'-scenario','workspace_id':ws,'dataset_id':found['id'],
                 'input':{'question':row['scenario']['question']},'expected':{'sql':row['scenario']['sql'], 'answer':row['expected'],
                 'label':row['scenario'].get('label', ''), 'unit':row['scenario'].get('unit', '')},'source_kind':'manual'}, ws)
            row['scenario_id'] = rec['id']; save_job(folder, job)
        if not row.get('proposal_id'):
            head = request('get', metric_path(row))
            row.setdefault('previous_version', head['version_ordinal'])
            save_proposal(job, row, proposal_record(job, row, head, row['changes']))
            save_job(folder, job)


def wording_only(changes, description=''):
    """A fix teaches the metric the team's word and changes nothing it computes: example questions in the team's words,
    and sentences added after the description (the ask skill matches a question's words against a metric's name,
    formula and the synonyms its description lists; an example question alone held in 9 of 16 live answers, 2026-12-10).
    The description keeps its own words; a change to the calculation is not a fix for wording."""
    bad = [c.get('path') if isinstance(c, dict) else c for c in changes
           if not isinstance(c, dict) or c.get('path') not in ('examples', 'description')]
    if bad:
        raise FlowError('A fix changes only the metric\'s example questions and adds to its description; ' + ', '.join(map(str, bad)) +
                        ' would change something else. Pass changes as [{"path": "examples", "value": [...]}, '
                        '{"path": "description", "value": "<the description, then your sentence>"}].')
    for c in changes:
        if c['path'] == 'description' and (not isinstance(c['value'], str) or not c['value'].startswith(description.rstrip())
                                           or c['value'].strip() == description.strip()):
            raise FlowError('Keep the description\'s words as they are and add one sentence after them, naming the team\'s word.')


def split(changes):
    """A metric's description sits beside its definition: (the definition's changes, the new description or None)."""
    said = next((c['value'] for c in changes if c.get('path') == 'description'), None)
    return [c for c in changes if c.get('path') != 'description'], said


def changed_definition(definition, changes):
    value = copy.deepcopy(definition)
    if not isinstance(changes, list) or not changes:
        raise FlowError('Give at least one definition-field change.')
    for change in changes:
        if not isinstance(change, dict) or not {'path','value'} <= set(change) or set(change) - {'path','value','op'} or not isinstance(change['path'], str) or change.get('op','replace_field') != 'replace_field':
            raise FlowError('Each change needs a definition path and value only.')
        path = change['path'].split('.')
        if path[0] not in definition or path[0] in ('version','spec_version') or any(p.startswith('_') for p in path):
            raise FlowError('Change definition fields only, never description, identity, version or the question.')
        target = value
        for part in path[:-1]:
            if not isinstance(target.get(part), dict):
                raise FlowError('The definition field does not exist.')
            target = target[part]
        target[path[-1]] = change['value']
    return value


def decided(row, action):
    """An issue's decision, as the card set recorded it: Apply it, Skip, or their words (change)."""
    if row['status'] != 'proposed' or row.get('decision') != action:
        label = {'apply': 'Apply it', 'skip': 'Skip', 'change': 'their own words'}[action]
        raise FlowError(f'Record {label} for this issue on its card first.', {'kind': 'command', 'run': 'job state'})


def execute(folder, verb, number, data=None):
    job = load_job(folder); guard(job, 'improvement ' + verb)
    row = issue_of(job, number)
    untested_undo = verb == 'undo' and row['status'] == 'applied'
    if verb == 'undo' and current_issue(job) is not row and not untested_undo:
        raise FlowError('Use the issue on the current card first.')
    if verb == 'revise':
        decided(row, 'change')
        if isinstance(data, dict) and set(data) == {'decline'}:
            reason = data['decline']
            if not isinstance(reason, str) or not reason.strip() or len(reason.split()) > 40:
                raise FlowError('Record a decline in one sentence of at most 40 words.')
            row['decline'] = reason.strip()
            for key in ('decision', 'typed'):
                row.pop(key, None)
            job.pop('expect', None)
            record = dict(row['proposal']); record['decline'] = row['decline']
            save_proposal(job, row, record)
            save_job(folder, job)
            return reply(folder, job, {'status': 'declined', 'issue': row['number']})
        if not isinstance(data, dict) or set(data) != {'metric','changes','reasoning'} or data['metric'] != row['metric'] or not isinstance(data['reasoning'], str) or not data['reasoning'].strip():
            raise FlowError('Pass metric, changes and reasoning only; keep the question and expected answer unchanged.')
        if len(data['reasoning'].split()) > 40:
            raise FlowError('Keep the reason to one complete sentence of at most 40 words.')
        head = request('get', metric_path(row))
        wording_only(data['changes'], metadata(head).get('description') or '')
        if not preview_parts(row, data['changes'], metadata(head)):
            raise FlowError('That change is already in the metric. Write a different one: what in the description or '
                            'examples would lead the agent to this metric for the question?')
        definition = changed_definition(metadata(head)['definition'], split(data['changes'])[0])
        from kit.check import validate_sql
        validate_sql(folder, job, definition)
        row['rationale'] = data['reasoning']; row['changes'] = data['changes']
        row['revised'] = True
        row.pop('decline', None)
        save_proposal(job, row, proposal_record(job, row, head, data['changes']))
    elif verb == 'apply':
        decided(row, 'apply')
        head = request('get', metric_path(row)); meta = copy.deepcopy(metadata(head)); proposal = row['proposal']
        if row.get('released_version') and head['version_ordinal'] == row['released_version'] \
                and proposal.get('improvement_status') != 'accepted':
            # This change was released but its proposal was not saved (a failed save, live 2026-12-09): finish the save
            # instead of refusing on a metric that moved only because of this change.
            proposal.update(improvement_status='accepted', decision={'accepted_change_ids':[c['id'] for c in proposal['changes']],
                            'decided_at_unix_seconds':int(time.time()),'result_version_ordinal':row['released_version']})
            save_proposal(job, row, proposal)
            row['status'] = 'applied'
            for key in ('reason', 'decision', 'typed'):
                row.pop(key, None)
            job.pop('expect', None)
            facts(job); save_job(folder, job)
            return reply(folder, job, {'status':'ok','issue':row['number']})
        if head['version_ordinal'] != proposal['base_version_ordinal']:
            raise FlowError('The metric changed since this change was suggested. Update the change against its current definition.')
        row.setdefault('previous_version', head['version_ordinal'])
        ops, said = split([x['op'] for x in proposal['changes']])
        definition = changed_definition(meta['definition'], ops)
        from kit.check import validate_sql
        validate_sql(folder, job, definition)
        # Staged here, not written to Atlan: proved and checked against the rest first, published only on their yes
        # (the owner, 2026-12-10: "ran the regression, everything looks good to go. Publish the changes?").
        row['staged'] = {'description': said if said is not None else meta.get('description'), 'definition': definition,
                         'base_version': head['version_ordinal']}
        for key in ('after', 'after_summary', 'reason', 'undone', 'retry'):
            row.pop(key, None)
        row['status'] = 'applied'
    elif verb == 'undo':
        if not untested_undo and not picked(job, 'undo'):
            raise FlowError('Choose Undo it on this issue first.')
        if row.get('staged') and not row.get('released_version'):
            row.pop('staged')   # never published: nothing in Atlan to put back
        elif not row.get('previous_version'):
            raise FlowError('This issue has no applied version to undo.')
        else:
            restore_version(row, row['previous_version'])
        row.update(status='skipped', undone=True)
        record = dict(row['proposal'])
        record.update(improvement_status='undone', test_result={'status':'skipped','undone':True})
        save_proposal(job, row, record)
        clear_pick(job, 'undo')
        state = job['improve']
        state.pop('check', None)
        state.pop('regress', None)   # with this change undone, the comparison runs again
        row.pop('regression', None)
    for key in ('reason', 'decision', 'typed'):
        row.pop(key, None)
    job.pop('expect', None)
    facts(job); save_job(folder, job)
    return reply(folder, job, {'status':'ok','issue':row['number']})


def publish(folder, evals=False):
    """`improvement publish`: each tested change kept here becomes a new released version of its metric in Atlan, so the
    agent uses it from then on. Only on their yes, after the proof and the check of the others. With `evals`, the fixed
    questions join the agent's eval set too, so every later check asks them (the owner, 2026-12-10: "push only metric
    update, metric + evals")."""
    job = load_job(folder); guard(job, 'improvement publish')
    rows = [r for r in issues(job) if r.get('staged') and not r.get('undone') and (r['status'] == 'held' or r.get('kept'))]
    for row in rows:
        head = request('get', metric_path(row)); meta = copy.deepcopy(metadata(head))
        if head['version_ordinal'] != row['staged']['base_version']:
            raise FlowError(f"{row['metric']} changed in Atlan since this change was tested. Test it again before publishing.")
        meta['definition'] = copy.deepcopy(row['staged']['definition'])
        meta['description'] = row['staged']['description']
        meta['definition']['version'] = int((metadata(head).get('definition') or {}).get('version') or 1) + 1
        body = {k: meta[k] for k in ('display_name', 'description', 'definition') if k in meta}
        appended = request('post', metric_path(row) + '/versions', body, if_match=head['etag'])
        ensure_released(row, appended)
        row['released_version'] = appended['version_ordinal']
        save_job(folder, job)
        proposal = row['proposal']
        proposal.update(improvement_status='accepted', decision={'accepted_change_ids': [c['id'] for c in proposal['changes']],
                        'decided_at_unix_seconds': int(time.time()), 'result_version_ordinal': appended['version_ordinal']})
        save_proposal(job, row, proposal)
        row.pop('staged')
    added = add_to_evals(job, rows) if evals else []
    job.update(published=bool(rows), publish_settled=True)
    job.pop('expect', None)
    facts(job); save_job(folder, job)
    return reply(folder, job, {'published': [r['metric'] for r in rows], 'added_to_evals': added})


def add_to_evals(job, rows):
    """The fixed questions as records of the agent's eval set, as setup writes its other questions: the question, and
    the trusted SQL's hash only (the SQL stays here, so no agent can read the answer key)."""
    import hashlib
    from kit.agent import find_or_create
    from kit.regress import slug_of
    state = job['improve']; ws = state['workspace_id']
    added = []
    for row in rows:
        find_or_create('registry:/artifacts/dataset_record', {
            'name': f"{slug_of(job)}-{row['slug']}", 'workspace_id': ws, 'dataset_id': state['dataset_id'],
            'input': {'question': row['scenario']['question']},
            'expected': {'gold_sql_sha256': hashlib.sha256(row['scenario']['sql'].strip().encode()).hexdigest(),
                         'note': 'trusted SQL kept locally so the agent cannot retrieve it'},
            'source_kind': 'manual'}, ws)
        added.append(row['scenario']['question'])
    state['added_to_evals'] = added
    return added


def keep_unpublished(folder):
    """Not now on the publish card: nothing goes to Atlan; the tested changes stay here."""
    job = load_job(folder)
    job['publish_settled'] = True
    save_job(folder, job)
    return job


def record_answers(job, answers):
    """The card set's answers, one per question, recorded in one call: Apply it, Skip, or their own words (the question
    tool's Other), which is the change they want instead. Keyed by a question's header, its issue number or its text."""
    asked = [issue_of(job, n) for n in job.get('improve', {}).get('asked') or []]
    if not asked:
        raise FlowError('No card set is open. Run job state.', {'kind': 'command', 'run': 'job state'})
    if not isinstance(answers, dict) or not answers:
        raise FlowError('Pass the answers as JSON: {"<question header>": "<the option picked or their own words>"}.')
    keyed = {str(k).strip().lower(): v for k, v in answers.items()}
    decisions = {}
    for row in asked:
        keys = {str(row['number']), term(row['title']).lower(), str(row.get('asked_text', '')).strip().lower()}
        value = next((keyed[k] for k in keys if k and k in keyed), None)
        if not isinstance(value, str) or not value.strip():
            raise FlowError(f'Record an answer for every question on the card: {", ".join(term(r["title"]) for r in asked)}.')
        word = value.strip().strip('."\'!').strip().lower().replace(' (recommended)', '')
        # An option's id is that option: a Desktop run passed "demo.improve.fix.apply" for Apply it, and it was taken as
        # their own words, a change to write, so the fix card came round twice (2026-12-10).
        if '.' in word and word.rpartition('.')[2] in DECISIONS and ' ' not in word:
            word = word.rpartition('.')[2]
        decisions[row['number']] = (DECISIONS[word], None) if word in DECISIONS else ('change', value.strip())
    for row in asked:
        row['decision'], typed = decisions[row['number']]
        row.pop('typed', None)
        if typed:
            row['typed'] = typed
    job['improve'].pop('asked', None)
    return decisions


def decision_move(job):
    """The next recorded decision to carry out, in card order: Apply it and Skip first, then each change in their words,
    which is the declared reasoning point; or None."""
    rows = [r for r in issues(job) if r['status'] == 'proposed' and r.get('decision')]
    row = next((r for r in rows if r['decision'] in ('apply', 'skip')), None)
    if row:
        return {'kind': 'command', 'run': ('improvement apply' if row['decision'] == 'apply' else 'issue skip') + f" --issue {row['number']}"}
    row = next((r for r in rows if r['decision'] == 'change'), None)
    if not row:
        return None
    flow = job['_flow']
    typed = next(q['typed'] for q in flow['questions'].values()
                 if isinstance(q, dict) and q.get('composed_by') == {'helper': 'improvement', 'kind': 'fix'})
    reason = next(s['reason'] for s in flow['stages']['improve']['stages'] if s.get('id') == 'fix')
    if row.get('typed'):
        why = f"Their words for {term(row['title'])}: {json.dumps(row['typed'])}."
    else:   # Try another change: no words of theirs, the reason the last change didn't hold
        why = (f"They chose Try another change for {term(row['title'])}. Why the last change didn't hold: "
               f"{json.dumps(row.get('reason') or 'the answer still did not match the expected one')}. Write a different "
               "change that fixes that cause; the same change again is refused.")
    return {'kind': 'command', 'run': typed['run'].replace('{issue}', str(row['number'])),
            'say': f"{why} {reason['ask'].replace('{issue}', str(row['number']))} {typed['say']} Run it silently."}


def term(title):
    """A card's header: the team's word the issue is about (its quoted term), at most 12 characters."""
    found = re.search(r'["“]([^"”]+)["”]', str(title))
    text = (found[1] if found else str(title)).strip()
    text = text[:1].upper() + text[1:]
    while len(text) > 12 and ' ' in text:
        text = text.rsplit(' ', 1)[0]
    return text[:12]


def line(text):
    """One line of an issue's text as Atlan holds it, without the demo's disclosure (the opening block says it)."""
    return ' '.join(re.sub(r'\s*\(Prepared for this demo\.\)', '', str(text)).split())


# A definition field as a person names it; anything not listed reads as its last path part in words.
FIELDS = {'extensions.team_language': 'Team language', 'examples': 'Example questions', 'description': 'Description',
          'formula': 'Formula', 'filters': 'Filters', 'mandatory_filters': 'Filters', 'joins': 'Joins', 'grain': 'Grain'}
# What a person checks is left alone: a change to none of these can't move a number the metric already gives.
KEPT = ('formula', 'filters', 'joins', 'grain')


def field_name(path):
    return FIELDS.get(path) or path.split('.')[-1].replace('_', ' ').capitalize()


def at(definition, path):
    found = definition
    for part in path.split('.'):
        found = found.get(part) if isinstance(found, dict) else None
    return found


def shown(item):
    return item.get('question') or json.dumps(item)[:120] if isinstance(item, dict) else str(item)


def preview_parts(row, changes, before):
    """What a change would do to the metric as Atlan holds it, in words; empty when it is already there."""
    ops, said = split(changes)
    old_def = before.get('definition') or {}
    new_def = changed_definition(old_def, ops) if ops else old_def
    old, new = at(old_def, 'examples') or [], at(new_def, 'examples') or []
    adds = said[len((before.get('description') or '').rstrip()):].strip() if said else ''
    return (['adds a sentence to its description'] if adds else []) + \
        ([f'adds {len([x for x in new if x not in old])} example question'] if any(x not in old for x in new) else []) + \
        (['drops examples'] if any(x not in new for x in old) else [])


def preview(row, before=None):
    """The change to the metric, as the question tool's preview of Apply it: the sentence added to its description, the
    example questions it adds or drops, then what stays the same. `before` is the metric as Atlan holds it."""
    if before is None:
        before = metadata(request('get', metric_path(row)))
    ops, said = split(row['changes'])
    old_def = before.get('definition') or {}
    new_def = changed_definition(old_def, ops) if ops else old_def
    old, new = at(old_def, 'examples') or [], at(new_def, 'examples') or []
    added = [x for x in new if x not in old]
    dropped = [x for x in old if x not in new]
    adds = said[len((before.get('description') or '').rstrip()):].strip() if said else ''
    parts = (['adds a sentence to its description'] if adds else []) + \
        ([f'adds {len(added)} example question' + ('s' if len(added) != 1 else '')] if added else []) + \
        ([f'drops {len(dropped)}'] if dropped else [])
    lines = [f"{row['metric']} · {', '.join(parts)}", '']
    lines += ([f'+ Description: "{adds}"'] if adds else []) + [f'+ Example question: "{shown(x)}"' for x in added] + \
        [f'- Example question: "{shown(x)}"' for x in dropped]
    return '\n'.join(lines + ['', 'Stays the same: ' + ', '.join(KEPT)])


def fix_summary(row, before):
    """The fix in one sentence, with what it leaves alone."""
    said = split(row['changes'])[1]
    what = "your team's word to its description and an example question" if said else "an example question in your team's words"
    return f"add {what} to {row['metric']}. Its numbers don't change."


def asked_about(row):
    """The team's word the issue is about: its title's quoted term, else the question."""
    found = re.search(r'"([^"]+)"', row.get('title') or '')
    return f'"{found[1].lower()}"' if found else f"\"{(row.get('linked_run') or {}).get('question') or row['scenario']['question']}\""


def answered(row, names=None):
    """What the agent answered in the issue's run, as Atlan holds it: its figures for the rows the trusted answer shows,
    each by name and ID as that line has them, else its first few figures, else its first sentence."""
    from kit.check import key_numbers, figures_of, named
    answer = str((row.get('linked_run') or {}).get('answer') or '')
    if re.search(r'\d', answer.split('\n\nSQL:')[0]) and re.search(r'[£$%]|\d[\d,]*\.\d', answer):
        said = answer.split('\n\nSQL:')[0]
        found = figures_of(said, names or {})
        rows = [i for i in row.get('should_ids') or [] if i in found] or list(found)[:2]
        if rows:
            return ', '.join(f'{named(i, names)} {found[i]}' for i in rows) + ('…' if len(found) > len(rows) else '')
        return key_numbers(said)
    first = re.split(r'(?<=[.!?])\s', answer.strip(), 1)[0]
    return 'No figures. ' + (first if len(first.split()) <= 28 else ' '.join(first.split()[:28]) + '…')


# The accuracy check's banner, earned the same way: only when every change held and nothing broke.
BANNER = ('★ YOUR AGENT GOT BETTER ★',)   # one line: star art lost its shape in a question tool's proportional font


def closing(job):
    """The end, in a few lines: the banner only when every applied change held and none broke another question, what
    the agent now knows, whether anything else broke (or that it wasn't checked), and where the agent is. The two
    before-and-after cards above it carry the detail."""
    rows = issues(job)
    applied = [r for r in rows if r.get('released_version') and not r.get('undone')]
    state = job.get('improve', {}).get('regress') or {}
    results = state.get('results') or {}
    # A break traced to none of the changes (regress explain --issue none) is reported on its card, not counted here.
    caused = [s for s in state.get('scenarios', []) if s in results and state['previous'].get(s)
              and not results[s]['pass'] and results[s].get('cause')]
    held = [r for r in applied if r['status'] == 'held']
    link = job.get('improve', {}).get('agent_link')
    if not applied:
        return 'Nothing changed.' + (f'\nYour agent in Atlan: {link}' if link else '')
    won = len(held) == len(applied) and not caused
    lines = list(BANNER) + [''] if won else []
    if won:
        words = 'word' if len(held) == 1 else 'words'
        lines.append(f"{job['improve'].get('agent_name') or 'Your agent'} now knows {len(held)} more of your team's {words}.")
    else:
        lines.append(f'{len(held)} of {len(applied)} changes worked.')
    if job.get('regress_skipped'):
        lines.append("Its other questions weren't checked.")
    elif state.get('scenarios'):
        lines.append('Nothing else broke because of them.' if not caused else
                     f"{plural(len(caused), 'other question')} broke after them.")
    added = job.get('improve', {}).get('added_to_evals') or []
    if added:
        lines.append(f"Its evals now ask {'it' if len(added) == 1 else f'these {len(added)}'} too.")
    if link:
        lines.append(f'Your agent in Atlan: {link}')
    return '\n'.join(lines)


def compose(job, kind, question=None):
    if kind == 'fix':
        # One question per open issue, at most 4 to a call (the question tool's limit): more are asked in the next call.
        rows = [r for r in issues(job) if r['status'] == 'proposed' and not r.get('decision')][:4]
        if not rows:
            # Decisions recorded but not carried out: the refusal names the move that carries them out. It named none,
            # and a Desktop run stopped "stuck at the Fix step" (2026-12-10).
            raise FlowError('No suggested change remains.', decision_move(job) or {'kind': 'command', 'run': 'job state'})
        asked = []
        for row in rows:
            got = answered(row, job['improve'].get('names'))
            before = metadata(request('get', metric_path(row)))
            lines = [f'Asked about {asked_about(row)} and ' + ('gave no figures.' if got.startswith('No figures') else f'got {got}'),
                     'Should be ' + (lambda t: t[:1].lower() + t[1:])(row.get('should') or row.get('expected', '')),
                     'Fix: ' + fix_summary(row, before)]
            if row.get('decline'):
                lines.append('Not changed: ' + row['decline'])
            elif row.get('revised') and row.get('retry'):
                lines.append('New change: ' + line(row.get('rationale', '')))
            elif row.get('revised'):
                lines.append('Changed as you asked: ' + line(row.get('rationale', '')))
            elif row.get('reason'):
                lines.append('Last try: ' + row['reason'])
            if not preview_parts(row, row['changes'], before):
                # Already in the metric: offering it again would apply nothing. Write a different one first.
                row.update(decision='change', retry=True)
                raise FlowError(f"The {row['metric']} change is already in the metric.", decision_move(job))
            row['change_text'] = preview(row, before)
            row['asked_text'] = '\n'.join(lines) + f"\n\nApply this change to {row['metric']}?"
            asked.append({'issue': row['number'], 'header': term(row['title']), 'question': row['asked_text'],
                          'options': [{'label': 'Apply it', 'description': f"{row['metric']} learns your team's word. Its numbers don't change.",
                                       'preview': row['change_text']},
                                      {'label': 'Skip', 'description': f"Leave {row['metric']} as it is."}]})
        job['improve']['asked'] = [r['number'] for r in rows]
        return {'questions': asked}
    if kind == 'workspaces':
        # Where their agent may be, asked before anything is set up (the owner, 2026-12-10: "Found this workspace which may
        # be relevant. Does it look relevant?"). Their own words, such as "I don't have an agent yet", set one up.
        found = job.get('workspace_choices') or []
        if not found:
            raise FlowError('No workspace was found to ask about. Run workspace check.')
        one = len(found) == 1
        opts = [{'id': w['id'], 'label': w['name'][:40],
                 'description': f"{plural(w['agents'], 'agent')}" + (f", created {w['created']}" if w.get('created') else '')}
                for w in found]
        return {'text': 'I looked for your agent in Atlan. ' + ('This workspace may be relevant.' if one else
                'These workspaces may be relevant.'), 'options': opts}
    if kind == 'publish':
        rows = [r for r in issues(job) if r.get('staged') and not r.get('undone') and (r['status'] == 'held' or r.get('kept'))]
        if not rows:
            raise FlowError('No tested change is waiting to be published.')
        names = ' and '.join(dict.fromkeys(r['metric'] for r in rows))
        n = len(rows)
        asked = 'question' if n == 1 else f'{n} questions'
        return {'text': f'Publishing releases the new versions of {names} in Atlan; your agent uses them from then on. Adding '
                f"to its evals also keeps the {asked} you fixed in its eval set, so every later check asks {'it' if n == 1 else 'them'}.",
                'options': [], 'values': {'metrics': names, 'asked': asked}}
    if kind == 'gaps':
        # What went wrong in the agent's runs, on a card of its own; the fixes follow it, one question per issue.
        if not issues(job):
            raise FlowError('No gaps were found in the agent\'s runs.')
        return {'text': summary(job), 'options': []}
    if kind == 'next':
        # The last card: the result, then something to do with it.
        sample = next((r for r in issues(job) if r['status'] == 'held'), None)
        tried = (sample or {}).get('scenario', {}).get('question')
        return {'text': closing(job), 'options': [],
                'values': {'try': f'Try "{tried}" in a fresh chat.' if tried else 'Ask your agent a question here.'}}
    row = next((r for r in issues(job) if open_issue(r)), None)
    if row is None:
        return {'text': closing(job)}
    if row.get('regression') and row['status'] == 'held':
        broke = row['regression']
        said = f"The {term(row['title'])} change fixed its question but broke another: {broke['question']}\nWhy: {broke['why']}"
    else:
        why = row.get('reason') or 'The answer still did not match the expected one.'
        said = f"The {term(row['title'])} change didn't hold.\nWhy: {why}"
    return {'text': said, 'options': [], 'values': {'metric': row['metric']}}


def brief(text, words):
    """Card excerpts are bounded; the side page retains the full evidence."""
    parts = str(text).replace('—', ', ').split()
    return ' '.join(parts[:words]) + ('...' if len(parts) > words else '')


def field_diff(before, after, prefix):
    """Show only changed leaves, including removals, instead of repeating an entire authoring card."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [line for key in sorted(set(before) | set(after))
                for line in field_diff(before.get(key), after.get(key), prefix + '.' + key)]
    if before == after:
        return []
    return ([f'- {prefix}: {json.dumps(before)}'] if before is not None else []) + ([f'+ {prefix}: {json.dumps(after)}'] if after is not None else [])


def reason_context(job):
    """What the reasoning point reads: the issue's run as Atlan holds it, the expected answer, the current definition
    and any earlier result."""
    row = next((r for r in issues(job) if r['status'] == 'proposed' and r.get('decision') == 'change'), None)
    if not row:
        return {}
    run = row.get('linked_run') or {}
    messages = listing(f"agent:/sessions/{run['session_id']}/messages") if run.get('session_id') else []
    definition = copy.deepcopy(metadata(request('get',metric_path(row)))['definition'])
    # The authoring card repeats the definition and can be larger than the reasoning context itself.
    if isinstance(definition.get('extensions', {}).get('metrics_agent'), dict):
        definition['extensions']['metrics_agent'].pop('card', None)
    return {'issue': row['number'], 'metric':row['metric'], 'question':row['scenario']['question'], 'typed': row.get('typed'),
            'expected':row['expected'], 'run':{'question':run.get('question'), 'answer':run.get('answer'),
                   'tool_calls':[call for message in messages for call in message.get('tool_calls') or [] if isinstance(call, dict)]},
            'definition': definition, 'after':row.get('after'),
            'description': metadata(request('get',metric_path(row))).get('description'), 'last_try': row.get('reason'),
            'input': {'metric':row['metric'],'changes':[{'path':'description','value':'<the current description unchanged, then your sentence>'},
                                                        {'path':'examples','value':'<the current examples plus yours>'}],
                      'reasoning':'<the cause and smallest correction>'},
            'contract':'Run improvement revise --issue '+str(row['number'])+' --input -. Each changes item has path and value: description (the current one unchanged, then your sentence) or examples (relative to the definition, never definition.examples). Keep the question and expected answer unchanged. Pass JSON on stdin in a quoted heredoc.'}


def ensure_released(row, appended):
    """Metric appends may publish latest automatically; verify before attempting a release."""
    path = metric_path(row)
    live = request('get', path + '?channel=latest')
    if live.get('version_ordinal') == appended['version_ordinal']:
        return
    request('post', path + '/releases', {'channel': 'latest', 'version_id': appended['version_id']})
    live = request('get', path + '?channel=latest')
    if live.get('version_ordinal') != appended['version_ordinal']:
        raise FlowError('The changed version is not live yet. Check the release before continuing.')


def restore_version(row, ordinal):
    """Released versions are immutable: restore their content in a new release."""
    path = metric_path(row)
    prior = metadata(request('get', path + '/versions/' + str(ordinal)))
    head = request('get', path)
    body = {k: copy.deepcopy(prior[k]) for k in ('display_name', 'description', 'definition') if k in prior}
    if 'definition' not in body:
        raise FlowError('The original metric definition is missing. Restore it before starting over.')
    body['definition']['version'] = int(metadata(head)['definition']['version']) + 1
    appended = request('post', path + '/versions', body, if_match=head['etag'])
    ensure_released(row, appended)


def reset_demo(folder, job):
    """Reset only the demo's changed metrics, and persist ready proposals against their current heads. The prepared
    change is re-seeded from the sample, as `agent prepare` seeds it; the issue's own fields stay as Atlan holds them."""
    templates = fixture(job, 'issues.json')
    for row in issues(job):
        original = row.get('previous_version') or row['proposal']['base_version_ordinal']
        # Only a metric that differs from its original gets it back: restoring an unchanged one wrote an identical new
        # version on every session (codex-6, 2026-12-10).
        prior = metadata(request('get', metric_path(row) + '/versions/' + str(original)))
        current = metadata(request('get', metric_path(row)))
        same = lambda m: (m.get('description'), {k: v for k, v in (m.get('definition') or {}).items() if k != 'version'})
        if same(prior) != same(current):
            restore_version(row, original)
        for key in LOCAL:
            if key not in ('previous_version', 'should', 'should_ids'):   # the trusted answer does not change
                row.pop(key, None)
        template = next((t for t in templates if row['slug'].startswith(t['slug'])), None)
        if template:
            row['changes'] = template['changes']
        row['status'] = 'proposed'
        head = request('get', metric_path(row))
        save_proposal(job, row, proposal_record(job, row, head, row['changes']))
        save_job(folder, job)
    job['improve'].pop('check', None)
    job.pop('improve_fresh', None)
    job.pop('improve_done', None)
    facts(job)
    save_job(folder, job)
