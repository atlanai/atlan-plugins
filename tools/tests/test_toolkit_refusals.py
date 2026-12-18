"""The toolkit reports a child refusal once, with its recovery action and without raw logs."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SKILLS = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills'
DEMO = SKILLS / 'analytics-demo'
sys.path.insert(0, str(SKILLS / 'analytics-toolkit/scripts'))
import toolkit  # noqa: E402
from kit import job, metrics, questions  # noqa: E402
from kit.flow import FlowError  # noqa: E402


def child(code, result):
    return subprocess.CompletedProcess([], code, json.dumps(result), 'internal-test-only package logs')


class ToolkitRefusals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        job.start(self.folder, DEMO / 'flow.json', DEMO / 'assets')

    def invoke(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(toolkit.main(['--folder', str(self.folder), *args]), 0)
        self.assertNotIn('internal-test-only', out.getvalue())
        return json.loads(out.getvalue())

    def test_uv_missing_between_job_start_and_source_add(self):
        questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        questions.choose(self.folder, 'demo.setup.ready_to_build.start')
        with mock.patch.dict(os.environ, {'PATH': str(self.folder), 'UV_OFFLINE': '1', 'ATLAN_PLUGIN_TELEMETRY': '0'}):
            result = self.invoke('source', 'add', '--sample', 'yard')
        self.assertEqual(result['status'], 'refused')
        self.assertIn('uv on PATH', result['reason'])
        self.assertIn('https://docs.astral.sh/uv/', result['reason'])
        self.assertNotIn('{', result['reason'])
        self.assertNotIn(str(self.folder), result['reason'])
        self.assertNotIn('run_dir', job.load_job(self.folder))

    def test_project_keeps_the_business_message_and_next_move(self):
        move = {'kind': 'question', 'run': 'demo.setup.ready_to_build'}
        result = {'status': 'blocked', 'message': 'Choose a source.', 'next': move, 'diagnostic': 'internal-test-only file'}
        with mock.patch.object(job, 'call', return_value=child(2, result)), self.assertRaises(FlowError) as caught:
            job.project(None, 'survey')
        self.assertEqual(str(caught.exception), 'Choose a source.')
        self.assertEqual(caught.exception.next, move)

    def test_cancelled_project_keeps_plain_next_instructions(self):
        result = {'status': 'canceled', 'next': 'Resume the same run.'}
        with mock.patch.object(job, 'call', return_value=child(2, result)), self.assertRaises(FlowError) as caught:
            job.project(None, 'survey')
        self.assertEqual(str(caught.exception), result['next'])

    def test_unstructured_failure_does_not_relay_logs_or_break_successful_visuals(self):
        for output in ('internal-test-only package logs', '["internal-test-only"]', '{"reason": {"log": "internal-test-only"}}'):
            proc = subprocess.CompletedProcess([], 2, output, 'internal-test-only error')
            with mock.patch.object(job, 'call', return_value=proc), self.assertRaises(FlowError) as caught:
                job.setup_runtime(self.folder / 'runtime')
            self.assertEqual(str(caught.exception), 'The metric tools could not start.')
        with mock.patch.object(job, 'call', return_value=subprocess.CompletedProcess([], 0, 'side view: chart', '')):
            self.assertEqual(job.project(None, 'visual'), {'text': 'side view: chart'})

    def metrics_step(self, *responses):
        record = job.load_job(self.folder)
        record.update(run_dir=str(self.folder / 'run'), runtime='runtime', engine_config='cfg.json', dataset='yard',
                      picks={'demo.setup.ready_to_build': 'start', 'demo.scope.build_from': 'dashboard'})
        job.save_job(self.folder, record)
        with mock.patch.object(metrics, 'call', side_effect=responses), mock.patch.object(metrics, 'due_chip', return_value=''):
            return self.invoke('metrics', 'step', '--model', 'test')

    def test_prepare_explains_missing_context(self):
        result = self.metrics_step(child(2, {'status': 'NEEDS_CONTEXT', 'requirements': 'Missing reader.',
                                             'fix': 'Enable the pbix feature.'}))
        self.assertEqual(result['status'], 'refused')
        self.assertEqual(result['reason'], 'Missing reader. Enable the pbix feature.')
        self.assertNotIn('engine_prepared', job.load_job(self.folder))

    def test_advance_keeps_action_and_omits_diagnostics(self):
        move = {'kind': 'command', 'run': 'metrics configure --sources dashboard'}
        result = self.metrics_step(child(0, {'status': 'prepared'}),
                                   child(2, {'status': 'BLOCKED', 'reason': 'Check the runtime.', 'next': move,
                                             'runtime': 'internal-test-only path', 'feedback': 'internal-test-only logs'}))
        self.assertEqual(result['status'], 'refused')
        self.assertEqual(result['reason'], 'Check the runtime.')
        self.assertEqual(result['next'], move)

    def test_export_failure_is_not_a_gate(self):
        result = self.metrics_step(child(0, {'status': 'prepared'}), child(0, {'status': 'complete'}),
                                   child(3, {'status': 'BLOCKED', 'reason': 'Review the export.'}))
        self.assertEqual(result['status'], 'refused')
        self.assertEqual(result['reason'], 'Review the export.')

    def test_gate_still_pauses_for_a_response(self):
        gate = {'question': 'Proceed?'}
        with mock.patch.object(metrics, 'reply', side_effect=lambda folder, record, result, move: result):
            result = self.metrics_step(child(0, {'status': 'prepared'}), child(3, {'status': 'gate', 'gate': gate}))
        self.assertEqual(result['gate'], gate)
        self.assertEqual(result['engine_exit'], 3)
