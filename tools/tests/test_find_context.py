"""PROJECT find: the run's saved definitions a question's words name, each read whole."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analytics_run import SCRIPTS

sys.path.insert(0, str(SCRIPTS))
import find_context


def metric(name, description, examples=()):
    return {'id': 'metric_' + name.lower().replace(' ', '_'), 'kind': 'metric', 'name': name, 'description': description,
            'definition': {'examples': [{'question': q, 'sql': 'SELECT 1'} for q in examples]}}


class Find(unittest.TestCase):
    def setUp(self):
        self.run = Path(tempfile.mkdtemp())
        (self.run / 'context').mkdir()
        # A long file whose team word sits at the end of the last line of a long description: Haiku printed the file cut
        # at 6,000 characters and grepped for 200 characters either side of the word, and found nothing (Desktop,
        # 2026-12-10).
        filler = [metric(f'Filler {n}', 'Counts something on each job. ' * 40) for n in range(30)]
        self.items = filler + [
            metric('Material Waste', 'The value of delivered material that ended up in the skip on each job.'),
            metric('Gross Margin', 'Contract value less labour and materials on each job. '
                   'Your team calls this offcut: what each job leaves after crews and suppliers are paid.'),
            metric('Rework Cost', 'What rework labour cost on each job.', ['How much yard tax did each job cost us?'])]
        (self.run / 'context' / 'metrics.json').write_text(json.dumps(self.items))
        (self.run / 'context' / 'queries.json').write_text('[]')

    def test_a_word_a_description_names_finds_its_metric_over_the_everyday_meaning(self):
        got = find_context.find(self.run, 'What was the offcut on each of our jobs?')
        self.assertEqual([(n['name'], n['names']) for n in got['named']], [('Gross Margin', ['offcut'])])
        self.assertIn('even if it usually means something else', got['say'])
        self.assertEqual(len(got['all']), len(self.items))   # every definition, whole

    def test_an_example_question_names_its_metric_and_a_pair_of_words_counts(self):
        got = find_context.find(self.run, 'What was the yard tax on each of our jobs?')
        self.assertEqual(got['named'][0]['name'], 'Rework Cost')
        self.assertIn('yard tax', got['named'][0]['names'])

    def test_words_most_definitions_share_name_nothing(self):
        got = find_context.find(self.run, 'How many jobs are there?')
        self.assertEqual(got['named'], [])
        self.assertIn('Choose from all', got['say'])

    def test_the_command_prints_it(self):
        out = subprocess.run([sys.executable, str(SCRIPTS / 'project.py'), '--run-dir', str(self.run), 'find',
                              'What was the offcut on each of our jobs?'], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(out.stdout)['named'][0]['name'], 'Gross Margin')


if __name__ == '__main__':
    unittest.main()
