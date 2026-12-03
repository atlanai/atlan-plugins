"""Validate complete host MCP readbacks and prepare backend-neutral saved-query plans.

This module does not contact Atlan. The parent obtains readbacks with its own MCP
connection and dispatches warehouse plans through an existing read-only tool.
"""
import math
import re
import context_contracts as mine
from context_state import digest

class RetrievalError(ValueError):
    pass


def releases(payload):
    """Normalize complete MCP released-artifact responses without truncating definitions."""
    if not isinstance(payload, dict):
        raise RetrievalError('Supply a workspace and a list of complete MCP artifact responses.')
    workspace = payload.get('workspace_id')
    if not isinstance(workspace, str) or not workspace:
        raise RetrievalError('Supply the selected workspace and fresh released-artifact readbacks.')
    if not isinstance(payload.get('artifacts'), list) or not payload['artifacts']:
        raise RetrievalError('No released artifacts were read back; publication is pending.')
    seen, normalized = set(), []
    for raw in payload['artifacts']:
        if not isinstance(raw, dict) or not isinstance(raw.get('release'), dict) or not isinstance(raw.get('metadata'), dict):
            raise RetrievalError('Supply complete released MCP get_artifact responses, not summaries, search hits or local definitions.')
        release = raw.get('release') or {}
        definition = (raw.get('metadata') or {}).get('definition')
        if (raw.get('is_released') is not True or release.get('is_current') is not True
                or release.get('release_status') != 'released' or not isinstance(definition, dict)):
            raise RetrievalError('Supply complete released MCP get_artifact responses, not summaries, search hits or local definitions.')
        artifact = {**{k: raw.get(k) for k in ('workspace_id', 'id', 'kind', 'name')},
                    **{k: release.get(k) for k in ('release_id', 'version_id', 'channel')},
                    'definition': definition}
        if artifact.get('workspace_id') != workspace or artifact.get('kind') not in ('metric', 'sql_query'):
            raise RetrievalError('Every readback must be a metric or query in the selected workspace.')
        if any(not isinstance(artifact.get(k), str) or not artifact[k] for k in
               ('id', 'name', 'release_id', 'version_id', 'channel')) or not isinstance(artifact.get('definition'), dict):
            raise RetrievalError('Read back a released revision, including its definition and release receipt.')
        if artifact['id'] in seen or raw.get('withdrawn') or raw.get('artifact_status') != 'active' or artifact['definition'].get('review_status') == 'rejected':
            raise RetrievalError('Readbacks contain a duplicate, withdrawn or rejected artifact.')
        check = mine.check_metric if artifact['kind'] == 'metric' else mine.check_query
        errors, _ = check({'name': artifact['name'], 'display_name': raw.get('display_name'),
                           'description': raw.get('description'), 'definition': definition})
        if errors:
            raise RetrievalError('A released definition is incomplete or unsupported. Fetch its complete MCP response and review its schema.')
        seen.add(artifact['id'])
        normalized.append(artifact)
    return normalized


def validate(payload, receipt=None):
    artifacts = releases(payload)
    if receipt is not None:
        if payload['workspace_id'] != receipt['workspace_id']:
            raise RetrievalError('Read back the published workspace before retrieving question context.')
        recorded = {a['id']: a for a in receipt['artifacts']}
        for artifact in artifacts:
            known = recorded.get(artifact['id'])
            if (not known or any(artifact[k] != known[k] for k in ('release_id', 'version_id', 'channel'))
                    or digest(artifact['definition']) != known['definition_hash']):
                raise RetrievalError('Retrieved context differs from the published receipt. Review the release and refresh the receipt.')
    return {'status': 'ok', 'workspace_id': payload['workspace_id'], 'artifacts': artifacts}


def query_plan(request, execution, receipt=None):
    checked = validate(request['readbacks'], receipt)
    query = next((a for a in checked['artifacts'] if a['id'] == request.get('artifact_id')), None)
    if not query or query['kind'] != 'sql_query':
        raise RetrievalError('Select a saved query from these fresh released MCP responses.')
    if not execution or execution.get('kind') not in ('duckdb', 'sqlite', 'warehouse'):
        raise RetrievalError('Select an existing local or read-only warehouse connection.')
    if execution.get('read_only') is False or (execution['kind'] == 'warehouse' and not execution.get('tool')):
        raise RetrievalError('Select the existing read-only warehouse query tool.')
    definition = query['definition']
    if definition['dialect'].lower() != execution.get('dialect', execution['kind']).lower():
        raise RetrievalError('The released SQL dialect differs from the selected connection. Select a matching connection or review a new query revision.')
    sql = definition['sql']
    code = ''.join(text for kind, text in mine.scan(sql) if kind == 'code')
    template = r'\{\{\s*([A-Za-z_][A-Za-z_0-9]*)\s*\}\}'
    names = (set(re.findall(template, code)) | set(re.findall(r'\$([A-Za-z_][A-Za-z_0-9]*)\b', code))
             | set(re.findall(r'(?<!:):([A-Za-z_][A-Za-z_0-9]*)\b', code))
             | set(re.findall(r'%\(([A-Za-z_][A-Za-z_0-9]*)\)s', code)))
    parameters = request.get('parameters', {})
    if not isinstance(parameters, dict) or set(parameters) != names:
        raise RetrievalError('Supply exactly the named parameters in the released SQL.')
    limit = request.get('limit', 100)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise RetrievalError('Use a row limit from 1 to 1000.')
    marker = {'duckdb': '$', 'sqlite': ':'}.get(execution['kind'])
    native = ''.join(re.sub(template, marker + r'\1', text) if kind == 'code' else text
                     for kind, text in mine.scan(sql)) if marker else sql
    used = {'used_release': {k: query[k] for k in ('id', 'name', 'kind', 'release_id', 'version_id', 'channel')},
            'definition_hash': digest(definition), 'workspace_id': checked['workspace_id']}
    style = {'duckdb': 'duckdb_named', 'sqlite': 'sqlite_named'}.get(execution['kind'], 'host_native')
    mode = None
    if execution['kind'] == 'warehouse':
        # The recorded tool decides how the inputs travel: bound apart, written in as checked literals, or held.
        bound = bind_plan(sql, parameters, execution)
        mode = bound['mode']
        if mode == 'held':
            return {'status': 'held', 'retrieval_check': 'passed', 'binding_mode': mode, 'execution': execution,
                    **{k: bound[k] for k in ('parameter', 'reason', 'say')}, **used}
        native, parameters = bound['sql'], bound['parameters']
        style = 'host_native' if mode == 'native' else 'literal'
    return {'status': 'ready', 'retrieval_check': 'passed', 'sql': native,
            'parameters': parameters, 'limit': limit, 'execution': execution,
            'binding_style': style, **({'binding_mode': mode} if mode else {}), **used}

