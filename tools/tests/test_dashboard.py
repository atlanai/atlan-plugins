"""Dashboard integration acceptance uses synthetic data and a fake Atlan Trident transport."""
import copy
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins/atlanai-analytics/skills/analytics-build/scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "plugins/atlanai-analytics/skills/metrics-generation"))
sys.path.insert(0, str(Path(__file__).parent / "dashboard_cases"))
import dashboard
from dashboard_publish import Publisher
import context_contracts
from dashboard_fixture import URL, capture
import legacy_snapshot
from trident.core import Service
from test_eval_flow import EvalFlow
from test_file_inspector import FileInventory
from test_snowflake_cli import *  # noqa: F403 - existing query binding regressions


class DashboardPublication(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.service = Service(self.root / "jobs")
        self.view = self.service.dispatch("dashboard_begin", {"url": URL})
        self.job = self.view["job_id"]
        self.mutate("dashboard_capture", capture=capture())
        self.view = legacy_snapshot.restore(self.service, self.job)
        self.context = self.root / "context"
        legacy_snapshot.context(self.service, self.job, self.context)
        self.pub = Publisher(self.context)
        self.snapshot = {"workspace_id": "workspace_demo", "complete": True,
                         "metric_schema": {"kind": "metric", "definition": {"spec_version": "1.0-draft.4"}},
                         "artifacts": []}

    def mutate(self, name, **args):
        self.view = self.service.dispatch(name, {"job_id": self.job, "expected_revision": self.view["revision"], **args})

    def test_snapshot_warning_survives_registry_plan_and_does_not_prevent_save(self):
        self.mutate('dashboard_plan_evals')
        task=self.service.dispatch('dashboard_next_check',{'job_id':self.job})['task']
        self.mutate('dashboard_record_check',
                    **{k:task[k] for k in ('case_id','plan_generation','capture_hash','definition_hash')},
                    reference={'unavailable':'source_value_unavailable'},
                    actual={'unavailable':'snapshot_mismatch'})
        legacy_snapshot.context(self.service,self.job,self.context)
        plan=self.pub.plan(self.snapshot)
        operation=self.pub.next(plan['plan_id'])
        self.assertEqual(operation['name'],'registry__create_artifact')
        body=json.loads((self.context/'metrics.json').read_text())[0]
        self.assertEqual(body['definition']['extensions']['atlan_analytics']['dashboard_validation']['parity'],'unmeasured')
        self.assertEqual(self.view['agent_readiness']['state'],'ready_with_warnings')

    def test_hold_evidence_is_enforced_before_a_resumed_publication_call(self):
        from modules.metrics import holds
        evidence = {'format': 2, 'checks': holds.CHECKS, 'outputs': {'verified_queries.json': 'a' * 64}, 'metrics': [],
                    'queries': [{'source_id': 'query:held', 'query_id': 'held-1', 'name': 'held-query',
                                 'status': 'held', 'reason': 'compiler_review_wrong',
                                 'sql_sha256': holds.sql_identity('SELECT 0 AS value')}]}
        marker = {'module': 'metrics', 'outputs': evidence['outputs'],
                  'publication_holds_sha256': holds.identity(evidence)}
        (self.context / holds.FILE).write_text(json.dumps(evidence))
        (self.context / 'metrics-source.json').write_text(json.dumps(marker))
        plan = self.pub.plan(self.snapshot)
        saved = json.loads((self.context / 'queries.json').read_text())
        (self.context / 'queries.json').write_text(json.dumps(saved + [{'source_id': 'query:held'}]))
        with self.assertRaisesRegex(context_contracts.Blocked, 'held-back item was added back'):
            self.pub.next(plan['plan_id'])
        self.assertIsNone(self.pub.read(self.pub.path)['inflight'])
        (self.context / 'queries.json').write_text(json.dumps(saved))
        evidence['queries'] = []
        marker['publication_holds_sha256'] = holds.identity(evidence)
        (self.context / holds.FILE).write_text(json.dumps(evidence))
        (self.context / 'metrics-source.json').write_text(json.dumps(marker))
        with self.assertRaisesRegex(ValueError, 'Publication holds changed'):
            self.pub.next(plan['plan_id'])
        self.assertIsNone(self.pub.read(self.pub.path)['inflight'])

    def artifact(self):
        body = json.loads((self.context / "metrics.json").read_text())[0]
        return {**body, "id": "metric_demo", "kind": "metric", "workspace_id": "workspace_demo", "etag": "head-v1"}

    def test_native_composition_is_one_scalar_not_repeated_per_source_row(self):
        body = self.artifact()["definition"]
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE warehouse_accounts(id,active,amount,source)")
        db.executemany("INSERT INTO warehouse_accounts VALUES(?,?,?,?)", [(1, 1, 10, 'Direct'), (2, 0, 30, 'Direct')])
        sql = "SELECT " + body["formula"] + " FROM " + body["source"]["sql"]
        sql = re.sub(r"\{\{(\w+)\}\}", r":\1", sql)
        params = {p["name"]: p["default"] for p in body["source"]["parameters"]}
        self.assertEqual(db.execute(sql, params).fetchall(), [(1,)])
        import context_contracts
        errors, _ = context_contracts.check_metric({k: v for k, v in self.artifact().items() if k not in ('id','kind','workspace_id','etag')})
        self.assertEqual(errors, [])

    def test_create_readback_release_and_resume_never_replay_uncertain_write(self):
        plan = self.pub.plan(self.snapshot)
        first = self.pub.next(plan["plan_id"])
        self.assertEqual(first["name"], "registry__create_artifact")
        self.assertTrue(first["arguments"]["metadata"]["auto_release"] is False)
        self.assertEqual(self.pub.next(plan["plan_id"])["status"], "BLOCKED")
        self.pub.ack({"operation_id": first["operation_id"], "read_succeeded": True, "artifact": self.artifact()}, recover=True)
        for phase in ("head", "release"):
            call = self.pub.next(plan["plan_id"])
            self.assertEqual(call["name"], "registry__get_artifact")
            self.pub.ack({"operation_id": call["operation_id"], "read_succeeded": True,
                          "artifact": self.artifact(), **({"release_id": "release_demo"} if phase == "release" else {})})
        done = self.pub.next(plan["plan_id"])
        self.assertEqual((done["released"], done["drafts"]), (1, 0))
        self.snapshot["artifacts"] = [self.artifact()]
        second = self.pub.plan(self.snapshot)
        self.assertEqual(second["actions"][0]["action"], "reuse")

    def test_revision_uses_etag_and_increases_semantic_version(self):
        previous = self.artifact()
        previous["definition"]["version"] = 7
        previous["definition"]["formula"] = "0"
        self.snapshot["artifacts"] = [previous]
        plan = self.pub.plan(self.snapshot)
        call = self.pub.next(plan["plan_id"])
        self.assertEqual(call["name"], "registry__append_artifact_version")
        self.assertEqual(call["arguments"]["if_match"], "head-v1")
        self.assertEqual(call["arguments"]["metadata"]["definition"]["version"], 8)
        self.assertNotIn("workspace_id", call["arguments"]["metadata"])

    def test_wrong_workspace_duplicate_identity_and_missing_inventory_refuse(self):
        for changes in ({"complete": False}, {"artifacts": [{**self.artifact(), "workspace_id": "workspace_other"}]},
                        {"artifacts": [self.artifact(), {**self.artifact(), "id": "metric_duplicate"}]}):
            with self.subTest(changes=list(changes)):
                with self.assertRaises(ValueError):
                    self.pub.plan({**self.snapshot, **changes})

    def test_wrong_receipt_and_changed_payload_cannot_finish_a_plan(self):
        plan = self.pub.plan(self.snapshot)
        call = self.pub.next(plan["plan_id"])
        with self.assertRaises(ValueError):
            self.pub.ack({"operation_id": call["operation_id"], "read_succeeded": True,
                          "artifact": {**self.artifact(), "workspace_id": "workspace_other"}}, recover=True)
        with self.assertRaises(ValueError):
            self.pub.next("another-plan")


class IsolatedQuestionOutputs(unittest.TestCase):
    def test_hosts_request_only_the_final_answer(self):
        import analytics_case
        from unittest.mock import patch
        with patch("analytics_case.shutil.which", side_effect=lambda host: "/host/" + host):
            codex = analytics_case.command("codex", Path("/tmp/example"), Path("/tmp/example/answer.json"))
            claude = analytics_case.command("claude", Path("/tmp/example"), Path("/tmp/example/answer.json"))
        self.assertIn("--ignore-user-config", codex)
        self.assertIn("read-only", codex)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", codex)
        self.assertIn("--output-last-message", codex)
        self.assertNotIn("--json", codex)
        self.assertEqual(claude[claude.index("--output-format") + 1], "json")
        self.assertNotIn("--verbose", claude)
        self.assertIn("--no-session-persistence", claude)

    def test_claude_run_saves_the_answer_and_receipt_only(self):
        import analytics_case
        import subprocess
        from unittest.mock import patch
        answer = {"answer": "Three", "sql": "select 3", "used_context_ids": [], "parameters": []}
        result = subprocess.CompletedProcess(["claude"], 0, stdout=json.dumps(
            {"type": "result", "structured_output": answer}), stderr="private diagnostic")
        with tempfile.TemporaryDirectory() as folder, patch("analytics_case.shutil.which", return_value="/host/claude"), \
                patch("analytics_case.subprocess.run", return_value=result):
            output = Path(folder).resolve() / "answers"
            context = [{"id": "metric_example", "release_id": "release_example", "definition": {}}]
            record = analytics_case.run_case("claude", context, "How many?", output)
            self.assertEqual({p.name for p in output.iterdir()}, {"run.json", "answer.json"})
            self.assertEqual(json.loads((output / "answer.json").read_text())["answer"], "Three")
            self.assertNotIn("private diagnostic", (output / "run.json").read_text())
            self.assertNotIn("tools_used", json.loads((output / "run.json").read_text()))
            self.assertNotIn("transcript", record)

    def test_question_runner_refuses_draft_and_gold_fields(self):
        import analytics_case
        for data in ([{"id": "metric_demo", "definition": {}}],
                     [{"id": "metric_demo", "release_id": "release_demo", "definition": {}, "gold_sql": "SELECT 1"}]):
            with self.assertRaises(ValueError):
                analytics_case.run_case("codex", data, "Question", Path("/not-created"))


class LivePublicationContracts(unittest.TestCase):
    def planned(self, sessions_only):
        import analytics_eval as ev
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            pr = ev.Proj(folder)
            ev.dump_json(pr.p("state.json"), {"slug": "synthetic", "ids": {
                "workspace_id": "workspace_example", "agent_id": "agent_example"}})
            (pr.vdir("codex") / "results.jsonl").write_text(json.dumps({
                "prompt_id": "one", "rep": 0, "prompt": "Question", "answer": "Answer", "model": None}) + "\n")
            return ev.cmd_publish(SimpleNamespace(dir=folder, variant="codex", sessions_only=sessions_only,
                workspace=None, agent_id=None, resend=False, baseline=None))

    def test_scorer_uses_current_definition_contract(self):
        body = self.planned(False)["calls"][0]["arguments"]["metadata"]
        self.assertEqual(body["scorer_kind"], "code")
        self.assertEqual(body["output_type"], "score")
        self.assertFalse(set(body) & {"spec", "scope", "outputs"})

    def test_unknown_host_model_is_omitted_from_nonnullable_session_field(self):
        call = self.planned(True)["calls"][0]
        self.assertEqual(call["tool"], "registry__create_artifacts")
        body = call["arguments"]["items"][0]
        self.assertNotIn("model_id", body)
        self.assertEqual(body["subject_kind"], "agent")

    def test_legacy_run_exports_only_scores_and_leaves_old_traces_unread(self):
        import analytics_eval as ev
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            pr = ev.Proj(folder)
            variant = "baseline"
            marker = "private-chat-sentinel"
            ev.dump_json(pr.p("state.json"), {"slug": "check", "ids": {"workspace_id": "workspace_example",
                "agent_id": "agent_example", "experiments": {variant: "experiment_example"},
                "scorer_id": "scorer_example", "eval_dataset_id": "dataset_example"}})
            ev.dump_json(pr.p("eval", "records.json"), {"one": "dataset_record_example"})
            pr.p("eval", "cases.jsonl").write_text(json.dumps({"case_id": "one", "question": "How many?"}) + "\n")
            row = {"prompt_id": "one", "prompt": marker, "rep": 0, "grade": {"pass": 1}, "class": "pass",
                   "answer": marker, "sql": marker, "used_context_ids": [marker]}
            vd = pr.vdir(variant)
            (vd / "results.jsonl").write_text(json.dumps(row) + "\n")
            ev.dump_json(vd / "traces" / "one_rep0.json", [{"role": "assistant", "content": marker}])
            ev.dump_json(vd / "publish.json", {"sessions": {"one_rep0": {"id": "session_example"}},
                "results": {}, "pending": {"step": "messages", "calls": [{"body": marker}]}})
            original_open = Path.open

            def guarded_open(path, *args, **kwargs):
                if "traces" in path.parts:
                    self.fail("Publishing opened a legacy trace")
                return original_open(path, *args, **kwargs)

            with patch.object(Path, "open", guarded_open):
                result = ev.cmd_publish(SimpleNamespace(dir=folder, variant=variant, sessions_only=False,
                    workspace=None, agent_id=None, resend=True, baseline=None))
            self.assertEqual(result["step"], "results")
            self.assertNotIn(marker, json.dumps(result))
            item = result["calls"][0]["arguments"]["items"][0]
            self.assertEqual(item["input"], {"question": "How many?"})
            self.assertEqual(item["scores"], {"result_match": 1.0})
            self.assertNotIn(marker, (vd / "publish.json").read_text())

class ReleasedContextEvidence(unittest.TestCase):
    def test_host_citations_are_pinned_to_supplied_releases_and_deduplicated(self):
        from analytics_case import released_references
        context = [{"id": "metric_example", "release_id": "rel_reviewed"}]
        answer = {"used_context_ids": ["metric_example", "metric_example"]}
        self.assertEqual(released_references(answer, context),
                         [{"artifact_id": "metric_example", "release_id": "rel_reviewed"}])
        with self.assertRaises(KeyError):
            released_references({"used_context_ids": ["metric_other"]}, context)
