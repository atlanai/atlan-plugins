"""Generic setup acceptance contracts using unrelated synthetic inputs."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

import test_local_project as fixtures
SCRIPTS, model, readbacks = fixtures.SCRIPTS, fixtures.model, fixtures.readbacks
from project import Project, ProjectError
from context_state import resolve_run, digest
import acquisition
import metric_preview
import page_scope
import progress
import retrieval


def metric(number=1, history=False):
    return {'name': 'total-' + str(number), 'display_name': 'Total ' + str(number),
            'description': 'Total cost of work.', 'definition': {
                'spec_version': '2.0', 'version': 1, 'dialect': 'duckdb', 'formula': 'SUM(site.work.cost)',
                'aggregation': {'type': 'sum'}, 'output': {'alias': 'value', 'datatype': 'decimal'},
                'source': {'entity': 'site.work', 'table': 'site.work', 'alias': 's'},
                'grain': 'One row per source work entry; key uniqueness is not declared.', 'dimensions': [], 'mandatory_filters': [],
                'extensions': {'atlan_analytics': {'shapes': ['shape-example']} if history else {
                    'declared': {'kind': 'powerbi', 'ref': 'model.bim', 'name': 'Cost'}}}}}


def query(sql='SELECT SUM(cost) FROM site.work'):
    raw = readbacks(sql)['artifacts'][0]
    return {k: raw[k] for k in ('name', 'display_name')} | {'definition': raw['metadata']['definition']}


def report_inventory():
    return {'tables': [{'name': 'WORK', 'columns': [{'name': 'cost'}]}],
            'measures': [{'table': 'WORK', 'name': 'Cost', 'expression': 'SUM(WORK[cost])'},
                         {'table': 'WORK', 'name': 'Twice', 'expression': '[Cost] * 2'},
                         {'table': 'WORK', 'name': 'Unused', 'expression': '1'}],
            'report_filters': ['global'], 'pages': [
                {'name': 'overview', 'displayName': 'Overview', 'filters': ['active'],
                 'visuals': [{'id': 'card', 'type': 'card', 'projections': {'Values': [{'queryRef': 'WORK.Twice'}]},
                              'filters': ['first']}]},
                {'name': 'detail', 'displayName': 'Detail', 'filters': ['closed'],
                 'visuals': [{'type': 'card', 'projections': {'Values': [{'queryRef': 'WORK.Cost'}]}}]},
                {'name': 'tooltip', 'pageType': 'Tooltip', 'visuals': []},
                {'name': 'hidden', 'visibility': 1, 'visuals': []}]}


class GenericSetup(unittest.TestCase):
    setUp = fixtures.LocalProject.setUp

    def seed_candidates(self):
        self.run.survey(self.estate)
        import context_contracts as mine
        cards = [metric(i, i % 2 == 0) for i in range(1, 7)]
        for card in cards:
            card['definition']['spec_version'] = mine.METRIC_SPEC
        self.run.write(self.run.context / 'metrics.json', cards)
        self.run.write(self.run.context / 'queries.json', [query()])
        return cards

    def test_folder_catalog_covers_supported_formats_without_executing_them(self):
        for name in ('model.tmdl', 'report.pbip', 'book.twb', 'source.tds', 'archive.twbx', 'archive.tdsx',
                     'report.html', 'manifest.json', 'model.yml', 'view.lkml'):
            (self.estate / name).write_text('not executable')
        cubes = self.estate / 'model/cubes'; cubes.mkdir(parents=True)
        (cubes / 'orders.js').write_text('throw new Error("must never execute")')
        history = self.estate / 'query_history.jsonl'
        history.write_text(json.dumps({'sql': 'SELECT COUNT(*) FROM site.work'}))
        found = self.run.survey(self.estate)['sources']
        self.assertEqual(len(found), 12)
        self.assertEqual({s['kind'] for s in found}, {'powerbi_project', 'tableau', 'dashboard_html', 'model_candidate', 'query_history'})
        self.assertTrue(all(s['status'] == 'needs_model_review' for s in found if s['kind'] != 'query_history'))

    def test_a_surveyed_run_says_which_skill_reads_it(self):
        # A session that finds the run by searching for a metric's name reads this before the JSON.
        (self.estate / 'other.sql').write_text('SELECT 999')
        self.run.survey(self.estate)
        note = (self.run.root / 'README.md').read_text()
        self.assertIn('analytics-build', note)
        self.assertIn('/atlanai-analytics:analytics-build', note)
        self.assertEqual([s['path'] for s in self.run.survey(self.estate)['sources']], ['other.sql'], 'the note is not a source')

    def test_standalone_file_does_not_survey_siblings_and_reuses_inventory(self):
        file = self.estate / 'model.bim'; file.write_text(json.dumps(model()))
        (self.estate / 'other.sql').write_text('SELECT 999')
        first = self.run.survey(file)
        with patch('project.inspect_file', side_effect=AssertionError('must reuse decoded export')):
            second = self.run.survey(file)
        self.assertEqual(first['sources'], second['sources'])
        self.assertEqual(len(first['sources']), 1)

    def test_layout_only_export_keeps_page_choice_and_holds_missing_model(self):
        path = self.estate / 'report.pbix'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('Report/Layout', json.dumps({'sections': [{'name': 'Overview'}]}))
        item = self.run.survey(path)['sources'][0]
        self.assertEqual(item['status'], 'held_missing_model')
        self.assertEqual(item['counts']['pages'], 1)
        selected = self.run.scope({'source_id': item['source_id'], 'pages': ['Overview']})['selection']
        self.assertEqual(selected['pages'], ['Overview'])
        self.assertEqual(selected['coverage'], 'partial')
        self.assertEqual(selected['measure_refs'], [])

    def test_legacy_run_gains_cache_metadata_without_losing_release_receipt(self):
        file = self.estate / 'model.bim'; file.write_text(json.dumps(model()))
        self.run.survey(self.estate); self.run.publication(readbacks())
        state = self.run.current()
        for item in state['sources']: item.pop('inventory_hash', None)
        self.run.write(self.run.path, state)
        result = self.run.survey(self.estate)
        self.assertFalse(result['context_changed'])
        self.assertIn('publication', self.run.current())

    def test_five_preview_is_visible_repeatable_and_does_not_need_workspace(self):
        self.seed_candidates()
        before = {p: p.read_bytes() for p in self.run.root.rglob('*') if p.is_file()}
        result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root),
                                 'preview', '--limit', '5'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Showing 5 of 6 metrics', result.stdout)
        self.assertEqual(result.stdout.count('\n### '), 5)
        self.assertIn('SUM(site.work.cost)', result.stdout)
        self.assertIn('shape-example', result.stdout)
        self.assertIn('model.bim', result.stdout)
        self.assertNotIn('saved queries', result.stdout)
        self.assertEqual(result.stdout.strip(), self.run.preview().strip())
        self.assertEqual(before, {p: p.read_bytes() for p in self.run.root.rglob('*') if p.is_file()})
        self.assertNotIn('workspace_id', self.run.current())

    def test_empty_fewer_and_renderer_failure_always_have_text(self):
        self.run.survey(self.estate)
        self.assertIn('No metrics', self.run.preview())
        self.run.write(self.run.context / 'metrics.json', [metric()])
        self.assertIn('Only 1 metrics', self.run.preview())
        with patch('metric_preview.html_snapshot', side_effect=RuntimeError('broken renderer')):
            result = self.run.preview(format='html')
        self.assertEqual(result['status'], 'text_fallback')
        self.assertIn('SUM(site.work.cost)', result['markdown'])

    def test_chat_preview_renders_both_sources_and_exact_history_sql_without_writes(self):
        cards = self.seed_candidates()
        cards[0]['definition']['mandatory_filters'] = ["s.kind <> 'cancelled'"]
        self.run.write(self.run.context / 'metrics.json', cards)
        bodies = self.run.read(self.run.context / 'queries.json')
        bodies[0]['definition']['extensions'] = {'atlan_analytics': {'shapes': ['shape-example']}}
        self.run.write(self.run.context / 'queries.json', bodies)
        before = {p: p.read_bytes() for p in self.run.root.rglob('*') if p.is_file()}
        result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root),
                                 'preview', '--format', 'chat'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Showing 5 of 6 metrics', result.stdout)
        self.assertIn('| Metric | Meaning | Calculation | Population / filters | Source | Check status |', result.stdout)
        self.assertIn('powerbi: Cost', result.stdout)
        self.assertIn('Query history: 1 pattern', result.stdout)
        self.assertIn("s.kind &lt;&gt; 'cancelled'", result.stdout)
        self.assertIn('```sql\n' + bodies[0]['definition']['sql'] + '\n```', result.stdout)
        self.assertNotIn('result_file', result.stdout)
        self.assertNotIn('workspace_id', self.run.current())
        self.assertEqual(before, {p: p.read_bytes() for p in self.run.root.rglob('*') if p.is_file()})

    def test_chat_preview_handles_empty_query_only_and_untrusted_source_text(self):
        self.run.survey(self.estate)
        self.assertIn('No metrics or queries', self.run.preview(format='chat'))
        body = query()
        body['definition']['question'] = '![preview](https://example.com/track) <script>bad()</script>'
        self.run.write(self.run.context / 'queries.json', [body])
        text = self.run.preview(format='chat')
        self.assertIn('0 metrics and 1 query', text)
        self.assertIn(body['definition']['sql'], text)
        self.assertNotIn('![preview]', text)
        self.assertNotIn('<script>', text)
        self.assertIn('&lt;script&gt;', text)
        self.assertNotIn('| Metric |', text)

    def test_large_html_preview_keeps_snapshot_path_and_visible_fallback(self):
        cards = self.seed_candidates()
        for card in cards:
            card['description'] = 'A long source description. ' * 150
        self.run.write(self.run.context / 'metrics.json', cards)
        result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root),
                                 'preview', '--format', 'html'], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        compact = json.loads(result.stdout)
        self.assertLess(len(result.stdout.encode()), 4096)
        self.assertTrue(Path(compact['snapshot']).is_file())
        full = json.loads(Path(compact['result_file']).read_text())
        self.assertEqual(full['snapshot'], compact['snapshot'])
        self.assertIn('SUM(site.work.cost)', full['markdown'])
        self.assertIn('preview --format chat', compact['next'])

    def test_changed_definition_resets_checked_preview_and_progress(self):
        cards = self.seed_candidates()
        result = self.run.check()
        self.assertEqual(result['counts']['checked'], 7)
        cards[0]['definition']['formula'] = 'SUM(site.work.cost) * 2'
        self.run.write(self.run.context / 'metrics.json', cards)
        current = progress.update(self.run, 'preview', 'waiting-for-user', 'select_workspace')
        self.assertEqual(current['counts']['draft'], 1)
        self.assertEqual(current['counts']['checked'], 6)
        self.assertEqual(current['steps_remaining'], 2)
        self.assertIn('Status: Draft', self.run.preview(None))
        restarted = Project(self.run.root)
        self.assertEqual(restarted.read(self.run.root / 'progress.json'), current)

    def test_changed_sources_archive_candidates_and_invalidate_receipts(self):
        self.seed_candidates(); self.run.publication(readbacks())
        (self.estate / 'extra.sql').write_text('SELECT 1')
        self.run.survey(self.estate)
        self.assertNotIn('publication', self.run.current())
        self.assertFalse((self.run.context / 'metrics.json').exists())
        self.assertEqual(len(list((self.run.root / 'previous-context').glob('*/metrics.json'))), 1)
        self.assertIn('No metrics', self.run.preview())

    def test_snapshot_escapes_definitions_and_has_real_local_controls(self):
        self.seed_candidates()
        cards = self.run.read(self.run.context / 'metrics.json')
        cards[0]['display_name'] = '<script>untrusted()</script>'
        self.run.write(self.run.context / 'metrics.json', cards)
        result = self.run.preview(format='html')
        text = Path(result['snapshot']).read_text()
        self.assertIn('<details>', text)
        self.assertIn('&lt;script&gt;', text)
        self.assertNotIn('<script>', text)
        self.assertNotIn('<button', text)
        self.assertIn('Snapshot', text)

    def test_warehouse_answer_uses_old_connection_record_without_duckdb(self):
        self.run.survey(self.estate)
        self.run.write(self.run.root / 'state.json', {'warehouse': {
            'kind': 'snowflake', 'dialect': 'snowflake', 'tool': 'example_read_query', 'via': 'host'}})
        payload = readbacks('SELECT SUM(cost) FROM site.work WHERE kind={{kind}}')
        payload['artifacts'][0]['metadata']['definition']['dialect'] = 'snowflake'
        self.run.publication(payload)
        with patch('local_data.call', side_effect=AssertionError('must not dispatch DuckDB')):
            plan = self.run.answer({'readbacks': payload, 'artifact_id': 'sql_query_example', 'parameters': {'kind': 'repair'}})
        # The old record names no capability, so the tool is taken to take finished SQL only, and an untyped string
        # input cannot be written in safely: held, with nothing to send. Before 0.9.109 this handed over `{{kind}}`
        # unbound, and the host had to choose between pasting the value in and not answering.
        self.assertEqual((plan['status'], plan['binding_mode'], plan['input']), ('held', 'held', 'kind'))
        self.assertNotIn('sql', plan)
        self.assertIn("I haven't run this.", plan['say'])
        self.assertEqual(plan['used_release']['release_id'], 'rel_example')
        self.assertNotIn('rows', plan)

    def test_generic_retrieval_needs_no_project_receipt_but_refuses_unreleased(self):
        payload = readbacks()
        result = retrieval.query_plan({'readbacks': payload, 'artifact_id': 'sql_query_example'}, {'kind': 'duckdb'})
        self.assertEqual(result['status'], 'ready')
        payload['artifacts'][0]['is_released'] = False
        with self.assertRaises(ValueError):
            retrieval.validate(payload)

    def test_cache_reuses_revision_scope_and_hash_without_storing_signed_url(self):
        download = self.run.root / 'acquisitions/export.pbit'
        download.parent.mkdir()
        download.write_bytes(b'example export')
        request = {'url': 'https://example.com/report?signature=opaque', 'revision': 'v1', 'access_scope': 'approved'}
        self.assertEqual(acquisition.cached(self.run, request)['status'], 'needs_download')
        self.assertEqual(acquisition.cached(self.run, {**request, 'file': str(download)})['status'], 'recorded')
        self.assertEqual(acquisition.cached(self.run, request)['status'], 'reused')
        self.assertEqual(acquisition.cached(self.run, {**request, 'revision': 'v2'})['status'], 'needs_download')
        self.assertEqual(acquisition.cached(self.run, {**request, 'access_scope': 'other'})['status'], 'needs_download')
        self.assertNotIn('signature', ''.join(p.read_text() for p in download.parent.glob('*.json')))
        download.write_bytes(b'changed')
        self.assertEqual(acquisition.cached(self.run, request)['status'], 'needs_download')
        with self.assertRaises(ValueError):
            acquisition.cached(self.run, {**request, 'file': str(self.estate / 'outside.pbit')})

    def test_report_page_changes_reuse_export_but_other_query_urls_do_not_alias(self):
        base = 'https://app.powerbi.com/groups/example/reports/report'
        one = acquisition.source_identity(base + '/Overview')
        two = acquisition.source_identity(base + '?pageName=Detail')
        self.assertEqual(one['source_hash'], two['source_hash'])
        self.assertEqual(two['page_ref'], 'Detail')
        self.assertNotEqual(acquisition.source_identity('https://example.com/export?id=1')['source_hash'],
                            acquisition.source_identity('https://example.com/export?id=2')['source_hash'])

    def test_run_location_prefers_explicit_and_does_not_probe_home(self):
        self.assertEqual(resolve_run(self.estate, self.run.root), self.run.root)
        self.assertEqual(resolve_run(self.estate).parent, self.estate / '.atlan-analytics')
        self.assertEqual(resolve_run(self.estate, cache=self.root / 'permitted').parent, self.root / 'permitted')
        self.assertFalse((self.root / 'permitted').exists())
        self.assertEqual(resolve_run(self.estate, home_permitted=True).parent, Path.home() / '.atlan/analytics/runs')

    def test_local_artifact_paths_cannot_escape_with_parent_segments_or_symlinks(self):
        with self.assertRaises(ValueError):
            self.run.write(self.run.root / '../outside.json', {})
        (self.run.root / 'linked').symlink_to(self.estate, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.run.write(self.run.root / 'linked/outside.json', {})
        self.assertFalse((self.estate / 'outside.json').exists())

    def test_compact_worker_output_points_to_private_complete_result(self):
        for i in range(40):
            (self.estate / (str(i) + '.sql')).write_text('SELECT 1')
        result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root),
                                 'survey', str(self.estate)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual(len(result.stdout.encode()), 4096)
        path = Path(json.loads(result.stdout)['result_file'])
        self.assertEqual(len(json.loads(path.read_text())['sources']), 40)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_each_large_result_keeps_a_file_of_its_own(self):
        # The accuracy check runs its answers at once: one fixed file per command let a large result overwrite another,
        # and an answer read the rows of another question.
        cards = self.seed_candidates()
        paths = []
        for size in (150, 151):
            for card in cards:
                card['description'] = 'A long source description. ' * size
            self.run.write(self.run.context / 'metrics.json', cards)
            result = subprocess.run([sys.executable, '-I', str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root),
                                     'preview', '--format', 'html'], text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            paths.append(Path(json.loads(result.stdout)['result_file']))
        self.assertNotEqual(paths[0], paths[1])
        said = [p.read_text().count('A long source description.') for p in paths]
        self.assertTrue(said[0] and said[0] % 150 == 0 and said[1] % 151 == 0, 'the first result is still its own: %s' % said)
        self.assertEqual(paths[1].stat().st_mode & 0o777, 0o600)

    def test_interrupted_inspection_resumes_completed_decode(self):
        (self.estate / 'model.bim').write_text(json.dumps(model()))
        update = progress.update
        def interrupt_after_first(run, stage, *args, **kwargs):
            result = update(run, stage, *args, **kwargs)
            if kwargs.get('completed') == 1:
                raise KeyboardInterrupt()
            return result
        with patch('progress.update', side_effect=interrupt_after_first):
            with self.assertRaises(KeyboardInterrupt): self.run.survey(self.estate)
        with patch('project.inspect_file', side_effect=AssertionError('completed decode must be reused')):
            result = Project(self.run.root).survey(self.estate)
        self.assertEqual(result['sources'][0]['status'], 'available')

    def test_page_scope_requires_mapping_before_mining_and_preserves_two_reports(self):
        inventory = report_inventory()
        with patch('project.inspect_file', return_value={**inventory, 'partitions': [],
                   'counts': {'pages': 4, 'tables': 1, 'measures': 3}}):
            for name in ('first.pbit', 'second.pbit'):
                (self.estate / name).write_bytes(b'fixture parsed by test adapter')
            (self.estate / 'query_history.jsonl').write_text('\n'.join(json.dumps({'sql': sql}) for sql in (
                'SELECT SUM(cost) FROM site.work', 'SELECT SUM(cost) FROM other.work')))
            sources = self.run.survey(self.estate)['sources']
        reports = [s for s in sources if s['kind'] == 'powerbi']
        self.run.scope({'source_id': reports[0]['source_id'], 'pages': ['overview']})
        self.assertEqual(self.run.history()['status'], 'needs_table_mapping')
        for report in reports:
            self.run.scope({'source_id': report['source_id'], 'pages': ['overview'], 'history_tables': ['site.work']})
        self.assertEqual(len(self.run.current()['scopes']), 2)
        # A page reads by its title in the chat, never its internal id (0.9.74's pause read "pages: page1").
        import experience
        self.assertEqual(experience.snapshot(self.run)['selected_pages'], ['Overview', 'Overview'])
        result = self.run.history()
        self.assertEqual(result['tables'], ['site.work'])
        self.assertEqual(len(Path(result['history']).read_text().splitlines()), 2)
        self.assertFalse((self.run.context / 'shapes.jsonl').exists())

    def test_markdown_cannot_render_source_images_and_keeps_quotes_readable(self):
        self.seed_candidates()
        cards = self.run.read(self.run.context / 'metrics.json')
        cards[0]['description'] = '![private](https://example.com/image) "literal"'
        self.run.write(self.run.context / 'metrics.json', cards)
        output = self.run.preview()
        self.assertIn('\\!\\[private\\]', output)
        self.assertIn('"literal"', output)
        self.assertNotIn('&quot;', output)


class ScopeTests(unittest.TestCase):
    def test_all_keeps_filters_separate_and_supporting_measures_only_once(self):
        result = page_scope.select(report_inventory())
        self.assertEqual(result['pages'], ['overview', 'detail'])
        self.assertEqual(result['supporting_pages'], ['tooltip', 'hidden'])
        self.assertEqual(result['measure_refs'], [['WORK', 'Cost'], ['WORK', 'Twice']])
        self.assertEqual([c['page_filters'] for c in result['contexts']], [['active'], ['closed']])
        self.assertEqual(result['held'], [])

    def test_page_missing_or_unresolved_never_expands_to_entire_model(self):
        inv = report_inventory()
        with self.assertRaises(ValueError): page_scope.select(inv, ['missing'])
        inv['pages'][0]['visuals'][0]['projections'] = {'Values': [{'queryRef': 'Unknown.measure'}]}
        selected = page_scope.select(inv, ['overview'])
        self.assertEqual(selected['measure_refs'], [])
        self.assertEqual(selected['coverage'], 'partial')
        self.assertTrue(selected['held'])

    def test_bim_uses_model_scope_and_hidden_page_can_be_selected(self):
        inv = report_inventory()
        self.assertEqual(page_scope.select(inv, ['hidden'])['pages'], ['hidden'])
        inv['pages'] = []
        self.assertEqual(page_scope.select(inv)['mode'], 'model')
        self.assertEqual(len(page_scope.select(inv)['measure_refs']), 3)
        with self.assertRaises(ValueError): page_scope.select(inv, ['overview'])

    def test_pbir_page_type_and_binding_survive_import_and_scope(self):
        from trident.powerbi_file import inspect_file
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / 'report.pbit'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('DataModelSchema', json.dumps(model()))
                archive.writestr('Report/definition/report.json', '{}')
                for name, extra in [('overview', {}), ('tip', {'type': 'Tooltip'}),
                                    ('drill', {'pageBinding': {'type': 'Drillthrough'}})]:
                    archive.writestr('Report/definition/pages/' + name + '/page.json', json.dumps({'name': name, **extra}))
            inventory = inspect_file(path)
        result = page_scope.select(inventory)
        self.assertEqual(result['pages'], ['overview'])
        self.assertEqual(result['supporting_pages'], ['tip', 'drill'])


class SQLiteCheckProgress(unittest.TestCase):
    setUp = fixtures.SQLiteFlow.setUp

    def seed_checks(self, query_sql='SELECT SUM(cost) FROM site.work'):
        card = metric()
        card['definition'].update(spec_version=fixtures.mine.METRIC_SPEC, dialect='sqlite', formula='SUM(cost)', examples=[
            {'source': 'declared:Cost', 'sql': 'SELECT SUM(cost) FROM site.work'}])
        statement = query(query_sql)
        statement['definition']['dialect'] = 'sqlite'
        self.run.write(self.run.context / 'metrics.json', [card])
        self.run.write(self.run.context / 'queries.json', [statement])
        return card

    def assert_progress(self, status, completed):
        saved = self.run.read(self.run.root / 'progress.json')
        self.assertEqual((saved['stage'], saved['status'], saved['completed_items'], saved['total_items']),
                         ('check', status, completed, 2))

    def test_execution_after_collection_check_keeps_demo_on_save_step(self):
        import experience
        self.seed_checks()
        self.run.journey('demo')
        self.run.check()
        for check, name in ((self.run.check_metric, 'total-1'), (self.run.check_query, 'work-total')):
            check({'name': name})
            self.assert_progress('complete', 2)
            rows = {r['id']: r for r in experience.snapshot(Project(self.run.root))['checklist']['steps']}
            self.assertEqual(rows['write']['status'], 'completed')
            self.assertEqual(rows['save']['status'], 'in_progress')

    def test_individual_checks_finish_only_after_every_current_candidate_is_checked(self):
        self.seed_checks()
        self.run.check_query({'name': 'work-total'})
        self.assert_progress('running', 1)
        self.run.check_metric({'name': 'total-1'})
        self.assert_progress('complete', 2)

    def test_one_call_runs_every_check_and_names_each_that_failed(self):
        # The joint run of 2026-11-25: one command per metric and saved query, 27 in all, so the session wrote a script
        # around them, and the checks chip their results hand over never reached the chat.
        self.seed_checks('SELECT SUM(missing_column) FROM site.work')
        self.run.check()
        out = self.run.check_all()
        self.assertEqual((out['ran'], out['passed']), (2, 1))
        self.assertEqual([(f['kind'], f['name']) for f in out['failed']], [('saved query', 'work-total')])
        self.assert_progress('complete-with-held-items', 2)

    def test_one_call_check_is_refused_where_each_statement_runs_on_a_warehouse(self):
        from unittest import mock
        self.seed_checks()
        warehouse = {'kind': 'warehouse', 'dialect': 'snowflake', 'tool': 'snow__sql_exec_tool'}
        with mock.patch.object(self.run, 'execution_binding', return_value=warehouse), \
                self.assertRaisesRegex(ValueError, 'check-query and check-metric'):
            self.run.check_all()

    def test_failed_check_keeps_held_status_after_another_candidate_succeeds(self):
        import local_data
        self.seed_checks('SELECT SUM(missing_column) FROM site.work')
        self.run.check()
        with self.assertRaises(local_data.DataError):
            self.run.check_query({'name': 'work-total'})
        self.assert_progress('complete-with-held-items', 2)
        self.run.check_metric({'name': 'total-1'})
        self.assert_progress('complete-with-held-items', 2)

    def test_failed_individual_check_does_not_complete_unchecked_candidates(self):
        import local_data
        self.seed_checks('SELECT SUM(missing_column) FROM site.work')
        with self.assertRaises(local_data.DataError):
            self.run.check_query({'name': 'work-total'})
        self.assert_progress('running', 1)

    def test_changed_definition_reopens_checks_even_after_collection_finished(self):
        card = self.seed_checks()
        self.run.check()
        card['definition']['formula'] = 'SUM(cost) * 2'
        self.run.write(self.run.context / 'metrics.json', [card])
        self.run.check_query({'name': 'work-total'})
        self.assert_progress('running', 1)


class WarehouseCheckResults(unittest.TestCase):
    """On a warehouse the checks run with the recorded read-only tool. The check commands hand over the exact statement,
    then record what the tool returned, bound to the definition it checked, so the side page can show it tested."""
    setUp = fixtures.LocalProject.setUp

    def seed(self):
        fixtures.LocalProject.seed(self)
        self.run.survey(self.estate)
        self.run.write(self.run.root / 'state.json', {'warehouse': {
            'kind': 'snowflake', 'dialect': 'snowflake', 'via': 'atlan', 'tool': 'snowflake__run_query'}})
        card = metric()
        card['definition'].update(spec_version=fixtures.mine.METRIC_SPEC, dialect='snowflake', examples=[
            {'source': 'declared:Cost', 'sql': 'SELECT SUM(cost) FROM site.work'}])
        statement = query()
        statement['definition']['dialect'] = 'snowflake'
        self.run.write(self.run.context / 'metrics.json', [card])
        self.run.write(self.run.context / 'queries.json', [statement])
        return card

    def checks(self):
        path = self.run.context / 'candidate-checks.json'
        return self.run.read(path) if path.exists() else {}

    def test_a_warehouse_check_hands_over_the_exact_statement_and_records_nothing(self):
        self.seed()
        for check, name, sql in ((self.run.check_metric, 'total-1', 'SUM(site.work.cost)'),
                                 (self.run.check_query, 'work-total', 'SELECT SUM(cost) FROM site.work')):
            handed = check({'name': name})
            self.assertEqual(handed['status'], 'run_on_warehouse')
            self.assertIn(sql, handed['sql'])
            self.assertIn('"result"', handed['next'])
        self.assertEqual(self.checks(), {})

    def test_a_warehouse_result_is_recorded_against_the_definition_it_checked(self):
        import side_page
        from run_facts import RunFacts
        card = self.seed()
        self.run.check_metric({'name': 'total-1', 'result': {'rows': [[34.75]]}})
        self.run.check_query({'name': 'work-total', 'result': {'rows': [[34.75]]}})
        facts = RunFacts(self.run.root)
        self.assertTrue(facts.checks_over)
        self.assertEqual((facts.context['passed'], facts.context['need_look']), (2, 0))
        snap = side_page.snapshot(self.run.root)
        self.assertEqual([q['status'] for q in snap['queries']], ['checked'])
        self.assertEqual(self.checks()['metric:total-1']['executor'], 'warehouse_tool')
        card['definition']['formula'] = 'SUM(site.work.cost) * 2'
        self.run.write(self.run.context / 'metrics.json', [card])
        self.assertEqual(next(c for c in metric_preview.candidates(self.run) if c['kind'] == 'metric')['status'], 'draft')

    def test_a_warehouse_error_holds_the_item_with_its_reason(self):
        from run_facts import RunFacts
        self.seed()
        self.run.check_query({'name': 'work-total', 'result': {'error': "Object 'SITE.WORK' does not exist or not authorized."}})
        entry = self.checks()['sql_query:work-total']
        self.assertEqual(entry['status'], 'held')
        self.assertIn('does not exist', entry['errors'][0])
        self.assertEqual(RunFacts(self.run.root).context['failed'], 1)

    def test_a_result_in_the_wrong_shape_is_refused_and_records_nothing(self):
        self.seed()
        for result in ({'rows': 'one'}, {'rows': [[{'nested': 1}]]}, {'rows': [[1]], 'error': 'x'}, {},
                       {'rows': [[1]] * 1001}, {'error': ''}):
            with self.subTest(result=result), self.assertRaises(ProjectError):
                self.run.check_query({'name': 'work-total', 'result': result})
        self.assertEqual(self.checks(), {})

    def test_on_local_data_the_helper_runs_the_check_itself(self):
        fixtures.SQLiteFlow.setUp(self)
        statement = query()
        statement['definition']['dialect'] = 'sqlite'
        self.run.write(self.run.context / 'queries.json', [statement])
        with self.assertRaisesRegex(ProjectError, 'runs it itself'):
            self.run.check_query({'name': 'work-total', 'result': {'rows': [[1]]}})


ACCOUNT_ID = '0015e00000EXAMPLE1'
RENEWAL_SQL = ('SELECT MAX(DATEDIFF(day, CURRENT_DATE, CONTRACT_END_DATE)) AS DAYS_TO_RENEWAL '
               'FROM AI_INPUTS.CX.ACCOUNT_OVERVIEW WHERE SALESFORCE_ID = :SFID')
SQL_ONLY_TOOL = {'name': 'example_sql_tool', 'input_schema': {'properties': {'sql': {'type': 'string'}}}}
BINDING_TOOL = {'properties': {'sql': {'type': 'string'}, 'bindings': {'type': 'object'}}}


class WarehouseInputBinding(unittest.TestCase):
    """A saved query with an account ID input, through a tool that takes only `sql` (the Customer 360 run of
    2026-11-30) and through one that binds. The checks and the answers decide the same way."""
    setUp = fixtures.LocalProject.setUp

    def seed(self, schema=SQL_ONLY_TOOL, typed=True):
        self.run.survey(self.estate)
        self.run.bind_warehouse('snowflake', 'example_sql_tool', schema)
        statement = query(RENEWAL_SQL)
        statement['definition'].update(dialect='snowflake', parameters=[{'name': 'SFID', 'data_type': 'string'}])
        if typed:
            statement['definition']['extensions'] = {'atlan_analytics': {'parameter_types': {'SFID': 'salesforce_id'}}}
        self.run.write(self.run.context / 'queries.json', [statement])
        payload = readbacks(RENEWAL_SQL)
        payload['artifacts'][0]['metadata']['definition'] = copy.deepcopy(statement['definition'])
        self.run.publication(payload)
        return statement, payload

    def ask(self, payload, **parameters):
        return self.run.answer({'readbacks': payload, 'artifact_id': 'sql_query_example', 'parameters': parameters,
                                'answer': {'question': 'How many days until this account renews?',
                                           'metrics': ['work-total']}})

    def checks(self):
        return self.run.read(self.run.context / 'candidate-checks.json')

    def test_the_capability_is_recorded_from_the_tool_schema(self):
        self.seed()
        self.assertEqual(self.run.execution_binding()['binds'], 'none')
        self.run.bind_warehouse('snowflake', 'example_sql_tool', BINDING_TOOL)
        self.assertEqual((self.run.execution_binding()['binds'], self.run.execution_binding()['bind_field']),
                         ('native', 'bindings'))
        with self.assertRaises(ProjectError):
            self.run.bind_warehouse('snowflake', 'example_sql_tool', {'properties': {}})

    def test_a_sql_only_tool_gets_the_released_sql_with_one_checked_literal(self):
        statement, payload = self.seed()
        handed = self.run.check_query({'name': statement['name'], 'parameters': {'SFID': ACCOUNT_ID}})
        plan = self.ask(payload, SFID=ACCOUNT_ID)
        expected = RENEWAL_SQL.replace(':SFID', "'%s'" % ACCOUNT_ID)
        self.assertEqual((handed['status'], handed['binding'], handed['sql']), ('run_on_warehouse', 'typed_literal', expected))
        self.assertEqual((plan['status'], plan['binding_mode'], plan['sql']), ('execute_in_host', 'typed_literal', expected))
        self.assertIn('valid Salesforce ID', plan['good_to_know'])
        self.assertIn('exactly as given', plan['next'])
        self.run.check_query({'name': statement['name'], 'parameters': {'SFID': ACCOUNT_ID}, 'result': {'rows': [[310]]}})
        entry = self.checks()['sql_query:' + statement['name']]
        self.assertEqual((entry['status'], entry['binding']), ('executed', 'typed_literal'))

    def test_a_binding_tool_gets_the_values_apart_on_both_paths(self):
        statement, payload = self.seed(BINDING_TOOL)
        handed = self.run.check_query({'name': statement['name'], 'parameters': {'SFID': ACCOUNT_ID}})
        plan = self.ask(payload, SFID=ACCOUNT_ID)
        for out in (handed, plan):
            self.assertEqual((out['sql'], out['parameters'], out['bind_field']), (RENEWAL_SQL, {'SFID': ACCOUNT_ID}, 'bindings'))
        self.assertEqual((handed['binding'], plan['binding_mode']), ('native', 'native'))

    def test_an_unsafe_value_is_held_on_both_paths_and_never_recorded_as_tested(self):
        import side_page
        from run_facts import RunFacts
        statement, payload = self.seed()
        bad = "x' OR 1=1 --"
        handed = self.run.check_query({'name': statement['name'], 'parameters': {'SFID': bad}})
        plan = self.ask(payload, SFID=bad)
        self.assertEqual((handed['status'], plan['status'], plan['binding_mode']), ('held', 'held', 'held'))
        self.assertNotIn('sql', handed)
        self.assertNotIn('sql', plan)
        self.assertIn('18-character Salesforce ID', plan['say'])
        with self.assertRaises(ProjectError):
            self.run.check_query({'name': statement['name'], 'parameters': {'SFID': bad}, 'result': {'rows': [[1]]}})
        entry = self.checks()['sql_query:' + statement['name']]
        self.assertEqual((entry['status'], entry['binding']), ('held', 'held'))
        self.assertEqual([q['status'] for q in side_page.snapshot(self.run.root)['queries']], ['look'])
        self.assertEqual(RunFacts(self.run.root).context['passed'], 0)

    def test_an_untyped_input_is_held_and_a_missing_one_is_asked_for(self):
        statement, payload = self.seed(typed=False)
        self.assertEqual(self.ask(payload, SFID=ACCOUNT_ID)['status'], 'held')
        statement, payload = self.seed()
        asked = self.ask(payload)
        self.assertEqual((asked['status'], asked['ask']), ('needs_input', 'Which account? Give its 18-character Salesforce ID.'))
        self.assertNotIn('sql', asked)
        with self.assertRaises(ProjectError):
            self.run.check_query({'name': statement['name']})

    def test_the_ready_question_says_a_parameterised_query_asks_for_its_input(self):
        import questions
        import side_page
        from run_facts import RunFacts
        statement, _ = self.seed()
        self.run.check_query({'name': statement['name'], 'parameters': {'SFID': ACCOUNT_ID}, 'result': {'rows': [[310]]}})
        picked = questions._supported(side_page.details(RunFacts(self.run.root)))
        self.assertEqual([o['description'] for o in picked], ['Work total · a saved query · asks which account first'])

    def test_a_metric_check_writes_its_card_input_in_the_same_way(self):
        self.seed()
        card = metric()
        card['definition'].update(spec_version=fixtures.mine.METRIC_SPEC, dialect='snowflake',
                                  mandatory_filters=['site.work.account = {{SFID}}'], examples=[
                                      {'source': 'declared:Cost', 'sql': 'SELECT SUM(cost) FROM site.work'}])
        card['definition']['source']['parameters'] = [{'name': 'SFID', 'datatype': 'string', 'default': None}]
        card['definition']['extensions']['atlan_analytics']['parameter_types'] = {'SFID': 'salesforce_id'}
        self.run.write(self.run.context / 'metrics.json', [card])
        handed = self.run.check_metric({'name': 'total-1', 'parameters': {'SFID': ACCOUNT_ID}})
        self.assertEqual(handed['binding'], 'typed_literal')
        self.assertIn("site.work.account = '%s'" % ACCOUNT_ID, handed['sql'])
        self.assertNotIn('{{SFID}}', handed['sql'])


@unittest.skipUnless(fixtures.HAS_DUCKDB, 'Use an existing approved DuckDB runtime.')
class SQLRegression(unittest.TestCase):
    setUp = fixtures.DuckDBFlow.setUp

    def test_explicit_database_binding_is_independent_of_source_folder(self):
        selected = self.root / 'selected.duckdb'
        self.database.rename(selected)
        self.run.bind(selected, ['site.work'])
        self.assertEqual(self.run.execute({'sql': 'SELECT SUM(cost) FROM site.work'})['rows'], [['34.75']])

    def test_metric_example_execution_is_revision_bound_and_labeled_precisely(self):
        import context_contracts as mine
        body = metric()
        body['definition']['spec_version'] = mine.METRIC_SPEC
        body['definition']['examples'] = [{'source': 'declared:Cost', 'sql': 'SELECT SUM(cost) FROM site.work'}]
        self.run.write(self.run.context / 'metrics.json', [body])
        result = self.run.check_metric({'name': 'total-1', 'example_index': 0})
        self.assertEqual(result['rows'], [['34.75']])
        self.run.check()
        self.assertEqual(metric_preview.candidates(self.run)[0]['status'], 'example_executed')
        self.assertIn('formula equivalence not established', self.run.preview())
        body['definition']['formula'] = 'SUM(site.work.cost) * 2'
        self.run.write(self.run.context / 'metrics.json', [body])
        self.assertEqual(metric_preview.candidates(self.run)[0]['status'], 'draft')
    def test_case_insensitive_identifiers_and_cte_column_lists(self):
        for sql in ('SELECT SUM(cost) FROM SITE.WORK', 'SELECT SUM(cost) FROM "SITE"."WORK"',
                    'WITH totals(value) AS (SELECT SUM(cost) FROM site.work) SELECT value FROM totals',
                    'WITH totals(value) AS (SELECT SUM(cost) FROM site.work), other(n) AS (SELECT 1) SELECT value FROM totals'):
            with self.subTest(sql=sql):
                self.assertEqual(self.run.execute({'sql': sql})['rows'], [['34.75']])

    def test_cte_alias_does_not_hide_function_use_elsewhere(self):
        with self.assertRaises(ValueError):
            self.run.execute({'sql': 'WITH query(value) AS (SELECT 1) SELECT * FROM query(\'SELECT 1\')'})

    def test_a_request_naming_other_parameters_holds_nothing(self):
        import local_data
        self.run.write(self.run.context / 'queries.json', [query(
            'SELECT SUM(cost) FROM site.work WHERE kind={{kind}}')])
        with self.assertRaisesRegex(local_data.ParameterError, 'bindings: kind'):
            self.run.check_query({'name': 'work-total', 'parameters': {}})
        self.run.check_query({'name': 'work-total', 'parameters': {'kind': 'build'}})
        self.assertNotEqual(metric_preview.candidates(self.run)[0]['status'], 'held')

    def test_failed_parameter_sample_remains_held_after_successful_sample_and_schema_check(self):
        self.run.write(self.run.context / 'queries.json', [query(
            'SELECT SUM(cost) / COUNT(*) FROM site.work WHERE kind={{kind}}')])
        self.run.check_query({'name': 'work-total', 'parameters': {'kind': 'build'}})
        # 0/0 returns NaN and is correctly refused by the local executor.
        bodies = [query('SELECT COUNT(*) * 1.0 / COUNT(*) FROM site.work WHERE kind={{kind}}')]
        self.run.write(self.run.context / 'queries.json', bodies)
        with self.assertRaises(ValueError):
            self.run.check_query({'name': 'work-total', 'parameters': {'kind': 'missing'}})
        self.run.check_query({'name': 'work-total', 'parameters': {'kind': 'build'}})
        self.run.check()
        self.assertEqual(metric_preview.candidates(self.run)[0]['status'], 'held')
        bodies[0]['source_id'] = 'example/shape-cost'
        self.run.write(self.run.context / 'queries.json', bodies)
        import context_contracts as mine
        plan = mine.cmd_check(SimpleNamespace(dir=self.run.context))
        self.assertTrue(any('parameter sample failed' in r['error'] for r in plan['first_refusals']))
        self.assertFalse(self.run.read(self.run.context / 'plan.json')['queries'][0]['ok'])


if __name__ == '__main__':
    unittest.main()
