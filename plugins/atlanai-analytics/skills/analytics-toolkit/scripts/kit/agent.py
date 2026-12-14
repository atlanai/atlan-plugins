"""Prepare missing demo agent context and recorded runs, reusing existing artifacts."""
import json
from pathlib import Path
from urllib.parse import urlencode

from kit import account
from kit.flow import FlowError, measure
from kit.job import guard, load_job, reply, save_job
from kit.source import on_offer, manifest
from kit.account import request, APIError
from kit.job import jobs_dir, project
import hashlib
import os
import re
from datetime import datetime


def listing(path, **query):
    """Read every visible page; a refused or malformed read is never an empty list."""
    rows, offset, seen = [], 0, set()
    seen_ids = set()
    while True:
        paging = {} if path.endswith('/traces') else {'offset': offset}
        result = account.cli('api', 'GET', path + '?' + urlencode({**query, 'limit': 100, **paging}))
        if not isinstance(result, dict) or not isinstance(result.get('items'), list):
            raise FlowError('The readiness check returned no readable list. Run improvement check again.')
        items = result['items']
        ids = {r.get('id') for r in items if r.get('id')}
        if ids and ids <= seen_ids:
            raise FlowError('The list repeated a page. Check pagination before preparing anything.')
        seen_ids.update(ids)
        rows.extend(items)
        page = result.get('page') or {}
        cursor = page.get('next_cursor')
        if cursor:
            if cursor in seen:
                raise FlowError('The readiness check repeated a page. Run improvement check again.')
            seen.add(cursor)
            query['cursor'] = cursor
        elif path.endswith('/traces') or len(items) < 100 or (page.get('total') is not None and len(rows) >= page['total']):
            return rows
        else:
            offset += len(items)


def session_matches(row, ext):
    """Session lists return registry heads; the stable identity there is source_id."""
    return row.get('source_id') == 'trace/' + ext or row.get('external_session_id') == ext


def improve_samples(job):
    return {row['id']: manifest(job['samples'], row['id'])['improve']
            for row in on_offer(job['samples'], 'improve')}


WRITERS = ('owner', 'admin', 'builder', 'editor')


def writable(workspace_id):
    try:
        role = request('get', 'registry:/workspaces/' + workspace_id + '/members/me').get('role')
    except APIError as error:
        if error.status not in (403, 404):
            raise
        return False
    return role in WRITERS


def relevant_workspaces(job):
    """Workspaces that may hold the person's agent: active, ones they can write to, and named like a sample's demo workspace (its
    demo workspace first, then the newest), at most 3, each with how many agents it holds."""
    samples = improve_samples(job)
    words = {config['workspace_name'].split()[0].lower() for config in samples.values()}
    exact = {config['workspace_name'] for config in samples.values()}
    found = [w for w in listing('registry:/workspaces') if w.get('workspace_status', 'active') == 'active'
             and any(word in (str(w.get('display_name')) + ' ' + str(w.get('name'))).lower() for word in words)]
    found.sort(key=lambda w: ((w.get('display_name') or w.get('name')) not in exact, -(datetime.fromisoformat(
        str(w.get('created_at') or '1970-01-01').replace('Z', '+00:00')).timestamp())))
    found = [w for w in found if writable(w['id'])][:3]
    agents = listing('agent:/agents') if found else []
    return [{'id': w['id'], 'name': w.get('display_name') or w['name'],
             'agents': sum(a.get('workspace_id') == w['id'] for a in agents),
             'created': str(w.get('created_at') or '')[:10]} for w in found]


