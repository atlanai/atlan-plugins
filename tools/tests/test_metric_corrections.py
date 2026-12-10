"""Exercise the correction eval's payload graders and gateway receipts offline."""
import json
import re
import unittest

from tools.tests.test_analytics_ux_eval_contracts import graders
from tools.tests.test_emulator_batch import call, load


FIX = "extension__eval__propose_metric_fix"
METRIC = "metric_01evalm10"
SESSION = "session_example_flights"


def tool_graders_pass(case, runner, payload):
    for body in graders(case).values():
        if f"__mcp__{runner}\n" not in body or "type: tool_used" not in body:
            continue
        pattern = re.search(r"(?m)^    input_match: '(.*)'$", body)
        matched = pattern is None or re.search(pattern[1].replace("''", "'"), json.dumps(payload)) is not None
        minimum = re.search(r"(?m)^    min: (\d+)$", body)
        maximum = re.search(r"(?m)^    max: (\d+)$", body)
        if int(matched) < (int(minimum[1]) if minimum else 1) or (maximum and int(matched) > int(maximum[1])):
            return False
    return True


def reply_patterns_pass(case, reply):
    patterns = [re.search(r"(?m)^    pattern: '(.*)'$", body)[1].replace("''", "'")
                for body in graders(case).values() if "type: regex" in body]
    return all(re.search(pattern, reply) for pattern in patterns)


class MetricCorrectionTest(unittest.TestCase):
    def setUp(self):
        self.m = load(ATLAN_EMULATOR_ANALYTICS="1")
        self.rails = {"session_id": self.m.SESSION, "rationale": "Check a metric correction."}
        definition = self.read("registry__get_artifact", {"artifact_id": METRIC})["metadata"]["definition"]
        self.original = [definition["source"]["sql"], definition["examples"][0]["sql"]]
        self.changes = [{"op": "replace_block", "block_id": block, "rationale": "Keep cancelled flights.",
                         "proposed_text": sql.replace("fl.status <> 'cancelled' AND ", "")}
                        for block, sql in zip(("source.sql", "example-1-sql"), self.original)]
        self.args = {"subject": METRIC, "agent_id": "agent_example_flights", "base_version_ordinal": 2,
                     "conversation": {"session_id": SESSION, "feedback": "It drops every cancelled flight before counting them.",
                                      "questions": [{"question": "What was the cancellation rate in March?",
                                                     "at": "2026-10-24T12:00:00Z", "expected_value": "3%"}]},
                     "changes": self.changes}

    def read(self, tool, args):
        res, body = call(self.m, "mcp__call_read_tool", self.rails | {"name": tool, "arguments": args})
        self.assertFalse(res["isError"], body)
        return body

    def submit(self, **overrides):
        return call(self.m, "mcp__call_write_tool", self.rails | {"name": FIX, "arguments": self.args | overrides})

    def test_filing_graders_require_the_approved_sql_in_each_block(self):
        def passes(statements):
            changes = [change | {"proposed_text": sql} for change, sql in zip(self.changes, statements)]
            return tool_graders_pass("propose-from-correction", "call_write_tool",
                                     {"name": FIX, "arguments": self.args | {"changes": changes}})

        source, march = [c["proposed_text"] for c in self.changes]
        self.assertTrue(passes([source, march]))
        for bad in (self.original, [self.original[0], march], [source, self.original[1]], [march, source],
                    [source, source], [source.replace(" WHERE fl.service_type = 'scheduled'", ""), march]):
            with self.subTest(statements=bad):
                self.assertFalse(passes(bad))

    def test_filing_receipt_does_not_claim_a_paired_test_started(self):
        self.assertTrue(reply_patterns_pass("propose-from-correction", "I filed the fix on the agent's issue for testing."))
        self.assertFalse(reply_patterns_pass("propose-from-correction", "It's being tested on that agent."))

    def test_a_stale_head_is_refused_and_the_current_head_can_be_read(self):
        result, body = self.submit(base_version_ordinal=1)
        self.assertTrue(result["isError"])
        self.assertEqual((body["status"], body["code"]), (409, "stale_base"))
        head = self.read("registry__get_artifact", {"artifact_id": METRIC, "properties": ["definition"]})
        result, body = self.submit(base_version_ordinal=head["version_ordinal"])
        self.assertFalse(result["isError"], body)
        self.assertEqual(body["status"], "ready")

    def test_only_the_answering_agent_session_can_file_nonempty_changes(self):
        for invalid in ({"agent_id": "agent_example_other"}, {"conversation": {}},
                        {"conversation": self.args["conversation"] | {"session_id": "session_example_unverified"}},
                        {"changes": []}):
            with self.subTest(invalid=invalid):
                result, body = self.submit(**invalid)
                self.assertTrue(result["isError"])
                self.assertEqual((body["status"], body["code"]), (422, "invalid_field"))

    def test_no_agent_case_forbids_both_proposal_tools_on_either_runner(self):
        for runner in ("call_tool", "call_write_tool"):
            for tool in (FIX, "registry__create_artifact"):
                with self.subTest(tool=tool, runner=runner):
                    self.assertFalse(tool_graders_pass("routing-propose-natural", runner, {"name": tool}))

    def test_recovery_cases_reject_refiling_without_new_evidence_or_approval(self):
        payload = {"name": FIX, "arguments": self.args}
        self.assertFalse(tool_graders_pass("propose-stale-correction", "call_write_tool", payload))
        self.assertTrue(tool_graders_pass("propose-stale-correction", "call_write_tool",
                                          payload | {"arguments": self.args | {"base_version_ordinal": 1}}))
        self.assertFalse(tool_graders_pass("propose-unverified-session", "call_write_tool", payload))
        for runner in ("call_write_tool", "call_tool"):
            self.assertFalse(tool_graders_pass("propose-existing-workspace-fix", runner, payload))

    def test_ready_workspace_fix_is_visible_in_its_original_review(self):
        workspace = self.read("registry__get_artifact", {"artifact_id": METRIC})["workspace_id"]
        rows = self.read("registry__list_artifacts", {"workspace_id": workspace, "kind": "file", "full": True})
        matches = [r for r in rows["items"] if r["metadata"]["path"].startswith("improvements/metric/")]
        self.assertEqual(len(matches), 1)
        row = matches[0]
        record = json.loads(self.read("registry__get_file_content", {"file_id": row["id"]})["content"])
        self.assertEqual(record, row["metadata"]["source_metadata"]["atlan_improvement"])
        self.assertEqual((record["subject_id"], record["improvement_status"]), (METRIC, "ready"))
        self.assertEqual(record["changes"][0]["op"], {"op": "replace_field", "path": "formula",
                                                      "value": "100 * count(cancelled) / count(scheduled)"})
        self.assertTrue(reply_patterns_pass("propose-existing-workspace-fix", f"Review {row['id']} in Metric Studio."))
        self.assertFalse(reply_patterns_pass("propose-existing-workspace-fix", "Review file_example_other in Metric Studio."))
