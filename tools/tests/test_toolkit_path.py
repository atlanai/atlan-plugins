"""Every toolkit result names the exact command that runs the toolkit, so a new turn never rebuilds the path."""
import json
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
        self.assertEqual(result['toolkit'], f'python3 "{TOOLKIT.resolve()}"')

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
            self.assertEqual(g['toolkit'], f'python3 "{TOOLKIT.resolve()}"')


if __name__ == '__main__':
    unittest.main()
