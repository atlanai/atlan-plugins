"""Setup asks before the first download. A later plugin update may only refresh what was approved there."""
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

PLUGIN = Path(__file__).resolve().parents[2] / "plugins/atlanai-analytics"
SKILL = PLUGIN / "skills/setup"
SCRIPT = SKILL / "scripts/prepare.py"
SPEC = importlib.util.spec_from_file_location("analytics_package_setup", SCRIPT)
setup = importlib.util.module_from_spec(SPEC)
with mock.patch.object(sys, "path", sys.path.copy()):
    SPEC.loader.exec_module(setup)
    import runtime_check

runtime = setup.locked_runtime
FIND_PYTHON = runtime.installed_python
INFO = {"python": "3.12.1", "platform": "linux", "machine": "x86_64"}
OK = subprocess.CompletedProcess([], 0, json.dumps(INFO), "")
MISS = subprocess.CompletedProcess([], 1, "", "Network connectivity is disabled: private detail")


class Setup(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(folder)}))
        self.enterContext(mock.patch.object(runtime.shutil, "which", return_value="/existing/uv"))
        self.enterContext(mock.patch.object(runtime, "installed_python", return_value=sys.executable))
        self.libpq = self.enterContext(mock.patch.object(runtime, "libpq_available", return_value=True))
        self.run_uv = self.enterContext(mock.patch.object(subprocess, "run", return_value=OK))
        self.path = runtime.summary_path()

    def cli(self, *args, code=0):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(setup.main(args), code)
        return json.loads(output.getvalue())

    def commands(self):
        return [call.args[0] for call in self.run_uv.call_args_list]

    def test_profile_names_are_fixed_and_independent_of_project_contents(self):
        self.assertEqual(setup.features(["core"]), [])
        self.assertEqual(setup.features(["core", "pbix", "pbix"]), ["duckdb", "pbix"])
        self.assertEqual(setup.features(["powerbi"]), ["duckdb", "pbix", "powerbi"])
        self.assertEqual(setup.features(["all"]), sorted(runtime.EXTRAS))
        self.assertEqual(set(runtime_check.IMPORTS), runtime.EXTRAS | {"core"})
        for args in ([], ["--app", "core"], ["--apply"], ["--apply", "--with"],
                     ["--apply", "snowflake postgres"], ["--plan", "core", "--apply", "all"],
                     ["--status", "--apply", "core"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                setup.main(args)
        self.run_uv.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_demo_and_local_evals_are_the_same_small_offline_check(self):
        for name in ("demo", "local-evals"):
            self.assertEqual(setup.features([name]), [])
            result = self.cli("--check", name)
            self.assertEqual(result["status"], "ready")
            self.assertEqual(result["tools_for"], ["demos and local evaluations"])
            self.assertNotIn("core", json.dumps(result))
            self.assertEqual(self.commands()[-1], runtime._command([]) +
                             [str(PLUGIN / "runtime_check.py"), "--verify"])
        self.assertEqual(json.loads(self.path.read_text())["features"], [])

    def test_cached_selection_recovers_stale_status_without_downloading(self):
        self.cli("--apply", "postgres")
        self.run_uv.reset_mock()
        with mock.patch.object(runtime, "fingerprint", return_value="updated"):
            self.assertEqual(self.cli("--status", code=2)["status"], "stale")
            self.assertEqual(self.cli("--check", "databricks")["status"], "ready")
            status = self.cli("--status")
            self.assertTrue(status["recorded"])
            self.assertIn("direct Databricks access", status["tools_for"])
            self.assertNotIn("direct PostgreSQL access", status["tools_for"])
            self.assertEqual(len(self.commands()), 2)
            self.assertTrue(all("--offline" in cmd for cmd in self.commands()))

    def test_check_only_previews_a_download_on_a_cache_miss(self):
        self.run_uv.return_value = MISS
        result = self.cli("--check", "pbix", "snowflake")
        self.assertEqual(result, self.cli("--plan", "pbix", "snowflake"))
        self.run_uv.assert_called_once()
        self.assertIn("--offline", self.commands()[0])
        self.assertEqual(self.commands()[0][-4:], ["--verify", "duckdb", "pbix", "snowflake"])
        self.assertFalse(self.path.exists())

    def test_check_is_scoped_to_this_task_even_with_a_saved_selection(self):
        self.cli("--apply", "postgres")
        before = self.path.read_bytes()
        self.run_uv.reset_mock()
        self.assertEqual(self.cli("--check", "demo")["status"], "ready")
        self.assertNotIn("--extra", self.commands()[0])
        self.run_uv.return_value = MISS
        plan = self.cli("--check", "databricks")
        self.assertIn("direct Databricks access", plan["tools_for"])
        self.assertNotIn("postgres", self.commands()[1])
        self.assertTrue(all("--offline" in cmd for cmd in self.commands()))
        self.assertEqual(before, self.path.read_bytes())

    def test_check_does_not_offer_downloads_for_other_errors(self):
        self.run_uv.return_value = subprocess.CompletedProcess([], 1, "libpq", "")
        self.assertIn("libpq", self.cli("--check", "postgres", code=2)["reason"])
        self.run_uv.return_value = subprocess.CompletedProcess([], 1, "core", "")
        self.assertIn("demos and local evaluations", self.cli("--check", "demo", code=2)["reason"])
        self.assertTrue(all("--offline" in cmd for cmd in self.commands()))
        self.assertFalse(self.path.exists())

    def test_preview_names_direct_pins_and_never_launches_a_project(self):
        result = self.cli("--plan", "databricks", "powerbi")
        self.assertEqual(result["source"], runtime.package_sources())
        self.assertTrue(result["source"].startswith("PyPI"))
        self.assertEqual(result["tools_for"], ["demos and local evaluations", "direct Databricks access",
                                               "building metrics on your data", "Power BI files (.pbix)",
                                               "Power BI workspaces"])
        manifest = tomllib.loads((PLUGIN / "pyproject.toml").read_text())["project"]
        expected = manifest["dependencies"].copy()
        for group in ("databricks", "duckdb", "pbix", "powerbi"):
            expected += manifest["optional-dependencies"][group]
        self.assertEqual(result["direct_packages"], expected)
        self.assertEqual(self.cli("--plan", "all")["system_requirements"], ["libpq"])
        self.run_uv.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_apply_only_primes_named_groups_then_verifies_with_the_network_disabled(self):
        result = self.cli("--apply", "databricks")
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["tools_for"], ["demos and local evaluations", "direct Databricks access",
                                               "building metrics on your data"])
        online, offline = self.commands()
        probe = str(PLUGIN / "runtime_check.py")
        self.assertEqual(online, [arg for arg in runtime._command(["databricks", "duckdb"])
                                  if arg != "--offline"] + [probe, "--prime"])
        self.assertEqual(offline, runtime._command(["databricks", "duckdb"])
                         + [probe, "--verify", "databricks", "duckdb"])
        for flag in ("--frozen", "--no-dev", "--isolated", "--no-build", "--no-config", "--no-python-downloads"):
            self.assertIn(flag, online)
        self.assertEqual(json.loads(self.path.read_text()), {
            "features": ["databricks", "duckdb"], "fingerprint": runtime.fingerprint(),
            "approved": {"features": ["databricks", "duckdb"], "sources": ["GitHub", "PyPI"]}, **INFO})
        with self.assertRaises(ValueError):
            runtime.command(SCRIPT, ["--apply", "all"])

    def test_adding_a_connector_never_downloads_an_earlier_selection(self):
        self.cli("--apply", "snowflake")
        self.cli("--apply", "pbix")
        self.assertNotIn("snowflake", self.commands()[2])
        self.assertNotIn("snowflake", self.commands()[3])
        before = self.path.read_bytes()
        result = self.cli("--status")
        self.assertIn("--offline", self.commands()[-1])
        self.assertEqual(result["tools_for"], ["demos and local evaluations", "building metrics on your data",
                                               "Power BI files (.pbix)", "direct Snowflake access"])
        self.assertEqual(before, self.path.read_bytes())

    def test_missing_or_stale_summary_cannot_select_online_packages(self):
        self.assertFalse(self.cli("--status")["recorded"])
        self.assertFalse(self.path.exists())
        self.assertIn("--offline", self.commands()[0])
        self.cli("--apply", "snowflake")
        self.run_uv.reset_mock()
        with mock.patch.object(runtime, "fingerprint", return_value="updated"):
            stale = self.cli("--status", code=2)
            self.assertEqual(stale["status"], "stale")
            self.assertIn("tool you approved", stale["reason"])
            self.run_uv.assert_not_called()
            self.cli("--apply", "core")
            self.assertEqual(json.loads(self.path.read_text())["features"], [])
        for invalid in ("[", '{"features":["--with"]}', '{"features":[{}]}'):
            self.path.write_text(invalid)
            self.assertFalse(self.cli("--status")["recorded"])
            self.assertIn("--offline", self.commands()[-1])
            self.assertNotIn("--extra", self.commands()[-1])

    def test_cache_eviction_and_a_failed_repair_do_not_destroy_the_last_summary(self):
        self.cli("--apply", "pbix")
        before = self.path.read_bytes()
        self.run_uv.return_value = MISS
        missing = self.cli("--status", code=2)
        self.assertIn("/analytics-agent:setup", missing["reason"])
        self.assertIn("pbix", missing["reason"])
        self.assertIn("--offline", self.commands()[-1])
        failed = self.cli("--apply", "pbix", code=2)
        self.assertIn("PyPI", failed["reason"])
        self.assertNotIn("private", str(failed))
        self.assertEqual(before, self.path.read_bytes())

    def test_success_requires_a_second_isolated_launch_and_working_system_libraries(self):
        for failure, expected in ((MISS, "cache"), (subprocess.CompletedProcess([], 1, "libpq\n", ""), "libpq")):
            with self.subTest(expected=expected):
                self.run_uv.side_effect = [OK, failure]
                failed = self.cli("--apply", "postgres", code=2)
                self.assertIn(expected, failed["reason"])
                self.assertFalse(self.path.exists())

    def test_integrity_failure_is_not_a_network_retry(self):
        self.run_uv.return_value = subprocess.CompletedProcess([], 1, "", "Failed to download: hash mismatch, private detail")
        result = self.cli("--apply", "core", code=2)
        self.assertIn("locked hash", result["reason"])
        self.assertNotIn("private", result["reason"])
        self.assertFalse(self.path.exists())
        self.run_uv.assert_called_once()

    def test_missing_uv_stops_before_any_download(self):
        with mock.patch.object(runtime.shutil, "which", return_value=None):
            self.assertIn("uv on PATH", self.cli("--apply", "core", code=2)["reason"])
        self.assertFalse(self.path.exists())
        self.run_uv.assert_not_called()

    def test_missing_python_plans_without_downloading_or_recording_readiness(self):
        self.run_uv.return_value = subprocess.CompletedProcess([], 1, b"", b"error: No interpreter found")
        with mock.patch.object(runtime, "installed_python", FIND_PYTHON):
            result = self.cli("--check", "demo")
            self.assertEqual(result, self.cli("--plan", "demo"))
            self.assertNotEqual(self.cli("--status", code=2)["status"], "ready")
        self.assertEqual(result["status"], "plan")
        self.assertEqual(result["python_download"], "Python 3.13, from the builds uv uses, on GitHub; about 17 to 30 MB")
        self.assertFalse(self.path.exists())
        self.assertEqual(len(self.commands()), 3)
        for cmd in self.commands():
            self.assertEqual(cmd[1:3], ["python", "find"])
            self.assertIn("--no-python-downloads", cmd)
            self.assertIn("--offline", cmd)

    def test_apply_downloads_python_once_before_priming_packages(self):
        self.run_uv.side_effect = [
            subprocess.CompletedProcess([], 1, b"", b"error: No interpreter found"),
            subprocess.CompletedProcess([], 0, b"", b""),
            OK, OK,
        ]
        with mock.patch.object(runtime, "installed_python", FIND_PYTHON):
            self.assertEqual(self.cli("--apply", "demo")["status"], "ready")
        lookup, download, prime, verify = self.commands()
        self.assertEqual(download, ["uv", "run", "--no-project", "--no-config", "--python", "3.13", "python", "-c", "pass"])
        self.assertEqual(prime[-1], "--prime")
        self.assertEqual(verify[-1], "--verify")
        for cmd in (lookup, prime, verify):
            self.assertIn("--no-python-downloads", cmd)
        self.assertIn("--offline", verify)

    def test_python_download_failure_is_sanitized_and_never_primes_packages(self):
        for policy, diagnostic, expected in (
            ("never", b"downloads are disabled; private detail", "ask your administrator"),
            ("manual", b"Failed to download; private detail", "Check network access to GitHub"),
        ):
            with self.subTest(policy=policy), mock.patch.dict(os.environ, {"UV_PYTHON_DOWNLOADS": policy}), \
                    mock.patch.object(runtime, "installed_python", FIND_PYTHON):
                self.run_uv.reset_mock()
                self.run_uv.side_effect = [
                    subprocess.CompletedProcess([], 1, b"", b"error: No interpreter found"),
                    subprocess.CompletedProcess([], 1, b"", diagnostic),
                ]
                result = self.cli("--apply", "demo", code=2)
                self.assertIn("Python 3.13", result["reason"])
                self.assertIn(expected, result["reason"])
                self.assertNotIn("private detail", result["reason"])
                self.assertEqual(len(self.commands()), 2)
                self.assertFalse(self.path.exists())

    def test_postgres_without_libpq_is_refused_before_any_download(self):
        self.libpq.return_value = False
        for action in ("--plan", "--check", "--apply"):
            with self.subTest(action=action):
                self.assertIn("libpq", self.cli(action, "postgres", code=2)["reason"])
        self.run_uv.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_all_without_libpq_sets_up_every_other_connector_and_says_why_postgres_was_skipped(self):
        self.libpq.return_value = False
        skipped = [{"tools_for": "direct PostgreSQL access", "reason": runtime.LIBPQ_HELP}]
        plan = self.cli("--plan", "all")
        self.assertEqual(plan["skipped"], skipped)
        self.assertNotIn("direct PostgreSQL access", plan["tools_for"])
        self.assertFalse(any(name.startswith("psycopg") for name in plan["direct_packages"]))
        self.assertEqual(plan["system_requirements"], [])
        result = self.cli("--apply", "all")
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["skipped"], skipped)
        self.assertIn("direct Snowflake access", result["tools_for"])
        self.assertNotIn("postgres", " ".join(arg for cmd in self.commands() for arg in cmd))
        self.assertNotIn("postgres", json.loads(self.path.read_text())["features"])
        self.libpq.return_value = True
        self.assertNotIn("skipped", self.cli("--plan", "all"))

    def test_package_sources_are_named_from_the_lock_without_credentials(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "uv.lock").write_text(
            '[[package]]\nname = "a"\nsource = { registry = "https://pypi.org/simple" }\n'
            '[[package]]\nname = "b"\nsource = { registry = "https://user:secret@mirror.example:8443/simple/" }\n'
            '[[package]]\nname = "plugin"\nsource = { virtual = "." }\n')
        with mock.patch.object(runtime, "ROOT", folder):
            self.assertEqual(runtime.package_sources(), "PyPI and mirror.example:8443")
        (folder / "uv.lock").write_text(
            '[[package]]\nname = "b"\nsource = { registry = "https://mirror.example/simple/" }\n')
        for name in ("pyproject.toml", "runtime_check.py"):
            (folder / name).write_bytes((PLUGIN / name).read_bytes())
        self.run_uv.return_value = MISS
        with mock.patch.object(runtime, "ROOT", folder):
            reason = self.cli("--apply", "core", code=2)["reason"]
        self.assertIn("mirror.example", reason)
        self.assertNotIn("PyPI", reason)


