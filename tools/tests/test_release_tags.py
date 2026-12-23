"""Exercise the workflow tag command through Bash with an offline GitHub API."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[2]


class ReleaseTagFormatting(unittest.TestCase):
    def format_tag(self, manifest):
        workflow = (ROOT / '.github/workflows/release.yml').read_text()
        command, = [line.strip() for line in workflow.splitlines()
                    if 'python3 tools/release.py tag ' in line]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            plan = work / 'release plan.json'
            plan.write_text(json.dumps({'tags': [dict(json.loads(manifest.read_text()), sha="boundary")]}))
            record = work / 'request'
            gh = work / 'gh'
            gh.write_text(f'#!{sys.executable}\nimport os, sys\nfrom pathlib import Path\n'
                          'if "POST" in sys.argv: Path(os.environ["RECORD"]).write_text('
                          'next(a[4:] for a in sys.argv if a.startswith("ref=")))\nprint("[]")\n')
            gh.chmod(0o755)
            (work / 'python3').symlink_to(sys.executable)
            env = dict(os.environ, PATH=str(work) + os.pathsep + os.environ['PATH'],
                       RECORD=str(record), plan=str(plan))
            subprocess.run(['bash', '-euo', 'pipefail', '-c', command], cwd=ROOT, env=env,
                           check=True, capture_output=True, timeout=10)
            return record.read_text().removeprefix('refs/tags/')

    def test_formats_every_shipped_plugin_version(self):
        manifests = sorted((ROOT / 'plugins').glob('*/.claude-plugin/plugin.json'))
        self.assertTrue(manifests)
        for manifest in manifests:
            with self.subTest(plugin=manifest.parent.parent.name):
                value = json.loads(manifest.read_text(encoding='utf-8'))
                self.assertEqual(self.format_tag(manifest), value['name'] + '--v' + value['version'])

    def test_quotes_manifest_paths_and_preserves_prerelease_versions(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / 'manifest with spaces.json'
            manifest.write_text(json.dumps({'name': 'example-plugin', 'version': '1.2.3-rc.1'}), encoding='utf-8')
            self.assertEqual(self.format_tag(manifest), 'example-plugin--v1.2.3-rc.1')


class VersionBumps(unittest.TestCase):
    def test_all_component_bumps_pass_version_contracts(self):
        from tools import release

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT, text=True)
            for path in filter(None, tracked.split('\0')):
                target = work / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, target)
            versions = release.components(release.build.load())
            rows = [dict(name=n, version=release.bump(v)) for n, (v, _) in versions.items()]
            lock = work / release.ADDON / 'uv.lock'
            engine, = [p for p in tomllib.loads(lock.read_text())['package'] if p['name'] == release.PACKAGE]
            old = engine['version']
            version = release.bump(old)
            rows.append(dict(name=release.ENGINE, version=version))

            def run(args, **kwargs):
                if 'tools/lock_metrics_runtime.py' in args:
                    data = lock.read_text().replace(release.wheel_url(old), release.wheel_url(version))
                    name = f'name = "{release.PACKAGE}"\nversion = "'
                    lock.write_text(data.replace(name + old + '"', name + version + '"'))
                else:
                    subprocess.run(args, **kwargs, capture_output=True)
            release.apply({'releases': rows}, work, run)
            tests = ['test_release_tags.ReleaseTagFormatting', 'test_metrics_runtime_locks.AnalyticsLock',
                     'test_metrics_module.SnapshotTests', 'test_tools.BuildTest', 'test_tools.AddonTest',
                     'test_tools.ModTest', 'test_tools.CortexTest']
            result = subprocess.run([sys.executable, '-m', 'unittest', *['tools.tests.' + t for t in tests]],
                                    cwd=work, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)


class Workflow(unittest.TestCase):
    def test_build_is_read_only_and_ci_runs_on_pull_requests(self):
        import yaml
        release = yaml.safe_load((ROOT / '.github/workflows/release.yml').read_text())
        jobs = release['jobs']
        self.assertEqual(release['concurrency']['cancel-in-progress'], False)
        self.assertEqual(jobs['build-engine'].get('permissions', release['permissions']), {'contents': 'read'})
        self.assertEqual(jobs['publish']['permissions'], {'contents': 'write'})
        self.assertNotIn('dispatch', jobs)
        eligibility = ' '.join(jobs['prepare']['if'].split())
        group = ' '.join(release['concurrency']['group'].split())
        self.assertIn(f"({eligibility}) && 'release-main' || format('release-{{0}}', github.run_id)", group)
        self.assertIn('event=push&status=success&head_sha=$head', str(jobs['prepare']['steps']))
        self.assertNotIn('CI_HEAD', str(jobs['prepare']['steps']))
        for job in jobs.values():
            for step in job['steps']:
                if 'uses' in step:
                    self.assertRegex(step['uses'], r'@[a-f0-9]{40}$')
                self.assertNotIn('${{', step.get('run', ''))
        ci = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
        runtime, = [job for job in ci['jobs'].values() if job['name'] == 'runtime (pinned engine)']
        self.assertIn('make test-metrics-runtime', str(runtime['steps']))

if __name__ == '__main__':
    unittest.main()