# How a statement's inputs reach a warehouse tool: bound apart from the SQL, written in as a checked literal, or held.
# A warehouse plan used to hand the host SQL with placeholders and its values apart, and say "bind natively", whatever
# the recorded tool could take. A tool whose input is one `sql` string has no way to bind, so the checks wrote the values
# in by hand while answers refused to (the Customer 360 end-to-end run, 2026-11-30): one definition, tested, then never
# answered. `bind_plan` decides once, the same way for both, from what the warehouse record says the tool takes.
#
# - `native`: the tool binds inputs apart from the SQL (`binds: native`, or a record that predates `binds`). The SQL
#   and its values are handed over apart, as before.
# - `typed_literal`: the tool takes finished SQL only (`binds: none`) and every value passes `literal`: an integer, a
#   finite number, or text of letters, digits, `_`, `.` and `-`. Nothing else ever reaches the SQL text.
# - `held`: the tool takes finished SQL only and a value is missing or fails `literal`. Nothing is sent.
#
# Placeholders are replaced in SQL code only, never inside string literals or comments, in every style a released
# definition can carry: `{{name}}`, `:name`, `$name` and `%(name)s`.
BINDS = ('native', 'none')
NAME = r'[A-Za-z_][A-Za-z_0-9]*'
# Text that can sit between single quotes and never end them, start a comment or escape: no quote, no backslash,
# no space, no semicolon. A Salesforce ID, a domain or an ISO date passes; free text does not.
SAFE_TEXT = re.compile(r'[A-Za-z0-9_.\-]{1,128}')
STYLES = (r'\{\{\s*(%s)\s*\}\}', r'(?<![:A-Za-z_0-9]):(%s)\b', r'(?<![$A-Za-z_0-9])\$(%s)\b', r'%%\((%s)\)s')


def placeholders(sql):
    """The input names a statement's SQL code uses, in any placeholder style."""
    code = ''.join(text for kind, text in mine.scan(sql) if kind == 'code')
    return {m for style in STYLES for m in re.findall(style % NAME, code)}


def literal(value):
    """The value as SQL text that cannot change the statement around it, or None when no such text exists."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value) if math.isfinite(value) else None
    if isinstance(value, str) and SAFE_TEXT.fullmatch(value):
        return "'" + value + "'"
    return None


def _substitute(sql, rendered):
    def replace(text):
        for style in STYLES:
            text = re.sub(style % NAME, lambda m: rendered.get(m.group(1), m.group(0)), text)
        return text
    return ''.join(replace(text) if kind == 'code' else text for kind, text in mine.scan(sql))


def bind_plan(sql, parameters, execution):
    """The statement as the recorded warehouse tool takes it.

    Returns `mode` (`native`, `typed_literal` or `held`), the `sql` and `parameters` to send, and for `held` the
    `parameter` that stopped it, a `reason` for the session and a `say` line for the person.
    """
    parameters = parameters if isinstance(parameters, dict) else {}
    names = placeholders(sql)
    binds = (execution or {}).get('binds', 'native')
    if binds != 'none' or not names:
        return {'mode': 'native', 'sql': sql, 'parameters': parameters}
    rendered = {}
    for name in sorted(names):
        value = parameters.get(name)
        text = literal(value)
        if text is None:
            missing = value is None
            return {'mode': 'held', 'parameter': name, 'sql': sql, 'parameters': parameters,
                    'reason': ('No value for %s. The warehouse tool takes finished SQL only, so a value must be given '
                               'before the statement can run.' % name) if missing else
                              ('The value for %s is not an integer, a number, or text of letters, digits, _ . and -. '
                               'The warehouse tool takes finished SQL only, so it cannot be passed safely.' % name),
                    'say': ('This needs a value for %s before it can run.' % name) if missing else
                           ("I haven't run this. Your warehouse tool takes finished SQL only, and I can't safely "
                            'write the value for %s into the query.' % name)}
        rendered[name] = text
    return {'mode': 'typed_literal', 'sql': _substitute(sql, rendered), 'parameters': {}}
