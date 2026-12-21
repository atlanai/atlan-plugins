"""Project setup, source preservation and real read-only DuckDB query contracts."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / 'plugins/atlanai-analytics/skills/analytics-build/scripts'
sys.path.insert(0, str(SCRIPTS))
from project import Project
import local_data
import context_contracts as mine
from trident.powerbi_file import inspect_file, measure_type

HAS_DUCKDB = importlib.util.find_spec('duckdb') is not None


def execute_cli(run, raw, stdin=False, full=False):
    path = run.root / 'request.json'
    if not stdin:
        path.write_text(raw, encoding='utf-8')
    proc = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'), '--run-dir', str(run.root),
                           *(['--full'] if full else []), 'execute', '-' if stdin else str(path)], input=raw if stdin else None,
                          capture_output=True, text=True)
    if proc.stderr:
        raise AssertionError(proc.stderr)
    return proc.returncode, json.loads(proc.stdout)


def sql_hash(query):
    payload = {'sql': query['sql'], 'parameters': query.get('parameters', {})}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def model():
    return {'model': {'tables': [{'name': 'WORK', 'columns': [
        {'name': 'cost', 'dataType': 'decimal'}, {'name': 'kind', 'dataType': 'string'}],
        'measures': [{'name': 'Cost', 'expression': 'SUM(WORK[cost])'},
                     {'name': 'Rows', 'expression': 'COUNTROWS(WORK)'},
                     {'name': 'Rework', 'expression': 'CALCULATE(SUM(WORK[cost]), WORK[kind] = "rework")'},
                     {'name': 'Unknown', 'expression': 'MEDIANX(WORK, WORK[cost])', 'formatString': '$0.00'}],
        'partitions': [{'name': 'rows', 'mode': 'import',
                        'source': {'type': 'm', 'expression': 'let Source = "source evidence" in Source'}}]}]}}


def readbacks(sql='SELECT SUM(cost) AS value FROM site.work'):
    return {'workspace_id': 'workspace_example', 'artifacts': [{
        'workspace_id': 'workspace_example', 'id': 'sql_query_example', 'kind': 'sql_query',
        'name': 'work-total', 'display_name': 'Work total', 'artifact_status': 'active', 'is_released': True,
        'release': {'release_id': 'rel_example', 'version_id': 'ver_example',
                    'channel': 'latest', 'release_status': 'released', 'is_current': True},
        'metadata': {'definition': {'spec_version': '1.0-draft.1',
            'question': 'What is the total cost?', 'dialect': 'duckdb', 'sql': sql}}}]}


class LocalProject(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.estate = self.root / 'estate'; self.estate.mkdir()
        self.run = Project(self.estate / '.atlan-analytics' / 'example')

    def seed(self):
        (self.estate / 'model.bim').write_text(json.dumps(model()))
        with zipfile.ZipFile(self.estate / 'report.pbit', 'w') as z:
            z.writestr('DataModelSchema', json.dumps(model()))
            z.writestr('Report/Layout', json.dumps({'sections': [{'name': 'page'}]}))
        history = self.estate / 'history'; history.mkdir()
        (history / 'queries.jsonl').write_text('\n'.join(json.dumps({
            'sql': q, 'exec': 4, 'users': 2}) for q in (
                'SELECT SUM(cost) FROM site.work',
                "SELECT kind, SUM(cost) FROM site.work GROUP BY kind")))

    def test_a_run_started_on_one_file_widens_to_its_folder_until_the_build_starts(self):
        # A watched dashboard run read its workbook alone into a run, then surveyed the folder for the past queries and the
        # database: refused as "another source", it started a fresh run and told the person so.
        from project import ProjectError
        self.seed()
        with patch.dict('os.environ', {'PATH': ''}):
            self.run.survey(self.estate / 'report.pbit')
            wider = self.run.survey(self.estate)
        self.assertEqual(len(wider['sources']), 3)
        self.assertEqual(self.run.current()['source_root'], str(self.estate))
        other = self.root / 'other'; other.mkdir()
        with self.assertRaises(ProjectError):
            self.run.survey(other)
        late = Project(self.estate / '.atlan-analytics' / 'late')
        with patch.dict('os.environ', {'PATH': ''}):
            late.survey(self.estate / 'report.pbit')
        (late.root / 'engine-config.json').write_text('{}')
        with self.assertRaises(ProjectError, msg='once the build has started, its source stays'):
            late.survey(self.estate)

    def test_combined_survey_pairs_sidecar_and_preserves_unresolved_measures(self):
        self.seed()
        (self.estate / '.env').write_text('must not read')
        (self.estate / 'credentials.json').write_text('must not read')
        (self.estate / 'linked.bim').symlink_to(self.estate / 'model.bim')
        (self.estate / 'load.py').write_text('raise RuntimeError("must not execute")')
        with patch.dict('os.environ', {'PATH': ''}):
            result = self.run.survey(self.estate)
        self.assertEqual(len(result['sources']), 3)
        bim = next(s for s in result['sources'] if s['path'] == 'model.bim')
        self.assertEqual(bim['status'], 'model_sidecar')
        pbit = next(s for s in result['sources'] if s['path'] == 'report.pbit')
        inv = json.loads((self.run.context / (pbit['source_id'] + '.json')).read_text())
        self.assertEqual(len(inv['partitions']), 1)
        self.assertEqual(inv['partitions'][0]['table'], 'WORK')
        self.assertEqual(len(inv['power_query']), 1)
        self.assertEqual([m['resolved_datatype'] for m in inv['measures']],
                         ['decimal', 'integer', 'decimal', None])

    def test_binary_pbix_without_uv_keeps_report_pages_and_reports_the_missing_reader(self):
        from dashboard_errors import public_error
        source = self.estate / 'report.pbix'
        with zipfile.ZipFile(source, 'w') as archive:
            archive.writestr('DataModel', b'binary marker')
            archive.writestr('Report/Layout', json.dumps({'sections': [{'name': 'Overview'}]}))
        with patch.dict('os.environ', {'PATH': ''}):
            inventory = inspect_file(source, allow_report_only=True)
            with self.assertRaises(ValueError) as caught:
                inspect_file(source)
        self.assertFalse(inventory['model_metadata_available'])
        self.assertEqual(inventory['pages'][0]['name'], 'Overview')
        self.assertEqual(public_error(caught.exception)['code'], 'decoder_missing')
        self.assertIn('uv on PATH', public_error(caught.exception)['message'])
        self.assertEqual(inventory['binary_status'], 'launcher_missing')
        self.assertIsNone(inventory['decoder'])

    def test_binary_failure_codes_retain_only_safe_setup_guidance(self):
        from dashboard_errors import public_error
        from trident.powerbi_file import locked_runtime
        source = self.estate / 'report.pbix'
        source.write_bytes(b'input')
        for status, expected in [('project_incomplete', 'decoder_incomplete'),
                                 ('runtime_start_failed', 'decoder_start_failed'),
                                 ('runtime_network', 'decoder_start_failed'),
                                 ('binary_decode_failed', 'decode_failed'), (None, 'linked_model_required')]:
            def run(cmd, **kwargs):
                Path(cmd[-1]).write_text(json.dumps({'model_metadata_available': False, 'binary_status': status,
                                                    'next_step': 'private reader message'}))
                return subprocess.CompletedProcess(cmd, 0, stderr='private diagnostic')
            with self.subTest(status=status), patch('trident.powerbi_file.subprocess.run', side_effect=run), \
                    self.assertRaises(ValueError) as caught:
                inspect_file(source)
            problem = public_error(caught.exception)
            self.assertEqual(problem['code'], expected)
            self.assertNotIn('private', str(caught.exception) + json.dumps(problem))
            if status == 'runtime_network':
                self.assertIn('Power BI files (.pbix). Type /analytics-agent:setup,', problem['next_action'])
                self.assertIn('Power BI files (.pbix). Type /analytics-agent:setup,', str(caught.exception))
            elif status in locked_runtime.FAILURES:
                self.assertEqual(problem['next_action'], locked_runtime.FAILURES[status])

    def test_jsonl_intake_preserves_rows_for_the_engine(self):
        self.seed(); self.run.survey(self.estate)
        result = self.run.history()
        self.assertEqual(result['intake']['rows_read'], 2)
        self.assertEqual(len(mine.read_jsonl(result['history'])), 2)
        self.assertFalse((self.run.context / 'shapes.jsonl').exists())
        self.assertEqual(mine._records({'SQL': 'SELECT 1', 'EXEC': 2})[0]['EXEC'], 2)
        self.assertEqual(mine._records({'content': [{'type': 'text', 'text': '{"sql":"SELECT 2"}'}]})[0]['sql'], 'SELECT 2')

    def test_history_only_and_model_only_need_no_other_source(self):
        (self.estate / 'model.bim').write_text(json.dumps(model()))
        self.run.survey(self.estate)
        self.assertEqual(self.run.history()['status'], 'not_available')
        (self.estate / 'querylog.jsonl').write_text('{"sql":"SELECT COUNT(*) FROM site.work"}\n')
        self.run.survey(self.estate)
        self.assertEqual(self.run.history()['intake']['rows_read'], 1)

    def test_changed_source_invalidates_publication(self):
        self.seed(); self.run.survey(self.estate); self.run.publication(readbacks())
        p = self.estate / 'history/queries.jsonl'
        p.write_text(p.read_text() + '\n{"sql":"SELECT 2"}')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.run.history()
        self.assertTrue(self.run.survey(self.estate)['context_changed'])
        self.assertNotIn('publication', self.run.current())

    def test_release_receipt_requires_complete_correct_workspace_readbacks(self):
        self.run.survey(self.estate)
        for field in ('release', 'metadata', 'is_released'):
            payload = readbacks(); payload['artifacts'][0].pop(field)
            with self.assertRaises(ValueError): self.run.publication(payload)
        payload = readbacks(); payload['artifacts'][0]['workspace_id'] = 'workspace_other'
        with self.assertRaises(ValueError): self.run.publication(payload)

    def test_retrieval_rejects_drafts_changes_and_wrong_workspace(self):
        self.run.survey(self.estate); self.run.publication(readbacks())
        for change in ({'release': {**readbacks()['artifacts'][0]['release'], 'release_id': 'rel_changed'}},
                       {'withdrawn': True}, {'id': 'sql_query_other'}):
            payload = readbacks(); payload['artifacts'][0].update(change)
            with self.assertRaises(ValueError): self.run.retrieved(payload)
        with self.assertRaises(ValueError): self.run.retrieved(readbacks('SELECT 999'))
        payload = readbacks(); payload['workspace_id'] = 'workspace_other'
        with self.assertRaises(ValueError): self.run.retrieved(payload)
        restarted = Project(self.run.root)
        self.assertNotIn('definition', restarted.current()['publication']['artifacts'][0])
        self.assertEqual(restarted.retrieved(readbacks())['artifacts'][0]['definition']['sql'],
                         readbacks()['artifacts'][0]['metadata']['definition']['sql'])

    def test_summarized_or_unreleased_mcp_definitions_are_refused(self):
        self.run.survey(self.estate)
        payload = readbacks(); artifact = payload['artifacts'][0]
        artifact['definition'] = artifact.pop('metadata')['definition']
        with self.assertRaisesRegex(ValueError, 'complete released MCP'): self.run.publication(payload)
        payload = readbacks(); payload['artifacts'][0]['metadata']['definition'].pop('spec_version')
        with self.assertRaisesRegex(ValueError, 'incomplete'): self.run.publication(payload)
        for field, value in [('is_current', False), ('release_status', 'withdrawn')]:
            payload = readbacks(); payload['artifacts'][0]['release'][field] = value
            with self.assertRaises(ValueError): self.run.publication(payload)

    def test_full_readback_preserves_optional_definition_evidence(self):
        self.run.survey(self.estate)
        payload = readbacks()
        definition = payload['artifacts'][0]['metadata']['definition']
        definition.update(usage_note='Synthetic source evidence', extensions={'example': {'revision': 1}})
        self.run.publication(payload)
        self.assertEqual(self.run.retrieved(payload)['artifacts'][0]['definition'], definition)
        changed = copy.deepcopy(payload)
        changed['artifacts'][0]['metadata']['definition']['extensions']['example']['revision'] = 2
        with self.assertRaisesRegex(ValueError, 'differs'): self.run.retrieved(changed)

    def test_changed_root_and_outside_database_are_refused(self):
        self.run.survey(self.estate)
        with self.assertRaises(ValueError): self.run.survey(self.root)
        with self.assertRaises(ValueError): self.run.bind(self.root / 'elsewhere.duckdb')

    def test_context_symlinks_cannot_redirect_outputs(self):
        outside = self.root / 'outside'; outside.mkdir()
        self.run.context.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError): self.run.survey(self.estate)
        self.assertEqual(list(outside.iterdir()), [])

    def test_cli_survey_works_with_isolated_python(self):
        self.seed()
        result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'),
                                 '--run-dir', str(self.run.root), 'survey', str(self.estate)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'ok')

    def test_cli_says_why_a_preparation_is_refused(self):
        self.seed()
        (self.estate / 'work.csv').write_text('kind,cost\nbuild,20.50\n')
        source = next(s for s in self.run.survey(self.estate)['sources'] if s['path'] == 'work.csv')
        request = self.estate.parent / 'request.json'
        request.write_text(json.dumps({'database': str(self.estate.parent / 'site.sqlite'),
                                       'tables': [{'source_id': source['source_id'], 'table': 'site.work'}]}))
        result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'),
                                 '--run-dir', str(self.run.root), 'prepare', str(request)],
                                capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout)['message'], 'The selected file is outside this project.')

    def test_cli_says_how_to_select_a_definition(self):
        self.seed()
        self.run.survey(self.estate)
        result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root),
                                 'journey', 'select', '--focus', 'Gross Sales'], capture_output=True, text=True)
        message = json.loads(result.stdout)['message']
        self.assertIn("No saved definition has the id 'Gross Sales'", message)
        self.assertIn('metric:<name>', message)
        self.assertIn('Saved: none yet', message)

    def test_a_name_resolves_only_to_one_saved_id(self):
        import metric_preview
        ids = ['metric:Gross Margin', 'sql_query:Gross Margin', 'metric:Late Jobs']
        self.assertEqual(metric_preview.resolve_id('late-jobs', ids), 'metric:Late Jobs')
        self.assertEqual(metric_preview.resolve_id('metric:gross-margin', ids), 'metric:Gross Margin')
        self.assertEqual(metric_preview.resolve_id('gross-margin', ids, 'sql_query'), 'sql_query:Gross Margin')
        self.assertIsNone(metric_preview.resolve_id('gross margin', ids))
        named = ['metric:Gross Margin', 'sql_query:gross-margin']
        self.assertEqual(metric_preview.resolve_id('Gross Margin', named), 'metric:Gross Margin')
        self.assertEqual(metric_preview.resolve_id('gross-margin', named), 'sql_query:gross-margin')
        self.assertIsNone(metric_preview.resolve_id('GROSS MARGIN', named))
        self.assertIsNone(metric_preview.resolve_id('Late', ids))
        self.assertIsNone(metric_preview.resolve_id('', ids))
        self.assertEqual(metric_preview.resolve_id('Margin: net', ['metric:Margin: Net']), 'metric:Margin: Net')

    def test_function_guard_blocks_dynamic_external_and_quoted_names(self):
        for q in ("SELECT * FROM query('select 1')", "SELECT * FROM read_csv('file.csv')",
                  'SELECT * FROM "query_table"($name)', 'SELECT custom_macro(cost) FROM site.work'):
            with self.assertRaises(local_data.DataError): local_data.check_functions(q)
        local_data.check_functions("SELECT SUM(cost), 'read_csv(' FROM site.work WHERE kind IN ('a')")
        local_data.check_functions('SELECT n.c FROM site.work w JOIN (SELECT kind, COUNT(*) AS c '
                                   'FROM site.work GROUP BY kind) n ON n.kind = w.kind UNION ALL (SELECT 1)')


@unittest.skipUnless(HAS_DUCKDB, 'Use an existing approved DuckDB runtime for integration tests.')
class DuckDBFlow(unittest.TestCase):
    def setUp(self):
        LocalProject.setUp(self)
        import duckdb
        self.database = self.estate / 'warehouse.duckdb'
        with duckdb.connect(str(self.database)) as con:
            con.execute('CREATE SCHEMA site')
            con.execute('CREATE TABLE site.work (kind VARCHAR, cost DECIMAL(12,2), day DATE)')
            con.execute("INSERT INTO site.work VALUES ('rework', 12.50, DATE '2026-01-01'), ('build', 20, DATE '2026-01-02'), ('rework', 2.25, DATE '2026-01-03')")
            con.execute('CREATE TABLE site.other AS SELECT 99 AS value')
            con.execute('CREATE VIEW site.hidden AS SELECT * FROM site.other')
            con.execute('CREATE MACRO secret_total() AS (SELECT SUM(value) FROM site.other)')
        self.run.survey(self.estate)
        self.run.bind(self.database, ['site.work'])

    def preparation(self):
        data = self.estate / 'work.csv'
        data.write_text('kind,cost\nbuild,20.50\nrework,14.25\n')
        result = self.run.survey(self.estate)
        source = next(s for s in result['sources'] if s['path'] == 'work.csv')
        return {'database': 'prepared.duckdb', 'tables': [
            {'source_id': source['source_id'], 'table': 'site.work'}]}

    def test_cold_csv_preparation_then_read_only_binding(self):
        result = self.run.prepare(self.preparation())
        self.assertEqual(result['tables'][0]['rows'], 2)
        self.assertEqual(result['types'], 'inferred_from_csv')
        self.run.bind(result['database'])
        answer = self.run.execute({'sql': 'SELECT SUM(cost) FROM site.work'})
        self.assertEqual(float(answer['rows'][0][0]), 34.75)
        self.assertEqual((self.estate / 'prepared.duckdb').stat().st_mode & 0o777, 0o600)

    def test_preparation_never_replaces_existing_database(self):
        request = self.preparation()
        request['database'] = self.database.name
        original = self.database.read_bytes()
        with self.assertRaisesRegex(ValueError, 'never replaced'):
            self.run.prepare(request)
        self.assertEqual(self.database.read_bytes(), original)

    def test_preparation_rejects_changed_unselected_and_unsafe_inputs(self):
        request = self.preparation()
        for bad in ({'source_id': 'unknown'}, {'table': 'site.work; DROP SCHEMA site'},
                    {'table': 'work'}):
            payload = copy.deepcopy(request); payload['tables'][0].update(bad)
            with self.assertRaises(ValueError): self.run.prepare(payload)
        payload = copy.deepcopy(request); payload['database'] = '../outside.duckdb'
        with self.assertRaises(ValueError): self.run.prepare(payload)
        (self.estate / 'work.csv').write_text('kind,cost\nchanged,99\n')
        with self.assertRaisesRegex(ValueError, 'changed'): self.run.prepare(request)
        self.assertFalse((self.estate / 'prepared.duckdb').exists())

    def test_preparation_rejects_symlinks_and_duplicate_table_names(self):
        request = self.preparation()
        path = self.estate / 'work.csv'
        path.unlink(); path.symlink_to(self.root / 'outside.csv')
        with self.assertRaises(ValueError): self.run.prepare(request)
        path.unlink(); path.write_text('kind,cost\nbuild,20.50\nrework,14.25\n')
        request['tables'].append({**request['tables'][0], 'table': 'SITE.WORK'})
        with self.assertRaisesRegex(ValueError, 'distinct'): self.run.prepare(request)

    def test_preparation_failure_leaves_no_destination(self):
        request = self.preparation()
        with patch('local_prepare.subprocess.run', side_effect=subprocess.TimeoutExpired('worker', 60)):
            with self.assertRaisesRegex(ValueError, 'timed out'): self.run.prepare(request)
        self.assertFalse((self.estate / 'prepared.duckdb').exists())
        self.assertFalse(list(self.estate.glob('.atlan-prepare-*')))

    def test_native_parameter_binding_executes_exact_value(self):
        query = {'sql': 'SELECT SUM(cost) AS value FROM site.work WHERE kind=$p0', 'parameters': {'p0': 'rework'}}
        code, answer = execute_cli(self.run, json.dumps(query))
        self.assertEqual(code, 0, answer)
        self.assertEqual(answer['rows'], [['14.75']])
        self.assertTrue(answer['columns'][0]['type'].startswith('DECIMAL'))
        self.assertEqual((answer['sql'], answer['parameters'], answer['sql_hash']),
                         (query['sql'], query['parameters'], sql_hash(query)))

    def test_publish_readback_restart_retrieve_fresh_answer(self):
        # The Atlan Trident transport is a test double; DuckDB execution is real.
        remote = readbacks()
        self.assertEqual(self.run.execute({'sql': remote['artifacts'][0]['metadata']['definition']['sql']})['rows'], [['34.75']])
        self.run.publication(copy.deepcopy(remote))
        restarted = Project(self.run.root)
        current = restarted.retrieved(copy.deepcopy(remote))
        query = current['artifacts'][0]['definition']['sql']
        self.assertEqual(restarted.execute({'sql': query})['rows'], [['34.75']])
        import duckdb
        with duckdb.connect(str(self.database)) as con:
            con.execute("INSERT INTO site.work VALUES ('build', 10, DATE '2026-01-04')")
        self.assertEqual(restarted.execute({'sql': query})['rows'], [['44.75']])

    def test_answer_checks_release_and_runs_its_sql_in_one_operation(self):
        remote = readbacks("SELECT SUM(cost) AS value FROM site.work WHERE kind={{kind}}")
        remote['artifacts'][0]['metadata']['definition']['parameters'] = [
            {'name': 'kind', 'data_type': 'string', 'description': 'Selected work kind'}]
        self.run.publication(remote)
        request = {'readbacks': remote, 'artifact_id': 'sql_query_example', 'parameters': {'kind': 'rework'}}
        result = self.run.answer(request)
        self.assertEqual(result['rows'], [['14.75']])
        self.assertEqual(result['retrieval_check'], 'passed')
        self.assertIn('$kind', result['sql'])
        self.assertEqual(result['used_release']['release_id'], 'rel_example')
        request['readbacks'] = copy.deepcopy(remote)
        request['readbacks']['artifacts'][0]['metadata']['definition']['sql'] = 'SELECT 999'
        with self.assertRaises(ValueError): self.run.answer(request)
        request['readbacks'] = remote; request['artifact_id'] = 'sql_query_other'
        with self.assertRaises(ValueError): self.run.answer(request)

    def test_answer_does_not_substitute_templates_inside_literals(self):
        remote = readbacks("SELECT '{{not_a_parameter}}' AS value")
        self.run.publication(remote)
        result = self.run.answer({'readbacks': remote, 'artifact_id': 'sql_query_example'})
        self.assertEqual(result['rows'], [['{{not_a_parameter}}']])

    def test_truncation_date_null_and_injection_are_bound(self):
        result = self.run.execute({'sql': 'SELECT day, NULL AS missing FROM site.work ORDER BY day', 'limit': 1})
        self.assertEqual(result['rows'], [['2026-01-01', None]])
        self.assertTrue(result['truncated'])
        result = self.run.execute({'sql': 'SELECT COUNT(*) FROM site.work WHERE kind=$kind',
                                   'parameters': {'kind': "rework' OR 1=1 --"}})
        self.assertEqual(result['rows'], [[0]])

    def test_empty_parameter_population_requires_an_undefined_rate_guard(self):
        sql = 'SELECT COUNT(CASE WHEN cost > 0 THEN 1 END) * 1.0 / COUNT(*) FROM site.work WHERE kind=$kind'
        with self.assertRaisesRegex(local_data.DataError, 'non-finite'):
            self.run.execute({'sql': sql, 'parameters': {'kind': 'missing'}})
        guarded = sql.replace('/ COUNT(*)', '/ NULLIF(COUNT(*), 0)')
        result = self.run.execute({'sql': guarded, 'parameters': {'kind': 'missing'}})
        self.assertEqual(result['rows'], [[None]])

    def test_forbidden_queries_leave_database_unchanged(self):
        for query in ('DELETE FROM site.work', 'SELECT 1; SELECT 2', 'SELECT * FROM site.other',
                      'SELECT * FROM site.hidden', 'SELECT * FROM work',
                      "SELECT * FROM read_csv('/etc/passwd')", "SELECT * FROM query('SELECT * FROM site.other')",
                      'SELECT secret_total()', 'SELECT * FROM duckdb_secrets()'):
            with self.subTest(query=query), self.assertRaises(local_data.DataError):
                self.run.execute({'sql': query})
        self.assertEqual(self.run.execute({'sql': 'SELECT COUNT(*) FROM site.work'})['rows'], [[3]])

    def test_schema_change_and_missing_database_do_not_create_or_rebuild(self):
        import duckdb
        with duckdb.connect(str(self.database)) as con:
            con.execute('ALTER TABLE site.work ADD COLUMN extra INTEGER')
        with self.assertRaisesRegex(local_data.DataError, 'schema changed'):
            self.run.execute({'sql': 'SELECT COUNT(*) FROM site.work'})
        missing = self.estate / 'missing.duckdb'
        with self.assertRaises(ValueError): self.run.bind(missing)
        self.assertFalse(missing.exists())

    def test_rebinding_scope_invalidates_previous_publication(self):
        self.run.publication(readbacks())
        self.run.bind(self.database, ['site.work', 'site.other'])
        self.assertNotIn('publication', self.run.current())

    def test_rebinding_removes_a_legacy_interpreter_without_changing_the_selected_data(self):
        self.run.publication(readbacks())
        state = self.run.current()
        state['execution']['python'] = 'obsolete/venv/bin/python'
        self.run.store.write(self.run.path, state)
        self.run.bind(self.database, ['site.work'])
        self.assertIn('publication', self.run.current())
        self.assertNotIn('python', self.run.current()['execution'])

    def test_timeout_is_bounded_and_next_query_still_works(self):
        import subprocess
        binding = self.run.current()['execution']
        with patch('local_data.subprocess.run', side_effect=subprocess.TimeoutExpired('worker', 1)):
            with self.assertRaisesRegex(local_data.DataError, 'timed out'):
                local_data.call(binding, 'execute', 'SELECT 1', timeout=1)
        self.assertEqual(self.run.execute({'sql': 'SELECT 1'})['rows'], [[1]])

    def test_history_query_body_passes_existing_registry_contract(self):
        payload = readbacks('SELECT kind, SUM(cost) AS cost FROM site.work GROUP BY kind')
        body = {'name': 'cost-breakdown', 'display_name': 'Cost breakdown',
                'definition': payload['artifacts'][0]['metadata']['definition']}
        body['definition']['question'] = 'What is cost by work kind?'
        errors, _ = mine.check_query(body)
        self.assertEqual(errors, [])
        self.run.publication(payload)
        retrieved = self.run.retrieved(copy.deepcopy(payload))
        answer = self.run.execute({'sql': retrieved['artifacts'][0]['definition']['sql']})
        self.assertEqual(sorted(answer['rows']), [['build', '20.00'], ['rework', '14.75']])


if __name__ == '__main__':
    unittest.main()


class SQLiteFlow(unittest.TestCase):
    """The standard-library path: no DuckDB, so these always run."""

    def setUp(self):
        LocalProject.setUp(self)
        import sqlite3
        from contextlib import closing
        self.database = self.estate / 'site.sqlite'
        # A connection's own `with` commits but never closes: each test left one open (a ResourceWarning apiece).
        with closing(sqlite3.connect(self.database)) as con, con:
            con.execute('CREATE TABLE work (kind TEXT, cost REAL, day TEXT)')
            con.executemany('INSERT INTO work VALUES (?, ?, ?)', [
                ('rework', 12.5, '2026-01-01'), ('build', 20, '2026-01-02'), ('rework', 2.25, '2026-01-03')])
            con.execute('CREATE TABLE other (value INTEGER)')
            con.execute('INSERT INTO other VALUES (99)')
            con.execute('CREATE VIEW hidden AS SELECT * FROM other')
        self.run.survey(self.estate)
        self.run.bind(self.database, ['site.work'], 'site')

    def preparation(self):
        (self.estate / 'work.csv').write_text('kind,cost,day\nbuild,20.50,2026-01-02\nrework,14.25,2026-01-03\n')
        result = self.run.survey(self.estate)
        source = next(s for s in result['sources'] if s['path'] == 'work.csv')
        (self.estate / 'prepared').mkdir(exist_ok=True)
        return {'database': 'prepared/site.sqlite', 'tables': [
            {'source_id': source['source_id'], 'table': 'site.work'}]}

    def test_binding_attaches_the_file_under_its_schema(self):
        execution = self.run.current()['execution']
        self.assertEqual((execution['kind'], execution['schema'], execution['tables']),
                         ('sqlite', 'site', ['site.work']))

    def test_cold_csv_preparation_then_read_only_binding(self):
        result = self.run.prepare(self.preparation())
        self.assertEqual((result['kind'], result['schema']), ('sqlite', 'site'))
        self.assertEqual(result['tables'][0]['rows'], 2)
        self.assertEqual([c['type'] for c in result['tables'][0]['columns']], ['TEXT', 'REAL', 'TEXT'])
        self.run.bind(result['database'], schema='site')
        answer = self.run.execute({'sql': 'SELECT SUM(cost) FROM site.work'})
        self.assertEqual(answer['rows'], [[34.75]])
        self.assertEqual((self.estate / 'prepared/site.sqlite').stat().st_mode & 0o777, 0o600)

    def test_preparation_never_replaces_existing_database_or_mixes_schemas(self):
        request = self.preparation()
        request['database'] = self.database.name
        original = self.database.read_bytes()
        with self.assertRaisesRegex(ValueError, 'never replaced'):
            self.run.prepare(request)
        self.assertEqual(self.database.read_bytes(), original)
        request = self.preparation()
        request['tables'].append({**request['tables'][0], 'table': 'other.work'})
        with self.assertRaisesRegex(ValueError, 'one schema'):
            self.run.prepare(request)
        self.assertFalse((self.estate / 'prepared/site.sqlite').exists())

    def test_a_sqlite_file_is_named_after_its_schema(self):
        request = self.preparation()
        request['database'] = 'prepared/analytics.sqlite'
        with self.assertRaisesRegex(ValueError, 'site.sqlite holds site'):
            self.run.prepare(request)
        self.assertFalse((self.estate / 'prepared/analytics.sqlite').exists())

    def test_native_parameter_binding_executes_exact_value(self):
        query = {'sql': 'SELECT SUM(cost) AS value FROM site.site.work WHERE kind=:p0', 'parameters': {'p0': 'rework'}}
        for stdin in (False, True):
            with self.subTest(stdin=stdin):
                code, answer = execute_cli(self.run, json.dumps(query), stdin)
                self.assertEqual(code, 0, answer)
                self.assertEqual(answer['rows'], [[14.75]])
                self.assertEqual((answer['sql'], answer['parameters'], answer['sql_hash']),
                                 (query['sql'], query['parameters'], sql_hash(query)))

    def test_execute_error_identifies_the_attempted_statement(self):
        query = {'sql': 'SELECT missing FROM site.work WHERE kind=:kind', 'parameters': {'kind': 'build'}}
        for stdin in (False, True):
            with self.subTest(stdin=stdin):
                code, error = execute_cli(self.run, json.dumps(query), stdin)
                self.assertEqual((code, error['status']), (2, 'blocked'))
                self.assertIn('SQLite could not complete the query', error['message'])
                self.assertEqual((error['sql'], error['parameters'], error['sql_hash']),
                                 (query['sql'], query['parameters'], sql_hash(query)))

    def test_an_email_in_the_sql_or_bindings_stays_in_the_private_file(self):
        # A request file the conversation never read: its statement reaches stdout only through the result.
        address = 'person@example.test'
        for field in ('sql', 'parameters'):
            for column, outcome in (('COUNT(*)', 0), ('missing', 2)):
                query = {'sql': f'SELECT {column} FROM site.work WHERE kind=:kind',
                         'parameters': {'kind': address if field == 'parameters' else 'build'}}
                if field == 'sql':
                    query['sql'] += f" AND kind <> '{address}'"
                for full in (False, True):
                    with self.subTest(field=field, column=column, full=full):
                        code, receipt = execute_cli(self.run, json.dumps(query), full=full)
                        self.assertEqual(code, outcome, receipt)
                        self.assertNotIn(address, json.dumps(receipt))
                        self.assertTrue({'sql', 'parameters'}.isdisjoint(receipt))
                        self.assertEqual(receipt['sql_hash'], sql_hash(query))
                        if outcome:
                            self.assertIn('Check SQL', receipt['message'])
                        else:   # the count holds no address, so it still comes back
                            self.assertEqual(receipt['rows'], [[0 if field == 'parameters' else 1]])
                        path = Path(receipt['result_file'])
                        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                        stored = json.loads(path.read_bytes())
                        self.assertEqual({k: stored[k] for k in query}, query)

    def test_rows_holding_an_email_stay_in_the_private_file(self):
        query = {'sql': "SELECT 'person' || '@' || 'example.test' AS who, COUNT(*) AS n FROM site.work"}
        for full in (False, True):
            with self.subTest(full=full):
                code, receipt = execute_cli(self.run, json.dumps(query), full=full)
                self.assertEqual(code, 0, receipt)
                self.assertNotIn('person@example.test', json.dumps(receipt))
                self.assertTrue({'columns', 'rows', 'truncated'}.isdisjoint(receipt))
                self.assertEqual((receipt['sql'], receipt['sql_hash']), (query['sql'], sql_hash(query)))
                self.assertEqual(json.loads(Path(receipt['result_file']).read_bytes())['rows'],
                                 [['person@example.test', 3]])

    def test_safe_answer_card_survives_a_private_binding(self):
        query = {'sql': 'SELECT COUNT(*) AS matches FROM site.work WHERE kind=:kind',
                 'parameters': {'kind': 'person@example.test'},
                 'answer': {'question': 'How many matching entries are there?', 'metrics': []}}
        code, receipt = execute_cli(self.run, json.dumps(query), stdin=True, full=True)
        self.assertEqual((code, receipt['rows']), (0, [[0]]))
        self.assertIn('show_first', receipt)
        self.assertTrue({'sql', 'parameters'}.isdisjoint(receipt))
        self.assertNotIn(query['parameters']['kind'], json.dumps(receipt))
        path = Path(receipt['result_file'])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        stored = json.loads(path.read_bytes())
        self.assertEqual((stored['sql'], stored['parameters']), (query['sql'], query['parameters']))

    def test_long_gold_sql_keeps_its_one_row_answer(self):
        with patch.object(sys, 'path', [str(SCRIPTS.parents[1] / 'accuracy-check/scripts'), *sys.path]):
            from check import gold_local
        sql = 'SELECT 1 /*' + 'padding ' * 800 + '*/'
        result = gold_local(self.run.root, self.root, [{'id': 'q1', 'golden_sql': sql}])
        self.assertEqual(result, {'ran': [{'id': 'q1', 'rows': 1, 'first': [1]}], 'failed': []})

    def test_accuracy_check_scores_a_private_trusted_result_without_exposing_rows(self):
        address = 'person@example.test'
        sql = "SELECT 'person' || '@' || 'example.test' AS contact"
        records = [{'id': 'count', 'question': 'How many entries?', 'sql': 'SELECT COUNT(*) FROM site.work'},
                   {'id': 'match', 'question': 'What is the sample contact?', 'sql': sql},
                   {'id': 'miss', 'question': 'Which sample contact is listed?', 'sql': sql}]
        self.run.write(self.run.context / 'metrics.json', [])
        source = self.root / 'samples.jsonl'
        source.write_text(''.join(json.dumps(record) + '\n' for record in records))
        check = SCRIPTS.parents[1] / 'accuracy-check/scripts/check.py'
        harness = SCRIPTS / 'analytics_eval.py'

        def cli(script, *args):
            proc = subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True, text=True)
            self.assertEqual(proc.stderr, '')
            self.assertNotIn(address, proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            return json.loads(proc.stdout)

        loaded = cli(check, 'load', '--project', self.estate, '--run', self.run.root, '--file', source)
        self.assertEqual((loaded['questions'], loaded['dropped']), (3, []))
        ev = Path(loaded['evals'])
        todo = cli(harness, 'todo', '--dir', ev, '--variant', 'baseline')
        attempted = {'count': records[0]['sql'], 'match': sql, 'miss': "SELECT 'a different contact' AS contact"}
        for task in todo['todo']:
            path = Path(task['answer_file'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'answer': 'See query result.', 'sql': attempted[task['case_id']]}))
        scored = cli(harness, 'collect', '--dir', ev, '--run', self.run.root, '--via', 'local',
                     '--agent', 'baseline:count', '--agent', 'baseline:match', '--agent', 'baseline:miss')
        self.assertEqual(scored['status'], 'done')
        self.assertEqual({r['case']: r['class'] for r in scored['recorded']},
                         {'count': 'pass', 'match': 'pass', 'miss': 'wrong_result'})
        for path in (*ev.rglob('*.json'), *ev.rglob('*.jsonl'), self.run.root / 'results/queries.jsonl'):
            self.assertNotIn(address, path.read_text(), str(path))

    def test_failed_large_statement_keeps_bounded_receipt_and_error(self):
        query = {'sql': 'SELECT missing FROM site.work WHERE kind=:kind', 'parameters': {'kind': 'k' * 8000}}
        for full in (False, True):
            with self.subTest(full=full):
                code, receipt = execute_cli(self.run, json.dumps(query), stdin=True, full=full)
                self.assertEqual((code, receipt['status']), (2, 'blocked'))
                self.assertLessEqual(len(json.dumps(receipt).encode()) + 1, 4096)
                self.assertTrue({'sql', 'parameters'}.isdisjoint(receipt))
                self.assertIn('Check SQL', receipt['message'])
                self.assertEqual(receipt['sql_hash'], sql_hash(query))
                path = Path(receipt['result_file'])
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertTrue(all(json.loads(path.read_bytes())[k] == v for k, v in query.items()))

    def test_failed_parameterless_query_keeps_its_hash_on_retry(self):
        query = {'sql': 'SELECT value FROM site.other'}
        code, refused = execute_cli(self.run, json.dumps(query))
        self.assertEqual(code, 2)
        self.run.bind(self.database, ['site.work', 'site.other'], 'site')
        code, retry = execute_cli(self.run, json.dumps(query))
        self.assertEqual((code, retry['rows']), (0, [[99]]))
        self.assertEqual(refused['sql_hash'], retry['sql_hash'])

    def test_failed_statement_bounds_a_long_parameter_diagnostic(self):
        name = 'parameter_' + 'x' * 5000
        query = {'sql': 'SELECT :' + name}
        code, receipt = execute_cli(self.run, json.dumps(query), full=True)
        self.assertEqual((code, receipt['status'], receipt['sql_hash']), (2, 'blocked', sql_hash(query)))
        self.assertLessEqual(len(json.dumps(receipt).encode()) + 1, 4096)
        self.assertIn('bindings', receipt['message'])
        stored = json.loads(Path(receipt['result_file']).read_bytes())
        self.assertEqual(stored['sql'], query['sql'])
        self.assertIn(name, stored['message'])

    def test_compact_execute_result_identifies_the_statement(self):
        query = {'sql': "SELECT '" + 'x' * 80 + "' AS value FROM site.work"}
        query['sql'] += ' CROSS JOIN site.work b CROSS JOIN site.work c CROSS JOIN site.work d'
        code, answer = execute_cli(self.run, json.dumps(query))
        self.assertEqual(code, 0, answer)
        complete = json.loads(Path(answer['result_file']).read_text())
        self.assertEqual(len(complete['rows']), 81)
        for result in (complete, answer):
            self.assertEqual((result['sql'], result['sql_hash']), (query['sql'], sql_hash(query)))

    def test_compact_execute_keeps_oversized_statement_in_private_result(self):
        parameters = {f'kind_{n}': f'category_{n}' for n in range(200)}
        bindings = ', '.join(':' + name for name in parameters)
        query = {'sql': f'SELECT COUNT(*) FROM site.work WHERE kind IN ({bindings})', 'parameters': parameters}
        code, answer = execute_cli(self.run, json.dumps(query), stdin=True)
        self.assertEqual(code, 0)
        self.assertLessEqual(len(json.dumps(answer).encode()) + 1, 4096)
        self.assertTrue({'sql', 'parameters'}.isdisjoint(answer))
        self.assertEqual(answer['sql_hash'], sql_hash(query))
        receipt = Path(answer['result_file'])
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
        complete = json.loads(receipt.read_bytes())
        self.assertTrue(all(complete[k] == v for k, v in query.items()))
        self.assertEqual(complete['sql_hash'], answer['sql_hash'])

    def test_stdin_and_file_enforce_the_same_request_limits(self):
        for raw in ('{', '[]', '{"sql":"SELECT 1","padding":"' + 'é' * 2_000_000 + '"}'):
            with self.subTest(length=len(raw)):
                file_result = execute_cli(self.run, raw)
                self.assertEqual(file_result[0], 2)
                self.assertEqual(execute_cli(self.run, raw, stdin=True), file_result)

    def test_publish_readback_restart_retrieve_fresh_answer(self):
        import sqlite3
        remote = readbacks("SELECT SUM(cost) AS value FROM site.work WHERE kind={{kind}}")
        definition = remote['artifacts'][0]['metadata']['definition']
        definition['dialect'] = 'sqlite'
        definition['parameters'] = [{'name': 'kind', 'data_type': 'string', 'description': 'Work kind'}]
        self.run.publication(copy.deepcopy(remote))
        restarted = Project(self.run.root)
        request = {'readbacks': remote, 'artifact_id': 'sql_query_example', 'parameters': {'kind': 'rework'}}
        result = restarted.answer(request)
        self.assertEqual(result['rows'], [[14.75]])
        self.assertIn(':kind', result['sql'])
        with sqlite3.connect(self.database) as con:
            con.execute("INSERT INTO work VALUES ('rework', 10, '2026-01-04')")
        self.assertEqual(restarted.answer(request)['rows'], [[24.75]])

    def test_duckdb_release_is_refused_on_a_sqlite_binding(self):
        remote = readbacks()
        self.run.publication(copy.deepcopy(remote))
        with self.assertRaisesRegex(ValueError, 'dialect'):
            self.run.answer({'readbacks': remote, 'artifact_id': 'sql_query_example'})

    def test_injection_and_null_are_bound(self):
        result = self.run.execute({'sql': 'SELECT day, NULL AS missing FROM site.work ORDER BY day', 'limit': 1})
        self.assertEqual(result['rows'], [['2026-01-01', None]])
        self.assertTrue(result['truncated'])
        result = self.run.execute({'sql': 'SELECT COUNT(*) FROM site.work WHERE kind=:kind',
                                   'parameters': {'kind': "rework' OR 1=1 --"}})
        self.assertEqual(result['rows'], [[0]])
        with self.assertRaisesRegex(local_data.DataError, 'parameters'):
            self.run.execute({'sql': 'SELECT COUNT(*) FROM site.work WHERE kind=:kind'})

    def test_like_and_sqlite_date_functions_are_allowed(self):
        result = self.run.execute({'sql': "SELECT COUNT(*) FROM site.work WHERE kind LIKE '%work%'"})
        self.assertEqual(result['rows'], [[2]])
        result = self.run.execute({'sql': "SELECT CAST(julianday(MAX(day)) - julianday(MIN(day)) AS INTEGER), "
                                          "date(MIN(day)), iif(COUNT(*) > 2, 'many', 'few') FROM site.work"})
        self.assertEqual(result['rows'], [[2, '2026-01-01', 'many']])
        result = self.run.execute({'sql': "SELECT group_concat(kind, ',') FROM (SELECT DISTINCT kind FROM site.work ORDER BY kind)"})
        self.assertEqual(result['rows'], [['build,rework']])

    def test_forbidden_queries_leave_database_unchanged(self):
        for query in ('DELETE FROM site.work', 'SELECT 1 FROM site.work; SELECT 2 FROM site.work',
                      'SELECT * FROM site.other', 'SELECT * FROM site.hidden',
                      'SELECT * FROM site.sqlite_master', 'SELECT * FROM pragma_database_list',
                      "ATTACH DATABASE '/tmp/x.db' AS x", "SELECT load_extension('x') FROM site.work",
                      'SELECT random() FROM site.work'):
            with self.subTest(query=query), self.assertRaises(local_data.DataError):
                self.run.execute({'sql': query})
        self.assertEqual(self.run.execute({'sql': 'SELECT COUNT(*) FROM site.work'})['rows'], [[3]])

    def test_schema_change_and_missing_database_do_not_create_or_rebuild(self):
        import sqlite3
        with sqlite3.connect(self.database) as con:
            con.execute('ALTER TABLE work ADD COLUMN extra INTEGER')
        with self.assertRaisesRegex(local_data.DataError, 'schema changed'):
            self.run.execute({'sql': 'SELECT COUNT(*) FROM site.work'})
        missing = self.estate / 'missing.sqlite'
        with self.assertRaises(ValueError): self.run.bind(missing)
        self.assertFalse(missing.exists())
