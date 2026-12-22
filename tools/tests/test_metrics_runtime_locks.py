"""Verify the Python project shipped with Analytics Agent without contacting a registry."""
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import unittest
from unittest import mock

PLUGIN = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics'
ENGINE = PLUGIN / 'skills/metrics-generation/modules/metrics/engine'
SCRIPTS = PLUGIN / 'skills/analytics-build/scripts'
sys.path.insert(0, str(PLUGIN))
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(PLUGIN / 'skills/metrics-generation'))
import locked_runtime
import local_data
from modules.metrics import driver


class AnalyticsLock(unittest.TestCase):
    def setUp(self):
        self.manifest = tomllib.loads((PLUGIN / 'pyproject.toml').read_text())
        self.packages = tomllib.loads((PLUGIN / 'uv.lock').read_text())['package']

    def test_one_plain_project_and_one_lock(self):
        self.assertEqual(list(PLUGIN.rglob('pyproject.toml')), [PLUGIN / 'pyproject.toml'])
        self.assertEqual(list(PLUGIN.rglob('*.lock')), [PLUGIN / 'uv.lock'])
        self.assertEqual(set(self.manifest), {'project'})
        project = self.manifest['project']
        self.assertNotIn('dynamic', project)
        self.assertEqual(project['requires-python'], '>=3.11,<3.14')
        for name in ('.venv', '.python-version', 'setup.py', 'uv.toml', 'requirements.txt', 'Dockerfile'):
            self.assertEqual(list(PLUGIN.rglob(name)), [])
        self.assertEqual([p['name'] for p in self.packages if p['source'] == {'virtual': '.'}], [project['name']])

    def test_only_locked_and_explicit_features(self):
        project = self.manifest['project']
        extras = project['optional-dependencies']
        self.assertEqual(set(extras), locked_runtime.EXTRAS)
        self.assertEqual(set(extras) | {'tableau'}, set(driver.FEATURES))
        self.assertEqual({re.split(r'==| @ ', dep)[0].lower() for dep in project['dependencies']},
                         {'atlan-analytics-engine', 'jsonschema', 'pyyaml', 'sqlglot'})
        self.assertEqual(extras['duckdb'], ['duckdb==1.5.6'])
        root, = [p for p in self.packages if p['source'] == {'virtual': '.'}]
        locked = {None: root['dependencies'], **root['optional-dependencies']}
        for extra, dependencies in [(None, project['dependencies']), *extras.items()]:
            # A frozen install reads the lock's own list for the group: one missing there never reaches a user.
            self.assertEqual({d['name'] for d in locked[extra]},
                             {re.split(r'==| @ ', d)[0].lower() for d in dependencies}, extra)
        pins = {(p['name'], p['version']) for p in self.packages}
        for dependencies in [project['dependencies'], *extras.values()]:
            for dependency in dependencies:
                if ' @ ' in dependency:
                    name, url = dependency.split(' @ ')
                    engine, = [p for p in self.packages if p['name'] == name]
                    self.assertEqual(engine['source'], {'url': url})
                    project, = [p for p in self.packages if p['source'] == {'virtual': '.'}]
                    self.assertIn({'name': name, 'url': url}, project['metadata']['requires-dist'])
                else:
                    self.assertIn(tuple(dependency.lower().split('==')), pins)

    def test_every_distribution_has_pypi_wheels_with_hashes_and_ci_versions(self):
        constraints = set()
        for line in (ENGINE / 'constraints.txt').read_text().splitlines():
            if m := re.match(r'([\w.-]+)==([^\s;]+)', line):
                constraints.add((re.sub(r'[-_.]+', '-', m[1]).lower(), m[2]))
        direct_engine = any(dep.startswith('atlan-analytics-engine @ ') for dep in self.manifest['project']['dependencies'])
        for package in self.packages:
            if package['source'] == {'virtual': '.'}:
                continue
            name = package['name']
            self.assertNotIn(name, {'pip', 'setuptools', 'hatchling', 'wheel'})
            self.assertIn((name, package['version']), constraints)
            from_release = name == 'atlan-analytics-engine' and direct_engine
            if from_release:
                version = package['version']
                url = (f'https://github.com/atlanai/atlan-plugins/releases/download/analytics-engine-v{version}/'
                       f'atlan_analytics_engine-{version}-py3-none-any.whl')
                self.assertEqual(package['source'], {'url': url})
                wheel, = package['wheels']
                self.assertEqual(wheel, {'url': url, 'hash': wheel['hash']})
                self.assertEqual(locked_runtime.package_sources(), 'PyPI and GitHub')
            else:
                self.assertEqual(package['source'], {'registry': 'https://pypi.org/simple'})
            self.assertTrue(package['wheels'], name)
            for item in package['wheels']:
                if not from_release:
                    self.assertRegex(item['url'], r'^https://files\.pythonhosted\.org/packages/.*\.whl$')
                self.assertRegex(item['hash'], r'^sha256:[0-9a-f]{64}$')

    def test_no_other_installers_or_examples_in_shipped_files(self):
        installer = re.compile(
            r"\b(?:uvx|npx)\b|\b(?:pip3?|npm|pnpm|yarn|brew)\s+"
            r"(?:-{1,2}[\w-]+(?:=\S+)?\s+)*(?:install|sync|add|i|config)\b"
            r"|\buv\s+(?:sync|add|tool\s+(?:run|install)|python\s+install)\b"
            r"|\b(?:curl|wget)\b[^\n|]*\|\s*(?:sh|bash|python3?)\b"
            r"|\b(?:claude|codex)\s+plugin\s+(?:install|add)\b|^# /// script", re.I | re.M)
        offline_launcher = '`uv run --no-project --no-config --offline --no-python-downloads --python ">=3.11,<3.14"`'
        allowed_runs = {
            'skills/analytics-toolkit/SKILL.md': [offline_launcher],
            'skills/analytics-build/references/conventions.md': [offline_launcher],
            'skills/metrics-generation/references/metrics-engine.md': [offline_launcher],
            'skills/setup/SKILL.md': [
                offline_launcher,
                '`uv run --no-project --no-config --python 3.13 "<skill-dir>/scripts/prepare.py" --apply duckdb`',
            ],
            'skills/setup/scripts/prepare.py': [
                '["uv run --no-project --no-config --python 3.13 python -c pass"]',
            ],
        }
        for path in PLUGIN.rglob('*'):
            if not path.is_file() or '__pycache__' in path.parts or path.suffix in {'.pyc', '.pyo'}:
                continue
            if path.name.startswith('.env'):
                continue
            try:
                source = path.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                continue
            source = re.sub(r"""["']\s*,\s*["']""", " ", source)
            self.assertIsNone(installer.search(source), path)
            for command in allowed_runs.get(path.relative_to(PLUGIN).as_posix(), ()):
                self.assertEqual(source.count(command), 1, path)
                source = source.replace(command, '', 1)
            if re.search(r'\buv\s+run\b', source):
                self.assertEqual(path, PLUGIN / 'locked_runtime.py')


