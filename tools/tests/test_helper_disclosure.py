"""Helpers start only behind a question that names them.

The question that starts a build or an accuracy check says helper agents in this chat can do the work, the shown-copy
rule does not ban that word, and no shipped line tells the session to go on without the person's go-ahead."""
import json
import re
import sys
import unittest

from analytics_run import ROOT, SCRIPTS

PLUGIN = ROOT / 'plugins/atlanai-analytics'
SKILLS = PLUGIN / 'skills'
for folder in (SCRIPTS, SKILLS / 'accuracy-check/scripts', SKILLS / 'eval-generation/scripts'):
    sys.path.insert(0, str(folder))
import check  # noqa: E402
import scope  # noqa: E402

NAMED = 'helper agents in this chat'
GO_ON_UNASKED = re.compile(
    r'without asking again|without another go-ahead|without an extra user decision|request permission to|'
    r'without asking for "done"|ask nothing until', re.I)


class TheQuestionThatStartsHelpersNamesThem(unittest.TestCase):
    def test_the_demo_build_card_names_helpers_and_the_progress_page(self):
        card = json.loads((SKILLS / 'analytics-demo/flow.json').read_text(encoding='utf-8'))
        text = ' '.join(self.find(card, 'demo.scope.build_from')['text'])
        self.assertIn(NAMED, text)
        self.assertIn('A page on this machine shows progress.', text)

    def test_the_own_data_first_card_names_helpers_and_the_progress_page(self):
        text = ' '.join((SKILLS / 'analytics-build/references/setup/intent.md').read_text(encoding='utf-8').split())
        opening = text[text.index('"I\'ll ask before testing a connection'):text.index('**A card holds its own text')]
        self.assertIn(NAMED, opening)
        self.assertIn('A page on this machine shows progress.', opening)
        self.assertIn("the first question the branch asks carries card 1's two sentences on helper agents", text)

    def test_the_accuracy_question_names_helpers_in_both_skills(self):
        for ask in (check.run_ask, scope.test_ask):
            for n in (1, 3):
                self.assertIn(NAMED, ask(n)['options'][0]['description'], (ask.__module__, n))

    def test_the_option_that_starts_a_check_names_helpers(self):
        source = (SCRIPTS / 'questions.py').read_text(encoding='utf-8')
        self.assertIn('I run the test with ' + NAMED + '.', source)

    def test_the_cards_that_start_a_check_on_an_existing_set_name_helpers(self):
        source = (SKILLS / 'accuracy-check/scripts/check.py').read_text(encoding='utf-8')
        self.assertIn('Helper agents in this chat write any new "', source)
        self.assertIn('"A helper agent in this chat answers each question fresh with metrics, "', source)

    def find(self, node, key):
        if isinstance(node, dict):
            if key in node:
                return node[key]
            node = list(node.values())
        for child in node if isinstance(node, list) else []:
            found = self.find(child, key)
            if found:
                return found
        return None


class NothingHidesHelpersOrSkipsTheGoAhead(unittest.TestCase):
    def test_the_conventions_do_not_ban_the_word_helper_from_shown_copy(self):
        text = (SKILLS / 'analytics-build/references/conventions.md').read_text(encoding='utf-8')
        banned = text[text.index('How the work is done stays out of shown copy'):text.index('Helpers are named before')]
        self.assertNotRegex(banned, r'\bhelper\b')
        self.assertIn('say that in one chat line first', text)

    def test_no_shipped_line_tells_the_session_to_go_on_without_the_go_ahead(self):
        for path in sorted(PLUGIN.rglob('*')):
            if path.suffix not in ('.md', '.py', '.json') or not path.is_file():
                continue
            found = GO_ON_UNASKED.findall(path.read_text(encoding='utf-8', errors='ignore'))
            self.assertEqual(found, [], str(path.relative_to(ROOT)))

    def test_the_readme_says_what_starts_helpers(self):
        text = ' '.join((PLUGIN / 'README.md').read_text(encoding='utf-8').split())
        self.assertIn('a build can use them to read sources and write the metrics', text)
        self.assertIn('The chat says so before the first one starts.', text)

    def test_the_readme_lists_the_usage_event_step_among_what_starts(self):
        text = ' '.join((PLUGIN / 'README.md').read_text(encoding='utf-8').split())
        starts = text[text.index('**Starts:**'):text.index('**To stop**')]
        self.assertIn('a background step that sends the usage events', starts)

    def test_the_listing_description_names_helpers(self):
        manifest = json.loads((PLUGIN / '.claude-plugin/plugin.json').read_text(encoding='utf-8'))
        self.assertIn('I can run helper agents in your session, and I say so first', manifest['description'])


if __name__ == '__main__':
    unittest.main()
