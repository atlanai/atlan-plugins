"""Exercise the workflow tag command through Bash with an offline GitHub API."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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
            plan.write_text(json.dumps({'tags': [json.loads(manifest.read_text())]}))
            record = work / 'request'
            gh = work / 'gh'
            gh.write_text(f'#!{sys.executable}\nimport os, sys\nfrom pathlib import Path\n'
                          'if "POST" in sys.argv: Path(os.environ["RECORD"]).write_text('
                          'next(a[4:] for a in sys.argv if a.startswith("ref=")))\nprint("[]")\n')
            gh.chmod(0o755)
            (work / 'python3').symlink_to(sys.executable)
            env = dict(os.environ, PATH=str(work) + os.pathsep + os.environ['PATH'],
                       RECORD=str(record), plan=str(plan), sha='abc')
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



class Workflow(unittest.TestCase):
    def test_build_is_read_only_and_dispatch_is_explicit(self):
        import yaml
        release = yaml.safe_load((ROOT / '.github/workflows/release.yml').read_text())
        jobs = release['jobs']
        self.assertEqual(release['concurrency']['cancel-in-progress'], False)
        self.assertEqual(jobs['build-engine'].get('permissions', release['permissions']), {'contents': 'read'})
        self.assertEqual(jobs['publish']['permissions'], {'contents': 'write'})
        self.assertEqual(jobs['dispatch']['permissions']['actions'], 'write')
        self.assertIn('gh workflow run ci.yml --ref', str(jobs['dispatch']['steps']))
        for job in jobs.values():
            for step in job['steps']:
                if 'uses' in step:
                    self.assertRegex(step['uses'], r'@[a-f0-9]{40}$')
                self.assertNotIn('${{', step.get('run', ''))
        ci = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
        runtime, = [job for job in ci['jobs'].values() if job['name'] == 'runtime (pinned engine)']
        self.assertIn('make test-metrics-runtime', str(runtime['steps']))

    def test_dispatch_retries_check_the_exact_branch_commit(self):
        import yaml
        workflow = yaml.safe_load((ROOT / '.github/workflows/release.yml').read_text())
        script = workflow['jobs']['dispatch']['steps'][0]['run']
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            record = work / 'dispatch'
            gh = work / 'gh'
            gh.write_text(f'#!{sys.executable}\n' + '''
import os, sys
from pathlib import Path
args = sys.argv[1:]
if args[0] == 'workflow':
    assert args == ['workflow', 'run', 'ci.yml', '--ref', 'release/next']
    Path(os.environ['RECORD']).write_text('sent')
elif '/commits/main' in args[1]:
    print('base')
elif '/git/ref' in args[1]:
    print('child')
else:
    assert 'head_sha=child' in args and 'branch=release/next' in args
    print(os.environ['STATUS'])
''')
            gh.chmod(0o755)
            env = dict(os.environ, PATH=str(work) + os.pathsep + os.environ['PATH'], HEAD_SHA='base',
                       BRANCH='release/next', RELEASE_SHA='child', GITHUB_REPOSITORY='example/repo', RECORD=str(record))
            for status in ('null', 'queued', 'success', 'failure'):
                record.unlink(missing_ok=True)
                subprocess.run(['bash', '-c', script], env={**env, 'STATUS': status}, check=True, capture_output=True)
                self.assertEqual(record.exists(), status in ('null', 'failure'))


if __name__ == '__main__':
    unittest.main()