@mock.patch.object(locked_runtime.shutil, 'which', return_value='/usr/bin/uv')
class Launcher(unittest.TestCase):
    def setUp(self):
        # The developer's own setup must not decide whether a launch checks for updates.
        self.enterContext(mock.patch.object(locked_runtime, 'read_summary', return_value={}))

    def test_project_isolated_from_the_working_directory(self, _):
        script = SCRIPTS / 'local_data.py'
        args = locked_runtime.command(script, ['--worker'], ['duckdb', 'tableau', 'duckdb'])
        self.assertEqual(args, ['uv', 'run', '--directory', str(PLUGIN), '--project', str(PLUGIN),
                                '--frozen', '--isolated', '--no-dev', '--no-build', '--no-config',
                                '--no-python-downloads', '--offline', '--extra', 'duckdb', str(script), '--worker'])
        with mock.patch.dict(os.environ, {'PYTHONPATH': 'elsewhere', 'VIRTUAL_ENV': 'outside'}):
            env = locked_runtime.environment()
            self.assertNotIn('PYTHONPATH', env)
            self.assertNotIn('VIRTUAL_ENV', env)
            self.assertEqual(env['ATLAN_ANALYTICS_CWD'], os.getcwd())

    def test_runtime_checks_use_the_bundled_probe_offline(self, _):
        info = json.dumps({'python': '3.12.1', 'platform': 'darwin', 'machine': 'arm64'})
        for check in (locked_runtime.check_ready, locked_runtime.check_attended):
            with self.subTest(check=check.__name__), mock.patch.object(
                    subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stdout=info)) as call:
                self.assertIsNone(check(['pbix', 'duckdb', 'tableau', 'pbix']))
                call.assert_called_once()
                args = call.call_args.args[0]
                self.assertIn('--offline', args)
                self.assertIn('--frozen', args)
                self.assertIn('--no-python-downloads', args)
                self.assertNotIn('-c', args)
                self.assertEqual([args[i + 1] for i, flag in enumerate(args) if flag == '--extra'],
                                 ['duckdb', 'pbix'])
                self.assertEqual(args[-3:], [str(PLUGIN / 'runtime_check.py'), 'duckdb', 'pbix'])

    def test_cache_miss_requests_only_the_selected_packages_without_an_online_retry(self, _):
        failed = subprocess.CompletedProcess([], 1, stderr='Network connectivity is disabled: private index')
        for features, selection in (([], 'local tools'), (['pbix', 'tableau', 'duckdb', 'pbix'], 'Power BI files'),
                                    (['powerbi', 'pbix'], 'Power BI workspaces'),
                                    (['databricks', 'duckdb'], 'direct Databricks access')):
            with self.subTest(features=features), mock.patch.object(subprocess, 'run', return_value=failed) as call:
                reason = locked_runtime.check_ready(features)
                call.assert_called_once()
                self.assertIn('--offline', call.call_args.args[0])
                self.assertIn(selection, reason)
                self.assertIn('/analytics-agent:setup, then resume', reason)
                self.assertNotIn('duckdb', reason)
                self.assertNotIn('private index', reason)

    def test_probe_must_supply_a_valid_interpreter_summary(self, _):
        for output in ('', '{}', '{"python":"3.12.1","platform":"darwin"}', 'private diagnostic'):
            result = subprocess.CompletedProcess([], 0, stdout=output)
            with self.subTest(output=output), mock.patch.object(subprocess, 'run', return_value=result):
                self.assertEqual(locked_runtime.check_ready([]), locked_runtime.failure())

    def test_refuse_unexpected_scripts_and_features(self, _):
        with self.assertRaisesRegex(ValueError, 'bundled'):
            locked_runtime.command(Path(__file__), [])
        with self.assertRaisesRegex(ValueError, 'feature'):
            locked_runtime.command(SCRIPTS / 'local_data.py', [], ['--with'])

    def test_sqlite_needs_no_launcher_and_legacy_bindings_cannot_choose_the_executable(self, which):
        with mock.patch.object(local_data.subprocess, 'run',
                               return_value=mock.Mock(stdout='{"status":"ok"}', returncode=0)) as call:
            local_data._call_worker({'path': 'sample.sqlite', 'python': 'stale/venv/bin/python'}, {}, 5)
        self.assertEqual(call.call_args.args[0][0], sys.executable)
        which.assert_not_called()

    def test_uncached_duckdb_worker_does_not_retry_online(self, _):
        failed = subprocess.CompletedProcess([], 1, stderr='Network connectivity is disabled: private index')
        with mock.patch.object(importlib.metadata, 'distributions', return_value=[]), \
                mock.patch.object(subprocess, 'run', return_value=failed) as run, \
                self.assertRaises(local_data.DataError) as caught:
            local_data._call_worker({'path': 'db.duckdb'}, {}, 5)
        run.assert_called_once()
        self.assertIn('--offline', run.call_args.args[0])
        self.assertIn('building metrics on your data. Type /analytics-agent:setup,', str(caught.exception))
        self.assertNotIn('private index', str(caught.exception))

    def test_duckdb_falls_back_to_the_locked_project(self, _):
        with mock.patch.object(importlib.metadata, 'distributions', return_value=[]):
            for script in ('local_prepare.py', 'local_data.py'):
                command, env = local_data.worker_command(SCRIPTS / script, 'db.duckdb')
                self.assertIn('--offline', command)
                self.assertEqual(command[-4:], ['--extra', 'duckdb', str(SCRIPTS / script), '--worker'])
                self.assertNotIn('PYTHONPATH', env)
