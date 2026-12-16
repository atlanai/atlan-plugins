"""Routes from the eval CLI into the Analytics Agent locked project."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins/atlanai-analytics"
SKILL = PLUGIN / "skills/eval-generation"
sys.path.insert(0, str(SKILL / "scripts"))
import evalgen  # noqa: E402
sys.path.insert(0, str(ROOT / "python/analytics-engine/src"))


WAREHOUSES = {"SNOWFLAKE_ACCOUNT": "example", "SNOWFLAKE_USER": "example",
              "DATABRICKS_SERVER_HOSTNAME": "example", "DATABRICKS_HTTP_PATH": "example"}


class EvalRuntimeTest(unittest.TestCase):
    def work(self, *candidates):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eval work"
        folder.mkdir()
        (folder / "candidates.json").write_text(json.dumps(candidates))
        return folder

    def test_local_binding_skips_connectors_even_for_matching_dialects(self):
        from eval_builder import schema_check

        local = self.work({"dialect": "snowflake"}, {"dialect": "databricks"})
        other = self.work({"dialect": "snowflake"})
        (local / "run.json").write_text('{"local": true}')
        with mock.patch.dict(os.environ, WAREHOUSES, clear=True), \
                mock.patch.object(schema_check, "rest_configured", return_value=True) as rest:
            for command in ("review", "doctor", "build"):
                self.assertEqual(evalgen._features(["--work", str(other), command, "--work", str(local)]), [])
            self.assertIsNone(schema_check.route(local))
            (local / schema_check.SCHEMA_FILE).write_text("{}")
            self.assertEqual(schema_check.route(local), "MCP file")
            rest.assert_not_called()
            self.assertEqual(schema_check.route(other), "REST")
            self.assertEqual(evalgen._features(["--work", str(local), "review", "--work", str(other)]),
                             ["snowflake"])

    @unittest.skipUnless(importlib.util.find_spec("sqlglot"), "requires the locked analytics runtime")
    def test_local_eval_review_never_probes_or_executes_sql(self):
        from eval_builder import cli, doctor, schema_check

        work = self.work({"id": "one", "dialect": "snowflake", "sql": "SELECT SUM(amount) FROM db.s.orders"},
                         {"id": "two", "dialect": "databricks", "sql": "SELECT COUNT(*) FROM db.s.events"})
        (work / "answers.json").write_text(json.dumps({
            "one": {"question_natural": "How much did we sell?"},
            "two": {"question_natural": "How many events took place?"},
        }))
        def run(*args):
            return cli.main(["--work", str(work), *args])

        with contextlib.redirect_stdout(io.StringIO()), mock.patch.dict(os.environ, WAREHOUSES, clear=True), \
                mock.patch.object(doctor, "connect") as connect, \
                mock.patch.object(doctor, "_sf_connect") as snowflake, \
                mock.patch.object(schema_check, "rest_configured", return_value=True), \
                mock.patch.object(schema_check, "fetch_rest") as fetch, \
                mock.patch.object(doctor, "run", return_value=[doctor.check_sqlglot()]) as diagnostics:
            self.assertEqual(run("init", "--local"), 0)
            self.assertEqual(run("doctor"), 0)
            diagnostics.assert_called_once_with([doctor.check_sqlglot])
            for cmd in (["doctor", "--tables", "db.s.orders"], ["build"],
                        ["build", "--from-sigma", "example"], ["evals"], ["scorers"]):
                with self.subTest(cmd=cmd), self.assertRaisesRegex(SystemExit, "local"):
                    run(*cmd)
            self.assertEqual(run("review", "--name", "example"), 0)
            connect.assert_not_called()
            snowflake.assert_not_called()
            fetch.assert_not_called()
        records = json.loads((work / "spec.json").read_text())["records"]
        self.assertEqual(len(records), 2)
        self.assertTrue(all("UNVERIFIED" in r["review_note"] for r in records))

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
        self.assertIn("--offline", command)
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

    def test_reading_or_marking_a_review_does_not_require_warehouse_wheels(self):
        folder = self.work({"dialect": "databricks"}, {"dialect": "snowflake"})
        with mock.patch.dict(os.environ, WAREHOUSES, clear=True):
            review = ["--work", str(folder), "review"]
            self.assertEqual(evalgen._features(review), ["snowflake", "databricks"])
            for flags in (["--approve", "all"], ["--reject=case-1"], ["--next"],
                          ["--ap=case-1"], ["--rej", "case-1"], ["--ne"]):
                with self.subTest(flags=flags):
                    self.assertEqual(evalgen._features([*review, *flags]), [])

    def test_only_review_verdicts_skip_checks(self):
        common = ["--work", str(self.work({"dialect": "snowflake"}))]
        with mock.patch.dict(os.environ, {"SNOWFLAKE_ACCOUNT": "example", "SNOWFLAKE_USER": "example"}, clear=True):
            self.assertEqual(evalgen._features([*common, "evals", "--approve"]), [])
            for flags in (["--name", "sample"], ["--approve="], ["--reject", ""], ["--no-next"]):
                with self.subTest(flags=flags):
                    self.assertEqual(evalgen._features(["review", *common, *flags]), ["snowflake"])

    def test_local_review_uses_core_even_with_unrelated_warehouse_settings(self):
        folder = self.work({"dialect": "sqlite"}, {"dialect": "duckdb"})
        args = ["--work", folder.name, "review", "--name", "sample"]
        done = subprocess.CompletedProcess([], 0, stderr=evalgen.ENGINE_STARTED)
        with contextlib.chdir(folder.parent), mock.patch.dict(os.environ, WAREHOUSES, clear=True), \
                mock.patch.object(evalgen.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch.object(subprocess, "run", return_value=done) as run:
            self.assertEqual(evalgen.main(args), 0)
        command = run.call_args.args[0]
        self.assertIn("--offline", command)
        self.assertNotIn("--extra", command)
        self.assertEqual(command[-len(args):], args)

    def test_review_uses_only_the_configured_dialects_in_the_selected_folder(self):
        databricks = self.work({"dialect": "snowflake", "element": {"dialect": "databricks"}})
        snowflake = self.work({"id": "history"})
        with mock.patch.dict(os.environ, WAREHOUSES, clear=True):
            for args in (["--work", str(databricks), "review"],
                         ["review", "--work", str(databricks)],
                         ["--work", str(snowflake), "review", "--work", str(databricks)]):
                self.assertEqual(evalgen._features(args), ["databricks"])
            with contextlib.chdir(databricks.parent):
                self.assertEqual(evalgen._features(["review", "--work", databricks.name]), ["databricks"])
            self.assertEqual(evalgen._features(["review", "--work", str(snowflake)]), ["snowflake"])
            self.assertEqual(evalgen._features(["doctor", "--work", str(databricks)]), ["snowflake"])
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(evalgen._features(["review", "--work", str(databricks)]), [])

    def test_invalid_candidates_are_left_to_the_engine_without_echoing_data(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "candidates.json"
        with mock.patch.dict(os.environ, WAREHOUSES, clear=True), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            for contents in (None, "synthetic invalid candidate", "{}", '[{"dialect": ["invalid"]}]'):
                if contents is not None:
                    path.write_text(contents)
                self.assertEqual(evalgen._features(["review", "--work", str(folder)]), [])
            self.assertEqual(out.getvalue() + err.getvalue(), "")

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

    def test_script_with_safe_path_returns_blocked_json_for_missing_work(self):
        env = dict(os.environ, PYTHONSAFEPATH="1")
        env.pop("PYTHONPATH", None)
        result = subprocess.run([sys.executable, str(SKILL / "scripts/evalgen.py"), "init"],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stderr, "")
        reply = json.loads(result.stdout)
        self.assertEqual(reply["status"], "blocked")
        self.assertIn("--work", reply["message"])

    def test_uncached_warehouse_wheel_blocks_without_an_online_retry(self):
        failed = subprocess.CompletedProcess([], 1, stderr="Network connectivity is disabled: private index")
        with mock.patch.object(evalgen.locked_runtime.shutil, "which", return_value="/usr/bin/uv"), \
                mock.patch.object(subprocess, "run", return_value=failed) as run, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(evalgen.main(["--work", "work", "build"]), 2)
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertIn("--offline", command)
        self.assertEqual(command[command.index("--extra") + 1], "snowflake")
        result = json.loads(out.getvalue())
        self.assertEqual(result["status"], "blocked")
        self.assertIn("direct Snowflake access. Type /analytics-agent:setup,", result["message"])
        self.assertNotIn("private index", out.getvalue())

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
