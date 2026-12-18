"""A check's picked fixes, applied by number: `metrics edit --evals <ev> --fix <n>` reads fix n from fixes.json itself.
Validation of PR 270 at 89466741 (2026-12-04): the model wrote each fix's request file by hand from fixes.json."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
import unittest.mock

import test_local_project as fixtures
import test_metric_authoring as authoring
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/analytics-toolkit/scripts'))
from kit import metrics  # noqa: E402

TOOLKIT = Path(metrics.__file__).resolve().parents[1] / 'toolkit.py'


class FixByNumber(unittest.TestCase):
    setUp = fixtures.SQLiteFlow.setUp

    def check_folder(self):
        """Two metrics and the eval folder of a check that diagnosed one fix for each, shaped as ACC fixes writes them."""
        cost = authoring.CardExecution.card(self)
        build = json.loads(json.dumps(cost).replace("'rework'", "'build'"))
        build.update(name='build_cost', display_name='Build Cost')
        self.run.write(self.run.context / 'metrics.json', [cost, build])
        self.run.write(self.run.context / 'queries.json', [])
        ev = self.run.root.parent / 'evals' / 'run_t'
        (ev / 'work').mkdir(parents=True)
        (ev / 'work' / 'spec.json').write_text(json.dumps({'records': [
            {'id': 'q-01', 'question': 'What did rework cost?'}, {'id': 'q-02', 'question': 'What did building cost?'}]}))
        (ev / 'fixes.json').write_text(json.dumps([
            {'kind': 'metric', 'why': 'w', 'misses': ['q-01'], 'metric': 'Cost', 'rule_now': 'Cost is rework only.',
             'rule_proposed': 'Cost is rework, described as such.',
             'changes': [{'path': 'description', 'value': 'Cost of rework.'}]},
            {'kind': 'metric', 'why': 'w', 'misses': ['q-02'], 'metric': 'Build Cost', 'rule_now': 'One figure.',
             'rule_proposed': 'Build cost, described as such.',
             'changes': [{'path': 'description', 'value': 'Cost of building.'}]}]))
        return ev

    def test_fix_1_and_2_are_applied_by_number_with_no_request_file(self):
        ev = self.check_folder()
        out = subprocess.run([sys.executable, str(TOOLKIT), '--folder', str(self.run.root.parent), 'metrics', 'edit',
                              '--run-dir', str(self.run.root), '--evals', str(ev), '--fix', '1'],
                             capture_output=True, text=True)
        first = json.loads(out.stdout)
        self.assertEqual((first['status'], first['name'], first['version']), ('ok', 'cost', 2), out.stdout[:400])
        got = io.StringIO()
        with contextlib.redirect_stdout(got):
            metrics.edit(str(self.run.root), None, str(self.run.root.parent), str(ev), None, 2)
        second = json.loads(got.getvalue())
        self.assertEqual((second['status'], second['name']), ('ok', 'build_cost'))
        bodies = {b['name']: b for b in self.run.read(self.run.context / 'metrics.json')}
        self.assertEqual((bodies['cost']['description'], bodies['build_cost']['description']),
                         ('Cost of rework.', 'Cost of building.'))
        self.assertFalse(list(ev.glob('*request*')), 'no request file written')

    def test_the_fix_brings_its_misses_and_a_missing_fix_is_refused_with_the_way_on(self):
        ev = self.check_folder()
        sent = []
        real = metrics.edit_metric
        got = io.StringIO()
        with unittest.mock.patch.object(metrics, 'edit_metric', side_effect=lambda r, q: sent.append(q) or real(r, q)), \
                contextlib.redirect_stdout(got):
            metrics.edit(str(self.run.root), None, None, str(ev), None, 1)
        self.assertTrue(sent[0]['before'].startswith('Question 1, "What did rework cost?"'), sent[0])
        self.assertEqual(sent[0]['changes'], [{'path': 'description', 'value': 'Cost of rework.'}])
        got = io.StringIO()
        with contextlib.redirect_stdout(got):
            code = metrics.edit(str(self.run.root), None, None, str(ev), None, 3)
        refused = json.loads(got.getvalue())
        self.assertEqual((code, refused['status']), (2, 'blocked'))
        self.assertIn('No fix 3', refused['message'])
        self.assertIn('next', refused)

    def test_fixes_picked_again_after_they_were_applied_lead_to_the_test_again(self):
        # Validation of PR 270 at 89466741 (2026-12-04): fixes 1 and 2 picked again after both were applied; the edit
        # changed nothing and wrote no version, so job state named fix 1 forever.
        import time
        from kit import job as jobs
        ev = self.check_folder()
        with contextlib.redirect_stdout(io.StringIO()):
            for n in (1, 2):
                metrics.edit(str(self.run.root), None, None, str(ev), None, n)
        job, later = {'run_dir': str(self.run.root)}, {'picked': '1+2', 'pick_at': time.time() + 60}
        self.assertTrue(metrics.fix_in_place(str(self.run.root), 'Cost', [{'path': 'description', 'value': 'Cost of rework.'}]))
        self.assertFalse(metrics.fix_in_place(str(self.run.root), 'Cost', [{'path': 'description', 'value': 'Other.'}]))
        self.assertIn('test the same questions again', jobs.apply_move(job, ev, later)['say'])
        self.assertNotIn('--fix', jobs.apply_move(job, ev, later)['say'])
        bodies = self.run.read(self.run.context / 'metrics.json')
        bodies[1]['description'] = 'Changed back.'
        self.run.write(self.run.context / 'metrics.json', bodies)
        self.assertIn('--fix 2', jobs.apply_move(job, ev, later)['say'], 'a fix its metric no longer holds is named')


if __name__ == '__main__':
    unittest.main()
