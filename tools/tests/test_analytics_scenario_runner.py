"""A scenario run behaves like a new user's session: no instructions from the folders above it."""
from contextlib import redirect_stderr
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
DEPENDENCIES = importlib.util.find_spec('yaml') is not None
if DEPENDENCIES:
    # Loaded under its own name: other evals import a different `run`.
    spec = importlib.util.spec_from_file_location('scenario_runner', ROOT / 'evals/atlan-analytics/scenarios/run.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)


@unittest.skipUnless(DEPENDENCIES, 'the scenario runner needs pyyaml')
class RunFolder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()

    def start(self, *args):
        launched = []
        argv = ['run.py', 'demo-off-script', '--plugins', str(ROOT / 'plugins'), *args]
        with mock.patch.object(sys, 'argv', argv), \
                mock.patch.dict(runner.HARNESSES, {'claude': lambda *a: launched.append(a[2])}), \
                mock.patch.object(runner.subprocess, 'call', return_value=0):
            runner.main()
        return launched

    def test_a_folder_under_someones_instructions_is_refused(self):
        for guide in ('CLAUDE.md', '.claude/CLAUDE.md'):
            with self.subTest(guide=guide):
                (self.top / guide).parent.mkdir(parents=True, exist_ok=True)
                (self.top / guide).write_text('Delegate every task.')
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as refused:
                    self.start('--out', str(self.top / 'runs/one'))
                self.assertIn(str(self.top / guide), str(refused.exception.code))
                (self.top / guide).unlink()

    def test_a_codex_run_under_an_agents_guide_is_refused(self):
        # Codex reads AGENTS.md from the folders above, as Claude Code reads CLAUDE.md (third blind review of PR 357).
        (self.top / 'AGENTS.md').write_text('Contributor rules.')
        self.assertEqual(runner.instructions_above(self.top / 'runs/one', 'codex'), [self.top / 'AGENTS.md'])
        self.assertEqual(runner.instructions_above(self.top / 'runs/one', 'claude'), [])

    def test_by_default_a_run_lands_outside_the_repository(self):
        with mock.patch.object(runner.tempfile, 'gettempdir', return_value=str(self.top)):
            [out] = self.start()
        self.assertEqual(out.parents[1], self.top)
        self.assertNotIn(ROOT, out.parents)


if __name__ == '__main__':
    unittest.main()
