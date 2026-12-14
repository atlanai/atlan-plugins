"""Every toolkit result names the exact command that runs the toolkit, so a new turn never rebuilds the path."""
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/analytics-toolkit/scripts/toolkit.py'


class ToolkitPathTest(unittest.TestCase):
    def test_a_refused_result_names_the_toolkits_own_command(self):
        # Codex, PR 270 at 1ba33428, turn 9: "undefined/analytics-toolkit/scripts/toolkit.py"
        with tempfile.TemporaryDirectory() as folder:
            out = subprocess.run([sys.executable, str(TOOLKIT), '--folder', folder, 'job', 'state'],
                                 capture_output=True, text=True)
        result = json.loads(out.stdout)
        self.assertEqual(shlex.split(result['toolkit']), ['python3', str(TOOLKIT.resolve()), '--folder', str(Path(folder).resolve())])

    def test_failures_supply_a_stop_print_or_a_flow_move(self):
        sys.path.insert(0, str(TOOLKIT.parent))
        import toolkit
        from kit.flow import FlowError
        from kit.account import APIError
        for error in (APIError(403, 'registry:/artifacts/metric/private'),):
            got = toolkit.failure_reply(error, 'refused')
            self.assertEqual(got['next'], {'kind': 'stop'})
            self.assertEqual(got['print'], str(error))
            self.assertIn('Never compose options', got['relay'])
            self.assertNotIn('registry:', got['print'])
        for error in (FlowError('Choose a firm first.'), ValueError('Unreadable input.')):
            got = toolkit.failure_reply(error, 'refused')
            self.assertNotIn('print', got)
            self.assertEqual(got['next'], {'kind':'command','run':'job state'})
            self.assertIn('retry silently', got['relay'])
        move = {'kind': 'question', 'run': 'demo.improve.sign_in'}
        got = toolkit.failure_reply(FlowError('Sign in first.', move), 'refused')
        self.assertEqual(got['next'], move)
        self.assertNotIn('print', got)

    def test_folder_is_taken_before_the_noun_or_after_the_verb(self):
        # Desktop session, PR 270 at 2c94a2a9 (2026-12-04 19:48:09): `toolkit.py job state --folder .` failed
        # "unrecognized arguments: --folder .". Both places name the same folder; one before the noun stays when none follows.
        sys.path.insert(0, str(TOOLKIT.parent))
        import toolkit
        for argv in (['--folder', 'F', 'job', 'state'], ['job', 'state', '--folder', 'F'],
                     ['question', 'choose', 'demo.x.y', '--folder', 'F'], ['--folder', 'F', 'metrics', 'step', '--model', 'm']):
            self.assertEqual(toolkit.parser().parse_args(argv).folder, 'F', argv)
        self.assertEqual(toolkit.parser().parse_args(['job', 'state']).folder, '.')

    def test_metrics_edit_and_an_error_name_it_too(self):
        # Validation of PR 270 at 89466741 (2026-12-04): metrics edit's results (ok, judgement, no_change, blocked) and
        # the status:error path carried no `toolkit`.
        with tempfile.TemporaryDirectory() as folder:
            runs = [[sys.executable, str(TOOLKIT), '--folder', folder, 'metrics', 'edit', '--run-dir', folder,
                     str(Path(folder) / 'missing.json')],
                    [sys.executable, str(TOOLKIT), '--folder', folder, 'source', 'open', 'nope', folder,
                     '--samples', folder]]
            got = [json.loads(subprocess.run(argv, capture_output=True, text=True).stdout) for argv in runs]
        self.assertEqual([g['status'] for g in got], ['blocked', 'error'])
        for g in got:
            expected = ['python3', str(TOOLKIT.resolve())]
            if g['status'] == 'error':
                expected += ['--folder', str(Path(folder).resolve())]
            self.assertEqual(shlex.split(g['toolkit']), expected)


class CheckResultsNameTheToolkit(unittest.TestCase):
    def test_acc_and_check_results_in_a_job_name_the_toolkit_the_job_records(self):
        # Validation of PR 270 at 89466741 (2026-12-04): ACC result, ACC fixes and CHECK show, confirm and load name
        # toolkit steps (question get ...) and carried no toolkit command. The job records it; skills never share paths.
        import contextlib
        import io
        from unittest import mock
        sys.path.insert(0, str(TOOLKIT.parent))
        sys.path.insert(0, str(TOOLKIT.parents[2] / 'accuracy-check' / 'scripts'))
        import accuracy
        import check
        import kit.job
        with tempfile.TemporaryDirectory() as folder:
            kit.job.save_job(folder, {'name': 'demo', 'flow': 'f.json'})
            job = json.loads(next((Path(folder) / '.atlan-analytics').glob('*-job.json')).read_text())
        self.assertEqual(__import__('shlex').split(job['toolkit']), ['python3', str(TOOLKIT.resolve()), '--folder', str(Path(folder).resolve())])
        for module, argv, func in ((accuracy, ['result', '--evals', 'ev'], 'cmd_result'),
                                   (accuracy, ['fixes', '--evals', 'ev', '--file', 'f'], 'cmd_fixes')):
            for found, named in ((job, True), (None, False)):
                out = io.StringIO()
                with mock.patch.object(module, func, return_value={'status': 'ok'}), \
                        mock.patch.object(check, 'job_of', return_value=found), contextlib.redirect_stdout(out):
                    module.main(argv)
                self.assertEqual('toolkit' in json.loads(out.getvalue()), named, (argv, found))
        with mock.patch.object(check, 'job_of', return_value=job):
            self.assertEqual(check.with_toolkit({'status': 'ok'}, mock.Mock(evals='ev'))['toolkit'], job['toolkit'])
            self.assertNotIn('toolkit', check.with_toolkit({'status': 'ok'}, mock.Mock(evals=None)))


