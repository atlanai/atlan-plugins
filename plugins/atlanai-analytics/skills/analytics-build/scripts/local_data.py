"""Bounded DuckDB or SQLite execution in a child process; no installs, uploads or repository code.

SQLite needs only the Python standard library; DuckDB needs an existing approved runtime with
DuckDB. Host sandboxing is still required
for hostile SQL; engine settings are defense in depth, not an OS security boundary.
"""
import datetime
import decimal
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import layout
import locked_runtime


class DataError(ValueError):
    pass


class ParameterError(DataError):
    """The request names other parameters than its SQL binds: nothing ran."""


# Project paths, here so project and local_prepare share them without importing each other.
def safe_path(path, root=None):
    p = Path(path).expanduser().absolute()
    if layout.linked(p):
        raise DataError('Use an ordinary local path without symlinks.')
    if root and not p.resolve().is_relative_to(Path(root).resolve()):
        raise DataError('The selected file is outside this project.')
    return p.resolve()


def file_hash(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


# Bounded analytical SQL. Unknown functions require review rather than inheriting
# the privileges of arbitrary table functions or database-defined macros.
FUNCTIONS = set(('sum avg count min max coalesce nullif abs round floor ceil ceiling '
                 'upper lower trim ltrim rtrim length substring substr replace concat '
                 'cast try_cast date_trunc date_part extract strftime strptime '
                 'datediff date_diff date_add greatest least ifnull isnan isfinite '
                 'row_number rank dense_rank lag lead first_value last_value '
                 'sqrt power median quantile_cont quantile_disc stddev_pop stddev_samp '
                 'variance var_pop var_samp count_if bool_and bool_or instr position '
                 'as in over filter partition by from where and or not select with '
                 'join union all intersect except using lateral '
                 'exists values grouping rollup cube on having qualify '
                 'decimal numeric varchar char bigint integer smallint').split())


# SQLite reports LIKE as a call to like() and has its own date functions; same review bar.
SQLITE_FUNCTIONS = FUNCTIONS | {'like', 'date', 'datetime', 'julianday', 'iif', 'group_concat'}


def check_functions(sql, allowed=FUNCTIONS):
    from context_contracts import scan
    code = ''.join(text if kind == 'code' else text[1:-1] if kind == 'ident' else ' '
                   for kind, text in scan(sql))
    # CTE column declarations are names, not calls. Mask only the declaration
    # occurrence, never every occurrence of its alias (which could hide a macro).
    code = re.sub(r'(\bwith\s+(?:recursive\s+)?|,)\s*([A-Za-z_][A-Za-z_0-9]*)\s*'
                  r'\(\s*[A-Za-z_][A-Za-z_0-9]*(?:\s*,\s*[A-Za-z_][A-Za-z_0-9]*)*\s*\)'
                  r'\s*(?=as\s+(?:(?:not\s+)?materialized\s+)?\()',
                  lambda m: m[1] + ' cte_columns ', code, flags=re.I)
    calls = set(re.findall(r'([A-Za-z_][A-Za-z_0-9]*)\s*\(', code.lower()))
    if calls - allowed:
        raise DataError('SQL uses an unsupported function. Use reviewed analytical functions and base tables.')
    return calls


KINDS = {'.duckdb': 'duckdb', '.sqlite': 'sqlite', '.sqlite3': 'sqlite', '.db': 'sqlite'}


def regular_file(path):
    p = Path(path).expanduser().absolute()
    if layout.linked(p) or not p.is_file():
        raise DataError('Select an existing regular database file; no database was created.')
    if p.suffix.lower() not in KINDS:
        raise DataError('Select a .duckdb or .sqlite database file.')
    return p


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def statement_fields(sql, parameters):
    # Bindings as `call` sends them to the worker, so a failure and its retry share one `sql_hash`.
    parameters = parameters or {}
    return {'sql': sql, **({'parameters': parameters} if parameters else {}),
            'sql_hash': fingerprint({'sql': sql, 'parameters': parameters})}


def call(binding, operation, sql=None, parameters=None, limit=100, timeout=20):
    """The parent enforces a wall-clock bound even if the engine cannot interrupt SQL."""
    regular_file(binding['path'])
    if not 1 <= limit <= 1000 or not 0 < timeout <= 60:
        raise DataError('Use a row limit from 1 to 1000 and a timeout at most 60 seconds.')
    request = {'binding': binding, 'operation': operation, 'sql': sql,
               'parameters': parameters or {}, 'limit': limit}
    return _call_worker(binding, request, timeout)


def call_batch(binding, queries, timeout=20):
    """Run up to three independently checked statements within one total worker deadline.

    Engine connections and safety checks remain per statement. Results are not cached:
    an external process can change a local database between checks.
    """
    regular_file(binding['path'])
    _batch_queries(queries)
    if not 0 < timeout <= 60:
        raise DataError('Use a total batch timeout at most 60 seconds.')
    result = _call_worker(binding, {'binding': binding, 'operation': 'batch', 'queries': queries}, timeout)
    return result['results']


def _batch_queries(queries):
    if not isinstance(queries, list) or not 1 <= len(queries) <= 3:
        raise DataError('Supply between one and three bounded query checks.')
    for query in queries:
        if not isinstance(query, dict) or set(query) - {'sql', 'parameters', 'limit'}:
            raise DataError('Each query check accepts only SQL, parameters and a row limit.')
        if not isinstance(query.get('sql'), str) or len(query['sql']) > 200_000:
            raise DataError('Supply one bounded SELECT statement per query check.')
        if type(query.get('limit', 100)) is not int or not 1 <= query.get('limit', 100) <= 1000:
            raise DataError('Use a row limit from 1 to 1000 for each query check.')
        if not isinstance(query.get('parameters', {}), dict):
            raise DataError('Use named parameter bindings for each query check.')


def worker_command(script, database):
    """SQLite needs only Python. Use a matching local DuckDB if present or start the locked worker."""
    local = [sys.executable, '-I', '-B', str(script), '--worker']
    if Path(database).suffix.lower() != '.duckdb':
        return local, None
    from importlib import metadata
    import sysconfig

    # -I excludes user site packages and the caller's PYTHONPATH.
    paths = {sysconfig.get_path(key) for key in ('purelib', 'platlib')}
    if any(dist.version == '1.5.6' for dist in metadata.distributions(name='duckdb', path=list(paths))):
        return local, None
    try:
        return locked_runtime.command(Path(script), ['--worker'], ['duckdb']), locked_runtime.environment()
    except ValueError as exc:
        raise DataError(str(exc)) from None


def _call_worker(binding, request, timeout):
    command, env = worker_command(__file__, binding['path'])
    try:
        proc = subprocess.run(command, env=env,
                              input=json.dumps(request), text=True, capture_output=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        raise DataError('Query timed out. Narrow the query or its data scope.') from None
    except OSError:
        raise DataError(locked_runtime.failure()) from None
    if proc.returncode and env is not None:
        raise DataError(locked_runtime.failure(proc.stderr, features=["duckdb"]))
    if proc.returncode or len(proc.stdout) > 4_000_000:
        raise DataError('Local execution failed or exceeded the result limit. Narrow the query.')
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        raise DataError('Local execution did not return a supported result.') from None
    if result.get('status') != 'ok':
        error = ParameterError if result.get('error') == 'parameters' else DataError
        raise error(result.get('message', 'Local execution failed.'))
    return result


def _value(value):
    if isinstance(value, (decimal.Decimal, datetime.date, datetime.time)):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        raise DataError('The result contains a non-finite number.')
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, str) and len(value) > 100_000:
            raise DataError('A result cell exceeds the limit; select smaller values.')
        return value
    raise DataError('The result has a nested or binary value; select scalar columns.')


def engine_names(sql, schema):
    """The metrics engine names a SQLite table DB.SCHEMA.TABLE with the file's schema as its
    database (`site.site.projects`); the file is attached as that schema, so read the name as
    `site.projects`. Only code changes, never a string literal; the authorizer still checks scope."""
    from context_contracts import scan
    name = re.escape(schema)
    doubled = re.compile(r'(?<![\w."])("?)' + name + r'\1\s*\.\s*("?)(' + name + r')\2\s*\.', re.I)
    parts, run = [], ''
    for kind, text in scan(sql):
        if kind in ('code', 'ident'):
            run += text
            continue
        parts += [doubled.sub(lambda m: m.group(2) + m.group(3) + m.group(2) + '.', run), text]
        run = ''
    return ''.join(parts) + doubled.sub(lambda m: m.group(2) + m.group(3) + m.group(2) + '.', run)


def sqlite_worker(request):
    import sqlite3
    binding = request['binding']
    path = regular_file(binding['path'])
    # One file is one schema; attaching it under that name keeps schema.table references.
    schema = binding.get('schema') or path.stem
    if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', schema) or schema.lower() in ('main', 'temp'):
        raise DataError('Use a simple schema name for the SQLite file.')
    con = sqlite3.connect(':memory:', uri=True)
    try:
        con.execute('ATTACH ? AS "' + schema + '"', ('file:' + str(path) + '?mode=ro',))
        rows = con.execute('SELECT name FROM "' + schema + '".sqlite_master WHERE type = \'table\' '
                           'AND name NOT LIKE \'sqlite_%\' ORDER BY name').fetchall()
        columns = [{'catalog': None, 'schema': schema, 'table': t, 'column': c[1], 'type': c[2] or 'ANY'}
                   for (t,) in rows
                   for c in con.execute('SELECT * FROM pragma_table_info(?, ?)', (t, schema))]
        schema_hash = fingerprint(columns)
        tables = sorted({schema + '.' + c['table'] for c in columns})
        if request['operation'] == 'inspect':
            return {'status': 'ok', 'kind': 'sqlite', 'version': sqlite3.sqlite_version, 'schema': schema,
                    'tables': tables, 'columns': columns, 'schema_hash': schema_hash}
        if request['operation'] != 'execute':
            raise DataError('Unsupported local data operation.')
        if schema_hash != binding.get('schema_hash'):
            raise DataError('Database schema changed. Inspect and rebind before answering.')
        selected = set(binding.get('tables', []))
        if not selected or not selected <= set(tables):
            raise DataError('Select existing schema-qualified base tables before executing SQL.')
        sql = request['sql']
        if not isinstance(sql, str) or len(sql) > 200_000:
            raise DataError('Supply one bounded SELECT statement.')
        from context_contracts import scan
        code = ''.join(text if kind == 'code' else ' ' for kind, text in scan(sql))
        if not re.match(r'\s*(select|with)\b', code, re.I) or ';' in code.rstrip().rstrip(';'):
            raise DataError('Only one SELECT or WITH query is allowed.')
        parameters = request.get('parameters') or {}
        named = set(re.findall(r'(?<!:):([A-Za-z_][A-Za-z_0-9]*)\b', code))
        if not isinstance(parameters, dict) or named != set(parameters):
            raise ParameterError('Supply exactly the named SQL parameters using :name bindings: '
                                 + (', '.join(sorted(named)) or 'none') + '.')
        check_functions(sql, SQLITE_FUNCTIONS)
        # The engine's authorizer is the scope check: it sees every table read and function
        # call after parsing, so a write, ATTACH, PRAGMA or out-of-scope table is refused.
        allowed = {(schema.lower(), t.split('.', 1)[1].lower()) for t in selected}
        def authorize(action, arg1, arg2, database, trigger):
            if action == sqlite3.SQLITE_SELECT or action == sqlite3.SQLITE_RECURSIVE:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ:
                return sqlite3.SQLITE_OK if ((database or '').lower(), arg1.lower()) in allowed else sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_FUNCTION:
                return sqlite3.SQLITE_OK if arg2.lower() in SQLITE_FUNCTIONS else sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_DENY
        con.set_authorizer(authorize)
        started = time.monotonic()
        try:
            cursor = con.execute(engine_names(sql, schema), parameters)
        except sqlite3.DatabaseError as exc:
            if 'not authorized' in str(exc):
                raise DataError('Query tables or functions are outside the selected scope. Use schema-qualified base tables.') from None
            raise
        result_columns = [{'name': c[0], 'type': None} for c in cursor.description]
        rows = cursor.fetchmany(request['limit'] + 1)
        return {'status': 'ok', 'query_id': 'local_' + uuid.uuid4().hex,
                **statement_fields(sql, parameters),
                'schema_hash': schema_hash, 'columns': result_columns,
                'rows': [[_value(v) for v in row] for row in rows[:request['limit']]],
                'truncated': len(rows) > request['limit'],
                'duration_ms': round((time.monotonic() - started) * 1000, 3)}
    except DataError:
        raise
    except Exception as exc:
        raise DataError('SQLite could not complete the query (' + type(exc).__name__ +
                        '). Check SQL, bindings and supported functions.') from None
    finally:
        con.close()


def worker(request):
    if request.get('operation') == 'batch':
        _batch_queries(request.get('queries'))
        # Re-enter the existing engine path for every statement. A later failure
        # refuses the whole batch; earlier successes never mark a metric checked.
        results = [worker({'binding': request['binding'], 'operation': 'execute',
                           'sql': query['sql'], 'parameters': query.get('parameters', {}),
                           'limit': query.get('limit', 100)}) for query in request['queries']]
        return {'status': 'ok', 'results': results}
    if KINDS[regular_file(request['binding']['path']).suffix.lower()] == 'sqlite':
        return sqlite_worker(request)
    try:
        import duckdb
    except ImportError:
        raise DataError(locked_runtime.failure()) from None
    binding = request['binding']
    path = regular_file(binding['path'])
    config = {'enable_external_access': 'false', 'autoload_known_extensions': 'false',
              'autoinstall_known_extensions': 'false', 'allow_community_extensions': 'false',
              'threads': '1', 'memory_limit': '256MB', 'max_temp_directory_size': '0B',
              'python_enable_replacements': 'false'}
    try:
        with duckdb.connect(str(path), read_only=True, config=config) as con:
            con.execute('SET lock_configuration = true')
            columns = con.execute("""SELECT table_catalog, table_schema, table_name, column_name, data_type
                FROM information_schema.columns
                WHERE (table_catalog, table_schema, table_name) IN
                  (SELECT table_catalog, table_schema, table_name FROM information_schema.tables
                   WHERE table_type = 'BASE TABLE')
                ORDER BY table_catalog, table_schema, table_name, ordinal_position""").fetchall()
            schema = [{'catalog': r[0], 'schema': r[1], 'table': r[2], 'column': r[3], 'type': r[4]}
                      for r in columns]
            schema_hash = fingerprint(schema)
            tables = sorted({r[1] + '.' + r[2] for r in columns})
            if request['operation'] == 'inspect':
                return {'status': 'ok', 'kind': 'duckdb', 'version': duckdb.__version__,
                        'tables': tables, 'columns': schema, 'schema_hash': schema_hash}
            if request['operation'] != 'execute':
                raise DataError('Unsupported local data operation.')
            if schema_hash != binding.get('schema_hash'):
                raise DataError('Database schema changed. Inspect and rebind before answering.')
            selected = set(binding.get('tables', []))
            if not selected or not selected <= set(tables):
                raise DataError('Select existing schema-qualified base tables before executing SQL.')
            sql = request['sql']
            if not isinstance(sql, str) or len(sql) > 200_000:
                raise DataError('Supply one bounded SELECT statement.')
            statements = con.extract_statements(sql)
            if len(statements) != 1 or str(statements[0].type) != 'StatementType.SELECT':
                raise DataError('Only one SELECT or WITH query is allowed.')
            parameters = request.get('parameters') or {}
            named = set(statements[0].named_parameters)
            if not isinstance(parameters, dict) or named != set(parameters):
                raise ParameterError('Supply exactly the named SQL parameters using $name bindings: '
                                     + (', '.join(sorted(named)) or 'none') + '.')
            calls = check_functions(sql)
            custom = {r[0].lower() for r in con.execute(
                'SELECT function_name FROM duckdb_functions() WHERE NOT internal').fetchall()}
            if calls & custom:
                raise DataError('Database-defined functions require separate review.')
            # Qualified references avoid resolving the same table name in a different schema.
            allowed = {(r[1], r[2]) for r in columns if r[1] + '.' + r[2] in selected}
            allowed.update((r[0], r[1], r[2]) for r in columns if r[1] + '.' + r[2] in selected)
            # get_table_names cannot bind parameters. Analyze a NULL-only copy;
            # the actual query below still uses the original SQL and bound values.
            from context_contracts import scan
            scope_sql = ''.join(re.sub(r'\$[A-Za-z_0-9]+\b', 'NULL', text) if kind == 'code' else text
                                for kind, text in scan(sql))
            def parts(name):
                ident = r'"(?:[^"]|"")*"|[^.\s"]+'
                match = re.fullmatch(r'(' + '(?:' + ident + r')(?:\.(?:' + ident + r')){0,2})'
                                     r'(?:\s+AS\s+(?:' + ident + r'))?', name, re.I)
                if not match:
                    raise DataError('A table reference is outside the supported qualified-name format.')
                return tuple(p[1:-1].replace('""', '"') if p.startswith('"') else p
                             for p in re.findall(r'"(?:[^"]|"")*"|[^.]+', match[1]))
            referenced = {parts(n) for n in con.get_table_names(scope_sql, qualified=True)}
            # DuckDB folds ASCII identifier case, including quoted identifiers.
            fold = lambda part: part.translate(str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'))
            allowed = {tuple(fold(p) for p in name) for name in allowed}
            referenced = {tuple(fold(p) for p in name) for name in referenced}
            if not referenced <= allowed:
                raise DataError('Query tables are outside the selected scope. Use schema-qualified base tables.')
            started = time.monotonic()
            cursor = con.execute(sql, parameters)
            result_columns = [{'name': c[0], 'type': str(c[1])} for c in cursor.description]
            rows = cursor.fetchmany(request['limit'] + 1)
            return {'status': 'ok', 'query_id': 'local_' + uuid.uuid4().hex,
                    **statement_fields(sql, parameters),
                    'schema_hash': schema_hash, 'columns': result_columns,
                    'rows': [[_value(v) for v in row] for row in rows[:request['limit']]],
                    'truncated': len(rows) > request['limit'],
                    'duration_ms': round((time.monotonic() - started) * 1000, 3)}
    except DataError:
        raise
    except Exception as exc:
        # Engine diagnostics can include SQL literals and private paths.
        raise DataError('DuckDB could not complete the query (' + type(exc).__name__ +
                        '). Check SQL, bindings, database locks and supported functions.') from None


if __name__ == '__main__':
    try:
        if sys.argv[1:] != ['--worker']:
            raise DataError('Use the project helper to select a database and execute a query.')
        result = worker(json.loads(sys.stdin.read(1_000_000)))
    except (ValueError, KeyError, TypeError) as exc:
        result = {'status': 'blocked', 'message': str(exc) if isinstance(exc, DataError)
                  else 'Invalid local execution request.',
                  **({'error': 'parameters'} if isinstance(exc, ParameterError) else {})}
    print(json.dumps(result, allow_nan=False))
