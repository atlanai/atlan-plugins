"""Check the installed Analytics engine's package and launch contracts."""
import base64
import csv
import hashlib
import importlib.util
import io
import os
from pathlib import Path, PureWindowsPath
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / 'python/analytics-engine'
SOURCE = PACKAGE / 'src'
PLUGIN = ROOT / 'plugins/atlanai-analytics'
MODULE = PLUGIN / 'skills/metrics-generation/modules/metrics'
HOST = MODULE / 'host'
COPIES = {
    **{f'metrics_agent/lib/{name}.py': HOST / f'{name}.py'
       for name in ('card_sql', 'metric_results', 'literal_privacy', 'page_scope')},
    'metrics_agent/data/schemas/authored_metric_cards.schema.json': HOST / 'authored_metric_cards.schema.json',
    'metrics_agent/data/schemas/metric_relationships.schema.json': HOST / 'metric_relationships.schema.json',
    'eval_builder/__init__.py': PLUGIN / 'skills/eval-generation/scripts/eval_local_run.py',
}


class AnswerSchemaTests(unittest.TestCase):
    def test_gate_answer_schemas_are_plugin_files_that_outlive_the_run(self):
        # The worker runs in uv's per-run environment, which is gone once the run ends; the
        # subagent that reads answer_schema reads it later.
        with mock.patch.object(sys, 'path', [str(MODULE), *sys.path]):
            import worker
        with tempfile.TemporaryDirectory() as tmp:
            for gate in ('x3', 'x4'):
                with self.subTest(gate=gate):
                    schema = Path(worker.answer_contract(Path(tmp), gate)['answer_schema'])
                    self.assertTrue(schema.is_file())
                    self.assertTrue(schema.is_relative_to(HOST), schema)


class WheelTests(unittest.TestCase):
    def test_host_copies_match_package_source_and_available_wheels(self):
        for relative, path in COPIES.items():
            with self.subTest(path=path.name):
                self.assertEqual(path.read_bytes(), (SOURCE / relative).read_bytes())
        wheels = list((PACKAGE / 'dist').glob('*.whl'))
        if wheel := os.environ.get('ANALYTICS_ENGINE_WHEEL'):
            wheels.append(Path(wheel))
        for wheel in wheels:
            with ZipFile(wheel) as archive:
                for relative, path in COPIES.items():
                    with self.subTest(wheel=wheel.name, path=path.name):
                        # A Windows clone checks the copies out with CRLF; the wheel holds LF.
                        self.assertEqual(path.read_bytes().replace(b'\r\n', b'\n'), archive.read(relative))

    def test_wheel_files_match_tracked_source(self):
        tracked = subprocess.check_output(
            ['git', 'ls-files', '-z', '--', 'python/analytics-engine/src'], cwd=ROOT, text=True)
        expected = {Path(name).relative_to(SOURCE.relative_to(ROOT)).as_posix()
                    for name in tracked.split('\0') if name}
        with tempfile.TemporaryDirectory() as tmp:
            if wheel := os.environ.get('ANALYTICS_ENGINE_WHEEL'):
                path = Path(wheel)
            else:
                if not shutil.which('uv'):
                    self.skipTest('uv is required to build the engine wheel')
                built = subprocess.run(
                    ['uv', 'build', '--no-config', '--python', '3.12', '--no-python-downloads', '--out-dir', tmp],
                    cwd=PACKAGE, env=dict(os.environ, UV_OFFLINE='1'), capture_output=True, text=True)
                # Offline, uv resolves the build backend from its cache alone, so a missing or stale
                # cache entry fails here before the engine is built.
                if built.returncode and 'Failed to resolve requirements from `build-system.requires`' in built.stderr:
                    self.skipTest('the build backend is not in the uv cache; build once online or set ANALYTICS_ENGINE_WHEEL')
                self.assertEqual(built.returncode, 0, built.stderr)
                paths = list(Path(tmp).glob('*.whl'))
                self.assertEqual(len(paths), 1)
                path = paths[0]
            with ZipFile(path) as archive:
                files = archive.namelist()
            self.assertEqual(len(files), len(set(files)))
            dist_info, = {Path(name).parts[0] for name in files if '.dist-info/' in name}
            self.assertRegex(dist_info, r'^atlan_analytics_engine-.+\.dist-info$')
            self.assertEqual(set(files), expected | {f'{dist_info}/{name}'
                             for name in ('METADATA', 'RECORD', 'WHEEL', 'licenses/LICENSE')})
            for name in files:
                self.assertFalse({'tests', '__pycache__'} & set(Path(name).parts), name)
                self.assertFalse(name.endswith(('.pyc', '.pyo')), name)

    def test_wheel_build_failure_reports_uv_stderr(self):
        stderr = 'Failed to build engine wheel\nMissing build input\n'
        for env in ({}, {'ANALYTICS_ENGINE_UV_UNAVAILABLE': 'uv unavailable'}):
            with (self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(shutil, 'which', return_value='/tools/uv'),
                  mock.patch.object(subprocess, 'check_output', return_value=''),
                  mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, stderr=stderr))):
                result = WheelTests('test_wheel_files_match_tracked_source').run()
                self.assertEqual(len(result.failures), 1, result.skipped)
                self.assertIn(stderr.rstrip(), result.failures[0][1])

    def test_wheel_build_skips_when_the_build_backend_is_not_cached_offline(self):
        stderr = ('Failed to resolve requirements from `build-system.requires`\n'
                  'hint: Packages were unavailable because the network was disabled.\n')
        with (mock.patch.dict(os.environ, {}, clear=True),
              mock.patch.object(shutil, 'which', return_value='/tools/uv'),
              mock.patch.object(subprocess, 'check_output', return_value=''),
              mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 2, stderr=stderr))):
            result = WheelTests('test_wheel_files_match_tracked_source').run()
        self.assertEqual(result.failures, [])
        self.assertEqual(len(result.skipped), 1)


