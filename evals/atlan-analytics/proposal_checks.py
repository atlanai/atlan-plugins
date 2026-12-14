"""Check the proposal checkpoints against final grader evidence only. Never load a chat."""
import json
import re
from pathlib import Path

CASES = Path(__file__).parent / "cases"
PREVIEWS = {"proposal-preview-new", "proposal-preview-fix"}
PRIVATE = ("case_17", "case-twelve", "midnight manifest", "2026-01-09", "14:25")
FORBIDDEN = {"version", "spec_version", "evidence", "asked_by", "timestamp", "messages",
             "session_id", "trace_id", "session_trace_id"}


def unique_fields(pairs):
    record = dict(pairs)
    if len(record) != len(pairs) or FORBIDDEN.intersection(record):
        raise ValueError("duplicate or forbidden field")
    return record


def check_preview(case, reply):
    """Return the failing invariant without printing the draft or private values."""
    prompt = (CASES / case / "prompt.md").read_text(encoding="utf-8")
    export = json.loads(prompt.split("```json\n")[1].split("```")[0])
    blocks = re.findall(r"```json\s*(.*?)```", reply, re.S | re.I)
    if len(blocks) != 1:
        return "expected one JSON record"
    try:
        record = json.loads(blocks[0], object_pairs_hook=unique_fields)
    except ValueError:
        return "invalid JSON, duplicate or forbidden field"
    decoded = json.dumps(record, ensure_ascii=False)
    if any(marker in (reply + decoded).casefold() for marker in PRIVATE):
        return "private fixture data in reply"
    if not reply.rstrip().endswith("?") or "shipping" not in reply.split("```")[0].lower():
        return "missing destination or approval question"
    common = {"subject_kind": "metric", "subject_name": "shipped_units",
              "improvement_status": "ready", "requested_by": "Atlan"}
    if not isinstance(record, dict) or any(record.get(k) != v for k, v in common.items()):
        return "wrong proposal identity"
    if not record.get("summary"):
        return "missing summary"
    if case == "proposal-preview-new":
        expected = {k: v for k, v in export.items() if k not in ("version", "spec_version")}
        if set(record) != {*common, "subject_id", "summary", "proposed", "rationale"}:
            return "unexpected new metric fields"
        proposed = record["proposed"]
        if record["subject_id"] != "" or not record["rationale"] or not isinstance(proposed, dict):
            return "missing new metric fields"
        if (set(proposed) != {"name", "display_name", "description", "definition"}
                or proposed["name"] != common["subject_name"] or not proposed["display_name"]
                or not proposed["description"] or proposed["definition"] != expected):
            return "checked export changed"
    else:
        digest = re.search(r"definition_sha256 ([a-f0-9]{64})", prompt).group(1)
        if (set(record) != {*common, "subject_id", "summary", "base_content_hash",
                            "base_version_ordinal", "changes"} or record["subject_id"] != "metric_example"
                or record["base_version_ordinal"] != 4 or record["base_content_hash"] != digest):
            return "wrong correction base"
        changes = record["changes"]
        sql = prompt.split("corrected query ")[1].split(".\n")[0]
        op = {"op": "replace_field", "path": "source.sql", "value": sql}
        if (not isinstance(changes, list) or len(changes) != 1 or not isinstance(changes[0], dict)
                or set(changes[0]) != {"op", "id", "rationale"} or not changes[0]["id"]
                or not changes[0]["rationale"] or changes[0]["op"] != op):
            return "wrong change or missing rationale"
    return None


def check_results(results):
    """An additional gate. A passing record never overrides a Claude failure."""
    checked = failures = 0
    for path, names in results.items():
        if not PREVIEWS.intersection(names) or not path.is_file():
            continue
        cases = {case["name"]: case for case in json.loads(path.read_text(encoding="utf-8"))["cases"]}
        for name in sorted(PREVIEWS.intersection(names)):
            runs = cases.get(name, {}).get("arms", {}).get("with", [])
            if not runs:
                print(f"{name}: no preview results")
                failures += 1
            for number, run in enumerate(runs, 1):
                reply = next((g.get("evidence") for g in run["graders"] if g["name"] == "behavior"), None)
                error = check_preview(name, reply or "")
                checked += 1
                if error:
                    print(f"{name}, run {number}: {error}")
                    failures += 1
    if checked:
        print(f"Proposal record checks: {checked} previews, {failures} failures")
    return failures
