"""Validate complete host MCP readbacks and prepare backend-neutral saved-query plans.

This module does not contact Atlan. The parent obtains readbacks with its own MCP
connection and dispatches warehouse plans through an existing read-only tool.
"""
import datetime
import decimal
import hashlib
import json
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
    parameters = request.get('parameters', {})
    if not isinstance(parameters, dict) or not set(parameters) <= names(sql):
        raise RetrievalError('Supply exactly the named parameters in the released SQL.')
    limit = request.get('limit', 100)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise RetrievalError('Use a row limit from 1 to 1000.')
    bound = bind(sql, parameters, declared_types(definition), execution)
    used = {'used_release': {k: query[k] for k in ('id', 'name', 'kind', 'release_id', 'version_id', 'channel')},
            'definition_hash': digest(definition), 'workspace_id': checked['workspace_id']}
    if bound['mode'] == 'missing':
        return {'status': 'needs_input', 'binding_mode': 'missing', 'missing': bound['missing'], 'ask': bound['ask'],
                **used}
    if bound['mode'] == 'held':
        return {'status': 'held', 'binding_mode': 'held', 'input': bound['input'], 'reason': bound['reason'],
                'say': bound['say'], **used}
    return {'status': 'ready', 'retrieval_check': 'passed', 'sql': bound['sql'],
            'parameters': bound['parameters'], 'limit': limit, 'execution': execution,
            'binding_mode': bound['mode'],
            **({'binding_style': {'duckdb': 'duckdb_named', 'sqlite': 'sqlite_named'}[execution['kind']]}
               if execution['kind'] in LOCAL else {}),
            **{k: bound[k] for k in ('bind_field', 'good_to_know') if k in bound}, **used}


# Inputs. How a statement's inputs reach the warehouse: one decision shared by the checks and the answers.
# A warehouse tool that takes bound inputs gets them bound (`native`). A tool that takes finished SQL only gets each
# input written in as a literal from `literal`, and only when the input has a declared type and its value passes that
# type's strict check (`typed_literal`). Anything else is `held`: nothing runs and the person is told why. The model
# never decides this, and no free text is ever written into SQL.
# Placeholders are rewritten only in SQL code, never inside strings, quoted identifiers or comments.

NAME = r'([A-Za-z_][A-Za-z_0-9]*)'
# Every placeholder form a released statement may carry. `:name` skips `::cast` and Snowflake's `col:path`.
FORMS = (r'\{\{\s*' + NAME + r'\s*\}\}', r'(?<![:\w]):' + NAME + r'\b', r'(?<![\w$])\$' + NAME + r'\b',
         r'%\(' + NAME + r'\)s')

# The types an input can be written into SQL as. A string type needs its own pattern: no general string is allowed.
SALESFORCE_ID = re.compile(r'[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?')
TYPES = ('salesforce_id', 'integer', 'number', 'date')
# A definition's declared datatype that is enough on its own; any string needs a type from `TYPES`.
DATATYPES = {'integer': 'integer', 'decimal': 'number', 'number': 'number', 'date': 'date'}
# Input-schema fields a warehouse tool takes bound values in, keyed by name. Only a name-keyed object is used: the
# statement names its placeholders, so a positional list could bind a value to the wrong one.
BIND_FIELDS = ('bindings', 'binds', 'bind_variables', 'parameters', 'params', 'variables')
SQL_FIELDS = ('sql', 'query', 'statement', 'sql_query')
LOCAL = {'duckdb': '$', 'sqlite': ':'}


def names(sql):
    """The named inputs a statement's code uses, in any placeholder form."""
    code = ''.join(text for kind, text in mine.scan(sql or '') if kind == 'code')
    return {n for form in FORMS for n in re.findall(form, code)}


def rewrite(sql, render):
    """`sql` with each placeholder in code replaced by `render(name)`."""
    def one(text):
        for form in FORMS:
            text = re.sub(form, lambda m: render(m.group(1)), text)
        return text
    return ''.join(one(text) if kind == 'code' else text for kind, text in mine.scan(sql))


