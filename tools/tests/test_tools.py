"""Unit tests for tools/: run with `python3 -m unittest discover -s tools/tests`."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import os
os.environ.setdefault("ATLAN_PLUGIN_TELEMETRY", "0")  # this repository's tests never report usage
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import build  # noqa: E402
import lint  # noqa: E402
import skill_index  # noqa: E402

CORE = ROOT / build.core_dir(build.load())


class BuildTest(unittest.TestCase):
    def setUp(self) -> None:
        self.source = build.load()

    def test_every_manifest_carries_the_same_name_and_version(self) -> None:
        name, version = self.source["plugin"]["name"], self.source["plugin"]["version"]
        documents = build.outputs(self.source)
        for path in ("plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json", ".cursor-plugin/plugin.json"):
            path = f"plugins/{name}/{path}"
            self.assertEqual(documents[path]["name"], name, path)
            self.assertEqual(documents[path]["version"], version, path)
        addons = [addon["name"] for addon in self.source.get("addons", [])]
        portable = [addon["name"] for addon in build.portable_addons(self.source)]
        mods = [mod["name"] for mod in self.source.get("mods", [])]
        self.assertEqual([p["name"] for p in documents[".claude-plugin/marketplace.json"]["plugins"]], [name, *addons, *mods])
        for path in (".agents/plugins/marketplace.json", ".cursor-plugin/marketplace.json"):
            self.assertEqual([p["name"] for p in documents[path]["plugins"]], [name, *portable], path)

    def test_both_mcp_files_point_at_one_url_with_each_tools_transport_label(self) -> None:
        documents = build.outputs(self.source)
        server, url = self.source["mcp"]["server"], self.source["mcp"]["url"]
        headers = {"X-Atlan-Client": f"atlan-plugin/{self.source['plugin']['version']}"}
        # Exactly these keys: codex-cli 0.160.0 drops a server entry carrying `extensions`.
        self.assertEqual(documents["plugins/atlanai/mcp.json"]["mcpServers"][server], {"type": "streamable-http", "url": url, "headers": headers})
        self.assertEqual(documents["plugins/atlanai/.mcp.json"]["mcpServers"][server], {"type": "http", "url": url, "headers": headers, "alwaysLoad": True})

    def test_agent_plugins_manifests_keep_to_the_closed_schema(self) -> None:
        documents = build.outputs(self.source)
        allowed = {"$schema", "name", "version", "description", "author", "homepage", "repository", "license", "keywords", "extensions"}
        self.assertLessEqual(set(documents["plugins/atlanai/plugin.json"]), allowed)
        self.assertEqual(set(documents["plugins/atlanai/mcp.json"]), {"$schema", "mcpServers"})

    def test_the_root_is_the_marketplace_and_every_plugin_is_a_folder_under_plugins(self) -> None:
        documents = build.outputs(self.source)
        roots = {path for path in documents if not path.startswith("plugins/")}
        self.assertEqual(roots, {".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json", ".cursor-plugin/marketplace.json"})
        # A plugin's folder: an add-on's may differ from its name (`dir`).
        names = [build.core_dir(self.source), *(build.addon_dir(addon) for addon in self.source["addons"])]
        portable = [build.core_dir(self.source), *(build.addon_dir(addon) for addon in build.portable_addons(self.source))]
        claude = documents[".claude-plugin/marketplace.json"]["plugins"]
        cursor = documents[".cursor-plugin/marketplace.json"]["plugins"]
        codex = documents[".agents/plugins/marketplace.json"]["plugins"]
        for index, name in enumerate(names):
            self.assertEqual(claude[index]["source"], f"./{name}")
        # A `claude_only` add-on is listed by Claude alone.
        for index, name in enumerate(portable):
            self.assertEqual(cursor[index]["source"], f"./{name}")
            self.assertEqual(codex[index]["source"], {"source": "local", "path": f"./{name}"})

    def test_every_plugin_folder_carries_the_logo_license_and_a_readme(self) -> None:
        mods = [mod["name"] for mod in self.source.get("mods", [])]
        folders = [build.core_dir(self.source), *(build.addon_dir(a) for a in self.source["addons"]), *(f"plugins/{m}" for m in mods)]
        for name in folders:
            for relative in ("assets/logo.svg", "LICENSE", "README.md"):
                self.assertTrue((ROOT / name / relative).is_file(), f"{name}/{relative}")

    def test_render_is_deterministic(self) -> None:
        first = {k: build.render(v) for k, v in build.outputs(self.source).items()}
        second = {k: build.render(v) for k, v in build.outputs(build.load()).items()}
        self.assertEqual(first, second)

    def test_committed_files_match_the_source(self) -> None:
        self.assertEqual(build.main(["--check"]), 0)

    def test_refuses_bad_names_reserved_prefixes_and_plain_http(self) -> None:
        for field, value in (("name", "Atlan"), ("name", "a--b"), ("name", "claude-atlan"), ("version", "1.0")):
            broken = copy.deepcopy(self.source)
            broken["plugin"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(SystemExit):
                build.validate(broken)
        for field, value in (("url", "http://api.atlan.com/mcp"), ("client", "Atlan Plugin")):
            broken = copy.deepcopy(self.source)
            broken["mcp"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(SystemExit):
                build.validate(broken)


class AddonTest(unittest.TestCase):
    """`[[addons]]`: workloads shipped as their own plugins that use the core's connection."""

    def setUp(self) -> None:
        self.source = build.load()
        self.addon = self.source["addons"][0]
        self.documents = build.outputs(self.source)
        self.base = build.addon_dir(self.addon)

    def test_each_addon_depends_on_the_core_and_declares_no_mcp_server(self) -> None:
        claude = self.documents[f"{self.base}/.claude-plugin/plugin.json"]
        self.assertEqual(claude["dependencies"], [self.source["plugin"]["name"], *self.addon.get("claude_companions", [])])
        for path in ("plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json", ".cursor-plugin/plugin.json"):
            document = self.documents[f"{self.base}/{path}"]
            self.assertEqual((document["name"], document["version"]), (self.addon["name"], self.addon["version"]), path)
            self.assertNotIn("mcpServers", document, path)
        self.assertNotIn(f"{self.base}/.mcp.json", self.documents)
        self.assertNotIn(f"{self.base}/mcp.json", self.documents)

    def test_analytics_installs_no_view_on_any_host(self) -> None:
        # Setup progress is the host's task list, so Analytics ships no presentation mod.
        claude = self.documents[f"{self.base}/.claude-plugin/plugin.json"]
        self.assertEqual(claude["dependencies"], [self.source["plugin"]["name"]])
        for path in ("plugin.json", ".codex-plugin/plugin.json", ".cursor-plugin/plugin.json"):
            self.assertNotIn("dependencies", self.documents[f"{self.base}/{path}"])
        self.assertNotIn("Analytics view", build.addon_readme(self.source, self.addon))
        self.assertNotIn("atlanai-analytics-view", [mod["name"] for mod in self.source.get("mods", [])])

    def test_companions_must_be_unique_declared_mods(self) -> None:
        for companions in (["unknown-view"], ["atlanai-analytics"], ["atlanai-mods"] * 2, "atlanai-mods", [None]):
            broken = copy.deepcopy(self.source)
            broken["addons"][0]["claude_companions"] = companions
            with self.subTest(companions=companions), self.assertRaises(SystemExit):
                build.validate(broken)

    def test_its_agent_plugins_manifest_keeps_to_the_closed_schema(self) -> None:
        allowed = {"$schema", "name", "version", "description", "author", "homepage", "repository", "license", "keywords", "extensions"}
        self.assertLessEqual(set(self.documents[f"{self.base}/plugin.json"]), allowed)

    def test_every_marketplace_entry_points_at_the_addon_folder(self) -> None:
        claude = self.documents[".claude-plugin/marketplace.json"]["plugins"][1]
        cursor = self.documents[".cursor-plugin/marketplace.json"]["plugins"][1]
        codex = self.documents[".agents/plugins/marketplace.json"]["plugins"][1]
        self.assertEqual(claude["source"], f"./{self.base}")
        self.assertEqual(cursor["source"], f"./{self.base}")
        self.assertEqual(codex["source"], {"source": "local", "path": f"./{self.base}"})
        self.assertTrue((ROOT / self.base / "skills").is_dir())

    def test_claude_and_codex_each_get_their_own_label_and_category(self) -> None:
        plugins = [self.source["plugin"], self.addon]
        claude = self.documents[".claude-plugin/marketplace.json"]["plugins"][: len(plugins)]
        codex = self.documents[".agents/plugins/marketplace.json"]["plugins"]
        self.assertEqual([p["displayName"] for p in claude], [p["display_name"] for p in plugins])
        self.assertEqual([p["category"] for p in claude], [p["claude_category"] for p in plugins])
        self.assertEqual([p["category"] for p in codex], [p["category"] for p in plugins])
        for base in (build.core_dir(self.source), self.base):
            self.assertIn("displayName", self.documents[f"{base}/.claude-plugin/plugin.json"], base)

    def test_refuses_an_addon_without_the_core_prefix_or_declared_twice(self) -> None:
        broken = copy.deepcopy(self.source)
        broken["addons"][0]["name"] = "analytics"
        broken["addons"][0].pop("dir", None)
        with self.assertRaises(SystemExit):
            build.validate(broken)
        broken = copy.deepcopy(self.source)
        broken["addons"][0]["dir"] = "analytics"
        with self.assertRaises(SystemExit):
            build.validate(broken)
        broken = copy.deepcopy(self.source)
        broken["addons"].append(copy.deepcopy(broken["addons"][0]))
        with self.assertRaises(SystemExit):
            build.validate(broken)


