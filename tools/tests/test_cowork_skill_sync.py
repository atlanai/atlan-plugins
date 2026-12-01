"""Cowork Skill Sync's plan script (plugins/atlanai-cowork-skill-sync/.../plan.mjs), run with Node.

The script reads the skills Claude keeps for the account and decides which to send to Atlan
Trident. These tests build throwaway skill folders, point the script at them through its two
environment overrides, and read the JSON it prints. They skip when Node 20 or later is missing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import build  # noqa: E402
import lint  # noqa: E402

ADDON = "atlanai-cowork-skill-sync"
PLAN = ROOT / "plugins" / ADDON / "skills" / "cowork-skill-sync-run" / "scripts" / "plan.mjs"
ORG = "11111111-1111-1111-1111-111111111111"
ACCOUNT = "22222222-2222-2222-2222-222222222222"
INLINE_BYTES = 256 * 1024
FIXTURES = ROOT / "tools" / "tests" / "fixtures" / "publish-bundles.json"
# Built in two halves so no credential-shaped string is committed.
FAKE_AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def node() -> str | None:
    found = shutil.which("node")
    if not found:
        return None
    try:
        major = subprocess.run([found, "-p", "process.versions.node.split('.')[0]"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return found if int(major.strip() or 0) >= 20 else None


NODE = node()


def skill_md(name: str) -> str:
    return f"---\nname: {name}\ndescription: Example skill {name}\n---\n\n# {name}\n\nDo the thing.\n"


@unittest.skipUnless(NODE, "Node 20 or later is not installed")
class PlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="cowork-skill-sync-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.synced = self.root / "synced"
        self.claude = self.root / "Claude"
        self.env = {
            **os.environ,
            "ATLAN_COWORK_SKILL_SYNC_SKILLS_DIR": str(self.synced),
            "ATLAN_COWORK_SKILL_SYNC_CLAUDE_DIR": str(self.claude),
        }

    def cloud(self, skills: list[dict], account: str = ACCOUNT) -> Path:
        """A Cowork copy: `<synced>/<org>_<account>/{manifest.json, <name>/...}`, plus hidden litter."""
        folder = self.synced / f"{ORG}_{account}"
        (self.synced / ".bucket-abc").mkdir(parents=True, exist_ok=True)
        for skill in skills:
            files = skill.get("files", {"SKILL.md": skill_md(skill["name"])})
            for relative, text in files.items():
                path = folder / skill["name"] / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(text if isinstance(text, bytes) else text.encode())
        entries = [{k: v for k, v in skill.items() if k != "files"} for skill in skills]
        (folder / "manifest.json").write_text(json.dumps({"lastUpdated": 1, "skills": entries}))
        return folder

    def desktop(self, skills: list[dict]) -> None:
        """Claude Desktop's cache: `<Claude>/local-agent-mode-sessions/skills-plugin/<org>/<account>/`."""
        folder = self.claude / "local-agent-mode-sessions" / "skills-plugin" / ORG / ACCOUNT
        for skill in skills:
            path = folder / "skills" / skill["name"] / "SKILL.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(skill_md(skill["name"]))
        entries = [{"creatorType": "user", "backingPluginId": "plugin_01EXAMPLE", **skill} for skill in skills]
        (folder / "manifest.json").write_text(json.dumps({"skills": entries}))

    def plan(self, *args: str, check: bool = True, stdin: str | None = None) -> dict:
        done = subprocess.run([NODE, str(PLAN), *args], env=self.env, capture_output=True, text=True, input=stdin)
        if check:
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    @staticmethod
    def row(out: dict, name: str) -> dict | None:
        return next((s for s in out["skills"] if s["name"] == name), None)

    def test_the_digest_matches_atlan_tridents_bundle_digest(self) -> None:
        # app-sdk's bundle_digest test vector, computed independently over path, NUL, hex digest.
        script = (
            f"import({json.dumps(PLAN.as_uri())}).then(m => console.log(m.skillDigest(["
            "{path: '日本語/a', bytes: Buffer.from('')}, {path: 'a', bytes: Buffer.from('abc')}, {path: 'Z', bytes: Buffer.from('x')}])))"
        )
        digest = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(digest, "1f68dc77c279dc824978fcc561de0fa75321854ee37968508463078c305eaa88")

    def test_a_cowork_copy_plans_an_upload_with_hashes_and_never_prints_skill_text(self) -> None:
        self.cloud([
            {"id": "skill_01MINE", "name": "meeting-notes", "source": "plugin", "files": {"SKILL.md": skill_md("meeting-notes"), "ref/a.md": "A\n"}},
            {"id": "skill_01PDF", "name": "pdf", "source": "anthropic"},
        ])
        out = self.plan()
        self.assertEqual(out["where"], "cloud")
        self.assertEqual([s["name"] for s in out["skills"]], ["meeting-notes"])
        row = self.row(out, "meeting-notes")
        self.assertEqual((row["action"], row["owner"], row["claude_id"]), ("upload", "unknown", "skill_01MINE"))
        self.assertEqual(sorted(row["sha256"]), ["SKILL.md", "ref/a.md"])
        self.assertRegex(row["idempotency_key"], r"^skill_01MINE-[0-9a-f]{40}$")
        self.assertNotIn("batches", out)
        self.assertNotIn("Do the thing", json.dumps(out))

    def test_unchanged_skills_are_not_sent_and_edited_ones_become_a_new_version(self) -> None:
        self.cloud([
            {"id": "skill_01SAME", "name": "same", "source": "plugin"},
            {"id": "skill_01EDIT", "name": "edited", "source": "plugin"},
        ])
        digest = self.row(self.plan(), "same")["digest"]
        pairs = [
            {"source_id": "skill_01SAME", "source_digest": digest.upper()},
            {"source_id": "skill_01EDIT", "source_digest": "0" * 64},
            {"source_id": "skill_01EDIT", "nested": {"source_id": "skill_01EDIT", "source_digest": digest}},
        ]
        for args, stdin in ((["--have", "-"], json.dumps(pairs)), (["--have", str(self.root / "have.json")], None)):
            (self.root / "have.json").write_text(json.dumps(pairs))
            with self.subTest(args=args[1]):
                out = self.plan(*args, stdin=stdin)
                self.assertEqual(self.row(out, "same")["action"], "unchanged")
                self.assertEqual((self.row(out, "edited")["action"], self.row(out, "edited")["new_version"]), ("upload", True))
                self.assertEqual(out["summary"], {"unchanged": 1, "upload": 1})

    def test_skip_and_only_leave_skills_out_without_reading_them(self) -> None:
        self.cloud([
            *({"id": f"skill_01{n.upper()}", "name": n, "source": "plugin"} for n in ("a", "c")),
            {"id": "skill_01BROKEN", "name": "broken", "source": "plugin", "files": {"README.md": "no SKILL.md"}},
        ])
        out = self.plan("--skip", "broken")
        self.assertEqual((self.row(out, "broken")["action"], self.row(out, "broken")["reason"]), ("skipped", "on the skip list"))
        self.assertNotIn("problem", self.row(out, "broken"))
        out = self.plan("--only=c")
        self.assertEqual({s["name"]: s["action"] for s in out["skills"]}, {"a": "skipped", "c": "upload", "broken": "skipped"})

    def test_binary_oversized_and_broken_skills_are_not_sent(self) -> None:
        self.cloud([
            {"id": "skill_01BIN", "name": "has-binary", "source": "plugin", "files": {"SKILL.md": skill_md("has-binary"), "x.png": b"\x00\x01"}},
            {"id": "skill_01BIG", "name": "big", "source": "plugin", "files": {"SKILL.md": skill_md("big"), "big.md": "x" * INLINE_BYTES}},
            {"id": "skill_01NOMD", "name": "no-md", "source": "plugin", "files": {"README.md": "hi"}},
            {"id": "skill_01WRONG", "name": "wrong-name", "source": "plugin", "files": {"SKILL.md": skill_md("other-name")}},
            {"id": "skill_01OPEN", "name": "unclosed", "source": "plugin", "files": {"SKILL.md": "---\nname: unclosed\n"}},
        ])
        out = self.plan()
        self.assertEqual(self.row(out, "has-binary")["action"], "too_big")
        self.assertEqual(self.row(out, "has-binary")["binary_files"], ["x.png"])
        self.assertEqual(self.row(out, "big")["action"], "too_big")
        self.assertEqual(self.row(out, "no-md")["action"], "invalid")
        self.assertIn("names it other-name", self.row(out, "wrong-name")["problem"])
        self.assertIn("not closed", self.row(out, "unclosed")["problem"])

    def test_atlan_trident_judges_the_yaml_so_a_folded_description_is_sent(self) -> None:
        text = "\ufeff---\nname: folded\ndescription: >\n  Indented text\n  on two lines.\n---\n\nBody.\n"
        self.cloud([{"id": "skill_01FOLD", "name": "folded", "source": "plugin", "files": {"SKILL.md": text}}])
        self.assertEqual(self.row(self.plan(), "folded")["action"], "upload")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a file whatever its mode")
    def test_an_oversized_skill_is_too_big_before_any_file_is_read(self) -> None:
        folder = self.cloud([{"id": "skill_01HUGE", "name": "huge", "source": "plugin", "files": {"SKILL.md": skill_md("huge")}}])
        unreadable = folder / "huge" / "huge.md"
        unreadable.write_bytes(b"x" * (INLINE_BYTES + 1))
        unreadable.chmod(0)
        self.addCleanup(unreadable.chmod, 0o644)
        row = self.row(self.plan(), "huge")
        self.assertEqual(row["action"], "too_big", row)
        self.assertIn("256 KiB", row["reason"])

    def test_links_are_refused_inside_a_skill_and_as_its_folder(self) -> None:
        folder = self.cloud([
            {"id": "skill_01LINK", "name": "linky", "source": "plugin"},
            {"id": "skill_01AWAY", "name": "away", "source": "plugin", "files": {}},
        ])
        (self.root / "secret.txt").write_text("private")
        (folder / "linky" / "secret.txt").symlink_to(self.root / "secret.txt")
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "SKILL.md").write_text(skill_md("away"))
        (folder / "away").symlink_to(elsewhere, target_is_directory=True)
        out = self.plan()
        self.assertEqual((self.row(out, "linky")["action"], self.row(out, "linky")["problem"]), ("invalid", "secret.txt is a link"))
        self.assertEqual((self.row(out, "away")["action"], self.row(out, "away")["problem"]), ("invalid", "its folder is a link"))

    def test_a_linked_desktop_skills_folder_is_refused(self) -> None:
        self.desktop([{"skillId": "skill_01MINE", "name": "meeting-notes", "partitionBy": "account"}])
        account = self.claude / "local-agent-mode-sessions" / "skills-plugin" / ORG / ACCOUNT
        (account / "skills").rename(self.root / "moved")
        (account / "skills").symlink_to(self.root / "moved", target_is_directory=True)
        self.assertEqual(self.row(self.plan(), "meeting-notes")["problem"], "its folder is a link")

    def test_a_dangling_linked_desktop_skills_folder_is_reported_as_a_link(self) -> None:
        self.desktop([{"skillId": "skill_01MINE", "name": "meeting-notes", "partitionBy": "account"}])
        account = self.claude / "local-agent-mode-sessions" / "skills-plugin" / ORG / ACCOUNT
        shutil.rmtree(account / "skills")
        (account / "skills").symlink_to(self.root / "gone", target_is_directory=True)
        self.assertEqual(self.row(self.plan(), "meeting-notes")["problem"], "its folder is a link")

    def test_build_output_folders_are_left_out_as_the_publish_helper_leaves_them(self) -> None:
        self.cloud([
            {"id": "skill_01PY", "name": "py-skill", "source": "plugin", "files": {
                "SKILL.md": skill_md("py-skill"),
                "scripts/__pycache__/helper.cpython-312.pyc": b"\x00\x01binary",
                ".git/HEAD": "ref: refs/heads/main\n",
                "node_modules/a/index.js": "module.exports = 1\n",
            }},
            {"id": "skill_01PLAIN", "name": "plain", "source": "plugin"},
        ])
        out = self.plan()
        row = self.row(out, "py-skill")
        self.assertEqual(row["action"], "upload", row)
        self.assertEqual(list(row["sha256"]), ["SKILL.md"])
        self.assertEqual((row["files"], row["bytes"]), (1, len(skill_md("py-skill").encode())))

    def test_names_a_shell_or_atlan_trident_cannot_take_are_refused(self) -> None:
        for name in ("it's.md", "a:b.md", "tab\there.md"):
            with self.subTest(name=name):
                shutil.rmtree(self.synced, ignore_errors=True)
                self.cloud([{"id": "skill_01ODD", "name": "odd", "source": "plugin", "files": {"SKILL.md": skill_md("odd"), f"ref/{name}": "x\n"}}])
                row = self.row(self.plan(), "odd")
                self.assertEqual(row["action"], "invalid", row)
                self.assertIn("rename it", row["problem"])
        shutil.rmtree(self.synced, ignore_errors=True)
        self.cloud([{"id": "skill_01OK", "name": "ok", "source": "plugin", "files": {"SKILL.md": skill_md("ok"), "ref/$(x) -a `b`.md": "x\n"}}])
        self.assertEqual(self.row(self.plan(), "ok")["action"], "upload")

    def test_credentials_keep_a_skill_from_being_sent_and_are_never_printed(self) -> None:
        self.cloud([
            {"id": "skill_01ENV", "name": "dotenv", "source": "plugin", "files": {"SKILL.md": skill_md("dotenv"), ".env": "TOKEN=x\n"}},
            {"id": "skill_01AWS", "name": "aws-dir", "source": "plugin", "files": {"SKILL.md": skill_md("aws-dir"), ".aws/config": "[default]\n"}},
            {"id": "skill_01DOCK", "name": "docker-dir", "source": "plugin", "files": {"SKILL.md": skill_md("docker-dir"), ".DOCKER/config.json": "{}\n"}},
            {"id": "skill_01KEY", "name": "has-key", "source": "plugin", "files": {"SKILL.md": skill_md("has-key"), "ref.md": f"one\nkey: {FAKE_AWS_KEY}\n"}},
        ])
        out = self.plan()
        self.assertEqual(self.row(out, "dotenv")["problem"], ".env is a credential file")
        self.assertEqual(self.row(out, "aws-dir")["problem"], ".aws is a credential folder")
        self.assertEqual(self.row(out, "docker-dir")["problem"], ".DOCKER is a credential folder")
        self.assertEqual(self.row(out, "has-key")["problem"], "ref.md line 2 looks like a credential (AWS access key)")
        self.assertEqual({s["action"] for s in out["skills"]}, {"invalid"})
        self.assertNotIn(FAKE_AWS_KEY, json.dumps(out))

    def test_the_credential_rules_match_the_publish_helpers_on_the_shared_fixtures(self) -> None:
        cases = json.loads(FIXTURES.read_text(encoding="utf-8"))["cases"]
        cases = [c for c in cases if "applies_to" not in c and (
            {"credential", "credential-file"} & set(c.get("rules", [])) or c["name"] == "credential-near-misses")]
        self.assertGreaterEqual(len(cases), 8)
        for case in cases:
            with self.subTest(case["name"]):
                shutil.rmtree(self.synced, ignore_errors=True)
                files = {rel: text.replace("{{fake_aws_key}}", FAKE_AWS_KEY).replace("{{split}}", "") for rel, text in case["files"].items()}
                self.cloud([{"id": "skill_01DEMO", "name": "demo", "source": "plugin", "files": files}])
                row = self.row(self.plan(), "demo")
                if case["expect"] == "send":
                    self.assertEqual(row["action"], "upload", row)
                else:
                    self.assertEqual(row["action"], "invalid", row)
                    self.assertIn("credential", row["problem"])

    def test_the_desktop_cache_is_used_when_the_cowork_copy_has_no_user_skills(self) -> None:
        self.cloud([{"id": "skill_01PDF", "name": "pdf", "source": "anthropic"}])
        self.desktop([
            {"skillId": "skill_01MINE", "name": "meeting-notes", "partitionBy": "account"},
            {"skillId": "skill_01TEAM", "name": "team-skill", "partitionBy": "organization"},
            {"skillId": "local-tool", "name": "injected", "partitionBy": "account"},
        ])
        out = self.plan()
        self.assertEqual(out["where"], "desktop")
        self.assertEqual((self.row(out, "meeting-notes")["owner"], self.row(out, "meeting-notes")["action"]), ("yours", "upload"))
        self.assertEqual(self.row(out, "team-skill")["action"], "skipped")
        self.assertIsNone(self.row(out, "injected"))
        self.assertEqual(self.row(self.plan("--include-org-shared"), "team-skill")["action"], "upload")

    def test_no_skills_more_than_one_account_or_a_bad_argument_is_an_error(self) -> None:
        self.assertIn("no Claude skills found", self.plan(check=False)["error"])
        self.cloud([{"id": "skill_01A", "name": "a", "source": "plugin"}])
        self.cloud([{"id": "skill_01B", "name": "b", "source": "plugin"}], account="33333333-3333-3333-3333-333333333333")
        self.assertIn("more than one Claude account", self.plan(check=False)["error"])

    def test_a_flag_without_its_value_is_an_error_not_an_empty_list(self) -> None:
        self.cloud([{"id": "skill_01A", "name": "a", "source": "plugin"}])
        for args in (["--bogus"], ["--only"], ["--only", ""], ["--skip", "--have", "x.json"], ["--have"], ["--have", "missing.json"]):
            with self.subTest(args=args):
                self.assertIn("error", self.plan(*args, check=False))
        self.assertIn("error", self.plan("--have", "-", stdin="{}", check=False))