def workspace_check(folder):
    """`workspace check` measures job:demo_workspace: where the agent to improve lives, settled before any agent is
    looked for (the owner, 2026-12-10). Workspaces that may hold it are offered on a card; a pick there is that workspace,
    and "No, set up a demo agent" or their own words ("I don't have an agent yet") set one up. With none to offer,
    setup follows with no card. The sample is the one named, else the first on offer."""
    job = load_job(folder)
    guard(job, 'workspace check')
    samples = improve_samples(job)
    named = job.get('improve_sample') if job.get('improve_sample') in samples else None
    if not named and len(samples) == 1:
        named = next(iter(samples))
    card = next((qid for qid, q in job['_flow']['questions'].items() if isinstance(q, dict)
                 and q.get('composed_by') == {'helper': 'improvement', 'kind': 'workspaces'}), None)
    pick = job['picks'].get(card) if card else None
    details = job.setdefault('task_details', {})
    chosen = next((w for w in job.get('workspace_choices') or [] if w['id'] == pick), None)
    if pick is None:
        job['workspace_choices'] = relevant_workspaces(job)
    if chosen:
        job.update(improve_workspace={'id': chosen['id'], 'name': chosen['name']}, demo_workspace=named or True)
        details['find_workspace'] = chosen['name']
    elif pick is not None or not job['workspace_choices']:
        # None of theirs: the demo's agent is set up in a workspace of its own.
        job.update(improve_workspace=None, demo_workspace=named or None)
        details['find_workspace'] = 'none of yours; setting one up' if pick is not None else 'none found; setting one up'
    else:
        job.update(improve_workspace=None, demo_workspace=None)   # the card asks
    if named:
        job['improve_sample'] = named
    job.setdefault('measured', {})['job:demo_workspace'] = True
    save_job(folder, job)
    return reply(folder, job, {'workspace': (job.get('improve_workspace') or {}).get('name'),
                               'offered': [w['name'] for w in job.get('workspace_choices') or []] if pick is None else None})


def demo_agents(job):
    """The demo agents of this account: (sample id, its improve config, the agent, its workspace), read from Atlan.
    Only active workspaces count: Atlan keeps an archived one's name and agents. With a demo workspace chosen, only
    the agents in it."""
    workspaces = {w['id']: w for w in listing('registry:/workspaces') if w.get('workspace_status', 'active') == 'active'}
    chosen = (job.get('improve_workspace') or {}).get('id')
    if chosen:
        workspaces = {k: v for k, v in workspaces.items() if k == chosen}
    found = []
    for agent in listing('agent:/agents'):
        name = agent.get('display_name') or agent.get('name')
        for sid, config in improve_samples(job).items():
            ws = workspaces.get(agent.get('workspace_id'))
            if name == config['agent_name'] and ws and (ws.get('display_name') or ws.get('name')) == config['workspace_name']:
                found.append((sid, config, agent, ws))
    return found


def check(folder):
    """`agent check` measures job:demo_agent: the demo agent inside the demo workspace `workspace check` chose. Found,
    it is the agent to improve and the fact holds. None found (or no workspace yet), the fact is false and setup
    follows, in that workspace."""
    job = load_job(folder)
    guard(job, 'agent check')
    named = job.get('improve_sample') if job.get('improve_sample') in improve_samples(job) else None
    found = [row for row in demo_agents(job) if named in (None, row[0])] if job.get('improve_workspace') else []
    if found:
        sid, _, agent, ws = found[0]
        name = agent.get('display_name') or agent.get('name')
        job['improve_sample'] = sid
        job['agent_lookup'] = {'found': True, 'sample': sid, 'agent_id': agent['id'], 'agent_name': name,
                               'workspace_id': ws['id']}
    else:
        name = None
        if not named:
            job.pop('improve_sample', None)
        job['agent_lookup'] = {'found': False}
    job['demo_agent'] = bool(name)
    job.setdefault('measured', {})['job:demo_agent'] = True
    job.setdefault('task_details', {})['find_agent'] = f'found {name}' if name else 'setting it up'
    save_job(folder, job)
    result = {'found': name}
    if not name:   # setup comes next and takes minutes: the line before it (codex-9, 2026-12-10: it came from
        from kit.improvement import setting_up   # improvement check, which no longer runs before setup)
        result['show_first'] = setting_up(job)
    return reply(folder, job, result)


def agent_url(agent, workspace=None):
    """The agent's page in Atlan, as the closing links it."""
    return f'https://app.atlan.com/agent/{agent}' + (f'?ws={workspace}' if workspace else '')


