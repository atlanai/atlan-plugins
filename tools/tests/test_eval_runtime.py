"""The eval engine's environment: one pinned, hash-checked package, set up once per project."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "plugins/atlanai-analytics/skills/eval-generation"
sys.path.insert(0, str(SKILL / "scripts"))
import evalgen  # noqa: E402
import setup_runtime  # noqa: E402


class EvalRuntimeTest(unittest.TestCase):
    def test_the_lock_pins_one_exact_wheel_by_hash(self) -> None:
        # The directory's validator flags a skill that downloads a package and runs it straight away
        # (`uv run --with`); the engine's one package is installed ahead of time, exact and hash-checked.
        text = setup_runtime.LOCK.read_text()
        self.assertEqual(re.findall(r"^([A-Za-z0-9_.-]+)==([0-9.]+)", text, re.M), [("sqlglot", "30.20.0")])
        self.assertEqual(len(re.findall(r"--hash=sha256:[0-9a-f]{64}", text)), 1)
        pinned = re.search(r'"sqlglot==([0-9.]+)"', (SKILL / "modules/evals/engine/pyproject.toml").read_text())
        self.assertEqual(pinned.group(1), "30.20.0", "the engine's pyproject and the lock name the same release")

    def test_the_skill_runs_the_engine_on_its_own_environment_never_a_launcher(self) -> None:
        skill = (SKILL / "SKILL.md").read_text()
        self.assertNotIn("uv run", skill)
        self.assertIn('scripts/evalgen.py" --work "<gen>/work"', skill)
        self.assertNotIn("env PYTHONPATH", skill)

    def test_the_engine_is_one_command_that_sets_up_its_interpreter_and_runs_on_it(self) -> None:
        # Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): EVALGEN as `env PYTHONPATH=... python -m ...` in a variable,
        # run as "$E": "no such file or directory: env PYTHONPATH=...". The wrapper takes plain argv.
        evals = Path(tempfile.mkdtemp()).resolve() / ".atlan-analytics" / "evals"
        work = evals / "gen" / "run_1" / "work"
        work.mkdir(parents=True)
        self.assertEqual(evalgen.runtime_of(str(work)), evals / "runtime")
        seen = {}

        def run(cmd, env=None):
            seen.update(cmd=cmd, env=env)
            return subprocess.CompletedProcess(cmd, 0)
        ready = {"status": "ready", "python": "/venv/bin/python", "reused": True}
        with mock.patch.object(evalgen.setup_runtime, "installed", return_value=ready) as installed, \
                mock.patch.object(evalgen.setup_runtime, "setup") as setup, \
                mock.patch.object(evalgen.subprocess, "run", side_effect=run):
            code = evalgen.main(["--work", str(work), "review", "--name", "fixit"])
        self.assertEqual(code, 0)
        installed.assert_called_once_with(evals / "runtime")
        setup.assert_not_called()
        self.assertEqual(seen["cmd"], ["/venv/bin/python", "-m", "eval_builder.cli", "--work", str(work), "review", "--name", "fixit"])
        self.assertEqual(seen["env"]["PYTHONPATH"].split(os.pathsep)[0], str(evalgen.ENGINE))
        self.assertTrue((evalgen.ENGINE / "eval_builder" / "cli.py").is_file())

    def test_the_engine_blocked_on_its_install_says_so_and_runs_nothing(self) -> None:
        work = Path(tempfile.mkdtemp()).resolve() / "evals" / "gen" / "run_1" / "work"
        blocked = {"status": "blocked", "message": "The eval tools couldn't be installed"}
        with mock.patch.object(evalgen.setup_runtime, "setup", return_value=blocked), \
                mock.patch.object(evalgen.subprocess, "run") as run, \
                mock.patch("sys.stdout") as out:
            code = evalgen.main(["--install", "--work", str(work), "review"])
        self.assertEqual(code, 2)
        run.assert_not_called()
        self.assertIn("blocked", "".join(c.args[0] for c in out.write.call_args_list))

    def test_without_the_persons_yes_nothing_is_installed(self) -> None:
        # The directory refuses a plugin that downloads and runs code the user did not start: the
        # wrapper asks first, and only `--install` (sent after the person's yes) sets anything up.
        work = Path(tempfile.mkdtemp()).resolve() / "evals" / "gen" / "run_1" / "work"
        with mock.patch.object(evalgen.setup_runtime, "setup") as setup, \
                mock.patch.object(evalgen.subprocess, "run") as run, \
                mock.patch("sys.stdout") as out:
            code = evalgen.main(["--work", str(work), "review"])
        self.assertEqual(code, 2)
        setup.assert_not_called()
        run.assert_not_called()
        result = json.loads("".join(c.args[0] for c in out.write.call_args_list))
        self.assertEqual(result["status"], "needs_setup")
        self.assertIn("sqlglot 30.20.0", result["message"])
        self.assertIn("--install", result["message"])

    def test_every_result_that_names_the_engine_names_its_one_command(self) -> None:
        scope = (SKILL / "scripts/scope.py").read_text()
        self.assertNotIn('"next": "Every question is drafted: EVALGEN', scope)
        import scope as scope_module
        self.assertTrue(scope_module.evalgen("g").startswith('python3 "'))
        self.assertIn('evalgen.py" --work "g/work"', scope_module.evalgen("g"))

    def test_install_is_exact_hash_checked_and_reused(self) -> None:
        root = Path(tempfile.mkdtemp()) / "runtime"
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        def create(self, env_dir):
            python = setup_runtime.interpreter(Path(env_dir).parent)
            python.parent.mkdir(parents=True)
            python.write_text("")

        with mock.patch.object(setup_runtime.subprocess, "run", side_effect=run), \
                mock.patch.object(setup_runtime.venv.EnvBuilder, "create", create):
            first = setup_runtime.setup(root)
            again = setup_runtime.setup(root)
        self.assertEqual((first["status"], first["reused"], again["reused"]), ("ready", False, True))
        self.assertEqual(len(calls), 1, "a second call with the same lock installs nothing")
        for flag in ("--require-hashes", "--only-binary", "--no-deps"):
            self.assertIn(flag, calls[0])
        self.assertEqual(calls[0][calls[0].index("-r") + 1], str(setup_runtime.LOCK))

    def test_a_failed_install_says_what_to_check_and_leaves_no_receipt(self) -> None:
        root = Path(tempfile.mkdtemp()) / "runtime"

        def create(self, env_dir):
            python = setup_runtime.interpreter(Path(env_dir).parent)
            python.parent.mkdir(parents=True)
            python.write_text("")

        failed = subprocess.CompletedProcess([], 1, "", "ERROR: Could not fetch sqlglot")
        with mock.patch.object(setup_runtime.subprocess, "run", return_value=failed), \
                mock.patch.object(setup_runtime.venv.EnvBuilder, "create", create):
            result = setup_runtime.setup(root)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("package index", result["message"])
        self.assertFalse((root / "runtime.json").exists())


if __name__ == "__main__":
    unittest.main()
