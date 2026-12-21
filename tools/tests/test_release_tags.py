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
            plan.write_text(json.dumps({'releases': [json.loads(manifest.read_text())]}))
            record = work / 'request'
            gh = work / 'gh'
            gh.write_text(f'#!{sys.executable}\nimport os, sys\nfrom pathlib import Path\n'
                          'if "POST" in sys.argv: Path(os.environ["RECORD"]).write_text('
                          'next(a[4:] for a in sys.argv if a.startswith("ref=")))\nprint("[]")\n')
            gh.chmod(0o755)
            (work / 'python3').symlink_to(sys.executable)
            env = dict(os.environ, PATH=str(work) + os.pathsep + os.environ['PATH'],
                       RECORD=str(record), plan=str(plan), sha='abc', RELEASE_TOKEN='placeholder')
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


if __name__ == '__main__':
    unittest.main()
