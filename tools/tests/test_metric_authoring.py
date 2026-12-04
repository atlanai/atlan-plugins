"""Exact execution checks for accepted metric contracts."""
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/analytics-build/scripts'
sys.path.insert(0, str(SCRIPTS))
import context_contracts as mine
import test_local_project as fixtures
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/analytics-toolkit/scripts'))
from kit import metrics  # noqa: E402


class CardExecution(unittest.TestCase):
    setUp = fixtures.SQLiteFlow.setUp
    def card(self):
        return {'name': 'cost', 'display_name': 'Cost', 'description': 'Recorded cost.',
                'definition': {'spec_version': mine.METRIC_SPEC, 'version': 1, 'dialect': 'sqlite',
                    'formula': 'SUM(cost_rows.cost)', 'aggregation': {'type': 'sum'},
                    'output': {'alias': 'cost', 'datatype': 'decimal'},
                    'source': {'entity': 'cost_rows', 'alias': 'cost_rows',
                               'sql': "(SELECT cost FROM site.work WHERE kind = 'rework')"},
                    'extensions': {'atlan_analytics': {'declared': ['example:Cost']}},
                    'mandatory_filters': [], 'examples': [
                        {'source': 'declared:example', 'sql': "SELECT SUM(cost) FROM site.work WHERE kind = 'rework'"}]}}

    def save(self, card):
        self.run.write(self.run.context / 'metrics.json', [card])
        self.run.write(self.run.context / 'queries.json', [])


    def test_example_success_cannot_hide_invalid_outer_filter(self):
        card = self.card()
        card['definition']['mandatory_filters'] = ["site.work.kind = 'rework'"]
        self.save(card)
        with self.assertRaises(ValueError): self.run.check_metric({'name': 'cost'})
        check = self.run.read(self.run.context / 'candidate-checks.json')['metric:cost']
        self.assertEqual(check['status'], 'held')
        card['definition']['mandatory_filters'] = []
        self.save(card)
        self.run.check_metric({'name': 'cost'})
        check = self.run.read(self.run.context / 'candidate-checks.json')['metric:cost']
        self.assertEqual(check['composition']['rows'], [[14.75]])
        self.assertEqual(check['composition']['coverage'], 'formula_source_mandatory_filters')

    def test_edit_metric_keeps_the_old_version_and_refuses_a_failing_rule(self):
        self.save(self.card())
        out = metrics.edit_metric(self.run, {'name': 'cost', 'changes': [
            {'path': 'source.sql', 'value': "(SELECT cost FROM site.work WHERE kind <> 'rework')"},
            {'path': 'examples', 'value': [{'source': 'declared:example',
                                            'sql': "SELECT SUM(cost) FROM site.work WHERE kind <> 'rework'"}]}]})
        card = self.run.read(self.run.context / 'metrics.json')[0]
        self.assertEqual((out['version'], card['definition']['version']), (2, 2))
        self.assertIn("<> 'rework'", card['definition']['source']['sql'])
        self.assertIn("= 'rework'", self.run.read(Path(out['previous']))['definition']['source']['sql'])
        metrics.edit_metric(self.run, {'name': 'cost', 'changes': [{'path': 'description', 'value': 'Cost of non-rework work.'}]})
        self.assertEqual(self.run.read(self.run.context / 'metrics.json')[0]['description'], 'Cost of non-rework work.')
        with self.assertRaises(ValueError):
            metrics.edit_metric(self.run, {'name': 'cost', 'changes': [{'path': 'source.sql', 'value': '(SELECT nope FROM nowhere)'}]})
        self.assertEqual(self.run.read(self.run.context / 'metrics.json')[0]['definition']['version'], 3)
        with self.assertRaises(ValueError):
            metrics.edit_metric(self.run, {'name': 'cost', 'changes': [{'path': 'version', 'value': 9}]})

    def test_a_refused_query_or_edit_leaves_the_run_progress_as_it_was(self):
        import json, subprocess, progress
        self.save(self.card())
        progress.update(self.run, 'check', 'complete')
        request = self.run.root / 'bad.json'
        toolkit = Path(metrics.__file__).parents[1] / 'toolkit.py'
        for argv, body in (([str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root), 'execute'],
                            {'sql': 'SELECT nope FROM nowhere'}),
                           ([str(toolkit), 'metrics', 'edit', '--run-dir', str(self.run.root)],
                            {'name': 'cost', 'changes': [{'path': 'version', 'value': 9}]})):
            request.write_text(json.dumps(body))
            out = subprocess.run([sys.executable, *argv, str(request)], capture_output=True, text=True)
            self.assertEqual(json.loads(out.stdout)['status'], 'blocked', argv[0])
            self.assertEqual(self.run.read(self.run.root / 'progress.json')['status'], 'complete', argv[0])

    def test_execute_takes_its_request_on_stdin_so_no_request_file_is_needed(self):
        # Scenario runs (2026-12-02): a request file in /tmp, a symlink on macOS, was refused at every answer step.
        import json, subprocess
        self.save(self.card())
        out = subprocess.run([sys.executable, str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root), 'execute', '-'],
                             input=json.dumps({'sql': 'SELECT COUNT(*) AS n FROM site.work'}), capture_output=True, text=True)
        result = json.loads(out.stdout)
        # Final evals (2026-12-02): `-` was compared as a Path to the string '-', so every stdin request fell through to
        # a file named "-" and came back blocked; this test accepted blocked and could not fail.
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(len(result['rows']), 1, result)
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03): a session's own script ran execute for a dashboard and its
        # rows were seen nowhere else; every query's rows are kept in the run, as they came back
        kept = [json.loads(line) for line in (self.run.root / 'results' / 'queries.jsonl').read_text().splitlines()]
        self.assertEqual(kept[-1], {'command': 'execute', 'columns': result.get('columns'), 'rows': result['rows']})

    def test_a_request_file_under_the_systems_tmp_alias_is_read_and_a_link_of_ones_own_is_not(self):
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03), demo-off-script turn 9: `execute
        # /tmp/ticketfuddle-dashboard/2.json` was refused six times, "Use an ordinary local path without symlinks.":
        # on macOS /tmp is the system's link to /private/tmp, so every working folder under /tmp or the temp folder was.
        import json, shutil, subprocess, tempfile, uuid
        import layout
        tmp = Path('/tmp')
        if not tmp.is_symlink():
            self.skipTest('/tmp is no system alias here')
        self.save(self.card())
        folder = tmp / ('atlan-test-' + uuid.uuid4().hex[:8])
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder, True)
        request = folder / 'q.json'
        request.write_text(json.dumps({'sql': 'SELECT COUNT(*) AS n FROM site.work'}))
        out = subprocess.run([sys.executable, str(SCRIPTS / 'project.py'), '--run-dir', str(self.run.root), 'execute',
                              str(request)], capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout)['status'], 'ok', out.stdout)
        self.assertFalse(layout.linked(request))
        (folder / 'link').symlink_to(Path(tempfile.gettempdir()), target_is_directory=True)
        self.assertTrue(layout.linked(folder / 'link' / 'q.json'))   # a link someone made is still refused

    def test_edit_metric_reaches_the_embedded_card_notes(self):
        card = self.card()
        card['definition']['extensions']['metrics_agent'] = {'card': {'gotchas': ['rework is not billable'], 'formula': 'x'}}
        self.save(card)
        metrics.edit_metric(self.run, {'name': 'cost', 'changes': [
            {'path': 'extensions.metrics_agent.card.gotchas', 'value': ['rework is billable']}]})
        saved = self.run.read(self.run.context / 'metrics.json')[0]['definition']['extensions']['metrics_agent']['card']
        self.assertEqual(saved['gotchas'], ['rework is billable'])

    def test_metric_is_found_by_its_display_name_or_slug(self):
        card = self.card()
        card['name'] = 'Gross Margin'
        self.save(card)
        for name in ('gross-margin', 'metric:gross-margin', 'GROSS MARGIN'):
            self.run.check_metric({'name': name})
        self.assertIn('metric:Gross Margin', self.run.read(self.run.context / 'candidate-checks.json'))
        with self.assertRaises(ValueError) as refused:
            self.run.check_metric({'name': 'margin'})
        self.assertIn('Saved: metric:Gross Margin', str(refused.exception))

    def test_formula_uses_its_own_parameter_bindings(self):
        card = self.card()
        card['definition'].update(formula='SUM(site.work.cost)',
                                 source={'entity': 'site.work', 'alias': 'work', 'table': 'site.work'})
        card['definition']['examples'][0].update(sql='SELECT SUM(cost) FROM site.work WHERE kind = :kind',
                                               parameters={'kind': 'rework'})
        self.save(card)
        self.run.check_metric({'name': 'cost', 'parameters': {'kind': 'rework'}})
        check = self.run.read(self.run.context / 'candidate-checks.json')['metric:cost']
        self.assertEqual(check['composition']['rows'], [[34.75]])


    def test_scalar_lookup_checks_for_a_second_row_even_with_limit_one(self):
        card = self.card()
        card['definition'].update(formula='site.work.cost', aggregation={'type': 'custom'},
                                 source={'entity': 'site.work', 'alias': 'work', 'table': 'site.work'})
        self.save(card)
        result = self.run.check_metric({'name': 'cost', 'limit': 1})
        self.assertFalse(result['passed'])
        self.assertIn('more than one row', result['errors'][0])
        self.run.check()
        check = self.run.read(self.run.context / 'candidate-checks.json')['metric:cost']
        self.assertEqual(check['status'], 'held')
        self.assertIn('more than one row', check['errors'][0])

    def test_local_and_warehouse_metrics_use_expected_values(self):
        self.save(self.card())
        result = self.run.check_metric({'name': 'cost', 'expected_value': 100})
        self.assertFalse(result['passed'])
        self.assertIn('differs from the expected value', result['errors'][0])
        result = self.run.check_metric({'name': 'cost', 'expected_value': 14.75})
        self.assertEqual(result['rows'], [[14.75]])

        import metric_preview
        item = metric_preview.candidates(self.run)[0]
        result = self.run.record_warehouse_check(
            item, 'metric', {'result': {'rows': [[4500000]], 'expected': 107000}}, [])
        self.assertFalse(result['passed'])
        result = self.run.record_warehouse_check(
            item, 'metric', {'result': {'rows': [[107000]], 'expected': 107000}}, [])
        self.assertTrue(result['passed'])
