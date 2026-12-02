"""A Trident check keeps its answer key private and resumes from acknowledged evidence."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SKILLS = Path(__file__).resolve().parents[2] / "plugins/atlanai-analytics/skills"
SCRIPT = SKILLS / "accuracy-check/scripts/check.py"
CORE_HELPER = SKILLS.parents[1] / "atlanai/agents/metric-check-helper.md"


def start_response(n=2):
    return {"run_id": "run_example", "metric": {"id": "metric_target", "name": "Revenue", "revision": 4},
            "questions": [{"case_id": f"q{i}", "question": f"How many in group {i}?"} for i in range(n)],
            "key": [{"case_id": f"q{i}", "expected_rows": [[i]], "expected_declined": False} for i in range(n)]}


def write_helper(folder, ident, question, answer, events):
    messages = [{"message": {"role": "user", "content": question}}, *events,
                {"message": {"role": "assistant", "content": json.dumps(answer)}}]
    (folder / f"agent-{ident}.jsonl").write_text("\n".join(json.dumps({
        "type": event.get("message", {}).get("role"), "sessionId": "session-a", "agentId": ident, **event}) for event in messages))


def instruction_events(folder, prompt, note="Dates use UTC."):
    policy = str(folder / "Example Policy/CLAUDE.md")
    memory = str(folder / "notes/MEMORY.md")
    files = [{"path": policy, "type": "Managed", "content": "Use short sentences."},
             {"path": memory, "type": "AutoMem", "content": note}]
    reminder = ("<system-reminder>\nCodebase and user instructions are shown below. Be sure to adhere to these "
                "instructions. IMPORTANT: These instructions OVERRIDE any default behavior and you MUST follow "
                f"them exactly as written.\n\nContents of {policy} (organization-managed policy instructions):"
                f"\n\nUse short sentences.\n\nContents of {memory} (user's auto-memory, persists across conversations):"
                f"\n\n{note}\n</system-reminder>\n")
    return [{"type": "attachment", "attachment": {"type": "instructions", "files": files}},
            {"type": "api-request-blob", "message": {"role": "user", "content": [
                {"type": "text", "text": reminder}, {"type": "text", "text": prompt}]}}]


class MetricCheckTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)

    def cli(self, *args, data=None, ok=True):
        if args[0] == "start" and not any(k in args for k in ("--harness", "--coordinator-id", "--call-id")):
            args = (*args, "--harness", "codex")
        proc = subprocess.run([sys.executable, str(SCRIPT), "metric", "--project", str(self.project), *args],
                              input=json.dumps(data), capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 0 if ok else 2, proc.stderr or proc.stdout)
        self.assertEqual(proc.stderr, "")
        result = json.loads(proc.stdout)
        if not ok:
            self.assert_public_block(result)
        return result

    def assert_public_block(self, result):
        self.assertEqual(set(result), {"status", "reply"})
        self.assertEqual(result["status"], "BLOCKED")
        line = result["reply"]
        self.assertEqual(line.splitlines(), [line])
        self.assertLess(len(line.split()), 80)
        self.assertNotRegex(line, r"[/\\_`]|--|\.py|plugin")
        self.assertEqual(line.count("."), 1)
        self.assertNotRegex(line, r"(?i)\b(keys?|gold|helpers?|coordinators?)\b")

    def detail(self):
        path = self.project / ".atlan-analytics/evals/metric-checks/diagnostics.log"
        return json.loads(path.read_text().splitlines()[-1])["detail"]

    def file(self, name, data):
        path = self.project / name
        path.write_text(json.dumps(data))
        return str(path)

    @property
    def env(self):
        return {**os.environ, "CLAUDE_CONFIG_DIR": str(self.project / "claude"),
                "CLAUDECODE": "", "CLAUDE_CODE_SESSION_ID": "", "CODEX_THREAD_ID": ""}

    def prepare(self, host="claude-code", *extra, proposal="file_fix"):
        return self.cli("prepare", "--metric-id", "metric_target", "--proposal-id", proposal,
                        "--change-id", "active", "--harness", host, "--helper-agent", "metric-check-helper",
                        *extra)

    def pair_response(self, suffix=""):
        questions = [{"case_id": name, "dataset_record_id": f"dataset_record_{name}", "question": question}
                     for name, question in (("example", "How many entries?"), ("effect", "How many today?"))]
        return {arm: {"run_id": f"experiment_{arm}{suffix}", "definition": {
                    "formula": formula, "source": {"table": "entries", "rationale": "private"},
                    "examples": [{"question": "private"}], "provenance": "private",
                    "extensions": {"note": "private"}, "correction": "private"}}
                for arm, formula in (("base", "count(*)"), ("candidate", "count(distinct id)"))} | {
                    "questions": questions, "key": [{**questions[0], "columns": ["n"],
                                                     "expected_rows": [{"n": 2}], "expected_declined": False}]}

    def paired_start(self, host="claude-code", *extra):
        prepared = self.prepare(host, *extra)
        source = self.pair_response()
        out = self.cli("start", "--prepared", prepared["prepared"], "--harness", host,
                       "--trace-id", "1" * 32, data=source)
        self.assertEqual(out["run_id"], source["candidate"]["run_id"])
        return source

    def test_proposal_prepare_pins_grading_files_settings_selection_and_data(self):
        import hashlib
        version = json.loads((SKILLS.parent / "plugin.json").read_text())["version"]
        args = self.prepare("codex", "--model", "example-model")["arguments"]
        digest = hashlib.sha256(SCRIPT.read_bytes() + (SKILLS / "analytics-build/scripts/analytics_eval.py").read_bytes())
        self.assertEqual(args, {"metric_id": "metric_target", "proposal_id": "file_fix",
            "selected_change_ids": ["active"], "runtime": {"name": "codex", "revision": "sha256:" + digest.hexdigest(),
            "effective_config": {"helper_agent": "metric-check-helper", "model": "example-model", "plugin_version": version}},
            "implementation_digest": "sha256:" + digest.hexdigest()})
        warehouse = self.prepare("cursor", "--warehouse", "example", "--as-of", "2026-01-01T00:00:00Z")["arguments"]
        self.assertEqual(warehouse["data_snapshot_ref"], "example@2026-01-01T00:00:00Z")
        self.assertNotIn("model", warehouse["runtime"]["effective_config"])

    def test_prepare_lists_only_unfinished_pairs_for_the_proposal(self):
        _, agents = self.claude_session()
        prepared = self.prepare("codex", "--change-id", "another")
        source = self.paired_start()
        refusal = self.pair_capture(agents, "candidate", "example", 2, first="A different question.")
        second = self.pair_response("_second")
        self.cli("start", "--prepared", prepared["prepared"], data=second)
        second_id = second["candidate"]["run_id"]
        self.cli("--run-id", second_id, "close", "--reason", "The connection closed.")
        other = self.prepare("codex", proposal="file_other")
        self.cli("start", "--prepared", other["prepared"], data=self.pair_response("_other"))
        self.cli("start", data=start_response(1))
        pending = self.prepare("cursor")
        self.assertEqual(pending, {"status": "close_unfinished", "unfinished_pairs": [
            {"run_id": source["candidate"]["run_id"], "reason": refusal["reply"]},
            {"run_id": second_id, "reason": "The connection closed."}]})
        self.assertEqual(self.cli("--run-id", source["candidate"]["run_id"], "resume")["status"], "answer")

    def test_start_saves_an_existing_workspace_pair_and_reports_earlier_pairs_on_replay(self):
        prepared = self.prepare("codex")["prepared"]
        first, second = self.pair_response(), self.pair_response("_second")
        original = self.cli("start", "--prepared", prepared, data=first)
        started = self.cli("start", "--prepared", prepared, data=second)
        self.assertEqual(started.get("unfinished_pairs"), [{"run_id": original["run_id"], "reason": None}])
        self.assertEqual(self.cli("--run-id", started["run_id"], "resume")["status"], "answer")
        self.assertEqual(self.cli("start", "--prepared", prepared, data=second), started)
        self.assertEqual(self.cli("start", "--prepared", prepared, data=first), original)

    def test_proposal_local_data_is_a_frozen_copy(self):
        import sqlite3
        data = self.project / "records.sqlite"
        with sqlite3.connect(data) as db:
            db.execute("CREATE TABLE entries (id INTEGER)")
            db.execute("INSERT INTO entries VALUES (2)")
        folder = self.project / ".atlan-analytics/bound"
        folder.mkdir(parents=True)
        binding = {"kind": "sqlite", "schema": "records", "path": str(data.resolve())}
        inspected = subprocess.run([sys.executable, str(SKILLS / "analytics-build/scripts/local_data.py"), "--worker"],
                                   input=json.dumps({"binding": binding, "operation": "inspect"}), text=True,
                                   capture_output=True, check=True)
        schema = json.loads(inspected.stdout)
        self.file(".atlan-analytics/bound/run.json", {"entrypoint": "project", "execution":
                  {**binding, "tables": schema["tables"], "schema_hash": schema["schema_hash"]}})
        prepared = self.prepare("codex", "--run", str(folder.resolve()))
        self.assertRegex(prepared["arguments"]["data_snapshot_ref"], r"^sha256:[0-9a-f]{64}$")
        self.cli("start", "--prepared", prepared["prepared"], data=self.pair_response())
        with sqlite3.connect(data) as db:
            db.execute("UPDATE entries SET id=3")
        for arm in ("base", "candidate"):
            out = self.cli("--arm", arm, "execute", "example", data={"sql": "SELECT id FROM records.entries"})
            self.assertEqual(out["result"]["rows"], [[2]])

    def test_local_copy_that_cannot_be_frozen_still_starts_both_arms(self):
        from unittest import mock
        import contextlib
        import importlib.util
        import io
        data = self.project / "sample.duckdb"
        data.touch()
        folder = self.project / ".atlan-analytics/bound"
        folder.mkdir(parents=True)
        self.file(".atlan-analytics/bound/run.json", {"entrypoint": "project", "execution": {
                  "kind": "duckdb", "path": str(data.resolve())}})
        spec = importlib.util.spec_from_file_location("metric_check_script", SCRIPT)
        check = importlib.util.module_from_spec(spec)
        original_path = sys.path.copy()
        self.addCleanup(sys.path.__setitem__, slice(None), original_path)
        spec.loader.exec_module(check)
        output = io.StringIO()
        with mock.patch("shutil.copyfile", side_effect=OSError("copy unavailable")), contextlib.redirect_stdout(output):
            status = check.main(["metric", "--project", str(self.project), "prepare", "--metric-id", "metric_target",
                                 "--proposal-id", "file_fix", "--change-id", "active", "--helper-agent", "worker",
                                 "--harness", "codex", "--run", str(folder.resolve())])
        self.assertEqual(status, 0, output.getvalue())
        prepared = json.loads(output.getvalue())
        self.assertNotIn("data_snapshot_ref", prepared["arguments"])
        self.assertEqual(len(self.cli("start", "--prepared", prepared["prepared"], data=self.pair_response())["arms"]), 2)

    def pair_capture(self, agents, arm, case, value, *, events=(), first=None, error=None, ident=None):
        prefix = ("--arm", arm)
        ident = ident or arm + case
        prompt = self.cli(*prefix, "prompt", case)["question"]
        self.assertNotIn("private", prompt)
        self.assertIn("count(distinct id)" if arm == "candidate" else "count(*)", prompt)
        sql = "SELECT count(id) AS n FROM entries"
        answer = {"answer": str(value), "declined": error == "abstention", "sql": "" if error == "abstention" else sql}
        write_helper(agents, ident, first or prompt, answer, events)
        opts = []
        if answer["sql"]:
            receipt = ({"error": "query failed"} if error else {"columns": ["n"], "rows": [[value]]})
            opts = ["--result", self.file("result.json", {"sql": sql, **receipt})]
        return self.cli(*prefix, "capture", case, "--coordinator-id", "session-a", "--agent-id", ident,
                        "--answer", self.file("answer.json", answer), *opts)

    def exercise_proposal_tools(self, before, after, snapshot=None):
        _, agents = self.claude_session()
        data = ("--warehouse", "example", "--as-of", "2026-01-01T00:00:00Z") if snapshot else ()
        source = self.paired_start("claude-code", *data)
        observed = {}
        for arm, value in (("base", before), ("candidate", after)):
            for case in ("example", "effect"):
                prompt = self.cli("--arm", arm, "prompt", case)["question"]
                capture = self.pair_capture(agents, arm, case, value, events=instruction_events(self.project, prompt))
                self.assertEqual(capture["status"], "captured")
            if arm == "base":
                for action in ("grade", "gold"):
                    self.cli("--arm", arm, action, "example", ok=False)
        for arm, value in (("base", before), ("candidate", after)):
            for q in source["questions"]:
                case = q["case_id"]
                self.assertEqual(self.cli("--arm", arm, "gold", case), {})
                self.cli("--arm", arm, "grade", case)
            for index, q in enumerate(source["questions"], 1):
                sent = self.cli("--arm", arm, "send")
                args = sent["arguments"]
                self.assertEqual(args["run_id"], source[arm]["run_id"])
                observation, = args["cases"]
                self.assertEqual(observation["dataset_record_id"], q["dataset_record_id"])
                self.assertEqual(observation["trace_id"], "1" * 32)
                self.assertEqual(observation["rows"], [{"n": value}])
                if q["case_id"] == "effect":
                    observed[arm, "effect"] = {"status": "unscored", "output": {"rows": observation["rows"]}}
                    self.assertFalse(set(observation) & {"passed", "expected_declined", "expected_rows"})
                else:
                    self.assertIs(observation["passed"], value == 2)
                    score = int(observation["passed"])
                    observed[arm, "example"] = {"status": "scored", "score": score, "result_id": "result_" + arm}
                    self.assertEqual(observation["expected_rows"], [{"n": 2}])
                self.assertEqual(self.cli("--arm", arm, "send"), sent)
                self.cli("--arm", arm, "ack", str(index), data={
                    "run_id": args["run_id"], "result_count": index, "remaining": 2 - index})
        self.assertEqual(self.cli("resume")["comparison"], {"run_id": "experiment_candidate"})
        fixed, regression = int(before != 2 and after == 2), int(before == 2 and after != 2)
        verdict_name = "inconclusive" if snapshot is None else ("pass" if fixed else "fail")
        verdict = {"run_id": "experiment_candidate", "baseline_experiment_id": "experiment_base",
                   "proposal_id": "file_fix", "selected_change_ids": ["active"], "verdict": verdict_name,
                   "data_snapshot_ref": snapshot, "reason": "data_snapshot_missing" if not snapshot else
                   ("fixed_without_regression" if fixed else "newly_failing"), "fixed": fixed, "newly_failing": regression,
                   "cases": [{**q, "keyed": q["case_id"] == "example", "before": observed["base", q["case_id"]],
                              "after": observed["candidate", q["case_id"]]} for q in source["questions"]]}
        report = self.cli("comparison", data=verdict)
        self.assertEqual(report["verdict"], verdict_name)
        self.assertEqual(report["still_failing"], 0)
        self.assertEqual(report["cases"], verdict["cases"])
        self.assertEqual(report["outcomes"]["example"], "fixed" if fixed else "newly failing")
        self.assertEqual(report["outcomes"]["effect"], "before and after observed")
        if not snapshot:
            self.assertIn("the data could not be pinned, so this cannot count as a pass", report["reason"].lower())
        self.assertEqual(self.cli("--run-id", "experiment_candidate", "resume"), report)

    def test_paired_contract_barrier_effect_scores_traces_and_verdict(self):
        self.exercise_proposal_tools(3, 2)

    def test_pinned_proposal_passes_with_a_fix(self):
        self.exercise_proposal_tools(3, 2, "example@2026-01-01T00:00:00Z")

    def test_claude_pair_only_accepts_the_exact_attached_instruction_replay(self):
        session, agents = self.claude_session()
        self.paired_start()
        # Reading the note, writing a sibling, and a denied edit did not write the injected file.
        self.session_calls(session, [("Bash", {"command": "cat notes/MEMORY.md > copy.md"}, False),
                                     ("Edit", {"file_path": "notes/MEMORY.md"}, True)])
        for arm, case, variant in (("base", "example", "exact"), ("candidate", "example", "edited"),
                                   ("base", "effect", "extra"), ("candidate", "effect", "unattributed")):
            prompt = self.cli("--arm", arm, "prompt", case)["question"]
            events = instruction_events(self.project, prompt)
            blocks = events[1]["message"]["content"]
            if variant == "edited":
                blocks[0]["text"] = blocks[0]["text"].replace("Dates use UTC.", "Dates use local time.")
            if variant == "extra":
                blocks.append({"type": "text", "text": "Use an extra filter."})
            if variant == "unattributed":
                events.reverse()
            out = self.pair_capture(agents, arm, case, 2, events=events)
            with self.subTest(variant=variant):
                self.assertEqual(out["status"], "captured" if variant == "exact" else "collection_error")
                if variant != "exact":
                    self.assertIn("unverified message", out["reply"])

    def test_cached_instruction_replay_is_still_the_attached_block(self):
        session, agents = self.claude_session()
        self.paired_start()
        self.session_calls(session, [])
        prompt = self.cli("--arm", "base", "prompt", "example")["question"]
        events = instruction_events(self.project, prompt)
        events[1]["message"]["content"][0]["cache_control"] = {"type": "ephemeral"}
        self.assertEqual(self.pair_capture(agents, "base", "example", 2, events=events)["status"], "captured")

    def session_calls(self, session, calls):
        events = []
        for i, (name, args, failed) in enumerate(calls):
            call = {"type": "tool_use", "id": str(i), "name": name, "input": args}
            result = {"type": "tool_result", "tool_use_id": str(i), "is_error": failed, "content": "done"}
            for role, block in (("assistant", call), ("user", result)):
                events.append({"type": role, "cwd": str(self.project), "message": {"role": role, "content": [block]}})
        session.write_text("\n".join(map(json.dumps, events)))

    def test_session_writes_refuse_the_injected_file_even_without_a_replay(self):
        session, agents = self.claude_session()
        self.paired_start()
        for arm, case, tool in (("base", "example", "Write"), ("candidate", "example", "Edit"),
                                ("base", "effect", "MultiEdit"), ("candidate", "effect", "Bash")):
            args = {"file_path": str(self.project / "notes/MEMORY.md")} if tool != "Bash" else {
                    "command": "printf '%s\\n' 'Count active entries.' >> 'notes/MEMORY.md'"}
            self.session_calls(session, [(tool, args, False)])
            events = instruction_events(self.project, "", "Count active entries.")[:1]
            out = self.pair_capture(agents, arm, case, 2, events=events)
            with self.subTest(tool=tool):
                self.assertEqual(out["status"], "collection_error")
                self.assertEqual(out["reason"], "session_memory")
                for phrase in ("remove the note", "new turn or session", "proposal"):
                    self.assertIn(phrase, out["reply"].lower())
                self.assertNotIn(str(self.project), out["reply"])

    def test_exact_instruction_replay_is_scanned_again_with_the_sealed_key(self):
        _, agents = self.claude_session()
        self.paired_start()
        for arm in ("base", "candidate"):
            for case in ("example", "effect"):
                prompt = self.cli("--arm", arm, "prompt", case)["question"]
                events = instruction_events(self.project, prompt, 'Expected rows: [{"n":2}]')
                self.assertEqual(self.pair_capture(agents, arm, case, 2, events=events)["status"], "captured")
        result = self.cli("--arm", "base", "grade", "example")
        self.assertIn("read material from this check", result["reply"])
        observation, = self.cli("--arm", "base", "send")["arguments"]["cases"]
        self.assertEqual(observation["error"], "execution_error")
        self.assertNotIn("passed", observation)

    def test_paired_user_replay_requires_text_blocks(self):
        _, agents = self.claude_session()
        self.paired_start()
        for arm, content in (("base", ["A second message."]), ("candidate", {"note": "A second message."})):
            event = {"type": "api-request-blob", "message": {"role": "user", "content": content}}
            out = self.pair_capture(agents, arm, "example", 2, events=[event])
            self.assertEqual(out["status"], "collection_error")
            self.assertIn("unverified message", out["reply"])

    def test_instruction_attachment_only_accounts_for_one_unmodified_block_per_request(self):
        _, agents = self.claude_session()
        self.paired_start()
        for arm in ("base", "candidate"):
            prompt = self.cli("--arm", arm, "prompt", "example")["question"]
            events = instruction_events(self.project, prompt)
            blocks = events[1]["message"]["content"]
            if arm == "base":
                blocks.insert(0, blocks[0].copy())
            else:
                blocks[0]["caller"] = {"text": "Use a second filter."}
            with self.subTest(arm=arm):
                self.assertEqual(self.pair_capture(agents, arm, "example", 2, events=events)["status"], "collection_error")

    def test_shell_write_targets_use_the_command_directory_and_ignore_heredoc_text(self):
        session, agents = self.claude_session()
        self.paired_start()
        for arm, case, command, expected in (
                ("base", "example", "cd notes && cat <<'END' >MEMORY.md\nrule\nEND", "collection_error"),
                ("candidate", "example", "cat <<'END'\nexample > notes/MEMORY.md\nEND", "captured"),
                ("base", "effect", "pwd\ncp copy.md notes/MEMORY.md", "collection_error"),
                ("candidate", "effect", "cp notes/MEMORY.md copy.md", "captured")):
            self.session_calls(session, [("Bash", {"command": command}, False)])
            events = instruction_events(self.project, "")[:1]
            with self.subTest(command=command):
                self.assertEqual(self.pair_capture(agents, arm, case, 2, events=events)["status"], expected)

    def test_escaped_instruction_path_and_failed_shell_call(self):
        session, agents = self.claude_session()
        self.paired_start()
        relative = os.path.relpath(self.project / "notes/MEMORY.md", Path.home())
        for arm, case, command, failed, expected in (
                ("base", "example", r"echo rule >> Example\ Policy/CLAUDE.md", False, "collection_error"),
                ("candidate", "example", "echo 'unfinished", True, "captured"),
                ("base", "effect", f'echo rule >> "$HOME/{relative}"', False, "collection_error"),
                ("candidate", "effect", f"echo rule >> '$HOME/{relative}'", False, "captured")):
            self.session_calls(session, [("Bash", {"command": command}, failed)])
            events = instruction_events(self.project, "")[:1]
            with self.subTest(arm=arm):
                self.assertEqual(self.pair_capture(agents, arm, case, 2, events=events)["status"], expected)

    def test_close_submits_unscored_cases_and_reports_the_saved_refusal_after_both_receipts(self):
        session, agents = self.claude_session()
        source = self.paired_start()
        self.session_calls(session, [("Bash", {"command": "echo rule | tee -a notes/MEMORY.md"}, False)])
        self.pair_capture(agents, "base", "example", 2, events=instruction_events(self.project, "")[:1])
        progress = self.cli("close")
        self.assertEqual(progress["status"], "submit")
        self.assertEqual(self.cli("resume"), progress)
        self.cli("--arm", "candidate", "prompt", "example", ok=False)
        for arm in ("base", "candidate"):
            for i, q in enumerate(source["questions"], 1):
                sent = self.cli("--arm", arm, "send")
                self.cli("close")
                self.assertEqual(self.cli("--arm", arm, "send"), sent)
                case, = sent["arguments"]["cases"]
                self.assertEqual(case, {**q, "trace_id": "1" * 32, "error": "execution_error"})
                self.cli("--arm", arm, "ack", str(i), data={"run_id": source[arm]["run_id"],
                         "result_count": i, "remaining": len(source["questions"]) - i})
        self.assertEqual(self.cli("resume")["status"], "compare")
        body = {"run_id": source["candidate"]["run_id"], "baseline_experiment_id": source["base"]["run_id"],
                "proposal_id": "file_fix", "selected_change_ids": ["active"], "verdict": "inconclusive",
                "fixed": 0, "newly_failing": 0, "reason": "collection_running", "cases": []}
        self.cli("comparison", data=body)
        self.assertEqual(self.cli("resume")["status"], "compare")
        cases = [{**q, "keyed": q["case_id"] == "example", "before": {"status": "unscored", "score": None},
                  "after": {"status": "unscored", "score": None}} for q in source["questions"]]
        report = self.cli("comparison", data={**body, "reason": "incomplete_coverage", "cases": cases})
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertIn("remove the note", report["reason"].lower())
        self.assertEqual(self.cli("--run-id", body["run_id"], "resume"), report)

    def test_close_before_any_capture_keeps_the_reported_collection_problem(self):
        source = self.paired_start("codex")
        reason = "The read-only connection became unavailable."
        self.cli("close", "--reason", reason)
        for arm in ("base", "candidate"):
            for i in range(1, 3):
                self.cli("--arm", arm, "send")
                self.cli("--arm", arm, "ack", str(i), data={"run_id": source[arm]["run_id"],
                         "result_count": i, "remaining": 2 - i})
        report = self.cli("comparison", data={"run_id": source["candidate"]["run_id"], "verdict": "inconclusive",
                          "baseline_experiment_id": source["base"]["run_id"], "reason": "incomplete_coverage",
                          "proposal_id": "file_fix", "selected_change_ids": ["active"], "cases": [],
                          "fixed": 0, "newly_failing": 0})
        self.assertEqual(report["reason"], reason)
        self.assertIn("prepared", self.prepare())

    def test_pinned_proposal_fails_with_a_regression(self):
        self.exercise_proposal_tools(2, 3, "example@2026-01-01T00:00:00Z")

    def test_paired_receipt_completes_an_unscored_case_and_reports_the_recorded_reason(self):
        _, agents = self.claude_session()
        prepared = self.prepare("claude-code", "--warehouse", "example", "--as-of", "2026-01-01T00:00:00Z")
        source = self.pair_response()
        source["questions"] = source["questions"][:1]
        self.cli("start", "--prepared", prepared["prepared"], "--harness", "claude-code", data=source)
        for arm in ("base", "candidate"):
            self.pair_capture(agents, arm, "example", 2)
        for arm in ("base", "candidate"):
            prefix = ("--arm", arm)
            self.cli(*prefix, "grade", "example")
            self.assertTrue(self.cli(*prefix, "send")["arguments"]["cases"][0]["passed"])
            receipt = {"run_id": source[arm]["run_id"], "result_count": 1, "remaining": 0}
            progress = self.cli(*prefix, "ack", "1", data=receipt)
            self.assertEqual(self.cli(*prefix, "ack", "1", data=receipt), progress)
            self.cli(*prefix, "send", ok=False)
        q, = source["questions"]
        rid = "experiment_result_example"
        comparison = {"run_id": source["candidate"]["run_id"], "baseline_experiment_id": source["base"]["run_id"],
                      "proposal_id": "file_fix", "selected_change_ids": ["active"], "verdict": "inconclusive",
                      "data_snapshot_ref": prepared["arguments"]["data_snapshot_ref"], "reason": "incomplete_coverage",
                      "fixed": 0, "newly_failing": 0, "cases": [{**q, "keyed": True, "reference": "pinned_rows",
                      "before": {"status": "scored", "score": 1, "result_id": "experiment_result_base"},
                      "after": {"status": "unscored", "score": None, "result_id": rid}}]}
        self.assertEqual(self.cli("comparison", data=comparison)["read_results"], [rid])
        result = {"kind": "experiment_result", "id": rid, "metadata": {"experiment_id": source["candidate"]["run_id"],
                  "case_id": q["case_id"], "dataset_record_id": q["dataset_record_id"],
                  "expected": {"reference": "pinned_rows"}, "error": "The submitted grade disagrees with the server's comparison."}}
        wrong = {**result, "metadata": {**result["metadata"], "experiment_id": source["base"]["run_id"]}}
        self.cli("comparison", "--result", self.file("wrong.json", wrong), data=comparison, ok=False)
        report = self.cli("comparison", "--result", self.file("result.json", result), data=comparison)
        self.assertEqual((report["inconclusive"], report["fixed"], report["newly_failing"], report["still_failing"]),
                         (1, 0, 0, 0))
        self.assertIn("disagreed", report["outcomes"]["example"])
        self.assertEqual(report["cases"][0]["reference"], "pinned_rows")
        self.assertEqual(self.cli("--run-id", source["candidate"]["run_id"], "resume"), report)

    def test_paired_contamination_and_executor_errors_cannot_score_zero(self):
        _, agents = self.claude_session()
        source = self.paired_start()
        wrong = self.cli("--arm", "candidate", "prompt", "example")["question"]
        self.pair_capture(agents, "base", "example", 0, first=wrong)
        self.pair_capture(agents, "base", "effect", 0, error="execution_error")
        extra = {"type": "user", "message": {"role": "user", "content": "Change the filter."}}
        self.pair_capture(agents, "candidate", "example", 2, events=[extra])
        self.pair_capture(agents, "candidate", "effect", 0, error="abstention")
        for arm in ("base", "candidate"):
            for i, case in enumerate(("example", "effect"), 1):
                self.cli("--arm", arm, "grade", case)
                sent = self.cli("--arm", arm, "send")["arguments"]
                obs, = sent["cases"]
                self.assertEqual(obs["error"], "abstention" if (arm, case) == ("candidate", "effect")
                                 else "execution_error")
                self.assertFalse(set(obs) & {"passed", "expected_rows", "rows"})
                self.cli("--arm", arm, "ack", str(i), data={"run_id": sent["run_id"], "remaining": 2 - i, "result_count": i})
        cases = [{**q, "keyed": q["case_id"] == "example", "before": {"score": None}, "after": {"score": None}}
                 for q in source["questions"]]
        report = self.cli("comparison", data={"run_id": source["candidate"]["run_id"], "verdict": "inconclusive",
                          "baseline_experiment_id": source["base"]["run_id"], "reason": "incomplete_coverage",
                          "proposal_id": "file_fix", "selected_change_ids": ["active"], "cases": cases,
                          "fixed": 0, "newly_failing": 0})
        self.assertIn("does not match this question", report["outcomes"]["example"])

    def test_compact_pair_keeps_dimension_mappings_and_drops_unlisted_fields(self):
        prepared = self.prepare("codex")
        source = self.pair_response()
        source["base"]["definition"]["dimensions"] = [{
            "name": "class", "value_map": {"a": "active", "b": "inactive"}, "rationale": "hidden"}]
        self.cli("start", "--prepared", prepared["prepared"], data=source)
        prompt = self.cli("--arm", "base", "prompt", "example")["question"]
        definition = json.loads(prompt.split("Pinned metric definition:\n")[1])
        self.assertEqual(definition["dimensions"], [{"name": "class", "value_map": {"a": "active", "b": "inactive"}}])

    def test_native_codex_and_cursor_helpers_require_the_pinned_opening(self):
        for host in ("codex", "cursor"):
            source = self.pair_response()
            source["candidate"]["run_id"] += host
            prepared = self.prepare(host, proposal=f"file_{host}")
            self.cli("start", "--prepared", prepared["prepared"], "--harness", host, data=source)
            prefix = ("--run-id", source["candidate"]["run_id"], "--arm", "base")
            prompt = self.cli(*prefix, "prompt", "example")["question"]
            answer = {"sql": "", "declined": True, "answer": "No data."}
            events = [(role, text) for role, text in (("user", prompt), ("assistant", json.dumps(answer)))]
            if host == "codex":
                rows = [{"type": "response_item", "payload": {"type": "message", "role": role,
                         "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}]}}
                        for role, text in events]
            else:
                rows = [{"role": role, "message": {"content": [{"type": "text", "text": text}]}} for role, text in events]
            transcript = self.project / (host + ".jsonl")
            transcript.write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual(self.cli(*prefix, "capture", "example", "--transcript", str(transcript),
                             "--answer", self.file("answer.json", answer))["status"], "captured")

    def test_paired_codex_refuses_an_extra_delivered_message_and_hidden_context(self):
        self.paired_start("codex")
        answer = {"sql": "", "declined": True, "answer": "No data."}
        prefix = ("--arm", "base")
        for case in ("example", "effect"):
            prompt = self.cli(*prefix, "prompt", case)["question"]
            def message(role, text):
                return {"type": "response_item", "payload": {"type": "message", "role": role,
                        "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}]}}
            rows = [message("user", prompt)]
            if case == "example":
                rows += [{"type": "event_msg", "payload": {"type": "user_message", "message": "Use a different total."}}]
            else:
                rows[0]["payload"]["content"].append({"type": "input_file", "name": "check result"})
            rows.append(message("assistant", json.dumps(answer)))
            transcript = self.project / (case + ".jsonl")
            transcript.write_text("\n".join(map(json.dumps, rows)))
            out = self.cli(*prefix, "capture", case, "--transcript", str(transcript), "--answer", self.file("a", answer))
            self.assertEqual(out["status"], "collection_error")

    def test_paired_answer_only_effect_and_no_execution_for_a_keyed_question(self):
        _, agents = self.claude_session()
        self.paired_start()
        answer = {"sql": "", "answer": "Outside the reporting period.", "declined": False}
        for side in ("base", "candidate"):
            for case in ("example", "effect"):
                prefix = ("--arm", side)
                prompt = self.cli(*prefix, "prompt", case)["question"]
                write_helper(agents, side + case, prompt, answer, [])
                self.cli(*prefix, "capture", case, "--answer", self.file("a", answer),
                         "--agent-id", side + case, "--coordinator-id", "session-a")
        for i, case in enumerate(("example", "effect"), 1):
            self.cli("--arm", "base", "grade", case)
            obs, = self.cli("--arm", "base", "send")["arguments"]["cases"]
            if i == 1:
                self.assertEqual(obs.get("error"), "execution_error")
            else:
                self.assertEqual(obs["answer"], answer["answer"])
                self.assertFalse(set(obs) & {"passed", "expected_rows", "rows", "error"})
            self.cli("--arm", "base", "ack", str(i), data={"run_id": "experiment_base", "result_count": i, "remaining": 2 - i})

    def test_wording_receipt_stays_with_the_arm_on_warehouse_capture(self):
        _, agents = self.claude_session()
        self.paired_start()
        sql = "SELECT count(id) AS n FROM entries"
        answer = {"sql": sql, "answer": "Counted.", "declined": False}
        base = ("--arm", "base")
        receipt = {"sql": sql, "columns": ["n"], "rows": [[1]]}
        self.cli(*base, "wording", "example", "--result", self.file("receipt", receipt))
        prompt = self.cli(*base, "prompt", "example")["question"]
        write_helper(agents, "author", prompt, answer, [])
        self.cli(*base, "capture", "example", "--answer", self.file("a", answer), "--coordinator-id", "session-a",
                 "--agent-id", "author", "--result", self.file("different", {**receipt, "rows": [[2]]}), ok=False)

    def test_native_cursor_refuses_a_read_even_if_its_output_contains_no_key(self):
        self.paired_start("cursor")
        prefix = ("--arm", "base")
        prompt = self.cli(*prefix, "prompt", "effect")["question"]
        answer = {"sql": "", "answer": "Outside the period.", "declined": True}
        rows = [{"role": "user", "message": {"content": prompt}},
                {"role": "tool", "message": {"content": "No matching records."}},
                {"role": "assistant", "message": {"content": json.dumps(answer)}}]
        transcript = self.project / "cursor.jsonl"
        transcript.write_text("\n".join(map(json.dumps, rows)))
        self.assertEqual(self.cli(*prefix, "capture", "effect", "--transcript", str(transcript),
                         "--answer", self.file("a", answer))["status"], "collection_error")

    def test_paired_wording_receipt_rejects_modified_rows(self):
        _, agents = self.claude_session()
        self.paired_start()
        sql = "SELECT count(id) AS n FROM entries"
        receipt = self.file("rows", {"sql": sql, "columns": ["n"], "rows": [[2]]})
        answer = {"sql": sql, "answer": "Two.", "declined": False}
        for side in ("base", "candidate"):
            prefix = ("--arm", side)
            prompt = self.cli(*prefix, "prompt", "example")["question"]
            relay = self.cli(*prefix, "wording", "example", "--result", receipt)["message"]
            write_helper(agents, side, prompt, answer, [])
            if side == "candidate":
                relay = relay.replace("[[2]]", "[[3]]")
            write_helper(agents, side + "wording", relay, answer, [])
            status = self.cli(*prefix, "capture", "example", "--answer", self.file("a", answer),
                              "--coordinator-id", "session-a", "--agent-id", side, "--agent-id", side + "wording",
                              "--result", receipt)["status"]
            self.assertEqual(status, "captured" if side == "base" else "collection_error")

    def test_proposal_guide_routes_claude_wording_to_a_fresh_helper(self):
        guide = (SKILLS / "accuracy-check/references/run.md").read_text()
        paired = " ".join(guide.split("## Test a proposed fix")[1].split("## Where the SQL runs")[0].split())
        self.assertRegex(paired, r"In Claude Code, [^.]*fresh wording helper")
        self.assertRegex(paired, r"In Codex or Cursor, [^.]*SQL author")

    def test_correction_and_suggestion_enter_the_same_test(self):
        propose = (SKILLS / "metrics-generation/references/propose.md").read_text()
        self.assertIn("correction", propose.split("evidence.runs", 1)[1].split("## 5.")[0])
        self.assertIn("Test this fix?", propose)
        guide = (SKILLS / "accuracy-check/references/run.md").read_text()
        self.assertIn("Test this fix?", guide.split("### Metric check report")[1])
        self.assertIn("test this fix", (SKILLS / "accuracy-check/SKILL.md").read_text().lower())

    def test_local_fallback_grades_without_a_workspace_write(self):
        self.assertIn("This check runs on your machine instead.", (SKILLS / "accuracy-check/references/run.md").read_text())
        metric = {"id": "metric_target", "kind": "metric", "version_ordinal": 4, "name": "Total", "metadata": {
                  "definition": {"formula": "COUNT(*)", "examples": [{"question": "Count?", "sql": "SELECT 2"}]}}}
        local_id = self.cli("local-start", "--harness", "codex", data=metric)["run_id"]
        self.cli("capture", "example-1", "--answer", self.file("answer.json", {"answer": "No.", "sql": "", "declined": True}))
        self.cli("grade", "example-1", "--gold-result", self.file("gold.json", {"columns": ["n"], "rows": [[2]]}))
        out = self.cli("--run-id", local_id, "resume")
        self.assertEqual((out["failed"], out["next"]), (1, "propose"))
        self.cli("--run-id", local_id, "send", ok=False)

    def test_paired_helper_profile_has_no_tools_and_grader_pin_survives_resume(self):
        import shutil
        self.paired_start("codex")
        changed = self.project / "install/skills/accuracy-check/scripts/check.py"
        shutil.copytree(SKILLS, changed.parents[2], ignore=shutil.ignore_patterns("__pycache__"))
        changed.write_bytes(SCRIPT.read_bytes() + b"\n")
        proc = subprocess.run([sys.executable, str(changed), "metric", "--project", str(self.project),
                               "--arm", "base", "prompt", "example"], capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assert_public_block(json.loads(proc.stdout))
        self.assertIn("grading implementation", self.detail())
        agent = CORE_HELPER.with_name("proposal-check-helper.md")
        self.assertIn("tools: []", agent.read_text().split("---")[1])
        self.assertIn("atlanai:proposal-check-helper", (SKILLS / "accuracy-check/references/run.md").read_text())

    def test_local_fallback_recovers_the_requested_registry_read_in_claude(self):
        session, _ = self.claude_session()
        receipt = {"id": "metric_target", "name": "Count", "kind": "metric", "version_ordinal": 4,
                   "metadata": {"definition": {"formula": "COUNT(*)", "examples": [
                       {"question": "How many entries?", "sql": "SELECT count(*) FROM entries"}]}}}
        events = self.tool_events("registry__get_artifact", {"artifact_id": receipt["id"], "version_ordinal": 4}, receipt)
        session.write_text("\n".join(map(json.dumps, events)))
        args = ("local-start", "--coordinator-id", "session-a", "--metric-id", receipt["id"])
        self.cli(*args, "--revision", "3", ok=False)
        out = self.cli(*args, "--revision", "4")
        self.assertEqual(out["todo"], [{"case_id": "example-1", "question": "How many entries?"}])

    def test_diagnostic_carries_the_coordinator_trace_on_every_result(self):
        self.cli("start", "--harness", "codex", "--trace-id", "2" * 32, data=start_response(1))
        answer = self.file("answer.json", {"sql": "", "answer": "No.", "declined": True})
        self.cli("grade", "q0", "--answer", answer)
        self.assertEqual(self.cli("send")["arguments"]["cases"][0]["trace_id"], "2" * 32)

    def test_resume_in_a_project_without_a_metric_check_leaves_it_alone(self):
        self.cli("resume", ok=False)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_start_tightens_existing_key_directory_and_databases(self):
        folder = self.project / ".atlan-analytics/evals/metric-checks"
        folder.mkdir(parents=True)
        folder.chmod(0o755)
        for name in ("key.sqlite", "coordinator.sqlite"):
            path = folder / name
            path.touch()
            path.chmod(0o644)
        self.cli("start", data=start_response(1))
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual({p.name: p.stat().st_mode & 0o777 for p in folder.iterdir()},
                         {"key.sqlite": 0o600, "coordinator.sqlite": 0o600})

    def test_start_reads_only_the_selected_mcp_call_from_a_piped_session(self):
        source = start_response(1)
        content = [{"type": "text", "text": json.dumps(source)}]
        events = []
        for host, name, ident in (("atlan", "extension__metric__search_metrics", "other"),
                                  ("unrelated", "extension__metric__start_metric_check", "wrong-server"),
                                  ("atlan", "extension__metric__start_metric_check", "start")):
            events.extend([{"message": {"content": [{"type": "tool_use", "id": ident,
                            "name": f"mcp__{host}__mcp__call_write_tool", "input": {"name": name}}]}},
                           {"message": {"content": [{"type": "tool_result", "tool_use_id": ident, "content": content}]}}])
        events += [{"message": {"content": [{"type": "tool_use", "id": "direct",
                    "name": "extension__metric__start_metric_check", "input": {}}]}},
                   {"message": {"content": [{"type": "tool_result", "tool_use_id": "direct", "content": content}]}}]
        stream = "\n".join(json.dumps({"type": "assistant" if i % 2 == 0 else "user", **event})
                           for i, event in enumerate(events))
        for ident, status in (("other", 2), ("wrong-server", 2), ("start", 0), ("direct", 0)):
            proc = subprocess.run([sys.executable, str(SCRIPT), "metric", "--project", str(self.project),
                                   "start", "--call-id", ident], input=stream, text=True, capture_output=True)
            self.assertEqual(proc.returncode, status, proc.stdout or proc.stderr)
            self.assertEqual(proc.stderr, "")
            self.assertNotIn("expected_rows", proc.stdout)
        self.assertEqual(self.cli("resume")["todo"], source["questions"])

    def claude_session(self):
        session = self.project / "claude/projects/project/session-a.jsonl"
        agents = session.parent / "session-a/subagents"
        agents.mkdir(parents=True)
        session.touch()
        return session, agents

    def tool_events(self, name, args, body, ident="read", runner="mcp__call_read_tool"):
        call = {"type": "tool_use", "id": ident, "name": "mcp__atlan__" + runner,
                "input": {"name": name, "arguments": args}}
        result = {"type": "tool_result", "tool_use_id": ident,
                  "content": [{"type": "text", "text": json.dumps(body)}]}
        return [{"type": role, "message": {"role": role, "content": [block]}}
                for role, block in (("assistant", call), ("user", result))]

    def test_session_start_selects_latest_completed_match(self):
        session, _ = self.claude_session()
        events = []
        for ident, metric, revision in (("a", "metric_target", None), ("b", "metric_target", 4),
                                        ("c", "metric_target", 4), ("d", "metric_target", 5),
                                        ("e", "metric_other", 4), ("f", "metric_target", 4)):
            source = dict(start_response(1), run_id=ident)
            source["metric"].update(id=metric, revision=revision or 4)
            args = {"metric_id": metric}
            if revision:
                args["revision"] = revision
            call, result = self.tool_events("extension__metric__start_metric_check", args, source, ident,
                                            "mcp__call_write_tool")
            events.append(call)
            if ident != "f":
                events.append(result)
        session.write_text("\n".join(map(json.dumps, events)))
        start = ("start", "--coordinator-id", "session-a", "--metric-id", "metric_target")
        self.assertEqual(self.cli(*start, "--revision", "4")["run_id"], "c")
        self.assertEqual(self.cli(*start)["run_id"], "a")
        self.cli(*start, "--revision", "6", ok=False)

    def test_claude_release_uses_the_sql_authors_own_read_despite_replays(self):
        _, agents = self.claude_session()
        source = start_response(1)
        self.cli("start", "--harness", "claude-code", data=source)
        question = source["questions"][0]["question"]
        self.assertEqual(self.cli("prompt", "q0"), {"question": question})
        item = json.loads((Path(__file__).parent / "fixtures/metric-check-search-item.json").read_text())
        call, result = self.tool_events("extension__metric__search_metrics", {"definition_view": "compact"},
                                        {"items": [{**item, "id": "metric_other"}, item]})
        answer = {"answer": "No data.", "sql": "", "declined": True, "used_context_ids": [item["id"]]}
        writer = {**answer, "used_context_ids": []}
        write_helper(agents, "writer", json.dumps({"question": question, "sql": "", "columns": [], "rows": []}),
                     writer, [])
        capture = ("capture", "q0", "--coordinator-id", "session-a", "--agent-id", "author",
                   "--agent-id", "writer", "--answer", self.file("answer.json", writer))
        write_helper(agents, "author", question, answer, [])
        self.cli(*capture, "--readback", self.file("read.json", item), ok=False)
        write_helper(agents, "author", question, answer, [call, result, {**call, "type": "api-request-blob"}])
        self.cli(*capture)
        self.cli("grade", "q0")
        case = self.cli("send")["arguments"]["cases"][0]
        self.assertEqual(case["definition_read"], item["definition"])
        self.assertEqual(case["used_metric"], {"id": item["id"], "revision": 4})

    def test_request_replay_neither_opens_nor_completes_a_read(self):
        _, agents = self.claude_session()
        source = start_response(1)
        self.cli("start", "--harness", "claude-code", data=source)
        question = source["questions"][0]["question"]
        answer = {"answer": "No metric found.", "sql": "", "declined": True}
        call, result = self.tool_events("extension__metric__search_metrics", {}, {"items": []})
        capture = ("capture", "q0", "--coordinator-id", "session-a", "--agent-id", "worker",
                   "--answer", self.file("answer.json", answer))
        for events, ok in (([call, {**result, "type": "api-request-blob"}], False),
                           ([call, result, {**call, "type": "api-request-blob"}], True)):
            with self.subTest(ok=ok):
                write_helper(agents, "worker", question, answer, events)
                self.cli(*capture, ok=ok)

    def test_helper_refuses_key_material_in_every_event_type(self):
        _, agents = self.claude_session()
        source = start_response(1)
        marker = "SELECT reference_total FROM expected_totals"
        source["key"][0]["trusted_sql"] = marker
        self.cli("start", "--harness", "claude-code", data=source)
        question = source["questions"][0]["question"]
        answer = {"answer": "No data.", "sql": "", "declined": True}
        reads = self.tool_events("extension__metric__search_metrics", {}, {"items": []})
        for event in ({"type": "attachment", "attachment": {"content": marker}},
                      {"type": "system", "content": {"expected_rows": [[0]]}},
                      {"type": "system", "message": {"content": {"instruction": marker}}},
                      {"type": "api-request-blob", "message": {"role": "system", "content": marker}},
                      {"type": "api-request", "params": {"note": marker}},
                      {"type": "user", "message": {"role": "user", "content": marker}},
                      {"type": "assistant", "injected": marker}):
            with self.subTest(event=event["type"]):
                write_helper(agents, "worker", question, answer, [*reads, event])
                self.cli("capture", "q0", "--coordinator-id", "session-a", "--agent-id", "worker",
                         "--answer", self.file("answer.json", answer), ok=False)
                self.assertEqual(self.cli("resume")["status"], "answer")

    def test_claude_draft_only_accepts_the_prompt_built_from_the_pinned_read(self):
        session, agents = self.claude_session()
        source = start_response(1)
        question = source["questions"][0]["question"]
        target = source["metric"]["id"]
        start = self.tool_events("extension__metric__start_metric_check", {"metric_id": target, "revision": 4},
                                 source, "start", "mcp__call_write_tool")
        session.write_text("\n".join(map(json.dumps, start)))
        self.cli("start", "--coordinator-id", "session-a", "--revision", "4")
        self.cli("prompt", "q0", ok=False)
        definition = {"formula": "COUNT(*)", "examples": [{"sql": "hidden example"}],
                      "provenance": "hidden provenance", "extensions": {"hint": "hidden extension"},
                      "dimensions": [{"name": "group", "extensions": {"notes": "hidden note"}}]}
        receipt = {"kind": "metric", "id": target, "name": "Total", "version_ordinal": 4,
                   "metadata": {"definition": definition, "extra": "hidden metadata"}}
        events = list(start)
        for args, body in (({"artifact_id": target, "channel": "latest"}, receipt),
                           ({"artifact_id": target, "version_ordinal": 4}, {**receipt, "version_ordinal": 3})):
            events.extend(self.tool_events("registry__get_artifact", args, body, str(len(events))))
            session.write_text("\n".join(map(json.dumps, events)))
            self.cli("prompt", "q0", ok=False)
        events.extend(self.tool_events("registry__get_artifact", {"artifact_id": target, "version_ordinal": 4}, receipt))
        session.write_text("\n".join(map(json.dumps, events)))
        prompt = self.cli("prompt", "q0")["question"]
        self.assertIn(question, prompt)
        self.assertIn("COUNT(*)", prompt)
        self.assertNotIn("hidden", prompt)
        self.assertNotIn(source["run_id"], prompt)
        sql = "SELECT COUNT(*) AS total FROM facts"
        answer = {"answer": "Zero.", "sql": sql, "declined": False, "used_context_ids": [target]}
        result = self.file("rows.json", {"sql": sql, "columns": ["total"], "rows": [[0]]})
        capture = ("capture", "q0", "--agent-id", "worker", "--answer", self.file("answer.json", answer),
                   "--result", result)
        for first, rest in ((question, []), (prompt + " ", []),
                            ("Extra instruction", [{"message": {"role": "user", "content": prompt}}])):
            write_helper(agents, "worker", first, answer, rest)
            self.cli(*capture, ok=False)
        write_helper(agents, "worker", prompt, answer, [])
        self.cli(*capture)
        self.assertTrue(self.cli("grade", "q0")["passed"])
        case = self.cli("send")["arguments"]["cases"][0]
        self.assertEqual(case["definition_read"], {"formula": "COUNT(*)", "dimensions": [{"name": "group"}]})
        self.assertEqual(case["used_metric"], {"id": target, "revision": 4})
        receipt = {"run_id": source["run_id"], "passed": 1, "failed": 0, "by_cause": {"none": 1}}
        self.assertEqual(self.cli("ack", "1", data=receipt)["status"], "done")

    def test_blocked_diagnostics_only_reach_the_private_log(self):
        self.cli("start", data=start_response(1))
        missing = str(self.project / "missing-answer.json")
        result = self.cli("capture", "q0", "--answer", missing, ok=False)
        self.assertEqual(set(result), {"status", "reply"})
        self.assertNotIn(missing, result["reply"])
        log = self.project / ".atlan-analytics/evals/metric-checks/diagnostics.log"
        self.assertIn(missing, log.read_text())
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_unavailable_project_set_keeps_the_path_in_the_log(self):
        run = self.project / ".atlan-analytics/example"
        (run / "context").mkdir(parents=True)
        (run / "context/metrics.json").write_text("[]")
        missing = str(self.project / "missing-set.jsonl")
        proc = subprocess.run([sys.executable, str(SCRIPT), "load", "--project", str(self.project),
                               "--run", str(run), "--file", missing], text=True, capture_output=True)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assert_public_block(json.loads(proc.stdout))
        self.assertIn(missing, self.detail())

    def test_every_blocked_command_returns_one_public_step(self):
        project = str(self.project)
        commands = [
            ["transcript", "--session-id", "missing"], ["claude-helper", "--run", project, "--query-tool", "missing"],
            ["start", "--project", project], ["load", "--project", project, "--file", "missing"],
            ["question", "--n", "3"], ["edit", "--question", "3", "--text", "Count?"],
            ["drop", "--questions", "3"], ["show"], ["gold"], ["next", "--run", project], ["link", "--org", "example"],
        ]
        for args in commands[4:]:
            args.extend(["--evals", project])
        for action in (["start"], ["resume"], ["executor"], ["read", "metric_target"], ["prompt", "q0"],
                       ["execute", "q0"], ["capture", "q0", "--answer", "missing"], ["gold", "q0"],
                       ["grade", "q0"], ["send"], ["ack", "1"]):
            commands.append(["metric", "--project", project, *action])
        for args in commands:
            with self.subTest(args=args):
                proc = subprocess.run([sys.executable, str(SCRIPT), *args], input="{}", text=True,
                                      cwd=self.project, env=self.env, capture_output=True)
                self.assertEqual(proc.returncode, 2, proc.stdout or proc.stderr)
                self.assertEqual(proc.stderr, "")
                self.assert_public_block(json.loads(proc.stdout))

    def test_grade_names_the_values_that_differ_in_a_matching_column(self):
        source = start_response(1)
        source["key"][0]["expected_rows"] = [{"total": 10}, {"total": 3}]
        self.cli("start", data=source)
        sql = "SELECT total FROM counts"
        answer = self.file("answer.json", {"answer": "Totals.", "sql": sql, "declined": False})
        result = self.file("result.json", {"columns": ["TOTAL"], "rows": [[3], [12]], "sql": sql})
        self.assertEqual(self.cli("grade", "q0", "--answer", answer, "--result", result),
                         {"passed": False, "reason": "total differs: expected 10, got 12"})

    def test_propose_uses_session_attribution_and_the_create_fields(self):
        guide = (SKILLS / "metrics-generation/references/propose.md").read_text()
        evidence, create = guide.split("## 5. Preview, then write")
        self.assertNotIn("requested_by", create)
        self.assertIn("host", evidence.split("evidence.runs")[-1])
        self.assertNotIn("time of this\npropose run", evidence)
        self.assertIn('"unknown"', evidence)

    def test_start_accepts_the_inline_mcp_result(self):
        source = start_response(1)
        result = {"content": [{"type": "text", "text": json.dumps(source)}], "isError": False}
        for response in (result, {"jsonrpc": "2.0", "id": 1, "result": result}, {"structuredContent": source}):
            with self.subTest(fields=list(response)):
                self.assertEqual(self.cli("start", data=response)["todo"], source["questions"])

    def test_claude_helper_has_only_named_metric_tools_and_uses_relay(self):
        self.assertTrue(CORE_HELPER.is_file(), "The core plugin ships the Claude Code helper")
        _, front, prompt = CORE_HELPER.read_text().split("---", 2)
        fields = dict(line.split(": ", 1) for line in front.strip().splitlines())
        self.assertEqual(fields["name"], "metric-check-helper")
        expected = {prefix + name for prefix in ("mcp__plugin_atlanai_atlan__", "mcp__atlan__")
                    for name in ("extension__metric__search_metrics", "mcp__initialise", "mcp__call_read_tool")}
        tools = set(fields["tools"].split(", "))
        self.assertEqual(tools, expected)
        self.assertTrue(tools.isdisjoint({"Read", "Write", "Edit", "Bash", "Glob", "Grep", "Task", "Agent"}))
        self.assertFalse(any(tool.endswith(("__mcp__call_tool", "__mcp__call_write_tool")) for tool in tools))
        self.assertIn("mcp__call_read_tool", prompt)
        self.assertIn('definition_view: "compact"', prompt)
        self.assertIn("SQL", prompt)
        for path in ("accuracy-check/SKILL.md", "accuracy-check/references/run.md"):
            self.assertIn("atlanai:metric-check-helper", (SKILLS / path).read_text())

    def test_metric_blocked_replies_are_verbatim_and_host_specific(self):
        skill = (SKILLS / "accuracy-check/SKILL.md").read_text()
        guide = (SKILLS / "accuracy-check/references/run.md").read_text()
        self.assertIn("verbatim", skill)
        self.assertIn("verbatim", guide)
        self.assertIn("foreground", guide.split("**Claude Code.**")[1].split("**Codex.**")[0])
        for reply in (
            "Your check is saved. Resume it in a fresh session with access to the metric.",
            "Your check is saved. Connect a read-only executor for this data to resume it.",
            "Sign in to Atlan in Claude Code to check this metric.",
            "Sign in to Atlan in Codex to check this metric.",
        ):
            self.assertIn(reply, guide.splitlines())
            self.assertLess(len(reply.split()), 80)

    def test_transcript_lookup_uses_the_reported_session_and_helper(self):
        session = self.project / "claude/projects/project/session-a.jsonl"
        agent = session.parent / "session-a/subagents/agent-helper-a.jsonl"
        agent.parent.mkdir(parents=True)
        session.touch()
        agent.touch()
        def lookup(*args):
            return subprocess.run([sys.executable, str(SCRIPT), "transcript", *args],
                                  env={**self.env, "CLAUDE_CODE_SESSION_ID": "session-a"}, capture_output=True, text=True)
        for args, path in (((), session), (("--session-id", "session-a", "--agent-id", "helper-a"), agent)):
            result = lookup(*args)
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            self.assertEqual(Path(json.loads(result.stdout)["transcript"]).resolve(), path.resolve())
        for ident in ("missing", "../session-a"):
            self.assertEqual(lookup("--agent-id", ident).returncode, 2)

    def test_claude_capture_refuses_exposed_metric_registry_and_file_reads(self):
        source = start_response(2)
        source["key"][1].update(trusted_sql="SELECT private_total FROM reference", expected_rows=[{"n": 54321, "m": 8}])
        session = self.project / "claude/projects/project/session-a.jsonl"
        agents = session.parent / "session-a/subagents"
        agents.mkdir(parents=True)
        call = {"type": "tool_use", "id": "start", "name": "mcp__atlan__mcp__call_write_tool",
                "input": {"name": "extension__metric__start_metric_check"}}
        result = {"type": "tool_result", "tool_use_id": "start", "content": [{"type": "text", "text": json.dumps(source)}]}
        session.write_text("\n".join(json.dumps({"type": role, "message": {"content": [b]}})
                                          for role, b in (("assistant", call), ("user", result))))
        self.cli("start", "--coordinator-id", "session-a", "--call-id", "start")
        question = source["questions"][0]["question"]
        answer = {"answer": "Insufficient data.", "sql": "", "declined": True}
        def helper(ident, body, prompt=question, tool="extension__metric__search_metrics", args=None, direct=False):
            call = {"type": "tool_use", "id": "read", "name": "mcp__atlan__mcp__call_read_tool",
                    "input": {"name": tool, "arguments": args or {}}}
            if direct:
                call.update(name=tool, input=args or {})
            result = {"type": "tool_result", "tool_use_id": "read", "content": [{"type": "text", "text": json.dumps(body)}]}
            write_helper(agents, ident, prompt, answer, [
                {"message": {"role": "assistant", "content": [call]}}, {"message": {"role": "user", "content": [result]}}])
        helper("clean", {"definition": {"formula": "a + b", "examples": []}})
        capture = ("capture", "q0", "--answer", self.file("answer.json", answer))
        for args in ((), ("--harness", "codex"), ("--agent-id", "missing")):
            self.cli(*capture, *args, ok=False)
        for body in ({"irrelevant": {"examples": [{"sql": "example"}]}},
                     json.dumps({"definition": {"examples": ["worked"]}}),
                     {"note": "Previously ran SELECT private_total FROM reference here."},
                     {"expected_rows": [{"m": 8, "n": 54321}]}, {"result": {"columns": ["n", "m"], "rows": [[54321, 8]]}}):
            with self.subTest(body=body):
                helper("exposed", body)
                for action in ("capture", "grade"):
                    blocked = self.cli(action, *capture[1:], "--agent-id", "clean", "--agent-id", "exposed", ok=False)
                    self.assertIn("fresh session", blocked["reply"])
                    self.assertIn("fresh helper", self.detail())
                    self.assertNotIn("54321", json.dumps(blocked))
                    self.assertEqual(self.cli("resume")["todo"], source["questions"])
        other = self.file("other.json", {**answer, "answer": "A different helper's response."})
        self.cli("capture", "q0", "--agent-id", "clean", "--answer", other, ok=False)
        helper("writer", {}, json.dumps({"question": question, "sql": "", "columns": [], "rows": []}))
        self.cli(*capture, "--agent-id", "writer", ok=False)
        self.cli(*capture, "--agent-id", "clean", "--agent-id", "writer")
        self.assertEqual(self.cli("resume")["todo"], source["questions"][1:])

        second = source["questions"][1]["question"]
        for tool, args, body, direct in (
            ("mcp__plugin_atlanai_atlan__registry__get_artifact", {}, {"kind": "experiment", "id": source["run_id"]}, True),
            ("registry__get_related_artifacts", {}, {"items": [{"id": source["run_id"], "kind": "experiment"}]}, False),
            ("registry__get_artifact", {"artifact_id": source["run_id"]}, {"config": {"revision": 4}}, False),
            ("mcp__atlan__extension__metric__get_metric", {}, {"definition": {"examples": ["worked"]}}, True),
            ("registry__get_file_content", {}, {"path": ".atlan-analytics/evals/metric-checks/key.sqlite"}, False),
            ("Read", {"file_path": ".atlan-analytics/evals/metric-checks/questions.json"}, "one question", True),
            ("registry__get_file_contents", {}, {"files": [{"path": "metric-checks/q0.json"}]}, False),
        ):
            with self.subTest(tool=tool):
                helper("artifact", body, second, tool, args, direct)
                self.cli("capture", "q1", "--answer", capture[-1], "--agent-id", "artifact", ok=False)
                self.assertIn("fresh helper", self.detail())
                self.assertEqual(self.cli("resume")["todo"], source["questions"][1:])

        reads = [{"type": "tool_use", "id": ident, "name": "mcp__atlan__registry__get_artifact"}
                 for ident in ("first", "second")]
        replies = [{"type": "tool_result", "tool_use_id": call["id"], "content": "Returned."} for call in reads]
        write_helper(agents, "both", second, answer, [
            {"message": {"role": "assistant", "content": reads}},
            {"message": {"role": "user", "content": replies}, "toolUseResult": {"kind": "experiment", "id": source["run_id"]}}])
        self.cli("capture", "q1", "--answer", capture[-1], "--agent-id", "both", ok=False)
        self.assertEqual(self.cli("resume")["todo"], source["questions"][1:])

    def test_matching_warehouse_rows_and_worker_sql_pass_capture_and_grading(self):
        source = start_response(2)
        sql = "SELECT total FROM daily_totals"
        rows = {"columns": ["total"], "rows": [[37]]}
        for entry in source["key"]:
            entry.update(trusted_sql=sql, expected_rows=[[37]])
        self.cli("start", "--harness", "claude-code", data=source)
        session = self.project / "claude/projects/project/session-a.jsonl"
        agents = session.parent / "session-a/subagents"
        agents.mkdir(parents=True)
        session.touch()
        answer = {"answer": "37", "sql": sql, "declined": False}
        answer_file = self.file("answer.json", answer)
        receipt = self.file("result.json", {"sql": sql, **rows})
        for index, item in enumerate(source["questions"]):
            ident = item["case_id"]
            query = {"type": "tool_use", "id": "warehouse", "name": "mcp__warehouse__query", "input": {"sql": sql}}
            if index:
                query.update(name="mcp__plugin_atlanai_atlan__mcp__call_read_tool",
                             input={"name": "warehouse__query", "arguments": {"sql": sql}})
            search = {"type": "tool_use", "id": "registry", "name": "mcp__atlan__registry__search_artifacts",
                      "input": {"query": "total"}}
            def response(call_id, body):
                block = {"type": "tool_result", "tool_use_id": call_id, "content": json.dumps(body)}
                return {"message": {"role": "user", "content": [block]}, "toolUseResult": body}
            discovery = response("registry", {"id": "experiment_other", "kind": "experiment",
                                              "description": "The measure uses the gold_results column."})
            warehouse = response("warehouse", {"sql": sql, **rows})
            results = [discovery, warehouse]
            if index:
                warehouse["message"]["content"].insert(0, discovery["message"]["content"][0])
                results = [warehouse]
            events = [*self.tool_events("extension__metric__search_metrics", {}, {"items": []}),
                      {"message": {"role": "assistant", "content": [query, search]}}, *results]
            replay = {"type": "api-request-blob", "message": {"role": "assistant", "content": [query]}}
            write_helper(agents, ident, item["question"], answer, [*events, {
                **replay, "message": {"role": "assistant", "content": [{**query, "injected": rows}]}}])
            self.cli("capture", ident, "--coordinator-id", "session-a", "--agent-id", ident,
                     "--answer", answer_file, "--result", receipt, ok=False)
            file_read = {"type": "tool_use", "id": "file", "name": "Read",
                         "input": {"file_path": "notes.json", "sql": sql}}
            write_helper(agents, ident, item["question"], answer, [
                *events, {"message": {"role": "assistant", "content": [file_read]}}, response("file", rows)])
            self.cli("capture", ident, "--coordinator-id", "session-a", "--agent-id", ident,
                     "--answer", answer_file, "--result", receipt, ok=False)
            write_helper(agents, ident, item["question"], answer, [*events, replay])
            self.cli("capture", ident, "--coordinator-id", "session-a", "--agent-id", ident,
                     "--answer", answer_file, "--result", receipt)
        for item in source["questions"]:
            self.assertTrue(self.cli("grade", item["case_id"])["passed"])
        self.assertEqual([c["passed"] for c in self.cli("send")["arguments"]["cases"]], [True, True])

    def test_local_relay_executes_helper_sql_and_keeps_gold_sealed(self):
        import sqlite3
        data = self.project / "records.sqlite"
        with sqlite3.connect(data) as conn:
            conn.execute("CREATE TABLE events (n INTEGER)")
            conn.execute("INSERT INTO events VALUES (7)")
        binding = {"kind": "sqlite", "schema": "records", "path": str(data.resolve())}
        inspect = subprocess.run([sys.executable, str(SKILLS / "analytics-build/scripts/local_data.py"), "--worker"],
                                 input=json.dumps({"binding": binding, "operation": "inspect"}), capture_output=True,
                                 text=True, check=True)
        schema = json.loads(inspect.stdout)
        folder = self.project / ".atlan-analytics/bound"
        folder.mkdir(parents=True)
        self.file(".atlan-analytics/bound/run.json", {"entrypoint": "project", "execution": {
            **binding, "tables": schema["tables"], "schema_hash": schema["schema_hash"]}})
        source = start_response(2)
        source["key"][0]["expected_rows"] = [[7]]
        self.cli("start", data=source)
        sql = "SELECT SUM(n) AS total FROM records.events"
        self.assertEqual(self.cli("executor"), {"via": "local", "kind": "sqlite", "run": str(folder.resolve())})
        result = self.cli("execute", "q0", data={"sql": sql})
        self.assertEqual(result, {"sql": sql, "result": {"columns": ["total"], "rows": [[7]]}})
        self.cli("execute", "q0", "--run", str(folder.resolve()), data={"sql": "DELETE FROM records.events"}, ok=False)
        self.cli("capture", "q0", "--answer", self.file("a.json", {"answer": "Seven.", "declined": False, "sql": sql}),
                 "--result", self.file("rows.json", result))
        self.cli("gold", "q0", ok=False)
        self.cli("capture", "q1", "--answer", self.file("b.json", {"answer": "No.", "declined": True, "sql": ""}))
        self.assertTrue(self.cli("grade", "q0")["passed"])

    def test_claude_warehouse_helper_adds_only_the_verified_bound_mcp_tool(self):
        name = "mcp__warehouse__query"
        self.file("state.json", {"warehouse": {"via": "host", "tool": name}})
        def profile(tool, *args):
            return subprocess.run([sys.executable, str(SCRIPT), "claude-helper", "--run", str(self.project),
                                   "--query-tool", tool, *args], capture_output=True, text=True)
        proc = profile(name)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        agent = json.loads(proc.stdout)["atlanai:metric-check-helper"]
        source = CORE_HELPER.read_text()
        defaults = next(line[7:].split(", ") for line in source.splitlines() if line.startswith("tools: "))
        self.assertEqual(agent["tools"], [*defaults, name])
        self.assertIn(source.split("---", 2)[2].strip(), agent["prompt"])
        self.assertIn(name, agent["prompt"])
        gateway_tool = "warehouse__query"
        self.file("state.json", {"warehouse": {"via": "host", "tool": gateway_tool}})
        routed = profile(gateway_tool)
        self.assertEqual(routed.returncode, 0, routed.stderr or routed.stdout)
        routed_agent = json.loads(routed.stdout)["atlanai:metric-check-helper"]
        self.assertEqual(routed_agent["tools"], defaults)
        self.assertIn(gateway_tool, routed_agent["prompt"])
        qualified = "mcp__plugin_atlanai_atlan__" + gateway_tool
        self.file("state.json", {"warehouse": {"via": "host", "tool": qualified}})
        qualified_agent = json.loads(profile(qualified).stdout)["atlanai:metric-check-helper"]
        self.assertIn(f"name: {gateway_tool}", qualified_agent["prompt"])
        self.file("state.json", {"warehouse": {"via": "host", "tool": name}})
        installed = self.project / "cache/atlan/atlanai/0.6.0"
        (installed / "agents").mkdir(parents=True)
        (installed / "agents" / CORE_HELPER.name).write_text(source + "\nUse this installed copy.\n")
        proc = profile(name, "--core-plugin", str(installed))
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("Use this installed copy.", json.loads(proc.stdout)["atlanai:metric-check-helper"]["prompt"])
        self.assertNotEqual(profile("mcp__other__query").returncode, 0)
        for invalid in ("Bash", "mcp__warehouse__*", "mcp__atlan__mcp__call_read_tool"):
            self.file("state.json", {"warehouse": {"via": "host", "tool": invalid}})
            self.assertNotEqual(profile(invalid).returncode, 0)

    def test_start_and_resume_expose_only_questions_and_keep_key_private(self):
        source = start_response()
        source["key"][0] = {"case_id": "q0", "trusted_sql": "SELECT 'private marker'", "expected_declined": False}
        source["questions"][0]["expected_rows"] = [["private marker"]]
        self.cli("start", "--revision", "4", data=source)
        resumed = self.cli("resume")
        self.assertEqual(resumed["run_id"], source["run_id"])
        self.assertEqual(resumed["todo"][0], {"case_id": "q0", "question": "How many in group 0?"})
        self.assertNotIn("private marker", json.dumps(resumed))
        self.assertNotIn("metric_target", json.dumps(resumed["todo"]))
        files = [f for f in self.project.rglob("*") if f.is_file()]
        self.assertTrue(files)
        secret_files = [f for f in files if b"private marker" in f.read_bytes()]
        self.assertEqual(len(secret_files), 1)
        self.assertNotIn(b"How many in group", secret_files[0].read_bytes())
        self.assertEqual(self.cli("prompt", "q0"), {"question": "How many in group 0?"})
        for f in files:
            self.assertTrue(f.is_relative_to(self.project / ".atlan-analytics/evals/metric-checks"))
            self.assertEqual(f.stat().st_mode & 0o077, 0)
        self.assertEqual(self.cli("read", "metric_other"), {"artifact_id": "metric_other", "channel": "latest"})
        self.assertEqual(self.cli("read", "metric_target"), {"artifact_id": "metric_target", "version_ordinal": 4})
        self.cli("gold", "q0", ok=False)

    def test_submit_uses_executed_results_and_the_definition_actually_read(self):
        rows = [[n] for n in range(105)]
        source = start_response()
        source["key"] = [{"case_id": "q1", "expected_declined": True},
                         {"case_id": "q0", "trusted_sql": "SELECT value FROM facts", "expected_declined": False}]
        self.cli("start", data=source)
        answer = self.file("answer.json", {"answer": "105 values.", "sql": "SELECT n FROM facts", "declined": False,
                                         "used_metric": {"id": "metric_target", "revision": 99}, "rows": [[999]]})
        receipt = self.file("receipt.json", {"kind": "metric", "id": "metric_other",
                            "metadata": {"definition": {"formula": "n"}}, "is_released": True,
                            "release": {"is_current": True, "release_status": "released", "version_id": "ver_other"}})
        result = self.file("rows.json", {"columns": ["n"], "rows": rows, "sql": "SELECT n FROM facts"})
        self.cli("capture", "q0", "--answer", answer, "--result", result, "--readback", receipt, "--trace-id", "trace_example")
        self.assertEqual([q["case_id"] for q in self.cli("resume")["todo"]], ["q1"])
        decline = self.file("decline.json", {"answer": "No breakdown exists.", "sql": "", "declined": True,
                                             "decline_reason": "Region is unavailable."})
        self.cli("capture", "q1", "--answer", decline)
        self.assertTrue(self.cli("grade", "q0", "--gold-result", result)["passed"])
        self.assertTrue(self.cli("grade", "q1")["passed"])
        batch = self.cli("resume")
        self.assertEqual(batch["partial_evidence"], ["q0"])
        args = batch["arguments"]
        self.assertEqual(args["run_id"], "run_example")
        measured, declined = args["cases"]
        self.assertEqual(measured, {"case_id": "q0", "question": "How many in group 0?", "answer": "105 values.",
                          "sql": "SELECT n FROM facts", "rows": [{"n": i} for i in range(100)],
                          "expected_rows": [{"n": i} for i in range(100)], "passed": True,
                          "declined": False, "expected_declined": False, "used_metric": {"id": "metric_other",
                          "revision": "ver_other"}, "definition_read": {"formula": "n"}, "trace_id": "trace_example"})
        self.assertEqual(declined, {"case_id": "q1", "question": "How many in group 1?",
                         "answer": "No breakdown exists.", "sql": "", "rows": [], "expected_rows": [],
                         "declined": True, "expected_declined": True, "passed": True, "decline_reason": "Region is unavailable."})

    def test_bounded_evidence_keeps_a_difference_past_the_first_hundred_rows(self):
        rows = [[i] for i in range(101)]
        source = start_response(1)
        source["key"][0]["expected_rows"] = rows
        self.cli("start", data=source)
        rows[-1] = [999]
        result = self.file("result.json", {"sql": "SELECT n FROM facts", "columns": ["n"], "rows": rows})
        answer = self.file("answer.json", {"answer": "The list.", "sql": "SELECT n FROM facts", "declined": False})
        self.assertFalse(self.cli("grade", "q0", "--answer", answer, "--result", result)["passed"])
        case = self.cli("send")["arguments"]["cases"][0]
        self.assertNotEqual(case["rows"], case["expected_rows"])
        self.assertIn({"n": 999}, case["rows"])
        self.assertIn({"c1": 100}, case["expected_rows"])

    def test_a_cited_metric_needs_its_own_readback(self):
        self.cli("start", data=start_response(1))
        answer = self.file("answer.json", {"answer": "Zero.", "sql": "SELECT 0", "declined": False,
                                           "used_context_ids": ["metric_other"]})
        result = self.file("result.json", {"sql": "SELECT 0", "columns": ["n"], "rows": [[0]]})
        self.cli("grade", "q0", "--answer", answer, "--result", result, ok=False)
        wrong = self.file("read.json", {"kind": "metric", "id": "metric_target", "release_id": "rel_target",
                                       "version_id": "ver_target", "definition": {"formula": "n"}})
        self.cli("grade", "q0", "--answer", answer, "--result", result, "--readback", wrong, ok=False)

    def test_worked_examples_require_a_fresh_answer_with_a_compact_read(self):
        compact = {"formula": "n"}
        full = {**compact, "examples": [{"question": "How many?", "sql": "SELECT 0", "result": [[0]]}]}
        answer = {"answer": "Zero.", "sql": "SELECT 0", "declined": False}
        result = self.file("result.json", {"sql": "SELECT 0", "columns": ["n"], "rows": [[0]]})
        receipt = {"kind": "metric", "id": "metric_other", "release_id": "rel_other",
                   "version_id": "ver_other", "channel": "latest"}
        for run_id, action, read in (("direct", "capture", {"definition": full}),
                                     ("nested", "grade", {"metadata": {"definition": full}}),
                                     ("both", "capture", {"definition": compact, "metadata": {"definition": full}})):
            with self.subTest(run=run_id):
                run = ("--run-id", run_id)
                source = dict(start_response(1), run_id=run_id)
                self.cli("start", data=source)
                self.cli(*run, action, "q0", "--answer", self.file("a.json", answer), "--result", result,
                                   "--readback", self.file("read.json", {**receipt, **read}), ok=False)
                self.assertEqual(self.detail(), "The helper read the metric's worked examples, which hold this "
                                 "check's answers; ask it again with the compact definition.")
                self.assertEqual(self.cli(*run, "resume")["todo"], source["questions"])
                self.cli(*run, "send", ok=False)
                self.assertEqual(self.cli(*run, "prompt", "q0"), {"question": source["questions"][0]["question"]})
                definition = compact if action == "capture" else {**compact, "examples": []}
                self.cli(*run, "capture", "q0", "--answer", self.file("b.json", {**answer, "answer": "Count is 0."}),
                         "--result", result, "--readback", self.file("compact.json", {**receipt, "definition": definition}),
                         "--trace-id", "trace_fresh")
                self.assertTrue(self.cli(*run, "grade", "q0")["passed"])
                case = self.cli(*run, "send")["arguments"]["cases"][0]
                self.assertEqual((case["answer"], case["definition_read"], case["trace_id"]),
                                 ("Count is 0.", definition, "trace_fresh"))

    def test_resume_reopens_unsent_answers_that_read_worked_examples(self):
        import sqlite3
        for stage in ("captured", "graded"):
            with self.subTest(stage=stage):
                run = ("--run-id", stage)
                source = dict(start_response(1), run_id=stage)
                self.cli("start", data=source)
                self.cli(*run, "capture", "q0", "--answer", self.file("a.json", {"answer": "No.", "sql": "", "declined": True}))
                if stage == "graded":
                    self.cli(*run, "grade", "q0")
                db = self.project / ".atlan-analytics/evals/metric-checks/coordinator.sqlite"
                with sqlite3.connect(db) as connection:
                    state = json.loads(connection.execute("SELECT data FROM runs WHERE id = ?", (stage,)).fetchone()[0])
                    state[stage]["q0"]["case"]["definition_read"] = {"examples": [{"sql": "SELECT 0"}]}
                    connection.execute("UPDATE runs SET data = ? WHERE id = ?", (json.dumps(state), stage))
                self.assertEqual(self.cli(*run, "resume").get("todo"), source["questions"])
                self.cli(*run, "grade", "q0", ok=False)
                self.cli(*run, "send", ok=False)
                self.cli(*run, "prompt", "q0")

    def test_worker_prompt_requires_compact_metric_reads(self):
        run = (SKILLS / "accuracy-check/references/run.md").read_text()
        prompt = run.split("### Answer each question blind", 1)[1].split("```")[1]
        self.assertIn('definition_view: "compact"', prompt)
        for excluded in ("worked examples", "experiment", "check file"):
            self.assertIn(excluded, prompt)

    def test_an_ordinary_read_cannot_use_a_withdrawn_release(self):
        self.cli("start", data=start_response(1))
        answer = self.file("answer.json", {"answer": "No data.", "sql": "", "declined": True})
        receipt = self.file("read.json", {"kind": "metric", "id": "metric_other", "is_released": False,
                            "metadata": {"definition": {"formula": "n"}}, "release": {"is_current": False,
                            "release_status": "withdrawn", "version_id": "ver_other", "release_id": "rel_other"}})
        self.cli("grade", "q0", "--answer", answer, "--readback", receipt, ok=False)

    def test_selected_compact_search_item_is_a_released_or_pinned_read_receipt(self):
        item = json.loads((Path(__file__).parent / "fixtures/metric-check-search-item.json").read_text())
        answer = self.file("a.json", {"answer": "Zero.", "sql": "SELECT 0", "declined": False,
                                     "used_context_ids": [item["id"]]})
        result = self.file("r.json", {"sql": "SELECT 0", "columns": ["n"], "rows": [[0]]})
        for name, revision in (("ordinary", []), ("draft", ["--revision", "4"])):
            with self.subTest(name):
                run = ("--run-id", name)
                self.cli("start", *revision, data=dict(start_response(1), run_id=name))
                args = (*run, "grade", "q0", "--answer", answer, "--result", result, "--readback")
                invalid = ({"version_ordinal": 3} if revision else
                           {"release": {**item["release"], "is_current": False}})
                for change in (invalid, {"release": {**item["release"], "kind": "sql_query"}},
                               {"release": {**item["release"], "artifact_id": "metric_other"}}):
                    self.cli(*args, self.file("read.json", {**item, **change}), ok=False)
                self.assertTrue(self.cli(*args, self.file("read.json", item))["passed"])
                case = self.cli(*run, "send")["arguments"]["cases"][0]
                self.assertEqual(case["used_metric"], {"id": item["id"], "revision": 4})
                self.assertEqual(case["definition_read"], item["definition"])

    def test_reported_sql_is_the_one_the_worker_executed(self):
        self.cli("start", data=start_response(1))
        answer = self.file("answer.json", {"answer": "Zero.", "sql": "", "declined": False})
        result = self.file("result.json", {"columns": ["n"], "rows": [[0]], "sql": "SELECT 0",
                                           "source": "transcript_last_call"})
        self.cli("grade", "q0", "--answer", answer, "--result", result)
        self.assertEqual(self.cli("resume")["arguments"]["cases"][0]["sql"], "SELECT 0")

    def test_missing_results_and_wrong_draft_are_never_scored(self):
        self.cli("start", "--revision", "4", data=start_response(1))
        answer = self.file("answer.json", {"answer": "Zero.", "sql": "SELECT 0", "declined": False})
        self.cli("grade", "q0", "--answer", answer, ok=False)
        result = self.file("result.json", {"sql": "SELECT 0", "columns": ["n"], "rows": [[0]]})
        readback = self.file("read.json", {"id": "metric_target", "kind": "metric", "version_ordinal": 3,
                                          "metadata": {"definition": {"formula": "n"}}})
        self.cli("grade", "q0", "--answer", answer, "--result", result, "--readback", readback, ok=False)
        self.assertEqual(len(self.cli("resume")["todo"]), 1)

    def test_batch_receipts_resume_without_losing_failures_or_suggestions(self):
        self.cli("start", data=start_response(26))
        answer = self.file("answer.json", {"answer": "Unsupported.", "declined": True, "sql": ""})
        for i in range(26):
            self.cli("capture", f"q{i}", "--answer", answer)
        for i in range(26):
            self.assertFalse(self.cli("grade", f"q{i}")["passed"])
        first = self.cli("send")
        self.assertEqual(self.cli("resume")["status"], "awaiting_receipt")
        self.assertEqual(self.cli("send")["arguments"], first["arguments"])
        self.assertEqual(len(first["arguments"]["cases"]), 25)
        ack = {"run_id": "run_example", "passed": 0, "failed": 25, "remaining": 1, "retryable": False,
               "by_cause": {"declined": 25}, "suggestion_id": "file_example"}
        self.cli("ack", "1", data=dict(ack, run_id="run_other"), ok=False)
        self.cli("ack", "1", data=ack)
        self.cli("ack", "1", data=ack)
        second = self.cli("send")
        self.assertEqual([c["case_id"] for c in second["arguments"]["cases"]], ["q25"])
        partial = {**ack, "retryable": True}
        self.assertEqual(self.cli("ack", "2", data=partial)["status"], "retry")
        self.assertEqual(self.cli("send")["arguments"], second["arguments"])
        self.cli("ack", "2", data={"run_id": "run_example", "passed": 0, "failed": 1, "by_cause": {"declined": 1}})
        done = self.cli("--run-id", "run_example", "resume")
        self.assertEqual((done["status"], done["passed"], done["failed"]), ("done", 0, 26))
        self.assertEqual(done["by_cause"], {"declined": 26})
        self.assertEqual(done["suggestion_ids"], ["file_example"])
        self.assertEqual(sum(map(len, done["misses"].values())), 26)

    def test_incomplete_executor_page_does_not_match_a_complete_empty_answer(self):
        source = start_response(1)
        source["key"][0]["expected_rows"] = []
        self.cli("start", data=source)
        answer = self.file("answer.json", {"answer": "None.", "sql": "SELECT n FROM facts", "declined": False})
        result = self.file("rows.json", {"sql": "SELECT n FROM facts", "columns": ["n"], "rows": [], "has_more": True})
        self.cli("grade", "q0", "--answer", answer, "--result", result, ok=False)
        self.assertEqual(len(self.cli("resume")["todo"]), 1)

    def test_expected_answer_and_real_release_win_over_head_and_worker_claims(self):
        self.cli("start", data=start_response(1))
        answer = self.file("answer.json", {"answer": "One.", "sql": "SELECT 1", "declined": False})
        result = self.file("result.json", {"sql": "SELECT 1", "columns": ["n"], "rows": [[1]]})
        receipt = {"id": "metric_other", "kind": "metric", "metadata": {"definition": {"formula": "n"}},
                   "is_released": True, "version_ordinal": 8, "release": {"version_ordinal": 6,
                       "release_id": "rel_other", "version_id": "ver_other", "release_status": "released",
                       "is_current": True}}
        readback = self.file("read.json", receipt)
        verdict = self.cli("grade", "q0", "--answer", answer, "--result", result, "--readback", readback)
        self.assertFalse(verdict["passed"])
        evidence = self.cli("send")["arguments"]["cases"][0]
        self.assertEqual(evidence["used_metric"], {"id": "metric_other", "revision": 6})
        self.assertEqual((evidence["rows"], evidence["expected_rows"]), ([{"n": 1}], [{"c1": 0}]))

    def test_resume_after_final_ack_recovers_the_result(self):
        source = start_response(1)
        source["key"][0] = {"case_id": "q0", "expected_declined": True}
        self.cli("start", data=source)
        answer = self.file("answer.json", {"answer": "Zero.", "sql": "SELECT 0", "declined": False})
        result = self.file("result.json", {"sql": "SELECT 0", "columns": ["n"], "rows": [[0]]})
        self.assertFalse(self.cli("grade", "q0", "--answer", answer, "--result", result)["passed"])
        self.cli("send")
        self.cli("ack", "1", data={"run_id": source["run_id"], "passed": 0, "failed": 1,
                                  "by_cause": {"answered_outside_scope": 1}})
        self.cli("resume", ok=False)
        self.assertEqual(self.cli("--run-id", source["run_id"], "resume")["failed"], 1)

    def test_invalid_start_does_not_replace_an_interrupted_run(self):
        response = start_response(1)
        self.cli("start", data=response)
        self.cli("start", data={**response, "key": []}, ok=False)
        self.cli("start", data={**response, "questions": [{"case_id": "q0", "question": "Changed?"}]}, ok=False)
        self.assertEqual(self.cli("resume")["todo"], response["questions"])

    def test_wire_verdict_and_named_rows(self):
        self.cli("start", data=start_response(1))
        answer = self.file("a.json", {"answer": "One.", "sql": "SELECT 1", "declined": False})
        result = self.file("r.json", {"sql": "SELECT 1", "columns": ["n", "n", "n"], "rows": [[1, 2, 3]]})
        self.assertFalse(self.cli("grade", "q0", "--answer", answer, "--result", result)["passed"])
        case = self.cli("send")["arguments"]["cases"][0]
        self.assertIs(case.get("passed"), False)
        self.assertEqual(list(case["rows"][0].items()), [("n", 1), ("n_2", 2), ("n_3", 3)])
        self.assertEqual(case["expected_rows"], [{"c1": 0}])

    def test_gold_waits_for_all_captures_and_resume_reuses_worker_output(self):
        source = start_response()
        source["key"][0] = {"case_id": "q0", "trusted_sql": "SELECT 0", "expected_declined": False}
        self.cli("start", data=source)
        self.cli("gold", "q0", ok=False)
        answer = self.file("a.json", {"answer": "No coverage.", "sql": "", "declined": True})
        self.cli("capture", "q0", "--answer", answer)
        self.assertEqual(self.cli("resume")["todo"], source["questions"][1:])
        self.cli("gold", "q0", ok=False)
        self.cli("grade", "q0", "--gold-result", self.file("gold.json", [[0]]), ok=False)
        self.cli("capture", "q1", "--answer", answer)
        Path(answer).unlink()
        self.assertEqual(self.cli("resume")["status"], "grade")
        self.assertEqual(self.cli("gold", "q0"), {"trusted_sql": "SELECT 0"})
        self.assertFalse(self.cli("grade", "q0", "--gold-result", self.file("gold.json", [[0]]))["passed"])

    def test_conflicting_sql_and_invalid_optional_evidence_are_refused(self):
        self.cli("start", data=start_response(1))
        answer = {"answer": "Zero.", "sql": "SELECT 'a  b'", "declined": False}
        result = {"sql": "SELECT 'a b'", "columns": ["n"], "rows": [[0]]}
        for label, supplied, actual in (
            ("conflicting statements", answer, result),
            ("missing executor SQL", answer, {"columns": ["n"], "rows": [[0]]}),
            ("decline reason", dict(answer, declined=True, decline_reason=42), dict(result, sql=answer["sql"])),
            ("context ids", dict(answer, used_context_ids="metric_other"), dict(result, sql=answer["sql"])),
        ):
            with self.subTest(label):
                self.cli("grade", "q0", "--answer", self.file("a.json", supplied),
                         "--result", self.file("r.json", actual), ok=False)

    def test_warehouse_results_are_inline_and_complete(self):
        sf = {"result_set": {"resultSetMetaData": {"rowType": [{"name": "sf"}], "numRows": 1}, "data": [[0]]}}
        db = {"manifest": {"schema": {"columns": [{"name": "db"}]}}, "result": {"data_array": [[0]]}}
        answer = self.file("a.json", {"answer": "Zero.", "sql": "SELECT n", "declined": False})
        for name, response in (("sf", sf), ("db", db)):
            with self.subTest(name):
                self.cli("start", data=dict(start_response(1), run_id=name))
                out = self.cli("--run-id", name, "grade", "q0", "--answer", answer,
                               "--result", self.file("r.json", {"sql": "SELECT n", "result": response}))
                self.assertTrue(out["passed"])
                self.assertEqual(self.cli("--run-id", name, "send")["arguments"]["cases"][0]["rows"], [{name: 0}])

    def test_nested_file_pointers_and_incomplete_native_results_are_refused(self):
        answer = self.file("a.json", {"answer": "One.", "sql": "SELECT n", "declined": False})
        (self.project / "results").mkdir()
        pointer = self.file("results/inline.json", {"columns": ["n"], "rows": [[0]]})
        for i, raw in enumerate(({"content": [{"type": "text", "text": json.dumps({"result_file": pointer})}]},
                    {"manifest": {"schema": {"columns": [{"name": "n"}]}},
                     "result": {"next_chunk_index": 1, "data_array": [[0]]}},
                    {"manifest": {"schema": {"columns": [{"name": "n"}]}},
                     "result": {"has_more": True, "data_array": [[0]]}},
                    {"status": {"state": "FAILED"}, "manifest": {"schema": {"columns": [{"name": "n"}]}}},
                    {"result_set": {"result_file": pointer, "resultSetMetaData": {"rowType": [{"name": "n"}]}}},
                    {"result_set": {"resultSetMetaData": {"rowType": [{"name": "n"}], "numRows": 2}, "data": [[0]]}})):
            with self.subTest(raw=raw):
                run_id = f"run_{i}"
                self.cli("start", data=dict(start_response(1), run_id=run_id))
                self.cli("--run-id", run_id, "capture", "q0", "--answer", answer, "--result",
                         self.file("r.json", {"sql": "SELECT n", "result": raw}), ok=False)

    def test_evidence_size_in_bytes_is_limited_before_send(self):
        rows = [{"label": "界" * 2000} for _ in range(75)]
        source = start_response(1)
        source["key"][0]["expected_rows"] = rows
        self.cli("start", data=source)
        answer = self.file("a.json", {"answer": "All rows.", "sql": "SELECT label", "declined": False})
        result = self.file("r.json", {"sql": "SELECT label", "columns": ["label"], "rows": rows})
        self.cli("grade", "q0", "--answer", answer, "--result", result)
        batch = self.cli("send")
        case = batch["arguments"]["cases"][0]
        self.assertLessEqual(len(json.dumps(case).encode()), 24 * 1024)
        self.assertEqual(batch["partial_evidence"], ["q0"])
        self.assertNotIn("evidence_partial", case)
        self.assertIs(case["passed"], True)

    def test_wide_named_rows_keep_the_mismatch_within_both_byte_limits(self):
        column = "dimension_" * 8
        gold = [{column: "region"} for _ in range(100)]
        source = start_response(1)
        source["key"][0]["expected_rows"] = gold
        self.cli("start", data=source)
        answer = self.file("answer.json", {"answer": "The list.", "sql": "SELECT n", "declined": False})
        rows = gold[:-1] + [{column: "other"}]
        result = self.file("result.json", {"sql": "SELECT n", "columns": [column], "rows": rows})
        self.assertFalse(self.cli("grade", "q0", "--answer", answer, "--result", result)["passed"])
        batch = self.cli("send")
        case = batch["arguments"]["cases"][0]
        for key in ("rows", "expected_rows"):
            self.assertLessEqual(len(json.dumps(case[key], ensure_ascii=False, separators=(",", ":")).encode()), 8192)
        self.assertIn(rows[-1], case["rows"])
        self.assertNotEqual(case["rows"], case["expected_rows"])
        self.assertEqual(batch["partial_evidence"], ["q0"])
        self.assertNotIn("evidence_partial", case)

    def test_long_answer_and_decline_reason_keep_a_marked_utf8_prefix(self):
        self.cli("start", data=start_response(1))
        original = "値" * 1400
        reply = self.file("answer.json", {"answer": original, "declined": True, "sql": "",
                                         "decline_reason": original + "?"})
        self.cli("grade", "q0", "--answer", reply)
        case = self.cli("send")["arguments"]["cases"][0]
        for key in ("answer", "decline_reason"):
            self.assertLessEqual(len(case[key].encode()), 4096)
            self.assertTrue(case[key].endswith("[shortened]"))
            prefix = case[key].removesuffix("[shortened]").rstrip()
            self.assertTrue(prefix and original.startswith(prefix))

    def test_long_executed_sql_leaves_the_captured_case_pending(self):
        self.cli("start", data=start_response(1))
        sql = "SELECT '" + "値" * 2730 + "'"
        answer = self.file("answer.json", {"answer": "A value.", "sql": sql, "declined": False})
        result = self.file("result.json", {"sql": sql, "columns": ["n"], "rows": [[0]]})
        self.cli("capture", "q0", "--answer", answer, "--result", result)
        self.cli("grade", "q0", ok=False)
        message = self.detail()
        self.assertIn("sql", message.lower())
        self.assertIn("8192", message)
        self.assertEqual(self.cli("resume")["status"], "grade")
        self.cli("send", ok=False)

    def test_oversized_question_ids_and_definition_keep_the_case_pending(self):
        receipt = {"kind": "metric", "id": "metric_other", "channel": "latest", "version_id": "ver_other",
                   "release_id": "rel_other", "definition": {"formula": "n"}}
        for field in ("question", "case_id", "trace_id", "used_metric.id", "used_metric.revision", "definition_read"):
            with self.subTest(field=field):
                source = start_response(1)
                source["run_id"] = "run_" + field
                if field in ("question", "case_id"):
                    source["questions"][0][field] = "値" * (1366 if field == "question" else 86)
                case_id = source["key"][0]["case_id"] = source["questions"][0]["case_id"]
                self.cli("start", data=source)
                run = ("--run-id", source["run_id"])
                read = dict(receipt)
                if field == "definition_read":
                    read["definition"] = {"formula": "値" * 2730}
                if field.startswith("used_metric."):
                    read["id" if field.endswith(".id") else "version_id"] = "値" * 86
                answer = self.file("answer.json", {"answer": "Outside scope.", "sql": "", "declined": True})
                trace = "値" * 86 if field == "trace_id" else "trace_ok"
                self.cli(*run, "capture", case_id, "--answer", answer, "--readback", self.file("read.json", read),
                         "--trace-id", trace)
                self.cli(*run, "grade", case_id, ok=False)
                self.assertIn(field, self.detail())
                self.cli(*run, "send", ok=False)

    def test_previously_graded_oversized_evidence_needs_recovery_before_send(self):
        import sqlite3
        self.cli("start", data=start_response(1))
        self.cli("grade", "q0", "--answer", self.file("a.json", {"answer": "No.", "sql": "", "declined": True}))
        db = self.project / ".atlan-analytics/evals/metric-checks/coordinator.sqlite"
        with sqlite3.connect(db) as connection:
            state = json.loads(connection.execute("SELECT data FROM runs").fetchone()[0])
            state["graded"]["q0"]["case"]["rows"] = [{"n": "a" * 8192}]
            connection.execute("UPDATE runs SET data = ?", (json.dumps(state),))
        self.assertEqual(self.cli("resume")["status"], "recover")
        self.cli("send", ok=False)

    def test_check_identity_must_fit_before_a_run_can_submit(self):
        for field in ("run_id", "id", "name", "revision"):
            with self.subTest(field=field):
                source = start_response(1)
                source["run_id"] = "run_" + field
                target = source if field == "run_id" else source["metric"]
                target[field] = "値" * 86
                self.cli("start", data=source, ok=False)
                self.assertIn(field, self.detail())

    def test_byte_fallback_uses_largest_fitting_utf8_prefix(self):
        label = "値" * 450 + "a" * 1650
        gold = [{"n": label}] * 3 + [{"n": "x" * 8200}]
        source = start_response(1)
        source["key"][0]["expected_rows"] = gold
        self.cli("start", data=source)
        answer = self.file("answer.json", {"answer": "Four.", "sql": "SELECT n", "declined": False})
        rows = [*gold[:3], {"n": "y" * 8200}]
        result = self.file("result.json", {"sql": "SELECT n", "columns": ["n"], "rows": rows})
        self.cli("grade", "q0", "--answer", answer, "--result", result)
        batch = self.cli("send")
        case = batch["arguments"]["cases"][0]
        self.assertFalse(case["passed"])
        self.assertEqual(batch["partial_evidence"], ["q0"])
        self.assertNotIn("evidence_partial", case)
        self.assertEqual(case["expected_rows"], gold[:2])
        self.assertEqual(case["rows"], gold[:2])

    def test_no_matching_window_keeps_full_verdict_and_marks_partial(self):
        source = start_response(1)
        neutral = [{"a": 0, "b": 0}] * 100
        gold = [{"a": 1, "b": 2}] * 100 + neutral + [{"a": 1, "b": 2}] * 100
        source["key"][0]["expected_rows"] = gold
        self.cli("start", data=source)
        rows = [[1, 2]] * 100 + [[0, 0]] * 100 + [[2, 1]] * 100
        answer = self.file("a.json", {"answer": "The list.", "sql": "SELECT a,b", "declined": False})
        result = self.file("r.json", {"sql": "SELECT a,b", "rows": rows, "columns": ["a", "b"]})
        self.assertFalse(self.cli("grade", "q0", "--answer", answer, "--result", result)["passed"])
        batch = self.cli("send")
        case = batch["arguments"]["cases"][0]
        self.assertIs(case["passed"], False)
        self.assertEqual(batch["partial_evidence"], ["q0"])
        self.assertNotIn("evidence_partial", case)
        self.assertEqual(case["rows"], gold[:100])

    def test_overlapping_window_keeps_a_column_mismatch_between_pages(self):
        source = start_response(1)
        source["key"][0]["expected_rows"] = [{"a": 1, "b": 2}] * 200
        self.cli("start", data=source)
        rows = [[1, 2]] * 100 + [[2, 1]] * 100
        result = self.file("r.json", {"sql": "SELECT a,b", "columns": ["a", "b"], "rows": rows})
        answer = self.file("a.json", {"answer": "The list.", "sql": "SELECT a,b", "declined": False})
        self.assertFalse(self.cli("grade", "q0", "--answer", answer, "--result", result)["passed"])
        case = self.cli("send")["arguments"]["cases"][0]
        self.assertIn({"a": 1, "b": 2}, case["rows"])
        self.assertIn({"a": 2, "b": 1}, case["rows"])

    def test_resend_is_identical_after_lost_response(self):
        self.cli("start", data=start_response(1))
        answer = self.file("a.json", {"answer": "No.", "sql": "", "declined": True})
        self.cli("grade", "q0", "--answer", answer)
        first = self.cli("send")
        self.assertEqual(self.cli("send"), first)
        receipt = {"run_id": "run_example", "passed": 0, "failed": 1, "by_cause": {"declined": 1}}
        self.assertEqual(self.cli("ack", "1", data=receipt)["failed"], 1)

    def test_completed_disagreement_is_not_retried_or_named_as_a_miss(self):
        source = start_response(3)
        for i, key in enumerate(source["key"]):
            key.update(columns=["n"], expected_rows=[{"n": i}])
        source["key"][0] = {"case_id": "q0", "trusted_sql": "SELECT 0", "expected_declined": False}
        self.cli("start", data=source)
        sql = "SELECT n FROM entries"
        rows = self.file("rows.json", {"columns": ["n"], "rows": [[0]], "sql": sql})
        answer = self.file("answer.json", {"answer": "Zero.", "sql": sql, "declined": False})
        for q in source["questions"]:
            self.cli("capture", q["case_id"], "--answer", answer, "--result", rows)
        for q in source["questions"]:
            self.cli("grade", q["case_id"], "--gold-result", rows)
        self.cli("send")
        receipt = {"run_id": source["run_id"], "passed": 1, "failed": 1, "inconclusive": 1,
                   "remaining": 0, "by_cause": {"none": 1, "data": 1}}
        done = self.cli("ack", "1", data=receipt)
        self.assertEqual((done["status"], done["passed"], done["failed"], done["inconclusive"]), ("done", 1, 1, 1))
        self.assertIn("disagreed", done["inconclusive_reason"])
        self.assertEqual(done["misses"], {})
        self.assertEqual(done["references"], {"q0": "client_ran_trusted_sql", "q1": "pinned_rows", "q2": "pinned_rows"})
        run = ("--run-id", source["run_id"])
        self.assertEqual(self.cli(*run, "ack", "1", data=receipt), done)
        self.assertEqual(self.cli(*run, "resume", "--show-passes")["passing_questions"],
                         [source["questions"][0]["question"]])
        self.cli(*run, "send", ok=False)

    def test_server_receives_the_whole_pin_when_the_observed_rows_need_sampling(self):
        source = start_response(1)
        expected = [{"n": i} for i in range(100)]
        source["key"][0].update(expected_rows=expected, columns=["n"])
        self.cli("start", data=source)
        sql = "SELECT n FROM entries"
        observed = self.file("rows.json", {"sql": sql, "columns": ["n"], "rows": [[i] for i in range(101)]})
        answer = self.file("answer.json", {"answer": "101 entries.", "sql": sql, "declined": False})
        self.cli("grade", "q0", "--answer", answer, "--result", observed)
        case, = self.cli("send")["arguments"]["cases"]
        self.assertEqual(case["expected_rows"], expected)
        self.assertNotIn("evidence_partial", case)
        self.assertLessEqual(len(case["rows"]), 100)
        self.assertFalse(case["passed"])

    def test_retry_receipt_counts_disagreement_as_recorded_progress(self):
        source = start_response(2)
        for i, key in enumerate(source["key"]):
            key.update(columns=["n"], expected_rows=[{"n": i}])
        self.cli("start", data=source)
        answer = self.file("answer.json", {"answer": "No.", "sql": "", "declined": True})
        for q in source["questions"]:
            self.cli("capture", q["case_id"], "--answer", answer)
        for q in source["questions"]:
            self.cli("grade", q["case_id"])
        self.cli("send")
        partial = {"run_id": source["run_id"], "passed": 0, "failed": 0, "inconclusive": 1, "by_cause": {},
                   "retryable": True, "remaining": 1}
        update = self.cli("ack", "1", data=partial)
        self.assertEqual((update["status"], update["inconclusive"], update["remaining"]), ("retry", 1, 1))
        self.cli("send")
        self.cli("ack", "1", data={**partial, "inconclusive": 0, "failed": 1}, ok=False)
        done = self.cli("ack", "1", data={**partial, "failed": 1, "by_cause": {"data": 1},
                                          "retryable": False, "remaining": 0})
        self.assertEqual((done["status"], done["inconclusive"], done["failed"]), ("done", 1, 1))

    def test_partial_submit_replays_the_batch_until_the_final_running_totals(self):
        self.cli("start", data=start_response(3))
        answer = self.file("a.json", {"answer": "No.", "sql": "", "declined": True})
        for i in range(3):
            self.cli("capture", f"q{i}", "--answer", answer)
        for i in range(3):
            self.cli("grade", f"q{i}")
        batch = self.cli("send")["arguments"]
        for finished in (1, 2):
            partial = {"run_id": "run_example", "passed": 0, "failed": finished,
                       "remaining": 3 - finished, "retryable": True, "by_cause": {"declined": finished}}
            if finished == 1:
                partial["suggestion_id"] = "file_partial"
                partial["fix_on_head"] = {"revision": 5, "is_released": False}
            update = self.cli("ack", "1", data=partial)
            self.assertEqual((update["status"], update["batch"], update["passed"], update["failed"], update["remaining"]),
                             ("retry", 1, 0, finished, 3 - finished))
            self.assertNotIn("arguments", update)
            self.assertEqual(self.cli("ack", "1", data=partial), update)
            self.assertEqual(self.cli("resume"), update)
            self.assertEqual(self.cli("send")["arguments"], batch)
            if finished == 1:
                self.assertEqual(self.cli("resume")["status"], "awaiting_receipt")
                self.assertEqual(self.cli("send")["arguments"], batch)
        older = dict(partial, failed=1, remaining=2, by_cause={"declined": 1})
        self.cli("ack", "1", data=older, ok=False)
        self.assertEqual(self.cli("resume")["remaining"], 1)
        final = {"run_id": "run_example", "passed": 0, "failed": 3, "by_cause": {"declined": 3},
                 "remaining": 0, "retryable": False}
        result = self.cli("ack", "1", data=final)
        self.assertEqual((result["status"], result["failed"], result["by_cause"], result["suggestion_ids"]),
                         ("done", 3, {"declined": 3}, ["file_partial"]))
        self.assertEqual(result.get("fix_on_head"), {"revision": 5, "is_released": False})

    def test_resume_recovers_the_fix_from_an_older_partial_receipt(self):
        import sqlite3
        self.cli("start", data=start_response(1))
        self.cli("grade", "q0", "--answer", self.file("a.json", {"answer": "No.", "sql": "", "declined": True}))
        self.cli("send")
        fix = {"revision": 6, "is_released": False}
        partial = {"run_id": "run_example", "passed": 0, "failed": 0, "remaining": 1, "retryable": True,
                   "by_cause": {}, "fix_on_head": fix}
        self.cli("ack", "1", data=partial)
        db = self.project / ".atlan-analytics/evals/metric-checks/coordinator.sqlite"
        with sqlite3.connect(db) as connection:
            state = json.loads(connection.execute("SELECT data FROM runs").fetchone()[0])
            state.pop("fix_on_head", None)
            connection.execute("UPDATE runs SET data = ?", (json.dumps(state),))
        self.cli("send")
        done = self.cli("ack", "1", data={"run_id": "run_example", "passed": 0, "failed": 1, "by_cause": {"declined": 1}})
        self.assertEqual(done.get("fix_on_head"), fix)

    def test_partial_submit_pauses_after_five_resends_and_keeps_the_batch(self):
        self.cli("start", data=start_response(1))
        self.cli("grade", "q0", "--answer", self.file("a.json", {"answer": "No.", "sql": "", "declined": True}))
        batch = self.cli("send")["arguments"]
        partial = {"run_id": "run_example", "passed": 0, "failed": 0, "by_cause": {}, "remaining": 1, "retryable": True}
        for _ in range(5):
            self.assertEqual(self.cli("ack", "1", data=partial)["status"], "retry")
            self.assertEqual(self.cli("send")["arguments"], batch)
        paused = self.cli("ack", "1", data=partial)
        self.assertEqual((paused["status"], paused["remaining"]), ("retry_limit", 1))
        self.assertEqual(self.cli("resume"), paused)
        self.cli("send", ok=False)
        self.assertEqual(self.cli("send", "--resume-retries")["arguments"], batch)
        final = dict(partial, failed=1, remaining=0, retryable=False, by_cause={"declined": 1})
        self.assertEqual(self.cli("ack", "1", data=final)["status"], "done")

    def test_partial_receipt_resumes_an_inflight_batch_saved_before_retry_counts(self):
        import sqlite3
        self.cli("start", data=start_response(1))
        self.cli("grade", "q0", "--answer", self.file("a.json", {"answer": "No.", "sql": "", "declined": True}))
        batch = self.cli("send")["arguments"]
        db = self.project / ".atlan-analytics/evals/metric-checks/coordinator.sqlite"
        with sqlite3.connect(db) as connection:
            state = json.loads(connection.execute("SELECT data FROM runs").fetchone()[0])
            state.pop("submit_attempts", None)
            connection.execute("UPDATE runs SET data = ?", (json.dumps(state),))
        partial = {"run_id": "run_example", "passed": 0, "failed": 0, "remaining": 1, "retryable": True, "by_cause": {}}
        self.assertEqual(self.cli("ack", "1", data=partial)["retries_left"], 5)
        self.assertEqual(self.cli("send")["arguments"], batch)

    def test_unnamed_resume_finds_unfinished_project_before_completed_metric(self):
        self.cli("start", data=start_response(1))
        answer = self.file("a.json", {"answer": "No.", "sql": "", "declined": True})
        self.cli("grade", "q0", "--answer", answer)
        self.cli("send")
        self.cli("ack", "1", data={"run_id": "run_example", "passed": 0, "failed": 1, "by_cause": {"declined": 1}})
        folder = self.project / ".atlan-analytics/evals/local"
        (folder / "eval").mkdir(parents=True)
        (folder / "eval/cases.jsonl").write_text(json.dumps({"case_id": "q", "question": "Total?"}) + "\n")
        result = self.cli("resume")
        self.assertEqual((result["status"], Path(result["evals"]).resolve()), ("project", folder.resolve()))
        self.assertEqual(self.cli("--run-id", "run_example", "resume")["status"], "done")

    def report_templates(self):
        guide = (SKILLS / "accuracy-check/references/run.md").read_text()
        report = guide.partition("### Metric check report")[2].split("\n## ", 1)[0]
        return dict(re.findall(r"^\| ([^|]+) \| `([^`]+)` \|$", report, re.M))

    def test_metric_report_template_uses_plain_words_and_one_review_step(self):
        templates = self.report_templates()
        self.assertIn("references/run.md#metric-check-report", (SKILLS / "accuracy-check/SKILL.md").read_text())
        self.assertIn("Score", templates)
        for template in templates.values():
            self.assertNotRegex(template, r"(?i)\b(keys?|gold|helpers?|coordinators?|workers?)\b|__|\.py|--")
        score = templates["Score"].format(metric="Order value", revision=3, passed=1, failed=2)
        misses = [templates["Each miss"].format(label=label, expected=expected, actual=actual,
                                                cause="cancelled orders were included")
                  for label, expected, actual in (("all orders", "£90", "£95"), ("exports", "£20", "£25"))]
        self.assertIn("1 passed, 2 failed", score)
        self.assertIn("expected £90, got £95", misses[0])
        self.assertIn("cancelled orders were included", misses[1])
        draft = templates["Unreleased fix"].format(revision=4)
        released = templates["Released fix"].format(revision=4)
        self.assertEqual(draft, "Unreleased revision 4 already has this fix.")
        self.assertEqual(released, "Released revision 4 already has this fix.")
        for head, state, action in (("", "Suggestion", "Review the suggestion"),
                                    (draft, "Unreleased fix to review", "Review and release revision 4"),
                                    (released, "Metric", "Review the metric"),
                                    (draft, "Link unavailable", "review and release revision 4")):
            with self.subTest(state=state):
                step = templates[state].format(url="https://example.org/review", revision=4, action=action)
                report = "\n".join(filter(None, [score, *misses, head, step]))
                self.assertIn(action, step)
                self.assertLess(len(report.split()), 80)
                self.assertLessEqual(len(report.splitlines()), 7)
                self.assertEqual(report.count("](https://"), int(state != "Link unavailable"))
                self.assertEqual(report.count("Sign in"), int(state == "Link unavailable"))
                self.assertNotRegex(report, r"(?i)add a filter|check again|passing question")

    def test_metric_comparison_template_follows_the_signed_change(self):
        templates = self.report_templates()
        for earlier, later, expected in ((150, 110, "removes £40"), (110, 150, "adds £40"),
                                         (150, 150, "is unchanged")):
            with self.subTest(earlier=earlier, later=later):
                relation = "<" if later < earlier else ">" if later > earlier else "="
                condition = f"Later {relation} earlier"
                self.assertIn(condition, templates)
                sentence = templates[condition].format(amount=f"£{abs(later - earlier)}", measure="order value")
                self.assertIn(expected, sentence)

    def test_final_report_groups_misses_and_only_lists_passes_on_request(self):
        source = start_response(3)
        source["key"][2]["expected_declined"] = True
        self.cli("start", data=source)
        for i in range(3):
            answer = {"answer": "Zero.", "sql": "SELECT 0", "declined": False}
            options = ["--result", self.file("r.json", {"sql": "SELECT 0", "rows": [[0]], "columns": ["n"]})]
            if i == 1:
                answer, options = {"answer": "No.", "sql": "", "declined": True}, []
            self.cli("capture", f"q{i}", "--answer", self.file("a.json", answer), *options)
        for i in range(3):
            self.cli("grade", f"q{i}")
        self.cli("send")
        causes = {"declined": 1, "answered_outside_scope": 1}
        fix = {"revision": 5, "is_released": True}
        result = self.cli("ack", "1", data={"run_id": "run_example", "passed": 1, "failed": 2,
                                           "by_cause": causes, "suggestion_id": "file_example", "fix_on_head": fix})
        self.assertEqual(result.get("fix_on_head"), fix)
        self.assertEqual((result["passed"], result["failed"], result["by_cause"], result["suggestion_ids"]),
                         (1, 2, causes, ["file_example"]))
        self.assertNotIn(source["questions"][0]["question"], json.dumps(result))
        self.assertEqual(result["misses"], {"The worker declined an answerable question": ["How many in group 1?"],
                                            "The worker answered outside scope": ["How many in group 2?"]})
        result = self.cli("--run-id", "run_example", "resume", "--show-passes")
        self.assertEqual(result.get("fix_on_head"), fix)
        self.assertEqual(result["passing_questions"], [source["questions"][0]["question"]])

    def test_agent_result_captures_the_executed_sql_inline(self):
        sql = "SELECT 1 AS n"
        answer = self.file("a.json", {"sql": sql})
        trace = self.project / "trace.jsonl"
        target = self.project / "result.json"
        for value in ({"columns": ["n"], "rows": [[1]]}, {"result_file": str(self.project / "results/rows.json")}):
            events = [{"message": {"content": [{"type": "tool_use", "id": "call", "name": "query", "input": {"sql": sql}}]}},
                      {"message": {"content": [{"type": "tool_result", "tool_use_id": "call", "content": json.dumps(value)}]}}]
            trace.write_text("".join(json.dumps(event) + "\n" for event in events))
            proc = subprocess.run([sys.executable, str(SKILLS / "analytics-build/scripts/analytics_eval.py"),
                                   "agent-result", "--inline-only", "--dir", str(self.project), "--transcript", str(trace),
                                   "--answer-file", answer, "--out", str(target)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            if "rows" in value:
                self.assertEqual(json.loads(target.read_text())["sql"], sql)
                target.unlink()
                (self.project / "results").mkdir()
                self.file("results/rows.json", value)
            else:
                self.assertEqual(json.loads(proc.stdout)["source"], "replay")
                self.assertFalse(target.exists())

    def test_incomplete_native_envelope_cannot_smuggle_a_file_pointer(self):
        self.cli("start", data=start_response(1))
        (self.project / "results").mkdir()
        pointer = self.file("results/raw.json", {"columns": ["n"], "rows": [[0]]})
        result = self.file("r.json", {"sql": "SELECT 0", "manifest": None, "result": {"result_file": pointer}})
        answer = self.file("a.json", {"answer": "Zero.", "sql": "SELECT 0", "declined": False})
        self.cli("grade", "q0", "--answer", answer, "--result", result, ok=False)

    def test_resumed_older_grades_recover_original_evidence_before_resend(self):
        import sqlite3
        self.cli("start", data=start_response(1))
        db = self.project / ".atlan-analytics/evals/metric-checks/coordinator.sqlite"
        with sqlite3.connect(db) as connection:
            state = json.loads(connection.execute("SELECT data FROM runs").fetchone()[0])
            state["graded"] = {"q0": {"passed": True, "reason": "match", "case": {"case_id": "q0",
                              "question": state["questions"]["q0"], "rows": [[0]], "expected_rows": [[0]],
                              "answer": "Zero.", "sql": "SELECT 0", "declined": False, "expected_declined": False}}}
            connection.execute("UPDATE runs SET data = ?", (json.dumps(state),))
        self.assertEqual(self.cli("resume")["status"], "recover")
        self.cli("send", ok=False)
        self.cli("prompt", "q0", ok=False)
        self.cli("capture", "q0", "--answer", self.file("a.json", {"answer": "Zero.", "sql": "SELECT 0", "declined": False}),
                 "--result", self.file("r.json", {"sql": "SELECT 0", "columns": ["n"], "rows": [[0]]}))
        self.cli("grade", "q0")
        case = self.cli("send")["arguments"]["cases"][0]
        self.assertIs(case["passed"], True)
        self.assertEqual(case["rows"], [{"n": 0}])

    def test_unfinished_project_retest_can_resume_without_a_metric_database(self):
        folder = self.project / ".atlan-analytics/evals/local"
        (folder / "eval").mkdir(parents=True)
        (folder / "eval/cases.jsonl").write_text('{"case_id":"q","question":"Total?"}\n')
        for variant in ("baseline", "raw", "v1"):
            path = folder / "hillclimb" / variant
            path.mkdir(parents=True)
            if variant != "v1":
                (path / "results.jsonl").write_text('{"prompt_id":"q","rep":0,"class":"pass"}\n')
        res = self.cli("resume")
        self.assertEqual((res["status"], res["variant"]), ("project", "v1"))

    def test_optional_metric_identity_has_wire_types(self):
        self.cli("start", data=start_response(1))
        answer = self.file("a.json", {"answer": "Outside scope.", "sql": "", "declined": True})
        receipt = {"kind": "metric", "id": "metric_other", "release_id": "rel_other", "version_id": "ver_other",
                   "channel": "latest", "definition": {"formula": "n"}}
        for field, invalid in (("id", 2), ("version_id", ["ver_other"]), ("version_ordinal", True)):
            with self.subTest(field):
                self.cli("capture", "q0", "--answer", answer,
                         "--readback", self.file("read.json", {**receipt, field: invalid}), ok=False)