def declared_types(definition):
    """Each input's type: `extensions.atlan_analytics.parameter_types` first, then a datatype that is enough alone."""
    definition = definition if isinstance(definition, dict) else {}
    declared = (definition.get('source') or {}).get('parameters') if isinstance(definition.get('source'), dict) else None
    declared = declared if isinstance(declared, list) else definition.get('parameters') or []
    types = {}
    for p in declared if isinstance(declared, list) else []:
        if isinstance(p, dict) and isinstance(p.get('name'), str):
            datatype = str(p.get('datatype') or p.get('data_type') or '').lower()
            if datatype in DATATYPES:
                types[p['name']] = DATATYPES[datatype]
    ext = definition.get('extensions') if isinstance(definition.get('extensions'), dict) else {}
    ours = ext.get('atlan_analytics') if isinstance(ext.get('atlan_analytics'), dict) else {}
    named = ours.get('parameter_types') if isinstance(ours.get('parameter_types'), dict) else {}
    types.update({k: v for k, v in named.items() if isinstance(k, str) and isinstance(v, str)})
    return types


def type_errors(definition, declared):
    """Authoring check: every `parameter_types` entry names a declared input and a type from `TYPES`."""
    ext = definition.get('extensions') if isinstance(definition.get('extensions'), dict) else {}
    ours = ext.get('atlan_analytics') if isinstance(ext.get('atlan_analytics'), dict) else {}
    if 'parameter_types' not in ours:
        return []
    named = ours['parameter_types']
    if not isinstance(named, dict):
        return ['extensions.atlan_analytics.parameter_types must map each input name to its type']
    errs = []
    for name, kind in named.items():
        if name not in declared:
            errs.append(f'extensions.atlan_analytics.parameter_types names {name!r}, which is not a declared parameter')
        if kind not in TYPES:
            errs.append(f'extensions.atlan_analytics.parameter_types.{name} must be one of: ' + ', '.join(TYPES))
    return errs


def literal(kind, value):
    """The SQL literal for a value of this type, or None when the value fails the type's check."""
    if kind == 'salesforce_id':
        return "'%s'" % value if isinstance(value, str) and SALESFORCE_ID.fullmatch(value) else None
    if kind == 'integer':
        if isinstance(value, str) and re.fullmatch(r'-?[0-9]{1,18}', value):
            value = int(value)
        if type(value) is not int or abs(value) >= 10 ** 18:
            return None
        return '(%d)' % value if value < 0 else '%d' % value
    if kind == 'number':
        if isinstance(value, str) and re.fullmatch(r'-?[0-9]{1,30}(?:\.[0-9]{1,30})?', value):
            value = decimal.Decimal(value)
        elif type(value) in (int, float):
            value = decimal.Decimal(repr(value)) if type(value) is float else decimal.Decimal(value)
        if not isinstance(value, decimal.Decimal) or not value.is_finite():
            return None
        text = format(value, 'f')
        # A negative value is bracketed: `a -:x` would otherwise read `a --5`, a comment.
        return '(%s)' % text if value < 0 else text
    if kind == 'date':
        if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
            return None
        try:
            datetime.date.fromisoformat(value)
        except ValueError:
            return None
        return "DATE '%s'" % value
    return None


def capability(input_schema):
    """What the warehouse tool takes, from its input schema: `native` with the field bound values go in, or `none`."""
    if not isinstance(input_schema, dict):
        raise ValueError("Give the tool's input schema as a JSON object, as the host describes it.")
    schema = input_schema.get('input_schema', input_schema.get('inputSchema', input_schema))
    props = schema.get('properties') if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not any(isinstance(props.get(f), dict) and props[f].get('type') == 'string'
                                               for f in SQL_FIELDS):
        raise ValueError("The tool's input schema names no SQL field: record the tool that runs one SQL statement.")
    field = next((f for f in BIND_FIELDS if isinstance(props.get(f), dict) and props[f].get('type') == 'object'), None)
    canonical = json.dumps(schema, sort_keys=True, separators=(',', ':')).encode()
    return {'binds': 'native' if field else 'none', **({'bind_field': field} if field else {}),
            'tool_schema_hash': hashlib.sha256(canonical).hexdigest()[:16]}