class Update(unittest.TestCase):
    """What the first tool launches do once a plugin update has changed the pinned packages."""

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(folder)}))
        self.enterContext(mock.patch.object(runtime.shutil, "which", return_value="/existing/uv"))
        self.enterContext(mock.patch.object(runtime, "installed_python", return_value=sys.executable))
        self.enterContext(mock.patch.object(runtime, "libpq_available", return_value=True))
        self.pins = self.enterContext(mock.patch.object(runtime, "fingerprint", return_value="first"))
        self.enterContext(mock.patch.object(subprocess, "run", side_effect=self.uv))
        self.enterContext(mock.patch.object(runtime, "_refresh_tried", set()))
        self.path, self.cached, self.calls, self.online = runtime.summary_path(), set(), [], OK
        self.keeps = True

    def uv(self, argv, **_):
        """Stand in for uv and its package cache: a wheel is there only once it was fetched for these pins."""
        needs = {(self.pins(), name) for name in ["core", *(argv[i + 1] for i, arg in enumerate(argv) if arg == "--extra")]}
        self.calls.append("offline" if "--offline" in argv else sorted(name for _, name in needs))
        if "--offline" in argv:
            return OK if needs <= self.cached else MISS
        if self.online is OK and self.keeps:
            self.cached |= needs
        return self.online

    def setup(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            setup.main(args)
        return json.loads(output.getvalue())

    def update(self):
        self.pins.return_value = "second"
        self.calls.clear()

    def launch(self, *features):
        with contextlib.redirect_stderr(io.StringIO()) as said:
            problem = runtime.check_ready(features)
        return problem, said.getvalue()

    def downloads(self):
        return [call for call in self.calls if call != "offline"]

    def test_the_first_use_of_an_approved_tool_fetches_its_new_version_once(self):
        self.setup("--apply", "snowflake")
        self.update()
        problem, said = self.launch("duckdb")
        self.assertIsNone(problem)
        self.assertIn("PyPI and GitHub", said)
        self.assertEqual(self.downloads(), [["core", "duckdb"]])
        self.assertEqual(self.launch("duckdb"), (None, ""))
        self.assertEqual(self.launch("duckdb", "snowflake")[0], None)
        self.assertEqual(self.downloads(), [["core", "duckdb"], ["core", "duckdb", "snowflake"]])
        self.calls.clear()
        self.assertEqual(self.launch("snowflake"), (None, ""))
        self.assertEqual(self.calls, ["offline"])

    def test_a_script_launch_fetches_first_and_itself_stays_offline(self):
        self.setup("--apply", "duckdb")
        self.update()
        with contextlib.redirect_stderr(io.StringIO()):
            argv = runtime.command(PLUGIN / "skills/analytics-build/scripts/local_data.py", [], ["duckdb"])
        self.assertEqual(self.downloads(), [["core", "duckdb"]])
        self.assertIn("--offline", argv)

    def test_a_tool_that_was_only_checked_is_never_fetched(self):
        self.setup("--apply", "demo")
        self.cached |= {("first", name) for name in ("core", "duckdb", "snowflake")}
        self.assertEqual(self.setup("--check", "snowflake")["status"], "ready")
        self.update()
        self.assertIn("/analytics-agent:setup", self.launch("snowflake", "duckdb")[0])
        self.assertEqual(self.downloads(), [])
        self.assertIsNone(self.launch()[0])
        self.assertEqual(self.downloads(), [["core"]])

    def test_a_new_package_source_needs_a_new_yes(self):
        self.setup("--apply", "snowflake")
        self.update()
        with mock.patch.object(runtime, "source_names", return_value={"PyPI", "GitHub", "mirror.example"}):
            self.assertIn("/analytics-agent:setup", self.launch("duckdb")[0])
            self.assertEqual(self.downloads(), [])
            self.setup("--apply", "pbix")   # A yes to the new source for one tool does not cover the others.
            self.setup("--apply", "demo")
        self.assertEqual(json.loads(self.path.read_text())["approved"]["features"], ["duckdb", "pbix"])

    def test_a_cached_version_is_used_without_contacting_a_source(self):
        self.setup("--apply", "snowflake")
        self.update()
        self.cached |= {("second", "core"), ("second", "duckdb")}
        self.online = MISS
        self.assertEqual(self.launch("duckdb"), (None, ""))
        self.assertEqual(self.downloads(), [])

    def test_a_failed_download_is_tried_once_per_launch_and_again_later(self):
        self.setup("--apply", "duckdb")
        before = self.path.read_bytes()
        self.update()
        self.online = MISS
        for _ in range(2):
            self.assertIn("/analytics-agent:setup", self.launch("duckdb")[0])
        self.assertEqual(len(self.downloads()), 1)
        self.assertEqual(self.path.read_bytes(), before)
        self.online = OK
        with mock.patch.object(runtime, "_refresh_tried", set()):   # The next command is a new process.
            self.assertIsNone(self.launch("duckdb")[0])

    def test_a_download_that_uv_does_not_keep_is_not_recorded(self):
        self.setup("--apply", "duckdb")
        before = self.path.read_bytes()
        self.update()
        self.keeps = False
        self.assertIn("/analytics-agent:setup", self.launch("duckdb")[0])
        self.assertEqual(self.downloads(), [["core", "duckdb"]])
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_wrong_hash_stops_the_launch_with_its_own_message(self):
        self.setup("--apply", "duckdb")
        self.update()
        self.online = subprocess.CompletedProcess([], 1, "", "hash mismatch, private detail")
        self.assertIn("locked hash", self.launch("duckdb")[0])
        with mock.patch.object(runtime, "_refresh_tried", set()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(ValueError, "locked hash"):
            runtime.command(PLUGIN / "skills/analytics-build/scripts/local_data.py", [], ["duckdb"])

    def test_a_damaged_or_older_record_approves_nothing(self):
        good = {"features": ["duckdb"], "fingerprint": "first",
                "approved": {"features": ["duckdb"], "sources": ["PyPI", "GitHub"]}, **INFO}
        for change in ({"approved": None}, {"approved": 7}, {"approved": {"features": ["duckdb"]}},
                       {"approved": {"features": ["--with"], "sources": ["PyPI", "GitHub"]}},
                       {"approved": {"features": ["duckdb"], "sources": 7}},
                       {"approved": {"features": {"duckdb": False}, "sources": ["PyPI", "GitHub"]}},
                       {"approved": {"features": ["duckdb"], "sources": {"PyPI": False, "GitHub": False}}},
                       {"features": {"duckdb": False}}, {"fingerprint": None}, {"features": 7}):
            with self.subTest(change=change):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps({**good, **change}))
                self.pins.return_value = "second"
                self.calls.clear()
                self.assertIn("/analytics-agent:setup", self.launch("duckdb")[0])
                self.assertEqual(self.setup("--check", "duckdb")["status"], "plan")
                self.assertEqual(self.downloads(), [])

    def test_a_setup_saved_during_the_download_is_kept(self):
        self.setup("--apply", "duckdb")
        self.update()

        def save_meanwhile(argv, **kwargs):
            result = self.uv(argv, **kwargs)
            if "--offline" not in argv:
                saved = json.loads(self.path.read_text())
                saved["approved"]["features"] = ["duckdb", "pbix"]
                self.path.write_text(json.dumps(saved))
            return result

        with mock.patch.object(subprocess, "run", side_effect=save_meanwhile):
            self.assertIsNone(self.launch("duckdb")[0])
        self.assertEqual(json.loads(self.path.read_text())["approved"]["features"], ["duckdb", "pbix"])

    def test_two_setups_at_once_keep_both_approvals(self):
        def finish_another_setup(argv, **kwargs):
            result = self.uv(argv, **kwargs)
            if "--offline" not in argv:
                with mock.patch.object(subprocess, "run", side_effect=self.uv):
                    self.setup("--apply", "snowflake")
            return result

        with mock.patch.object(subprocess, "run", side_effect=finish_another_setup):
            self.setup("--apply", "pbix")
        self.assertEqual(json.loads(self.path.read_text())["approved"]["features"], ["duckdb", "pbix", "snowflake"])

    def test_a_record_that_cannot_be_written_leaves_nothing_behind(self):
        self.setup("--apply", "duckdb")
        self.update()
        with mock.patch.object(os, "replace", side_effect=PermissionError) as replace:
            self.assertIsNone(self.launch("duckdb")[0])
            replace.assert_called_once()
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_the_sources_include_the_hosts_the_files_come_from(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "uv.lock").write_text(
            '[[package]]\nname = "a"\nsource = { registry = "https://pypi.org/simple" }\n'
            'wheels = [\n    { url = "https://user:secret@files.mirror.example/a.whl", hash = "sha256:0" },\n'
            "    { url = 'https://other.example/a.whl' },\n]\n")
        with mock.patch.object(runtime, "ROOT", folder):
            self.assertEqual(runtime.source_names(), {"PyPI", "files.mirror.example", "other.example"})
        self.assertEqual(runtime.source_names(), {"PyPI", "GitHub"})


class SetupBoundary(unittest.TestCase):
    def test_missing_helpers_never_fall_back_to_remote_skill_resources(self):
        for path in (PLUGIN / "skills").rglob("*.md"):
            with self.subTest(path=path.relative_to(PLUGIN)):
                text = " ".join(path.read_text(encoding="utf-8").split())
                self.assertNotIn("atlan://defaults/skills", text)
                self.assertNotRegex(text, r"(?i)skill directory fetched .*?through MCP")
        build = PLUGIN / "skills/analytics-build"
        for path in (build / "SKILL.md", build / "references/project-conventions.md"):
            self.assertIn("refresh the plugin", path.read_text(encoding="utf-8"))

    def test_only_explicit_setup_uses_cache_preparation(self):
        text = (SKILL / "SKILL.md").read_text()
        frontmatter = text.split("---", 2)[1]
        self.assertIn("disable-model-invocation: true", frontmatter)
        self.assertIn("user-invocable: true", frontmatter)
        self.assertIn("allow_implicit_invocation: false", (SKILL / "agents/openai.yaml").read_text())
        for path in PLUGIN.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            if path != SCRIPT:
                self.assertNotIn("locked_runtime.prepare(", source, path)
            if path != PLUGIN / "locked_runtime.py":
                self.assertNotIn("locked_runtime._project_args(", source, path)
        for path in (PLUGIN / "skills").rglob("*.md"):
            if SKILL not in path.parents:
                self.assertNotIn("scripts/prepare.py", path.read_text(encoding="utf-8"), path)

    def test_setup_opens_with_one_plan_and_never_requires_an_argument(self):
        readme = (PLUGIN / "README.md").read_text()
        self.assertIn("Type `/analytics-agent:setup`", readme)
        self.assertNotIn("`core`", readme)
        self.assertIn("PyPI", readme)
        for path in [PLUGIN / "README.md", *(PLUGIN / "skills").rglob("*.md")]:
            with self.subTest(path=path.relative_to(PLUGIN)):
                self.assertNotRegex(path.read_text(), r"/analytics-agent:setup +(?:core|demo|duckdb|pbix|"
                                    r"powerbi|databricks|snowflake|postgres|all|status)\b")
        skill = (SKILL / "SKILL.md").read_text()
        plan, flow = skill.split("Shall I start?", 1)
        for item in ("before any tool call", "dependencies", "warehouse connections",
                     "name and size", "subfolders", "Atlan", "downloading"):
            self.assertIn(item, " ".join(plan.split()))
        self.assertNotIn("Try the demo", plan)
        self.assertNotIn("prepare.py", plan)
        self.assertIn("Not now", flow)
        order = ("setup-survey", "--check duckdb", "Wait for an explicit reply", "--apply duckdb")
        positions = [flow.index(step) for step in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("On decline or cancellation, stop", flow)
        self.assertIn("Include any `python_download` in that same question", " ".join(flow.split()))
        self.assertIn("after a plugin update", " ".join(flow.split()))
        self.assertIn("after a plugin update", " ".join(readme.split()))
        self.assertIn("download approval never grants source access", " ".join(flow.split()))

    def test_setup_survey_is_a_listing_not_a_project_or_warehouse_read(self):
        survey = PLUGIN / "skills/source-survey"
        self.assertIn("`setup-survey`", (survey / "SKILL.md").read_text())
        guide = (survey / "references/discovery.md").read_text()
        listing = guide.split("## `setup-survey`", 1)[1].split("## `connections`", 1)[0]
        self.assertIn('--workspace "."', listing)
        self.assertIn("mcp__search_tools", listing)
        self.assertIn("Send no local names", listing)
        self.assertNotIn("mcp__call_", listing)
        self.assertNotIn("SELECT 1", listing)
        self.assertNotIn("--run-dir", listing)

    def test_import_checks_never_expose_native_module_errors(self):
        def load(module):
            if module == "psycopg":
                raise ImportError("private path: libpq library not found")

        with mock.patch.object(runtime_check.importlib, "import_module", side_effect=load), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runtime_check.main(["postgres"], verify=True), 1)
        self.assertEqual(output.getvalue(), "libpq\n")
