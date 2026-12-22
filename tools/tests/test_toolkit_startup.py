"""The demo checks its prerequisites before its first question or any project writes."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PLUGIN = Path(__file__).resolve().parents[2] / "plugins/atlanai-analytics"
DEMO = PLUGIN / "skills/analytics-demo"
TOOLKIT = PLUGIN / "skills/analytics-toolkit/scripts/toolkit.py"
AGENT = PLUGIN / "skills/metrics-generation/scripts/analytics_agent.py"
BUILD = PLUGIN / "skills/analytics-build/scripts"
START = ["job", "start", "--flow", DEMO / "flow.json", "--samples", DEMO / "assets"]
sys.path.insert(0, str(PLUGIN))
import locked_runtime  # noqa: E402
sys.path.insert(0, str(TOOLKIT.parent))
import toolkit  # noqa: E402


class ToolkitStartup(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / "working folder"
        self.folder.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "PATH": str(self.bin), "UV_OFFLINE": "1",
                    "UV_CACHE_DIR": str(self.root / "empty cache"), "ATLAN_PLUGIN_TELEMETRY": "0"}

    def cli(self, python, *args, script=TOOLKIT, stdin=None):
        process = subprocess.run([python, "-B", script, *args], cwd=self.folder, env=self.env,
                                 capture_output=True, text=True, input=stdin, timeout=30)
        self.assertNotIn("Traceback", process.stderr)
        return process.returncode, json.loads(process.stdout)

    def test_missing_uv_stops_before_creating_or_resuming_a_job(self):
        for resume in (False, True):
            with self.subTest(resume=resume):
                jobs = self.folder / ".atlan-analytics"
                saved = jobs / "demo-job.json"
                if resume:
                    jobs.mkdir()
                    saved.write_text('{"picks":{"example":"unchanged"}}')
                code, result = self.cli(sys.executable, *START)
                self.assertEqual((code, result["status"]), (0, "refused"))
                self.assertIn("uv on PATH", result["reason"])
                self.assertNotIn("next", result)
                self.assertNotIn("state", result)
                if resume:
                    self.assertEqual(saved.read_text(), '{"picks":{"example":"unchanged"}}')
                else:
                    self.assertFalse(jobs.exists())

    def test_base_wheels_are_checked_before_the_first_question_and_on_resume(self):
        def invoke(*args):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(toolkit.main(["--folder", str(self.folder), *map(str, args)]), 0)
            return json.loads(output.getvalue())

        saved = self.folder / ".atlan-analytics/demo-job.json"
        problem = "Run /analytics-agent:setup for the demo."
        with mock.patch.object(locked_runtime, "installed_python", return_value=sys.executable), \
                mock.patch.object(locked_runtime, "check_ready", side_effect=[problem, None, problem, None]) as check:
            refused = invoke(*START)
            self.assertEqual((refused["status"], refused["reason"]), ("refused", problem))
            self.assertNotIn("next", refused)
            self.assertFalse(saved.parent.exists())
            started = invoke(*START)
            self.assertEqual(started["status"], "started")
            self.assertEqual(started["next"]["run"], "demo.setup.pick_demo")
            self.assertEqual(started["toolkit"], f'python3 "{TOOLKIT}"')
            pick = invoke("question", "choose", "demo.setup.pick_demo.yard")
            self.assertEqual(pick["next"]["run"], "demo.setup.ready_to_build")
            before = saved.read_bytes()
            blocked = invoke(*START)
            self.assertEqual((blocked["status"], blocked["reason"]), ("refused", problem))
            self.assertNotIn("state", blocked)
            self.assertEqual(saved.read_bytes(), before)
            self.assertEqual(invoke(*START)["status"], "resumed")
        self.assertEqual(check.call_args_list, [mock.call(())] * 4)

    def test_interpreter_lookup_is_local_and_ignores_the_project(self):
        found = subprocess.CompletedProcess([], 0, sys.executable + "\n", "")
        with mock.patch.object(locked_runtime.shutil, "which", return_value="/tools/uv"), \
                mock.patch.dict(os.environ, {"VIRTUAL_ENV": "unrelated", "PYTHONPATH": "other"}), \
                mock.patch.object(locked_runtime.subprocess, "run", return_value=found) as run:
            self.assertEqual(locked_runtime.installed_python(), sys.executable)
        args, kwargs = run.call_args
        self.assertEqual(args[0][1:3], ["python", "find"])
        for option in ("--system", "--no-project", "--no-config", "--offline",
                       "--no-python-downloads", ">=3.11,<3.14"):
            self.assertIn(option, args[0])
        self.assertEqual(kwargs["cwd"], PLUGIN)
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertNotIn("VIRTUAL_ENV", kwargs["env"])
        self.assertNotIn("PYTHONPATH", kwargs["env"])

    def test_no_compatible_python_or_uv_crash_gives_a_safe_fix(self):
        for diagnostic, expected in (("no matching Python", "/analytics-agent:setup"),
                                     ("panicked at uv/src/main.rs", "uv crashed")):
            failed = subprocess.CompletedProcess([], 1, "", diagnostic + " private diagnostic")
            with self.subTest(diagnostic=diagnostic), \
                    mock.patch.object(locked_runtime.shutil, "which", return_value="/tools/uv"), \
                    mock.patch.object(locked_runtime.subprocess, "run", return_value=failed), \
                    self.assertRaisesRegex(ValueError, expected) as caught:
                locked_runtime.installed_python()
            self.assertNotIn("private diagnostic", str(caught.exception))

    def test_a_mac_without_developer_tools_is_given_the_uv_command(self):
        # Its /usr/bin/python3 only opens a prompt to install them, on every call.
        for tools, expected in ((True, "python3"), (False, "uv run")):
            with self.subTest(tools=tools), mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(shutil, "which", return_value="/usr/bin/python3"), \
                    mock.patch.object(os.path, "lexists", return_value=tools):
                self.assertTrue(locked_runtime.python_launcher().startswith(expected))

    def test_dashboard_preflight_uses_the_shared_python_resolver(self):
        import dashboard_preflight

        version = subprocess.CompletedProcess([], 0, "[3, 13, 2]", "")
        with mock.patch.object(locked_runtime, "installed_python", return_value=sys.executable) as resolve, \
                mock.patch.object(subprocess, "run", return_value=version) as run:
            result = dashboard_preflight.preflight(source="file")["checks"]["python"]
        resolve.assert_called_once_with()
        self.assertEqual(result, {"status": "available", "version": "3.13.2", "executable": sys.executable})
        self.assertEqual(run.call_args.args[0][0], sys.executable)

    def use_stock_mac_with_uv(self):
        if sys.platform != "darwin" or not shutil.which("uv"):
            self.skipTest("macOS and uv required")
        system = Path("/usr/bin/python3")
        if not system.is_file() or subprocess.call([system, "-c", "import sys; sys.exit(sys.version_info >= (3,11))"]):
            self.skipTest("needs an older system Python")
        (self.bin / "uv").symlink_to(shutil.which("uv"))
        self.env.update(PATH=str(self.bin) + ":/usr/bin:/bin", UV_MANAGED_PYTHON="1")

    def test_metrics_commands_on_a_stock_mac_python_relaunch_instead_of_crashing(self):
        # The metrics driver reads uv.lock with tomllib (3.11 and later); a stock macOS python3 is 3.9.
        self.use_stock_mac_with_uv()
        code, result = self.cli("python3", "metrics", "--runtime", str(self.root / "runtime"), "setup", "--demo",
                                script=AGENT)
        self.assertIn(result.get("status"), ("BLOCKED", "blocked", "OK", "ok", "ready"), result)

    def test_no_managed_interpreter_stops_without_downloading_python(self):
        self.use_stock_mac_with_uv()
        self.env["UV_PYTHON_INSTALL_DIR"] = str(self.root / "no interpreters")
        code, result = self.cli("python3", *START)
        self.assertEqual((code, result["status"]), (2, "blocked"))
        self.assertIn("/analytics-agent:setup", result["fix"])
        self.assertFalse((self.folder / ".atlan-analytics").exists())
        self.assertFalse((self.root / "no interpreters").exists())

    def test_stock_mac_and_uv_managed_python_with_no_other_interpreter_on_path(self):
        self.use_stock_mac_with_uv()
        found = subprocess.run(["uv", "python", "find", "--managed-python", "--no-project",
                                "--no-config", "--offline", "--no-python-downloads", ">=3.11,<3.14"],
                               env=self.env, capture_output=True)
        if found.returncode:
            self.skipTest("no managed Python 3.11 to 3.13 installed")
        (self.folder / ".python-version").write_text("3.9")
        code, result = self.cli("python3", *START)
        # The managed interpreter is usable, but the empty cache cannot start the demo offline.
        self.assertEqual((code, result["status"]), (0, "refused"))
        self.assertIn("/analytics-agent:setup", result["reason"])
        self.assertNotIn("next", result)
        self.assertFalse((self.folder / ".atlan-analytics").exists())
        code, _ = self.cli("python3", "location", "--workspace", ".", script=BUILD / "project.py")
        self.assertEqual(code, 0)
        self.assertFalse(any((self.root / "empty cache").glob("archive-v*/*/*.dist-info")))