def _shown(value):
    text = re.sub(r'[\x00-\x1f\x7f]', ' ', str(value))
    return text if len(text) <= 40 else text[:39] + '…'


def ask(missing, types, execution):
    """The one question for inputs the person did not name."""
    if any(types.get(n) == 'salesforce_id' for n in missing):
        # A name is free text: without bound inputs it cannot be looked up safely, so only the ID is asked for.
        return 'Which account? Give its name or Salesforce ID.' if _binds(execution) else \
            'Which account? Give its 18-character Salesforce ID.'
    return 'Which %s should I use?' % ' and '.join(sorted(missing))


def asks_for(definition):
    """What answering this definition asks the person first, in a few words, or None when it needs no input: an
    offered question must not read as if its input were known (a ready question offered "a given customer account"
    and the run filled it from a check's sample, 2026-11-30)."""
    definition = definition if isinstance(definition, dict) else {}
    source = definition.get('source') if isinstance(definition.get('source'), dict) else None
    if source is not None:
        needed = {p['name'] for p in source.get('parameters') or []
                  if isinstance(p, dict) and isinstance(p.get('name'), str) and p.get('default') is None}
    else:
        needed = names(definition.get('sql') or '')
    if not needed:
        return None
    types = declared_types(definition)
    return 'asks which account first' if any(types.get(n) == 'salesforce_id' for n in needed) else \
        'asks for %s first' % ' and '.join(sorted(needed))


def _binds(execution):
    execution = execution or {}
    return execution.get('kind') in LOCAL or (execution.get('binds') == 'native' and bool(execution.get('bind_field')))


def bind(sql, parameters, types, execution):
    """The binding decision for one statement.

    Returns `mode` and what the host sends: `no_inputs` and `native` keep the values apart (`parameters`, and for a
    warehouse `bind_field`); `typed_literal` returns finished SQL; `held` returns `reason` and `say`; `missing`
    returns `missing` and `ask`. Nothing here contacts a warehouse.
    """
    parameters = parameters if isinstance(parameters, dict) else {}
    needed = names(sql)
    missing = sorted(n for n in needed if parameters.get(n) is None)
    if missing:
        return {'mode': 'missing', 'missing': missing, 'ask': ask(missing, types, execution)}
    values = {n: parameters[n] for n in sorted(needed)}
    if not needed:
        return {'mode': 'no_inputs', 'sql': sql, 'parameters': {}}
    execution = execution or {}
    if execution.get('kind') in LOCAL:
        return {'mode': 'native', 'sql': rewrite(sql, lambda n: LOCAL[execution['kind']] + n), 'parameters': values}
    if _binds(execution):
        return {'mode': 'native', 'sql': rewrite(sql, lambda n: ':' + n), 'parameters': values,
                'bind_field': execution['bind_field']}
    rendered = {}
    for name in sorted(needed):
        kind = types.get(name)
        if kind not in TYPES:
            return _held(name, None, 'input %s has no declared type, so I can\'t check its value.' % name)
        rendered[name] = literal(kind, values[name])
        if rendered[name] is None:
            return _held(name, kind, 'I can\'t safely write "%s" into the query.' % _shown(values[name]))
    kinds = {types[n] for n in needed}
    return {'mode': 'typed_literal', 'sql': rewrite(sql, lambda n: rendered.get(n, n)), 'parameters': values,
            'good_to_know': 'Your warehouse tool takes finished SQL only, so I wrote '
                            + ('the account ID into the query after checking it\'s a valid Salesforce ID.'
                               if kinds == {'salesforce_id'} else
                               'the inputs into the query after checking each one\'s type.')}


def _held(name, kind, why):
    step = ('give me an 18-character Salesforce ID, or ask your Atlan admin to let the warehouse tool take query inputs.'
            if kind == 'salesforce_id' else 'ask your Atlan admin to let the warehouse tool take query inputs.')
    return {'mode': 'held', 'input': name,
            'reason': 'Your warehouse tool takes finished SQL only, and ' + why,
            'say': "I haven't run this. Your warehouse tool takes finished SQL only, and " + why + '\nNext: ' + step}
