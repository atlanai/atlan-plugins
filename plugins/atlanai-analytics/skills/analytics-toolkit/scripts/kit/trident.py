"""Trident demo actions. Every remote operation passes through request; no issue writes."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from kit.flow import FlowError
from kit.job import load_job, save_job, reply, jobs_dir, project


class APIError(FlowError):
    def __init__(self, status, path):
        self.status = status
        super().__init__(f'Atlan refused {path} (HTTP {status}).')


def request(method, path, body=None, *, key=None, workspace=None, if_match=None):
    """The only network boundary. Never include a credential or response body in errors."""
    if key:
        if path != '/otel/v1/traces':
            raise FlowError('Agent credentials may only send traces.')
        req = Request('https://api.atlan.com' + path, data=json.dumps(body).encode(), method=method.upper(),
                      headers={'Authorization': 'Bearer ' + key, 'X-Atlan-Workspace-Id': workspace,
                               'Content-Type': 'application/json', 'User-Agent': 'atlan-plugin-demo/1.0'})
        try:
            with urlopen(req, timeout=60) as response:
                return json.loads(response.read() or '{}')
        except HTTPError as error:
            raise APIError(error.code, path) from None
    args = ['atlanai', 'auth', 'status'] if path == 'auth' else ['atlanai', 'api', method.lower(), path]
    if if_match:
        args += ['--header', 'If-Match:' + if_match]
    if body is not None:
        args += ['--input', '-']
    proc = subprocess.run(args, input=json.dumps(body) if body is not None else None,
                          capture_output=True, text=True, timeout=120)
    if proc.returncode:
        code = re.search(r'HTTP (\d+)', proc.stderr)
        if path == 'auth' and proc.returncode == 4:
            return proc.stdout or 'state unauthenticated'
        raise APIError(int(code[1]) if code else 0, path)
    return proc.stdout if path == 'auth' else json.loads(proc.stdout or '{}')


def auth_status(text):
    try:
        got = json.loads(text) if isinstance(text, str) else text
    except ValueError:
        got = dict(line.split(None, 1) for line in text.splitlines() if len(line.split(None, 1)) == 2)
    return {k: got.get(k) for k in ('state', 'user', 'org')}


def items(value):
    return value if isinstance(value, list) else value.get('items', [])


def listing(path):
    """First page, as the CLI's list API supports; never treat a conflict as a fresh create."""
    return items(request('get', path))


def session_matches(row, ext):
    """Session lists return registry heads; the stable identity there is source_id."""
    return row.get('source_id') == 'trace/' + ext or row.get('external_session_id') == ext


def fixture(job, name, sample='yard'):
    if sample != 'yard':
        raise FlowError('The improve demo uses the yard sample.')
    path = Path(job['samples']) / sample / 'trident' / name
    return path.read_text() if path.suffix == '.md' else json.loads(path.read_text())


def find_or_create(path, body, workspace):
    found = next((x for x in listing(path) if x.get('name') == body['name'] and x.get('workspace_id') == workspace), None)
    if found:
        return found
    try:
        return request('post', path, body)
    except APIError as error:
        if error.status != 409:
            raise
        found = next((x for x in listing(path) if x.get('name') == body['name'] and x.get('workspace_id') == workspace), None)
        if found:
            return found
        raise FlowError('That name is taken outside the first page. Select its existing workspace or artifact explicitly.') from None


def workspace(name):
    rows = listing('registry:/workspaces')
    found = next((w for w in rows if name in (w['id'], w['name'], w.get('display_name'))), None)
    if found:
        return found
    if name.startswith('workspace_'):
        return request('get', 'registry:/workspaces/' + name)
    return request('post', 'registry:/workspaces', {'name': re.sub('[^a-z0-9]+', '-', name.lower()).strip('-'),
                                                  'display_name': name, 'visibility': 'private'})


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
    body = {'name': 'fixit-job-profit-agent', 'display_name': 'Fixit job profit agent', 'workspace_id': ws,
            'instructions': fixture(job, 'agent.md').replace('{workspace_id}', ws),
            'tools': [{'kind': 'mcp', 'server': 'registry', 'tool': tool}
                      for tool in ('registry__search_artifacts', 'registry__get_artifact')]}
    if not state.get('agent_id'):
        state['agent_id'] = find_or_create('agent:/agents', body, ws)['id']
    state['agent_link'] = 'https://app.atlan.com/agents/' + state['agent_id']
    state['counts'] = {kind: sum(r['kind'] == kind for r in records) for kind in ('metric', 'sql_query')}