class ResultsNameTheirCommandWhole(unittest.TestCase):
    def test_scope_check_and_acc_results_name_their_own_command(self):
        # Desktop session, PR 270 at 2c94a2a9 (2026-12-04 19:41:57): the model kept EVALGEN in a shell variable, zsh ran
        # "$E" as one program name, and it said "Zsh doesn't split the command string, so I'll call the script directly."
        # Every result names its own command whole, as the toolkit's name `toolkit`.
        import contextlib
        import io
        from unittest import mock
        scripts = TOOLKIT.parents[2]
        sys.path.insert(0, str(scripts / 'accuracy-check' / 'scripts'))
        sys.path.insert(0, str(scripts / 'eval-generation' / 'scripts'))
        import accuracy
        import check
        import scope
        out = io.StringIO()
        with mock.patch.object(scope, 'cmd_ready', return_value={'status': 'ok'}), contextlib.redirect_stdout(out):
            scope.main(['ready', '--set', 's.jsonl'])
        self.assertEqual(json.loads(out.getvalue())['scope'],
                         f'python3 "{(scripts / "eval-generation" / "scripts" / "scope.py").resolve()}"')
        out = io.StringIO()
        with mock.patch.object(accuracy, 'cmd_result', return_value={'status': 'ok'}), \
                mock.patch.object(check, 'job_of', return_value=None), contextlib.redirect_stdout(out):
            accuracy.main(['result', '--evals', 'ev'])
        got = json.loads(out.getvalue())
        here = (scripts / 'accuracy-check' / 'scripts').resolve()
        self.assertEqual((got['check'], got['acc']), (f'python3 "{here / "check.py"}"', f'python3 "{here / "accuracy.py"}"'))

    def test_every_skill_that_defines_a_command_says_to_run_it_as_written(self):
        # The same session: the definitions explained zsh's word splitting instead of saying how to run the command, and
        # the model repeated the explanation to the person. Each file that defines one says it in the same words.
        import re
        rule = 'Run each command as written, the whole command in the call itself, never kept in a shell variable.'
        defines = re.compile(r'`[A-Z]+` (?:below )?(?:means|is)\s+`python3')
        files = [f for f in TOOLKIT.parents[2].rglob('*.md') if defines.search(f.read_text())]
        self.assertGreater(len(files), 5)
        for f in files:
            text = f.read_text()
            self.assertIn(rule, ' '.join(text.split()), f)
            self.assertNotIn('zsh does not split', text, f)


class AnsweredScore(unittest.TestCase):
    def test_after_keep_acc_result_offers_fix_or_keep_no_more(self):
        # Validation of PR 270 at 89466741 (2026-12-04): after keep, ACC result's reply_line still offered fix or keep.
        import argparse
        from unittest import mock
        sys.path.insert(0, str(TOOLKIT.parents[2] / 'accuracy-check' / 'scripts'))
        import accuracy
        res = {'accuracy': 50, 'baseline': 0, 'lift': 50, 'outcome': 'ahead', 'questions': 2, 'small_set': True,
               'misses': ['b'], 'turned_around': [], 'lost': [], 'left_out': [], 'lines': {'accuracy': 'Accuracy: 50%.'}}
        lines = {}
        for answered in (set(), {'demo.check.score'}):
            with tempfile.TemporaryDirectory() as ev, \
                    mock.patch.object(accuracy, '_runs', return_value=['baseline']), \
                    mock.patch.object(accuracy, '_compare', return_value={'result': res}), \
                    mock.patch.object(accuracy, 'misses_text', return_value='  2. b?'), \
                    mock.patch.object(accuracy, 'score_cards', return_value={'score': 'demo.check.score'}), \
                    mock.patch.object(accuracy, 'answered_since_score', return_value=answered), \
                    mock.patch.object(accuracy, 'after_result', return_value={}), \
                    mock.patch.object(accuracy, 'job_here', return_value=None):
                got = accuracy.cmd_result(argparse.Namespace(evals=ev, generated=False, widget=False))
            lines[bool(answered)] = (got['reply_line'], got['score_text'])
        self.assertIn('Reply "keep"', lines[False][0])
        self.assertEqual(lines[True][0], '')
        self.assertNotIn('Reply', lines[True][1])


class AnswerCardInQuestionTest(unittest.TestCase):
    def test_an_answer_card_drawn_as_a_widget_never_rides_in_the_question(self):
        # Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): the after-answer question began with the answer card's HTML
        sys.path.insert(0, str(TOOLKIT.parent))
        from kit.questions import with_answer
        card = lambda: {'ask_native': {'question': 'What would you like to do next?'}, 'print': 'What would you like to do next?'}
        widget = with_answer(card(), '<style>.a{color-scheme:light dark}</style><div class="a">answer</div>')
        self.assertEqual(widget['ask_native']['question'], 'What would you like to do next?')
        self.assertNotIn('<', widget['print'])
        text = with_answer(card(), 'Gross margin: 12 jobs')
        self.assertTrue(text['ask_native']['question'].startswith('Gross margin: 12 jobs'))


if __name__ == '__main__':
    unittest.main()
