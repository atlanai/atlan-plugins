"""Project preparation and isolated worker launches, without a package registry."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'plugins/atlanai-analytics/skills/metrics-generation'))
from modules.metrics import driver


class RuntimeBootstrap(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'project/runtime'
        self.sha = 'a' * 64
        self.receipt = self.root / 'runtime.json'
        self.gate = self.root / 'source/gates/reader/GATE.md'
        source = {'commit': self.sha, 'files': {'gates/reader/GATE.md': {'text': 'Use local evidence.'}}}
        self.enterContext(mock.patch.object(driver, 'snapshot', return_value=(source, self.sha)))
        self.preflight = self.enterContext(mock.patch.object(driver.locked_runtime, 'preflight', return_value=None))
        self.check_ready = driver.locked_runtime.check_ready
        self.ready = self.enterContext(mock.patch.object(driver.locked_runtime, 'check_ready', return_value=None))
        self.enterContext(mock.patch.object(driver.locked_runtime, 'prepare',
                                            side_effect=AssertionError('implicit online setup')))

    def test_setup_checks_the_full_selection_before_recording_features_and_gates(self):
        with mock.patch.object(driver.subprocess, 'run', side_effect=AssertionError('unexpected launch')):
            first = driver.setup(self.root, ['powerbi'])
            self.assertFalse(first['reused'])
            self.assertNotIn('python', first)
            self.assertEqual(first['features'], ['duckdb', 'powerbi'])
            self.assertTrue(driver.setup(self.root, [])['reused'])
            second = driver.setup(self.root, ['pbix', 'tableau', 'pbix'])
        self.assertEqual(self.ready.call_args_list, [
            mock.call(['duckdb', 'powerbi']),
            mock.call(['duckdb', 'powerbi']),
            mock.call(['duckdb', 'pbix', 'powerbi', 'tableau']),
        ])
        self.assertFalse(second['reused'])
        self.assertEqual(second['features'], ['duckdb', 'pbix', 'powerbi', 'tableau'])
        self.assertEqual(json.loads(self.receipt.read_text()), {
            'module': 'metrics', 'commit': self.sha, 'source_sha256': self.sha, 'features': second['features']})
        self.assertEqual(self.gate.read_text(), 'Use local evidence.')
        self.assertFalse((self.root / 'venv').exists())
        self.assertFalse((self.root / 'install.log').exists())

    def test_demo_does_not_inherit_the_projects_live_connectors(self):
        driver.setup(self.root, ['powerbi', 'snowflake'])
        before = self.receipt.read_bytes()
        demo = driver.setup(self.root, [], demo=True, new_run=True)
        self.assertNotEqual(demo['runtime'], str(self.root))
        self.assertEqual(demo['features'], [])
        self.ready.assert_called_with([])
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertTrue(driver.setup(self.root, [], demo=True, new_run=True)['reused'])

    def test_missing_launcher_blocks_before_binding_a_project(self):
        self.preflight.return_value = 'Analytics Agent needs uv on PATH.'
        with mock.patch.object(driver.subprocess, 'run', side_effect=AssertionError('unexpected launch')), \
                redirect_stdout(io.StringIO()) as output:
            code = driver.main(['--runtime', str(self.root), 'setup'])
        self.assertEqual(code, 2)
        blocked = json.loads(output.getvalue())
        self.assertEqual(blocked['status'], 'BLOCKED')
        self.assertIn('uv on PATH', blocked['reason'])
        self.ready.assert_not_called()
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.gate.exists())

    def test_a_command_before_setup_names_the_setup_command_to_run(self):
        with mock.patch.object(driver.subprocess, 'run', side_effect=AssertionError('unexpected launch')), \
                redirect_stdout(io.StringIO()) as output:
            code = driver.main(['--runtime', str(self.root), 'prepare', '--run', 'run', '--config', 'config.json'])
        self.assertEqual(code, 2)
        blocked = json.loads(output.getvalue())
        self.assertEqual(blocked['status'], 'BLOCKED')
        script = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/scripts/analytics_agent.py'
        self.assertIn(f'{driver.locked_runtime.python_launcher()} "{script}" metrics --runtime "{self.root}" setup',
                      blocked['fix'])
        self.assertIn('--demo', blocked['fix'])

    def test_empty_cache_blocks_before_unpacking_or_binding(self):
        self.ready.return_value = driver.locked_runtime.failure('Network connectivity is disabled')
        with mock.patch.object(driver, 'unpack', side_effect=AssertionError('unexpected gate write')):
            blocked = driver.setup(self.root, ['pbix'])
        self.ready.assert_called_once_with(['duckdb', 'pbix'])
        self.assertEqual(blocked['status'], 'BLOCKED')
        self.assertIn('/analytics-agent:setup', blocked['reason'])
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.gate.exists())

    def test_cache_eviction_blocks_reuse_and_expansion_without_changing_existing_project(self):
        driver.setup(self.root, ['powerbi'])
        before = self.receipt.read_bytes(), self.gate.read_bytes()
        self.ready.return_value = driver.locked_runtime.failure('Network connectivity is disabled')
        for features in ([], ['pbix']):
            with self.subTest(features=features), mock.patch.object(driver, 'unpack') as unpack:
                blocked = driver.setup(self.root, features)
                self.assertEqual(blocked['status'], 'BLOCKED')
                self.assertIn('/analytics-agent:setup', blocked['reason'])
                self.ready.assert_called_with(sorted(['duckdb', 'powerbi', *features]))
                unpack.assert_not_called()
                self.assertEqual((self.receipt.read_bytes(), self.gate.read_bytes()), before)

    def test_only_a_new_demo_can_use_a_sibling_after_an_upgrade(self):
        old = {'module': 'metrics', 'commit': 'b' * 64, 'source_sha256': 'b' * 64, 'features': ['powerbi']}
        driver.write(self.receipt, old)
        sibling = self.root.parent / ('runtime-' + self.sha[:12])
        with self.assertRaises(driver.RuntimeMismatch) as mismatch:
            driver.setup(self.root, [])
        self.assertIn(str(sibling), mismatch.exception.fix)
        self.assertFalse(sibling.exists())
        with redirect_stdout(io.StringIO()) as output:
            code = driver.main(['--runtime', str(self.root), 'setup', '--new-run', '--demo'])
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result['runtime'], str(sibling))
        self.assertEqual(result['features'], [])
        self.assertTrue(driver.setup(self.root, [], new_run=True, demo=True)['reused'])
        self.assertEqual(json.loads(self.receipt.read_text()), old)
        self.assertFalse(self.gate.exists())
        with self.assertRaises(driver.RuntimeMismatch):
            driver.invoke(self.root, 'discover', [])

    def test_worker_gets_validated_features_and_the_project_path_only(self):
        driver.setup(self.root, ['pbix', 'tableau'])
        driver.write(self.receipt, {**json.loads(self.receipt.read_text()), 'python': '/other/python'})
        done = subprocess.CompletedProcess([], 0, stdout='{"status":"ok"}')
        with mock.patch.object(driver.subprocess, 'run', return_value=done) as launch:
            self.assertEqual(driver.invoke(self.root, 'discover', []), ({'status': 'ok'}, 0))
        command = launch.call_args.args[0]
        self.assertEqual(command[:2], ['uv', 'run'])
        self.assertNotIn('/other/python', command)
        for flag in ('--frozen', '--isolated', '--no-build', '--no-python-downloads', '--offline'):
            self.assertIn(flag, command)
        self.assertEqual([command[i + 1] for i, arg in enumerate(command) if arg == '--extra'], ['duckdb', 'pbix'])
        worker = command.index(str(driver.HERE / 'worker.py'))
        self.assertEqual(command[worker + 1:], ['discover', '--runtime', str(self.root), '--feature', 'duckdb',
                                                '--feature', 'pbix', '--feature', 'tableau'])
        env = launch.call_args.kwargs['env']
        self.assertEqual(env['ATLAN_ANALYTICS_CWD'], str(Path.cwd()))
        self.assertNotIn('PYTHONPATH', env)
        self.assertNotIn('PYTHONHOME', env)

    def test_malformed_worker_output_is_a_normal_runtime_error(self):
        self.ready.return_value = None
        driver.setup(self.root, [])
        raw = b'{"status":"ok","name":"\xff"}'
        real_run = subprocess.run
        with mock.patch.object(driver.subprocess, 'run', side_effect=lambda argv, **kwargs: real_run(
                [sys.executable, '-c', f'import sys; sys.stdout.buffer.write({raw!r})'], **kwargs)):
            result, code = driver.invoke(self.root, 'discover', [])
        self.assertEqual((result, code), ({'status': 'BLOCKED', 'reason': driver.locked_runtime.failure()}, 2))

    def test_invalid_feature_or_changed_gate_stops_before_launch(self):
        driver.setup(self.root, [])
        receipt = json.loads(self.receipt.read_text())
        with mock.patch.object(driver.subprocess, 'run', side_effect=AssertionError('unexpected launch')):
            for features in (['--unexpected'], ['test'], 'pbix', [None], [['pbix']], None):
                with self.subTest(features=features), self.assertRaisesRegex(ValueError, 'Unknown runtime feature'):
                    driver.write(self.receipt, {**receipt, 'features': features})
                    driver.invoke(self.root, 'prepare', [])
            driver.write(self.receipt, receipt)
            self.gate.write_text('edited')
            with self.assertRaisesRegex(ValueError, 'out of date'):
                driver.invoke(self.root, 'prepare', [])

    def test_launcher_failure_does_not_echo_or_persist_child_diagnostics(self):
        driver.setup(self.root, [])
        private = 'synthetic-private-detail'
        for code in (1, 2, -6):
            done = subprocess.CompletedProcess([], code, stdout=private, stderr=private)
            with self.subTest(code=code), mock.patch.object(driver.subprocess, 'run', return_value=done):
                reply, exit_code = driver.invoke(self.root, 'prepare', [])
                self.assertEqual(exit_code, 2)
                self.assertEqual(reply, {'status': 'BLOCKED', 'reason': driver.locked_runtime.failure()})
        self.assertNotIn(private, ''.join(path.read_text() for path in self.root.rglob('*') if path.is_file()))

    def test_launcher_classifies_known_uv_failures_without_returning_raw_output(self):
        driver.setup(self.root, [])
        private = 'synthetic-private-detail'
        cases = [
            (101, "thread 'main' panicked at uv/src/lib.rs:2409:10:\nTokio executor failed", 'uv crashed'),
            (1, "Network connectivity is disabled, but the requested data wasn't found in the cache",
             'building metrics on your data. Type /analytics-agent:setup,'),
            (1, "Failed to download a wheel: dns error: failed to lookup address information",
             'building metrics on your data. Type /analytics-agent:setup,'),
            (1, 'The package has no wheels with a matching Python ABI tag', 'no compatible wheel'),
            (2, "Distribution can't be installed because it is marked as `--no-build` but has no binary distribution",
             'no compatible wheel'),
        ]
        for code, diagnostic, reason in cases:
            done = subprocess.CompletedProcess([], code, stdout=private, stderr=f'{diagnostic} {private}')
            with self.subTest(diagnostic=diagnostic), mock.patch.object(driver.subprocess, 'run', return_value=done):
                reply, exit_code = driver.invoke(self.root, 'prepare', [])
                self.assertEqual((reply['status'], exit_code), ('BLOCKED', 2))
                self.assertIn(reason, reply['reason'])
                self.assertNotIn(private, json.dumps(reply))

    def test_attended_prepare_reports_setup_errors_before_sign_in(self):
        driver.setup(self.root, [])
        # Exercise the real pre-sign-in check independently of the mocked project setup.
        self.ready.side_effect = self.check_ready
        failed = subprocess.CompletedProcess([], 1, stderr='Network connectivity is disabled')
        with mock.patch.object(driver, 'relaying', return_value=True), \
                mock.patch.object(driver.subprocess, 'run', return_value=failed) as launch:
            reply, code = driver.invoke(self.root, 'prepare', [])
            launch.assert_called_once()
            self.assertIn('--offline', launch.call_args.args[0])
            self.assertTrue(launch.call_args.kwargs['capture_output'])
            self.assertEqual(code, 2)
            self.assertIn('building metrics on your data. Type /analytics-agent:setup,', reply['reason'])

    def test_attended_prepare_keeps_sign_in_timeout(self):
        driver.setup(self.root, [])
        with mock.patch.object(driver, 'relaying', return_value=True), \
                mock.patch.object(driver.locked_runtime, 'check_attended', return_value=None), \
                mock.patch.object(driver.subprocess, 'run', side_effect=subprocess.TimeoutExpired([], 1)) as launch:
            reply, code = driver.invoke(self.root, 'prepare', [])
            self.assertEqual(launch.call_args.kwargs['timeout'], driver.SIGN_IN_TIMEOUT)
            self.assertEqual(code, 2)
            self.assertEqual(reply['reason'], 'Sign-in timed out.')

    def test_one_folder_has_one_name(self):
        run = self.root.parent / 'run_1/engine'
        run.mkdir(parents=True)
        self.assertEqual(driver.ordinary(self.root), driver.ordinary(run / '../../runtime'))


if __name__ == '__main__':
    unittest.main()