class ClaudeOnlyAddonTest(unittest.TestCase):
    """`claude_only = true`: an add-on that only Claude can use is built and listed for Claude alone."""

    def setUp(self) -> None:
        self.source = build.load()
        self.addon = next(a for a in self.source["addons"] if a["name"] == ADDON)
        self.documents = build.outputs(self.source)
        self.base = build.addon_dir(self.addon)

    def test_it_gets_the_claude_manifest_alone_depending_on_the_core(self) -> None:
        manifest = self.documents[f"{self.base}/.claude-plugin/plugin.json"]
        self.assertEqual(manifest["dependencies"], [self.source["plugin"]["name"]])
        self.assertNotIn("mcpServers", manifest)
        for path in ("plugin.json", ".codex-plugin/plugin.json", ".cursor-plugin/plugin.json", ".cortex-plugin/plugin.json"):
            self.assertNotIn(f"{self.base}/{path}", self.documents, path)
            self.assertFalse((ROOT / self.base / path).exists(), path)

    def test_only_the_claude_marketplace_lists_it(self) -> None:
        claude = [p["name"] for p in self.documents[".claude-plugin/marketplace.json"]["plugins"]]
        self.assertIn(ADDON, claude)
        for path in (".agents/plugins/marketplace.json", ".cursor-plugin/marketplace.json"):
            self.assertNotIn(ADDON, [p["name"] for p in self.documents[path]["plugins"]], path)

    def test_its_readme_is_written_by_hand(self) -> None:
        self.assertNotIn(f"{self.base}/README.md", build.plugin_assets(self.source))
        self.assertTrue((ROOT / self.base / "README.md").is_file())

    def test_refuses_a_non_boolean_flag_or_a_generated_readme(self) -> None:
        import copy

        for change in ({"claude_only": "yes"}, {"readme": {"intro": "x"}}):
            broken = copy.deepcopy(self.source)
            next(a for a in broken["addons"] if a["name"] == ADDON).update(change)
            with self.subTest(change=sorted(change)), self.assertRaises(SystemExit):
                build.validate(broken)

    def test_lint_refuses_another_hosts_manifest_in_its_folder(self) -> None:
        stray = ROOT / self.base / ".cursor-plugin"
        self.assertFalse(stray.exists())
        stray.mkdir()
        self.addCleanup(shutil.rmtree, stray, True)
        self.assertTrue(any(".cursor-plugin" in e for e in lint.lint_addon(ROOT / self.base)))

    def test_lint_wants_its_hand_written_readme(self) -> None:
        readme = ROOT / self.base / "README.md"
        kept = readme.read_bytes()
        readme.unlink()
        self.addCleanup(readme.write_bytes, kept)
        self.assertTrue(any("README.md" in e and "by hand" in e for e in lint.lint_addon(ROOT / self.base)))


if __name__ == "__main__":
    unittest.main()
