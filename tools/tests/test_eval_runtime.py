"""Routes from the eval CLI into the Analytics Agent locked project."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins/atlanai-analytics"
SKILL = PLUGIN / "skills/eval-generation"
sys.path.insert(0, str(SKILL / "scripts"))
import evalgen  # noqa: E402


class EvalRuntimeTest(unittest.TestCase):
    def test_the_plugin_lock_pins_the_tested_sqlglot_release(self):
        project = tomllib.loads((PLUGIN / "pyproject.toml").read_text())
        self.assertIn("sqlglot==30.20.0", project["project"]["dependencies"])
        packages = tomllib.loads((PLUGIN / "uv.lock").read_text())["package"]
        parser = next(pkg for pkg in packages if pkg["name"] == "sqlglot")
        self.assertEqual(parser["version"], "30.20.0")
        self.assertTrue(parser["wheels"])
        for wheel in parser["wheels"]:
            self.assertRegex(wheel["hash"], r"^sha256:[0-9a-f]{64}$")

    def test_the_skill_invokes_the_wrapper_with_the_work_folder(self):
        skill = (SKILL / "SKILL.md").read_text()
        self.assertIn('scripts/evalgen.py" --work "<gen>/work"', skill)
        self.assertNotIn("env PYTHONPATH", skill)
        self.assertNotIn("setup_runtime", skill)

    def test_local_engine_preserves_relative_argv_and_exit_status(self):
        argv = ["--work", "evals/run one/work", "build", "--from-files", "source queries"]
        result = subprocess.CompletedProcess([], 1, stderr="launcher diagnostic\n" + evalgen.ENGINE_STARTED + "bad input")
        with mock.patch.object(evalgen.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch.dict(os.environ, {"PYTHONPATH": "unrelated-project"}), \
                mock.patch.object(subprocess, "run", return_value=result) as run, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(evalgen.main(argv), 1)
        command = run.call_args.args[0]
        self.assertIn("--frozen", command)
        self.assertNotIn("--extra", command)
        self.assertEqual(command[command.index(str(evalgen.SCRIPT)):], [str(evalgen.SCRIPT), "--run-engine", *argv])
        env = run.call_args.kwargs["env"]
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env["ATLAN_ANALYTICS_CWD"], os.getcwd())
        self.assertEqual(err.getvalue(), "bad input")

    def test_warehouse_driver_only_for_warehouse_commands(self):
        common = ["--work", "gen/work"]
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(evalgen._features([*common, "build"]), ["snowflake"])
            self.assertEqual(evalgen._features([*common, "doctor"]), [])
            self.assertEqual(evalgen._features([*common, "build", "--from-powerbi=reports"]), [])
            self.assertEqual(evalgen._features(["build", *common, "--from-files", "inputs"]), [])
            self.assertEqual(evalgen._features([*common, "build", "--help"]), [])

    def test_missing_uv_or_missing_work_does_not_launch_a_process(self):
        with mock.patch.object(evalgen.locked_runtime.shutil, "which", return_value=None), \
                mock.patch.object(subprocess, "run") as run:
            for argv, expected in ((["--work", "gen/work", "review"], "uv"), (["init"], "--work")):
                with self.subTest(argv=argv), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(evalgen.main(argv), 2)
                    reply = json.loads(out.getvalue())
                    self.assertEqual(reply["status"], "blocked")
                    self.assertIn(expected, reply["message"])
        run.assert_not_called()

    def test_launcher_failure_is_blocked_without_echoing_registry_diagnostics(self):
        with mock.patch.object(evalgen.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            for code in (1, 2):
                result = subprocess.CompletedProcess([], code, stderr="private index error")
                with mock.patch.object(subprocess, "run", return_value=result), \
                        mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(evalgen.main(["--work", "work", "init"]), 2)
                    self.assertEqual(json.loads(out.getvalue())["status"], "blocked")
                    self.assertNotIn("private index", out.getvalue() + err.getvalue())


if __name__ == "__main__":
    unittest.main()