def sample_config(job):
    config = improve_samples(job).get(job.get('improve_sample'))
    if not config:
        raise FlowError('Choose a supported improve sample first.')
    return config


def fixture(job, name, sample=None):
    sample = sample or job.get('improve_sample')
    if sample not in improve_samples(job):
        raise FlowError('Choose a supported improve sample first.')
    path = Path(job['samples']) / sample / 'trident' / name
    return path.read_text() if path.suffix == '.md' else json.loads(path.read_text())


def in_workspace(path, workspace):
    """The listing's filter by workspace. The agent API takes `workspace_id` and refuses the registry's
    `filter[workspace_id][eq]` with a 400 (manual test 2026-12-09: setup stopped at creating the agent)."""
    return {'workspace_id': workspace} if path.startswith('agent:') else {'filter[workspace_id][eq]': workspace}


def find_or_create(path, body, workspace):
    found = next((x for x in listing(path, **in_workspace(path, workspace)) if x.get('name') == body['name'] and x.get('workspace_id') == workspace), None)
    if found:
        return found
    try:
        return request('post', path, body)
    except APIError as error:
        if error.status != 409:
            raise
        found = next((x for x in listing(path, **in_workspace(path, workspace)) if x.get('name') == body['name'] and x.get('workspace_id') == workspace), None)
        if found:
            return found
        raise FlowError('That name is already taken but its artifact is not readable. Select an accessible demo workspace.') from None


def workspace(name, new=False):
    """The workspace by id or name; with `new`, always a new one: "No, set up a demo agent" said "in a new workspace" and
    reused an active one of the same name (review, 2026-12-10). Atlan keeps an archived one's name, so a taken name
    gets a suffix."""
    rows = listing('registry:/workspaces')
    active = [w for w in rows if w.get('workspace_status', 'active') == 'active']
    found = next((w for w in active if name in (w['id'], w['name'], w.get('display_name'))), None)
    if found and not new:
        return found
    if name.startswith('workspace_'):
        return request('get', 'registry:/workspaces/' + name)
    slug = re.sub('[^a-z0-9]+', '-', name.lower()).strip('-')
    body = {'name': slug, 'display_name': name, 'visibility': 'private'}
    if slug not in {w.get('name') for w in rows} and not found:
        try:
            return request('post', 'registry:/workspaces', body)
        except APIError as error:
            if error.status != 409:
                raise
    return request('post', 'registry:/workspaces', {**body, 'name': slug + '-' + os.urandom(3).hex()})


def external_id(agent, run):
    return hashlib.sha256((agent + ':' + run['id']).encode()).hexdigest()[:32]


def attributes(values):
    return [{'key': k, 'value': {'intValue': str(v)} if isinstance(v, int) else {'stringValue': str(v)}}
            for k, v in values.items()]


