"""The regress stage: the agent's other scenarios against their previous run, question by question."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / 'plugins/atlanai-analytics/skills'
sys.path.insert(0, str(SKILLS / 'analytics-toolkit/scripts'))
from kit import flow, improvement, job, regress


class Regress(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.f = json.loads((SKILLS / 'analytics-demo/flow.json').read_text())
        rows = [{'number': 1, 'title': '"Offcut" answered as material waste', 'metric': 'Gross Margin', 'status': 'held',
                 'released_version': 2, 'scenario': {'id': 'demo-08'}},
                {'number': 2, 'title': '"On the tools" worked out with its own rule', 'metric': 'Billable Utilisation',
                 'status': 'held', 'released_version': 2, 'scenario': {'id': 'demo-07'}}]
        self.j = {'_flow': self.f, 'picks': {'demo.improve.gaps': 'fix'}, 'intent_improve': True, 'fixes_applied': True, 'fixes_tested': True, 'improve_run_dir': self.folder,
                  'improve': {'issues': rows, 'regress': {
                      'evals': self.folder, 'scenarios': ['demo-01', 'demo-06'], 'attempt': 0, 'results': {},
                      'questions': {'demo-01': 'How many jobs are there?', 'demo-06': "What was each crew member's brew rate?"},
                      'previous': {'demo-01': True, 'demo-06': False}}}}
        patch.object(regress, 'save_job').start()
        self.published = patch.object(regress, 'publish_today').start()   # Atlan writes are tested on their own below
        patch.object(regress, 'reply', side_effect=lambda f, j, out, move=None: {**out, 'next': move}).start()
        self.addCleanup(patch.stopall)

    def scored(self, **passes):
        return [{'prompt_id': k.replace('_', '-'), 'grade': {'pass': int(v)}, 'answer': 'a'} for k, v in passes.items()]

    def test_the_same_failures_as_before_are_not_a_regression(self):
        regress.collect(self.folder, self.j, self.scored(demo_01=True, demo_06=False))
        self.assertTrue(self.j['regressions_tested'])
        self.published.assert_called_once()   # today's run goes to Atlan against the baseline
        said = regress.moved(self.j)
        self.assertIn('Before your changes: 1 of 2 right (50%)\n█████░░░░░', said)
        self.assertIn('After your changes: 1 of 2 right (50%)\n█████░░░░░', said)
        self.assertIn('Nothing broke.', said)
        self.assertFalse(self.j['improve_open'])
        self.assertIn('Nothing else broke because of them.', improvement.closing(self.j))

    def test_a_break_is_answered_again_once_before_it_counts(self):
        out = regress.collect(self.folder, self.j, self.scored(demo_01=False, demo_06=False))
        self.assertEqual(out['retry'], ['demo-01'])
        self.assertFalse(self.j.get('regressions_tested'))
        # Asked again as its own variant: since #344 collect scores only a variant's first answer, and a second rep in
        # the baseline was never scored (codex-18, 2026-12-14).
        self.assertIn('--variant retry --reps 1 --questions demo-01', out['next']['say'])
        self.assertIn('--agent retry:<case>', out['next']['say'])
        # Right on the second answer: noise, not a regression. Read from the check's files, the retry's row last.
        for variant, rows in (('baseline', self.scored(demo_01=False, demo_06=False)), ('retry', self.scored(demo_01=True))):
            path = Path(self.folder) / 'hillclimb' / variant / 'results.jsonl'
            path.parent.mkdir(parents=True)
            path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        with patch.object(regress, 'run', return_value={}):
            regress.collect(self.folder, self.j)
        self.assertTrue(self.j['regressions_tested'])
        self.assertIn('Nothing broke.', regress.moved(self.j))

    def test_a_confirmed_break_is_explained_then_opens_the_done_card_for_its_change(self):
        regress.collect(self.folder, self.j, self.scored(demo_01=False, demo_06=False))
        out = regress.collect(self.folder, self.j, self.scored(demo_01=False))
        self.assertTrue(out['next']['run'].startswith('regress explain --scenario demo-01'))
        self.assertFalse(self.j['regressions_tested'])
        with self.assertRaises(flow.FlowError):
            regress.explain(self.folder, self.j, 'demo-01', '3', 'It read the changed margin rule.')
        regress.explain(self.folder, self.j, 'demo-01', '1', 'It read the changed margin rule for a job count.')
        self.assertTrue(self.j['regressions_tested'])
        self.assertTrue(self.j['improve_open'])
        self.assertIn('Broke after the Offcut change: "How many jobs are there?"', regress.moved(self.j))
        self.assertNotIn('YOUR AGENT GOT BETTER', improvement.closing(self.j))   # no banner when something broke
        card = improvement.compose(self.j, 'done')   # its options' wording is flow.json's
        self.assertTrue(card['text'].startswith('The Offcut change fixed its question but broke another: How many jobs'))

    def test_setup_publishes_the_set_and_the_recorded_baseline_then_regress_reads_it_back(self):
        # The baseline is a real recorded run (2026-12-09), published at setup and read back from Atlan, never local.
        made, posts, patches = {}, [], []
        def find_or_create(path, body, ws):
            made[body['name']] = {'id': 'id_' + body['name'], **body}
            return made[body['name']]
        state = self.j['improve']
        state.update(workspace_id='ws1', agent_id='agent_1', dataset_id='dataset_1', agent_name='Fixit job profit agent')
        rows = [{'id': 'demo-01', 'question': 'How many jobs are there?', 'sql': 'SELECT 1'}]
        recorded = {'recorded_at': '2026-12-09', 'model': 'claude-haiku-5-5', 'note': 'n',
                    'results': [{'id': 'demo-01', 'question': 'How many jobs are there?', 'pass': True, 'answer': '10', 'sql': 'SELECT 1'}]}
        with patch.object(regress, 'scenario_set', return_value=rows), patch.object(regress, 'fixture', return_value=recorded), \
             patch.object(regress, 'sample_config', return_value={'agent_slug': 'fixit'}), \
             patch.object(regress, 'find_or_create', side_effect=find_or_create), patch.object(regress, 'listing', return_value=[]), \
             patch.object(regress, 'request', side_effect=lambda m, p, b=None, **k: {} if m == 'get' else (posts if m == 'post' else patches).append((p, b)) or {}):
            regress.publish_baseline(self.folder, self.j)
        record = made['fixit-demo-01']
        self.assertNotIn('SELECT 1', json.dumps(record['expected']))   # the answer key stays local: only its digest
        self.assertEqual(made['fixit-baseline']['subject_id'], 'agent_1')
        self.assertEqual(posts[0][1]['scores'], {'result_match': 1.0})
        self.assertEqual(posts[0][1]['dataset_record_id'], 'id_fixit-demo-01')
        self.assertEqual(patches[0][1]['experiment_status'], 'completed')
        # Like Atlan: a listing carries the envelope only; status, case and scores are in each artifact's metadata.
        listed = {'registry:/artifacts/experiment': [{'id': 'experiment_b', 'name': 'fixit-baseline'}],
                  'registry:/artifacts/experiment_result': [{'id': 'r1', 'name': 'fixit-baseline-demo-01'}, {'id': 'r6', 'name': 'fixit-baseline-demo-06'}]}
        heads = {'registry:/artifacts/experiment/experiment_b': {'metadata': {'experiment_status': 'completed'}},
                 'registry:/artifacts/experiment_result/r1': {'metadata': {'case_id': 'demo-01', 'scores': {'result_match': 1.0}}},
                 'registry:/artifacts/experiment_result/r6': {'metadata': {'case_id': 'demo-06', 'scores': {'result_match': 0.0}}}}
        with patch.object(regress, 'sample_config', return_value={'agent_slug': 'fixit'}), \
             patch.object(regress, 'request', side_effect=lambda m, path, *a, **k: heads.get(path, {})), \
             patch.object(regress, 'listing', side_effect=lambda path, **q: listed.get(path, [])):
            self.assertEqual(regress.previous_run(self.j), {'demo-01': True, 'demo-06': False})
        self.assertEqual(state['baseline_experiment_id'], 'experiment_b')

if __name__ == '__main__':
    unittest.main()