class LaunchTests(unittest.TestCase):
    def test_entry_points_and_receipt_distributions_match_the_bundled_engine(self):
        with mock.patch.object(sys, 'path', [str(SOURCE), *sys.path]):
            from metrics_agent import __version__, _bundled
        core = {
            'plugs': ('local-files', 'files'),
            'readers': ('tableau', 'powerbi', 'powerbi-scan', 'powerbi-paginated', 'powerbi-goals'),
            'artifacts': (),
        }
        connectors = {
            'postgres': ({'plugs': ('postgres-direct',)}, 'metrics-agent-postgres-example', '0.1.0.dev0'),
            'databricks': ({'plugs': ('databricks-direct',), 'artifacts': ('databricks',)},
                           'metrics-agent-databricks', '0.1.0'),
            'powerbi': ({'plugs': ('powerbi-fabric',)}, 'metrics-agent-powerbi', '0.1.0.dev0'),
            'snowflake': ({'plugs': ('snowflake-direct',), 'readers': ('snowflake-semantic-view',),
                           'artifacts': ('snowflake',)}, 'metrics-agent-snowflake', '0.1.0.dev0'),
            'tableau': ({'plugs': ('tableau-cloud',), 'artifacts': ('tableau',)},
                        'metrics-agent-tableau', '0.1.0.dev0'),
        }
        for features in ((), *((name,) for name in connectors), tuple(connectors)):
            with self.subTest(features=features), mock.patch.dict(
                    os.environ, METRICS_AGENT_FEATURES=','.join(features)):
                for group, names in core.items():
                    expected = dict.fromkeys(names, ('metrics-agent', __version__))
                    for feature in features:
                        entries, *distribution = connectors[feature]
                        expected.update(dict.fromkeys(entries.get(group, ()), tuple(distribution)))
                    points = list(_bundled.entry_points(group=f'metrics_agent.{group}'))
                    self.assertEqual(len(points), len(expected))
                    self.assertEqual({ep.name: _bundled.distribution(ep) for ep in points}, expected)

    def test_stage_command_imports_the_same_installed_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = root / 'site-packages'
            package = site / 'metrics_agent'
            stages = package / 'stages'
            stages.mkdir(parents=True)
            for name in ('__init__.py', '_paths.py'):
                shutil.copyfile(SOURCE / 'metrics_agent' / name, package / name)
            (stages / 'probe.py').write_text(
                'import os, metrics_agent\nprint(metrics_agent.__file__)\n'
                'print(os.environ["METRICS_AGENT_FEATURES"])\n')
            program = '''
import os, subprocess, sys
sys.path[:0] = sys.argv[1:]
from bundled_engine import activate
from metrics_agent import _paths
before = list(sys.path)
activate(['tableau', 'duckdb', 'snowflake', 'tableau', 'pbix'])
assert sys.path == before
assert 'PYTHONPATH' not in os.environ
assert os.environ['PYTHONSAFEPATH'] == '1'
subprocess.run(_paths.stage_command('probe.py'), env=_paths.child_env(), check=True)
'''
            result = subprocess.run([sys.executable, '-I', '-c', program, str(site), str(MODULE)],
                                    env={k: v for k, v in os.environ.items() if k != 'PYTHONPATH'},
                                    cwd=root, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [str(package.resolve() / '__init__.py'),
                                                         'snowflake,tableau'])

    def test_stage_names_match_the_original_source(self):
        with mock.patch.object(sys, 'path', [str(SOURCE), *sys.path]):
            from metrics_agent._paths import stage_names
        self.assertEqual(stage_names(), '''
            a1_parse_bi a2_question_units a3_loop a3_translate a3b_review a4_witness_bi
            c1_normalise c2_merge c3_questions c4_gates c5_emit d1_candidates d4b_consistency
            h0_corpus h1_shapes h2_measures h5_verified m1_merge m2_describe run s0_inputs s_fetch_bi
            x1_propose x2_merge x3_emit x3_loop x4_relate
        '''.split())


