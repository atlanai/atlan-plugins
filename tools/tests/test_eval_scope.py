"""eval-generation's scope.py decides and writes the set; accuracy-check's check.py runs any set the same way."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCOPE = ROOT / "plugins/atlanai-analytics/skills/eval-generation/scripts/scope.py"
CHECK = ROOT / "plugins/atlanai-analytics/skills/accuracy-check/scripts/check.py"
FLOW = ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json"
ACC = ROOT / "plugins/atlanai-analytics/skills/accuracy-check/scripts/accuracy.py"
sys.path.insert(0, str(ACC.parent))
sys.path.insert(0, str(CHECK.parent))
import check  # noqa: E402


def query(vq: str, lane: str, runs: int | None = None) -> dict:
    prov = {"lane": lane, "bi": {"visual": vq} if lane == "bi" else None,
            "history": {"n_exec": runs, "n_distinct_users": 2} if lane == "history" else None}
    return {"name": vq, "definition": {"sql": f"SELECT 1 AS {vq.replace('-', '_')}", "dialect": "sqlite",
                                       "extensions": {"metrics_agent": {"vq_id": vq, "evidence": {"provenance": prov}}}}}


class ScopeTest(unittest.TestCase):
    def setUp(self) -> None:
        # These tests read the terminal's results. Run from the Claude desktop app, CLAUDE_CODE_ENTRYPOINT is
        # claude-desktop and the scripts (and their subprocesses, which inherit it) draw widgets instead.
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = Path(tempfile.mkdtemp()).resolve()  # macOS: /var is a symlink, which safe_path refuses
        run = self.tmp / ".atlan-analytics" / "run_0000000000000001"
        (run / "context").mkdir(parents=True)
        (run / "engine").mkdir()
        (run / "interaction.json").write_text(json.dumps({
            "focus": "metric:Net Revenue",
            "intent": {"domain": "Revenue", "purpose": "Build a revenue agent that answers why revenue fell by region"}}))
        cards = [("net-revenue", "Net Revenue", "Revenue after refunds"),
                 ("refund-rate", "Refund Rate", "Share of revenue refunded, which explains revenue falls"),
                 ("headcount", "Headcount", "People employed"),
                 ("region-mix", "Region Mix", "Revenue share by region")]
        (run / "context" / "metrics.json").write_text(json.dumps(
            [{"name": n, "definition": {"source": {"entity": "s.orders"}}} for _, n, _ in cards]))
        (run / "context" / "queries.json").write_text(json.dumps([
            query("tile-rev", "bi"), query("h-rev", "history", 40), query("h-rev2", "history", 3),
            query("h-refund", "history", 5), query("h-head", "history", 90), query("h-mix", "history", 8)]))
        (run / "engine" / "metric_cards.json").write_text(json.dumps({
            "metrics": [{"metric_ref": r, "display_name": n, "description": d} for r, n, d in cards],
            "metric_refs_by_vq": {"tile-rev": ["net-revenue"], "h-rev": ["net-revenue"], "h-rev2": ["net-revenue"],
                                  "h-refund": ["refund-rate"], "h-head": ["headcount"], "h-mix": ["region-mix"]}}))
        (run / "run.json").write_text(json.dumps({"execution": {"kind": "sqlite", "path": "x.sqlite"}}))
        self.run, self.ev = run, self.tmp / "evals"

    def warehouse_run(self, root: str = ".atlan-analytics", name: str = "support-tickets") -> Path:
        """A warehouse build: named after its use case, no local binding, no interview record."""
        run = self.tmp / root / name
        (run / "context").mkdir(parents=True)
        (run / "engine-v2").mkdir()
        (run / "run.json").write_text(json.dumps({"engine_run": "engine-v2"}))
        (run / "state.json").write_text(json.dumps({"warehouse": {"kind": "snowflake", "dialect": "snowflake",
                                                                 "tool": "mcp__wh__sql_exec_tool"}}))
        (run / "context" / "metrics.json").write_text(json.dumps([{"name": "Tickets", "definition": {"source": {"entity": "L.Z.TICKET"}}}]))
        q = query("h-tix", "history", 7)
        q["definition"]["dialect"] = "snowflake"
        (run / "context" / "queries.json").write_text(json.dumps([q]))
        (run / "engine-v2" / "metric_cards.json").write_text(json.dumps({
            "metrics": [{"metric_ref": "tickets", "display_name": "Tickets", "description": "Support tickets created"}],
            "metric_refs_by_vq": {"h-tix": ["tickets"]}}))
        return run

    def scope(self, *args) -> dict:
        out = subprocess.run([sys.executable, str(SCOPE), *args], capture_output=True, text=True)
        return json.loads(out.stdout)

    def acc(self, *args) -> dict:
        out = subprocess.run([sys.executable, str(ACC), *args], capture_output=True, text=True)
        return json.loads(out.stdout)

    def check(self, *args) -> dict:
        out = subprocess.run([sys.executable, str(CHECK), *args], capture_output=True, text=True)
        return json.loads(out.stdout)

    def test_fixes_are_checked_before_they_are_written(self):
        ev = self.tmp / "ev"
        (ev / "eval").mkdir(parents=True)
        (ev / "eval" / "cases.jsonl").write_text(json.dumps({"case_id": "q1"}) + "\n")
        good = [{"misses": ["q1"], "why": "Different filter", "metric": "M", "rule_now": "all rows",
                 "rule_proposed": "closed rows", "changes": [{"path": "source.sql", "value": "x"}]},
                {"misses": ["q1"], "why": "Question asks the opposite", "kind": "redraft"}]
        (self.tmp / "f.json").write_text(json.dumps(good))
        out = self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))
        self.assertEqual((out["fixes"], out["recommended"]), (2, "M"))
        hosted = self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"), "--workspace", "Team space")
        self.assertIn("ask before saving or releasing changes in Team space", hosted["ask"]["options"][0]["description"])
        self.assertNotIn("Team space", hosted["ask"]["options"][1]["description"])  # local redraft
        for bad in ([{**good[0], "misses": ["q9"]}], [{"misses": ["q1"], "why": "Different rule", "kind": "redraft"}], [{**good[0], "changes": [{"path": "version", "value": 2}]}],
                    [{**good[0], "rule_now": ""}]):
            (self.tmp / "f.json").write_text(json.dumps(bad))
            self.assertEqual(self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))["status"], "BLOCKED")

    def test_the_fixes_card_names_each_miss_by_its_number_and_question(self):
        # Audit #4, the walk on Fixit (2026-12-03): the card read "Miss mined-02: ... Now: Billable utilisation can be
        # answered as one overall figure.. Proposed: ..." and "I change Billable Utilisation so When the question ...".
        ev = self.tmp / "ev"
        (ev / "eval").mkdir(parents=True)
        (ev / "work").mkdir()
        (ev / "eval" / "cases.jsonl").write_text("".join(json.dumps({"case_id": c}) + "\n" for c in ("mined-01", "mined-02")))
        (ev / "work" / "spec.json").write_text(json.dumps({"records": [
            {"id": "mined-01", "question": "What did labour cost?"}, {"id": "mined-02", "question": "How busy were the crews?"}]}))
        (self.tmp / "f.json").write_text(json.dumps([{
            "misses": ["mined-02"], "why": "The question asks per crew member.", "metric": "Billable Utilisation",
            "rule_now": "Answered as one overall figure.", "rule_proposed": "When the question is about crews, answer per crew member.",
            "changes": [{"path": "description", "value": "x"}]}]))
        ask = self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))["ask"]
        self.assertEqual(ask["text"], 'Miss 2, "How busy were the crews?": The question asks per crew member. '
                                      "Now: Answered as one overall figure. Proposed: When the question is about crews, "
                                      "answer per crew member.")
        self.assertEqual(ask["options"][0]["description"],
                         "I change Billable Utilisation so when the question is about crews, answer per crew member.")
        self.assertNotIn("..", json.dumps(ask))
        self.assertNotIn("mined-02", json.dumps(ask))

    def test_a_miss_that_repeats_gets_one_fix_for_every_metric_it_touches(self):
        # A desktop run fixed waste rate's total row, and billable time missed the same way in the retest.
        ev = self.tmp / "ev"
        (ev / "eval").mkdir(parents=True)
        (ev / "eval" / "cases.jsonl").write_text(json.dumps({"case_id": "q1"}) + "\n" + json.dumps({"case_id": "q2"}) + "\n")
        first = [{"misses": ["q1"], "why": "Added a total row", "metric": "Waste rate", "rule_now": "no rule on totals",
                  "rule_proposed": "no total row", "changes": [{"path": "description", "value": "Waste. No total row."}]}]
        (self.tmp / "f.json").write_text(json.dumps(first))
        self.assertEqual(self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))["status"], "ok")
        shared = [{"kind": "shared", "misses": ["q2"], "why": "Added a total row, as waste rate did before its fix",
                   "rule_now": "each metric says nothing about totals",
                   "rule_proposed": "a breakdown returns one row per group, with no total row unless the question asks for one",
                   "metrics": [{"metric": "Billable time", "changes": [{"path": "description", "value": "Billable. No total row."}]},
                               {"metric": "Rework cost", "changes": [{"path": "description", "value": "Rework. No total row."}]}]}]
        (self.tmp / "f.json").write_text(json.dumps(shared))
        out = self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))
        self.assertEqual((out["status"], out["recommended"]), ("ok", "Billable time and 1 more"))
        history = [json.loads(l) for l in (ev / "fixes-history.jsonl").read_text().splitlines()]
        self.assertEqual(history[-1]["fixes"], [dict(f, kind="metric") for f in first], "the earlier round's fixes are kept to compare a new miss with")
        # Audit #14 (2026-12-03): the same fixes written again (a resumed session) are no new round.
        self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))
        self.assertEqual(len((ev / "fixes-history.jsonl").read_text().splitlines()), len(history))
        self.assertEqual(json.loads((ev / "fixes-ask.json").read_text())["question"], "Which fixes should I apply?")
        # Validation of PR 270 at bfa8f098 (2026-12-03): ACC fixes named no way on.
        self.assertIn("apply only the fixes picked", self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))["next"]["say"])
        for bad in ([{**shared[0], "metrics": shared[0]["metrics"][:1]}], [{**shared[0], "rule_proposed": ""}],
                    [{**shared[0], "metrics": [{"metric": "Billable time", "changes": []}, shared[0]["metrics"][1]]}]):
            (self.tmp / "f.json").write_text(json.dumps(bad))
            self.assertEqual(self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))["status"], "BLOCKED")

    def test_version_reads_a_shared_fix_for_its_metric(self) -> None:
        ev, run = self.tmp / "ev", self.tmp / "run"
        (run / "context").mkdir(parents=True)
        (run / "context" / "metrics.json").write_text(json.dumps([{"name": "Rework cost", "description": "Old.",
                                                                    "definition": {"version": 1}}]))
        ev.mkdir()
        (ev / "fixes.json").write_text(json.dumps([{"kind": "shared", "misses": ["q2"], "metrics": [
            {"metric": "Billable time", "changes": [{"path": "description", "value": "Billable. No total row."}]},
            {"metric": "Rework cost", "changes": [{"path": "description", "value": "Rework. No total row."}]}]}]))
        out = self.acc("version", "--evals", str(ev), "--run", str(run), "--metric", "Rework cost", "--head-version", "1")
        self.assertEqual((out["version"], out["metadata"]["description"]), (2, "Rework. No total row."))

    def test_inputs_reads_the_use_case_and_links_every_query_to_its_metrics(self) -> None:
        res = self.scope("inputs", "--project", str(self.tmp))
        self.ev = Path(res["gen"])
        self.assertEqual((res["focus"], res["pool"], res["tiles"]), ("Net Revenue", 6, 1))
        self.assertEqual(res["run"], str(self.run))
        self.assertNotIn("runtime", res)
        self.assertIn(str(self.ev / "work"), res["evalgen"])
        rows = [json.loads(l) for l in (self.ev / "src" / "pool.jsonl").read_text().splitlines()]
        self.assertEqual({r["id"]: r["exec"] for r in rows}["h-head"], 90)

    def test_pick_takes_the_focus_metric_first_then_the_metrics_nearest_the_use_case(self) -> None:
        self.ev = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        work = self.ev / "work"
        (work / "prompts").mkdir(parents=True)
        cands = [{"id": f"m{i}", "query_id": vq, "scores": {"x": 0.5}} for i, vq in
                 enumerate(["h-head", "h-rev2", "tile-rev", "h-refund", "h-rev", "h-mix"])]
        (work / "candidates.json").write_text(json.dumps(cands))
        (work / "answers.json").write_text(json.dumps({c["id"]: {} for c in cands}))
        for c in cands:
            (work / "prompts" / f"{c['id']}.txt").write_text("p")
        res = self.scope("pick", "--gen", str(self.ev), "--limit", "4", "--spare", "0")
        picked = [(s["metric"], s["from"]) for s in res["selection"]]
        # Two on the focus metric (its tile, then the most-run query), then breadth by relevance:
        # the refund and region metrics speak to "why revenue fell by region"; headcount, run most, does not.
        self.assertEqual(picked, [("Net Revenue", "dashboard tile"), ("Net Revenue", "past query, used 40 times"),
                                  ("Region Mix", "past query, used 8 times"), ("Refund Rate", "past query, used 5 times")])
        self.assertEqual(len(list((work / "prompts").glob("*.txt"))), 4)
        self.assertEqual(len(json.loads((work / "answers.json").read_text())), 4)

    def test_pick_fills_a_short_set_with_past_queries_no_metric_computes(self) -> None:
        self.ev = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        work = self.ev / "work"
        work.mkdir(parents=True, exist_ok=True)
        cands = [{"id": "m0", "query_id": "h-rev", "scores": {}}, {"id": "m1", "query_id": "h-adhoc", "scores": {}}]
        (work / "candidates.json").write_text(json.dumps(cands))
        res = self.scope("pick", "--gen", str(self.ev))
        self.assertEqual([(s["id"], s["metric"]) for s in res["selection"]], [("m0", "Net Revenue"), ("m1", "")])
        self.assertEqual((res["picked"], res["metrics_covered"], res["no_metric"]), (2, 1, 1))

    def test_pick_skips_a_query_no_question_can_reproduce_and_drafts_spares(self) -> None:
        self.ev = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        work = self.ev / "work"
        work.mkdir(parents=True, exist_ok=True)
        cands = [{"id": "m0", "query_id": "h-rev", "sql": "select sum(amount) from s.orders -- total"},
                 {"id": "m1", "query_id": "h-rev2", "sql": "select id, name, stage from s.orders where region = 'count(x)'"},
                 {"id": "m2", "query_id": "h-head", "sql": "select count(*) from s.orders where false limit 0"},
                 {"id": "m3", "query_id": "h-refund", "sql": "select region, count(*) from s.orders group by 1"},
                 {"id": "m4", "query_id": "h-mix", "sql": "select count(distinct id) from s.orders"},
                 {"id": "m5", "query_id": "h-mix", "sql": "select count(*) as failures, count(*) <> 0 as should_warn from (select 1)"},
                 {"id": "m6", "query_id": "h-mix", "sql": "select 'orders' as tbl, max(_LOADED_AT) as latest from s.orders"}]
        (work / "candidates.json").write_text(json.dumps(cands))
        res = self.scope("pick", "--gen", str(self.ev), "--limit", "2", "--spare", "1")
        self.assertEqual({s["id"]: s["why"] for s in res["skipped"]},
                         {"m1": "lists records, with no total or count", "m2": "a test query that returns nothing",
                          "m5": "a data test, not a business question",
                          "m6": "a freshness check on when tables last loaded"})
        self.assertEqual((res["picked"], res["limit"]), (3, 2))  # two asked for, one spare
        picked = [s["id"] for s in res["selection"]]
        # The draft found the first question unanswerable: the spare takes its place, in pick order.
        (work / "spec.json").write_text(json.dumps({"records": [
            {"id": i, "question": f"q {i}", "golden_sql": "select 1",
             "review_status": "rejected" if i == picked[0] else "approved"} for i in picked]}))
        out = self.scope("emit", "--gen", str(self.ev), "--name", "spares")
        rows = [json.loads(l)["id"] for l in Path(out["set"]).read_text().splitlines()]
        self.assertEqual((rows, out["spares_unused"]), (picked[1:], 0))
        # A pick that outgrows the draft slots an earlier pick left is refused, not drafted short.
        (work / "candidates.json").write_text(json.dumps(cands))
        (work / "answers.json").write_text(json.dumps({"m0": {}}))
        self.assertEqual(self.scope("pick", "--gen", str(self.ev), "--limit", "2", "--spare", "0")["status"], "BLOCKED")

    def mix_gen(self) -> Path:
        """A drafting folder whose pool holds two hard splits, easy questions on three tables and rule questions."""
        gen = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        scope = json.loads((gen / "scope.json").read_text())
        for vq in ("s-1", "s-2"):
            scope["pool"][vq] = {"source": "split", "metrics": [], "runs": 3, "tile": None, "contests": {
                "metric": "net-revenue" if vq == "s-1" else "refund-rate", "kind": "breakdown", "asked": ["channel"],
                "defined": [], "why": "it splits the metric by channel"}}
        for vq in ("u-1", "u-2", "u-3", "u-4", "u-5"):
            scope["pool"][vq] = {"source": "unkept", "metrics": [], "runs": int(vq[-1]), "tile": None}
        (gen / "scope.json").write_text(json.dumps(scope))
        rule = "SELECT SUM(CASE WHEN state <> 'void' THEN amount END) / SUM(amount) FROM s.orders"
        cands = [{"id": "h1", "query_id": "s-1", "sql": "SELECT channel, SUM(amount) FROM s.orders GROUP BY channel"},
                 {"id": "h2", "query_id": "s-2", "sql": "SELECT channel, SUM(refunded) FROM s.orders GROUP BY channel"},
                 {"id": "e1", "query_id": "u-1", "sql": "SELECT COUNT(*) FROM s.orders"},          # a bare count: last
                 {"id": "e2", "query_id": "u-2", "sql": "SELECT region, COUNT(*) FROM s.orders GROUP BY region"},
                 {"id": "e3", "query_id": "u-3", "sql": "SELECT state, COUNT(*) FROM s.orders GROUP BY state"},
                 {"id": "e4", "query_id": "u-4", "sql": "SELECT SUM(hours) FROM s.shifts"},
                 {"id": "e5", "query_id": "u-5", "sql": "SELECT team, COUNT(*) FROM s.people GROUP BY team"},
                 {"id": "r1", "query_id": "tile-rev", "sql": rule}, {"id": "r2", "query_id": "h-rev", "sql": rule},
                 {"id": "r3", "query_id": "h-refund", "sql": rule}, {"id": "r4", "query_id": "h-mix", "sql": rule},
                 {"id": "r5", "query_id": "h-head", "sql": "SELECT COUNT(*) FROM s.staff"}]   # easy, though a metric's
        (gen / "work").mkdir(parents=True, exist_ok=True)
        (gen / "work" / "candidates.json").write_text(json.dumps(cands))
        return gen

    def test_a_demo_pick_mixes_easy_rule_and_hard_questions(self) -> None:
        # The owner, 2026-12-04: the demo's 8 hold ~3 a column-names-only agent answers, ~3 that need a metric's rule
        # and ~2 hard, so column names only score ~40% (0% in every run before), metrics ~70%, a fix round ~80%.
        gen = self.mix_gen()
        res = self.scope("pick", "--gen", str(gen), "--limit", "8", "--spare", "0", "--mix", "3,3,2")
        self.assertEqual(res["classes"], {"easy": 3, "rule": 3, "hard": 2}, res)
        cls = {s["id"]: s["class"] for s in res["selection"]}
        easy = [i for i in cls if cls[i] == "easy"]
        self.assertEqual(easy, ["e5", "e4", "e3"], "one per table, the most run first, a bare count last")
        self.assertEqual([i for i in cls if cls[i] == "hard"], ["h1", "h2"])
        self.assertTrue(all(cls[i] == "rule" for i in cls if i.startswith("r")))
        self.assertNotIn("r5", cls, "a metric's question the column names answer is not a rule question")
        # The class rides on each set row.
        (gen / "work" / "spec.json").write_text(json.dumps({"records": [
            {"id": i, "question": f"q {i}", "golden_sql": "select 1", "review_status": "approved"} for i in cls]}))
        out = self.scope("emit", "--gen", str(gen), "--name", "mix")
        rows = {json.loads(l)["id"]: json.loads(l)["class"] for l in Path(out["set"]).read_text().splitlines()}
        self.assertEqual(rows, cls)

    def test_a_short_class_is_filled_from_the_rule_questions(self) -> None:
        gen = self.mix_gen()
        res = self.scope("pick", "--gen", str(gen), "--limit", "8", "--spare", "0", "--mix", "6,0,2")
        self.assertEqual(res["classes"], {"easy": 4, "rule": 2, "hard": 2}, "four tables hold easy questions")

    def test_a_demos_run_takes_the_mix_and_another_run_the_metric_first_pick(self) -> None:
        gen = self.mix_gen()
        res = self.scope("pick", "--gen", str(gen), "--limit", "8", "--spare", "0")
        self.assertFalse([s["id"] for s in res["selection"] if s["id"].startswith("e")], "own data: hard, then the metrics")
        (self.tmp / ".atlan-analytics" / "demo-job.json").write_text(json.dumps({"flow": "flow.json", "run_dir": str(self.run)}))
        gen = self.mix_gen()
        res = self.scope("pick", "--gen", str(gen), "--limit", "8", "--spare", "0")
        self.assertEqual(res["classes"], {"easy": 3, "rule": 3, "hard": 2})

    def test_the_draft_is_waited_for_by_a_command_not_by_the_model(self) -> None:
        # Desktop session, PR 270 at b2624d3c (2026-12-03): the drafting helper ran in the background whatever the skill
        # said ("in the foreground"), and its finish woke the model for a line ("The test questions are being written;
        # I'll continue once they're done."). Pick names a blocking wait; wait polls answers.json until it is filled.
        self.ev = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        work = self.ev / "work"
        work.mkdir(parents=True, exist_ok=True)
        cands = [{"id": "m0", "query_id": "h-rev", "scores": {}}, {"id": "m1", "query_id": "h-refund", "scores": {}}]
        (work / "candidates.json").write_text(json.dumps(cands))
        blank = {"question_natural": "", "question_spec": "", "decisions": [], "as_of": None, "answerable": True}
        (work / "answers.json").write_text(json.dumps({"m0": blank, "m1": blank}))
        picked = self.scope("pick", "--gen", str(self.ev), "--spare", "0")
        self.assertIn(f"SCOPE wait --gen {self.ev} --wait 240", picked["next"])
        self.assertIn("ONE message", picked["next"])
        # Desktop session, PR 270 at 2c94a2a9 (2026-12-04): "Drafting helper is done (nothing to act on). Continuing: load
        # the set." The finish-notice rule is the result's own relay line, not only a clause of `next`.
        self.assertEqual(picked["relay"], "A helper's finish notice is not a turn: run SCOPE wait again and write nothing.")
        waiting = self.scope("wait", "--gen", str(self.ev), "--wait", "0")
        self.assertEqual((waiting["status"], waiting["drafted"], waiting["of"]), ("waiting", 0, 2))
        self.assertIn("finish notice", waiting["next"])
        self.assertIn("not a turn", waiting["relay"])
        self.assertEqual((list(picked)[-1], list(waiting)[-1]), ("relay", "relay"), "the result's last line")
        (work / "answers.json").write_text(json.dumps({"m0": {**blank, "question_natural": "Total net revenue?"},
                                                       "m1": {**blank, "answerable": False}}))
        done = self.scope("wait", "--gen", str(self.ev), "--wait", "0")
        self.assertEqual((done["status"], done["drafted"]), ("done", 2))
        self.assertIn("evalgen.py\" --work ", done["next"])
        self.assertIn(" review --name <slug>", done["next"])
        sys.path.insert(0, str(SCOPE.parent))
        import scope
        self.assertLess(scope.WAIT_MAX_S, 600, "under a host's ten-minute tool limit")

    def test_eval_generation_never_asks_for_a_foreground_helper(self) -> None:
        skill = (SCOPE.parents[1] / "SKILL.md").read_text()
        self.assertNotIn("foreground", skill)
        self.assertIn("SCOPE wait", skill)

    def test_a_generated_set_asks_for_twenty_questions(self) -> None:
        sys.path.insert(0, str(ROOT / "plugins/atlanai-analytics/skills/eval-generation/scripts"))
        import scope
        seen = {}
        original, scope.cmd_pick = scope.cmd_pick, lambda a: seen.update(limit=a.limit, focus=a.focus_count) or {"status": "ok"}
        try:
            scope.main(["pick", "--gen", str(self.ev)])
        finally:
            scope.cmd_pick = original
        self.assertEqual(seen, {"limit": 20, "focus": 2})

    def test_a_run_without_a_use_case_is_refused(self) -> None:
        (self.run / "interaction.json").write_text("{}")
        res = self.scope("inputs", "--project", str(self.tmp))
        self.assertEqual(res["status"], "BLOCKED")

    def test_emit_writes_the_set_in_the_shape_a_brought_set_has(self) -> None:
        gen = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        (gen / "work").mkdir(parents=True, exist_ok=True)
        (gen / "work" / "spec.json").write_text(json.dumps({"records": [
            {"id": "m1", "question": "Total net revenue?", "golden_sql": "SELECT 1", "review_status": "pending"},
            {"id": "m2", "question": "Refund rate?", "golden_sql": "SELECT 2", "review_status": "rejected"}]}))
        (gen / "work" / "selection.json").write_text(json.dumps([{"id": "m1", "metric": "Net Revenue", "from": "dashboard tile"}]))
        res = self.scope("emit", "--gen", str(gen), "--name", "Revenue check")
        rows = [json.loads(l) for l in Path(res["set"]).read_text().splitlines()]
        self.assertEqual(Path(res["set"]), self.tmp / ".atlan-analytics" / "evals" / "sets" / "revenue-check.jsonl")
        self.assertEqual(rows, [{"id": "m1", "question": "Total net revenue?", "sql": "SELECT 1",
                                 "tests": "Net Revenue", "from": "dashboard tile", "generated": True}])
        # The set's own ids, so the chip counts the set and not a rejected draft or an unused spare.
        self.assertEqual(json.loads((gen / "work" / "emitted.json").read_text()), ["m1"])
        self.assertIn("1 test question", res["show_first"])
        # Written questions are an output: the chip comes with the result, and the side page lists them.
        self.assertIn("test question", res["show_first"])
        self.assertIn("show_first", res["visual"])

    def test_a_written_set_carries_its_question_and_a_yes_to_it_holds_for_its_check(self) -> None:
        # Desktop session, PR 270 at 102baf7b (2026-12-03): "Test your agent on these 8 questions?" was in no tool's result
        # and was never asked; the set ran straight after it was written.
        gen = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        (gen / "work").mkdir(parents=True, exist_ok=True)
        (gen / "work" / "spec.json").write_text(json.dumps({"records": [
            {"id": "m1", "question": "Total net revenue?", "golden_sql": "SELECT 1", "review_status": "approved"}]}))
        (gen / "work" / "selection.json").write_text(json.dumps([{"id": "m1", "metric": "Net Revenue", "from": "dashboard tile"}]))
        res = self.scope("emit", "--gen", str(gen), "--name", "revenue")
        # One wording for the set's question: accuracy-check's (audit #17, 2026-12-03).
        self.assertEqual(res["ask"], check.run_ask(1))
        self.assertEqual([o["label"] for o in res["ask"]["options"]], ["Test it (Recommended)", "Edit the question", "Skip for now"])
        self.assertIn("Run nothing until they pick", res["relay"])
        self.assertIn("SCOPE confirm --set", res["next"])
        import argparse
        real_gold, real_stage = check.gold_local, check.stage
        check.gold_local = lambda run, ev, recs: {"ran": [{"id": "m1", "rows": 1, "first": [9]}], "failed": []}
        check.stage = lambda ev, slug: None
        try:
            load = lambda: check.cmd_load(argparse.Namespace(project=str(self.tmp), file=res["set"], run=None))  # noqa: E731
            self.assertFalse(load()["confirmed"], "written, and nobody said yes yet")
            self.assertTrue(self.scope("confirm", "--set", res["set"])["confirmed"])
            self.assertTrue(load()["confirmed"], "the yes given when it was written holds for its check")
            Path(res["set"]).write_text(Path(res["set"]).read_text().replace("Total net revenue?", "Net revenue?"))
            self.assertFalse(load()["confirmed"], "a rewritten set is asked about again")
        finally:
            check.gold_local, check.stage = real_gold, real_stage

    def test_ready_turns_any_set_file_into_an_approved_spec_to_save(self) -> None:
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True)
        (sets / "finance.jsonl").write_text('{"id": "f1", "question": "Q?", "sql": "SELECT 1", "from": "dashboard tile"}\n')
        res = self.scope("ready", "--set", str(sets / "finance.jsonl"))
        spec = json.loads((Path(res["dir"]) / "work" / "spec.json").read_text())
        self.assertEqual((res["slug"], [(r["id"], r["review_status"]) for r in spec["records"]]), ("finance", [("f1", "approved")]))

    def test_ready_reuses_the_same_set_without_losing_pending_calls_or_workspace(self) -> None:
        src = self.tmp / "sets" / "finance.jsonl"
        src.parent.mkdir()
        row = {"id": "f1", "question": "Q?", "sql": "SELECT 1", "from": "dashboard tile"}
        src.write_text(json.dumps(row))
        prepared = self.scope("ready", "--set", src)
        ev = Path(prepared["dir"])
        init = ("init", "--dir", ev, "--slug", prepared["slug"], "--workspace-id")
        self.assertEqual(self.harness(*init, "workspace_one")["status"], "ok")
        spec = ev / "work" / "spec.json"
        self.assertEqual(self.harness("import-spec", "--dir", ev, "--spec", spec)["cases"], 1)
        send = ("publish", "--dir", ev, "--variant", "baseline", "--dataset-only", "--workspace")
        self.assertEqual(self.harness(*send, "workspace_one")["step"], "scorer")
        ack = self.harness("publish-ack", "--dir", ev, "--variant", "baseline", "--step", "scorer", "--ids", "scorer_one")
        self.assertEqual(ack["status"], "ok")
        pending = self.harness(*send, "workspace_one")
        self.assertEqual(pending["step"], "dataset")
        before = {p: p.read_bytes() for p in (spec, ev / "state.json", ev / "hillclimb" / "baseline" / "publish.json")}
        self.assertEqual(self.scope("ready", "--set", src), prepared)
        self.assertEqual(self.harness(*init, "workspace_two")["status"], "BLOCKED")
        self.assertEqual(self.harness(*send, "workspace_two", "--resend")["status"], "BLOCKED")
        self.assertEqual(self.harness(*send, "workspace_one", "--resend")["calls"], pending["calls"])
        for change in ({"sql": "SELECT 2"}, {"question": "New Q?"}, {"from": "history"}):
            src.write_text(json.dumps(row | change))
            self.assertEqual(self.scope("ready", "--set", src)["status"], "BLOCKED")
        other = src.with_name("finance-new.jsonl")
        other.write_text(src.read_text())
        new = self.scope("ready", "--set", other)
        self.assertNotEqual(new["dir"], prepared["dir"])
        self.assertEqual(self.harness("init", "--dir", new["dir"], "--workspace-id", "workspace_two")["status"], "ok")
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_ready_refuses_an_unreadable_previous_save(self) -> None:
        src = self.tmp / "sets" / "finance.jsonl"
        src.parent.mkdir()
        src.write_text('{"question": "Q?", "sql": "SELECT 1"}')
        spec = Path(self.scope("ready", "--set", src)["dir"]) / "work" / "spec.json"
        spec.write_text("incomplete")
        self.assertEqual(self.scope("ready", "--set", src)["status"], "BLOCKED")
        self.assertEqual(spec.read_text(), "incomplete")

    def test_start_finds_the_run_and_the_sets_and_a_scored_set_gets_a_fresh_folder(self) -> None:
        (self.tmp / ".atlan-analytics" / "run_unbuilt").mkdir()  # location's fresh, empty run
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True)
        (sets / "finance.jsonl").write_text('{"question": "Q?", "sql": "SELECT 1"}\n')
        res = self.check("start", "--project", str(self.tmp))
        self.assertEqual((res["run"], res["context_saved_to"], [(s["name"], s["questions"]) for s in res["sets"]]),
                         (str(self.run), None, [("finance", 1)]))
        self.assertEqual([o["label"] for o in res["ask"]["options"]], ["finance (1 question)", "Write 20 new questions"])
        # Every check runs the raw-source pass too, whoever starts it and whatever its size.
        self.assertTrue(res["before_after"])
        self.assertIn("column names only", res["ask"]["text"])
        self.assertEqual(res["ask"]["options"][-1]["label"], "Write 20 new questions")  # a direct check: 20
        demo = self.check("start", "--project", str(self.tmp), "--run", str(self.run), "--questions", "8")
        self.assertEqual(demo["ask"]["options"][-1]["label"], "Write 8 new questions")
        self.assertTrue(demo["before_after"])
        self.assertIn("column names only", demo["ask"]["text"])
        self.assertNotIn("--context-only", CHECK.read_text())  # no caller can leave the comparison out
        (self.run / "context" / "published.json").write_text(json.dumps({"metric:yard:1": "metric_01x"}))
        (self.run / "authorization.json").write_text(json.dumps({"workspace_id": "workspace_01saved"}))
        self.assertEqual(self.check("start", "--project", str(self.tmp))["context_saved_to"], "workspace_01saved")
        (self.run / "context" / "published.json").write_text(json.dumps({"metrics": {"Cost": "metric_01x"}}))
        self.assertEqual(self.check("start", "--project", str(self.tmp))["context_saved_to"], "workspace_01saved")
        (self.run / "context" / "published.json").unlink()
        (self.run / "authorization.json").write_text(json.dumps({"workspace_id": "workspace_01plan",
                                                                  "approved_plans": [{"plan_id": "p1"}]}))
        self.assertEqual(self.check("start", "--project", str(self.tmp))["context_saved_to"], "workspace_01plan")
        (self.run / "authorization.json").unlink()
        (self.run / "context" / "published-manual.json").write_text(json.dumps({"workspace_id": "workspace_01abc"}))
        self.assertEqual(self.check("start", "--project", str(self.tmp))["context_saved_to"], "workspace_01abc")
        first = check.evals_dir(self.tmp, self.run)
        (first / "hillclimb").mkdir(parents=True)
        self.assertTrue(str(check.evals_dir(self.tmp, self.run)).endswith(self.run.name + "-2"))

    def test_version_applies_the_fix_to_the_saved_definition_and_refuses_a_moved_head(self) -> None:
        ev, run = self.tmp / "ev", self.tmp / "run"
        (run / "context").mkdir(parents=True)
        (run / "context" / "metrics.json").write_text(json.dumps([{"name": "Cost", "display_name": "Cost",
            "description": "Old.", "definition": {"version": 1, "formula": "SUM(a)", "examples": [{"sql": "SELECT\n1"}],
            "extensions": {"metrics_agent": {"commit": "c1", "card": {"source_id": "m:1", "gotchas": ["Note."],
                                                                         "formula": "SUM(a)", "bi_definitions": [{"formula": "X = \"y\""}]}}}}}]))
        ev.mkdir()
        (ev / "fixes.json").write_text(json.dumps([{"metric": "Cost", "misses": ["q1"], "changes": [
            {"path": "formula", "value": "SUM(b)"}, {"path": "description", "value": "New."}]}]))
        out = self.acc("version", "--evals", str(ev), "--run", str(run), "--metric", "Cost", "--head-version", "1")
        meta = out["metadata"]
        self.assertEqual((out["version"], meta["description"], meta["definition"]["formula"],
                          meta["definition"]["examples"][0]["sql"]), (2, "New.", "SUM(b)", "SELECT\n1"))
        self.assertEqual(meta["definition"]["extensions"]["metrics_agent"],
                         {"commit": "c1", "card": {"source_id": "m:1", "gotchas": ["Note."]}})
        moved = self.acc("version", "--evals", str(ev), "--run", str(run), "--metric", "Cost", "--head-version", "3")
        self.assertEqual(moved["status"], "BLOCKED")

    def test_result_and_saved_texts_come_from_the_scores(self) -> None:
        from unittest import mock
        acc = __import__("accuracy")
        ev = self.tmp / "ev"
        for v in ("baseline", "v1"):
            (ev / "hillclimb" / v).mkdir(parents=True)
            (ev / "hillclimb" / v / "results.jsonl").write_text("{}\n")
        scores = {"baseline": {"line": "71% accuracy: 5 of 7", "n": 7, "pct": 71},
                  "v1": {"line": "100% accuracy: 7 of 7", "n": 7, "pct": 100}}
        compared = []
        result = {"accuracy": 100, "baseline": 29, "lift": 71, "outcome": "ahead", "questions": 7, "small_set": False,
                  "misses": [], "turned_around": [1, 2, 3, 4, 5], "lost": [], "left_out": 0, "all_right": True,
                  "lines": {"accuracy": "Accuracy: 100%.",
                            "before_after": "With column names only: 29%. With metrics: 100%.", "small_set": ""}}
        before_fix = {**result, "accuracy": 71, "all_right": False}
        with mock.patch.object(acc, "_score", lambda e, v: scores[v]), \
                mock.patch.object(acc, "_compare", lambda e, after: compared.append(after) or
                                  {"report": "card", "widget": "<div>card</div>",
                                   "result": before_fix if after == "baseline" else result}):
            ns = lambda **kw: __import__("argparse").Namespace(**{**dict(evals=str(ev), agent="job agent", firm="Acme",
                                                                         generated=False, widget=False), **kw})
            out = acc.cmd_result(ns())
            # The numbers the result is written from, and the score's lines a card shows as they are (the card after
            # the score, Desktop session at 102baf7b: its lines were the model's own); the banner is put as it is.
            self.assertIn("7 OUT OF 7 RIGHT", out["banner"])
            self.assertEqual(out["text"], "Accuracy: 100%.\nUp from 71% before the fix.")
            self.assertEqual((out["accuracy"], out["baseline"], out["outcome"], out["from"]), (100, 29, "ahead", 71))
            self.assertEqual(out["lines"]["fixed"], "Up from 71% before the fix.")
            self.assertEqual(out["lines"]["before_after"], "With column names only: 29%. With metrics: 100%.")
            # Before the fix is the first run's comparison, drawn first; the card is the latest run's, and a widget only
            # when asked for.
            self.assertEqual(compared, ["baseline", "v1"])
            self.assertNotIn("widget", out)
            self.assertEqual(acc.cmd_result(ns(widget=True))["widget"], "<div>card</div>")
            self.assertEqual(acc.cmd_result(ns(generated=True))["source"], acc.SOURCE)
            # Codex final round 5, PR 270 at 7592ae64 (2026-12-03), turn 10: run.md said to add `EVAL report`'s
            # compared_text on a test again, and the model wrote its own version above the card's lines ("Compared with
            # the first test, kept on this machine, questions 1, 2 and 6 now pass."). The result's text carries it.
            said = "Compared with the first test (4 Dec 02:22 UTC), kept on this machine.\nSince the first test, questions now right: 1, 2, 6. Now wrong: none."
            with mock.patch.object(acc, "report", return_value={"compared_text": said}):
                self.assertEqual(acc.cmd_result(ns())["text"], "Accuracy: 100%.\nUp from 71% before the fix.\n" + said)
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03): with its card drawn, the before and after was said again
        # in a line above the score; the result leaves it out where the card shows it
        with mock.patch.object(acc, "_score", lambda e, v: scores[v]), \
                mock.patch.object(acc, "_compare", lambda e, after: {"report": "card", "show_first": "Your agent got 7 of 7",
                                                                     "result": result}):
            self.assertEqual(acc.cmd_result(ns())["lines"]["before_after"], "")
        with mock.patch.object(acc, "_score", lambda e, v: scores[v]), \
                mock.patch.object(acc, "_compare", lambda e, after: compared.append(after) or
                                  {"report": "card", "widget": "<div>card</div>",
                                   "result": before_fix if after == "baseline" else result}):
            with mock.patch.object(acc, "_compare", lambda e, after: {"report": "card", "result": {
                    **result, "all_right": False, "accuracy": 86, "misses": [{"number": 3, "question": "Q?"}]}}):
                self.assertEqual(acc.cmd_result(ns())["banner"], "")  # no banner with a miss left
            # Audit #7 (2026-12-03): the summary of the first run scored 88% on every question, its comparison 86% with one
            # question left out; the line beside "Accuracy: 86%" said "Up from 88% before the fix". Each side is its
            # own run's comparison, and the word follows the sign.
            for first_pct, last_pct, line in ((88, 86, "Down from 88% before the fix."), (86, 86, "The same as before the fix."),
                                              (63, 86, "Up from 63% before the fix.")):
                with self.subTest(first=first_pct, last=last_pct), mock.patch.object(acc, "_score", lambda e, v: {
                        "line": "", "n": 8, "pct": 88}), mock.patch.object(acc, "_compare", lambda e, after: {"report": "card", "result": {
                            **result, "all_right": False, "accuracy": first_pct if after == "baseline" else last_pct}}):
                    got = acc.cmd_result(ns())
                    self.assertEqual((got["from"], got["to"], got["lines"]["fixed"]), (first_pct, last_pct, line))
            (ev / "state.json").write_text(json.dumps({"ids": {"agent_id": "agent_01a", "experiments": {
                "baseline": "experiment_01b", "v1": "experiment_01c"}}}))
            saved = acc.cmd_saved(__import__("argparse").Namespace(evals=str(ev), agent="job agent", workspace="WS",
                                                                     org="acme", origin="https://app.atlan.com",
                                                                     released=["Cost:2"], withdrawn=None))["text"]
            self.assertEqual(saved.splitlines(), ["Saved to WS:", "  job agent, with 7 questions and 2 rounds scored from 71% to 100%",
                                                  "  Cost version 2, released",
                                                  "See the scores in Atlan Trident: https://app.atlan.com/acme/registry/evals/experiments/agent/agent_01a?ws=all"])
            withdrawn = acc.cmd_saved(__import__("argparse").Namespace(evals=str(ev), agent="job agent", workspace="WS",
                                                                         org="acme", origin="https://app.atlan.com",
                                                                         released=None, withdrawn=["Cost:2"]))["text"]
            self.assertIn("  Cost version 2, withdrawn", withdrawn.splitlines())
            # Saved without an agent: the link is the last run's page, compared with the run before it.
            (ev / "state.json").write_text(json.dumps({"ids": {"experiments": {
                "baseline": "experiment_01b", "v1": "experiment_01c"}}}))
            bare = acc.cmd_saved(__import__("argparse").Namespace(evals=str(ev), agent="job agent", workspace="WS",
                                                                    org="acme", origin="https://app.atlan.com",
                                                                    released=None, withdrawn=None))["text"]
            self.assertEqual(bare.splitlines()[-1], "See the scores in Atlan Trident: "
                             "https://app.atlan.com/acme/registry/evals/experiments/experiment_01c?ws=all")
            (ev / "state.json").write_text(json.dumps({"ids": {}}))
            with self.assertRaises(acc.Blocked):
                acc.cmd_saved(__import__("argparse").Namespace(evals=str(ev), agent="job agent", workspace="WS",
                                                               org="acme", origin="https://app.atlan.com",
                                                               released=None, withdrawn=None))

    def test_link_names_the_agents_runs_and_the_last_run(self) -> None:
        ev = self.tmp / ".atlan-analytics" / "evals" / "saved"
        ev.mkdir(parents=True)
        (ev / "state.json").write_text(json.dumps({"ids": {"agent_id": "agent_01a", "experiments": {
            "baseline": "experiment_01b", "v1": "experiment_01c"}}}))
        res = self.check("link", "--evals", str(ev), "--org", "acme")
        base = "https://app.atlan.com/acme/registry/evals/experiments/agent/agent_01a"
        self.assertEqual((res["runs"], res["last_run"]), (base + "?ws=all", base + "/experiment_01c?ws=all"))
        # Without an agent, the runs list under All runs and the last run has its own page.
        (ev / "state.json").write_text(json.dumps({"ids": {"experiments": {
            "raw": "experiment_01a", "baseline": "experiment_01b"}}}))
        res = self.check("link", "--evals", str(ev), "--org", "acme")
        base = "https://app.atlan.com/acme/registry/evals/experiments"
        self.assertEqual((res["runs"], res["last_run"]),
                         (base + "?ws=all&mode=runs", base + "/experiment_01b?ws=all"))

    def test_a_set_loads_as_approved_and_drops_a_question_whose_sql_does_not_run(self) -> None:
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True)
        (sets / "finance.jsonl").write_text(
            '{"id": "m1", "question": "Total net revenue?", "sql": "SELECT 1", "tests": "Net Revenue", "note": "booked orders only"}\n'
            '{"question": "Refund rate?", "sql": "SELECT nope"}\n')
        staged = []
        real_gold, real_stage = check.gold_local, check.stage
        check.gold_local = lambda run, ev, recs: {"ran": [{"id": "m1", "rows": 1, "first": [9]}],
                                                     "failed": [{"id": "q2", "why": "did not run"}]}
        check.stage = lambda ev, slug: staged.append(slug)
        try:
            import argparse
            res = check.cmd_load(argparse.Namespace(project=str(self.tmp), file=str(sets / "finance.jsonl"), run=None))
        finally:
            check.gold_local, check.stage = real_gold, real_stage
        ev = Path(res["evals"])
        spec = json.loads((ev / "work" / "spec.json").read_text())
        self.assertEqual([(r["id"], r["review_status"]) for r in spec["records"]], [("m1", "approved")])
        self.assertEqual((res["questions"], res["dropped"][0]["id"], staged, res["generated"]), (1, "q2", ["finance"], False))
        self.assertEqual(json.loads((ev / "work" / "selection.json").read_text())[0]["metric"], "Net Revenue")

    def test_the_only_set_is_one_written_for_this_agent_so_it_loads_without_a_question(self) -> None:
        # "Check how accurate it is" was picked, then "Which questions?" offered the one set written for it (2026-11-26).
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True)
        (sets / "revenue.jsonl").write_text('{"question": "Q?", "sql": "SELECT 1", "generated": true}\n')
        res = self.check("start", "--project", str(self.tmp))
        self.assertNotIn("ask", res)
        self.assertEqual((res["next"], res["load"]), ("load", str(sets / "revenue.jsonl")))
        # Beside a set the person brought, they choose.
        (sets / "finance.jsonl").write_text('{"question": "Q?", "sql": "SELECT 1"}\n')
        self.assertIn("ask", self.check("start", "--project", str(self.tmp)))

    def test_written_questions_wait_for_the_persons_yes_and_a_picked_set_runs(self) -> None:
        # Desktop session, PR 270 at 102baf7b (2026-12-03): load said run_now, so written questions ran with their
        # question never asked. A set the person brought and picked runs: the pick is the yes.
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True)
        (sets / "revenue.jsonl").write_text('{"id": "m1", "question": "Total net revenue?", "sql": "SELECT 1", "generated": true}\n')
        (sets / "finance.jsonl").write_text('{"id": "m1", "question": "Total net revenue?", "sql": "SELECT 1"}\n')
        import argparse
        real_gold, real_stage = check.gold_local, check.stage
        check.gold_local = lambda run, ev, recs: {"ran": [{"id": "m1", "rows": 1, "first": [9]}], "failed": []}
        check.stage = lambda ev, slug: None
        try:
            load = lambda name: check.cmd_load(argparse.Namespace(project=str(self.tmp), file=str(sets / name), run=None))  # noqa: E731
            written = load("revenue.jsonl")
            self.assertFalse(written["confirmed"])
            self.assertIn("CHECK show", written["next"])
            self.assertNotIn("run_now", written)
            self.assertTrue(load("finance.jsonl")["confirmed"], "a set the person brought runs once they pick it")
        finally:
            check.gold_local, check.stage = real_gold, real_stage

    def job(self, **fields) -> None:
        """The toolkit's job in this working folder, holding this run, as the demo's job file records it."""
        (self.tmp / ".atlan-analytics").mkdir(parents=True, exist_ok=True)
        (self.tmp / ".atlan-analytics" / "demo-job.json").write_text(json.dumps(
            {"name": "demo", "flow": "flow.json", "run_dir": str(self.run.resolve()), **fields}))

    def load_written(self, written: bool = True) -> dict:
        """CHECK load on a set written for this agent (or, not written, one the person brought), its known answer worked
        out without a database."""
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True, exist_ok=True)
        (sets / "revenue.jsonl").write_text('{"id": "m1", "question": "Total net revenue?", "sql": "SELECT 1"'
                                            + (', "generated": true' if written else '') + '}\n')
        import argparse
        real = check.gold_local, check.stage, check.page_url
        check.gold_local = lambda run, ev, recs: {"ran": [{"id": "m1", "rows": 1, "first": [9]}], "failed": []}
        check.stage, check.page_url = (lambda ev, slug: None), (lambda run: None)
        try:
            return check.cmd_load(argparse.Namespace(project=str(self.tmp), file=str(sets / "revenue.jsonl"), run=None))
        finally:
            check.gold_local, check.stage, check.page_url = real

    def test_the_sets_question_is_worded_once_as_accuracy_check_words_it(self) -> None:
        # Audit #17 (2026-12-03): SCOPE emit asked "Test them / Not now", CHECK show "Test them / Edit questions / Skip for
        # now". Skills can't import each other, so scope.py keeps a copy, held equal here.
        sys.path.insert(0, str(SCOPE.parent))
        import scope
        for n in (1, 8):
            self.assertEqual(scope.test_ask(n), check.run_ask(n), n)

    def test_with_a_callers_job_the_written_set_carries_no_question_of_its_own(self) -> None:
        # Audit #17 (2026-12-03): the demo's own card (demo.check.run_set) asks the set's question; emit asking it too put
        # it to the person twice.
        gen = Path(self.scope("inputs", "--project", str(self.tmp))["gen"])
        (gen / "work").mkdir(parents=True, exist_ok=True)
        (gen / "work" / "spec.json").write_text(json.dumps({"records": [
            {"id": "m1", "question": "Total net revenue?", "golden_sql": "SELECT 1", "review_status": "approved"}]}))
        (gen / "work" / "selection.json").write_text(json.dumps([{"id": "m1", "metric": "Net Revenue", "from": "dashboard tile"}]))
        self.job(flow=str(ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json"), check_started=True)
        res = self.scope("emit", "--gen", str(gen), "--name", "revenue")
        self.assertEqual(res["status"], "ok")
        self.assertNotIn("ask", res)
        self.assertNotIn("relay", res)
        # Validation of PR 270 at bfa8f098 (2026-12-03), r14-r15: emit sent the model to the job's state, which named the
        # card after an answer (no check had loaded the set), and CHECK load was skipped. The way on is the check's own.
        self.assertNotIn("job state", res["next"])
        self.assertTrue(res["next"].startswith(f"CHECK load --project <project> --file {res['set']}"), res["next"])
        self.assertIn("then CHECK show, then the job's demo.check.run_set card", res["next"])
        self.assertNotIn("show_first", res, "the chip's lines ride in the set's card, which CHECK load and show compose")
        # CHECK load records the chip's lines even when emit drew them, so CHECK show's ask carries them.
        import argparse
        real = check.gold_local, check.stage, check.page_url
        check.gold_local = lambda run, ev, recs: {"ran": [{"id": "m1", "rows": 1, "first": [9]}], "failed": []}
        check.stage, check.page_url = (lambda ev, slug: None), (lambda run: None)
        try:
            loaded = check.cmd_load(argparse.Namespace(project=str(self.tmp), file=res["set"], run=None))
        finally:
            check.gold_local, check.stage, check.page_url = real
        self.assertTrue(self.check("show", "--evals", loaded["evals"])["ask"].get("text"), "the chip reaches the set's card")
        # Walk at 75db274a (2026-12-04): its side_view said to show `show_first`, which the result had moved to the card
        self.assertNotIn("show_first", loaded)
        self.assertNotIn("side_view", loaded, "no instruction about a block the result does not carry")

    def test_in_a_jobs_folder_a_written_set_waits_for_test_on_the_jobs_card(self) -> None:
        # The owner, 2026-12-03 (audit #1): after "Check how accurate it is", the written set is shown and one question,
        # "Test your agent on these 8 questions?", asks before anything runs, on the job's own card. Picking the check
        # is not the yes; CHECK load names that card, and CHECK confirm accepts only the Test recorded there.
        flow = str(ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json")
        self.job(flow=flow, check_started=True, picks={"demo.ask.after_answer": "check"})
        res = self.load_written()
        self.assertFalse(res["confirmed"])
        self.assertNotIn("run_now", res)
        self.assertIn("CHECK show", res["next"])
        self.assertIn("question get demo.check.run_set --options -", res["next"])
        self.assertNotIn("tasks", res, "in a job's folder the list is the job's tracker")
        self.assertIn("`job state`", res["relay"])
        refused = self.check("confirm", "--evals", res["evals"])
        self.assertEqual(refused["status"], "BLOCKED")
        self.assertIn("demo.check.run_set", refused["reason"])
        self.job(flow=flow, check_started=True, check_picked="demo.check.run_set.test")
        confirmed = self.check("confirm", "--evals", res["evals"])
        self.assertTrue(confirmed["confirmed"], confirmed)
        self.assertTrue(check.confirmed(check.pathlib.Path(res["evals"])), "EVAL todo and collect accept the set")

    def test_the_demos_pick_of_its_existing_questions_is_a_yes_confirm_accepts(self) -> None:
        # The owner, 2026-12-07: "use the existing questions or generate from scratch?" is the one question before the
        # sample's set loads, so picking the existing ones is the yes; another pick (or none) is not.
        flow = str(ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json")
        self.job(flow=flow, check_started=True, check_picked="demo.check.pick_set.new")
        res = self.load_written()
        self.assertEqual(self.check("confirm", "--evals", res["evals"])["status"], "BLOCKED", "writing new ones is no yes")
        self.job(flow=flow, check_started=True, check_picked="demo.check.pick_set.existing")
        self.assertTrue(self.check("confirm", "--evals", res["evals"])["confirmed"])

    def test_edit_and_drop_then_the_card_then_test_runs_the_changed_set_and_a_reload_keeps_the_drop(self) -> None:
        # Audit #9, the walk on Fixit (2026-12-03): Edit questions on the set's card, then CHECK edit and drop, CHECK show,
        # the card again, Test, CHECK confirm and EVAL todo must each be accepted, on the changed set; a load of the
        # same set again must not bring a dropped question back.
        sys.path.insert(0, str(check.BUILD))
        import argparse
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True, exist_ok=True)
        (sets / "revenue.jsonl").write_text("".join(json.dumps({"id": i, "question": f"Question {i}?", "sql": f"SELECT {n}",
                                                                "generated": True}) + "\n" for n, i in enumerate("abc", 1)))
        flow = str(ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json")
        self.job(flow=flow, check_started=True)

        def gold(run, ev, recs):
            for r in recs:
                check.dump(ev / "eval" / "gold" / f"{r['id']}.json", {"columns": ["n"], "rows": [[1]]})
            return {"ran": [{"id": r["id"], "rows": 1, "first": [1]} for r in recs], "failed": []}
        real = check.gold_local, check.page_url
        check.gold_local, check.page_url = gold, (lambda run: None)
        try:
            load = lambda: check.cmd_load(argparse.Namespace(project=str(self.tmp), file=str(sets / "revenue.jsonl"), run=None))  # noqa: E731
            ev = load()["evals"]
            self.job(flow=flow, check_started=True)   # Edit questions: the yes is not given
            self.assertEqual(self.check("edit", "--evals", ev, "--question", "1", "--text", "What was question a?")["status"], "ok")
            # Walk at 75db274a (2026-12-04): the wording comes on stdin, as every text the model copies does
            edited = subprocess.run([sys.executable, str(CHECK), "edit", "--evals", ev, "--question", "2", "--text", "-"],
                                    input="What did $1,272.60 buy in question b?\n", capture_output=True, text=True)
            self.assertEqual(json.loads(edited.stdout)["status"], "ok", edited.stdout)
            self.assertIn("What did $1,272.60 buy in question b?", (Path(ev) / "work" / "spec.json").read_text())
            dropped = self.check("drop", "--evals", ev, "--questions", "3")
            self.assertEqual(dropped["questions"], 2)
            # Validation of PR 270 at bfa8f098 (2026-12-03): edit and drop named no way on.
            self.assertIn("question get demo.check.run_set", dropped["next"])
            shown = self.check("show", "--evals", ev)
            self.assertEqual(shown["ask"]["question"], "Test your agent on these 2 questions?")
            # Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): show_first's table was saved to a file and never shown,
            # and the card asked about 8 questions the person never saw. The card's own text lists them, as edited, one
            # plain line each with no known answer; the table keeps those.
            listed = [x for x in shown["ask"]["text"].splitlines() if re.match(r"\d+\. ", x)]
            self.assertEqual(len(listed), 2, shown["ask"]["text"])
            self.assertTrue(listed[0].startswith("1. What was question a?"), listed[0])
            self.assertTrue(listed[1].startswith("2. What did $1,272.60 buy in question b?"), listed[1])
            self.assertNotIn("|", shown["ask"]["text"])
            self.assertNotIn("Known answer", shown["ask"]["text"])
            self.assertEqual(self.check("confirm", "--evals", ev)["status"], "BLOCKED", "Edit is no yes")
            self.job(flow=flow, check_started=True, check_picked="demo.check.run_set.test")   # Test on the card again
            self.assertTrue(self.check("confirm", "--evals", ev)["confirmed"])
            todo = self.harness("todo", "--dir", ev, "--variant", "baseline")
            self.assertEqual(sorted(x.get("id") or x.get("case_id") for x in todo["todo"]), ["a", "b"])
            again = load()
            self.assertEqual(again["questions"], 2, "a reload keeps the question the person dropped out")
        finally:
            check.gold_local, check.page_url = real

    def test_a_second_check_of_the_same_set_goes_through_the_card_again(self) -> None:
        # Audit #10 (2026-12-03): a second "Check how accurate it is" in the same session loaded the set written for the
        # first, with the yes eval-generation recorded beside it, and ran it with no question. In a job's folder the card
        # asks every time, and offers new questions beside a set already scored.
        flow = str(ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json")
        self.job(flow=flow, check_started=True, check_picked="demo.check.run_set.test")
        first = self.load_written()
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        (sets / "revenue.confirmed.json").write_text(json.dumps({"set_key": check.set_key(
            sets / "revenue.jsonl", [json.loads(l) for l in (sets / "revenue.jsonl").read_text().splitlines()])}))
        scored = Path(first["evals"]) / "hillclimb" / "baseline"
        scored.mkdir(parents=True)
        (scored / "results.jsonl").write_text(json.dumps({"prompt_id": "m1", "rep": 0, "prompt": "Total net revenue?", "tags": [],
                                                          "grade": {"pass": 1, "exec_ok": 1}, "class": "pass",
                                                          "ts": "2026-11-16T10:00:00+00:00", "isolation": "verified"}) + "\n")
        self.job(flow=flow, check_started=True)
        second = self.load_written()
        self.assertFalse(second["confirmed"])
        self.assertIn("demo.check.run_set", second["next"])
        labels = [o["label"] for o in self.check("show", "--evals", second["evals"])["ask"]["options"]]
        self.assertEqual(labels, ["Test it (Recommended)", "Edit the question", "Write 1 new question", "Skip for now"])
        flow_options = {o["id"] for o in json.loads(Path(flow).read_text())["questions"]["demo.check.run_set"]["options"]}
        self.assertIn("new", flow_options)
        self.assertTrue(self.load_written(written=False)["confirmed"], "a brought set still runs once picked")

    def test_every_side_view_line_a_check_result_returns_names_only_flags_its_command_takes(self) -> None:
        # Audit #2 (2026-12-03): CHECK load's chip said "run this again with `--widget`" and "put the lines above in the
        # next native question's text"; check.py load takes no --widget, and the set's question is a card CHECK show
        # composes. The chip's lines now ride in CHECK show's ask (its text), and no side-view line names a flag its
        # command does not take.
        import re
        def flags(command):
            out = subprocess.run([sys.executable, str(CHECK), command, "--help"], capture_output=True, text=True).stdout
            return set(re.findall(r"--[a-z][a-z-]*", out))
        def side_views(value):
            if isinstance(value, dict):   # a result's side_view field: each instruction, as its own line read
                return [x for k, v in value.items() for x in
                        (["side view: " + json.dumps(i) for i in (v if isinstance(v, list) else [v])] if k == "side_view"
                         else side_views(v))]
            if isinstance(value, list):
                return [x for v in value for x in side_views(v)]
            return [l for l in str(value).splitlines() if l.startswith("side view: ")]
        results = {"start": self.check("start", "--project", str(self.tmp))}
        written = self.load_written()
        self.assertNotIn("show_first", written, "a written set's chip rides in its question, which CHECK show composes")
        shown = self.check("show", "--evals", written["evals"])
        self.assertTrue(shown["ask"]["text"].strip(), "the chip's lines are the question's text")
        self.assertNotIn("side view", shown["ask"]["text"])
        results["show"] = shown
        results["load"] = self.load_written(written=False)   # a set the person brought runs: its chip is handed over
        lines = [(command, line) for command, res in results.items() for line in side_views(res)]
        self.assertTrue(lines, "no side-view line to check")
        for command, line in lines:
            with self.subTest(command=command, line=line[:80]):
                self.assertLessEqual(set(re.findall(r"`(--[a-z][a-z-]*)`", line)), flags(command))

    def test_the_set_runs_only_after_its_question_is_asked_and_answered_yes(self) -> None:
        # The same session: CHECK show returned ask, and the model started the answering agents without asking it.
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        import shutil
        shutil.rmtree(ev / "hillclimb")   # loaded, not scored yet
        shown = self.check("show", "--evals", str(ev))
        self.assertEqual(shown["ask"]["question"], "Test your agent on these 3 questions?")
        self.assertIn("Run nothing until they pick", shown["relay"])
        self.assertIn("CHECK confirm", shown["next"])
        for args in (("todo", "--dir", str(ev), "--variant", "baseline"),
                     ("collect", "--dir", str(ev), "--run", str(self.run), "--via", "local", "--wait", "0")):
            refused = self.harness(*args)
            self.assertEqual(refused["status"], "BLOCKED", args[0])
            self.assertIn("check.py confirm", refused["fix"])
        self.assertTrue(self.check("confirm", "--evals", str(ev))["confirmed"])
        self.assertEqual(len(self.harness("todo", "--dir", str(ev), "--variant", "baseline")["todo"]), 3)
        self.assertNotIn("ask", self.check("show", "--evals", str(ev)))
        # A change to the set takes the yes back: the person said yes to the set as it stood.
        self.check("drop", "--evals", str(ev), "--questions", "3")
        self.assertIn("ask", self.check("show", "--evals", str(ev)))

    def test_the_questions_are_handed_over_to_show_before_their_question(self) -> None:
        # Desktop session, PR 270 at 1d64d777 (2026-12-03): CHECK show returned the table beside `ask` and a relay saying
        # to ask it "as the next thing the person sees"; the person saw "Test your agent on these 8 questions?" and
        # never the questions.
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        import shutil
        shutil.rmtree(ev / "hillclimb")
        shown = self.check("show", "--evals", str(ev))
        self.assertTrue(shown["show_first"].startswith("3 questions to test your agent on."))
        self.assertIn(shown["table"], shown["show_first"])
        self.assertIn("Show `show_first` as it is", shown["relay"])
        self.assertLess(shown["relay"].index("show_first"), shown["relay"].index("ask `ask`"))
        self.assertNotIn("next thing the person sees", shown["relay"])
        self.assertIn("Write no line of your own about the questions", shown["relay"])
        self.check("confirm", "--evals", str(ev))
        self.assertNotIn("show_first", self.check("show", "--evals", str(ev)), "a set they said yes to is not shown again")

    def test_a_warehouse_run_is_found_by_name_and_says_its_sql_runs_in_the_host(self) -> None:
        wh = self.warehouse_run()
        several = self.check("start", "--project", str(self.tmp))
        self.assertEqual(several["status"], "BLOCKED")
        self.assertIn(".atlan-analytics/support-tickets", several["reason"])
        res = self.check("start", "--project", str(self.tmp), "--run", str(wh))
        self.assertEqual((res["run"], res["execution"]["via"], res["execution"]["dialect"],
                          res["execution"]["warehouse"]["tool"]), (str(wh), "host", "snowflake", "mcp__wh__sql_exec_tool"))
        self.assertEqual(self.check("start", "--project", str(self.tmp), "--run", str(self.run))["execution"],
                         {"via": "local", "kind": "sqlite", "tables": ["s.orders"]})
        # The raw-source pass is told which tables to work from: the ones the run's metrics read.
        self.assertEqual(res["execution"]["tables"], ["L.Z.TICKET"])
        self.assertEqual(self.check("start", "--project", str(self.tmp), "--run", str(self.tmp / "nope"))["status"], "BLOCKED")
        # Eval files never go inside the run that answering agents read.
        inside = self.check("start", "--project", str(wh), "--run", str(wh))
        self.assertEqual(inside["status"], "BLOCKED")
        self.assertIn(str(self.tmp.resolve()), inside["reason"])

    def test_inputs_takes_a_named_warehouse_run_its_engine_folder_and_a_given_use_case(self) -> None:
        wh = self.warehouse_run(".atlan-metrics", "sales-pipeline")
        self.assertEqual(self.scope("inputs", "--project", str(self.tmp), "--run", str(wh))["status"], "BLOCKED")
        res = self.scope("inputs", "--project", str(self.tmp), "--run", str(wh), "--use-case", "Support agent: ticket volume")
        self.assertEqual((res["status"], res["pool"], res["dialect"], res["use_case"]["purpose"]),
                         ("ok", 1, "snowflake", "Support agent: ticket volume"))
        scope = json.loads((Path(res["gen"]) / "scope.json").read_text())
        self.assertEqual(scope["pool"]["h-tix"]["metrics"], ["tickets"])

    def test_a_warehouse_set_accepts_only_its_assigned_result_files(self) -> None:
        wh = self.warehouse_run()
        sets = self.tmp / ".atlan-analytics" / "evals" / "sets"
        sets.mkdir(parents=True)
        (sets / "support.jsonl").write_text(
            '{"id": "a", "question": "How many tickets?", "sql": "select count(*) as n\\nfrom t;", "tests": "Tickets"}\n'
            '{"id": "b", "question": "How many open?", "sql": "select count(*) from t where open"}\n'
            '{"id": "c", "question": "By week?", "sql": "select wk, count(*) from t group by 1"}\n'
            '{"id": "d", "question": "Reopens?", "sql": "select count(*) from reopens"}\n')
        res = self.check("load", "--project", str(self.tmp), "--run", str(wh), "--file", str(sets / "support.jsonl"))
        self.assertEqual((res["status"], res["execution"]["via"], [p["id"] for p in res["pending"]]),
                         ("pending_gold", "host", ["a", "b", "c", "d"]))
        ev = Path(res["evals"])
        self.assertEqual(Path(res["pending"][0]["sql_file"]).read_text(), "select count(*) as n\nfrom t;\n")
        self.assertFalse((ev / "work" / "spec.json").exists())
        snow = lambda cols, rows: json.dumps({"query_id": "q", "result_set": {  # noqa: E731
            **({"data": rows} if rows else {}),
            "resultSetMetaData": {"numRows": len(rows), "partitionInfo": [{"rowCount": len(rows)}],
                                  "rowType": [{"name": c} for c in cols]}}})
        inbox = [Path(p["result_file"]) for p in res["pending"]]
        inbox[0].parent.mkdir(parents=True, exist_ok=True)
        inbox[0].write_text(snow(["N"], [["42"]]))
        inbox[1].write_text(snow(["C"], []))
        inbox[3].write_text(json.dumps({"error": "SQL compilation error"}))
        stuck = self.check("gold", "--evals", str(ev))
        self.assertEqual(stuck["status"], "BLOCKED")
        self.assertIn("c:", stuck["reason"])
        inbox[2].write_text(snow(["WK", "C"], [["w1", "3"], ["w2", "5"]]))
        real_stage = check.stage
        check.stage = lambda ev, slug: None
        try:
            import argparse
            done = check.cmd_gold(argparse.Namespace(evals=str(ev), allow_missing=False))
        finally:
            check.stage = real_stage
        self.assertEqual((done["status"], done["questions"], sorted((d["id"], d["why"]) for d in done["dropped"])),
                         ("ok", 2, [("b", "returned nothing"), ("d", "SQL compilation error")]))
        gold = json.loads((ev / "eval" / "gold" / "a.json").read_text())
        self.assertEqual((gold["columns"], gold["rows"], gold["source"]), (["N"], [["42"]], "file"))
        self.assertEqual(json.loads((ev / "eval" / "gold" / "c.json").read_text())["rows"], [["w1", "3"], ["w2", "5"]])
        self.assertEqual([r["id"] for r in json.loads((ev / "work" / "spec.json").read_text())["records"]], ["a", "c"])
        self.assertEqual(self.check("gold", "--evals", str(ev))["status"], "BLOCKED")  # already set up

    def test_snowflake_results_grade_only_when_complete(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        import analytics_eval as harness
        snow = {"result_set": {"data": [["a", "10"]], "resultSetMetaData": {
            "numRows": 1, "partitionInfo": [{"rowCount": 1}], "rowType": [{"name": "K"}, {"name": "V"}]}}}
        self.assertEqual(harness.grade(snow, {"columns": ["k", "v"], "rows": [["a", 10]]}, "select 1")["class"], "pass")
        paged = {"result_set": {"data": [["a", "10"]], "resultSetMetaData": {
            "numRows": 900, "partitionInfo": [{}, {}], "rowType": [{"name": "K"}, {"name": "V"}]}}}
        self.assertEqual(harness.grade(paged, snow, "select 1")["class"], "incomplete")

    def test_warehouse_exports_distinguish_query_errors_from_unrelated_data(self) -> None:
        import analytics_eval as harness

        status = {"status": {"state": "FAILED", "error": {"message": "SQL failed"}}}
        self.assertIn("error", harness.saved_query_result(status))
        with self.assertRaises(harness.Blocked):
            harness.saved_query_result([{"role": "assistant", "content": "a message"}])
        with self.assertRaises(harness.Blocked):
            harness.saved_query_result({"result_file": "unrelated.json"})
        rows = {"columns": ["n"], "rows": [[1]]}
        wrapped = {"content": [{"type": "text", "text": json.dumps(rows)}], "has_more": True}
        self.assertTrue(harness.saved_query_result(wrapped)["truncated"])

    def test_a_trusted_result_that_is_a_long_list_cannot_anchor_a_question(self) -> None:
        self.assertIsNone(check._keep({"rows": [[1]] * check.MAX_ROWS}))
        self.assertIn("a list too long", check._keep({"rows": [[1]] * (check.MAX_ROWS + 1)}))

    def scored_check(self) -> Path:
        """An eval folder with three questions, a baseline run and a later run."""
        import analytics_eval as harness
        ev = self.tmp / ".atlan-analytics" / "evals" / self.run.name
        records = [{"id": i, "question": f"Question {i}?", "question_spec": "", "golden_sql": f"SELECT {n}",
                    "review_status": "approved", "provenance": {"source": "eval set finance"}, "modes": []}
                   for n, i in enumerate(("a", "b", "c"), 1)]
        check.dump(ev / "work" / "spec.json", {"name": "finance", "records": records})
        check.dump(ev / "work" / "selection.json", [{"id": r["id"], "metric": "Net Revenue", "expected": ["June", 10]}
                                                    for r in records])
        for r in records:
            check.dump(ev / "eval" / "gold" / f"{r['id']}.json", {"columns": ["n"], "rows": [[1]]})
        check.stage(ev, "finance")
        for variant, passed in (("baseline", {"a": 1, "b": 0, "c": 1}), ("v1", {"a": 1, "b": 1, "c": 0})):
            vd = harness.Proj(str(ev)).vdir(variant)
            (vd / "results.jsonl").write_text("".join(json.dumps({
                "prompt_id": i, "rep": 0, "prompt": f"Question {i}?", "tags": [], "grade": {"pass": p, "exec_ok": 1},
                "class": "pass" if p else "wrong_result", "reason": "single value differs", "ts": "2026-11-16T10:00:00+00:00",
                "isolation": "verified"}) + "\n" for i, p in passed.items()))
            check.dump(vd / "results" / "c_rep0.agent.json", {"columns": ["m", "n"], "rows": [["June", 12]]})
        return ev

    def test_the_result_names_its_card_by_outcome_with_the_misses_and_where_the_set_came_from(self) -> None:
        # Audit #5 and #8 (2026-12-03): ACC result gave no `next`, so the demo's card after a score with misses was the
        # model's to choose and assemble (the misses and the reply line), and `generated` was a flag to remember.
        sys.path.insert(0, str(check.BUILD))
        import analytics_eval as harness
        ev = self.scored_check()
        raw = harness.Proj(str(ev)).vdir("raw")
        (raw / "results.jsonl").write_text("".join(json.dumps({
            "prompt_id": i, "rep": 0, "prompt": f"Question {i}?", "tags": [], "grade": {"pass": 0, "exec_ok": 1},
            "class": "wrong_result", "ts": "2026-11-16T10:00:00+00:00", "isolation": "verified"}) + "\n" for i in "abc"))
        self.job(flow=str(ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json"))
        res = self.acc("result", "--evals", str(ev))
        self.assertEqual((res["next"]["kind"], res["next"]["run"]), ("question", "demo.check.score"))
        self.assertIn("3. Question c?", res["misses_text"])
        self.assertTrue(res["score_text"].startswith(res["text"]))
        self.assertIn(res["misses_text"], res["score_text"])
        self.assertTrue(res["score_text"].endswith(res["reply_line"]))
        self.assertEqual(res["source"], "", "a set the person brought says nothing of where it came from")
        spec = json.loads((ev / "work" / "spec.json").read_text())
        (ev / "work" / "spec.json").write_text(json.dumps({**spec, "generated": True}))
        self.assertEqual(self.acc("result", "--evals", str(ev))["source"], __import__("accuracy").SOURCE,
                         "a written set says so without a flag")
        v1 = harness.Proj(str(ev)).vdir("v1")
        (v1 / "results.jsonl").write_text((v1 / "results.jsonl").read_text().replace('"pass": 0', '"pass": 1')
                                          .replace('"wrong_result"', '"pass"'))
        right = self.acc("result", "--evals", str(ev))
        self.assertEqual((right["next"]["run"], right["misses_text"], right["reply_line"]), ("demo.check.after_score", "", ""))
        (self.tmp / ".atlan-analytics" / "demo-job.json").unlink()
        self.assertEqual(self.acc("result", "--evals", str(ev))["next"]["kind"], "command", "with no job, CHECK next")

    def test_a_score_already_answered_is_not_named_again(self) -> None:
        # Walk at 75db274a (2026-12-04): after "keep" on the score, ACC result, run again for the next card's lines, named
        # the score card once more. The job's pick since the latest run decides: the card after the score, then the job.
        sys.path.insert(0, str(check.BUILD))
        import analytics_eval as harness
        ev = self.scored_check()
        raw = harness.Proj(str(ev)).vdir("raw")
        (raw / "results.jsonl").write_text("".join(json.dumps({
            "prompt_id": i, "rep": 0, "prompt": f"Question {i}?", "tags": [], "grade": {"pass": 0, "exec_ok": 1},
            "class": "wrong_result", "ts": "2026-11-16T10:00:00+00:00", "isolation": "verified"}) + "\n" for i in "abc"))
        flow = str(ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json")
        self.job(flow=flow)
        first = self.acc("result", "--evals", str(ev))
        self.assertEqual(first["next"]["run"], "demo.check.score")
        self.assertEqual(json.loads((ev / "result.json").read_text())["text"], first["text"], "the result is kept as a file")
        # The score card asks with buttons (2026-12-07): its lines carry no "Reply fix" line.
        self.assertTrue(first["score_lines"].startswith(first["text"]))
        self.assertNotIn("Reply", first["score_lines"])
        self.assertEqual(first["reply_line"], "", "the card's buttons ask in its place")
        later = __import__("time").time() + 5
        self.job(flow=flow, picks={"demo.check.score": "keep"}, picked_at={"demo.check.score": later})
        kept = self.acc("result", "--evals", str(ev))["next"]
        self.assertEqual(kept["run"], "demo.check.after_score")
        self.assertIn(f"--options {ev / 'result.json'}", kept["say"])
        self.job(flow=flow, picks={"demo.check.score": "keep", "demo.check.after_score": "done"},
                 picked_at={"demo.check.score": later, "demo.check.after_score": later + 1})
        self.assertEqual(self.acc("result", "--evals", str(ev))["next"]["run"], "job state")

    def harness(self, *args) -> dict:
        out = subprocess.run([sys.executable, str(check.HARNESS), *args], capture_output=True, text=True)
        return json.loads(out.stdout)

    def test_check_and_retests_cannot_reuse_receipts_in_another_workspace(self) -> None:
        ev = self.scored_check()
        init = ("init", "--dir", ev, "--workspace-id")
        self.assertEqual(self.harness(*init, "workspace_one")["status"], "ok")
        send = ("publish", "--dir", ev, "--variant")
        self.assertEqual(self.harness(*send, "baseline")["workspace_id"], "workspace_one")
        ack = self.harness("publish-ack", "--dir", ev, "--variant", "baseline", "--step", "scorer", "--ids", "scorer_one")
        self.assertEqual(ack["status"], "ok")
        before = (ev / "state.json").read_bytes()
        for args in ((*init, "workspace_two", "--agent-id", "agent_two"), (*send, "v1", "--workspace", "workspace_two")):
            refused = self.harness(*args)
            self.assertEqual(refused["status"], "BLOCKED")
            self.assertNotIn("calls", refused)
            self.assertEqual((ev / "state.json").read_bytes(), before)
        self.assertEqual(self.harness(*init, "workspace_one")["status"], "ok")
        self.assertEqual(self.harness(*send, "baseline")["step"], "dataset")

    def test_dataset_only_resend_keeps_the_first_workspace(self) -> None:
        ev = self.scored_check()
        send = ("publish", "--dir", ev, "--variant", "baseline", "--dataset-only", "--workspace")
        first = self.harness(*send, "workspace_one")
        self.assertEqual(first["step"], "scorer")
        pending = ev / "hillclimb" / "baseline" / "publish.json"
        before = pending.read_bytes()
        refused = self.harness(*send, "workspace_two", "--resend")
        self.assertEqual(refused["status"], "BLOCKED")
        self.assertNotIn("calls", refused)
        self.assertEqual(pending.read_bytes(), before)
        self.assertEqual(self.harness(*send, "workspace_one", "--resend")["calls"], first["calls"])

    def test_legacy_save_with_unknown_or_conflicting_destination_stops_before_writes(self) -> None:
        ev = self.scored_check()
        for ids in ({"scorer_id": "scorer_previous"},
                    {"workspace_id": "workspace_one", "eval_workspace_id": "workspace_two"}):
            check.dump(ev / "state.json", {"ids": ids})
            result = self.harness("publish", "--dir", ev, "--variant", "baseline", "--workspace", "workspace_one")
            self.assertEqual(result["status"], "BLOCKED")
            self.assertNotIn("calls", result)

    def test_a_miss_reads_its_values_as_the_answer_card_does(self) -> None:
        # Validation of PR 270 at bfa8f098 (2026-12-03), r42: "Expected Sprout, 0.56797583081571. Got 0.7777777777777778."
        sys.path.insert(0, str(check.BUILD))
        import analytics_eval as harness
        self.assertEqual(harness._short(["Sprout", 0.56797583081571]), "Sprout, 0.568")
        self.assertEqual(harness._short([0.7777777777777778, 1234567, None]), "0.778, 1,234,567, none")

    def test_a_demos_miss_names_no_metric_and_reads_a_list_by_its_size(self) -> None:
        # The owner's Desktop session on 6f8b1df9 (2026-12-07): "Tests Gross Margin. Expected Buttercup Vale Bus Shelter,
        # 8,512. Got P01, 0.0429." named what the house word means and read as two unrelated values. In a demo's own set
        # no metric is named; a list reads as its size and first row, never its column names.
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        spec = json.loads((ev / "work" / "spec.json").read_text())
        check.dump(ev / "work" / "spec.json", {**spec, "name": "demo-check"})
        vd = ev / "hillclimb" / "v1"
        check.dump(vd / "results" / "c_rep0.agent.json", {"columns": ["project_id", "waste"],
                                                          "rows": [["P01", 0.0429], ["P02", 0.01], ["P03", 0.2]]})
        check.dump(vd / "results" / "c_rep0.gold.json", {"columns": ["PROJECT_NAME", "GROSS_MARGIN"],
                                                         "rows": [["Buttercup Vale Bus Shelter", 8512], ["Hammerton", 1]]})
        (ev / "why.json").write_text(json.dumps({"c": {"why": "Unknown term", "detail": "Offcut is the team's word."}}))
        text = self.harness("report", "--dir", str(ev), "--why", "why.json")["misses_text"]
        self.assertIn("Term it didn't know (1)", text)
        self.assertIn("Expected 2 rows, the first June, 10. Got 3 rows, the first P01, 0.0429.", text)
        self.assertNotIn("Tests ", text)
        self.assertNotIn("Net Revenue", text, "the metric it tests")
        self.assertNotIn("GROSS_MARGIN", text, "a column name can name it too")

    def test_every_run_gets_the_same_report_naming_the_run_it_is_compared_with(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        (ev / "why.json").write_text(json.dumps({"c": {"why": "Different filter", "detail": "It counted another month."}}))
        rep = self.harness("report", "--dir", str(ev), "--why", "why.json")
        text = rep["report"]
        self.assertIn("test 2 of 2", text)
        self.assertIn("Tests on these questions", text)
        self.assertIn("Compared with the first test (16 Nov 10:00 UTC), kept on this machine.", text)
        self.assertIn("Since the first test, questions now right: 2. Now wrong: 3.", text)
        self.assertIn("Different filter (1)\n  3. Question c?\n     Tests Net Revenue. Expected June, 10. Got June, 12.\n     Why: It counted another month.", text)
        self.assertEqual((rep["misses"], rep["unexplained"]), ([3], []))
        first = self.harness("report", "--dir", str(ev), "--variant", "baseline")
        self.assertIn("test 1 of 2", first["report"])
        self.assertNotIn("Compared with", first["report"])
        self.assertIn("Not yet explained (1)\n  2. Question b?", first["report"])  # the same number in every run
        self.assertEqual(first["unexplained"], ["b"])

    def test_start_lists_earlier_checks_only_for_a_comparison(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        res = self.check("start", "--project", str(self.tmp))
        self.assertEqual([(c["evals"], c["set"], c["runs"]) for c in res["checks"]], [(str(ev), "finance", ["baseline", "v1"])])
        self.assertIn("starts a new eval folder", res["new_check"])
        self.assertTrue(str(check.evals_dir(self.tmp, self.run)).endswith("-2"))  # a new check never reuses it

    def test_the_person_can_drop_questions_by_number_before_anything_is_scored(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        self.assertEqual(self.check("drop", "--evals", str(ev), "--questions", "2")["status"], "BLOCKED")  # scored
        import shutil
        shutil.rmtree(ev / "hillclimb")
        self.assertEqual(self.check("drop", "--evals", str(ev), "--questions", "9")["status"], "BLOCKED")
        self.assertEqual(self.check("drop", "--evals", str(ev), "--questions", "1,2,3")["status"], "BLOCKED")
        res = self.check("drop", "--evals", str(ev), "--questions", "2")
        self.assertEqual((res["questions"], res["dropped"]), (2, ["b"]))
        self.assertEqual([json.loads(l)["case_id"] for l in (ev / "eval" / "cases.jsonl").read_text().splitlines()], ["a", "c"])
        self.assertFalse((ev / "eval" / "gold" / "b.json").exists())
        self.assertEqual([s["id"] for s in json.loads((ev / "work" / "selection.json").read_text())], ["a", "c"])

    def test_a_fix_never_ties_a_moving_period_to_a_date(self) -> None:
        ev = self.tmp / "ev"
        (ev / "eval").mkdir(parents=True)
        (ev / "eval" / "cases.jsonl").write_text(json.dumps({"case_id": "q1"}) + "\n")
        fix = {"misses": ["q1"], "why": "Different filter", "metric": "CSAT", "rule_now": "no period named",
               "changes": [{"path": "description", "value": "x"}]}
        for rule, status in (("last quarter means Q2 2026", "BLOCKED"), ("this month is read as 2026-07", "BLOCKED"),
                             ("also called the support satisfaction score", "ok"),
                             ("counts tickets created in the last 30 days", "ok")):
            (self.tmp / "f.json").write_text(json.dumps([{**fix, "rule_proposed": rule}]))
            out = self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))
            self.assertEqual(out["status"], status, rule)
        (self.tmp / "f.json").write_text(json.dumps([{"misses": ["q1"], "kind": "redraft",
                                                       "why": "The question names a relative period its SQL fixes"}]))
        self.assertEqual(self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))["status"], "ok")

    def test_the_generated_note_says_what_the_score_does_and_does_not_show(self) -> None:
        sys.path.insert(0, str(ACC.parent))
        import accuracy
        self.assertIn("It doesn't show how it does on new questions.", accuracy.SOURCE)
        self.assertNotIn("reproduces", accuracy.SOURCE)

    def test_show_prints_the_set_as_one_readable_table(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        check.dump(ev / "eval" / "gold" / "a.json", {"columns": ["n"], "rows": [["1234567"]]})
        check.dump(ev / "eval" / "gold" / "b.json", {"columns": ["ms", "cnt", "x", "y"],
                                                     "rows": [["2026-06-01 00:00:00", "1684", "4.90", "z"], ["2026-07-01", "9", "1", "z"]]})
        check.dump(ev / "eval" / "gold" / "c.json", {"columns": ["k"], "rows": []})
        table = self.check("show", "--evals", str(ev))["table"].splitlines()
        self.assertEqual(table[:2], ["| # | Question | Metric it tests | Known answer |", "| ---: | --- | --- | --- |"])
        self.assertEqual(table[2], "| 1 | Question a? | Net Revenue | 1,234,567 |")
        self.assertEqual(table[3], "| 2 | Question b? | Net Revenue | 2 rows, starting 2026-06-01, 1,684, 4.9, … |")
        self.assertEqual(table[4], "| 3 | Question c? | Net Revenue | nothing |")
        self.assertNotIn("cnt", "\n".join(table))  # a query's aliases never reach the person

    def test_the_person_can_reword_a_question_before_anything_is_scored(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        sets = ev.parent / "sets"
        sets.mkdir(parents=True, exist_ok=True)
        (sets / "finance.jsonl").write_text("".join(json.dumps({"id": i, "question": f"Question {i}?", "sql": "SELECT 1"}) + "\n"
                                                    for i in "abc"))
        self.assertEqual(self.check("edit", "--evals", str(ev), "--question", "2", "--text", "New?")["status"], "BLOCKED")
        import shutil
        shutil.rmtree(ev / "hillclimb")
        self.assertEqual(self.check("edit", "--evals", str(ev), "--question", "9", "--text", "What was revenue in June?")["status"], "BLOCKED")
        self.assertEqual(self.check("edit", "--evals", str(ev), "--question", "2", "--text", "no question mark")["status"], "BLOCKED")
        res = self.check("edit", "--evals", str(ev), "--question", "2", "--text", "  What was net revenue in June 2026?  ")
        self.assertEqual((res["question"], res["id"], res["to"]), (2, "b", "What was net revenue in June 2026?"))
        # Validation of PR 270 at 4abe142f (2026-12-04): a reword keeps the trusted SQL, so its meaning must stay; the
        # Edit relay and the edit's result both say so, and name the drop for a change of meaning.
        for said in (res["next"], check.ASK_NOW, json.dumps(json.loads(FLOW.read_text())["questions"]["demo.check.run_set"])):
            self.assertIn("keeps the question's meaning", said)
            self.assertIn("CHECK drop", said)
        cases = [json.loads(l) for l in (ev / "eval" / "cases.jsonl").read_text().splitlines()]
        self.assertEqual(cases[1]["question"], "What was net revenue in June 2026?")
        self.assertEqual(json.loads((sets / "finance.jsonl").read_text().splitlines()[1])["question"],
                         "What was net revenue in June 2026?")
        self.assertIn("What was net revenue in June 2026?", self.check("show", "--evals", str(ev))["table"])

    def test_each_result_that_moves_the_checks_task_list_carries_it(self) -> None:
        # Desktop session, PR 270 at 102baf7b (2026-12-03): the task list froze for the whole check; the rule to add its
        # items was read once, at its start, and the toolkit's tracker relay never reaches accuracy-check's results.
        sys.path.insert(0, str(check.BUILD))
        import analytics_eval as harness
        status = lambda res: [(x["content"], x["status"]) for x in res["tasks"]]  # noqa: E731
        started = self.check("start", "--project", str(self.tmp))
        self.assertEqual(status(started)[0], ("Check your test questions", "in_progress"))
        self.assertIn("never tick an item yourself", started["relay"].lower())
        # The check is a new phase: its items replace the list, never sit under the build's (Desktop session, PR 270 at
        # 1d64d777, 2026-12-03: the build's eight stayed, one in progress, with the check's three appended).
        self.assertIn("it now holds only the items in `tasks`", started["relay"])
        self.assertIn("Remove every other item", started["relay"])
        ev = self.scored_check()
        self.assertEqual(status(self.check("confirm", "--evals", str(ev)))[:2],
                         [("Check your test questions", "completed"), ("Run your agent on each question", "in_progress")])
        (self.tmp / "f.json").write_text(json.dumps([{"misses": ["b"], "why": "Different filter", "metric": "Net Revenue",
                                                      "rule_now": "all", "rule_proposed": "closed",
                                                      "changes": [{"path": "source.sql", "value": "x"}]}]))
        fixes = status(self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json")))
        self.assertEqual(fixes[:4], [(c, "completed") for c in check.CHECK_TASKS] + [("Find what to fix", "completed")])
        raw = harness.Proj(str(ev)).vdir("raw")
        (raw / "results.jsonl").write_text("".join(json.dumps({
            "prompt_id": i, "rep": 0, "prompt": f"Question {i}?", "tags": [], "grade": {"pass": 1, "exec_ok": 1},
            "class": "pass", "ts": "2026-11-16T10:00:00+00:00", "isolation": "verified"}) + "\n" for i in "abc"))
        scored = self.acc("result", "--evals", str(ev))   # a baseline and a test again: the fix's items are done too
        self.assertEqual({s for _, s in status(scored)}, {"completed"})
        # The score's lines for the card after it, as the code words them (the card draws the before and after).
        self.assertEqual(self.acc("result", "--evals", str(ev), "--released", "Net Revenue:3", "--workspace", "Finance")["text"],
                         "Accuracy: 67%.\nThe same as before the fix.\n"
                         "Compared with the first test (16 Nov 10:00 UTC), kept on this machine.\n"
                         "Since the first test, questions now right: 2. Now wrong: 3.\n"
                         "Net Revenue version 3 is released in Finance.\nBased on 3 questions. Add more for a sharper score.")
        self.assertEqual([c for c, _ in status(scored)][-1], "Test again")

    def test_each_command_a_task_names_as_its_completer_reports_that_item(self) -> None:
        # Principles review of PR 270 (2026-12-03): the toolkit listed `EVAL collect` as accuracy-check's and as what
        # completes "Run your agent on each question"; it is analytics-build's and reports no task. Each command the
        # toolkit knows (SKILL_COMMANDS) is a real subcommand whose result carries `tasks`, and each task the demo's
        # flow says it completes is in them, completed.
        sys.path.insert(0, str(check.BUILD))
        sys.path.insert(0, str(ROOT / "plugins/atlanai-analytics/skills/analytics-toolkit/scripts"))
        import analytics_eval as harness
        from kit.flow import SKILL_COMMANDS
        flow = json.loads((ROOT / "plugins/atlanai-analytics/skills/analytics-demo/flow.json").read_text())
        named = {}
        for t in flow["tasks"].values():
            if isinstance(t, dict) and str(t.get("done_by", "")).startswith("skill:accuracy-check "):
                named.setdefault(t["done_by"].split(" ", 1)[1], []).append(t["text"])
        results = {"CHECK start": self.check("start", "--project", str(self.tmp))}
        results["CHECK load"] = self.load_written()   # a direct check: no job, its own list
        ev = self.scored_check()
        results["CHECK confirm"] = self.check("confirm", "--evals", str(ev))
        (self.tmp / "f.json").write_text(json.dumps([{"misses": ["b"], "why": "Different filter", "metric": "Net Revenue",
                                                      "rule_now": "all", "rule_proposed": "closed",
                                                      "changes": [{"path": "source.sql", "value": "x"}]}]))
        results["ACC fixes"] = self.acc("fixes", "--evals", str(ev), "--file", str(self.tmp / "f.json"))
        raw = harness.Proj(str(ev)).vdir("raw")
        (raw / "results.jsonl").write_text("".join(json.dumps({
            "prompt_id": i, "rep": 0, "prompt": f"Question {i}?", "tags": [], "grade": {"pass": 1, "exec_ok": 1},
            "class": "pass", "ts": "2026-11-16T10:00:00+00:00", "isolation": "verified"}) + "\n" for i in "abc"))
        results["ACC result"] = self.acc("result", "--evals", str(ev))
        self.assertEqual(set(SKILL_COMMANDS["accuracy-check"]), set(results))
        self.assertTrue(set(named) <= set(results), set(named) - set(results))
        for command, res in results.items():
            with self.subTest(command=command):
                self.assertIsInstance(res.get("tasks"), list, command)
                done = {x["content"] for x in res["tasks"] if x["status"] == "completed"}
                self.assertTrue(set(named.get(command, [])) <= done, (command, named.get(command)))

    def test_the_run_question_reads_right_for_one_question(self) -> None:
        one, many = check.run_ask(1), check.run_ask(3)
        self.assertEqual(one["question"], "Test your agent on this question?")
        self.assertEqual(one["options"][0]["description"], "I test it with metrics and with column names only.")
        self.assertEqual(many["question"], "Test your agent on these 3 questions?")
        self.assertEqual(many["options"][0]["description"], "I test all 3, with metrics and with column names only.")
        self.assertNotIn("1 questions", json.dumps(one))

    def test_the_report_gives_the_misses_and_the_comparison_on_their_own(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        ev = self.scored_check()
        rep = self.harness("report", "--dir", str(ev))
        self.assertTrue(rep["misses_text"].startswith("Wrong answers (1), by cause"))
        self.assertIn("  3. Question c?", rep["misses_text"])
        self.assertTrue(rep["compared_text"].startswith("Compared with the first test"))
        self.assertIn(rep["misses_text"], rep["report"])  # the full report keeps every section

    def test_the_result_numbers_come_with_the_comparison(self) -> None:
        sys.path.insert(0, str(check.BUILD))
        import analytics_eval as harness
        ev = self.scored_check()
        raw = harness.Proj(str(ev)).vdir("raw")
        (raw / "results.jsonl").write_text("".join(json.dumps({
            "prompt_id": i, "rep": 0, "prompt": f"Question {i}?", "tags": [], "grade": {"pass": p, "exec_ok": 1},
            "class": "pass" if p else "wrong_result", "ts": "2026-11-16T10:00:00+00:00", "isolation": "verified"}) + "\n"
            for i, p in (("a", 1), ("b", 1), ("c", 1))))
        res = self.harness("before-after", "--dir", str(ev), "--before", "raw", "--after", "v1")["result"]
        # Behind: the honest outcome, never a lift that isn't there.
        self.assertEqual((res["accuracy"], res["baseline"], res["lift"], res["outcome"]), (67, 100, -33, "behind"))
        self.assertEqual(res["lines"]["before_after"], "With your metrics: 67%. For comparison, column names only, no metrics: 100%.")
        # The owner's Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): "against 0 of 8 from column names only" read as the
        # agent failing. The score leads; the other pass is named as the comparison, in the report and the widget's words.
        sys.path.insert(0, str(ROOT / "plugins/atlanai-analytics/skills/analytics-build/scripts"))
        import analytics_eval
        said = analytics_eval.compared_lines(8, 0, 8)
        self.assertEqual(said[0], "Your agent got 8 of 8 right with your metrics.")
        self.assertTrue(said[1].startswith("For comparison, ") and "no metrics, got 0 of 8." in said[1], said)
        self.assertTrue(all(len(x) < 76 for x in analytics_eval.compared_lines(20, 20, 20)))
        self.assertEqual(res["lines"]["small_set"], "Based on 3 questions. Add more for a sharper score.")
        self.assertEqual((res["misses"], res["lost"]), ([{"number": 3, "question": "Question c?"}], [3]))
        # Walk at 75db274a (2026-12-04): the labels were padded to 18, and "With column names only" is 22, so its bar
        # started four columns after the other's. Both bars start in one column.
        card = self.harness("before-after", "--dir", str(ev), "--before", "raw", "--after", "v1")["show_first"]
        bars = [line.index("\u2588") for line in card.splitlines() if "\u2588" in line]
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0], bars[1], card)

    def test_next_offers_what_the_run_could_not_read_biggest_gap_first(self) -> None:
        ev = self.scored_check()
        run = self.warehouse_run()
        (run / "interaction.json").write_text(json.dumps({
            "report": "Region Targets: all pages", "readiness": {"result": "1 of 1 tiles, past queries not readable"}}))
        (run / "engine-v2" / "run.yml").write_text(json.dumps({"inputs": {"history": [], "schema": [], "bi": ["powerbi"]}}))
        out = self.check("next", "--evals", str(ev), "--run", str(run))
        self.assertEqual(out["keys"], ["past_queries", "another_dashboard", "tables", "done"])
        self.assertIn("SNOWFLAKE.GOVERNANCE_VIEWER", out["options"][0]["description"])
        self.assertIn("never change permissions", out["options"][0]["description"])
        self.assertEqual(out["lead"], check.LEAD)
        self.assertEqual(out["question"], "What should I add next?")
        self.assertLessEqual(len(out["options"]), 4)
        # Pages left out, and past queries read: the other pages, then the person's own questions.
        (run / "interaction.json").write_text(json.dumps({"report": "Region Targets: Overview"}))
        (run / "context" / "querylog.jsonl").write_text('{"sql": "select 1"}\n')
        out = self.check("next", "--evals", str(ev), "--run", str(run))
        self.assertEqual(out["keys"], ["other_pages", "own_questions", "done"])
        self.assertIn("Region Targets", out["options"][0]["description"])
        # Five questions or more can be saved for the team; a demo offers no source it could not read.
        gaps = {**check.run_gaps(run), "demo": True}
        keys = [o["key"] for o in check.next_options(gaps, 8)]
        self.assertEqual(keys, ["own_questions", "save", "done"])
        save = check.next_options(gaps, 8)[1]
        self.assertEqual(save["label"], "Review sharing in Atlan Trident")
        self.assertIn("answers, generated SQL and scores for every run", save["description"])
        self.assertIn("Nothing is sent yet", save["description"])
        demo = next(o for o in json.loads(FLOW.read_text())["questions"]["demo.check.after_score"]["options"]
                    if o["id"] == "save_score")
        self.assertEqual(demo["label"], save["label"])
        self.assertIn(save["description"], demo["description"])
        self.assertEqual(demo["leads_to"], {"kind": "question", "run": "demo.check.score_workspace"})
        self.assertNotIn("fingerprint", json.dumps(check.next_options(gaps, 8)))
        self.assertNotIn("save", [o["key"] for o in check.next_options(gaps, 4)])

    def test_sharing_covers_every_run_and_always_fits_a_decline(self) -> None:
        listing = self.tmp / "workspaces.json"
        shared = [{"id": f"workspace_{n}", "can_manage": True, "display_name": f"Team {n}"} for n in range(4)]
        personal = {"id": "workspace_p", "kind": "user_default"}
        unavailable = [{"id": "workspace_hidden"}, {**personal, "workspace_status": "archived"}]
        for own in ([], [personal]):
            listing.write_text(json.dumps({"items": unavailable + shared + own}))
            card = self.check("workspaces", "--from", str(listing))
            for phrase in ("Atlan Trident", "column names only", "with metrics", "all retests", "questions",
                           "tags", "scores", "answers", "generated SQL", "timing", "context IDs and versions",
                           "Only a hash of the trusted SQL"):
                self.assertIn(phrase, card["question"])
            self.assertEqual(card["workspaces"], [w["id"] for w in (own + shared)[:3]])
            self.assertEqual(len(card["options"]), 4)
            self.assertNotIn("Recommended", json.dumps(card["options"]))
            self.assertEqual(card["options"][-1]["label"], "Keep it on this machine")
            self.assertIn("Send nothing", card["options"][-1]["description"])
        listing.write_text(json.dumps(unavailable))
        self.assertEqual(self.check("workspaces", "--from", str(listing))["status"], "BLOCKED")

    def test_a_set_line_without_sql_is_refused(self) -> None:
        bad = self.tmp / "bad.jsonl"
        bad.write_text('{"question": "Total net revenue?"}\n')
        self.assertEqual(self.check("load", "--project", str(self.tmp), "--file", str(bad))["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()


DEMO_ASSETS = ROOT / "plugins/atlanai-analytics/skills/analytics-demo/assets"
BUILT = Path(__file__).resolve().parent / "fixtures" / "built-runs"


class HardQuestionsFromTheSamples(unittest.TestCase):
    """Audit #15 (2026-12-03): the demo's first score must leave a miss to fix, and a fix edits an existing metric. SCOPE
    pick finds, in the sample's own history, past queries the build did not keep that ask for a built metric's measure on
    another rule (contested), else a split of a metric by a column it does not group by (breakdown). Each sample's build
    is a repo fixture (tools/tests/fixtures/built-runs/<sample>: the build's metrics, saved queries and cards, no
    descriptions); its history is the sample's own, read where the demo keeps it. Ticketfuddle (box-office) no longer
    ships (1.2.11, to keep the plugin inside the directory's limits); its build and history stay here as test data,
    since only its history holds contested past queries."""

    def project(self, sample: str) -> tuple:
        tmp = Path(tempfile.mkdtemp()).resolve()
        run = tmp / ".atlan-analytics" / "run_0000000000000001"
        shutil.copytree(BUILT / sample, run)
        # A sample the plugin ships keeps its history where the demo keeps it; one it no longer ships keeps it here.
        root = BUILT / sample if (BUILT / sample / "history").is_dir() else DEMO_ASSETS / sample
        history = sorted({p.name.split(".part")[0] for p in (root / "history").iterdir()})
        (run / "run.json").write_text(json.dumps({"execution": {"kind": "sqlite"}, "source_root": str(root),
                                                  "sources": [{"kind": "query_history", "path": f"history/{h}"} for h in history]}))
        return tmp, run

    def pick(self, sample: str, limit: int = 8, extra=()) -> tuple:
        tmp, run = self.project(sample)
        res = json.loads(subprocess.run([sys.executable, str(SCOPE), "inputs", "--project", str(tmp)],
                                        capture_output=True, text=True).stdout)
        self.assertEqual(res["status"], "ok", res)
        gen = Path(res["gen"])
        rows = [json.loads(l) for l in (gen / "src" / "pool.jsonl").read_text().splitlines()]
        work = gen / "work"
        (work / "prompts").mkdir(parents=True)
        # One candidate per pool row, as the eval engine's build makes them.
        cands = [{"id": f"c-{n:03d}", "query_id": r["id"], "sql": r["sql"], "scores": {}} for n, r in enumerate(rows)]
        (work / "candidates.json").write_text(json.dumps(cands))
        for c in cands:
            (work / "prompts" / f"{c['id']}.txt").write_text("Draft a question for this SQL.")
        out = json.loads(subprocess.run([sys.executable, str(SCOPE), "pick", "--gen", str(gen), "--limit", str(limit), *extra],
                                        capture_output=True, text=True).stdout)
        self.assertEqual(out["status"], "ok", out)
        return out, run, gen, {c["id"]: c for c in cands}

    def test_each_sample_gets_hard_questions_tied_to_a_built_metric_and_not_in_its_context(self) -> None:
        sys.path.insert(0, str(SCOPE.parent))
        import contested
        # What each sample's own history supports, measured (validation of PR 270 at bfa8f098, 2026-12-03): Fixit (yard)
        # holds one, a breakdown; the owner accepted one for it. Ticketfuddle (box-office) holds two contested rules.
        supports = {"yard": ["breakdown"], "box-office": ["contested", "contested"]}
        for sample in ("yard", "box-office"):
            with self.subTest(sample=sample):
                out, run, gen, cands = self.pick(sample)
                hard = [s for s in out["selection"] if s.get("contests")]
                self.assertEqual([s["contests"]["kind"] for s in hard], supports[sample])
                metrics = {m["name"] for m in json.loads((run / "context" / "metrics.json").read_text())}
                kept = {contested.normalize(q["definition"]["sql"]) for q in json.loads((run / "context" / "queries.json").read_text())}
                self.assertEqual(out["hard"], len(hard))
                self.assertGreaterEqual(len(hard), 1, "the sample's own history holds at least one")
                self.assertLessEqual(len(hard), 5)
                per = {m: sum(1 for s in hard if s["metric"] == m) for m in {s["metric"] for s in hard}}
                self.assertLessEqual(max(per.values()), 2, "at most two per metric")
                for s in hard:
                    self.assertIn(s["metric"], metrics)
                    self.assertEqual(s["contests"]["metric"], s["metric"])
                    self.assertIn(s["contests"]["kind"], ("contested", "breakdown"))
                    self.assertTrue(s["contests"]["why"])
                    self.assertNotIn(contested.normalize(cands[s["id"]]["sql"]), kept, "not verbatim in the context")
                    prompt = (gen / "work" / "prompts" / f"{s['id']}.txt").read_text()
                    self.assertIn("in the words the team's analysts", prompt, "the draft names the deciding condition")
                self.assertEqual(out["selection"][:len(hard)], hard, "hard questions first, so a spare never replaces one")
                self.assertEqual(len(out["selection"]), len({s["id"] for s in out["selection"]}))

    def test_the_demos_mix_per_sample(self) -> None:
        # Measured on each sample's own pool (2026-12-04): Fixit (yard) holds one hard question, so a rule question takes
        # the second place; Ticketfuddle (box-office) holds both. Each easy one is read as easy, from its SQL alone.
        sys.path.insert(0, str(SCOPE.parent))
        import contested
        expect = {"yard": {"easy": 3, "rule": 4, "hard": 1}, "box-office": {"easy": 3, "rule": 3, "hard": 2}}
        for sample, classes in expect.items():
            with self.subTest(sample=sample):
                out, _, gen, cands = self.pick(sample, extra=("--mix", "3,3,2"))
                self.assertEqual(out["classes"], classes)
                scope = json.loads((gen / "scope.json").read_text())
                for s in out["selection"][:8]:
                    want = "hard" if s.get("contests") else contested.difficulty(cands[s["id"]]["sql"], scope["slices"])
                    self.assertEqual(s["class"], want, cands[s["id"]]["sql"])

    def test_a_metric_takes_two_hard_questions_contested_before_breakdown(self) -> None:
        # The owner, 2026-12-03 (audit #15, option A): one hard question per metric left each sample with one; up to two
        # per metric, contested first, within the cap of 5.
        out, _, _, _ = self.pick("box-office")
        hard = [s for s in out["selection"] if s.get("contests")]
        contested_by = {}
        for s in hard:
            if s["contests"]["kind"] == "contested":
                contested_by[s["metric"]] = contested_by.get(s["metric"], 0) + 1
        self.assertEqual(max(contested_by.values()), 2, hard)
        kinds = [s["contests"]["kind"] for s in hard]
        self.assertEqual(kinds, sorted(kinds, key=lambda k: k != "contested"), "contested first")
        self.assertLessEqual(len(hard), 5)

    def test_a_contested_rows_metric_is_one_the_fix_loop_can_edit(self) -> None:
        out, run, gen, _ = self.pick("box-office")
        contested_rows = [s for s in out["selection"] if (s.get("contests") or {}).get("kind") == "contested"]
        self.assertTrue(contested_rows, "the sample's history asks for a built metric on another rule")
        metric = contested_rows[0]["metric"]
        ev = gen.parent / "fix"
        ev.mkdir()
        (ev / "fixes.json").write_text(json.dumps([{"misses": ["q1"], "metric": metric, "why": "Another rule",
                                                    "changes": [{"path": "description", "value": "The rule, said."}]}]))
        acc = ROOT / "plugins/atlanai-analytics/skills/accuracy-check/scripts/accuracy.py"
        res = json.loads(subprocess.run([sys.executable, str(acc), "version", "--evals", str(ev), "--run", str(run),
                                         "--metric", metric, "--head-version", "1"], capture_output=True, text=True).stdout)
        self.assertEqual((res.get("version"), (res.get("metadata") or {}).get("description")), (2, "The rule, said."), res)


class ContestedReadsStructure(unittest.TestCase):
    """contested.py on made-up SQL: what makes a past query contested, a breakdown, or neither."""

    @classmethod
    def setUpClass(cls) -> None:
        sys.path.insert(0, str(SCOPE.parent))
        import contested
        cls.c = contested
        cls.profiles = {"refund-rate": contested.profile({"definition": {
            "formula": "SUM(o.refunded) / SUM(o.amount)", "source": {"entity": "s.orders", "sql": "s.orders o"},
            "mandatory_filters": ["s.orders.state = 'settled'"], "dimensions": [{"sql": "s.orders.region"}]}})}

    def classify(self, sql, slices=()):
        return self.c.classify(sql, self.profiles, set(slices))

    def test_another_rule_on_the_same_measure_is_contested(self) -> None:
        got = self.classify("SELECT SUM(refunded) / SUM(amount) FROM s.orders WHERE state IN ('settled', 'open')")
        self.assertEqual((got["metric"], got["kind"]), ("refund-rate", "contested"))
        self.assertIn("state in", got["why"])

    def test_a_value_picked_a_period_or_the_same_rule_is_not(self) -> None:
        for sql in ("SELECT SUM(refunded) / SUM(amount) FROM s.orders WHERE state = 'settled' AND region = 'north'",
                    "SELECT SUM(refunded) / SUM(amount) FROM s.orders WHERE state = 'settled' AND day >= '2026-07-01'",
                    "SELECT SUM(refunded) / SUM(amount) FROM s.orders o WHERE o.state = 'settled' AND o.id IS NOT NULL",
                    "SELECT SUM(price) FROM s.orders WHERE state = 'open'"):
            self.assertIsNone(self.classify(sql), sql)
        self.assertIsNone(self.classify("SELECT SUM(refunded) / SUM(amount) FROM s.orders WHERE state = 'settled' "
                                        "AND shop = 'a'", slices={"shop"}))

    def test_the_same_rule_split_another_way_is_a_breakdown(self) -> None:
        got = self.classify("SELECT channel, SUM(refunded) / SUM(amount) FROM s.orders WHERE state = 'settled' GROUP BY channel")
        self.assertEqual((got["kind"], got["asked"]), ("breakdown", ["channel"]))
        split = self.c.split_by("SELECT SUM(o.refunded) FROM s.orders o WHERE o.state = 'settled' ORDER BY 1", "channel",
                                {"s.orders": {"channel"}})
        self.assertEqual(split, "SELECT o.channel, SUM(o.refunded) FROM s.orders o WHERE o.state = 'settled' "
                                "GROUP BY o.channel ORDER BY 1")
        self.assertIsNone(self.c.split_by("SELECT x, SUM(a) FROM s.orders GROUP BY x", "channel", {"s.orders": {"channel"}}))
        self.assertIsNone(self.c.split_by("SELECT SUM(t.a) FROM (SELECT * FROM s.orders o) t", "channel",
                                          {"s.orders": {"channel"}}), "a derived table's alias is not the outer one")


class DifficultyReadsStructure(unittest.TestCase):
    """contested.difficulty on made-up SQL: what a reader of the column names alone likely writes the same way."""

    @classmethod
    def setUpClass(cls) -> None:
        sys.path.insert(0, str(SCOPE.parent))
        import contested
        cls.c = contested

    def test_a_plain_count_or_total_is_easy(self) -> None:
        for sql in ("SELECT state, COUNT(*) AS n FROM s.orders GROUP BY state ORDER BY 2 DESC",
                    "SELECT COUNT(*) FROM s.orders",
                    "SELECT r.name, COUNT(*) FROM s.visits v JOIN s.rooms r ON r.room_id = v.room_id GROUP BY 1",
                    "SELECT SUM(amount) FROM s.orders WHERE day >= '2026-07-01'",
                    "SELECT COUNT(o.id) FROM s.orders o WHERE o.shop = 'a'"):
            self.assertEqual(self.c.difficulty(sql, {"shop"}), "easy", sql)

    def test_a_rule_the_column_names_do_not_say_is_a_rule(self) -> None:
        for sql in ("SELECT COUNT(*) FROM s.orders WHERE state = 'settled'",                  # a status filter
                    "SELECT COUNT(*) FROM s.orders WHERE shop <> 'test'",                     # leaving a value out
                    "SELECT SUM(amount) FROM s.orders WHERE amount > 100",                    # a threshold
                    "SELECT SUM(refunded) / SUM(amount) FROM s.orders",                       # a formula
                    "SELECT SUM(hours * rate) FROM s.shifts",
                    "SELECT COUNT(CASE WHEN late THEN 1 END) FROM s.jobs",                    # a bucket
                    "SELECT COUNT(*) FROM s.jobs WHERE julianday(done) - julianday(due) > 7",  # a date gap
                    "SELECT region, COUNT(*) FROM s.orders GROUP BY region HAVING COUNT(*) > 3",
                    "WITH t AS (SELECT * FROM s.orders) SELECT COUNT(*) FROM t",
                    "SELECT COUNT(*) FROM (SELECT DISTINCT id FROM s.orders) t",
                    "SELECT SUM(a) FROM s.x UNION ALL SELECT SUM(b) FROM s.y",
                    "SELECT COUNT(*) FROM s.a JOIN s.b ON b.id = a.id JOIN s.c ON c.id = b.id",
                    "SELECT id, amount FROM s.orders"):                                       # no aggregate
            self.assertEqual(self.c.difficulty(sql, {"shop"}), "rule", sql)

    def test_a_bare_count_is_a_tables_size(self) -> None:
        self.assertTrue(self.c.bare_count("SELECT COUNT(*) FROM s.orders"))
        self.assertFalse(self.c.bare_count("SELECT state, COUNT(*) FROM s.orders GROUP BY state"))


class LocalBuildHints(unittest.TestCase):
    """Walk at 75db274a (2026-12-04): in a run bound with `init --local`, whose host (SCOPE) runs every step, the
    builder's own hints said to save atlan_schema.json and re-run build, and to `review --approve all`, against SCOPE's
    flow. They are left out there and kept for the CLI on its own."""

    def test_a_local_run_gets_no_next_step_of_the_clis_own(self) -> None:
        import contextlib
        import io
        import types
        from unittest import mock
        sys.path.insert(0, str(ROOT / "plugins/atlanai-analytics/skills/eval-generation/modules/evals/engine"))
        from eval_builder import cli, schema_check
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work)
        said = {}
        for local in (False, True):
            (work / "run.json").write_text(json.dumps({"local": local}))
            with mock.patch.object(schema_check, "table_refs", return_value=["db.s.t"]), \
                    mock.patch.object(schema_check, "load", return_value=(None, "", [])), \
                    mock.patch.object(schema_check, "write_request", return_value=work / "request.json"), \
                    mock.patch.object(cli, "_dialect_of", return_value="snowflake"):
                said[local] = cli._schema_filter(work, [types.SimpleNamespace(sql="SELECT 1")])[1]
        self.assertIn("re-run build", said[False])
        self.assertNotIn("re-run", said[True])
        self.assertNotIn(schema_check.SCHEMA_FILE, said[True])
        self.assertIn("UNVERIFIED", said[True])
        self.assertTrue(cli._local(work))
