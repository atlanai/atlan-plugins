"""Measure the person's sign-in through the CLI; all remote reads share this replaceable boundary."""
import json
import subprocess
import re
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from kit.flow import FlowError, measure
from kit.job import load_job, reply, save_job


def timed_run(*args, **kwargs):
    try:
        return subprocess.run(*args, **kwargs)
    except subprocess.TimeoutExpired:
        raise FlowError('Atlan Trident timed out. Retry the step.', {'kind':'command','run':'job state'}) from None


def cli(*args):
    """No shell, credentials or login: only the CLI's structured read results."""
    try:
        proc = timed_run(['atlanai', *args], capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        return {'state': 'cli_missing'} if args[:2] == ('auth', 'status') else _failed()
    except subprocess.TimeoutExpired:
        raise FlowError('The Atlan CLI check timed out. Run the check again.') from None
    if proc.returncode == 4 and args[:2] == ('auth', 'status'):
        return {'state': 'signed_out'}
    if proc.returncode:
        try:
            error = json.loads(proc.stdout or '{}')
        except ValueError:
            error = {}
        if error.get('status') in (401, 403, 404):
            raise APIError(error['status'], args[2] if len(args)>2 else 'auth', error.get('field'))
        raise FlowError(f'Atlan CLI command atlanai {args[0]} {args[1]} failed (exit {proc.returncode}). '
                        'The CLI was found; this is a failed read, not a missing installation. Run the check again.')
    try:
        return json.loads(proc.stdout)
    except ValueError:
        raise FlowError('The Atlan CLI returned no readable JSON. Run the check again.') from None


def _failed():
    raise FlowError('The Atlan CLI check failed. Run the check again.')


LOGIN_SECONDS = 180


def login_account(folder):
    """Run the CLI's own sign-in, which opens the browser itself, then measure the fact again: the login's exit is no
    proof. Its output stays here, never in the chat: it can carry the sign-in address. Still signed out (no browser, not
    approved, timed out), the sign-in card is due again with its `retry_text`; with no CLI, the flow's earlier
    prerequisite asks for the CLI first."""
    job = load_job(folder)
    if not any(leads_to(job, qid, job['picks'].get(qid)) == 'account login' for qid in sign_in_cards(job)):
        raise FlowError('Not yet: account login runs only once the person picks to sign in on the sign-in card. '
                        'Run job state for where the job stands.')
    try:
        subprocess.run(['atlanai', 'auth', 'login'], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=LOGIN_SECONDS)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    cards = measure_account(job)
    if not job['signed_in']:
        job['retry'] = cards
    save_job(folder, job)
    return reply(folder, job, {'signed_in': job['signed_in'], 'account': job['account']})


def check_account(folder):
    job = load_job(folder)
    measure_account(job)
    save_job(folder, job)
    return reply(folder, job, {'signed_in': job['signed_in'], 'account': job['account']})


def check_access(folder):
    """`account access` measures the two access facts the journey needs, before anything is written: whether this
    account may create a workspace (its permissions, from whoami), for setup in a new one; and whether it may change the
    workspace the person picked (their role there). Each holds trivially when the journey does not need it.
    Before, creating was assumed until setup was refused, and edit access was read off the agent (2026-12-10)."""
    job = load_job(folder)
    from kit.agent import WRITERS
    workspace = (job.get('improve_workspace') or {}).get('id')
    if workspace:
        measure(job, 'job:workspace_creation_allowed', True)   # nothing to create
        try:
            role = request('get', 'registry:/workspaces/' + workspace + '/members/me').get('role')
        except APIError as error:
            if error.status not in (403, 404):
                raise
            role = None
        measure(job, 'job:workspace_edit_allowed', role in WRITERS)
    else:
        who = cli('api', 'GET', 'registry:/auth/whoami')
        if not isinstance(who, dict) or not isinstance(who.get('permissions'), list):
            raise FlowError('The access check returned no permissions. Run account access again.')
        measure(job, 'job:workspace_creation_allowed', 'workspaces_create' in who['permissions'])
        measure(job, 'job:workspace_edit_allowed', True)   # setup makes the workspace, so it is theirs
    save_job(folder, job)
    return reply(folder, job, {'workspace_creation_allowed': job['workspace_creation_allowed'], 'workspace_edit_allowed': job['workspace_edit_allowed']})


def forget_agent(job):
    """The agent `agent check` found belongs to the account it looked in: another account, or none, looks again."""
    lookup = job.pop('agent_lookup', None) or {}
    if lookup.get('found') and job.get('improve_sample') == lookup.get('sample'):
        job.pop('improve_sample', None)
    for fact in ('job:improve_sample', 'job:demo_workspace', 'job:demo_agent'):
        job.setdefault('measured', {}).pop(fact, None)
    for key in ('demo_workspace', 'improve_workspace', 'demo_agent'):
        job.pop(key, None)
    for task in ('find_workspace', 'find_agent'):
        (job.get('task_details') or {}).pop(task, None)


def measure_account(job):
    """Measure sign-in into the job; returns the cards whose options sign in or check again."""
    result = cli('auth', 'status', '--json', 'state,userID,orgID')
    if not isinstance(result, dict) or 'state' not in result:
        raise FlowError('The account check returned no authentication state.')
    measure(job, 'job:cli_available', result['state'] != 'cli_missing')
    measure(job, 'job:signed_in', result['state'] == 'authenticated')
    identity = {'user': result.get('userID'), 'org': result.get('orgID')}
    if job.get('account') and job['account'] != identity:
        for key in ('improve', 'fixes_applied', 'fixes_tested', 'fixes_decided', 'fixes_proved'):
            job.pop(key, None)
        forget_agent(job)
        job.setdefault('measured', {}).pop('job:improvements_ready', None)
        job['improvements_ready'] = False
    job['account'] = identity
    # A click is not proof of sign-in. A failed recheck makes the same conditional card due again.
    cards = sign_in_cards(job)
    for qid in cards:
        job['picks'].pop(qid, None)
    job.pop('expect', None)
    job.pop('retry', None)
    if not job['signed_in']:
        forget_agent(job)
        job.setdefault('measured', {}).pop('job:improvements_ready', None)
        job['improvements_ready'] = False
        for key in ('agent_checked', 'agent_ready', 'agent'):
            job.pop(key, None)
    return cards


def leads_to(job, qid, option):
    """The command an option of a card runs, or None."""
    found = next((o for o in job['_flow']['questions'][qid].get('options', []) if o.get('id') == option), {})
    return found.get('leads_to', {}).get('run')


def sign_in_cards(job):
    """The cards with an option that signs in or checks sign-in again."""
    return [qid for qid, question in job['_flow']['questions'].items() if not qid.startswith('_')
            and any(o.get('leads_to', {}).get('run') in ('account check', 'account login') for o in question.get('options', []))]


class APIError(FlowError):
    def __init__(self, status, path, field=None):
        self.status = status
        safe = field if isinstance(field, str) and re.fullmatch(r'[a-zA-Z0-9_.\[\]]{1,100}', field) else None
        self.path, self.field = path, safe
        messages = {401: 'Sign in to Atlan Trident, then try again.',
                    403: 'Atlan Trident did not allow this change. Ask the workspace owner for access.',
                    404: 'This item is no longer available in Atlan Trident. Start the demo again.'}
        super().__init__(messages.get(status, 'Atlan Trident could not complete this step. Try again.'))


def request(method, path, body=None, *, key=None, workspace=None, if_match=None):
    """The only network boundary. Never include a credential or response body in errors."""
    # Only a file artifact's body is uploaded; a session message also has `content` (manual test 2026-12-09).
    if body is not None and 'content' in body and path.startswith('registry:/artifacts/file'):
        return upload(path, body, if_match)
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
        except (TimeoutError, URLError):
            raise FlowError('Atlan Trident did not respond. Retry the step.', {'kind':'command','run':'job state'}) from None
    m = re.fullmatch(r'registry:/artifacts/file/(file_[A-Za-z0-9]+)/content', path)
    if m and method == 'get':
        # A file's bytes have no gateway path of their own; the CLI's download reads them (a proposal is JSON).
        return cli('file', 'download', m[1])
    args = ['atlanai', 'auth', 'status'] if path == 'auth' else ['atlanai', 'api', method.lower(), path]
    if if_match:
        args += ['--header', 'If-Match:' + if_match]
    if body is not None:
        args += ['--input', '-']
    proc = timed_run(args, input=json.dumps(body) if body is not None else None,
                          capture_output=True, text=True, timeout=120)
    if proc.returncode:
        code = re.search(r'HTTP (\d+)', proc.stderr)
        if path == 'auth' and proc.returncode == 4:
            return proc.stdout or 'state unauthenticated'
        try:
            detail = json.loads(proc.stdout or '{}')
        except ValueError:
            detail = {}
        raise APIError(int(code[1]) if code else detail.get('status', 0), path, detail.get('field'))
    return proc.stdout if path == 'auth' else json.loads(proc.stdout or '{}')




def upload(path, body, etag=None):
    """Registry content uses multipart. Capture the CLI's bearer in memory, never in argv, logs or job state."""
    import uuid
    if not path.startswith('registry:/artifacts/file'):
        raise FlowError('Proposal uploads target file artifacts only.')
    proc = timed_run(['atlanai', 'auth', 'token'], capture_output=True, text=True, timeout=60)
    if proc.returncode or not proc.stdout.strip():
        raise APIError(401, path)
    token = proc.stdout.strip()
    boundary = 'proposal-' + uuid.uuid4().hex
    meta = {k:v for k,v in body.items() if k != 'content'}
    payload = (f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\nContent-Type: application/json\r\n\r\n'
               + json.dumps(meta) + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="body"; filename="proposal.json"\r\n'
               + 'Content-Type: application/vnd.atlan.improvement+json\r\n\r\n' + body['content'] + f'\r\n--{boundary}--\r\n').encode()
    headers = {'Authorization':'Bearer '+token, 'User-Agent':'atlan-plugin-demo/1.0', 'Content-Type':'multipart/form-data; boundary='+boundary}
    if etag: headers['If-Match'] = etag
    req = Request('https://api.atlan.com/registry/v1/'+path.removeprefix('registry:/'), data=payload, headers=headers, method='POST')
    try:
        with urlopen(req, timeout=60) as response:
            return json.loads(response.read())
    except HTTPError as error:
        try:
            detail = json.loads(error.read())
        except (ValueError, OSError):
            detail = {}
        raise APIError(error.code, path, detail.get('field')) from None
    except (TimeoutError, URLError):
        raise FlowError('Atlan Trident did not respond. Retry the step.', {'kind':'command','run':'job state'}) from None