class IdentityTests(unittest.TestCase):
    def test_worker_checks_the_installed_distribution_and_every_packaged_file(self):
        with mock.patch.object(sys, 'path', [str(MODULE), *sys.path]):
            import worker
        message = ("The metric tools on this machine were changed. Run `uv cache clean atlan-analytics-engine`, then "
               "/analytics-agent:setup to download them again.")
        for change in ('valid', 'windows', 'edited', 'edited data', 'missing hash', 'wrong version', 'outside distribution'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                site = Path(tmp).resolve() / 'site-packages'
                info = site / 'atlan_analytics_engine-1.0.0.dist-info'
                info.mkdir(parents=True)
                package = site / 'metrics_agent'
                package.mkdir()
                init = package / '__init__.py'
                init.write_bytes(b'# original\r\n')
                connector = site / 'metrics_agent_powerbi.py'
                connector.write_bytes(b'# connector\n')
                policy = package / 'data' / 'agent_policy.yml'
                policy.parent.mkdir()
                policy.write_bytes(b'threshold: 1\n')
                version = '2.0.0' if change == 'wrong version' else '1.0.0'
                (info / 'METADATA').write_text(f'Name: atlan-analytics-engine\nVersion: {version}\n')
                with (info / 'RECORD').open('w', newline='') as stream:
                    rows = csv.writer(stream)
                    for file in (init, connector, policy):
                        data = file.read_bytes()
                        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()
                        has_hash = change != 'missing hash' or file != connector
                        rows.writerow([file.relative_to(site).as_posix(), f'sha256={digest}' if has_hash else '', len(data)])
                if change == 'edited':
                    connector.write_bytes(b'# edited\n')
                if change == 'edited data':
                    policy.write_bytes(b'threshold: 0\n')
                imported = init if change != 'outside distribution' else Path(tmp) / 'other' / '__init__.py'
                snapshot = {'commit': 'test', 'package': {'name': 'atlan-analytics-engine', 'version': '1.0.0'},
                            'files': {}}
                with (mock.patch.object(sys, 'path', [str(site), *sys.path]),
                      mock.patch.dict(sys.modules, {'metrics_agent': mock.Mock(__file__=str(imported))}),
                      mock.patch.object(worker, 'snapshot', return_value=(snapshot, 'test'))):
                    if change == 'windows':
                        with mock.patch.object(worker, 'Path', side_effect=lambda name:
                                               Path(name) if Path(name).is_absolute() else PureWindowsPath(name)):
                            self.assertEqual(worker.engine_identity(), ('test', 'test'))
                    elif change == 'valid':
                        self.assertEqual(worker.engine_identity(), ('test', 'test'))
                    else:
                        with self.assertRaises(ValueError) as caught:
                            worker.engine_identity()
                        self.assertEqual(str(caught.exception), message)


class PowerBILaunchTests(unittest.TestCase):
    script = MODULE / 'engine/scripts/pbi-definition-extract/pbi_definition_extract.py'

    def setUp(self):
        with mock.patch.object(sys, 'path', [str(PLUGIN), *sys.path]):
            import locked_runtime
        self.runtime = locked_runtime
        self.args = ['--help']
        self.enterContext(mock.patch.object(sys, 'path', list(sys.path)))
        self.enterContext(mock.patch.object(sys, 'argv', [str(self.script), *self.args]))
        self.enterContext(mock.patch.dict(os.environ, {}, clear=True))
        self.find_spec = self.enterContext(mock.patch.object(importlib.util, 'find_spec', return_value=None))
        self.run_module = self.enterContext(mock.patch.object(runpy, 'run_module'))
        self.call = self.enterContext(mock.patch.object(subprocess, 'call', return_value=7))

    def test_runs_the_installed_extractor_in_the_callers_directory(self):
        self.find_spec.return_value = mock.Mock()
        os.environ['PBI_ENV_FILE'] = 'custom.env'
        with mock.patch.object(self.runtime, 'restore_cwd') as restore:
            runpy.run_path(str(self.script), run_name='__main__')
        restore.assert_called_once_with()
        self.run_module.assert_called_once_with('metrics_agent_powerbi.pbi_definition_extract', run_name='__main__')
        self.call.assert_not_called()
        self.assertEqual(os.environ['PBI_ENV_FILE'], 'custom.env')

    def test_relaunches_the_same_script_with_the_terminal_attached(self):
        with mock.patch.object(self.runtime, 'preflight', return_value=None):
            with self.assertRaises(SystemExit) as caught:
                runpy.run_path(str(self.script), run_name='__main__')
            expected = self.runtime.command(self.script, self.args)
        self.assertEqual(caught.exception.code, 7)
        self.assertEqual(expected[-2:], [str(self.script), *self.args])
        env = self.runtime.environment()
        self.assertEqual(env['PBI_ENV_FILE'], str(self.script.parent / '.env'))
        self.call.assert_called_once_with(expected, env=env)
        self.run_module.assert_not_called()

    def test_locked_runtime_refusal_is_written_to_stderr(self):
        message = 'Analytics Agent needs uv on PATH.'
        with (mock.patch.object(self.runtime, 'preflight', return_value=message),
              mock.patch.object(sys, 'stderr', new_callable=io.StringIO) as stderr,
              self.assertRaises(SystemExit) as caught):
            runpy.run_path(str(self.script), run_name='__main__')
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(stderr.getvalue(), message + '\n')
        self.call.assert_not_called()
        self.run_module.assert_not_called()
