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


if __name__ == '__main__':
    unittest.main()
