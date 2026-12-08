"""The demo's accuracy check runs a fixed set per sample, stored whole like any eval set: 8 questions in the analysts'
voice, each with its trusted SQL, the metric it tests and its class (3 easy, 3 rule, 2 hard). Known answers are never
stored: CHECK load works them out by running the trusted SQL on the sample's data. The demo drafts no questions."""
import json
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import test_local_project as fixtures
from project import Project
from context_state import resolve_run

SKILL = fixtures.ROOT / 'plugins/atlanai-analytics/skills/analytics-demo'
SAMPLES = SKILL / 'assets'
sys.path.insert(0, str(fixtures.ROOT / 'plugins/atlanai-analytics/skills/analytics-toolkit/scripts'))
import kit.source  # noqa: E402
import test_eval_scope  # noqa: E402

SET = 'demo-check.jsonl'
ROW = {'id', 'question', 'sql', 'tests', 'from', 'generated', 'class'}
MIX = {'easy': 3, 'rule': 3, 'hard': 2}
# Each hard question's house word: what the firm's staff call a metric the build makes.
LINGO = {'yard': {'demo-07': 'on the tools', 'demo-08': 'offcut'},
         'box-office': {'demo-07': 'turnout', 'demo-08': 'skim'}}


def shipped(demo):
    return [json.loads(line) for line in (SAMPLES / demo / 'evals' / SET).read_text().splitlines() if line.strip()]


class ShippedSets(unittest.TestCase):
    def test_each_sample_ships_eight_questions_three_easy_three_rule_two_hard(self):
        # The owner, 2026-12-04: column names only ~40%, with metrics ~70%, after one fix ~80%. Easy questions a
        # column-name agent answers; rule ones need a metric's definition; hard ones miss even with metrics, and one
        # fix to an existing metric repairs each.
        for demo in kit.source.demos(SAMPLES):
            with self.subTest(demo=demo):
                rows = shipped(demo)
                self.assertEqual(len(rows), 8)
                self.assertEqual({c: sum(r['class'] == c for r in rows) for c in MIX}, MIX)
                self.assertEqual(len({r['id'] for r in rows}), 8)
                for r in rows:
                    # The shape a brought set has, plus its class: no stored answer of any kind.
                    self.assertEqual(set(r), ROW, r['id'])
                    self.assertTrue(r['generated'], 'shown and asked before it runs, as a set written for this agent')
                    self.assertTrue(r['question'].endswith('?'), r['id'])
                    if r['class'] != 'easy':
                        self.assertTrue(r['tests'], f"{r['id']}: a rule or hard question names the metric it tests")

    def test_each_trusted_sql_returns_its_answer_on_its_samples_data(self):
        # Easy and rule questions answer with one value. A hard one may ask for a breakdown, such as billable
        # utilisation per crew: the scorer compares result tables, so its answer is one row per label, each unique.
        for demo in kit.source.demos(SAMPLES):
            with self.subTest(demo=demo), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp).resolve()
                placed = kit.source.open_demo(SAMPLES, demo, folder)
                run_dir = resolve_run(folder)
                run = Project(run_dir)
                run.survey(placed['working_folder'])
                asked = kit.source.requests(SAMPLES, demo, run_dir)
                run.prepare(json.loads(Path(asked['prepare']).read_text()))
                db = sqlite3.connect(':memory:')
                db.execute('ATTACH DATABASE ? AS ' + asked['schema'], (asked['database'],))
                for r in shipped(demo):
                    got = db.execute(r['sql']).fetchall()
                    self.assertTrue(got, r['id'])
                    self.assertFalse([v for row in got for v in row if v is None], r['id'])
                    if r['class'] == 'hard' and len(got) > 1:
                        self.assertLessEqual(len(got), 100, f"{r['id']}: an answer, not a list of records")
                        self.assertTrue(all(len(row) == 2 for row in got), f"{r['id']}: a label and its value")
                        self.assertEqual(len({row[0] for row in got}), len(got), f"{r['id']}: one row per label")
                        continue
                    self.assertEqual(len(got), 1, f"{r['id']}: one answer row")
                    self.assertEqual(len(got[0]), 1, f"{r['id']}: one answer value")

    def test_each_hard_question_uses_a_house_word_the_build_cannot_read(self):
        # The owner, 2026-12-05: a hard question misses on the recommended build (dashboard and past queries) because
        # it uses the firm's own word for a metric, one no dashboard tile, past query or data value holds, so no built
        # metric carries it. The check's fix adds the word to that metric's examples or description.
        for demo in kit.source.demos(SAMPLES):
            with self.subTest(demo=demo):
                built_from = ' '.join(p.read_bytes().decode('utf-8', 'ignore') for p in (SAMPLES / demo).rglob('*')
                                      if p.is_file() and not {'evals', 'trident'}.intersection(p.relative_to(SAMPLES / demo).parts)).lower()
                hard = [r for r in shipped(demo) if r['class'] == 'hard']
                self.assertEqual(sorted(LINGO[demo]), sorted(r['id'] for r in hard))
                for r in hard:
                    word = LINGO[demo][r['id']]
                    self.assertIn(word, r['question'].lower(), r['id'])
                    self.assertNotRegex(built_from, r'(?<![a-z])' + re.escape(word) + r'(?![a-z])', r['id'])

    def test_the_set_never_reaches_the_working_folder_the_build_surveys(self):
        # Its trusted SQL would read as past queries, and the build would learn the answers.
        for demo in kit.source.demos(SAMPLES):
            with self.subTest(demo=demo), tempfile.TemporaryDirectory() as tmp:
                placed = kit.source.open_demo(SAMPLES, demo, Path(tmp).resolve())
                self.assertFalse(list(Path(placed['working_folder']).rglob(SET)))
                self.assertFalse(any(p.startswith('evals/') for p in kit.source.files(SAMPLES, demo)))