def traces(folder, job, state):
    sent = state.setdefault('traces', {})
    agent, ws = state['agent_id'], state['workspace_id']
    key, existing = None, None
    for run in fixture(job, 'runs.json'):
        ext = external_id(agent, run)
        rec = sent.setdefault(ext, {'question': run['question'], 'status': 'pending'})
        if rec['status'] == 'completed':
            continue
        if not rec.get('session_id'):
            if existing is None:
                existing = listing(f'agent:/agents/{agent}/sessions')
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
                    save_job(folder, job)
                    continue
        if not rec.get('otlp_sent'):
            key = key or agent_key(agent)
            request('post', '/otel/v1/traces', otlp(run, ext), key=key, workspace=ws)
            rec['otlp_sent'] = True
            save_job(folder, job)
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
            save_job(folder, job)
        for n, message in enumerate(run['messages'], 1):
            if n <= rec.get('messages_sent', 0):
                continue
            request('post', f"agent:/sessions/{rec['session_id']}/messages", {**message, 'name': f'trace-{ext}-m{n}', 'workspace_id': ws, 'sequence_number': n})
            rec['messages_sent'] = n
            save_job(folder, job)
        rec['status'] = 'completed'
        save_job(folder, job)


def insights(folder, job, state):
    judges = state.setdefault('scorers', {})
    sessions = [x['session_id'] for x in state['traces'].values() if x['status'] == 'completed']
    for spec in fixture(job, 'scorers.json'):
        rec = judges.setdefault(spec['name'], {})
        if not rec.get('id'):
            rec['id'] = find_or_create('/eval/v1/scorers', {**spec, 'workspace_id': state['workspace_id'],
                                                          'agent_id': state['agent_id']}, state['workspace_id'])['id']
            save_job(folder, job)
        path = '/eval/v1/scorers/' + rec['id']
        if 'published' not in rec:
            try:
                request('post', path + '/publish', {})
                rec['published'] = True
            except APIError as error:
                if error.status != 403:
                    raise
                rec.update(published=False, publish_status=403)
            save_job(folder, job)
        if rec['published'] and not rec.get('active'):
            request('post', path + '/live/activate', {'agent_id': state['agent_id'], 'grain': 'session', 'sample_rate': 1})
            rec['active'] = True
        rec['verdicts'] = request('post', path + '/score', {'session_ids': sessions, 'mode': 'test', 'grain': 'session'})
        save_job(folder, job)


def issue_view(issues, scorers):
    return {'label': 'Filed issues', 'preview': False, 'items': issues} if issues else {
        'label': 'What the improvement loop will file', 'preview': True,
        'text': 'Preview. The improvement loop runs daily; turn it on in the agent\'s Improve tab.',
        'insights': scorers}


def summary(state):
    """Keep the action and relay visible; full traces and judgments live in the side page."""
    out = {k: state[k] for k in ('workspace_name', 'agent_link', 'counts', 'scenario') if k in state}
    if 'traces' in state:
        out['traces_completed'] = sum(r.get('status') == 'completed' for r in state['traces'].values())
    if 'issue' in state:
        out['issue'] = {k: v for k, v in state['issue'].items() if k in ('label', 'preview', 'text')}
    for phase in ('before', 'after'):
        if phase in state:
            out[phase] = state[phase]['score_line']
    return out


def execute(folder, verb, name=None, sample='yard', action=None):
    job = load_job(folder)
    if job['picks'].get('demo.setup.pick_demo') != 'improve':
        raise FlowError('Pick Improve an agent you have shipped first.')
    state = job.setdefault('improve', {})
    if verb == 'status':
        job['improve_status'] = True
        state['auth'] = auth_status(request('get', 'auth'))
        job['improve_signed_in'] = state['auth']['state'] == 'authenticated'
    else:
        if not job.get('improve_signed_in'):
            raise FlowError('Run trident status first. Sign in with atlanai auth login or /mcp.')
        prerequisite = {'ship': 'workspace', 'traces': 'ship', 'insights': 'traces', 'issues': 'insights'}.get(verb)
        if prerequisite and not job.get('improve_' + prerequisite):
            raise FlowError(f'Run trident {prerequisite} first.')
        if verb == 'workspace':
            typed = job.get('typed', {}).get('demo.improve.workspace')
            if not name and not typed and job['picks'].get('demo.improve.workspace') == 'existing':
                raise FlowError('Type the workspace name or id on the workspace card.')
            got = workspace(name or typed or 'Fixit agent (demo)')
            state.update(workspace_id=got['id'], workspace_name=got.get('display_name') or got['name'])
        elif verb == 'ship':
            ship(folder, job, state)
            from kit.trident_check import local_context
            local_context(folder, job)
        elif verb == 'traces':
            traces(folder, job, state)
        elif verb == 'insights':
            insights(folder, job, state)
        elif verb == 'issues':
            rows = items(request('get', '/eval/v1/issues?' + urlencode({'workspace_id': state['workspace_id'],
                                                                       'subject_id': state['agent_id']})))
            state['issue'] = issue_view(rows, state['scorers'])
        elif verb == 'check':
            from kit.trident_check import check
            return check(folder, job, action)
        job['improve_' + verb] = True
    save_job(folder, job)
    result = {'status': 'ok', 'improve': summary(state)}
    if verb == 'status' and job.get('improve_signed_in'):
        result['show_first'] = 'Signed in.'
    if verb == 'ship':
        result['show_first'] = f"{state['counts']['metric']} metrics and {state['counts']['sql_query']} saved queries. {state['agent_link']}"
    if verb == 'ship':
        result['side_view'] = project(job['run_dir'], 'view')
    return reply(folder, job, result)
