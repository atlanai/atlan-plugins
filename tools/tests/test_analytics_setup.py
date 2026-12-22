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
            "approved_sources": ["GitHub", "PyPI"], **INFO})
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
            self.assertIn("next time", stale["reason"])
            self.run_uv.assert_not_called()
            self.cli("--apply", "core")
            self.assertEqual(json.loads(self.path.read_text())["features"], [])
        for invalid in ("[", '{"features":["--with"]}', '{"features":[{}]}'):
            self.path.write_text(invalid)
            self.assertFalse(self.cli("--status")["recorded"])
            self.assertIn("--offline", self.commands()[-1])
            self.assertNotIn("--extra", self.commands()[-1])

    def update(self, **patches):
        """Run the next tool launch as if the plugin had just been updated to new pins."""
        self.run_uv.reset_mock()
        with mock.patch.multiple(runtime, fingerprint=mock.Mock(return_value="updated"), **patches), \
                contextlib.redirect_stderr(io.StringIO()) as said:
            problem = runtime.check_ready(["duckdb"])
        return problem, said.getvalue()

    def test_a_plugin_update_refreshes_the_approved_tools_once_without_asking_again(self):
        self.cli("--apply", "snowflake")
        problem, said = self.update()
        self.assertIsNone(problem)
        online, launch = self.commands()
        self.assertEqual(online, [arg for arg in runtime._command(["duckdb", "snowflake"]) if arg != "--offline"]
                         + [str(PLUGIN / "runtime_check.py"), "--prime"])
        for flag in ("--frozen", "--no-build", "--no-config", "--no-python-downloads"):
            self.assertIn(flag, online)
        self.assertIn("--offline", launch)
        self.assertIn("PyPI and GitHub", said)
        self.assertEqual(json.loads(self.path.read_text())["fingerprint"], "updated")
        problem, said = self.update()
        self.assertIsNone(problem)
        self.assertEqual(said, "")
        self.assertTrue(all("--offline" in cmd for cmd in self.commands()))

    def test_every_bundled_script_launch_refreshes_first(self):
        self.cli("--apply", "duckdb")
        self.run_uv.reset_mock()
        with mock.patch.object(runtime, "fingerprint", return_value="updated"), \
                contextlib.redirect_stderr(io.StringIO()):
            runtime.command(PLUGIN / "skills/analytics-build/scripts/local_data.py", [], ["duckdb"])
        self.assertEqual(self.commands()[0][-1], "--prime")

    def test_a_refresh_needs_an_approved_download_from_the_same_sources(self):
        self.cli("--check", "duckdb")   # Already cached, so nobody was asked about downloads.
        self.update()
        self.assertTrue(all("--offline" in cmd for cmd in self.commands()))
        self.cli("--apply", "duckdb")
        self.cli("--check", "duckdb")   # A later check keeps the approval.
        self.update(source_names=mock.Mock(return_value={"PyPI", "mirror.example"}))
        self.assertTrue(all("--offline" in cmd for cmd in self.commands()))
        self.update(source_names=mock.Mock(return_value={"PyPI"}))
        self.assertEqual(self.commands()[0][-1], "--prime")

    def test_a_failed_refresh_points_to_setup_and_is_tried_again(self):
        self.cli("--apply", "duckdb")
        before = self.path.read_bytes()
        self.run_uv.return_value = MISS
        for _ in range(2):
            problem, _ = self.update()
            self.assertIn("/analytics-agent:setup", problem)
            self.assertNotIn("private", problem)
            self.assertEqual(self.commands()[0][-1], "--prime")
            self.assertEqual(before, self.path.read_bytes())

    def test_an_unwritable_summary_does_not_stop_the_launch(self):
        self.cli("--apply", "duckdb")
        problem, _ = self.update(save_summary=mock.Mock(side_effect=PermissionError))
        self.assertIsNone(problem)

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
