"""Proof URLs must round-trip to the correct app route and workspace."""
import importlib.util
from pathlib import Path
import unittest
from urllib.parse import parse_qs, urlsplit

SCRIPT = (Path(__file__).resolve().parents[2] / "plugins/atlanai-analytics/skills/"
          "analytics-ask/scripts/definition_link.py")
spec = importlib.util.spec_from_file_location("definition_link", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DefinitionLinkTest(unittest.TestCase):
    def test_metric_and_query_routes_round_trip(self):
        for kind, handle, route in (("metric", "metric_example", "/m/metric_example"),
                                    ("sql_query", "sql_query_example", "/queries/sql_query_example")):
            with self.subTest(kind=kind):
                link = module.definition_link("https://app.atlan.com", "example-org", kind,
                                              handle, "workspace_example")
                outer = urlsplit(link)
                self.assertEqual(outer.path, "/example-org/apps/metric")
                params = parse_qs(outer.query)
                self.assertEqual(params["ws"], ["workspace_example"])
                inner = urlsplit(params["path"][0])
                self.assertEqual(inner.path, route)
                self.assertEqual(parse_qs(inner.query), {"workspace": ["workspace_example"]})
                self.assertNotIn("?open=", link)

    def test_verified_environment_is_preserved(self):
        link = module.definition_link("https://dashboard.example.com/", "example-org", "metric",
                                      "metric_example", "workspace_other")
        self.assertTrue(link.startswith("https://dashboard.example.com/example-org/"))
        self.assertEqual(parse_qs(urlsplit(link).query)["ws"], ["workspace_other"])

    def test_rejects_non_origin_and_credential_inputs(self):
        for origin in ("http://app.atlan.com", "https://user:password@example.com",
                       "https://example.com/path", "https://example.com?query=1",
                       "https://example.com#fragment", "https://example.com\\evil",
                       "https://exa mple.com"):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                module.definition_link(origin, "example-org", "metric", "metric_example",
                                       "workspace_example")

    def test_rejects_wrong_kind_and_injected_identifiers(self):
        for org, kind, handle, workspace in (
            ("../other", "metric", "metric_example", "workspace_example"),
            ("example-org", "output", "metric_example", "workspace_example"),
            ("example-org", "metric", "sql_query_example", "workspace_example"),
            ("example-org", "metric", "metric_example?x=1", "workspace_example"),
            ("example-org", "metric", "metric_example", "workspace_example&ws=other"),
        ):
            with self.subTest(kind=kind, handle=handle), self.assertRaises(ValueError):
                module.definition_link("https://app.atlan.com", org, kind, handle, workspace)


class AutomaticOrganizationTest(unittest.TestCase):
    def setUp(self):
        self.registries = {"registries": [
            {"registry": "atlan", "address": "https://api.atlan.com", "config": {}},
            {"registry": "elsewhere", "address": "https://api.example.com", "config": {}},
        ]}
        self.identity = {"org_id": "org_active", "orgs": [
            {"id": "org_other", "slug": "wrong-org"},
            {"id": "org_active", "slug": "example-org"},
        ]}
        self.after = self.identity
        self.artifact = {"id": "sql_query_example", "workspace_id": "workspace_example"}

    def reply(self, arguments):
        if arguments[:2] == ["registry", "list"]:
            return self.registries if arguments[2:] == ["-g"] else {"registries": []}
        self.assertEqual(arguments[:3], ["atlan", "api", "get"])
        self.assertEqual(arguments[4:], ["--registry", "atlan"])
        if arguments[3] == "/registry/v1/users/me":
            self.reads += 1
            return {"status": 200, "body": self.identity if self.reads == 1 else self.after}
        if isinstance(self.artifact, Exception):
            raise self.artifact
        return {"status": 200, "body": self.artifact}

    def resolve(self):
        from unittest.mock import patch
        self.reads = 0
        with patch.object(module, "_aireg", side_effect=self.reply) as read:
            link = module.resolve_link("https://api.atlan.com", "https://app.atlan.com",
                                       "sql_query", "sql_query_example", "workspace_example")
            return link, [call.args[0] for call in read.call_args_list]

    def test_uses_active_membership_not_first_row(self):
        link, calls = self.resolve()
        self.assertIn("/example-org/apps/metric?", link)
        self.assertNotIn("wrong-org", link)
        paths = [call[3] for call in calls if call[0] == "atlan"]
        self.assertEqual(paths, ["/registry/v1/users/me",
                                 "/registry/v1/artifacts/sql_query/sql_query_example",
                                 "/registry/v1/users/me"])
        for call in calls:
            self.assertNotIn("token", " ".join(call))

    def test_rejects_gateway_aireg_does_not_declare(self):
        self.registries["registries"] = self.registries["registries"][1:]
        with self.assertRaisesRegex(ValueError, "no registry at this chat's Atlan address"):
            self.resolve()

    def test_rejects_missing_or_ambiguous_active_membership(self):
        for orgs in ([], [{"id": "org_active"}],
                     [{"id": "org_active", "slug": "one"}, {"id": "org_active", "slug": "two"}]):
            self.identity = {**self.identity, "orgs": orgs}
            with self.subTest(orgs=orgs), self.assertRaises(ValueError):
                self.resolve()

    def test_rejects_artifact_from_another_workspace(self):
        self.artifact = {**self.artifact, "workspace_id": "workspace_other"}
        with self.assertRaisesRegex(ValueError, "same workspace as this chat"):
            self.resolve()

    def test_rejects_concurrent_account_switch(self):
        self.after = {**self.identity, "org_id": "org_other"}
        with self.assertRaisesRegex(ValueError, "sign-in changed"):
            self.resolve()

    def test_unauthorized_names_the_aireg_sign_in(self):
        self.identity = module.CliReadError("unauthorized")

        def reply(arguments):
            if arguments[:2] == ["registry", "list"]:
                return self.registries
            raise self.identity
        from unittest.mock import patch
        with patch.object(module, "_aireg", side_effect=reply):
            with self.assertRaisesRegex(ValueError, "`aireg auth login atlan`"):
                module.resolve_link("https://api.atlan.com", "https://app.atlan.com",
                                    "metric", "metric_example", "workspace_example")

    def test_cli_failures_do_not_echo_private_transport_details(self):
        from unittest.mock import patch
        import subprocess
        failed = subprocess.CompletedProcess([], 1, stderr="private error", stdout=(
            '{"ok": false, "error": {"code": "unauthorized", "message": "private message"}}'))
        with patch.object(module.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(ValueError, "couldn't read this from Atlan Trident") as caught:
                module._aireg(["atlan", "api", "get", "/registry/v1/users/me"])
            self.assertEqual(caught.exception.code, "unauthorized")
            self.assertNotIn("private", str(caught.exception))
        garbled = subprocess.CompletedProcess([], 1, stdout="private response", stderr="")
        with patch.object(module.subprocess, "run", return_value=garbled):
            with self.assertRaises(module.CliReadError) as caught:
                module._aireg(["atlan", "api", "get", "/registry/v1/users/me"])
            self.assertEqual(caught.exception.code, "read_failed")

    def test_runs_aireg_with_json_output_and_no_stdin(self):
        from unittest.mock import patch
        import subprocess
        done = subprocess.CompletedProcess([], 0, stderr="", stdout='{"ok": true, "data": {"registries": []}}')
        with patch.object(module.subprocess, "run", return_value=done) as run:
            self.assertEqual(module._aireg(["registry", "list", "-g"]), {"registries": []})
        self.assertEqual(run.call_args.args[0], ["aireg", "--json", "registry", "list", "-g"])
        self.assertIs(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