class DemoCheckLoadsTheSamplesSet(unittest.TestCase):
    setUp, job, check = test_eval_scope.ScopeTest.setUp, test_eval_scope.ScopeTest.job, test_eval_scope.ScopeTest.check

    def test_the_demos_check_installs_its_samples_set_and_loads_it_with_no_draft(self):
        self.job(samples=str(SAMPLES), dataset='yard', check_started=True)
        res = self.check('start', '--project', str(self.tmp), '--questions', '8')
        installed = self.tmp / '.atlan-analytics' / 'evals' / 'sets' / SET
        self.assertEqual((res['next'], res['load']), ('load', str(installed)))
        self.assertNotIn('ask', res)
        # The load command whole, with this check's values: a bare "load" left --project to memory (validation, 7dca52d0).
        for part in (' load --project ', f'--file "{installed}"', ' --run '):
            self.assertIn(part, res['load_command'])
        self.assertEqual(installed.read_text(), (SAMPLES / 'yard' / 'evals' / SET).read_text())
        # Started again, it is not copied over the one the folder holds.
        kept = ''.join(installed.read_text().splitlines(keepends=True)[:7])
        installed.write_text(kept)
        self.assertEqual(self.check('start', '--project', str(self.tmp))['load'], str(installed))
        self.assertEqual(installed.read_text(), kept)

    def test_beside_other_sets_the_person_chooses_and_write_new_still_drafts(self):
        sets = self.tmp / '.atlan-analytics' / 'evals' / 'sets'
        sets.mkdir(parents=True)
        (sets / 'fixit-more.jsonl').write_text('{"question": "Q?", "sql": "SELECT 1", "generated": true}\n')
        self.job(samples=str(SAMPLES), dataset='yard', check_started=True)
        res = self.check('start', '--project', str(self.tmp), '--questions', '8')
        self.assertEqual([o['label'] for o in res['ask']['options']],
                         ['demo-check (8 questions)', 'fixit-more (1 question)', 'Write 8 new questions'])

    def test_a_check_outside_a_demo_installs_nothing(self):
        self.job()
        res = self.check('start', '--project', str(self.tmp))
        self.assertEqual(res['next'], 'generate')
        self.assertFalse((self.tmp / '.atlan-analytics' / 'evals' / 'sets').exists())

    def test_the_demos_check_move_drafts_no_questions(self):
        flow = json.loads((SKILL / 'flow.json').read_text())
        move = next(o for o in flow['questions']['demo.ask.after_answer']['options'] if o['id'] == 'check')['leads_to']
        self.assertNotIn('SCOPE pick', move['say'].split('Write')[0], 'the sample ships its set: nothing to pick')
        self.assertIn('CHECK load', move['say'])


if __name__ == '__main__':
    unittest.main()