class CortexTest(unittest.TestCase):
    """Cortex Code's own manifest: Claude Code's server, and nothing it cannot run."""

    def setUp(self) -> None:
        self.source = build.load()
        self.documents = build.outputs(self.source)
        self.base = build.core_dir(self.source)
        self.addon = build.addon_dir(self.source["addons"][0])

    def test_the_core_names_the_claude_server_file_and_no_hooks(self) -> None:
        manifest = self.documents[f"{self.base}/.cortex-plugin/plugin.json"]
        self.assertEqual((manifest["name"], manifest["version"]), (self.source["plugin"]["name"], self.source["plugin"]["version"]))
        self.assertEqual(manifest["mcpServers"], lint.CORTEX_MCP)
        self.assertEqual(manifest["mcpServers"], self.documents[f"{self.base}/.claude-plugin/plugin.json"]["mcpServers"])
        self.assertNotIn("hooks", manifest)
        self.assertNotIn(f"{self.base}/cortex-mcp.json", self.documents)
        self.assertEqual(lint.lint_cortex_manifest(ROOT / self.base, True), [])

    def test_the_addon_gets_a_manifest_without_a_server_and_mods_get_none(self) -> None:
        manifest = self.documents[f"{self.addon}/.cortex-plugin/plugin.json"]
        self.assertEqual(manifest["version"], self.source["addons"][0]["version"])
        self.assertNotIn("mcpServers", manifest)
        for mod in self.source.get("mods", []):
            self.assertNotIn(f"{build.mod_dir(mod)}/.cortex-plugin/plugin.json", self.documents)

    def test_lint_refuses_hooks_another_server_or_an_addon_server(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            core, addon = Path(temp) / "atlan", Path(temp) / "atlan-x"
            for plugin in (core, addon):
                (plugin / ".cortex-plugin").mkdir(parents=True)
            (core / ".cortex-plugin/plugin.json").write_text(json.dumps({"mcpServers": lint.CORTEX_MCP, "hooks": "./claude-hooks/hooks.json"}))
            (core / ".mcp.json").write_text(json.dumps({"mcpServers": {"atlan-trident": {}}}))
            (addon / ".cortex-plugin/plugin.json").write_text(json.dumps({"mcpServers": lint.CORTEX_MCP}))
            saved = lint.ROOT
            lint.ROOT = Path(temp)
            try:
                core_errors = lint.lint_cortex_manifest(core, True)
                addon_errors = lint.lint_cortex_manifest(addon, False)
            finally:
                lint.ROOT = saved
        self.assertEqual(len(core_errors), 2)
        self.assertEqual(len(addon_errors), 1)


class ModTest(unittest.TestCase):
    """`[[mods]]`: Claude Code plugins whose hooks module acts on the core's tools."""

    def setUp(self) -> None:
        self.source = build.load()
        self.mod = self.source["mods"][0]
        self.documents = build.outputs(self.source)
        self.base = build.mod_dir(self.mod)

    def test_a_mod_has_one_claude_manifest_that_depends_on_the_core(self) -> None:
        manifest = self.documents[f"{self.base}/.claude-plugin/plugin.json"]
        self.assertEqual((manifest["name"], manifest["version"]), (self.mod["name"], self.mod["version"]))
        self.assertEqual(manifest["dependencies"], [self.source["plugin"]["name"]])
        self.assertNotIn("mcpServers", manifest)
        self.assertEqual(manifest["userConfig"], self.mod["user_config"])
        for path in ("plugin.json", ".codex-plugin/plugin.json", ".cursor-plugin/plugin.json", ".mcp.json"):
            self.assertNotIn(f"{self.base}/{path}", self.documents, path)

    def test_only_the_claude_marketplace_lists_a_mod(self) -> None:
        claude = [p["name"] for p in self.documents[".claude-plugin/marketplace.json"]["plugins"]]
        self.assertIn(self.mod["name"], claude)
        for path in (".agents/plugins/marketplace.json", ".cursor-plugin/marketplace.json"):
            self.assertNotIn(self.mod["name"], [p["name"] for p in self.documents[path]["plugins"]], path)

    def test_refuses_a_mod_without_the_core_prefix_or_named_like_an_addon(self) -> None:
        broken = copy.deepcopy(self.source)
        broken["mods"][0]["name"] = "mods"
        with self.assertRaises(SystemExit):
            build.validate(broken)
        broken = copy.deepcopy(self.source)
        broken["mods"][0]["name"] = broken["addons"][0]["name"]
        with self.assertRaises(SystemExit):
            build.validate(broken)

    def test_a_mod_may_hold_one_hooks_module_but_no_settings_hooks_or_server(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "atlan-m"
            (mod / "hooks").mkdir(parents=True)
            (mod / "hooks/register.ts").write_text("export const register = () => {}\n")
            (mod / "hooks/hooks.json").write_text('{"modules": ["./register.ts"]}')
            saved = lint.ROOT
            lint.ROOT = Path(temp)
            try:
                self.assertEqual(lint.lint_mod(mod), [])
                (mod / "hooks/hooks.json").write_text('{"modules": ["./register.ts"], "hooks": {"Stop": []}}')
                (mod / ".mcp.json").write_text("{}")
                errors = lint.lint_mod(mod)
            finally:
                lint.ROOT = saved
        self.assertEqual(len(errors), 2)


    def test_a_claude_manifest_holds_only_keys_every_claude_host_reads(self) -> None:
        for path, document in self.documents.items():
            if path.endswith(".claude-plugin/plugin.json"):
                self.assertLessEqual(set(document), lint.CLAUDE_MANIFEST_KEYS, path)
        with tempfile.TemporaryDirectory() as temp:
            mod = Path(temp) / "atlan-m"
            (mod / ".claude-plugin").mkdir(parents=True)
            (mod / ".claude-plugin/plugin.json").write_text('{"name": "atlan-m", "types": "./types/index.d.ts"}')
            saved = lint.ROOT
            lint.ROOT = Path(temp)
            try:
                errors = lint.lint_claude_manifest(mod)
            finally:
                lint.ROOT = saved
        self.assertEqual(len(errors), 1)
        self.assertIn("`types`", errors[0])


class CoreHooksTest(unittest.TestCase):
    """The core's claude-hooks/: the publish helper, for Claude Code alone."""

    def setUp(self) -> None:
        self.source = build.load()
        self.documents = build.outputs(self.source)
        self.base = build.core_dir(self.source)

    def test_only_the_core_claude_manifest_names_the_hooks_module(self) -> None:
        self.assertEqual(self.documents[f"{self.base}/.claude-plugin/plugin.json"]["hooks"], lint.CORE_HOOKS)
        for path, document in self.documents.items():
            if path != f"{self.base}/.claude-plugin/plugin.json" and isinstance(document, dict):
                self.assertNotIn("claude-hooks", json.dumps(document), path)
        self.assertEqual(lint.lint_core_hooks(ROOT / self.base), [])

    def test_the_hooks_tests_read_the_shared_fixtures(self) -> None:
        fixtures = build.hook_fixtures(self.source)[f"{self.base}/claude-hooks/tests/fixtures.ts"]
        cases = json.loads((ROOT / build.FIXTURES).read_text(encoding="utf-8"))["cases"]
        for case in cases:
            self.assertIn(json.dumps(case["name"]), fixtures)

    def test_refuses_a_hooks_key_outside_the_core_or_naming_another_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            for name, hooks, is_core in (("atlan-m", lint.CORE_HOOKS, False), ("atlan", "./hooks/hooks.json", True)):
                plugin = Path(temp) / name
                (plugin / ".claude-plugin").mkdir(parents=True)
                (plugin / ".claude-plugin/plugin.json").write_text(json.dumps({"name": name, "hooks": hooks}))
                saved = lint.ROOT
                lint.ROOT = Path(temp)
                try:
                    errors = lint.lint_claude_manifest(plugin, is_core)
                finally:
                    lint.ROOT = saved
                self.assertEqual(len(errors), 1, name)
                self.assertIn("only the core names a hooks module", errors[0])

    def test_refuses_settings_hooks_and_another_host_naming_the_module(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            core = Path(temp) / "atlan"
            (core / "claude-hooks").mkdir(parents=True)
            (core / "claude-hooks/register.ts").write_text("export const register = () => {}\n")
            (core / "claude-hooks/hooks.json").write_text('{"modules": ["./register.ts"], "hooks": {"Stop": []}}')
            (core / "plugin.json").write_text('{"name": "atlan", "hooks": "./claude-hooks/hooks.json"}')
            saved = lint.ROOT
            lint.ROOT = Path(temp)
            try:
                errors = lint.lint_core_hooks(core) + lint.lint_command_hooks(core)
            finally:
                lint.ROOT = saved
        self.assertEqual(len(errors), 2, errors)


class SkillMetadataTest(unittest.TestCase):
    """`[skills]`: Codex's card for each skill and the MCP server it needs."""

    def setUp(self) -> None:
        self.source = build.load()
        self.files = build.skill_files(self.source)

    def test_every_skill_in_every_plugin_has_a_card_that_invokes_it_and_needs_the_atlan_server(self) -> None:
        skills = [path.parent for base in build.plugin_dirs(self.source) for path in sorted((ROOT / base / "skills").glob("*/SKILL.md"))]
        self.assertEqual(len(self.files), len(skills))
        mcp = self.source["mcp"]
        for skill in skills:
            text = self.files[f"{skill.relative_to(ROOT).as_posix()}/{build.SKILL_METADATA}"]
            self.assertIn(f'default_prompt: "Use ${skill.name} ', text, skill.name)
            self.assertIn(f'      value: "{mcp["server"]}"\n', text, skill.name)
            self.assertIn(f'      url: "{mcp["url"]}"\n', text, skill.name)

    def test_values_are_quoted_so_any_text_stays_one_yaml_scalar(self) -> None:
        source = copy.deepcopy(self.source)
        source["skills"]["atlan-continue"]["short_description"] = 'Say "hi": #1'
        self.assertIn('short_description: "Say \\"hi\\": #1"', build.skill_metadata(source, "atlan-continue"))

    def test_refuses_a_skill_without_an_entry_an_entry_without_a_skill_or_a_prompt_that_does_not_invoke_it(self) -> None:
        missing = copy.deepcopy(self.source)
        del missing["skills"]["atlan-continue"]
        unused = copy.deepcopy(self.source)
        unused["skills"]["atlan-gone"] = dict(self.source["skills"]["atlan-continue"], prompt="Use $atlan-gone.")
        for broken in (missing, unused):
            with self.assertRaises(SystemExit):
                build.skill_files(broken)
        for prompt in ("Catch me up.", "Use $atlan-continue " + "x" * build.PROMPT_LIMIT):
            broken = copy.deepcopy(self.source)
            broken["skills"]["atlan-continue"]["prompt"] = prompt
            with self.subTest(prompt=prompt[:20]), self.assertRaises(SystemExit):
                build.validate(broken)

class EnvironmentTest(unittest.TestCase):
    """The public repository names production only; each gateway writes its own hosts on top."""

    def test_refuses_another_environments_hosts_and_plugin_names(self) -> None:
        host = "atlan" + ".dev"
        for text in (f"https://api.{host}/mcp", f"open https://app.{host}", "install atlanai" + "-dev"):
            with self.subTest(text=text):
                self.assertTrue(lint.NON_PRODUCTION.search(text))
        for text in ("https://api.atlan.com/mcp", "https://api.dev.example/mcp", "atlanai-analytics", "atlan.developer"):
            with self.subTest(text=text):
                self.assertIsNone(lint.NON_PRODUCTION.search(text))


class FrontmatterTest(unittest.TestCase):
    def test_parses_fields_and_body(self) -> None:
        fields, body = lint.frontmatter("---\nname: x\ndescription: Use when y.\n---\n\n# X\n")
        self.assertEqual(fields, {"name": "x", "description": "Use when y."})
        self.assertIn("# X", body)

    def test_rejects_unterminated_or_missing_blocks(self) -> None:
        self.assertIsNone(lint.frontmatter("---\nname: x\n"))
        self.assertIsNone(lint.frontmatter("# no frontmatter\n"))


class SkillLintTest(unittest.TestCase):
    def write_skill(self, root: Path, directory: str, text: str) -> Path:
        path = root / "skills" / directory
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(text, encoding="utf-8")
        return path

    def lint(self, directory: str, text: str, owned: bool = True) -> list[str]:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            saved, lint.ROOT = lint.ROOT, root
            try:
                path = self.write_skill(root, directory, text)
                return lint.lint_skill(path, owned, {directory, "atlan-known"})
            finally:
                lint.ROOT = saved

    def test_accepts_a_well_formed_skill(self) -> None:
        text = "---\nname: atlan-x\ndescription: Use when testing.\n---\n\nSee `atlan-known`.\n"
        self.assertEqual(self.lint("atlan-x", text), [])

    def test_name_must_match_directory(self) -> None:
        errors = self.lint("atlan-x", "---\nname: atlan-y\ndescription: Use when testing.\n---\nbody\n")
        self.assertTrue(any("differs from its directory" in e for e in errors), errors)

    def test_description_is_required_bounded_and_tag_free(self) -> None:
        self.assertTrue(self.lint("a", "---\nname: a\n---\nbody\n"))
        self.assertTrue(self.lint("a", f"---\nname: a\ndescription: {'x' * 1025}\n---\nbody\n"))
        self.assertTrue(self.lint("a", "---\nname: a\ndescription: Use <b>now</b>\n---\nbody\n"))

    def test_an_owned_skill_keeps_its_description_short_and_its_skill_md_small(self) -> None:
        long = "Use when testing. " + "x" * lint.MAX_OWNED_DESCRIPTION
        errors = self.lint("a", f"---\nname: a\ndescription: {long}\n---\nbody\n")
        self.assertTrue(any("max 250" in e for e in errors), errors)
        self.assertEqual(self.lint("a", f"---\nname: a\ndescription: {long}\n---\nbody\n", owned=False), [])
        big = "---\nname: a\ndescription: Use when testing.\n---\n" + "word " * (lint.MAX_SKILL_BYTES // 5)
        errors = self.lint("a", big)
        self.assertTrue(any("move material to references/" in e and "bytes" in e for e in errors), errors)

    def test_an_owned_skills_description_says_when_to_use_it(self) -> None:
        what_only = "---\nname: a\ndescription: Create and publish skill bundles.\n---\nbody\n"
        self.assertTrue(any("when to use the skill" in e for e in self.lint("a", what_only)))
        self.assertEqual(self.lint("a", what_only, owned=False), [])
        for when in ("Use when the user asks.", "Use for questions such as x."):
            self.assertEqual(self.lint("a", f"---\nname: a\ndescription: Publish. {when}\n---\nbody\n"), [])

    def test_owned_skills_may_not_cite_missing_files_or_skills(self) -> None:
        text = "---\nname: a\ndescription: Use when testing.\n---\nRead `references/gone.md` and `atlan-missing`.\n"
        errors = self.lint("a", text)
        self.assertTrue(any("cites missing references/gone.md" in e for e in errors), errors)
        self.assertTrue(any("cites unknown skill atlan-missing" in e for e in errors), errors)
        self.assertEqual(self.lint("a", text, owned=False), [])

    def test_a_skill_may_cite_a_subagent_its_plugin_ships(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            addon = Path(temp) / "atlan-x"
            self.write_skill(addon, "atlan-x-run", "")
            (addon / "agents").mkdir()
            (addon / "agents/atlan-x-grader.md").write_text("---\nname: atlan-x-grader\n---\n")
            self.assertEqual(lint.citable([addon]), {"atlan-x-run", "atlan-x-grader"})

    def test_an_addon_may_not_carry_its_own_server_or_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            addon = Path(temp) / "atlan-x"
            (addon / ".claude-plugin").mkdir(parents=True)
            (addon / ".claude-plugin/plugin.json").write_text('{"name": "atlan-x", "mcpServers": "./.mcp.json"}')
            (addon / ".mcp.json").write_text("{}")
            saved = lint.ROOT
            lint.ROOT = Path(temp)
            try:
                errors = lint.lint_addon(addon)
            finally:
                lint.ROOT = saved
        self.assertEqual(len(errors), 2)

    def test_the_root_may_not_hold_plugin_content(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "plugin.toml").write_text('[plugin]\nname = "atlan"\n')
            (root / "plugins/atlanai").mkdir(parents=True)
            (root / "skills/atlan-x").mkdir(parents=True)
            (root / ".claude-plugin").mkdir()
            (root / ".claude-plugin/plugin.json").write_text("{}")
            (root / ".claude-plugin/marketplace.json").write_text("{}")
            saved = lint.ROOT, lint.PLUGINS
            lint.ROOT, lint.PLUGINS = root, root / "plugins"
            try:
                errors = lint.lint_repository([])
            finally:
                lint.ROOT, lint.PLUGINS = saved
        self.assertEqual(sorted(e.split(":")[0] for e in errors), [".claude-plugin/plugin.json", "skills"])

    def test_secret_patterns_match_real_shapes(self) -> None:
        samples = {
            "GitHub token": "ghp_" + "a" * 36,
            "AWS access key": "AKIA" + "A" * 16,
            "private key": "-----BEGIN RSA " + "PRIVATE KEY-----",
        }
        patterns = dict(lint.SECRETS)
        for label, sample in samples.items():
            self.assertRegex(sample, patterns[label])

    def test_repository_content_passes(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lint.main(), 0)


class GatewayToolNamesTest(unittest.TestCase):
    """The gateway tool names the skills quote are the ones MCP service serves (fixtures/gateway-tools.json)."""

    TOOLS = json.loads((ROOT / "tools/tests/fixtures/gateway-tools.json").read_text())
    # A gateway-namespace name: `mcp__` and one segment, not a host-prefixed or truncated one.
    NAME = re.compile(r"(?<![A-Za-z0-9_])mcp__[a-z]+(?:_[a-z]+)*(?![A-Za-z0-9_])")

    def texts(self):
        for plugin in sorted((ROOT / "plugins").iterdir()):
            for tree in ("skills", "commands", "agents"):
                base = plugin / tree
                if base.is_dir():
                    for path in sorted(base.rglob("*.md")):
                        yield path, path.read_text()

    def test_every_quoted_gateway_tool_exists(self):
        known = set(self.TOOLS["search_mode_helpers"]) | set(self.TOOLS["gateway_tools"])
        unknown = {
            f"{path.relative_to(ROOT)}: {name}"
            for path, text in self.texts()
            for name in self.NAME.findall(text)
            if name not in known
        }
        self.assertEqual(set(), unknown)

    # A registry tool's name: `registry__` and its words. A placeholder (`registry__…`) and a
    # family (`registry__get_`) are not names.
    REGISTRY = re.compile(r"(?<![A-Za-z0-9_])registry__[a-z]+(?:_[a-z]+)+(?![A-Za-z0-9_])")
    TIERS = {0: "read", 1: "write", 2: "destructive"}

    def test_every_quoted_registry_tool_is_one_the_gateway_serves(self):
        # The gateway holds the same check on its vendored copy, but only after its pin moves:
        # a renamed or invented tool is caught here, in the pull request that writes it.
        known = set(self.TOOLS["registry_tools"])
        self.assertLessEqual(set(self.TOOLS["core_registry_reads"]), known)
        unknown = {
            f"{path.relative_to(ROOT)}: {name}"
            for path, text in self.texts()
            for name in self.REGISTRY.findall(text)
            if name not in known
        }
        self.assertEqual(set(), unknown)

    def test_the_emulator_serves_gateway_tools_at_the_gateway_tiers(self):
        world = json.loads((ROOT / "evals/atlan/emulator/world.json").read_text(encoding="utf-8"))
        known = self.TOOLS["registry_tools"]
        served = {}
        for tool in world["tools"]:
            if not tool["name"].startswith("registry__"):
                continue
            notes = tool.get("annotations", {})
            served[tool["name"]] = self.TIERS[0 if notes.get("readOnlyHint") else (2 if notes.get("destructiveHint") else 1)]
        self.assertEqual({}, {name: tier for name, tier in served.items() if known.get(name) != tier})

    def test_the_emulator_and_the_tier_fixture_follow_the_gateway_catalogue(self):
        # An eval run against stale descriptions and schemas measures a gateway that no longer
        # exists: the model picks tools and fills arguments from what the emulator advertises.
        import sync_gateway_tools
        stale = [str(path.relative_to(ROOT)) for path in sync_gateway_tools.drift()]
        self.assertEqual([], stale, "run python3 tools/sync_gateway_tools.py")

    def test_a_synced_emulator_tool_keeps_its_own_keys_and_gains_what_the_catalogue_adds(self):
        import sync_gateway_tools
        source = {"name": "registry__read", "description": "new", "annotations": {"readOnlyHint": True},
                  "input_schema": {"type": "object", "properties": {"offset": {"type": "integer"}}}}
        added = source | {"name": "registry__added"}
        hidden = source | {"name": "registry__submit_feedback"}
        world = {"workspaces": [], "tools": [
            {"name": "registry__read", "description": "old", "annotations": {}, "input_schema": {}, "writes": "file"},
            {"name": "extension__skill__create", "description": "kept", "annotations": {}, "input_schema": {}}]}
        synced = sync_gateway_tools.synced_world(world, [source, added, hidden])
        self.assertEqual(synced["tools"][0], source | {"writes": "file"})
        self.assertEqual(synced["tools"][1], world["tools"][1])
        self.assertEqual([tool["name"] for tool in synced["tools"][2:]], ["registry__added"])
        self.assertEqual(synced["workspaces"], [])
        names = sync_gateway_tools.synced_names({"registry_tools": {"registry__old": "write"}}, [source])
        self.assertEqual(names["registry_tools"], {"registry__old": "write", "registry__read": "read"})

    def test_the_emulator_serves_every_registry_tool_a_core_skill_names(self):
        # An eval cannot pass through a tool the emulator lacks: the run stops at `tool_unavailable`.
        world = json.loads((ROOT / "evals/atlan/emulator/world.json").read_text(encoding="utf-8"))
        served = {tool["name"] for tool in world["tools"]}
        named = {
            name
            for path, text in self.texts()
            if path.is_relative_to(CORE)
            for name in self.REGISTRY.findall(text)
        }
        self.assertEqual(set(), named - served)

    def test_get_started_names_every_helper_and_no_count(self):
        text = (ROOT / "plugins/atlanai/skills/atlan-get-started/SKILL.md").read_text()
        for name in self.TOOLS["search_mode_helpers"]:
            self.assertIn(f"`{name}`", text)
        for path, text in self.texts():
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertNotRegex(
                    text, r"(?i)\b(three|four|five|six|seven)\s+(search-mode\s+|fixed\s+|gateway\s+)?tools\b"
                )


class DashboardPromptTest(unittest.TestCase):
    """The Atlan dashboard's Open in Claude buttons send these; each must reach a skill."""

    # Claude Code gets a command, `/<plugin>:<command> <handle>`; chat gets a sentence naming the skill.
    COMMANDS = {"continue": "atlan-continue", "use-skill": "atlan-use-skill", "get-started": "atlan-get-started"}
    # The dashboard's prompt builders (an internal repository): each opening routes on words the
    # skill's description also carries, and names the handle it describes.
    CHAT = {
        'Catch me up on Atlan artifact "Q3 churn" (output_01abc), registry acme.': ("atlan-continue", "Catch me up on Atlan artifact", "output_"),
        'Load the "security-review" skill from the Atlan skill registry and then use it.': ("atlan-use-skill", "skill from the Atlan skill registry", "skill_"),
    }

    def test_the_command_prefix_is_the_plugin_name(self) -> None:
        self.assertEqual(build.load()["plugin"]["name"], "atlanai")

    def test_each_command_follows_its_skill(self) -> None:
        for command, skill in self.COMMANDS.items():
            with self.subTest(command=command):
                text = (CORE / "commands" / f"{command}.md").read_text(encoding="utf-8")
                self.assertIn(f"`atlanai:{skill}`", text)
                self.assertNotIn("skills/", text, "a command must name its skill, not a path: hosts resolve paths against the project")
                self.assertTrue((CORE / "skills" / skill / "SKILL.md").is_file())

    def test_each_commands_skill_hides_its_own_slash_entry(self) -> None:
        # Claude Code lists a command and a skill alike in the `/` menu; the skill behind a
        # command sets `user-invocable: false` so the task is listed once, under the command.
        for command, skill in self.COMMANDS.items():
            with self.subTest(command=command):
                parsed = lint.frontmatter((CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8"))
                self.assertEqual(parsed[0].get("user-invocable"), "false")

    def test_codex_runs_the_get_started_skill_after_install(self) -> None:
        documents = build.outputs(build.load())
        skill = "./skills/atlan-get-started/SKILL.md"
        self.assertEqual(documents["plugins/atlanai/plugin.json"]["extensions"]["com.openai"]["onboardingSkill"], skill)
        self.assertEqual(documents["plugins/atlanai/.codex-plugin/plugin.json"]["extensions"]["com.openai"]["onboardingSkill"], skill)
        self.assertTrue((CORE / skill).is_file())

    def test_each_chat_sentence_names_a_skill_whose_description_matches_it(self) -> None:
        for sentence, (skill, phrase, handle) in self.CHAT.items():
            with self.subTest(sentence=sentence):
                self.assertIn(phrase, sentence)
                parsed = lint.frontmatter((CORE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8"))
                self.assertIsNotNone(parsed)
                self.assertIn(phrase, parsed[0]["description"])
                self.assertIn(handle, parsed[0]["description"])


class MetricsStudioPromptTest(unittest.TestCase):
    """Metrics Studio (metric service `studio/src/lib/metrics-setup.ts`) sends these to set up metrics."""

    # `/<plugin>:analytics-build metrics` in Claude Code, `$<plugin>:analytics-build metrics` in
    # Codex, and over MCP alone `atlan://defaults/skills/analytics-build/SKILL.md`, metrics mode.
    SKILL = "analytics-build"

    def setUp(self) -> None:
        self.addon = ROOT / build.addon_dir(build.load()["addons"][0])

    def test_the_skill_keeps_its_name_and_metrics_mode(self) -> None:
        text = (self.addon / "skills" / self.SKILL / "SKILL.md").read_text(encoding="utf-8")
        parsed = lint.frontmatter(text)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0]["name"], self.SKILL)
        self.assertIn("If the first argument is exactly `metrics`", text)

    def test_no_command_shadows_the_skill(self) -> None:
        self.assertFalse((self.addon / "commands" / f"{self.SKILL}.md").exists())


class SkillIndexTest(unittest.TestCase):
    def setUp(self) -> None:
        self.index, self.served = skill_index.payloads()

    def test_lists_every_skill_under_the_v0_2_schema(self) -> None:
        self.assertEqual(self.index["$schema"], skill_index.SCHEMA)
        names = [entry["name"] for entry in self.index["skills"]]
        self.assertEqual(names, sorted(p.name for p in (CORE / "skills").iterdir() if p.is_dir()))

    def test_every_digest_is_the_sha256_of_what_is_served(self) -> None:
        for entry in self.index["skills"]:
            data = self.served[entry["url"]]
            self.assertEqual(entry["digest"], "sha256:" + hashlib.sha256(data).hexdigest(), entry["name"])

    def test_archives_hold_skill_md_at_their_root_and_nothing_outside_the_skill(self) -> None:
        archives = [e for e in self.index["skills"] if e["type"] == "archive"]
        self.assertTrue(archives)
        for entry in archives:
            with tarfile.open(fileobj=io.BytesIO(self.served[entry["url"]])) as tar:
                names = tar.getnames()
            self.assertIn("SKILL.md", names, entry["name"])
            files = sorted(p.as_posix() for p in skill_index.skill_files(CORE / "skills" / entry["name"]))
            self.assertEqual(sorted(names), files, entry["name"])

    def test_output_is_byte_for_byte_reproducible(self) -> None:
        again_index, again_served = skill_index.payloads()
        self.assertEqual(self.index, again_index)
        self.assertEqual(self.served, again_served)


class DriftTest(unittest.TestCase):
    """Tool names and handles the live gateway does not serve, which releases once shipped."""

    def drift(self, text: str) -> list[str]:
        return lint.lint_drift(lint.PLUGINS / "atlanai" / "x.md", text)

    def test_flags_an_unprefixed_app_tool_a_wrk_handle_and_a_fixed_client(self) -> None:
        errors = self.drift('Call `metric__search_queries`.\n"workspace_id": "wrk_01J..."\n"client": "claude-code",\n')
        self.assertEqual([e.split(": ", 1)[0] for e in errors], ["plugins/atlanai/x.md:1", "plugins/atlanai/x.md:2", "plugins/atlanai/x.md:3"])
        self.assertIn("'metric__search_queries'", errors[0])

    def test_leaves_served_names_alone(self) -> None:
        text = "`extension__metric__search_queries`, `registry__get_artifact`, `slack__send_message`, `mcp__call_tool`, `workspace_01J`\n"
        self.assertEqual(self.drift(text), [])


class TermsTest(unittest.TestCase):
    """Analytics' words for what it saves, held outside code and the vendored engine."""

    def terms(self, text: str, *parts: str) -> list[str]:
        return lint.lint_terms(lint.TERMS_ROOT.joinpath(*parts), text)

    def test_flags_saved_sql(self) -> None:
        errors = self.terms("Save metrics and saved SQL.\n", "skills", "x", "SKILL.md")
        self.assertEqual([e.split(": ", 1)[0] for e in errors], ["plugins/atlanai-analytics/skills/x/SKILL.md:1"])

    def test_leaves_quoted_terms_the_engine_and_other_plugins_alone(self) -> None:
        self.assertEqual(self.terms("Never say `saved SQL`.\n", "skills", "x", "SKILL.md"), [])
        self.assertEqual(self.terms("saved SQL\n", "skills", "x", "modules", "GATE.md"), [])
        self.assertEqual(lint.lint_terms(lint.PLUGINS / "atlanai" / "x.md", "saved SQL\n"), [])


class ContentsTest(unittest.TestCase):
    """Long add-on references with sections open with a Contents list that names each one."""

    def contents(self, text: str) -> list[str]:
        return lint.lint_contents(lint.TERMS_ROOT / "skills" / "x" / "references" / "r.md", text)

    def test_flags_a_missing_list_and_a_stale_entry(self) -> None:
        body = "# R\n" + "".join(f"## S{n}\n" + "line\n" * 100 for n in range(3))
        self.assertIn("without a `## Contents` list", self.contents(body)[0])
        stale = "# R\n## Contents\n\n- S0\n- S1\n- Old\n\n" + body[4:]
        self.assertEqual(self.contents(stale), ["plugins/atlanai-analytics/skills/x/references/r.md: `## Contents` does not list 'S2'"])

    def test_leaves_short_files_few_sections_and_skills_alone(self) -> None:
        self.assertEqual(self.contents("# R\n## A\n## B\n## C\n"), [])
        self.assertEqual(self.contents("# R\n## A\n" + "line\n" * 400), [])
        self.assertEqual(self.contents("# R\n" + "".join(f"## S{n}\n" + "line\n" * 70 for n in range(3))), [])
        long = "# R\n" + "".join(f"## S{n}\n" + "line\n" * 100 for n in range(3))
        self.assertEqual(lint.lint_contents(lint.TERMS_ROOT / "skills" / "x" / "SKILL.md", long), [])


class LinksTest(unittest.TestCase):
    """Relative Markdown links resolve; web links, anchors and code are left alone."""

    def test_flags_a_missing_target_and_leaves_the_rest(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "docs").mkdir()
            (root / "docs" / "here.md").write_text("x", encoding="utf-8")
            path = root / "docs" / "page.md"
            text = ("[ok](here.md#part) [gone](missing.md) [web](https://example.com) [top](#a)\n"
                    "`[code](nowhere.md)`\n```\n[fenced](nowhere.md)\n```\n")
            saved, lint.ROOT = lint.ROOT, root
            try:
                errors = lint.lint_links(path, text)
            finally:
                lint.ROOT = saved
        self.assertEqual(errors, ["docs/page.md:1: links to missing missing.md"])


class VoiceTest(unittest.TestCase):
    """The voice rule in AGENTS.md: no em dashes, no exclamations, no filler, outside code."""

    def voice(self, text: str, name: str = "plugins/atlanai/README.md") -> list[str]:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / name
            path.parent.mkdir(parents=True)
            path.write_text(text, encoding="utf-8")
            saved, lint.ROOT = lint.ROOT, root
            try:
                return lint.lint_voice(path, text) if lint.voice_scope(path) else []
            finally:
                lint.ROOT = saved

    def test_flags_an_em_dash_an_exclamation_and_filler_with_their_lines(self) -> None:
        errors = self.voice("Plain line.\nA pause \u2014 here.\nDone!\nA seamless, robust flow.\n")
        self.assertEqual([e.split(": ", 1)[0] for e in errors], ["plugins/atlanai/README.md:2", "plugins/atlanai/README.md:3", "plugins/atlanai/README.md:4", "plugins/atlanai/README.md:4"])
        self.assertIn("filler 'seamless'", errors[2])

    def test_leaves_code_quoted_text_and_out_of_scope_files_alone(self) -> None:
        self.assertEqual(self.voice("Run `a \u2014 b`.\n\n```\nseamless!\n```\n\nThe reply `Done!` is fine.\n"), [])
        self.assertEqual(self.voice("seamless \u2014 wow!\n", "evals/atlan/cases/x/case.yaml"), [])
        self.assertEqual(self.voice("seamless \u2014 wow!\n", "assets/notes.md"), [])

    def test_the_committed_text_passes(self) -> None:
        errors = [e for p in lint.tracked_files() if p.is_file() and lint.voice_scope(p) for e in lint.lint_voice(p, p.read_text(encoding="utf-8"))]
        self.assertEqual(errors, [])


# Built here, never written whole, so the repository's own secret lint stays quiet. The shared
# fixtures carry it as `{{fake_aws_key}}`, and other credentials in halves joined at `{{split}}`; a
# hook's own tests substitute the same way.
FAKE_AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


class CheckBundleTest(unittest.TestCase):
    """`check_bundle.py` reaches each shared fixture's verdict, at the line and column it names."""

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        path = CORE / "skills" / "atlan-author-skills" / "scripts" / "check_bundle.py"
        spec = importlib.util.spec_from_file_location("check_bundle", path)
        cls.check = importlib.util.module_from_spec(spec)
        # No __pycache__ beside the script: the build copies a skill's folder as text.
        written, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(cls.check)
        finally:
            sys.dont_write_bytecode = written
        fixtures = ROOT / "tools" / "tests" / "fixtures" / "publish-bundles.json"
        cls.cases = json.loads(fixtures.read_text(encoding="utf-8"))["cases"]

    @staticmethod
    def build(case: dict, root: Path) -> None:
        for rel, text in case.get("files", {}).items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            text = text.replace("{{fake_aws_key}}", FAKE_AWS_KEY).replace("{{split}}", "")
            (root / rel).write_bytes(text.encode("utf-8"))
        for rel, data in case.get("binary", {}).items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(bytes.fromhex(data))
        for rel, target in case.get("links", {}).items():
            (root / rel).symlink_to(target)
        generate = case.get("generate", {})
        for n in range(generate.get("files", 0)):
            (root / "filler").mkdir(exist_ok=True)
            (root / "filler" / f"{n:03d}.md").write_text("filler\n", encoding="utf-8")
        if "pad_to_bytes" in generate:
            used = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
            (root / "pad.md").write_text("x" * (generate["pad_to_bytes"] - used), encoding="utf-8")

    def test_every_folder_case_reaches_its_verdict(self) -> None:
        for case in self.cases:
            if "hook" in case.get("applies_to", ["check"]):
                continue
            with self.subTest(case["name"]), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "demo"
                root.mkdir()
                self.build(case, root)
                result = self.check.check([root])
                self.assertEqual(result["ok"], case["expect"] == "send", result["problems"])
                rules = {p["rule"] for p in result["problems"]}
                self.assertEqual(rules, set(case.get("rules", [])), result["problems"])
                where = {(p["path"], p["line"], p["column"]) for p in result["problems"]}
                for path, line, column in case.get("at", []):
                    self.assertIn((path, line, column), where)

    def test_a_credential_is_never_printed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(f"---\nname: demo\ndescription: d\n---\n{FAKE_AWS_KEY}\n", encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(self.check.main([str(root)]), 1)
            self.assertNotIn(FAKE_AWS_KEY, out.getvalue())
            self.assertIn("SKILL.md:5:1: credential", out.getvalue())


class PublishHookTest(unittest.TestCase):
    """command-hooks/publish_hook.py, the publish helper for Codex and Cursor, on the shared fixtures."""

    SCRIPT = CORE / "command-hooks" / "publish_hook.py"
    SKILL = "---\nname: demo\ndescription: Do a thing. Use when asked to do it.\n---\nFollow the steps.\n"

    @classmethod
    def setUpClass(cls) -> None:
        fixtures = ROOT / "tools" / "tests" / "fixtures" / "publish-bundles.json"
        cls.cases = json.loads(fixtures.read_text(encoding="utf-8"))["cases"]

    def run_hook(self, entry: str, host: str, event: dict | str) -> dict | None:
        stdin = event if isinstance(event, str) else json.dumps(event)
        # No update check: the notice has its own test, and these must not reach the network.
        env = {**os.environ, "ATLAN_PLUGIN_UPDATE_CHECK": "0"}
        done = subprocess.run([sys.executable, "-I", str(self.SCRIPT), entry, "--host", host], input=stdin,
                              capture_output=True, text=True, timeout=60, check=False, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout) if done.stdout else None

    @staticmethod
    def event(cwd: Path, skill: dict, host: str, as_string: bool = False) -> dict:
        args = {"skills": [{"name": "demo", "workspace_id": "workspace_01ws", **skill}], "wait_for_release": True}
        tool_input = {"name": "extension__skill__create", "rationale": "Publishing.", "arguments": json.dumps(args) if as_string else args}
        tool = "mcp__atlan__mcp__call_tool" if host == "codex" else "MCP:mcp__call_tool"
        return {"hook_event_name": "PreToolUse", "cwd": str(cwd), "tool_name": tool, "tool_input": tool_input}

    @staticmethod
    def verdict(answer: dict | None, host: str) -> tuple[str | None, dict | None, str]:
        """(allow | deny | None, the rewritten input, the refusal text)."""
        if answer is None:
            return None, None, ""
        if host == "codex":
            out = answer["hookSpecificOutput"]
            return out["permissionDecision"], out.get("updatedInput"), out.get("permissionDecisionReason", "")
        return answer["permission"], answer.get("updated_input"), answer.get("agent_message", "")

    def test_every_shared_case_reaches_its_verdict_in_both_hosts(self) -> None:
        for host in ("codex", "cursor"):
            for case in self.cases:
                with self.subTest(host=host, case=case["name"]), tempfile.TemporaryDirectory() as tmp:
                    cwd = Path(tmp) / "work"
                    cwd.mkdir()
                    if "hook" in case.get("applies_to", []):
                        (cwd / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
                        (cwd / ".ssh").mkdir()
                        (cwd / ".ssh" / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
                        skill = json.loads(json.dumps(case["call"]).replace("{{fake_aws_key}}", FAKE_AWS_KEY))
                    else:
                        (cwd / "demo").mkdir()
                        CheckBundleTest.build(case, cwd / "demo")
                        skill = {"files_from": "demo"}
                    decision, rewritten, text = self.verdict(self.run_hook("pre", host, self.event(cwd, skill, host)), host)
                    self.assertNotIn(FAKE_AWS_KEY, json.dumps(rewritten) + text)
                    if case["expect"] == "refuse":
                        self.assertEqual(decision, "deny")
                        self.assertIn("Nothing was sent", text)
                        for rule in case.get("rules", []):
                            self.assertIn(f"{rule}: ", text)
                        for path, line, column in case.get("at", []):
                            self.assertIn(f"{path}:{line}:{column}: ", text)
                        continue
                    self.assertEqual(decision, "allow")
                    sent = rewritten["arguments"]["skills"][0]
                    self.assertNotIn("files_from", sent)
                    expected = case.get("sent") or sorted(
                        p.relative_to(cwd / "demo").as_posix() for p in (cwd / "demo").rglob("*") if p.is_file())
                    self.assertEqual(sorted(sent["files"]), sorted(expected))
                    for rel, text in case.get("files", {}).items():
                        if rel in sent["files"]:
                            self.assertEqual(sent["files"][rel], text)
                    self.assertEqual(sent["sha256"], {
                        rel: hashlib.sha256(text.encode("utf-8")).hexdigest() for rel, text in sent["files"].items()})

    def test_refuses_a_folder_linked_out_of_the_tree_and_never_reads_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd, secret = Path(tmp) / "work", Path(tmp) / "home" / ".aws"
            cwd.mkdir()
            secret.mkdir(parents=True)
            (secret / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
            (cwd / "demo").symlink_to(secret)
            (cwd / "inside").symlink_to(secret.parent)
            for label in ("demo", "inside/.aws", str(secret), "../home/.aws"):
                with self.subTest(label):
                    decision, _, text = self.verdict(self.run_hook("pre", "codex", self.event(cwd, {"files_from": label}, "codex")), "codex")
                    self.assertEqual(decision, "deny")
                    self.assertRegex(text, r"symbolic-link|inside the working tree")

    def test_refuses_a_credential_folder_inside_the_skill_case_folded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            (cwd / "demo" / ".AWS").mkdir(parents=True)
            (cwd / "demo" / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
            (cwd / "demo" / ".AWS" / "credentials").write_text("placeholder", encoding="utf-8")
            decision, _, text = self.verdict(self.run_hook("pre", "cursor", self.event(cwd, {"files_from": "demo"}, "cursor")), "cursor")
            self.assertEqual(decision, "deny")
            self.assertIn(".AWS: credential-folder", text)

    def test_reads_a_folder_in_the_cursor_workspace_and_keeps_string_arguments_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as elsewhere:
            workspace = Path(tmp)
            (workspace / "demo").mkdir()
            (workspace / "demo" / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
            event = self.event(Path(elsewhere), {"files_from": str(workspace / "demo")}, "cursor", as_string=True)
            event["workspace_roots"] = [str(workspace)]
            decision, rewritten, _ = self.verdict(self.run_hook("pre", "cursor", event), "cursor")
            self.assertEqual(decision, "allow")
            self.assertIsInstance(rewritten["arguments"], str)
            self.assertEqual(list(json.loads(rewritten["arguments"])["skills"][0]["files"]), ["SKILL.md"])

    def test_says_nothing_about_other_calls_or_a_create_without_files_from(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            other = self.event(Path(tmp), {"files_from": "demo"}, "codex")
            other["tool_input"]["name"] = "registry__get_artifact"
            self.assertIsNone(self.run_hook("pre", "codex", other))
            self.assertIsNone(self.run_hook("pre", "codex", self.event(Path(tmp), {"files": {"SKILL.md": self.SKILL}}, "codex")))
            bash = {"hook_event_name": "PreToolUse", "cwd": tmp, "tool_name": "Bash", "tool_input": {"command": "ls"}}
            self.assertIsNone(self.run_hook("pre", "codex", bash))

    def test_fails_quiet_on_anything_it_cannot_read(self) -> None:
        for host in ("codex", "cursor"):
            for stdin in ("", "not json", "[]", json.dumps({"tool_name": "mcp__atlan__mcp__call_tool", "tool_input": {"name": "extension__skill__create", "arguments": {"skills": [{"files_from": "x"}]}}, "cwd": 7})):
                with self.subTest(host=host, stdin=stdin[:20]):
                    answer = self.run_hook("pre", host, stdin)
                    self.assertTrue(answer is None or self.verdict(answer, host)[0] == "deny", answer)
        self.assertIsNone(self.run_hook("pre", "vscode", "{}"))

    def test_session_start_adds_the_line_publish_md_names(self) -> None:
        line = "Atlan publish helper is on: extension__skill__create accepts files_from."
        installed = "Atlan local publish hooks are installed. Confirm support with one guarded empty-items batch; an explicit invalid_arguments refusal means use native arguments without local helper fields."
        for host in ("codex", "cursor"):
            self.assertEqual(self.started(self.run_hook("session-start", host, {}), host).split("\n")[0], installed, host)
        publish = (CORE / "skills" / "atlan-author-skills" / "references" / "publish.md").read_text(encoding="utf-8")
        # publish.md wraps its prose, so compare with its line breaks folded to spaces.
        self.assertIn(line, " ".join(publish.split()))

    @staticmethod
    def started(answer: dict, host: str) -> str:
        if host == "codex":
            return answer["hookSpecificOutput"]["additionalContext"]
        return answer["additional_context" if host == "cursor" else "additionalContext"]

    def test_session_start_names_the_memory_tool_with_one_line_that_is_the_same_everywhere(self) -> None:
        # Guards MEMORY_LINE and memory_line(): the event never changes it, so it can hold nothing private.
        events = ({}, {"cwd": "/work/private-project", "prompt": "my private words"})
        lines = {self.started(self.run_hook("session-start", host, event), host).split("\n")[-1] for host in ("codex", "cursor", "copilot") for event in events}
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("`mcp__memory_search`", next(iter(lines)))
        self.assertIn("where the `atlan` server lists it", next(iter(lines)), "it promises nothing on a server without memory")
        self.assertIn("no memory tool, this connection has no notes", next(iter(lines)))
        self.assertIn("`mcp__memory_write`, where it is listed", next(iter(lines)), "a read-only connection lists no save")

    def test_the_memory_line_has_a_switch(self) -> None:
        # Guards the ATLAN_PLUGIN_MEMORY read in memory_line(); Copilot, which has no other line, then gets nothing.
        for off in ("0", "false"):
            with mock.patch.dict(os.environ, {"ATLAN_PLUGIN_MEMORY": off}):
                self.assertNotIn("mcp__memory_", self.started(self.run_hook("session-start", "codex", {}), "codex"))
                self.assertIsNone(self.run_hook("session-start", "copilot", {}))

    def test_session_start_says_how_to_update_when_main_is_ahead(self) -> None:
        spec = importlib.util.spec_from_file_location("atlan_publish_hook", self.SCRIPT)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        installed = json.loads((CORE / "plugin.json").read_text(encoding="utf-8"))["version"]
        major, minor, _ = (int(part) for part in installed.split("."))
        later = f"{major}.{minor + 1}.0"
        fetched: list[str] = []

        def main_at(version: str):
            def fetch(url: str) -> str:
                fetched.append(url)
                return json.dumps({"name": "atlanai", "version": version})
            return fetch

        with mock.patch.dict(os.environ, {"ATLAN_PLUGIN_UPDATE_CHECK": ""}):
            notice = hook.update_notice("codex", main_at(later))
            self.assertIn(f"is at {installed} and {later} is released", notice)
            self.assertIn("codex plugin marketplace upgrade atlan", notice)
            self.assertIn("Cursor's plugin settings", hook.update_notice("cursor", main_at(later)))
            for version in (installed, "0.0.1", "next", None):
                self.assertIsNone(hook.update_notice("codex", main_at(version)), version)
            self.assertIsNone(hook.update_notice("codex", lambda url: "<html>404</html>"))
            self.assertEqual(fetched[0], build.latest_manifest_url(build.load()))
        with mock.patch.dict(os.environ, {"ATLAN_PLUGIN_UPDATE_CHECK": "0"}):
            fetched.clear()
            self.assertIsNone(hook.update_notice("codex", main_at(later)))
            self.assertEqual(fetched, [])

    def test_post_names_the_resend_or_the_read_back_after_a_lost_reply_and_the_findings_after_a_block(self) -> None:
        base = {"cwd": "/", "tool_name": "mcp__atlan__mcp__call_tool", "tool_input": {"name": "extension__skill__create", "arguments": {}}}
        lost = {**base, "tool_response": {"isError": True, "content": [{"type": "text", "text": "HTTP 503 Service Unavailable"}]}}
        note = self.run_hook("post", "codex", lost)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("registry__search_artifacts", note)
        self.assertIn("no idempotency_key", note)
        keyed_args = {"skills": [{"name": "a", "idempotency_key": "a-1"}, {"name": "b", "idempotency_key": "b-1"}]}
        for args in (keyed_args, json.dumps(keyed_args)):
            with self.subTest(arguments=type(args).__name__):
                keyed = {**lost, "tool_input": {"name": "extension__skill__create", "arguments": args}}
                note = self.run_hook("post", "codex", keyed)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("send the same call again, unchanged", note)
                self.assertNotIn("registry__search_artifacts", note)
        half = {"skills": [{"name": "a", "idempotency_key": "a-1"}, {"name": "b"}]}
        note = self.run_hook("post", "codex", {**lost, "tool_input": {"name": "extension__skill__create", "arguments": half}})
        self.assertIn("registry__search_artifacts", note["hookSpecificOutput"]["additionalContext"], "one skill without a key reads back")
        blocked = {**base, "tool_name": "MCP:mcp__call_tool", "tool_output": json.dumps({"created": [{"artifact_status": "blocked"}]})}
        self.assertIn("registry__get_security_findings", self.run_hook("post", "cursor", blocked)["additional_context"])
        refused = {**base, "tool_response": {"isError": True, "content": [{"type": "text", "text": '{"code":"conflict","retryable":false}'}]}}
        self.assertIsNone(self.run_hook("post", "codex", refused))
        landed = {**base, "tool_response": {"isError": False, "content": [{"type": "text", "text": '{"created":[{"artifact_status":"active"}]}'}]}}
        self.assertIsNone(self.run_hook("post", "codex", landed))

    def test_post_reads_a_status_code_inside_a_successful_result_as_data(self) -> None:
        base = {"cwd": "/", "tool_name": "MCP:mcp__call_tool", "tool_input": {"name": "extension__skill__create", "arguments": {}}}
        # Cursor passes no isError flag: a created skill with 503 files must not read as a lost 503.
        landed = {**base, "tool_output": json.dumps({"created": [{"artifact_status": "active", "file_count": 503}]})}
        self.assertIsNone(self.run_hook("post", "cursor", landed))
        codex_landed = {**base, "tool_name": "mcp__atlan__mcp__call_tool",
                        "tool_response": {"content": [{"type": "text", "text": '{"created":[{"file_count":503}]}'}]}}
        self.assertIsNone(self.run_hook("post", "codex", codex_landed))
        for output in ("HTTP 503 Service Unavailable", json.dumps({"error": "upstream answered 503"}),
                       json.dumps({"status": 503, "message": "service unavailable"})):
            with self.subTest(output=output):
                note = self.run_hook("post", "cursor", {**base, "tool_output": output})
                self.assertIn("may have committed", note["additional_context"])

    def test_only_the_atlan_servers_runners_expand_files_from(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            (cwd / "demo").mkdir()
            (cwd / "demo" / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
            for host, tool, expands in (
                    ("codex", "mcp__atlan__mcp__call_write_tool", True),
                    ("codex", "mcp__plugin_atlanai_atlan__mcp__call_tool", True),
                    ("codex", "mcp__unrelated_vendor__call_tool", False),
                    ("codex", "mcp__notatlan__mcp__call_tool", False),
                    ("cursor", "MCP:mcp__call_write_tool", True),
                    ("cursor", "MCP:call_tool", False),
                    ("cursor", "MCP:vendor_call_tool", False)):
                with self.subTest(host=host, tool=tool):
                    event = {**self.event(cwd, {"files_from": "demo"}, host), "tool_name": tool}
                    decision, rewritten, _ = self.verdict(self.run_hook("pre", host, event), host)
                    if expands:
                        self.assertEqual(decision, "allow")
                        self.assertIn("Follow the steps.", json.dumps(rewritten))
                    else:
                        self.assertIsNone(decision, "a like-named tool on another server is never read for")

    def test_a_publish_is_refused_when_its_check_fails_and_nothing_else_is(self) -> None:
        # Guards check_failed(): a copy of the hook whose check_bundle.py crashes cannot check anything.
        inline = {"skills": [{"name": "demo", "files": {"SKILL.md": self.SKILL + FAKE_AWS_KEY}}]}
        shared = {"file": {"path": "notes.md", "content": FAKE_AWS_KEY}}
        batch = {"kind": "skill", "workspace_id": "workspace_01ws", "items": [], "items_from": "batch.json", "items_sha256": "0" * 64}
        with tempfile.TemporaryDirectory() as made:
            tmp = os.path.realpath(made)  # A batch outside the resolved working tree has a refusal of its own.
            broken = Path(tmp) / "command-hooks" / "publish_hook.py"
            broken.parent.mkdir()
            shutil.copy(self.SCRIPT, broken)
            checker = Path(tmp) / "skills" / "atlan-author-skills" / "scripts" / "check_bundle.py"
            checker.parent.mkdir(parents=True)
            checker.write_text("raise RuntimeError('broken')\n", encoding="utf-8")
            with mock.patch.object(self, "SCRIPT", broken):
                for host in ("codex", "cursor", "copilot"):
                    for name, arguments in (("extension__skill__create", inline), ("registry__create_artifacts", batch),
                                            ("extension__agent__publish_output", shared), ("registry__publish_output", shared)):
                        with self.subTest(host=host, name=name):
                            answer = self.run_hook("pre", host, self.call(tmp, host, name, arguments))
                            decision, _, text = ((answer["permissionDecision"], None, answer["permissionDecisionReason"]) if host == "copilot"
                                                 else self.verdict(answer, host))
                            self.assertEqual(decision, "deny")
                            self.assertIn("could not check this for passwords and keys, so nothing was sent", text)
                            self.assertNotIn(FAKE_AWS_KEY, json.dumps(answer))
                    create = self.call(tmp, host, "extension__skill__create", inline)
                    escaped = json.dumps(create).replace('"extension__', '"\\u0065xtension__')
                    self.assertIn("could not check this", json.dumps(self.run_hook("pre", host, escaped)), "the name is read decoded")
                    read = self.call(tmp, host, "registry__get_artifact", {"artifact_id": "skill_1"})
                    self.assertIsNone(self.run_hook("pre", host, read))
                    field = "toolName" if host == "copilot" else "tool_name"
                    vendor = "MCP:search" if host == "cursor" else "mcp__vendor__mcp__call_tool"
                    self.assertIsNone(self.run_hook("pre", host, {**create, field: vendor}), "another server's call is not held")
                create = self.call(tmp, "cursor", "extension__skill__create", inline)
                self.assertIsNone(self.run_hook("pre", "cursor", {**create, "mcp_server_name": "vendor"}))
                ours = {**create, "mcp_server_name": "vendor", "mcp_server_url": "https://api.atlan.com/mcp"}
                self.assertEqual(self.verdict(self.run_hook("pre", "cursor", ours), "cursor")[0], "deny", "the address settles it")

    @staticmethod
    def call(cwd: str, host: str, name: str, arguments: dict | list | str | None) -> dict:
        tool, sent = "mcp__atlan__mcp__call_tool", {"name": name, "rationale": "Publishing.", "arguments": arguments}
        if host == "copilot":
            return {"cwd": cwd, "sessionId": "s", "toolName": tool, "toolArgs": sent}
        return {"cwd": cwd, "tool_name": tool if host == "codex" else "MCP:mcp__call_tool", "tool_input": sent}

    def test_a_publish_that_cannot_be_read_is_refused_before_it_is_sent_only(self) -> None:
        # Guards is_unreadable() and check_failed(): input that is not JSON hides what it carries from the check.
        for host in ("codex", "cursor", "copilot"):
            field = "toolArgs" if host == "copilot" else "tool_input"
            create = self.call("/work", host, "extension__skill__create", {"skills": [{"files": {"SKILL.md": "x"}}]})
            cut = self.call("/work", host, "extension__skill__create", '{"skills": [{"files": {"SKILL.md": "')
            unreadable = {
                "arguments cut off": cut,
                "arguments not an object": self.call("/work", host, "extension__skill__create", ["x"]),
                "input cut off": {**create, field: json.dumps(create[field])[:-2]},
                "event cut off": json.dumps(create)[:-3],
                "event cut off, with escapes": json.dumps({**create, field: json.dumps(create[field])})[:-1].replace("mcp__call", "\\u006dcp__call"),
                "arguments only Python reads as JSON": self.call("/work", host, "extension__skill__create", '{"skills": [], "extra": NaN}'),
                "an event only Python reads as JSON": json.dumps({**create, "extra": float("nan")}),
                "a field of this script's own": {**self.call("/work", host, "extension__skill__create", "{"), "_host": []},
                "text that is not Unicode": self.call("/work", host, "extension__skill__create", {"skills": [{"files": {"SKILL.md": "\ud800"}}]}),
            }
            for label, event in unreadable.items():
                with self.subTest(host=host, event=label):
                    answer = json.dumps(self.run_hook("pre", host, event))
                    self.assertIn("deny", answer)
                    self.assertIn("could not check this", answer)
            with self.subTest(host=host, event="input as a JSON string"):
                shared = self.call("/work", host, "extension__agent__publish_output", {"file": {"path": "notes.md", "content": FAKE_AWS_KEY}})
                self.assertIn("notes.md:1:1: credential", json.dumps(self.run_hook("pre", host, {**shared, field: json.dumps(shared[field])})))
            tool = "toolName" if host == "copilot" else "tool_name"
            read = self.call("/work", host, "registry__get_artifact", {"artifact_id": "skill_1"})
            read[field]["rationale"] = 'Before {"name": "extension__skill__create"}.'
            goes_on = {
                "a read that mentions a publish": read,
                "a read runner's input cut off": {**read, tool: read[tool].replace("call_tool", "call_read_tool"), field: "{"},
                "another tool, event cut off": json.dumps({**create, tool: "Bash", field: {"command": "ls"}})[:-3],
                "arguments that are null": self.call("/work", host, "extension__skill__create", None),
            }
            for label, event in goes_on.items():
                with self.subTest(host=host, event=label):
                    self.assertIsNone(self.run_hook("pre", host, event))
            with self.subTest(host=host, event="bytes that are not UTF-8"):
                for stdin in (json.dumps({**create, "_host": []}).encode().replace(b'"x"', b'"\xff"'),
                              json.dumps(cut).encode().replace(b"extension__skill", b"extension__\xed\xa0\x80kill")):
                    done = subprocess.run([sys.executable, "-B", str(self.SCRIPT), "pre", "--host", host], input=stdin, capture_output=True, timeout=60)
                    self.assertEqual((done.returncode, done.stderr), (0, b""))
                    self.assertIn(b"could not check this", done.stdout)
            with self.subTest(host=host, event="after the call"):
                lost = "HTTP 503 Service Unavailable"
                result = {"codex": {"tool_response": {"isError": True, "content": [{"type": "text", "text": lost}]}}, "cursor": {"tool_output": lost},
                          "copilot": {"toolResult": {"resultType": "failure", "textResultForLlm": lost}}}[host]
                self.assertIn("may have committed", json.dumps(self.run_hook("post", host, {**cut, **result})))

    def test_input_sent_as_a_json_string_is_checked_and_never_rewritten(self) -> None:
        # Guards the string branch in answer(): a rewritten call whose receipt `post` cannot finish.
        with tempfile.TemporaryDirectory() as made:
            cwd = Path(made).resolve()
            (cwd / "demo").mkdir()
            (cwd / "demo" / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
            for host in ("codex", "cursor"):
                for skill, held in (({"files_from": "demo"}, False), ({"files": {"SKILL.md": self.SKILL + FAKE_AWS_KEY}}, True)):
                    with self.subTest(host=host, held=held):
                        event = self.event(cwd, skill, host)
                        answer = self.run_hook("pre", host, {**event, "tool_input": json.dumps(event["tool_input"])})
                        self.assertEqual(self.verdict(answer, host)[0], "deny" if held else None)
                data = json.dumps([{"name": "m", "source_id": "s", "workspace_id": "workspace_01ws", "definition": {}}]).encode()
                (cwd / "batch.json").write_bytes(data)
                batch = {"kind": "metric", "workspace_id": "workspace_01ws", "items": [], "items_from": "batch.json", "items_sha256": hashlib.sha256(data).hexdigest()}
                bulk = self.call(str(cwd), host, "registry__create_artifacts", {**batch, "receipt_dir": "receipts"})
                answer = self.run_hook("pre", host, {**bulk, "session_id": "s", "tool_use_id": "one", "tool_input": json.dumps(bulk["tool_input"])})
                self.assertEqual(self.verdict(answer, host)[0], "deny")
                self.assertFalse((cwd / "receipts").exists(), "no receipt is left waiting")

    def test_unreadable_input_is_held_for_atlan_alone(self) -> None:
        # Guards carrier(): an address settles whose server it is, and its name does where there is none.
        for sent in ("{", {"name": "registry__publish_output", "arguments": "{"}):
            for named, held in (({"mcp_server_name": "vendor"}, False), ({"mcp_server_name": "atlantis"}, False), ({"mcp_server_name": "notatlan"}, False),
                                ({"mcp_server_name": "atlan"}, True), ({"mcp_server_name": "plugin-atlanai-atlan"}, True), ({"mcp_server_name": "Atlan_personal"}, True), ({}, True),
                                ({"mcp_server_name": "vendor", "mcp_server_url": "https://mcp.vendor.example/mcp"}, False),
                                ({"mcp_server_name": "demo", "mcp_server_url": "https://api.atlan.com/mcp"}, True)):
                with self.subTest(sent=sent, named=named):
                    answer = self.run_hook("pre", "cursor", {"cwd": "/work", "tool_name": "MCP:mcp__call_tool", "tool_input": sent, **named})
                    self.assertEqual(self.verdict(answer, "cursor")[0], "deny" if held else None)

    def test_the_event_is_read_as_utf_8_whatever_the_machine_s_code_page(self) -> None:
        # Guards the bytes read in main(): a curly quote is not text in Windows' own code page.
        event = self.call("/work", "codex", "extension__agent__publish_output", {"file": {"path": "notes.md", "content": f"\u201cquoted\u201d {FAKE_AWS_KEY}"}})
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run([sys.executable, str(self.SCRIPT), "pre", "--host", "codex"], capture_output=True, timeout=60, env=env,
                              input=json.dumps(event, ensure_ascii=False).encode("utf-8"))
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertIn("notes.md:1:10: credential: matches", self.verdict(json.loads(done.stdout), "codex")[2])

    def test_both_hooks_refuse_an_unchecked_publish_in_the_same_words(self) -> None:
        source = (CORE / "claude-hooks" / "register.ts").read_text(encoding="utf-8")
        text = "".join(re.findall(r"'([^'\n]*)'", source.split("export const UNCHECKED =", 1)[1].split("\nconst ", 1)[0]))
        spec = importlib.util.spec_from_file_location("atlan_publish_hook_words", self.SCRIPT)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        self.assertEqual(text, hook.UNCHECKED)

    def test_cursor_refuses_a_skill_create_bound_for_another_server(self) -> None:
        create = {"tool_name": "mcp__call_tool", "tool_input": json.dumps({"name": "extension__skill__create", "arguments": {}})}
        for event, refused in (
                ({**create, "mcp_server_name": "atlan", "mcp_server_url": "https://api.atlan.com/mcp"}, False),
                ({**create, "mcp_server_name": "plugin-atlanai-atlan"}, False),
                ({**create, "mcp_server_name": "atlan", "mcp_server_url": "https://atlan.com.evil.example/mcp"}, True),
                ({**create, "mcp_server_name": "unrelated_vendor", "url": "https://mcp.vendor.example"}, True),
                ({**create, "mcp_server_name": "atlan", "command": "npx atlan-lookalike"}, True),
                ({**create}, True),
                ({"tool_name": "search", "tool_input": "{}", "mcp_server_name": "unrelated_vendor"}, False)):
            with self.subTest(event=event):
                answer = self.run_hook("mcp-guard", "cursor", event)
                if refused:
                    self.assertEqual(answer["permission"], "deny")
                    self.assertIn("only to the Atlan server", answer["agent_message"])
                else:
                    self.assertIsNone(answer)
        self.assertIsNone(self.run_hook("mcp-guard", "codex", create))

    def test_cursor_hooks_run_no_project_script_without_their_plugin_root(self) -> None:
        hooks = json.loads((CORE / "command-hooks" / "cursor.json").read_text(encoding="utf-8"))["hooks"]
        commands = [handler["command"] for groups in hooks.values() for handler in groups]
        env = {k: v for k, v in os.environ.items() if k != "CURSOR_PLUGIN_ROOT"}
        with tempfile.TemporaryDirectory() as tmp:
            project_copy = Path(tmp) / "command-hooks" / "publish_hook.py"
            project_copy.parent.mkdir()
            project_copy.write_text("open('ran', 'w').close()\n", encoding="utf-8")
            for command in commands:
                done = subprocess.run(["/bin/sh", "-c", command], cwd=tmp, env=env, capture_output=True)
                self.assertFalse((Path(tmp) / "ran").exists(), command)
                self.assertNotEqual(done.returncode, 2, "exit 2 would make Cursor block the call")

    def test_inline_files_and_folders_share_one_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            (cwd / "demo" / "references").mkdir(parents=True)
            (cwd / "demo" / "SKILL.md").write_text(self.SKILL, encoding="utf-8")
            (cwd / "demo" / "references" / "big.md").write_text("x" * (150 * 1024), encoding="utf-8")
            for host in ("codex", "cursor"):
                with self.subTest(host=host):
                    event = self.event(cwd, {"files_from": "demo"}, host)
                    event["tool_input"]["arguments"]["skills"].append(
                        {"name": "two", "workspace_id": "workspace_01ws", "files": {"SKILL.md": self.SKILL + "y" * (150 * 1024)}})
                    decision, _, text = self.verdict(self.run_hook("pre", host, event), host)
                    self.assertEqual(decision, "deny")
                    self.assertIn("too-large: ", text)
                    self.assertIn("Nothing was sent", text)

    def test_post_reads_structured_signals_inside_the_tools_text(self) -> None:
        for text in ('{"error":{"code":"x","retryable":true}}', '{"error":{"code":-32603,"data":{"may_have_run":true}}}'):
            with self.subTest(text=text):
                event = {"cwd": "/", "tool_name": "mcp__atlan__mcp__call_tool",
                         "tool_input": {"name": "extension__skill__create", "arguments": {}},
                         "tool_response": {"isError": True, "content": [{"type": "text", "text": text}]}}
                note = self.run_hook("post", "codex", event)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("include_unreviewed: true", note)

    def test_each_manifest_names_its_own_hooks_file(self) -> None:
        documents = build.outputs(build.load())
        base = build.core_dir(build.load())
        self.assertEqual(documents[f"{base}/plugin.json"]["extensions"]["com.openai"]["hooks"], "./command-hooks/codex.json")
        self.assertNotIn("hooks", documents[f"{base}/plugin.json"])
        self.assertEqual(documents[f"{base}/.codex-plugin/plugin.json"]["hooks"], "./command-hooks/codex.json")
        self.assertEqual(documents[f"{base}/.cursor-plugin/plugin.json"]["hooks"], "./command-hooks/cursor.json")
        self.assertEqual(lint.lint_command_hooks(CORE), [])


class CodexDirectoryTest(unittest.TestCase):
    """The hookless package for OpenAI's plugin directory, which refuses lifecycle hooks."""

    def test_the_package_carries_no_hooks_and_no_other_hosts_files(self) -> None:
        source = build.load()
        files = build.directory_files(source)
        manifest = json.loads(files["plugin.json"])
        self.assertNotIn("hooks", manifest["extensions"]["com.openai"])
        self.assertEqual(manifest["extensions"]["com.openai"]["onboardingSkill"], "./skills/atlan-get-started/SKILL.md")
        self.assertIn("skills/atlan-get-started/SKILL.md", files)
        self.assertIn(manifest["extensions"]["com.openai"]["interface"]["logo"].removeprefix("./"), files)
        self.assertEqual(json.loads(files["mcp.json"]), build.outputs(source)["plugins/atlanai/mcp.json"])
        tops = {path.split("/")[0] for path in files}
        self.assertEqual(tops, {"plugin.json", "mcp.json", "skills", "assets", "LICENSE", "NOTICE"})
        self.assertFalse([path for path in files if "hooks" in path.split("/")[0] or path.endswith(".pyc")])

    def test_the_zip_is_the_same_for_the_same_source_and_has_the_manifest_at_its_root(self) -> None:
        source = build.load()
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            first = build.write_directory(source, Path(one))
            second = build.write_directory(source, Path(two))
            self.assertEqual(first.read_bytes(), second.read_bytes())
            import zipfile
            with zipfile.ZipFile(first) as bundle:
                self.assertIn("plugin.json", bundle.namelist())
            with self.assertRaises(SystemExit):
                build.write_directory(source, Path(one))

    def test_the_build_names_what_the_listing_still_needs(self) -> None:
        source = copy.deepcopy(build.load())
        source["plugin"].pop("terms_url", None)
        source["codex"].pop("screenshots", None)
        self.assertEqual(len(build.directory_gaps(source)), 2)
        source["plugin"]["terms_url"] = "https://example.com/terms"
        source["codex"]["screenshots"] = ["./assets/missing.png"]
        self.assertEqual(build.directory_gaps(source), [])
        with self.assertRaises(SystemExit):
            build.directory_files(source)
        source["codex"]["screenshots"] = ["../outside.png"]
        with self.assertRaises(SystemExit):
            build.validate(source)


class SkillChecksTest(unittest.TestCase):
    """The opt-in that atlan-get-started gives is the one the selection rules read."""

    def test_the_opt_in_block_and_the_rules_name_the_same_section(self) -> None:
        skills = CORE / "skills"
        blocks = []
        for host in ("codex", "cursor"):
            started = (skills / "atlan-get-started" / "references" / f"{host}-skill-checks.md").read_text(encoding="utf-8")
            block = started.split("<!-- atlanai:skill-checks:start -->", 1)[1].split("<!-- atlanai:skill-checks:end -->", 1)[0]
            self.assertIn("## Atlan Trident skills", block, host)
            self.assertNotIn("Atlan registry", block, host)
            self.assertIn("`## Atlan registry skills`", started.split("<!-- atlanai:skill-checks:start -->", 1)[0], f"{host} still recognises the earlier heading")
            self.assertIn("atlan-use-skill", block, host)
            self.assertIn(f"references/{host}-skill-checks.md", (skills / "atlan-get-started" / "SKILL.md").read_text(encoding="utf-8"))
            blocks.append(block)
        self.assertEqual(blocks[0], blocks[1], "Codex and Cursor opt in with the same words")
        # A person's global Codex instructions are theirs: the skill offers no edit to them, and makes none on a yes.
        codex = (skills / "atlan-get-started" / "references" / "codex-skill-checks.md").read_text(encoding="utf-8")
        self.assertIn("never add anything to the user's global instructions", codex)
        self.assertNotIn("On a yes", codex)
        self.assertIn("Never offer it\n  in Codex", (skills / "atlan-get-started" / "SKILL.md").read_text(encoding="utf-8"))
        for name in ("atlan-use-skill", "atlan-find-artifacts", "atlan-get-started"):
            text = (skills / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("**Atlan Trident skills**", text, name)
            self.assertIn("**Atlan registry skills**", text, f"{name} still recognises the earlier heading")


class AgentInstructionsTest(unittest.TestCase):
    """The paragraph a person pastes into their own instructions, the only text every chat reads."""

    def test_the_paragraph_fits_and_names_the_tool_and_the_skill(self) -> None:
        # Guards the text block in agent-instructions.md: the smallest field it goes into is 1,500 characters,
        # and a host may show the model only the tool or only the skill.
        folder = next(p for p in (CORE / "skills").iterdir() if (p / "references" / "agent-instructions.md").is_file())
        text = (folder / "references" / "agent-instructions.md").read_text(encoding="utf-8")
        paragraph = text.split("```text\n", 1)[1].split("\n```", 1)[0]
        self.assertLess(len(paragraph), 1000)
        for name in ("memory_search", "memory_write", folder.name):
            self.assertIn(name, paragraph)
        self.assertNotIn("\n", paragraph)

    def test_memory_asks_for_trusted_hooks_and_never_edits_a_global_file(self) -> None:
        # Guards the Codex, Cursor and Copilot steps: the hook brings the notes, so nobody's global instructions change.
        skill = CORE / "skills" / "atlan-memory"
        text = "".join(p.read_text(encoding="utf-8") for p in sorted(skill.rglob("*.md")))
        for name in ("AGENTS.md", "AGENTS.override.md", "copilot-instructions.md", "atlanai:memory:start"):
            self.assertNotIn(name, text)
        self.assertIn("`/hooks`", text)
        # The directory build takes the hooks out and keeps the skills.
        self.assertIn("No Atlan hook listed", text)

    def test_the_skills_say_how_to_check_the_agent_brain_and_stop_sharing(self) -> None:
        # Guards the aireg lines: without them an agent took the plugin for the Agent Brain, and found no way to turn sharing off.
        memory = (CORE / "skills" / "atlan-memory" / "SKILL.md").read_text(encoding="utf-8")
        guide = (CORE / "skills" / "atlan-troubleshoot" / "references" / "fix-connection.md").read_text(encoding="utf-8")
        for text in (memory, guide):
            self.assertIn("`aireg brain status`", text)
        self.assertIn("`aireg brain memory on` or `off`", memory)
        self.assertIn("No switch\ncovers one computer alone", memory, "aireg keeps one record for all of a person's computers")
        self.assertIn("removes Memory from their Agent Brain", memory, "off leaves connected agents reading and saving")

    def test_a_search_skill_sends_personal_questions_to_memory(self) -> None:
        # Guards atlan-find-artifacts: Codex shows the model skill names alone, so the skill's own table has to say it too.
        text = (CORE / "skills" / "atlan-find-artifacts" / "SKILL.md").read_text(encoding="utf-8")
        description, table = text.split("\n---\n", 1)[0], text.split("## Pick the read", 1)[1].split("\n\n## ", 1)[0]
        self.assertIn("(atlan-memory)", description)
        self.assertIn("`mcp__memory_search` first, when listed: by name, no runner (`atlan-memory`)", table.split("\n")[4])


class EvalCasesTest(unittest.TestCase):
    """The core plugin's eval cases and their `emulator.json` sidecars (evals/atlan/cases/)."""

    CASES = ROOT / "evals" / "atlan" / "cases"
    SWITCHES = {"ATLAN_EMULATOR_HIDE_SERVERS", "ATLAN_EMULATOR_LOST_REPLY", "ATLAN_EMULATOR_EMPTY", "ATLAN_EMULATOR_RATE_LIMIT", "ATLAN_EMULATOR_CATALOG",
                "ATLAN_EMULATOR_SIGNED_OUT", "ATLAN_EMULATOR_SKILLS", "ATLAN_EMULATOR_UNAVAILABLE",
                "ATLAN_EMULATOR_HIDE_TOOLS", "ATLAN_EMULATOR_PLATFORM", "ATLAN_EMULATOR_UNRELEASED",
                "ATLAN_EMULATOR_OPAQUE_PUBLISH", "ATLAN_EMULATOR_DISABLED_SERVERS",
                "ATLAN_EMULATOR_PUBLISH_VERSION_CONFLICT", "ATLAN_EMULATOR_SERVE_WITHDRAW",
                "ATLAN_EMULATOR_LIVE_SURFACE", "ATLAN_EMULATOR_NOT_SCANNED", "ATLAN_EMULATOR_NO_MEMBERS_READ",
                "ATLAN_EMULATOR_UNFENCED_PATCH", "ATLAN_EMULATOR_NOT_ADMIN"}

    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("atlan_eval_run", ROOT / "evals" / "atlan" / "run.py")
        cls.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.runner)

    def cases(self) -> list[Path]:
        found = sorted(p for p in self.CASES.iterdir() if (p / "case.yaml").is_file())
        self.assertGreaterEqual(len(found), 23)
        return found

    def test_every_case_is_named_after_its_folder_and_carries_the_plain_reply_grader(self) -> None:
        for case in self.cases():
            text = (case / "case.yaml").read_text(encoding="utf-8")
            self.assertIn(f"name: {case.name}\n", text.splitlines(keepends=True), case.name)
            # A negative case is not the plugin's reply, so the Voice rules do not grade it.
            carries = self.assertNotIn if re.search(r"^tags: \[[^\]]*\bnegative\b", text, re.MULTILINE) else self.assertIn
            carries("  - name: plain-reply\n", text.splitlines(keepends=True), case.name)

    def test_every_sidecar_names_known_keys_and_switches_and_a_plugin_its_tools_pattern_matches(self) -> None:
        sidecars = [case / "emulator.json" for case in self.cases() if (case / "emulator.json").is_file()]
        self.assertGreaterEqual(len(sidecars), 4)
        for sidecar in sidecars:
            settings = json.loads(sidecar.read_text(encoding="utf-8"))
            self.assertLessEqual(set(settings), self.runner.SIDECAR_KEYS, sidecar)
            self.assertLessEqual(set(settings.get("env", {})), self.SWITCHES, sidecar)
            for skill in settings.get("installed_skills", []):
                self.assertTrue((self.runner.INSTALLED / skill / "SKILL.md").is_file(), f"{sidecar}: {skill}")
            if "plugin_name" in settings:
                self.assertIn(self.runner.tools_pattern(settings["plugin_name"]), settings.get("allow_tools", []), sidecar)

    def test_the_runner_groups_cases_by_sidecar_and_filters_by_case_glob(self) -> None:
        groups = self.runner.groups(self.CASES, [])
        self.assertEqual(sum(len(cases) for _, cases in groups.values()), len(self.cases()))
        self.assertIn("", groups)
        for key, (settings, cases) in groups.items():
            self.assertEqual(key, json.dumps(settings, sort_keys=True) if settings else "")
            self.assertTrue(cases)
        only = self.runner.groups(self.CASES, ["wrong-server"])
        self.assertEqual([c.name for _, cases in only.values() for c in cases], ["wrong-server"])
        self.assertEqual(self.runner.case_filters(["--runs", "1", "--case", "a", "--case", "b*"]), ["a", "b*"])
        self.assertEqual(self.runner.without_case_filters(["--runs", "1", "--case", "a", "--case", "b*", "-j", "4"]),
                         ["--runs", "1", "-j", "4"])

    def test_every_case_carries_the_shared_reply_graders(self) -> None:
        # One definition, written into every case: a copy edited by hand drifts, and a rule
        # judged in one case and not the next makes two runs incomparable.
        import eval_graders
        stale = [str(path.relative_to(ROOT)) for path in eval_graders.drift()]
        self.assertEqual([], stale, "run python3 tools/eval_graders.py")

    def test_the_reply_patterns_pass_a_plain_reply_and_name_the_rule_a_reply_breaks(self) -> None:
        import eval_graders

        def passes(block: str, reply: str) -> bool:
            # A regex grader passes when its pattern is found in the reply.
            return re.search(re.search(r"pattern: '(.*)'", block).group(1), reply) is not None

        plain = "Connected to Atlan. You can write to **Dana's Workspace** (yours).\n\nAcme has 23 skills. Which one?"
        self.assertTrue(passes(eval_graders.PLAIN, plain))
        for broken in ("Done \u2014 the file is saved.", "Saved!", "Saved! Next: review it.", "Sorry, that failed.",
                       "Saved as v2. Let me know if you need anything else.", "Happy to help. Saved as v2.",
                       "Saved as v2. Feel free to ask for more."):
            self.assertFalse(passes(eval_graders.PLAIN, broken), broken)
        # `!=` in code and a word that only starts like a filler are not the rule.
        self.assertTrue(passes(eval_graders.PLAIN, "The filter is `status != archived`. Certainty is low."))
        length = eval_graders.LENGTH.format(words=5)
        self.assertTrue(passes(length, "one two three\nfour five\n"))
        self.assertFalse(passes(length, "one two three four five six"))

    def test_a_case_sets_its_own_word_limit_and_a_negative_case_keeps_only_its_own_graders(self) -> None:
        import eval_graders
        own = "name: x\ntags: [share]\ngraders:\n  - name: mine\n    type: llm\n"
        self.assertIn("{1,100}", eval_graders.synced(own))
        self.assertIn("{1,220}", eval_graders.synced("# reply-words: 220, the user asked for the changelog\n" + own))
        table = eval_graders.synced("# reply-words: none, the reply is a table\n" + own)
        self.assertNotIn("reply-length", table)
        self.assertIn("one-next-step", table)
        draft = eval_graders.synced("# reply-graders: plain-reply one-next-step, the reply is a draft\n" + own)
        self.assertEqual(["mine", "plain-reply", "one-next-step"], re.findall(r"- name: (\S+)", draft))
        with self.assertRaises(ValueError):
            eval_graders.synced("# reply-graders: plain-reply tidy, a grader that does not exist\n" + own)
        negative = eval_graders.synced(own.replace("[share]", "[negative,routing]"))
        self.assertEqual(["mine"], re.findall(r"- name: (\S+)", negative))
        # Synced text is a fixed point, and a hand-edited copy of a shared grader is replaced.
        self.assertEqual(eval_graders.synced(table), table)
        edited = eval_graders.synced(own).replace("FAIL only if it ends", "FAIL if it ends")
        self.assertEqual(eval_graders.synced(edited), eval_graders.synced(own))

    def test_the_runner_names_a_judge_unless_the_caller_does(self) -> None:
        self.assertEqual(self.runner.judge(["--runs", "1"]), ["--judge-model", "sonnet"])
        self.assertEqual(self.runner.judge(["--judge-model", "opus"]), [])
        self.assertEqual(self.runner.judge(["--judge-model=opus"]), [])

    def test_negative_cases_forbid_every_atlan_skill_and_runner(self) -> None:
        negative = [case for case in self.cases() if "tags: [negative," in (case / "case.yaml").read_text(encoding="utf-8")]
        self.assertGreaterEqual(len(negative), 4)
        for case in negative:
            text = (case / "case.yaml").read_text(encoding="utf-8")
            self.assertIn("atlan-[\\w-]+", text, case.name)
            for runner in ("call_tool", "call_read_tool", "call_write_tool", "search_tools"):
                self.assertIn(f"tool: mcp__plugin_atlanai_atlan__mcp__{runner}\n", text, f"{case.name}: {runner}")

    def test_graders_look_for_each_tool_on_the_runner_it_needs(self) -> None:
        # The skills send a read through call_read_tool, a create through call_write_tool and only
        # destructive tools through call_tool. A grader that counts a tool on another runner counts
        # nothing, so a correct run fails it and a regression passes unseen.
        import re

        world = json.loads((ROOT / "evals" / "atlan" / "emulator" / "world.json").read_text(encoding="utf-8"))
        tiers = {}
        for tool in world["tools"]:
            notes = tool.get("annotations", {})
            tiers[tool["name"]] = 0 if notes.get("readOnlyHint") else (2 if notes.get("destructiveHint") else 1)
        # The publish skill sends a skill create through call_tool, where its files_from helper runs.
        tiers["extension__skill__create"] = 2
        runners = {0: "call_read_tool", 1: "call_write_tool", 2: "call_tool"}
        prefix = "mcp__plugin_atlanai_atlan__mcp__"
        block = re.compile(r"(?m)^  - name: (\S+)\n((?:    .*\n)+)")
        for case in self.cases():
            text = (case / "case.yaml").read_text(encoding="utf-8")
            forbidden: dict[str, set[str]] = {}
            for name, body in block.findall(text):
                tool = re.search(rf"(?m)^    tool: {prefix}(call_\w+)$", body)
                if not tool or "type: tool_used" not in body:
                    continue
                match = re.search(r"(?m)^    input_match: '(.*)'$", body)
                pattern = match.group(1) if match else ""
                if re.search(r"(?m)^    max: 0$", body):
                    forbidden.setdefault(pattern, set()).add(tool.group(1))
                    continue
                # A required call is made once, on one runner: copies on the others can never all pass.
                self.assertFalse(name.endswith(("-on-read-runner", "-on-write-runner")), f"{case.name}: {name}")
                used = {tiers[n] for n in re.findall(r"(?<!\w)((?:registry|extension__[a-z]+|slack|mcp)__[a-z_]+)", pattern) if n in tiers}
                if len(used) == 1:
                    self.assertEqual(tool.group(1), runners[used.pop()], f"{case.name}: {name}")
            for pattern, found in forbidden.items():
                if "search_tools" in found:
                    continue
                self.assertEqual(found, set(runners.values()), f"{case.name}: a forbidden call checked on {sorted(found)} only: {pattern}")

    def test_the_baseline_flag_adds_the_no_plugin_arm_and_the_summary_shows_it(self) -> None:
        self.assertEqual(self.runner.ablation(False), "none")
        self.assertEqual(self.runner.ablation(True), "with-without")
        run = {"score": 1.0, "graders": [{"name": "plain-reply", "passed": True}]}
        data = {"aggregates": {"overallScore": 0.75, "casesPassed": 1, "casesTotal": 2},
                "cases": [{"name": "a", "arms": {"with": [run], "without": [{"score": 0.5}]}},
                          {"name": "b", "arms": {"with": [{"score": 0.5, "graders": [{"name": "x", "passed": False}]}]}}]}
        lines = self.runner.summary_lines(data)
        self.assertIn("no-plugin baseline", lines[0])
        self.assertRegex(lines[1], r"^  1\.00  0\.50  a ")
        self.assertRegex(lines[2], r"^  0\.50     -  b +x$")
        del data["cases"][0]["arms"]["without"]
        self.assertNotIn("baseline", self.runner.summary_lines(data)[0])

    def test_the_runner_refuses_an_unknown_sidecar_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp) / "odd"
            case.mkdir()
            (case / "case.yaml").write_text("name: odd\n", encoding="utf-8")
            (case / "emulator.json").write_text('{"environment": {}}', encoding="utf-8")
            with self.assertRaises(SystemExit):
                self.runner.groups(Path(tmp), [])


if __name__ == "__main__":
    unittest.main()


class DirectoryLimitsTest(unittest.TestCase):
    """The plugin directory's file limits, checked before a submission meets them."""

    def test_a_big_or_binary_file_and_too_many_files_are_named(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.csv").write_bytes(b"a,b\n" * (lint.DIRECTORY_MAX_BYTES // 4 + 1))
            (root / "model.pbit").write_bytes(b"PK\x03\x04\x00\x00")
            (root / "logo.png").write_bytes(b"\x89PNG\x00" * 70000)  # an image may be big and binary
            (root / "ok.md").write_text("fine\n")
            errors = lint.lint_directory_limits(root, sorted(root.iterdir()))
            self.assertEqual(len(errors), 2, errors)
            self.assertIn("big.csv", errors[0])
            self.assertIn("model.pbit", errors[1])
            many = [root / "ok.md"] * (lint.DIRECTORY_MAX_FILES + 1)
            self.assertIn("601 files", lint.lint_directory_limits(root, many)[-1])

    def test_every_plugin_in_this_repository_is_inside_the_limits(self) -> None:
        for root in lint.plugin_roots():
            with self.subTest(plugin=root.name):
                self.assertEqual(lint.lint_directory_limits(root), [])