def otlp(run, ext):
    """Deterministic span IDs and recorded timestamps make replay safe across retries."""
    end = int(datetime.fromisoformat(run['ts']).timestamp() * 1_000_000_000)
    start = end - int(run['latency_s'] * 1_000_000_000)
    count = sum(len(m.get('tool_calls', [])) for m in run['messages']) + 2
    step = max(1, (end - start) // (count + 1))
    sid = lambda n: hashlib.sha256(f'{ext}:{n}'.encode()).hexdigest()[:16]
    def span(n, name, attrs):
        return {'traceId': ext, 'spanId': sid(n), **({'parentSpanId': sid(0)} if n else {}),
                'name': name, 'kind': 1, 'startTimeUnixNano': str(start + n * step if n else start),
                'endTimeUnixNano': str(min(end, start + (n + 1) * step - 1) if n else end),
                'attributes': attributes({'session.id': ext, **attrs}), 'status': {'code': 1}}
    spans = [span(0, 'analytics-ask', {'atlan.span.type': 'task', 'session.id': ext,
             'atlan.input': run['question'], 'atlan.output': run['answer'], 'atlan.trace.status': 'completed'})]
    results = {m.get('tool_call_id'): m.get('content') for m in run['messages'] if m['message_role'] == 'tool'}
    for message in run['messages']:
        for call in message.get('tool_calls', []):
            spans.append(span(len(spans), call['name'], {'atlan.span.type': 'tool', 'gen_ai.tool.name': call['name'],
                         'gen_ai.tool.call.id': call['id'], 'gen_ai.tool.call.arguments': json.dumps(call['arguments']),
                         'gen_ai.tool.call.result': results.get(call['id'], ''),
                         'atlan.input': json.dumps(call['arguments']), 'atlan.output': results.get(call['id'], '')}))
    spans.append(span(len(spans), 'answer', {'atlan.span.type': 'llm', 'gen_ai.request.model': run['model'],
                 'gen_ai.usage.input_tokens': run['usage']['input_tokens'],
                 'gen_ai.usage.output_tokens': run['usage']['output_tokens'], 'atlan.output': run['answer'],
                 'gen_ai.input.messages': json.dumps([{'role': 'user', 'content': run['question']}]),
                 'gen_ai.output.messages': json.dumps([{'role': 'assistant', 'content': run['answer']}])}))
    return {'resourceSpans': [{'resource': {'attributes': attributes({'service.name': 'claude-code'})},
                              'scopeSpans': [{'scope': {'name': 'atlan-analytics-demo'}, 'spans': spans}]}]}


def agent_key(agent):
    if not re.fullmatch(r'agent_[a-zA-Z0-9]+', agent):
        raise FlowError('Invalid agent identity.')
    path = Path.home() / '.config' / 'atlan-plugin' / 'agents' / (agent + '.json')
    if path.is_symlink():
        raise FlowError('The agent credential file must not be a link.')
    if path.exists():
        path.chmod(0o600)
        return json.loads(path.read_text())['api_key']
    got = request('post', f'agent:/agents/{agent}/identity/rotate', {'credential_kind': 'api_key'})
    key = got.get('api_key') or (got.get('credential') or {}).get('api_key')
    if not isinstance(key, str) or not key:
        raise FlowError('Atlan returned no agent API key.')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump({'api_key': key}, stream)
    return key


def ship(folder, job, state):
    ws = state['workspace_id']
    records = fixture(job, 'context.json')
    saved = state.setdefault('artifacts', {})
    for row in records:
        label = row['kind'] + ':' + row['name']
        if label not in saved:
            got = find_or_create('registry:/artifacts/' + row['kind'], {**{k: v for k, v in row.items() if k != 'kind'}, 'workspace_id': ws}, ws)
            saved[label] = got['id']
            save_job(folder, job)
    config = sample_config(job)
    body = {'name': config['agent_slug'], 'display_name': config['agent_name'], 'workspace_id': ws,
            'instructions': fixture(job, 'agent.md').replace('{workspace_id}', ws),
            'tools': [{'kind': 'mcp', 'server': 'registry', 'tool': tool}
                      for tool in ('registry__search_artifacts', 'registry__get_artifact')]}
    if not state.get('agent_id'):
        state['agent_id'] = find_or_create('agent:/agents', body, ws)['id']
    state['agent_link'] = agent_url(state['agent_id'], state.get('workspace_id'))
    state['counts'] = {kind: sum(r['kind'] == kind for r in records) for kind in ('metric', 'sql_query')}


def traces(folder, job, state):
    """Each recorded run as the agent's trace and session, the runs side by side: one after another, nine runs held setup
    for minutes. A run's messages go in order; the job file is written under a lock."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock
    sent = state.setdefault('traces', {})
    agent, ws = state['agent_id'], state['workspace_id']
    runs = [r for r in fixture(job, 'runs.json')
            if sent.setdefault(external_id(agent, r), {'question': r['question'], 'status': 'pending'})['status'] != 'completed']
    if not runs:
        return
    existing = listing(f'agent:/agents/{agent}/sessions') if any(not sent[external_id(agent, r)].get('session_id') for r in runs) else []
    key = agent_key(agent) if any(not sent[external_id(agent, r)].get('otlp_sent') for r in runs) else None
    lock = Lock()

    def saved():
        with lock:
            save_job(folder, job)

    def send(run):
        ext = external_id(agent, run)
        rec = sent[ext]
        if not rec.get('session_id'):
            prior = next((s for s in existing if session_matches(s, ext)), None)
            if prior:
                messages = listing(f"agent:/sessions/{prior['id']}/messages")
                sequences = {m.get('sequence_number') for m in messages}
                complete = 0
                while complete + 1 in sequences:
                    complete += 1
                rec.update(session_id=prior['id'], otlp_sent=True, messages_sent=complete)
                if complete >= len(run['messages']):
                    rec['status'] = 'completed'
                    saved()
                    return
        if not rec.get('otlp_sent'):
            request('post', '/otel/v1/traces', otlp(run, ext), key=key, workspace=ws)
            rec['otlp_sent'] = True
            saved()
        if not rec.get('session_id'):
            try:
                session = request('post', 'agent:/sessions', {'subject_kind': 'agent', 'subject_id': agent,
                    'workspace_id': ws, 'external_session_id': ext, 'source_id': 'trace/' + ext,
                    'name': 'trace-' + ext, 'session_status': 'completed'})
            except APIError as error:
                if error.status != 409:
                    raise
                session = next((s for s in listing(f'agent:/agents/{agent}/sessions')
                                if session_matches(s, ext)), None)
                if not session:
                    raise FlowError('The trace identity conflicts but no matching session is visible. Check access to this agent before resuming.') from None
            rec['session_id'] = session['id']
            saved()
        for n, message in enumerate(run['messages'], 1):
            if n <= rec.get('messages_sent', 0):
                continue
            request('post', f"agent:/sessions/{rec['session_id']}/messages", {**message, 'name': f'trace-{ext}-m{n}', 'workspace_id': ws, 'sequence_number': n})
            rec['messages_sent'] = n
            saved()
        rec['status'] = 'completed'
        saved()

    with ThreadPoolExecutor(max_workers=len(runs)) as pool:
        for done in [pool.submit(send, run) for run in runs]:
            done.result()   # the first failure stops setup with its own error; a rerun resumes from what was sent
    saved()




def prepare(folder, sample):
    job = load_job(folder)
    guard(job, 'agent prepare')
    if sample not in improve_samples(job):
        job.pop('improve_sample', None)
        save_job(folder, job)
        raise FlowError('This sample is coming soon. Choose a supported sample.',
                        {'kind':'command','run':'job state'})
    if job.get('improve_sample') != sample:
        raise FlowError('Choose the sample on its card first.')
    state = job.setdefault('improve', {})
    if not state.get('workspace_id'):
        try:   # the demo workspace `workspace check` chose, else a new one
            picked = (job.get('improve_workspace') or {}).get('id')
            ws = workspace(picked) if picked else workspace(sample_config(job)['workspace_name'], new=True)
        except APIError as error:
            if error.status != 403:
                raise
            # A refused create measures the fact: this account cannot create the demo's workspace. Its card says so
            # and offers a retry; a bare refusal stopped the job with "Ask the workspace owner" for a workspace that
            # did not exist (manual test, service-account key with a builder seat, 2026-12-09).
            measure(job, 'job:workspace_creation_allowed', False)
            save_job(folder, job)
            raise FlowError("Your Atlan account can't create workspaces in Atlan Trident.",
                            {'kind': 'command', 'run': 'job state'}) from None
        state.update(workspace_id=ws['id'], workspace_name=ws.get('display_name', ws['name']))
        save_job(folder, job)
    ship(folder, job, state)
    traces(folder, job, state)
    from kit.improvement import prepare_issues, check_improvements
    prepare_issues(folder, job)
    from kit.regress import publish_baseline
    publish_baseline(folder, job)
    return check_improvements(folder, prepared=True)
