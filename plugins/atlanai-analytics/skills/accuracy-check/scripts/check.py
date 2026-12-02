#!/usr/bin/env python3
"""check.py: run any eval set against the context built in a project.

An eval set is a JSONL file in <project>/.atlan-analytics/evals/sets/, one question per line: {"id",
"question", "sql"}, plus optional "tests" (the metric it checks), "from" (where the question came
from) and "note" (the rule the SQL encodes). A generated set and a brought one look the same.

    python3 check.py metric --project <project> [--run-id <id>] <action>
    python3 check.py start --project <project> [--run <run-dir>]
    python3 check.py load --project <project> --file <set.jsonl> [--run <run-dir>]
    python3 check.py gold --evals <eval-dir> [--transcript <file> ...]
    python3 check.py show --evals <eval-dir>
    python3 check.py edit --evals <eval-dir> --question <number> --text "<new wording>"
    python3 check.py drop --evals <eval-dir> --questions <numbers or ids>
    python3 check.py next --evals <eval-dir> --run <run-dir>
    python3 check.py link --evals <eval folder> --org <organization slug>

`start` finds the built run, where its context lives, how its SQL is executed and the sets the
project holds. `load` puts a set in a fresh eval folder in .atlan-analytics/evals/ and gets each question's
trusted answer. On a run bound to a local database it runs each trusted SQL there and sets the
questions up for scoring. On a warehouse run nothing on this machine can run SQL, so `load` writes
each trusted SQL to a file and returns `pending_gold`: the host runs each one with the warehouse
query tool, and `gold` reads the results (from the transcript of the agent that ran them, or from
result files) and sets the questions up for scoring. `link` gives the Atlan pages of a saved check:
the agent's runs and the last run. `next`, after the result, names what to add next from what the
run could not read or left out. Every command prints one JSON object; exit 2 means something
the person must supply. Standard library only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, nullcontext
import datetime
import hashlib
from itertools import accumulate
import json
import os
import pathlib
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid

BUILD = pathlib.Path(__file__).resolve().parents[2] / "analytics-build" / "scripts"
RUNNER, HARNESS = BUILD / "project.py", BUILD / "analytics_eval.py"
sys.path.insert(0, str(BUILD))
import python_version  # noqa: E402

python_version.require()

from eval_runs import Blocked, execution, find_run, load, questions, questions_chip, questions_folder, set_key, use_case  # noqa: E402
from run_facts import report_name  # noqa: E402
import layout  # noqa: E402


def dump(path: pathlib.Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, default=str))


def _values(node):
    """Every leaf value of a save's id map, flat or grouped by kind."""
    if isinstance(node, dict):
        for v in node.values():
            yield from _values(v)
    elif isinstance(node, list):
        for v in node:
            yield from _values(v)
    else:
        yield node


def saved_to(run: pathlib.Path):
    """The Atlan workspace the run's context was saved to, or None for this machine only:
    the run's publication receipt, else what a save recorded beside the context."""
    ws = ((load(run / "run.json", {}) or {}).get("publication") or {}).get("workspace_id")
    # The save's approved plan is written by code, whatever shape the save's own records take.
    auth = load(run / "authorization.json", {}) or {}
    if not ws and auth.get("approved_plans") and str(auth.get("workspace_id") or "").startswith("workspace_"):
        return auth["workspace_id"]
    for f in [] if ws else sorted((run / "context").glob("published*.json")):
        rec = load(f)
        for r in rec if isinstance(rec, list) else [rec]:
            if isinstance(r, dict) and str(r.get("workspace_id") or "").startswith("workspace_"):
                return r["workspace_id"]
    # A save's id map names no workspace; the approved plan beside it does.
    ids = load(run / "context" / "published.json", {}) if not ws else {}
    if any(str(v).startswith(("metric_", "sql_query_")) for v in _values(ids)):
        ws = (load(run / "authorization.json", {}) or {}).get("workspace_id")
    return ws


def evals_dir(project: pathlib.Path, run: pathlib.Path) -> pathlib.Path:
    """A fresh eval folder for this run: a scored set never changes, so a repeat check gets -2, -3."""
    base = layout.evals(project) / run.name
    n, ev = 1, base
    while (ev / "hillclimb").exists() or (ev / "work").exists():
        n += 1
        ev = base.with_name(f"{run.name}-{n}")
    return ev


def _written(line: str) -> bool:
    try:
        return json.loads(line).get("generated") is True
    except (ValueError, AttributeError):
        return False


def sets(project: pathlib.Path) -> list:
    found = []
    for f in sorted((layout.evals(project) / "sets").glob("*.jsonl")):
        rows = [l for l in f.read_text().splitlines() if l.strip()]
        # eval-generation marks each question it wrote; a set the person brought carries no mark.
        written = bool(rows) and all(_written(l) for l in rows)
        found.append({"file": str(f), "name": f.stem, "questions": len(rows), "written": written})
    return found


def checks(project: pathlib.Path, run: pathlib.Path) -> list:
    """The checks already scored on this run, oldest first: read only when the person asks to
    compare with one. A new request to check accuracy never starts from these."""
    found = []
    for ev in sorted(layout.evals(project).glob(run.name + "*"), key=lambda p: p.stat().st_mtime):
        runs = sorted(d.name for d in (ev / "hillclimb").glob("*") if (d / "results.jsonl").is_file())
        if runs:
            spec = load(ev / "work" / "spec.json", {}) or {}
            found.append({"evals": str(ev), "set": spec.get("name"), "questions": len(spec.get("records") or []),
                          "runs": runs,
                          "scored_at": datetime.datetime.fromtimestamp(
                              max((ev / "hillclimb" / r / "results.jsonl").stat().st_mtime for r in runs),
                              datetime.timezone.utc).isoformat(timespec="minutes")})
    return found


def cmd_start(a) -> dict:
    project = pathlib.Path(a.project)
    run = find_run(project, a.run)
    found = sets(project)
    # Every check runs the raw-source pass beside the context pass, whoever starts it: a person
    # asking here directly, the build or the demo. There is no way to leave it out.
    before_after = True
    out = {"status": "ok", "run": str(run), "context_saved_to": saved_to(run),
           "use_case": use_case(run), "execution": execution(run), "sets": found,
           "before_after": before_after,
           "checks": checks(project, run),
           "new_check": "Every request to check accuracy starts a new eval folder. Use `checks` only "
                        "when the person asks to compare with an earlier run.",
           # A check that starts on an agent built earlier opens with what it holds.
           **show_agent(run)}
    if not found:
        out["next"] = "generate"
        return out
    # The one set is the questions written for this agent: the person picked the check, and "Which questions?" offered
    # only those (2026-11-26).
    if len(found) == 1 and found[0]["written"]:
        return {**out, "next": "load", "load": found[0]["file"]}
    # With a set the person brought, they choose, even when it is the only one: a caller that skips
    # this question tests questions nobody picked.
    q = lambda n: f"{n} question{'' if n == 1 else 's'}"  # noqa: E731
    names = ", ".join(f"{s['name']} ({q(s['questions'])})" for s in found)
    out["ask"] = {
        "question": "Which questions should I test your agent with?",
        "text": ("I test your agent on questions with known answers. "
                 f"This folder has {len(found)} set{'s' if len(found) != 1 else ''}: {names}.\n"
                 "Each question is answered in a fresh chat with metrics, "
                 "and in a second with column names only. I compare both answers with the known one. "
                 "Which questions should I test your agent with?"),
        "options": [{"label": f"{s['name']} ({q(s['questions'])})",
                     "description": "Written earlier from what your team already asks, each with its known answer."
                     if s["written"] else "Your own questions, each with its known answer."} for s in found]
                   + [{"label": f"Write {a.questions} new questions",
                       "description": "From what your team already asks, in dashboard tiles and past queries."}]}
    return out


MAX_ROWS = 100  # a trusted result longer than this is a list of records, not an answer


def _keep(res: dict):
    """Why a trusted result cannot anchor a question, or None when it can."""
    if res.get("error"):
        return str(res["error"])[:300]
    if res.get("truncated"):
        return "the result was cut short"
    if not res.get("rows"):
        return "returned nothing"
    if len(res["rows"]) > MAX_ROWS:
        return f"{len(res['rows'])} rows: a list too long for one question to answer"
    return None


def gold_local(run: pathlib.Path, ev: pathlib.Path, records: list) -> dict:
    """Run each trusted SQL on the run's bound database. One that fails or returns nothing leaves the set."""
    gdir, req = ev / "eval" / "gold", ev / "eval" / "requests"
    req.mkdir(parents=True, exist_ok=True)
    out, failed = [], []
    for r in records:
        rq = req / f"{r['id']}.json"
        rq.write_text(json.dumps({"sql": r["golden_sql"], "limit": 1000}))
        proc = subprocess.run([sys.executable, str(RUNNER), "--run-dir", str(run), "execute", str(rq)],
                              capture_output=True, text=True, timeout=120)
        try:
            res = json.loads(proc.stdout)
        except json.JSONDecodeError:
            res = {"status": "error", "message": (proc.stderr or proc.stdout)[:300]}
        if res.get("status") != "ok":
            res = {"error": res.get("message") or res.get("reason") or "didn't work on your data"}
        why = _keep(res)
        if why:
            failed.append({"id": r["id"], "why": why})
            continue
        res["ran_at"] = res.get("ran_at") or datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        dump(gdir / f"{r['id']}.json", res)
        out.append({"id": r["id"], "rows": len(res["rows"]), "first": res["rows"][0][:4]})
    return {"ran": out, "failed": failed}


def gold_host(ev: pathlib.Path, records: list, transcripts: list) -> dict:
    """Read each trusted SQL's result as the host ran it on the warehouse: a result file saved at
    eval/gold-in/<id>.json (whatever shape the warehouse tool or CLI returned), else the result of
    the tool call that ran exactly that SQL in one of the transcripts. No model copies a value."""
    import analytics_eval as harness
    gdir, inbox = ev / "eval" / "gold", ev / "eval" / "gold-in"
    out, failed, missing = [], [], []
    for r in records:
        res, why, source = None, "no result came back", None
        given = inbox / f"{r['id']}.json"
        if given.is_file():
            res, source = harness.normalize_result(given.read_text()), "file"
        else:
            for t in transcripts:
                got, reason = harness.transcript_result(t, r["golden_sql"])
                if got is not None:
                    res, source = got, "transcript"
                    break
                why = reason
        if res is None and re.search(r"truncated|capped the rows", why):
            # It ran, and returned more rows than one response holds: too many to compare whole.
            failed.append({"id": r["id"], "why": "too many rows to compare in one answer"})
            continue
        if res is None:  # the SQL was not run as written: not the question's fault, so it is not dropped
            missing.append({"id": r["id"], "why": why})
            continue
        why = _keep(res)
        if why:
            failed.append({"id": r["id"], "why": why})
            continue
        gold = {"columns": res.get("columns") or [], "rows": res["rows"], "source": source,
                "ran_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
        dump(gdir / f"{r['id']}.json", gold)
        out.append({"id": r["id"], "rows": len(gold["rows"]), "first": gold["rows"][0][:4]})
    return {"ran": out, "failed": failed, "missing": missing}


def stage(ev: pathlib.Path, slug: str) -> None:
    """Set the questions up for scoring (EVAL init and import-spec). Nothing is stored anywhere new."""
    for step in (["init", "--slug", slug], ["import-spec", "--spec", str(ev / "work" / "spec.json")]):
        proc = subprocess.run([sys.executable, str(HARNESS), step[0], "--dir", str(ev), *step[1:]],
                              capture_output=True, text=True, timeout=120)
        if proc.returncode:
            raise Blocked(f"Setting the questions up for scoring failed at {step[0]}: {(proc.stdout or proc.stderr)[-300:]}")


def read_set(src: pathlib.Path) -> list:
    rows = []
    for n, line in enumerate(src.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            raise Blocked(f"{src.name} line {n} is not JSON.")
        if not (r.get("question") and r.get("sql")):
            raise Blocked(f"{src.name} line {n} needs a question and its SQL.")
        rows.append(r)
    if not rows:
        raise Blocked(f"{src.name} holds no questions.")
    return rows


def show_questions(run: pathlib.Path, since: float = None, ev: pathlib.Path = None) -> dict:
    """Hand over this set's chip, once per sitting when called with a time to check from."""
    import side_view
    ev = ev or questions_folder(run)
    spec = questions_chip(ev) if ev else {}
    if not spec or since is not None and side_view.shown_since(run, ("questions",), since, key=spec["set_key"]):
        return {}
    return side_view.handed(side_view.show_card(run, "questions", questions_dir=ev))


def show_agent(run: pathlib.Path) -> dict:
    """What a check works on, as it starts: the agent this folder holds. Not when this sitting already showed it or the
    build's own card."""
    import side_view
    return side_view.handed(side_view.welcome(run))


def finish(ev: pathlib.Path, plan: dict, ran: dict) -> dict:
    """Keep the questions whose trusted SQL ran, write the spec and selection, and stage them."""
    name, rows, records = plan["set"], plan["rows"], plan["records"]
    kept = {g["id"] for g in ran["ran"]}
    records = [r for r in records if r["id"] in kept]
    if not records:
        raise Blocked(f"I couldn't work out the known answer to any question in {name} from your data: " +
                      "; ".join(f"{f['id']}: {f['why']}" for f in ran["failed"]))
    by_id = {str(r.get("id") or f"q{i}"): r for i, r in enumerate(rows, 1)}
    dump(ev / "work" / "spec.json", {"name": name, "source_description": f"eval set {name}.jsonl", "records": records,
                                     "set_key": set_key(plan["file"], rows)})
    dump(ev / "work" / "selection.json", [{"id": rec["id"], "metric": by_id[rec["id"]].get("tests") or "",
                                           "from": by_id[rec["id"]].get("from") or f"eval set {name}",
                                           "expected": next(g["first"] for g in ran["ran"] if g["id"] == rec["id"])}
                                          for rec in records])
    stage(ev, re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "eval-set")
    run = pathlib.Path(plan["run"])
    # eval-generation marks each question it wrote; a set the person brought carries no mark.
    generated = all(r.get("generated") is True for r in rows)
    return {"status": "ok", "run": str(run), "evals": str(ev), "context_saved_to": saved_to(run), "set": name,
            "generated": generated, "execution": plan["execution"],
            "questions": len(records), "dropped": ran["failed"], "selection": str(ev / "work" / "selection.json"),
            # Written questions the side page lists run now: the person already chose to check, and "Test them?"
            # asked a second time (2026-11-26). With no page, the table and its question come first.
            "run_now": generated and page_open(run),
            # Not again when writing the set just showed it.
            **show_questions(run, since=0, ev=ev)}


def page_open(run: pathlib.Path) -> bool:
    """Whether the run's side page is serving, so it lists the questions as they run."""
    try:
        import side_page
        return bool(side_page.running(run))
    except Exception:  # noqa: BLE001 - no page reads as no page
        return False


def cmd_load(a) -> dict:
    project = pathlib.Path(a.project)
    run = find_run(project, a.run)
    src = pathlib.Path(a.file)
    rows = read_set(src)
    ev = evals_dir(project, run)
    records = [{"id": str(r.get("id") or f"q{i}"), "question": r["question"], "question_spec": r.get("note") or "",
                "golden_sql": r["sql"], "review_status": "approved", "provenance": {"source": f"eval set {src.stem}"},
                "modes": []} for i, r in enumerate(rows, 1)]
    how = execution(run)
    plan = {"set": src.stem, "file": str(src.resolve()), "run": str(run), "execution": how, "rows": rows, "records": records}
    if how["via"] == "local":
        return finish(ev, plan, gold_local(run, ev, records))
    # A warehouse run: the host runs each trusted SQL. Keep the plan so `gold` can finish it.
    dump(ev / "work" / "load.json", plan)
    pending = []
    for r in records:
        sql = ev / "eval" / "requests" / f"{r['id']}.sql"
        sql.parent.mkdir(parents=True, exist_ok=True)
        sql.write_text(r["golden_sql"].strip() + "\n")
        pending.append({"id": r["id"], "sql_file": str(sql), "result_file": str(ev / "eval" / "gold-in" / f"{r['id']}.json")})
    return {"status": "pending_gold", "run": str(run), "evals": str(ev), "set": src.stem, "execution": how,
            "questions": len(records), "pending": pending,
            "next": "Run each sql_file exactly as written with the warehouse query tool, then `check.py gold "
                    "--evals <evals>` with the transcript of the agent that ran them, or with each raw result "
                    "saved to its result_file."}


def cmd_gold(a) -> dict:
    ev = pathlib.Path(a.evals)
    plan = load(ev / "work" / "load.json")
    if not plan:
        raise Blocked(f"No pending set in {ev}: run `check.py load` first.")
    if (ev / "work" / "spec.json").is_file():
        raise Blocked(f"The set in {ev} is already set up for scoring.")
    for t in a.transcript or []:
        if not pathlib.Path(t).is_file():
            raise Blocked(f"No transcript at {t}.")
    ran = gold_host(ev, plan["records"], a.transcript or [])
    if ran["missing"] and not a.allow_missing:
        raise Blocked("No result yet for " + "; ".join(f"{m['id']}: {m['why']}" for m in ran["missing"]) +
                      ". Run each one's sql_file exactly as written and pass that transcript, or save its raw "
                      "result to eval/gold-in/<id>.json, then run `gold` again.")
    ran["failed"] += [{"id": m["id"], "why": "not tested: " + m["why"]} for m in ran["missing"]]
    return finish(ev, plan, ran)


def cmd_show(a) -> dict:
    """The loaded set as one markdown table, for the person to read before it runs: the number
    each question keeps in every report, the question, the metric it tests and its trusted answer.
    The side page lists the same questions from the same record."""
    ev = pathlib.Path(a.evals)
    asked = questions(ev)
    if not asked:
        raise Blocked(f"No loaded set in {ev}: run `check.py load` (and `gold` on a warehouse run) first.")
    clean = lambda t: " ".join(str(t or "").split()).replace("|", "/")  # noqa: E731
    lines = ["| # | Question | Metric it tests | Known answer |", "| ---: | --- | --- | --- |"]
    lines += [f"| {r['n']} | {clean(r['question'])} | {clean(r['metric']) or 'No metric yet'} | {clean(r['known'])} |"
              for r in asked["rows"]]
    return {"status": "ok", "questions": asked["total"], "table": "\n".join(lines), "ask": run_ask(asked["total"])}


def cmd_question(a) -> dict:
    """One question of a check, for a person who asked to see it (the accuracy card's marks ask by number): its record,
    and the side page's address opened at it while the page serves."""
    import eval_runs
    import side_page
    ev = pathlib.Path(a.evals)
    rows = (questions(ev) or {}).get("rows") or []
    row = next((r for r in rows if str(a.n) in (str(r["n"]), r["id"])), None)
    if row is None:
        raise Blocked(f"No question {a.n} in this check. Name it by its number, 1 to {len(rows)}.")
    run = eval_runs.run_of(ev)
    url = side_page.running(run) if run else None
    return {"status": "ok", "question": row, **({"page": f"{url}#l=tests&t={row['n']}"} if url else {})}


def run_ask(n: int) -> dict:
    """The question that asks to run a shown set, worded for one question or for several."""
    one = n == 1
    return {"question": "Test your agent on this question?" if one else f"Test your agent on these {n} questions?",
            "options": [{"label": "Test it (Recommended)" if one else "Test them (Recommended)",
                         "description": "I test it with metrics and with column names only." if one else
                         f"I test all {n}, with metrics and with column names only."},
                        {"label": "Edit the question" if one else "Edit questions",
                         "description": "Reword it before testing." if one else
                         "Reword a question or leave some out before testing."},
                        {"label": "Skip for now",
                         "description": "Keep it on this machine and test later." if one else
                         "Keep the questions on this machine and test later."}]}


def cmd_edit(a) -> dict:
    """Reword one question of a loaded set before anything is scored. The trusted SQL and its
    answer stay as they are, so a new wording must still ask for exactly what that SQL returns.
    The set file is changed too, so the next check asks the same words."""
    ev = pathlib.Path(a.evals)
    spec = load(ev / "work" / "spec.json")
    if not spec:
        raise Blocked(f"No loaded set in {ev}: run `check.py load` (and `gold` on a warehouse run) first.")
    if any((d / "results.jsonl").is_file() for d in (ev / "hillclimb").glob("*")):
        raise Blocked("These questions already have a score, so they stay as they are. To reword one, "
                      "I'll change the set and start a new test.")
    records = spec["records"]
    rec = next((r for n, r in enumerate(records, 1) if a.question in (str(n), r["id"])), None)
    if rec is None:
        raise Blocked(f"No question {a.question} in this set. Name it by its number, 1 to {len(records)}.")
    text = " ".join((a.text or "").split())
    if len(text) < 8 or not text.endswith("?"):
        raise Blocked("Give the new wording as one full question, ending with a question mark.")
    before = rec["question"]
    rec["question"] = text
    dump(ev / "work" / "spec.json", spec)
    dump(ev / "work" / "edited-by-person.json",
         (load(ev / "work" / "edited-by-person.json", []) or []) + [{"id": rec["id"], "from": before, "to": text}])
    set_file = ev.parent / "sets" / f"{spec.get('name')}.jsonl"
    if set_file.is_file():
        rows = [json.loads(l) for l in set_file.read_text().splitlines() if l.strip()]
        for n, r in enumerate(rows, 1):
            if str(r.get("id") or f"q{n}") == rec["id"]:
                r["question"] = text
        set_file.write_text("".join(json.dumps(r) + "\n" for r in rows))
    stage(ev, re.sub(r"[^a-z0-9]+", "-", str(spec.get("name") or "eval-set").lower()).strip("-") or "eval-set")
    number = next(n for n, r in enumerate(records, 1) if r is rec)
    return {"status": "ok", "evals": str(ev), "question": number, "id": rec["id"], "from": before, "to": text,
            "set_file": str(set_file) if set_file.is_file() else None}


def cmd_drop(a) -> dict:
    """Take questions the person does not want out of a loaded set, before anything is scored.
    The set file keeps them: a set is the person's own, and the next check can use them again."""
    ev = pathlib.Path(a.evals)
    spec = load(ev / "work" / "spec.json")
    if not spec:
        raise Blocked(f"No loaded set in {ev}: run `check.py load` (and `gold` on a warehouse run) first.")
    if any((d / "results.jsonl").is_file() for d in (ev / "hillclimb").glob("*")):
        raise Blocked("These questions already have a score, so they stay as they are. To leave some out, "
                      "I'll start a new test without them.")
    records = spec["records"]
    # A question is named by its number in the list the person was shown, or by its id.
    want = {s.strip() for s in a.questions.split(",") if s.strip()}
    gone = [r for n, r in enumerate(records, 1) if str(n) in want or r["id"] in want]
    named = {str(n) for n, r in enumerate(records, 1) if r in gone} | {r["id"] for r in gone}
    if want - named:
        raise Blocked(f"No such question in this set: {', '.join(sorted(want - named))}. "
                      f"Name each by its number, 1 to {len(records)}.")
    kept = [r for r in records if r not in gone]
    if not kept:
        raise Blocked("That removes every question. Keep at least one, or choose Skip for now.")
    ids = {r["id"] for r in gone}
    dump(ev / "work" / "spec.json", {**spec, "records": kept})
    dump(ev / "work" / "selection.json",
         [s for s in load(ev / "work" / "selection.json", []) or [] if s.get("id") not in ids])
    dump(ev / "work" / "dropped-by-person.json", sorted(ids))
    for i in ids:
        (ev / "eval" / "gold" / f"{i}.json").unlink(missing_ok=True)
    stage(ev, re.sub(r"[^a-z0-9]+", "-", str(spec.get("name") or "eval-set").lower()).strip("-") or "eval-set")
    return {"status": "ok", "evals": str(ev), "questions": len(kept), "dropped": sorted(ids)}


SMALL_SET = 5  # a score on fewer questions is too thin to save for a team
LEAD = "Give me more to build from and your agent gets sharper, and so does this score."
LEAD_QUESTIONS = "Give me more questions and this score gets sharper."
# The grant each warehouse needs before its query history can be read, as the query-history reference names it.
# The person asks their admin: nothing here changes a permission.
HISTORY_GRANT = {
    "snowflake": "Ask your Snowflake admin to grant your role the SNOWFLAKE.GOVERNANCE_VIEWER database role. "
                 "I never change permissions myself.",
    "databricks": "Ask your Databricks admin for read access to the system.query.history table. "
                  "I never change permissions myself.",
}
HISTORY_EXPORT = "Ask someone with access to export your team's past queries to a file. I never change permissions myself."
UNREAD = re.compile(r"(past queries|query history)[^,;.]*\b(not readable|unreadable|not read|refused|blocked)"
                    r"|\b(couldn't|could not|can't|cannot) read[^,;.]*(past queries|query history)", re.I)


def run_gaps(run: pathlib.Path) -> dict:
    """What this run could not read or left out, from its own files: whether past queries were used, or could not be
    read; the dashboard and whether pages were left out; whether tables were named beyond the dashboard's tiles."""
    inter = load(run / "interaction.json", {}) or {}
    meta = load(run / "run.json", {}) or {}
    engine = pathlib.Path(meta.get("engine_run") or "engine")
    engine = engine if engine.is_absolute() and engine.is_dir() else run / engine.name
    config = load(run / "engine-config.json", {}) or {}
    inputs = config.get("inputs")
    if not isinstance(inputs, dict):
        # The engine keeps its own copy of the agreed inputs, written as JSON.
        yml = load(engine / "run.yml", {})
        inputs = yml.get("inputs") if isinstance(yml, dict) else None
    inputs = inputs if isinstance(inputs, dict) else {}
    log = run / "context" / "querylog.jsonl"
    history_used = bool(inputs.get("history")) or (log.is_file() and any(l.strip() for l in log.read_text().splitlines()))
    warehouse = ((load(run / "state.json", {}) or {}).get("warehouse") or {})
    kind = str(warehouse.get("kind") or "").lower() if isinstance(warehouse, dict) else ""
    readiness = inter.get("readiness") if isinstance(inter.get("readiness"), dict) else {}
    named = " ".join(str(inter.get("report") or "").split())
    report, _, pages = named.partition(":")
    bi = bool(inputs.get("bi")) or bool(report.strip())
    return {"demo": inter.get("flow") == "demo", "warehouse": kind or None,
            "history_used": history_used,
            "history_unreadable": not history_used and bool(UNREAD.search(str(readiness.get("result") or ""))),
            "dashboard": bi, "report": report.strip() or None,
            "pages_left_out": bi and bool(pages.strip()) and "all pages" not in pages.lower(),
            "tables_named": bool(config.get("tables")) or bool(inputs.get("schema"))}


def next_options(gaps: dict, questions: int) -> list:
    """Up to 4 options for what to add next, biggest gap first, then saving (5 questions or more) and stopping."""
    gaps_first = []
    if not gaps["demo"]:
        if gaps["history_unreadable"] or (gaps["warehouse"] and not gaps["history_used"]):
            gaps_first.append({"key": "past_queries", "label": "Let me read your past queries",
                               "description": HISTORY_GRANT.get(gaps["warehouse"] or "", HISTORY_EXPORT)
                               if gaps["history_unreadable"] else
                               "I read what your team already asks on your warehouse, and build your agent from it."})
        if gaps["pages_left_out"]:
            gaps_first.append({"key": "other_pages", "label": "Add the other pages",
                               "description": f"The pages of {report_name(gaps['report'])} I left out, so your agent covers the "
                                              "whole dashboard."})
        elif gaps["dashboard"]:
            gaps_first.append({"key": "another_dashboard", "label": "Add another dashboard",
                               "description": "Another dashboard your team uses, so your agent covers more of what "
                                              "they ask."})
        else:
            gaps_first.append({"key": "a_dashboard", "label": "Add a dashboard",
                               "description": "A dashboard your team uses, so your agent answers what it shows."})
        if gaps["dashboard"] and not gaps["history_used"] and not gaps["tables_named"]:
            gaps_first.append({"key": "tables", "label": "Name the tables your team uses",
                               "description": "Tables beyond the dashboard's tiles, so your agent answers more than "
                                              "the tiles show."})
    gaps_first.append({"key": "own_questions", "label": "Add questions of your own",
                       "description": "Questions your team asks, each with its known answer, so the score covers "
                                      "them too."})
    tail = ([{"key": "save", "label": "Save this score to Atlan Trident",
              "description": "Save this score to Atlan Trident, so your team can see it."}] if questions >= SMALL_SET else []) \
        + [{"key": "done", "label": "I'm done", "description": "Stop here. Your agent stays ready to ask."}]
    return gaps_first[:4 - len(tail)] + tail


def cmd_next(a) -> dict:
    """After the result: one line asking for more, and one question whose options come from this run's own gaps."""
    ev, run = pathlib.Path(a.evals), pathlib.Path(a.run)
    spec = load(ev / "work" / "spec.json")
    if not spec:
        raise Blocked(f"No loaded set in {ev}: run `check.py load` first.")
    if not run.is_dir():
        raise Blocked(f"No run at {run}.")
    gaps = run_gaps(run)
    n = len(spec.get("records") or [])
    options = next_options(gaps, n)
    sources = any(o["key"] not in ("own_questions", "save", "done") for o in options)
    return {"status": "ok", "lead": LEAD if sources else LEAD_QUESTIONS, "question": "What should I add next?",
            "options": [{"label": o["label"], "description": o["description"]} for o in options],
            "keys": [o["key"] for o in options], "questions": n, "gaps": gaps}


def cmd_link(a) -> dict:
    """The Atlan pages of a check saved to Trident: its runs, and the last run against its baseline."""
    from urllib.parse import quote
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+", a.origin):
        raise Blocked("Use the HTTPS app origin, without a path, e.g. https://app.atlan.com.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", a.org):
        raise Blocked("Use the organization's URL slug, the one the context's proof links use.")
    ids = (load(pathlib.Path(a.evals) / "state.json", {}) or {}).get("ids") or {}
    agent, runs = ids.get("agent_id"), ids.get("experiments") or {}
    if not runs:
        raise Blocked("These test results aren't saved to Atlan Trident yet.")
    base = f"{a.origin}/{quote(a.org, safe='')}/registry/evals/experiments"
    last = list(runs.values())[-1]
    # A check saved without an agent has no agent page: its runs list under All runs.
    if str(agent).startswith("agent_"):
        return {"status": "ok", "runs": f"{base}/agent/{agent}?ws=all", "last_run": f"{base}/agent/{agent}/{last}?ws=all"}
    return {"status": "ok", "runs": f"{base}?ws=all&mode=runs", "last_run": f"{base}/{last}?ws=all"}


METRIC_BATCH = 25
DISAGREEMENT = "The local check and Atlan disagreed."
MAX_SUBMIT_RETRIES = 5
METRIC_CASE_BYTES = 24 * 1024
ID_BYTES = 256
TEXT_BYTES = 4096
JSON_BYTES = 8192
ATLAN_PREFIXES = ("mcp__plugin_atlanai_atlan__", "mcp__atlan__")


def indexed(items):
    """Join Trident questions and keys by case id, preserving question order."""
    if not isinstance(items, list) or not items:
        raise ValueError("The check needs questions and a matching answer key.")
    rows = {r["case_id"]: r for r in items}
    if len(rows) != len(items) or not all(isinstance(k, str) and k for k in rows):
        raise ValueError("Each case needs a unique case id.")
    return rows


def claude_transcript(session, agent=None):
    if not all(isinstance(i, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", i)
               for i in ([session, agent] if agent is not None else [session])):
        raise Blocked("Supply the session and helper ids reported by Claude Code.")
    projects = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude") / "projects"
    matches = list(projects.glob(f"*/{session}.jsonl"))
    if len(matches) != 1:
        raise Blocked("The coordinator transcript could not be identified from its session id.")
    path = matches[0]
    if agent is not None:
        path = path.parent / session / "subagents" / f"agent-{agent}.jsonl"
    if not path.is_file() or path.resolve() != projects.resolve() / path.relative_to(projects):
        raise Blocked("The Claude transcript is unavailable. Keep this question pending.")
    return path


def tool_request(block):
    name, args = block["name"], block.get("input") or {}
    name = next((name.removeprefix(p) for p in ATLAN_PREFIXES if name.startswith(p)), name)
    if name in ("mcp__call_read_tool", "mcp__call_write_tool", "mcp__call_tool"):
        return name, args.get("name"), args.get("arguments") or {}
    return None, name, args


def completed_calls(stream, tool, runners, call_id=None):
    pending = {}
    for line in stream:
        event = json.loads(line)
        role = event.get("type")
        if role not in ("assistant", "user"):
            continue
        for block in (event.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if role == "assistant" and block.get("type") == "tool_use":
                runner, name, args = tool_request(block)
                if name == tool and runner in runners and (not call_id or block["id"] == call_id):
                    pending[block["id"]] = args
            if role == "user" and block.get("type") == "tool_result":
                args = pending.pop(block["tool_use_id"], None)
                if args is not None and not block.get("is_error"):
                    body = tool_body(block["content"])
                    if isinstance(body, dict) and not body.get("error") and not body.get("isError"):
                        yield args, body


def tool_body(body):
    if isinstance(body, list) and len(body) == 1 and body[0].get("type") == "text":
        body = body[0]["text"]
    if isinstance(body, str):
        return tool_body(json.loads(body))
    if isinstance(body, dict) and not (body.get("isError") or body.get("error")):
        if body.get("jsonrpc") == "2.0":
            return tool_body(body["result"])
        if "structuredContent" in body:
            return tool_body(body["structuredContent"])
        if "content" in body and isinstance(body["content"], list):
            return tool_body(body["content"])
    return body


def start_input(a, prepared=None):
    if a.coordinator_id or a.call_id:
        source = claude_transcript(a.coordinator_id).open() if a.coordinator_id else nullcontext(sys.stdin)
        selected = None
        with source as stream:
            for args, body in completed_calls(stream, "extension__metric__start_metric_check",
                                              (None, "mcp__call_write_tool", "mcp__call_tool"), a.call_id):
                if prepared:
                    if args == prepared["arguments"] and "candidate" in body:
                        selected = body
                    continue
                metric = body.get("metric") or {}
                if (args.get("revision") == a.revision and (not a.metric_id or a.metric_id == metric.get("id"))
                        and args.get("metric_id", metric.get("id")) == metric.get("id")
                        and (a.revision is None or metric.get("revision") == a.revision)):
                    selected = body
        if selected is None:
            raise ValueError("No completed start call matches the requested metric and revision.")
        return selected
    body = tool_body(json.load(sys.stdin))
    if not isinstance(body, dict) or ("candidate" if prepared else "run_id") not in body or body.get("isError") or body.get("error"):
        raise ValueError("Supply the complete inline start result.")
    if a.metric_id and body["metric"]["id"] != a.metric_id:
        raise ValueError("Trident started a different metric than the one requested.")
    return body


def start_metric(response, revision):
    questions, key = indexed(response["questions"]), indexed(response["key"])
    if questions.keys() != key.keys():
        raise ValueError("The answer key must cover exactly the questions Trident returned.")
    metric = {k: response["metric"][k] for k in ("id", "name", "revision")}
    if not all(metric.get(k) for k in ("id", "name", "revision")) or not response.get("run_id"):
        raise ValueError("The start response needs its run and metric revision.")
    if revision is not None and revision != metric["revision"]:
        raise ValueError("Trident started a different revision than the one requested.")
    for ident, item in key.items():
        if (not isinstance(questions[ident]["question"], str) or not questions[ident]["question"].strip()
                or type(item["expected_declined"]) is not bool
                or not (item["expected_declined"] or isinstance(item.get("expected_rows"), list)
                        or item.get("trusted_sql"))):
            raise ValueError("Each case needs a question and its trusted result, SQL or expected decline.")
    return {"run_id": response["run_id"], "metric": metric, "revision": revision,
            "questions": {k: r["question"] for k, r in questions.items()}, "key": key,
            "graded": {}, "receipts": []}


def selector(run, selected):
    if selected == run["metric"]["id"] and run["revision"] is not None:
        return {"artifact_id": selected, "version_ordinal": run["revision"]}
    return {"artifact_id": selected, "channel": "latest"}


def compact_definition(value):
    if isinstance(value, list):
        return [compact_definition(v) for v in value]
    if isinstance(value, dict):
        return {k: compact_definition(v) for k, v in value.items() if k not in ("examples", "provenance", "extensions")}
    return value


def pinned_read(run, session):
    pin = selector(run, run["metric"]["id"])
    with claude_transcript(session).open() as stream:
        for args, body in completed_calls(stream, "registry__get_artifact", (None, "mcp__call_read_tool")):
            if (any(args.get(k) != v for k, v in pin.items()) or body.get("id") != pin["artifact_id"]
                    or body.get("version_ordinal") != pin["version_ordinal"]):
                continue
            definition = (body.get("metadata") or {}).get("definition")
            if not isinstance(definition, dict):
                raise ValueError("The pinned revision did not return a metric definition.")
            receipt = {"kind": body.get("kind"), "id": body["id"], "version_ordinal": body["version_ordinal"],
                       "definition": compact_definition(definition)}
            metric_read(run, receipt)
            return receipt
    raise ValueError("Read the requested metric with its version ordinal before preparing the draft question.")


def helper_prompt(run, case_id):
    question = run["questions"][case_id]
    if run.get("pinned_read"):
        return question + "\n\nPinned metric definition:\n" + json.dumps(
            run["pinned_read"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return question


def has_worked_examples(definition):
    examples = definition.get("examples") if isinstance(definition, dict) else None
    return isinstance(examples, list) and bool(examples)


def row_values(rows):
    return [list(row.values()) if isinstance(row, dict) else row for row in rows]


def embedded_json(text):
    decoder, end = json.JSONDecoder(), 0
    for match in re.finditer(r"[\[{]", text):
        if match.start() >= end:
            try:
                decoded, end = decoder.raw_decode(text, match.start())
            except ValueError:
                continue
            yield decoded


def exposed_result(value, sqls, expected, reference, row_field=False):
    if isinstance(value, dict):
        return has_worked_examples(value) or any(
            exposed_result(v, sqls, expected, reference, k in ("expected_rows", "rows", "data", "data_array"))
            for k, v in value.items())
    if isinstance(value, list):
        if not value:
            return row_field and [] in expected
        if isinstance(value[0], (list, dict)):
            for values in (value, row_values(value)):
                for rows in expected:
                    if rows and any(values[i:i + len(rows)] == rows for i, r in enumerate(values) if r == rows[0]):
                        return True
        return any(exposed_result(v, sqls, expected, reference) for v in value)
    if isinstance(value, str):
        flat = " ".join(value.split()).casefold()
        if any(sql in flat for sql in sqls) or reference.search(value.replace("\\", "/")):
            return True
        if value.lstrip().startswith('"'):
            try:
                return exposed_result(json.loads(value), sqls, expected, reference, row_field)
            except json.JSONDecodeError:
                pass
        return any(exposed_result(obj, sqls, expected, reference, True) for obj in embedded_json(value))
    return False


class HelperTranscriptError(ValueError):
    """An audit refusal whose message can be shown to the coordinator."""


class ExposedAnswer(HelperTranscriptError):
    """The helper must answer again without the exposed material."""


class SessionMemory(ExposedAnswer):
    """The session wrote an instruction file that reached the helper."""


def instruction_replay(files):
    labels = {"Managed": "organization-managed policy instructions",
              "Project": "project instructions, checked into the codebase",
              "AutoMem": "user's auto-memory, persists across conversations",
              "User": "user's private global instructions for all projects",
              "Local": "user's private project instructions, not checked in"}
    if not files or any(f["type"] not in labels for f in files):
        return None
    sections = [f"Contents of {f['path']} ({labels[f['type']]}):\n\n{f['content']}" for f in files]
    return ("<system-reminder>\nCodebase and user instructions are shown below. Be sure to adhere to these "
            "instructions. IMPORTANT: These instructions OVERRIDE any default behavior and you MUST follow "
            "them exactly as written.\n\n" + "\n\n".join(sections) + "\n</system-reminder>\n")


SHELL_TOKEN = re.compile(r"""[ \t\r]+|\#[^\n]*|\n|[();&|<>]+|(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|[^\s();&|<>'"\\])+""", re.S)


def shell_tokens(command):
    position, previous, heredocs = 0, "", []
    while position < len(command):
        match = SHELL_TOKEN.match(command, position)
        if not match:
            raise ValueError("The shell command is incomplete.")
        token, position = match[0], match.end()
        if token == "\n":
            yield ";"
            for delimiter in heredocs:
                end = re.compile(r"^\t*" + re.escape(delimiter) + r"(?:\n|$)", re.M).search(command, position)
                position = end.end() if end else len(command)
            heredocs.clear()
        elif not token.isspace() and not token.startswith("#"):
            if previous == "<<":
                heredocs.append(shlex.split(token.lstrip("-"))[0])
            yield token
            previous = token
    yield ";"


def shell_write_paths(command, cwd):
    # Keep quoted shell operators distinct from redirects. Never run a transcript command.
    words = []
    redirect = False
    for token in shell_tokens(command):
        if token in (";", "&&", "||", "|", "&", "(", ")"):
            args = [w for w in words[1:] if not w.startswith("-")]
            if words and words[0] == "cd" and args:
                cwd = cwd / args[-1]
            elif words and words[0] == "tee":
                yield from (cwd / w for w in args)
            elif words and words[0] in ("cp", "mv") and len(args) >= 2:
                yield cwd / args[-1]
            elif words and words[0] == "sed" and any(w.startswith("-i") for w in words[1:]) and args:
                yield cwd / args[-1]
            words = []
            redirect = False
        elif token in (">", ">>", ">|", "&>", "&>>"):
            redirect = True
        else:
            word = shlex.split(token)[0]
            if token.startswith("~"):
                word = os.path.expanduser(word)
            elif token.startswith(("$HOME/", "${HOME}/", '"$HOME/', '"${HOME}/')):
                word = str(pathlib.Path.home() / word.split("/", 1)[1])
            if redirect:
                yield cwd / word
                redirect = False
            else:
                words.append(word)


def session_wrote(session, paths, through):
    def writes_file(call):
        name, args, cwd = call
        if name == "Bash":
            return any(p.resolve() in paths for p in shell_write_paths(args["command"], cwd))
        return (cwd / os.path.expanduser(args["file_path"])).resolve() in paths

    pending = {}
    with claude_transcript(session).open() as stream:
        for line in stream:
            event = json.loads(line)
            if (event.get("type") not in ("assistant", "user") or event.get("isSidechain")
                    or event.get("sessionId", session) != session):
                continue
            for block in (event.get("message") or {}).get("content", []):
                if not isinstance(block, dict):
                    continue
                if event["type"] == "user" and block.get("type") == "tool_result":
                    call = pending.pop(block["tool_use_id"], None)
                    if call and not block.get("is_error") and writes_file(call):
                        return True
                if (event["type"] == "assistant" and block.get("type") == "tool_use"
                        and block.get("name") in ("Write", "Edit", "MultiEdit", "Bash")
                        and (not through or event.get("timestamp", "") <= through)):
                    pending[block["id"]] = (block["name"], block["input"], pathlib.Path(event.get("cwd", ".")))
    return any(writes_file(call) for call in pending.values())


def helper_events(stream, harness, scan, allowed_messages):
    from analytics_transcript import normalize
    for line in stream:
        raw = json.loads(line)
        if harness == "claude-code":
            yield raw
        elif harness == "codex" and raw.get("type") == "event_msg":
            payload = raw.get("payload", {})
            if payload.get("type") == "user_message":
                if payload.get("message") not in allowed_messages or payload.get("images") or payload.get("local_images"):
                    raise ExposedAnswer("The helper received an unverified message.")
                scan({k: v for k, v in payload.items() if k != "message"})
            elif str(payload.get("type")).startswith(("exec_command", "mcp_tool_call", "web_search", "patch_apply")):
                raise ExposedAnswer("The isolated helper executed a tool.")
            elif payload.get("type") not in ("agent_message", "agent_reasoning"):
                scan(raw)
        elif harness == "codex" and raw.get("type") in ("response_item", "item.completed"):
            payload = raw.get("payload") or raw.get("item") or {}
            if payload.get("type") == "message":
                for block in payload.get("content", []):
                    if block.get("type") not in ("input_text", "output_text"):
                        raise ExposedAnswer("The helper received an unverified attachment.")
                    scan({k: v for k, v in block.items() if k != "text"})
            scan({k: v for k, v in payload.items() if k not in ("content", "text")})
            for event in normalize(raw):
                event["type"] = event.get("message", {}).get("role", event.get("type"))
                if event["type"] == "developer":
                    scan(event)
                else:
                    yield event
            scan({k: v for k, v in raw.items() if k not in ("payload", "item")})
        elif raw.get("type") in ("user", "assistant", "api-request-blob"):
            yield raw
        elif raw.get("role") == "tool" or raw.get("type") in ("tool_call", "tool_result"):
            raise ExposedAnswer("The isolated helper used a tool.")
        elif harness == "cursor" and raw.get("role") in ("assistant", "user"):
            role = raw["role"]
            if raw["message"].get("role", role) != role or raw["message"].get("toolCalls") or raw.get("toolCalls"):
                raise ExposedAnswer("The helper transcript contains an unverified action.")
            message = dict(raw["message"], role=role)
            content = message.get("content")
            if role == "user" and isinstance(content, list) and len(content) == 1:
                text = content[0].get("text", "")
                if text.startswith("<user_query>\n") and text.endswith("\n</user_query>"):
                    content[0]["text"] = text[len("<user_query>\n"):-len("\n</user_query>")]
            yield {**raw, "type": role, "message": message}
        else:
            scan(raw)


def audit_helper(session, agent, question, key, run_id, primary, sql, measured, *, path=None,
                 harness="claude-code", relay=None, coordinator=None):
    path = path or claude_transcript(session, agent)
    run_pattern = "|".join(re.escape(i) for i in ([run_id] if isinstance(run_id, str) else run_id))
    reference = re.compile(
        rf"(?<!\w)(?:{run_pattern})(?![\w-])|"
        r"(?<![\w.-])(?:\.atlan-analytics/(?:evals|[^/\s]+/(?:eval|hillclimb))|\.atlan-evals|metric-checks|gold_results)/"
        r"|(?<![\w.-])(?:answers\.jsonl|key\.sqlite|coordinator\.sqlite)(?![\w.-])", re.I)
    sqls = [" ".join(k["trusted_sql"].strip().rstrip(";").split()).casefold()
            for k in key.values() if k.get("trusted_sql")]
    expected = [k["expected_rows"] for k in key.values() if isinstance(k.get("expected_rows"), list)]
    expected += [row_values(rows) for rows in expected if rows and isinstance(rows[0], dict)]
    # The worker can independently produce the trusted SQL and rows. Only its own output,
    # the corresponding execution, and the wording helper's relay may contain those values.
    executed = " ".join(sql.strip().rstrip(";").split()).casefold()
    other_sql = [q for q in sqls if q != executed]
    other_rows = [r for r in expected if row_values(r) != measured.get("rows")]

    def scan(value, observed=False):
        if exposed_result(value, other_sql if observed else sqls, other_rows if observed else expected, reference):
            raise ExposedAnswer("The helper read material from this check. Ask a fresh helper.")

    pending, first, final = {}, True, []
    reads = None
    echoes = []
    instructions = None
    authored_sql = False
    with path.open() as stream:
        for event in helper_events(stream, harness, scan, (question, relay)):
            if event.get("agentId", agent) != agent or event.get("sessionId", session) != session:
                raise HelperTranscriptError("The transcript belongs to a different Claude helper.")
            role = event.get("type")
            if role not in ("assistant", "user", "api-request-blob"):
                scan(event)
                attachment = event.get("attachment") or {}
                if (harness == "claude-code" and relay is not None and role == "attachment"
                        and isinstance(attachment, dict) and attachment.get("type") == "instructions"):
                    files = attachment["files"]
                    paths = {pathlib.Path(f["path"]).expanduser().resolve() for f in files}
                    if any(session_wrote(s, paths, event.get("timestamp")) for s in {session, coordinator} if s):
                        raise SessionMemory("The test received a note this session saved. "
                                            "Remove the note, then start the test in a new turn or session. "
                                            "The proposal already holds the correction.")
                    instructions = instruction_replay(files)
                continue
            msg = event.pop("message", {}) or {}
            sidecar = event.pop("toolUseResult", None)
            scan(event)
            blocks = msg.pop("content", [])
            scan(msg)
            if isinstance(blocks, str):
                blocks = [{"type": "text", "text": blocks}]
            if role == "api-request-blob":
                scan(sidecar)
                paired_user = relay is not None and msg.get("role") == "user"
                if paired_user and (not isinstance(blocks, list) or any(not isinstance(b, dict) for b in blocks)):
                    raise ExposedAnswer("The helper replay contains an unverified message.")
                if not isinstance(blocks, list):
                    scan(blocks)
                    continue
                reminder = {"type": "text", "text": instructions} if instructions is not None else None
                for block in blocks:
                    # A replay may omit the caller or add cache controls to a delivered block.
                    if not isinstance(block, dict):
                        scan(block)
                        continue
                    transport = {k: v for k, v in block.items() if k in ("caller", "cache_control")}
                    scan(transport)
                    original = {k: v for k, v in block.items() if k not in transport}
                    echoed = (msg.get("role"), original) in echoes
                    if paired_user and not echoed:
                        if {k: v for k, v in block.items() if k != "cache_control"} != reminder:
                            raise ExposedAnswer("The helper replay contains an unverified message.")
                        reminder = None
                    scan(original, echoed)
                continue
            if relay is not None and role == "user":
                text = blocks[0].get("text") if len(blocks) == 1 and blocks[0].get("type") == "text" else None
                wanted = question if first and primary else relay
                if not wanted or text != wanted or (not first and (not authored_sql or not primary)):
                    raise ExposedAnswer("The message does not match this question and execution receipt.")
            if msg.get("role") != role:
                raise HelperTranscriptError("The helper transcript has an inconsistent message role.")
            opening = first
            if first:
                text = blocks[0]["text"] if len(blocks) == 1 and blocks[0].get("type") == "text" else ""
                if (role != "user" or (primary and text != question) or
                        (not primary and question not in text and json.dumps(question, ensure_ascii=False)[1:-1] not in text)):
                    raise HelperTranscriptError("The helper did not start with the expected question.")
                first = False
            final = []
            observed_sidecar = False
            for block in blocks:
                kind = block["type"]
                if relay is not None and kind not in ("text", "thinking", "redacted_thinking"):
                    raise ExposedAnswer("The isolated helper used a tool or an attachment.")
                observed = (role == "assistant" and kind in ("thinking", "text")) or (opening and not primary)
                if role == "assistant" and kind == "tool_use":
                    runner, name, args = tool_request(block)
                    if not isinstance(name, str) or not name:
                        raise ValueError("The helper transcript does not identify the tool.")
                    metric_tool = runner in (None, "mcp__call_read_tool") and name in (
                        "extension__metric__get_metric", "extension__metric__search_metrics", "registry__get_artifact")
                    context_read = (name.startswith(("registry__", "extension__metric__"))
                                    or name.rsplit("__", 1)[-1] in ("Read", "read_file", "read_text_file",
                                       "read_multiple_files", "get_file_content", "get_file_contents"))
                    observed = bool(sql and args.get("sql") == sql and not context_read
                                    and runner in (None, "mcp__call_read_tool"))
                    pending[block["id"]] = (name if metric_tool else None, observed)
                elif role == "user" and kind == "tool_result":
                    ident = block["tool_use_id"]
                    if ident not in pending:
                        raise ValueError("The helper transcript is missing the call that produced a result.")
                    name, observed = pending.pop(ident)
                    if observed and sidecar is not None:
                        observed_sidecar |= event.get("toolUseID") == ident or tool_body(block["content"]) == sidecar
                    if name and not block.get("is_error"):
                        body = tool_body(block["content"])
                        if (isinstance(body, dict) and not (body.get("error") or body.get("isError"))
                                and (name != "registry__get_artifact" or body.get("kind") == "metric")):
                            if reads is None:
                                reads = {}
                            for item in body.get("items", [body]):
                                if isinstance(item, dict) and item.get("kind", (item.get("release") or {}).get("kind")) == "metric":
                                    reads[item["id"]] = item
                elif role == "assistant" and kind == "text" and block.get("text", "").strip():
                    final.append(block["text"])
                    authored_sql |= any(isinstance(obj, dict) and obj.get("sql") == sql
                                        for obj in embedded_json(block["text"]))
                if relay is not None and role == "user" and (not opening or not primary):
                    observed = True
                scan(block, observed)
                if observed or (relay is not None and role == "user"):
                    echoes.append((role, {k: v for k, v in block.items() if k not in ("caller", "cache_control")}))
            scan(sidecar, observed_sidecar)
    if first or not final or pending:
        raise HelperTranscriptError("Capture the completed foreground helper transcript for this question.")
    if relay is not None and primary and sql and not authored_sql:
        raise ExposedAnswer("The SQL author did not return the executed statement.")
    return "\n".join(final), reads


def metric_read(run, receipt):
    if receipt is None:
        return {}
    metadata_definition = (receipt.get("metadata") or {}).get("definition")
    definition = receipt.get("definition", metadata_definition)
    if has_worked_examples(definition) or has_worked_examples(metadata_definition):
        raise ExposedAnswer("The helper read the metric's worked examples, which hold this check's answers; "
                            "ask it again with the compact definition.")
    release = receipt.get("release") or receipt
    revision = release.get("version_ordinal") or receipt.get("version_ordinal") or release.get("version_id")
    ident = receipt.get("id")
    kind = receipt.get("kind", release.get("kind"))
    if (kind != "metric" or release.get("kind", kind) != kind or release.get("artifact_id", ident) != ident
            or not isinstance(ident, str) or not ident or not isinstance(definition, dict)):
        raise ValueError("Use the read receipt for the metric definition the worker received.")
    pin = selector(run, receipt["id"]).get("version_ordinal")
    if pin is not None:
        revision = receipt.get("version_ordinal")
        if type(revision) is not int or revision != pin:
            raise ValueError("The selected metric read did not return the pinned revision.")
    else:
        if "release" in receipt:
            released = (receipt.get("is_released") is True and release.get("is_current") is True
                        and release.get("release_status") == "released")
        else:
            released = all(receipt.get(k) for k in ("release_id", "version_id", "channel"))
        if not released or receipt.get("withdrawn"):
            raise ValueError("The selected definition needs its current released revision receipt.")
    if not ((type(revision) is int and revision > 0) or (isinstance(revision, str) and revision.strip())):
        raise ValueError("The read receipt needs a revision ordinal or version id.")
    return {"used_metric": {"id": ident, "revision": revision}, "definition_read": definition}


def result_rows(value):
    from analytics_eval import inline_result
    result = inline_result(value)
    columns, rows = result.get("columns"), result.get("rows")
    if result.get("error") or result.get("truncated") or not isinstance(columns, list) or not isinstance(rows, list):
        raise ValueError("Fetch the complete inline columns and rows before grading.")
    if any(not isinstance(name, str) for name in columns) or any(len(row) != len(columns) for row in rows):
        raise ValueError("Each result row needs one value for every named column.")
    return result


def named_rows(columns, rows):
    names = []
    reserved, used = set(columns), set()
    for column in columns:
        name, suffix = column, 2
        if name in used:
            while f"{column}_{suffix}" in used or f"{column}_{suffix}" in reserved:
                suffix += 1
            name = f"{column}_{suffix}"
        names.append(name)
        used.add(name)
    return [dict(zip(names, row, strict=True)) for row in rows]


def json_size(value):
    return len(json.dumps(value, allow_nan=False).encode("utf-8"))


def compact_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))


def check_bytes(field, value, limit):
    if isinstance(value, str) and len(value.encode("utf-8")) > limit:
        raise ValueError(f"{field} exceeds {limit} UTF-8 bytes. Keep the run pending.")


def shorten(text):
    data = text.encode("utf-8")
    if len(data) <= TEXT_BYTES:
        return text
    marker = " [shortened]"
    return data[:TEXT_BYTES - len(marker)].decode("utf-8", errors="ignore") + marker


def check_fields(case):
    for field in ("answer", "question", "decline_reason"):
        check_bytes(field, case.get(field), TEXT_BYTES)
    check_bytes("sql", case["sql"], JSON_BYTES)
    for field in ("case_id", "trace_id"):
        check_bytes(field, case.get(field), ID_BYTES)
    for field, value in case.get("used_metric", {}).items():
        check_bytes(f"used_metric.{field}", value, ID_BYTES)
    if "definition_read" in case and compact_size(case["definition_read"]) > JSON_BYTES:
        raise ValueError(f"definition_read exceeds {JSON_BYTES} compact JSON bytes. Keep the run pending.")


def bounded_evidence(case, gold, actual, trusted_sql, passed):
    """Select the aligned row window using the sizes of the named rows on the wire."""
    from analytics_eval import compare
    samples = [named_rows(r["columns"], r["rows"]) for r in (gold, actual)]
    size = max(map(len, samples))
    case.update(expected_rows=[], rows=[])
    whole = {**case, "expected_rows": samples[0], "rows": samples[1]}
    if (size <= MAX_ROWS and all(compact_size(rows) <= JSON_BYTES for rows in samples)
            and json_size(whole) <= METRIC_CASE_BYTES):
        return whole

    case["evidence_partial"] = True
    budget = METRIC_CASE_BYTES - json_size(case)
    if budget < 0:
        raise ValueError("The case exceeds 24 KiB even without rows. Keep the run pending.")

    # Prefix sums include a separator per row. A nonempty slice has one fewer separator.
    compact = [list(accumulate((compact_size(r) + 1 for r in rows), initial=0)) for rows in samples]
    outer = [list(accumulate((json_size(r) + 2 for r in rows), initial=0)) for rows in samples]

    def row_bytes(costs, start, end, separator):
        end = min(end, len(costs) - 1)
        return costs[end] - costs[start] - separator if start < end else 0

    prefix = 0
    for start in range(size):
        for end in range(min(start + MAX_ROWS, size), start, -1):
            if (any(2 + row_bytes(c, start, end, 1) > JSON_BYTES for c in compact)
                    or sum(row_bytes(c, start, end, 2) for c in outer) > budget):
                continue
            if start == 0:
                prefix = max(prefix, end)
            expected, observed = gold["rows"][start:end], actual["rows"][start:end]
            if passed is False and expected == observed:
                break  # Every shorter window at this offset also matches.
            if passed is None or compare({**gold, "rows": expected}, {**actual, "rows": observed},
                                         trusted_sql)["pass"] == passed:
                return {**case, "expected_rows": samples[0][start:end], "rows": samples[1][start:end]}
        if passed is None:
            break
    return {**case, "expected_rows": samples[0][:prefix], "rows": samples[1][:prefix]}


def claude_receipt(db, run, a, answer, sql, measured):
    if not a.agent_id or len(set(a.agent_id)) != len(a.agent_id):
        raise ValueError("Supply each Claude helper id to verify its own transcript.")
    session = a.coordinator_id or run.get("coordinator_id") or os.environ.get("CLAUDE_CODE_SESSION_ID")
    key = saved_key(db, run)
    pinned = run.get("pinned_read")
    if run["revision"] is not None and pinned is None:
        raise ValueError("Prepare the pinned question before capturing a draft answer.")
    for index, agent in enumerate(a.agent_id):
        question = run["questions"][a.case_id] if index else helper_prompt(run, a.case_id)
        final, reads = audit_helper(session, agent, question, key, run["run_id"], index == 0, sql, measured)
        if index == 0:
            if (reads is None and not pinned) or (reads is not None and pinned):
                raise ValueError("The SQL author needs the metric read for this question.")
            candidates = {pinned["id"]: pinned} if pinned else reads
            author = next((obj for obj in embedded_json(final) if isinstance(obj, dict) and "used_context_ids" in obj), {})
    if not any(isinstance(obj, dict) and all(obj.get(k) == answer.get(k) for k in
               ("answer", "sql", "declined", "decline_reason")) for obj in embedded_json(final)):
        raise ValueError("Use the final answer from the verified Claude helper.")
    cited = next((k for k in author.get("used_context_ids", []) if k.startswith("metric_")), None)
    if cited is None:
        cited = next((k for k in answer.get("used_context_ids", []) if k.startswith("metric_")), None)
    if cited is None and len(candidates) == 1:
        cited = next(iter(candidates))
    if cited not in candidates and (cited or candidates):
        raise ValueError("The transcript needs the read for the metric the SQL author cited.")
    return candidates.get(cited)


def answer_files(a):
    answer, actual = load_file(a.answer), load_file(a.result)
    claimed, declined = answer.get("sql"), answer.get("declined")
    if type(declined) is not bool or not isinstance(claimed, str) or not isinstance(answer.get("answer"), str):
        raise ValueError("Capture the final answer with its SQL and an explicit declined flag.")
    if "decline_reason" in answer and not isinstance(answer["decline_reason"], str):
        raise ValueError("The decline reason must be a string.")
    ids = answer.get("used_context_ids", [])
    if not isinstance(ids, list) or not all(isinstance(k, str) for k in ids):
        raise ValueError("Supply the ids the worker read as a list of strings.")

    sql, measured = "", {"columns": [], "rows": []}
    if actual is not None or claimed.strip():
        sql = actual.get("sql") if isinstance(actual, dict) else None
        if not isinstance(sql, str) or not sql.strip():
            raise ValueError("Capture the executor's SQL together with its result.")
        if claimed.strip() and claimed.strip() != sql.strip():
            raise ValueError("The worker's claimed SQL differs from the executed SQL.")
        measured = {"error": actual["error"]} if actual.get("error") else result_rows(actual)
    return answer, sql, measured


def captured_answer(db, run, a):
    answer, sql, measured = answer_files(a)
    ids, declined = answer.get("used_context_ids", []), answer["declined"]
    if (a.agent_id or a.coordinator_id or a.harness == "claude-code" or run.get("harness") == "claude-code"
            or os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_SESSION_ID")):
        receipt = claude_receipt(db, run, a, answer, sql, measured)
    elif (a.harness or run.get("harness")) in ("codex", "cursor"):
        receipt = load_file(a.readback)
    else:
        raise ValueError("Identify the answering harness before capturing the answer.")
    read = metric_read(run, receipt)
    cited = next((k for k in ids if k.startswith("metric_")), None)
    if cited and cited != read.get("used_metric", {}).get("id"):
        raise ValueError("Capture the actual readback for the metric the worker cited.")
    case = {"case_id": a.case_id, "question": run["questions"][a.case_id], "answer": answer["answer"],
            "sql": sql, "declined": declined, **read}
    if declined and answer.get("decline_reason"):
        case["decline_reason"] = answer["decline_reason"]
    if run.get("trace_id"):
        case["trace_id"] = run["trace_id"]
    elif a.coordinator_id:
        from analytics_eval import session_trace_id
        case["trace_id"] = session_trace_id("claude-code", a.coordinator_id)
    elif a.session_id:
        from analytics_eval import session_trace_id
        case["trace_id"] = session_trace_id(a.harness, a.session_id)
    elif a.trace_id:
        case["trace_id"] = a.trace_id
    return {"case": case, "result": measured}


def graded_case(key, capture, trusted):
    from analytics_eval import grade
    case, actual = dict(capture["case"]), capture["result"]
    for field in ("answer", "decline_reason"):
        if field in case:
            case[field] = shorten(case[field])
    check_fields(case)
    trusted_sql = key.get("trusted_sql", "")
    expected = key.get("expected_rows")
    if expected is None:
        expected = trusted if trusted_sql else []
        if expected is None:
            raise ValueError("Run the trusted SQL and supply its complete result.")
    if key.get("columns") is not None and isinstance(expected, list):
        columns = key["columns"]
        expected = {"columns": columns, "rows": [[r[c] for c in columns] for r in expected]}
    gold = result_rows(expected)
    case["expected_declined"] = key["expected_declined"]
    row_verdict = None
    if case["declined"] or key["expected_declined"]:
        passed = case["declined"] == key["expected_declined"]
        reason = ("Expected decline" if passed else
                  "The worker declined an answerable question" if case["declined"] else "The worker answered outside scope")
    else:
        verdict = grade(gold, actual, trusted_sql, case["sql"])
        passed, reason = bool(verdict["grade"]["pass"]), verdict["reason"]
        if verdict["grade"]["exec_ok"]:
            row_verdict = passed
    measured = {"columns": [], "rows": []} if actual.get("error") else actual
    case["passed"] = passed
    case = bounded_evidence(case, gold, measured, trusted_sql, row_verdict)
    pinned = key.get("expected_rows")
    if (pinned is not None and case["expected_rows"] != pinned and len(pinned) <= MAX_ROWS
            and all(isinstance(row, dict) for row in pinned) and compact_size(pinned) <= JSON_BYTES):
        case["expected_rows"] = pinned
        while case["rows"] and json_size(case) > METRIC_CASE_BYTES:
            case["rows"].pop()
        if json_size(case) > METRIC_CASE_BYTES:
            raise ValueError("The pinned reference exceeds the case limit with this answer.")
    return {"case": case, "passed": passed, "reason": reason,
            "reference": "pinned_rows" if "expected_rows" in key else "client_ran_trusted_sql"}


def old_grades(run):
    # Recover the original files when a checkpoint lacks receipts or exceeds the submit limits.
    pending = list(run["questions"])[len(run["receipts"]) * METRIC_BATCH:]
    recover = []
    for k in pending:
        if k not in run["graded"]:
            continue
        case = run["graded"][k]["case"]
        try:
            check_fields(case)
        except ValueError:
            recover.append(k)
            continue
        if ("passed" not in case or any(len(case[f]) > MAX_ROWS or compact_size(case[f]) > JSON_BYTES
                                        for f in ("rows", "expected_rows")) or json_size(case) > METRIC_CASE_BYTES):
            recover.append(k)
    return recover


def reopen_exposed_answers(run):
    pending = list(run["questions"])[len(run["receipts"]) * METRIC_BATCH:]
    for records in (run.get("captured", {}), run["graded"]):
        for case_id in pending:
            if case_id in records and has_worked_examples(records[case_id]["case"].get("definition_read")):
                del records[case_id]
                run["sending"] = False


def progress(run, show_passes=False, for_send=False):
    reopen_exposed_answers(run)
    base = {"run_id": run["run_id"], "metric": run["metric"]}
    check_bytes("run_id", run["run_id"], ID_BYTES)
    for field, value in run["metric"].items():
        check_bytes(f"metric.{field}", value, ID_BYTES)
    recover = old_grades(run)
    if recover:
        return {**base, "status": "recover", "cases": recover}
    todo = [{"case_id": k, "question": q} for k, q in run["questions"].items()
            if k not in run["graded"] and k not in run.get("captured", {})]
    if todo:
        return {**base, "status": "answer", "todo": todo}
    ungraded = [k for k in run["questions"] if k not in run["graded"]]
    if ungraded:
        return {**base, "status": "grade", "cases": ungraded}
    records = [run["graded"][k] for k in run["questions"]]
    if run.get("local"):
        passed = sum(r["passed"] for r in records)
        return {**base, "status": "done", "passed": passed, "failed": len(records) - passed,
                "misses": [{"question": r["case"]["question"], "expected": r["case"]["expected_rows"],
                            "observed": r["case"]["rows"], "reason": r["reason"]} for r in records if not r["passed"]],
                "next": "propose"}
    offset = len(run["receipts"]) * METRIC_BATCH
    if offset < len(records):
        batch = {**base, "batch": len(run["receipts"]) + 1}
        partial = run.get("partial_receipt")
        attempts = run.get("submit_attempts", 0)
        if partial and not for_send:
            batch.update({k: partial[k] for k in ("passed", "failed", "remaining")})
            if partial.get("inconclusive"):
                batch.update(inconclusive=partial["inconclusive"], inconclusive_reason=DISAGREEMENT)
            batch["retries_left"] = MAX_SUBMIT_RETRIES + 1 - attempts
        if run.get("sending"):
            return {**batch, "status": "awaiting_receipt"}
        if attempts > MAX_SUBMIT_RETRIES:
            return {**batch, "status": "retry_limit"}
        if partial and not for_send:
            return {**batch, "status": "retry"}
        cases = [r["case"].copy() for r in records[offset:offset + METRIC_BATCH]]
        for case in cases:
            if case.pop("evidence_partial", False):
                batch.setdefault("partial_evidence", []).append(case["case_id"])
        return {**batch, "status": "submit", "arguments": {"run_id": run["run_id"], "cases": cases}}
    passed = failed = inconclusive = 0
    causes, suggestions = Counter(), list(run.get("partial_suggestions", []))
    for number, receipt in enumerate(run["receipts"], 1):
        undecided = receipt.get("inconclusive", 0)
        if receipt["passed"] + receipt["failed"] + undecided == min(number * METRIC_BATCH, len(records)):
            # A cumulative receipt replaces the earlier counts.
            passed = failed = inconclusive = 0
            causes.clear()
        passed += receipt["passed"]
        failed += receipt["failed"]
        inconclusive += undecided
        causes.update(receipt["by_cause"])
        suggestion = receipt.get("suggestion_id")
        if suggestion and suggestion not in suggestions:
            suggestions.append(suggestion)
    misses = {}
    local_passes = sum(r["passed"] for r in records)
    if not inconclusive or len(records) - local_passes == failed:
        for record in (r for r in records if not r["passed"]):
            misses.setdefault(record["reason"], []).append(record["case"]["question"])
    result = {**base, "status": "done", "passed": passed, "failed": failed, "by_cause": dict(causes),
              "suggestion_ids": suggestions, "misses": misses}
    if inconclusive:
        result.update(inconclusive=inconclusive, inconclusive_reason=DISAGREEMENT,
                      references={k: r["reference"] for k, r in run["graded"].items() if "reference" in r})
    # Older checkpoints keep the signal only in the original submit receipt.
    fix = run.get("fix_on_head") or next((r["fix_on_head"] for r in reversed(run["receipts"])
                                         if r.get("fix_on_head")), None)
    if fix:
        result["fix_on_head"] = fix
    if show_passes:
        result["passing_questions"] = [r["case"]["question"] for r in records if r["passed"]
                                       and (not inconclusive or local_passes == passed)]
    return result


def acknowledge(run, batch, receipt):
    receipts = run["receipts"]
    if 1 <= batch <= len(receipts) and receipts[batch - 1] == receipt:
        return
    n = len(run["questions"])
    offset = (batch - 1) * METRIC_BATCH
    if (batch == len(receipts) + 1 and not run.get("sending")
            and "partial_receipt" in run and run["partial_receipt"] == receipt):
        return
    remaining = receipt.get("remaining", 0)
    retryable = receipt.get("retryable", False)
    inconclusive = receipt.get("inconclusive", 0)
    if (not run.get("sending") or len(run["graded"]) != n or batch != len(receipts) + 1 or offset >= n
            or receipt.get("run_id") != run["run_id"]
            or any(type(receipt.get(k)) is not int or receipt[k] < 0 for k in ("passed", "failed"))
            or type(inconclusive) is not int or inconclusive < 0
            or not isinstance(receipt.get("by_cause"), dict)
            or any(type(v) is not int or v < 0 for v in receipt["by_cause"].values())
            or type(remaining) is not int or not 0 <= remaining <= n or type(retryable) is not bool):
        raise ValueError("The submit receipt does not cover this run's pending batch.")
    total = receipt["passed"] + receipt["failed"] + inconclusive
    end = min(offset + METRIC_BATCH, n)
    previous = run.get("partial_receipt") or {}
    if previous and (retryable or total == end) and (
            remaining > previous["remaining"] or
            any(receipt.get(k, 0) < previous.get(k, 0) for k in ("passed", "failed", "inconclusive"))):
        raise ValueError("This receipt is older than the saved progress. Recover the latest response.")
    if retryable and remaining and total < end:
        if not offset <= total <= end:
            raise ValueError("The running totals do not cover this batch's progress.")
        run["partial_receipt"] = receipt
        suggestion = receipt.get("suggestion_id")
        if suggestion and suggestion not in run.setdefault("partial_suggestions", []):
            run["partial_suggestions"].append(suggestion)
    else:
        if total not in (end - offset, end) or remaining > n - end:
            raise ValueError("The submit receipt does not cover this run's pending batch.")
        receipts.append(receipt)
        run.pop("partial_receipt", None)
        run.pop("submit_attempts", None)
    fix = receipt.get("fix_on_head") or previous.get("fix_on_head")
    if fix:
        run["fix_on_head"] = fix
    run["sending"] = False


def private_file(folder, name):
    path = folder / name
    if path.resolve() != path:
        raise ValueError("Store the check in this project's own directory, without links.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    return path


def cmd_claude_helper(a):
    warehouse = load(a.run / "state.json", {}).get("warehouse") or {}
    tool = a.query_tool
    direct = tool.startswith("mcp__")
    if (warehouse.get("via") != "host" or warehouse.get("tool") != tool
            or not re.fullmatch(r"(?:mcp__)?[\w.-]+__[\w.-]+", tool)
            or (direct and tool.count("__") < 2) or "mcp__call_" in tool):
        raise Blocked("Select the exact read-only MCP query tool verified for this project.")
    core = a.core_plugin or pathlib.Path(__file__).resolve().parents[4] / "atlanai"
    agent = core / "agents" / "metric-check-helper.md"
    if not agent.is_file():
        raise Blocked("Pass --core-plugin with the installed atlanai folder containing the metric-check helper.")
    _, front, prompt = agent.read_text().split("---", 2)
    fields = dict(line.split(": ", 1) for line in front.strip().splitlines())
    tools = fields["tools"].split(", ")
    if direct:
        tools.append(tool)
    runner_name = next((tool.removeprefix(prefix) for prefix in ATLAN_PREFIXES if tool.startswith(prefix)),
                       None if direct else tool)
    binding = f"The bound read-only warehouse query tool is {tool}."
    if runner_name:
        binding += f" In search mode pass name: {runner_name} to mcp__call_read_tool."
    return {"atlanai:metric-check-helper": {
        "description": fields["description"], "tools": tools,
        "prompt": f"{prompt.strip()}\n\n{binding}"}}


def metric_executor(project, run):
    from project import Project
    project = project.resolve()
    manifests = [(project / run / "run.json")] if run else sorted(layout.root(project).glob("*/run.json"))
    choices = []
    for manifest in manifests:
        if manifest.resolve() != manifest or not manifest.is_relative_to(project) or not manifest.is_file():
            continue
        if load(manifest, {}).get("entrypoint") != "project":
            continue
        binding = Project(manifest.parent).execution_binding() or {}
        kind = binding.get("kind")
        if kind in ("sqlite", "duckdb"):
            choices.append({"via": "local", "kind": kind, "run": str(manifest.parent)})
        elif kind == "warehouse" and binding.get("tool"):
            choices.append({"via": "host", "tool": binding["tool"], "run": str(manifest.parent)})
    if len(choices) > 1:
        raise ValueError("Select one of the project's bound executors with --run.")
    if not choices:
        raise ValueError("No read-only executor is bound in this project.")
    return choices[0]


def relay_sql(a):
    from project import Project
    executor = metric_executor(a.project, a.run)
    if executor["via"] != "local":
        raise ValueError("Run the query with the bound read-only warehouse tool.")
    sql = json.load(sys.stdin)["sql"]
    result = result_rows(Project(executor["run"]).execute({"sql": sql, "limit": 1000}))
    return {"sql": sql, "result": {"columns": result["columns"], "rows": result["rows"]}}


def pending_project_resume(project, metrics):
    from analytics_eval import _done, read_jsonl, split_sets
    pending = []
    for folder in sorted(layout.evals(project).glob("*")):
        cases = folder / "eval" / "cases.jsonl"
        if not cases.is_file():
            if (folder / "work/load.json").is_file() and not (folder / "work/spec.json").exists():
                pending.append({"status": "project", "evals": str(folder), "next": "gold"})
            continue
        ids = {r["case_id"] for r in read_jsonl(cases)}
        split = load(folder / "eval/split.json")
        if split:
            ids -= set(split_sets(split)[2])
        hill = folder / "hillclimb"
        retests = sorted(d.name for d in hill.glob("v*") if d.is_dir() and re.fullmatch(r"v[0-9]+", d.name))
        for variant in ["baseline", "raw", *retests]:
            covered = load(hill / variant / "questions.json") or ids
            done = _done(hill / variant / "results.jsonl")
            if any((case, 0) not in done for case in covered):
                pending.append({"status": "project", "evals": str(folder), "next": "todo", "variant": variant})
                break
    if not pending:
        return None
    if len(pending) == 1 and not metrics:
        return pending[0]
    return {"status": "choose", "metric_runs": metrics, "project_checks": pending}


def compact_pin(definition):
    import registry_contract
    fields = registry_contract.schema("metric")["properties"]
    schema = {"properties": {k: v for k, v in fields.items() if k not in ("examples", "provenance", "extensions")}}

    def project(value, spec, field=None):
        if isinstance(value, dict) and field == "value_map":
            omitted = {"examples", "provenance", "extensions", "rationale", "correction", "corrections"}
            return {k: v for k, v in value.items() if k not in omitted and not isinstance(v, (list, dict))}
        if isinstance(value, dict):
            fields = spec.get("properties", {}) if isinstance(spec, dict) else {}
            return {k: project(v, fields[k], k) for k, v in value.items() if k in fields}
        if isinstance(value, list):
            items = spec.get("items", {}) if isinstance(spec, dict) else {}
            return [project(v, items) for v in value]
        return value

    if not isinstance(definition, dict) or not definition:
        raise ValueError("This arm needs its pinned metric definition.")
    return project(definition, schema)


def freeze_data(binding, folder):
    from local_data import file_hash, regular_file
    source = regular_file(binding["path"])
    wal = source.with_name(source.name + ".wal")
    if binding["kind"] != "sqlite" and wal.exists():
        return binding, None
    snapshot = pathlib.Path(tempfile.mkdtemp(dir=folder))
    target = private_file(snapshot, source.name)
    try:
        if binding["kind"] == "sqlite":
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader:
                with closing(sqlite3.connect(target)) as writer:
                    reader.backup(writer)
            digest = file_hash(target)
        else:
            before = file_hash(source)
            shutil.copyfile(source, target)
            digest = file_hash(target)
            if wal.exists() or before != digest or before != file_hash(source):
                raise OSError("The database changed while taking the snapshot.")
        return {**binding, "path": str(target)}, "sha256:" + digest
    except (OSError, sqlite3.Error):
        target.unlink(missing_ok=True)
        snapshot.rmdir()
        return binding, None


def grading_digest():
    return "sha256:" + hashlib.sha256(pathlib.Path(__file__).read_bytes() + HARNESS.read_bytes()).hexdigest()


def pair_stop_reason(run, fallback=None):
    if "closure" in run:
        return run["closure"]
    captures = [cap for arm in run["arms"].values() for cap in arm["captured"].values()]
    failures = [cap["refusal"] for cap in captures if cap.get("refusal")]
    if failures:
        return next((f["reply"] for f in failures if f["reason"] == "session_memory"), failures[0]["reply"])
    if not fallback and any(cap.get("isolation_failed") for cap in captures):
        return "The helper's isolation could not be verified."
    return fallback


def unfinished_pairs(db, proposal_id, before=None):
    pairs = []
    for ident, data in db.execute("SELECT id, data FROM runs WHERE done = 0 ORDER BY rowid"):
        if ident == before:
            break
        run = json.loads(data)
        if "arms" in run and run["arguments"]["proposal_id"] == proposal_id:
            pairs.append({"run_id": ident, "reason": pair_stop_reason(run)})
    return pairs


def prepare_pair(db, a):
    from project import Project
    ids = a.change_id
    if not 1 <= len(ids) <= 25 or len(set(ids)) != len(ids) or not all(i.strip() for i in ids):
        raise ValueError("Select the distinct changes to test.")
    pending = unfinished_pairs(db, a.proposal_id)
    if pending:
        return {"status": "close_unfinished", "unfinished_pairs": pending}
    digest = grading_digest()
    settings = {"helper_agent": a.helper_agent,
                "plugin_version": json.loads((BUILD.parents[2] / "plugin.json").read_text())["version"]}
    if a.model:
        settings["model"] = a.model
    arguments = {"metric_id": a.metric_id, "proposal_id": a.proposal_id, "selected_change_ids": ids,
                 "runtime": {"name": a.harness, "revision": digest, "effective_config": settings},
                 "implementation_digest": digest}
    binding, snapshot = None, None
    if a.run:
        executor = metric_executor(a.project, a.run)
        if executor["via"] == "local":
            if a.warehouse or a.as_of:
                raise ValueError("Choose the same data source for both arms.")
            folder = layout.evals(a.project.resolve()) / "metric-checks"
            binding, snapshot = freeze_data(Project(executor["run"]).execution_binding(), folder)
    if a.as_of:
        if not a.warehouse or datetime.datetime.fromisoformat(a.as_of.replace("Z", "+00:00")).tzinfo is None:
            raise ValueError("Supply the verified warehouse and its time with time zone.")
        snapshot = f"{a.warehouse}@{a.as_of}"
    if snapshot:
        check_bytes("data_snapshot_ref", snapshot, ID_BYTES)
        arguments["data_snapshot_ref"] = snapshot
    ident = uuid.uuid4().hex
    db.execute("CREATE TABLE IF NOT EXISTS preparations (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    db.execute("INSERT INTO preparations VALUES (?, ?)",
               (ident, json.dumps({"arguments": arguments, "binding": binding})))
    return {"prepared": ident, "arguments": arguments}


def start_pair(body, plan):
    questions, keys = indexed(body["questions"]), indexed(body["key"])
    records = {k: q["dataset_record_id"] for k, q in questions.items()}
    if (not keys.keys() <= questions.keys() or len(questions) > 25 or len(set(records.values())) != len(records)
            or any(not isinstance(q["question"], str) or not q["question"].strip() for q in questions.values())
            or any(not isinstance(v, str) or not v for v in records.values())
            or any(k["dataset_record_id"] != records[i] or k.get("expected_declined") is not False
                   or not (isinstance(k.get("expected_rows"), list) or k.get("trusted_sql")) for i, k in keys.items())):
        raise ValueError("The paired questions need distinct records and matching keyed references.")
    arms = {}
    for side in ("base", "candidate"):
        arm = body[side]
        arms[side] = {"run_id": arm["run_id"], "definition": compact_pin(arm["definition"]),
                      "definition_digest": hashlib.sha256(json.dumps(arm["definition"], sort_keys=True).encode()).hexdigest(),
                      "captured": {}, "graded": {}, "receipts": []}
    if not all(a["run_id"] for a in arms.values()) or arms["base"]["run_id"] == arms["candidate"]["run_id"]:
        raise ValueError("The test requires two distinct runs.")
    return {**plan, "run_id": arms["candidate"]["run_id"], "arms": arms, "records": records,
            "questions": {i: q["question"] for i, q in questions.items()}, "key": keys}


def local_start(a):
    if a.coordinator_id:
        metric = None
        with claude_transcript(a.coordinator_id).open() as stream:
            for args, body in completed_calls(stream, "registry__get_artifact", (None, "mcp__call_read_tool")):
                if (a.metric_id == args.get("artifact_id") == body.get("id")
                        and args.get("version_ordinal") == a.revision
                        and (a.revision is not None or args.get("channel") == "latest")):
                    metric = body
        if metric is None:
            raise ValueError("Read the selected metric revision before starting its local check.")
    else:
        metric = tool_body(json.load(sys.stdin))
    definition = metric["metadata"]["definition"]
    if metric.get("kind") != "metric" or (a.metric_id and a.metric_id != metric["id"]):
        raise ValueError("Use the selected metric revision for the local check.")
    questions, keys = [], []
    for i, example in enumerate(definition.get("examples", []), 1):
        q = example.get("question")
        if not isinstance(q, str) or not q.strip():
            continue
        key = {"case_id": f"example-{i}", "expected_declined": False}
        if example.get("sql"):
            key["trusted_sql"] = example["sql"]
        sample = example.get("result") or {}
        rows, cols = sample.get("rows"), sample.get("columns")
        if (isinstance(rows, list) and len(rows) == sample.get("row_count") and isinstance(cols, list)
                and len(set(cols)) == len(cols) and all(isinstance(r, list) and len(r) == len(cols) for r in rows)):
            key.update(expected_rows=named_rows(cols, rows), columns=cols)
        if "trusted_sql" in key or "expected_rows" in key:
            questions.append({"case_id": key["case_id"], "question": q})
            keys.append(key)
        if len(keys) == 25:
            break
    rev = metric["version_ordinal"]
    if a.revision is not None and a.revision != rev:
        raise ValueError("The read returned a different revision.")
    run = start_metric({"run_id": "local_" + uuid.uuid4().hex, "questions": questions, "key": keys,
                        "metric": {"id": metric["id"], "name": metric["name"], "revision": rev}}, rev)
    run.update(local=True, pinned_read={"kind": "metric", "id": metric["id"], "version_ordinal": rev,
                                       "definition": compact_pin(definition)})
    return run


def pair_progress(run):
    if "report" in run:
        return run["report"]
    base = {"run_id": run["run_id"], "arms": {s: a["run_id"] for s, a in run["arms"].items()}}
    if "closure" not in run:
        for field, status in (("captured", "answer"), ("graded", "grade")):
            todo = [{"arm": s, "case_id": k} for s, a in run["arms"].items() for k in run["questions"] if k not in a[field]]
            if todo:
                return {**base, "status": status, "todo": todo}
    for side, arm in run["arms"].items():
        if len(arm["receipts"]) < len(run["records"]):
            return {**base, "status": "submit", "arm": side}
    return {**base, "status": "compare", "comparison": {"run_id": run["run_id"]}}


def pair_prompt(run, arm, case):
    return run["questions"][case] + "\n\nPinned metric definition:\n" + json.dumps(
        arm["definition"], ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def wording(question, sql, result):
    if not sql or result.get("error"):
        return ""
    return json.dumps({"question": question, "sql": sql, "columns": result["columns"], "rows": result["rows"]},
                      ensure_ascii=False, separators=(",", ":"))


def pair_audit(run, arm, case, capture, key):
    from local_data import file_hash
    answer, sql, measured = capture["answer"], capture["answer"]["sql"], capture["result"]
    opening = pair_prompt(run, arm, case)
    relay = wording(run["questions"][case], sql, measured)
    for i, item in enumerate(capture["helpers"]):
        path = pathlib.Path(item["path"])
        if file_hash(path) != item["digest"]:
            raise ExposedAnswer("The captured transcript changed.")
        final, _ = audit_helper(item["session"], item["agent"], run["questions"][case] if i else opening,
                                key, [a["run_id"] for a in run["arms"].values()], not i, sql, measured, path=path,
                                harness=run["harness"], relay=relay, coordinator=run.get("coordinator_id"))
    if not any(isinstance(obj, dict) and all(obj.get(k) == answer.get(k) for k in
               ("answer", "sql", "declined", "decline_reason")) for obj in embedded_json(final)):
        raise ExposedAnswer("The answer differs from the final helper transcript.")


def record_refusal(capture, error):
    reason = "session_memory" if isinstance(error, SessionMemory) else "isolation_failed"
    reply = str(error) if isinstance(error, HelperTranscriptError) else "The helper transcript could not be verified."
    if not isinstance(error, SessionMemory):
        reply += " Start a new test with a fresh helper."
    capture.update(isolation_failed=True, refusal={"reason": reason, "reply": reply})


def capture_pair(run, arm, a):
    from local_data import file_hash
    answer, sql, measured = answer_files(a)
    if answer["sql"] != sql:
        raise ValueError("Capture the SQL the helper returned with its execution receipt.")
    receipt = arm.get("executions", {}).get(a.case_id)
    if receipt or (run["binding"] and sql):
        observed = {"error": measured["error"]} if "error" in measured else {"result": measured}
        if receipt != {"sql": sql, **observed}:
            raise ValueError("Use the execution receipt recorded for this arm and question.")
    if run["harness"] == "claude-code":
        session = a.coordinator_id or run.get("coordinator_id")
        sources = [(claude_transcript(session, ident), session, ident) for ident in a.agent_id or []]
    else:
        sources = [(path.resolve(), None, None) for path in a.transcript or []]
    if not 1 <= len(sources) <= 2:
        raise ValueError("Identify the fresh SQL author and any wording helper.")
    helpers = [{"path": str(path), "session": session, "agent": ident, "digest": file_hash(path)}
               for path, session, ident in sources]
    capture = {"answer": answer, "result": measured, "helpers": helpers}
    seen = [h for side in run["arms"].values() for c in side["captured"].values() for h in c["helpers"]]
    try:
        if any(len({h[k] for h in helpers}) != len(helpers) or
               {h[k] for h in helpers} & {h[k] for h in seen} for k in ("path", "digest")):
            raise ExposedAnswer("Every arm and question requires a fresh helper.")
        pair_audit(run, arm, a.case_id, capture, {})
    except (ValueError, KeyError, TypeError, OSError, Blocked) as error:
        record_refusal(capture, error)
    arm["captured"][a.case_id] = capture
    return {"status": "collection_error" if capture.get("isolation_failed") else "captured",
            "case_id": a.case_id, **capture.get("refusal", {})}


def pair_case(run, case_id):
    case = {"case_id": case_id, "question": run["questions"][case_id], "dataset_record_id": run["records"][case_id]}
    if run.get("trace_id"):
        case["trace_id"] = run["trace_id"]
    return case


def pair_grade(run, arm, case_id, key, trusted):
    cap = arm["captured"][case_id]
    answer, actual = cap["answer"], cap["result"]
    case = pair_case(run, case_id)
    if (cap.get("isolation_failed") or actual.get("error") or (trusted and trusted.get("error"))
            or (key and not answer["sql"] and not answer["declined"])):
        return {**case, "error": "execution_error"}
    if answer["declined"]:
        return {**case, "error": "abstention"}
    case.update(answer=shorten(answer["answer"]), sql=answer["sql"], declined=False, definition_read=arm["definition"])
    check_fields(case)
    if key is None:
        if not case["sql"]:
            return case
        empty = {"columns": [], "rows": []}
        return {**case, "rows": bounded_evidence(case, empty, actual, "", None)["rows"]}
    graded = graded_case(key, {"case": case, "result": actual}, trusted)["case"]
    graded.pop("evidence_partial", None)
    if "expected_rows" in key:
        graded["expected_rows"] = key["expected_rows"]
    return graded


def unscored_reason(result, run_id, case):
    if result:
        meta = result["metadata"]
        if (result["kind"] != "experiment_result" or meta["experiment_id"] != run_id
                or meta["case_id"] != case["case_id"] or meta["dataset_record_id"] != case["dataset_record_id"]):
            raise ValueError("Read the saved result for this arm and question.")
        reasons = {"The submitted grade disagrees with the server's comparison.": DISAGREEMENT,
                   "execution_error": "The check could not complete this answer.",
                   "abstention": "The question was left unanswered."}
        if meta.get("error") in reasons:
            return reasons[meta["error"]]
    return "The check returned no score."


def pair_comparison(run, body, results):
    if (body["run_id"] != run["run_id"] or body["baseline_experiment_id"] != run["arms"]["base"]["run_id"]
            or body["proposal_id"] != run["arguments"]["proposal_id"]
            or set(body["selected_change_ids"]) != set(run["arguments"]["selected_change_ids"])
            or body.get("data_snapshot_ref") != run["arguments"].get("data_snapshot_ref")
            or body["verdict"] not in ("pass", "fail", "inconclusive")):
        raise ValueError("Read the comparison for this tested selection.")
    if body["reason"] == "collection_running":
        return pair_progress(run)
    cases = body["cases"]
    outcomes, needed = {}, []
    inconclusive = 0
    transitions = {(0, 1): "fixed", (1, 0): "newly failing", (0, 0): "still failing", (1, 1): "still passing"}
    for case in cases:
        ident = case["case_id"]
        if (ident in outcomes or run["records"].get(ident) != case["dataset_record_id"]
                or run["questions"][ident] != case["question"]):
            raise ValueError("The comparison does not match the frozen cases.")
        before, after = case["before"], case["after"]
        if case["keyed"]:
            outcome = transitions.get((before.get("score"), after.get("score")))
            if outcome:
                outcomes[ident] = outcome
                continue
            inconclusive += 1
            reasons = []
            for arm, side in (("base", before), ("candidate", after)):
                if side.get("score") is not None:
                    continue
                rid = side.get("result_id")
                if rid and rid not in results:
                    needed.append(rid)
                    continue
                checkpoint = run["arms"][arm]
                reason = unscored_reason(results.get(rid), checkpoint["run_id"], case)
                refusal = checkpoint["captured"].get(ident, {}).get("refusal")
                if refusal:
                    reason = refusal["reply"]
                if reason not in reasons:
                    reasons.append(reason)
            outcomes[ident] = " ".join(reasons)
        elif before.get("output") is not None and after.get("output") is not None:
            outcomes[ident] = "before and after observed"
        else:
            outcomes[ident] = "missing observation"
    if needed:
        return {"status": "read_results", "read_results": needed}
    if (body["verdict"] != "inconclusive" and
            (not body.get("data_snapshot_ref") or outcomes.keys() != run["records"].keys())):
        raise ValueError("The comparison needs complete coverage and a data snapshot.")
    reason = body["reason"]
    if "closure" in run and body["verdict"] == "inconclusive":
        reason = run["closure"]
    elif not body.get("data_snapshot_ref"):
        reason = "The data could not be pinned, so this cannot count as a pass."
    report = {"status": "done", "run_id": run["run_id"], "verdict": body["verdict"], "reason": reason,
              "fixed": body["fixed"], "newly_failing": body["newly_failing"], "cases": cases,
              "outcomes": outcomes, "still_failing": list(outcomes.values()).count("still failing")}
    if inconclusive:
        report["inconclusive"] = inconclusive
    run["report"] = report
    return report


def dispatch_pair(db, run, a):
    progress = pair_progress(run)
    if a.action == "resume":
        return progress
    if a.action == "close":
        if "closure" not in run and progress["status"] not in ("compare", "done"):
            run["closure"] = pair_stop_reason(run, a.reason) or "Collection stopped before the test finished."
            for arm in run["arms"].values():
                for case in run["questions"]:
                    arm["graded"].setdefault(case, {**pair_case(run, case), "error": "execution_error"})
        return pair_progress(run)
    if "closure" in run and a.action not in ("send", "ack", "comparison"):
        raise ValueError("Finish submitting the stopped test.")
    if a.action not in ("comparison", "send", "ack") and run["arguments"]["implementation_digest"] != grading_digest():
        raise ValueError("The grading implementation changed. Start a fresh proposal test.")
    if a.action == "comparison" and progress["status"] == "compare":
        results = [tool_body(load_file(path)) for path in a.result]
        return pair_comparison(run, tool_body(json.load(sys.stdin)), {r["id"]: r for r in results})
    arm = run["arms"].get(a.arm)
    if not arm:
        raise ValueError("Select the base or candidate run.")
    case = getattr(a, "case_id", None)
    if case is not None and case not in run["questions"]:
        raise ValueError("Choose a question in this test.")
    if a.action in ("prompt", "execute", "wording", "capture"):
        if case in arm["captured"]:
            raise ValueError("This answer is already captured.")
        if a.action == "prompt":
            return {"question": pair_prompt(run, arm, case)}
        if a.action == "capture":
            return capture_pair(run, arm, a)
        if a.action == "wording":
            receipt = load_file(a.result)
            measured = result_rows(receipt)
            observation = {"sql": receipt["sql"], "result": measured}
            executions = arm.setdefault("executions", {})
            if (run["binding"] or case in executions) and executions.get(case) != observation:
                raise ValueError("Use this question's execution receipt.")
            executions[case] = observation
            return {"message": wording(run["questions"][case], receipt["sql"], measured)}
        sql = json.load(sys.stdin)["sql"]
        executions = arm.setdefault("executions", {})
        if case not in executions:
            executions[case] = pair_execute(run, sql)
        if sql != executions[case]["sql"]:
            raise ValueError("Use the SQL already executed for this arm and question.")
        return executions[case]
    if progress["status"] == "answer":
        raise ValueError("Capture all questions on both arms before grading.")
    if a.action in ("gold", "grade"):
        keys = saved_key(db, run)
        if not run.get("audited"):
            for side in run["arms"].values():
                for ident, cap in side["captured"].items():
                    if not cap.get("isolation_failed"):
                        try:
                            pair_audit(run, side, ident, cap, keys)
                        except (ValueError, KeyError, TypeError, OSError, Blocked) as error:
                            record_refusal(cap, error)
            run["audited"] = True
        key = keys.get(case)
        if a.action == "gold":
            sql = (key or {}).get("trusted_sql")
            cap = arm["captured"][case]
            if (sql and "expected_rows" not in key and not cap.get("isolation_failed")
                    and not cap["answer"]["declined"] and not cap["result"].get("error")):
                return {} if run["binding"] else {"trusted_sql": sql}
            return {}
        if case not in arm["graded"]:
            trusted = load_file(a.gold_result)
            if key and key.get("trusted_sql") and "expected_rows" not in key and run["binding"]:
                cap = arm["captured"][case]
                if not (cap.get("isolation_failed") or cap["answer"]["declined"] or cap["result"].get("error")):
                    execution = pair_execute(run, key["trusted_sql"])
                    trusted = execution.get("result", execution)
            arm["graded"][case] = pair_grade(run, arm, case, key, trusted)
        return {"status": "graded", **arm["captured"][case].get("refusal", {})}
    receipts, ids = arm["receipts"], list(run["questions"])
    if a.action == "ack":
        receipt = tool_body(json.load(sys.stdin))
        if 1 <= a.batch <= len(receipts) and receipt == receipts[a.batch - 1]:
            return progress
        if (a.batch != len(receipts) + 1 or arm.get("sending") != a.batch or receipt.get("run_id") != arm["run_id"]
                or receipt.get("result_count") != a.batch or receipt.get("remaining") != len(ids) - a.batch):
            raise ValueError("Recover this arm's pending receipt.")
        receipts.append(receipt)
        return pair_progress(run)
    if a.action == "send" and len(receipts) < len(ids) and ids[len(receipts)] in arm["graded"]:
        arm["sending"] = len(receipts) + 1
        return {"status": "submit", "batch": arm["sending"], "arguments": {
            "run_id": arm["run_id"], "cases": [arm["graded"][ids[len(receipts)]]]}}
    raise ValueError("Resume the proposal test at its pending step.")


def pair_execute(run, sql):
    from local_data import call, DataError
    if not run["binding"]:
        raise ValueError("Relay this statement to the selected warehouse.")
    try:
        result = result_rows(call(run["binding"], "execute", sql, limit=1000))
    except DataError:
        return {"sql": sql, "error": "execution_error"}
    return {"sql": sql, "result": result}


def metric_database(args):
    folder = layout.root(args.project.resolve()) / layout.EVALS / "metric-checks"

    db = sqlite3.connect(private_file(folder, "coordinator.sqlite"))
    db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, data TEXT NOT NULL, done INTEGER NOT NULL)")
    if args.action in ("start", "local-start", "capture", "gold", "grade"):
        db.execute("ATTACH DATABASE ? AS grading", (str(private_file(folder, "key.sqlite")),))
        db.execute("CREATE TABLE IF NOT EXISTS grading.keys (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    return db


def saved_key(db, run):
    return json.loads(db.execute("SELECT data FROM grading.keys WHERE id = ?", (run["run_id"],)).fetchone()[0])


def load_file(path):
    return json.loads(path.read_text()) if path else None


def dispatch_metric(db, a):
    db.execute("BEGIN IMMEDIATE")
    if a.action == "prepare":
        return prepare_pair(db, a)
    if a.action in ("start", "local-start"):
        if a.action == "local-start":
            run = local_start(a)
        elif a.prepared:
            row = db.execute("SELECT data FROM preparations WHERE id = ?", (a.prepared,)).fetchone()
            if not row:
                raise ValueError("Use the original start arguments for this proposal test.")
            plan = json.loads(row[0])
            run = start_pair(start_input(a, plan), plan)
            if a.harness and a.harness != plan["arguments"]["runtime"]["name"]:
                raise ValueError("Use the harness that started the test.")
            a.harness = plan["arguments"]["runtime"]["name"]
        else:
            run = start_metric(start_input(a), a.revision)
        session = a.coordinator_id or a.session_id
        harness = a.harness
        if a.coordinator_id or a.call_id or (not harness and os.environ.get("CLAUDECODE")):
            harness = "claude-code"
        if harness == "claude-code" or not harness:
            session = session or os.environ.get("CLAUDE_CODE_SESSION_ID")
            if session:
                harness = "claude-code"
                run["coordinator_id"] = session
        if harness == "codex":
            session = session or os.environ.get("CODEX_THREAD_ID")
        if harness:
            run["harness"] = harness
        if a.trace_id:
            if not re.fullmatch(r"[0-9a-f]{32}", a.trace_id) or int(a.trace_id, 16) == 0:
                raise ValueError("Use the coordinator's reported trace id.")
            run["trace_id"] = a.trace_id
        elif session and harness in ("claude-code", "codex"):
            from analytics_eval import session_trace_id
            run["trace_id"] = session_trace_id(harness, session)
        key = run.pop("key")
        progress_fn = pair_progress if "arms" in run else progress
        row = db.execute("SELECT data FROM runs WHERE id = ?", (run["run_id"],)).fetchone()
        if row:
            saved = json.loads(row[0])
            fields = ("questions", "records", "arguments") if "arms" in run else ("questions", "metric", "revision")
            if saved_key(db, run) != key or any(saved[k] != run[k] for k in fields):
                raise ValueError("A different check is already saved with this run id.")
            if "arms" in run and any(run["arms"][s][k] != saved["arms"][s][k] for s in run["arms"]
                                     for k in ("run_id", "definition_digest")):
                raise ValueError("The response differs from the frozen pair.")
            run = saved
        else:
            db.execute("INSERT INTO grading.keys VALUES (?, ?)", (run["run_id"], json.dumps(key)))
            db.execute("INSERT INTO runs VALUES (?, ?, 0)", (run["run_id"], json.dumps(run)))
        out = progress_fn(run)
        if "arms" in run and "report" not in run:
            pending = unfinished_pairs(db, run["arguments"]["proposal_id"], before=run["run_id"])
            if pending:
                out["unfinished_pairs"] = pending
        return out
    if a.run_id:
        rows = db.execute("SELECT id FROM runs WHERE id = ?", (a.run_id,)).fetchall()
    else:
        rows = db.execute("SELECT id FROM runs WHERE done = 0").fetchall()
        if a.action == "resume":
            project = pending_project_resume(a.project, [r[0] for r in rows])
            if project:
                return project
    if len(rows) != 1:
        raise ValueError("Select the saved check with --run-id." + (" Saved: " + ", ".join(r[0] for r in rows)
                         if rows else " No matching pending check."))
    run = json.loads(db.execute("SELECT data FROM runs WHERE id = ?", rows[0]).fetchone()[0])
    if "arms" in run:
        if getattr(a, "coordinator_id", None) and not run.get("trace_id"):
            from analytics_eval import session_trace_id
            run["trace_id"] = session_trace_id("claude-code", a.coordinator_id)
        out = dispatch_pair(db, run, a)
        db.execute("UPDATE runs SET data = ?, done = ? WHERE id = ?", (json.dumps(run), "report" in run, run["run_id"]))
        return out
    if a.arm or a.action in ("comparison", "wording", "close"):
        raise ValueError("Choose a paired proposal test.")
    if run.get("sending"):
        run.setdefault("submit_attempts", 1)
    if a.action == "resume":
        return progress(run, a.show_passes)
    if a.action == "read":
        return selector(run, a.selected)
    if a.action in ("prompt", "execute", "capture", "grade", "gold"):
        reopen_exposed_answers(run)
    captured = run.setdefault("captured", {})
    if a.action in ("prompt", "execute"):
        if a.case_id in captured or a.case_id in run["graded"]:
            raise ValueError("This worker already answered. Resume the saved check.")
        if a.action == "prompt":
            if run.get("harness") == "claude-code" and run["revision"] is not None and "pinned_read" not in run:
                session = a.coordinator_id or run.get("coordinator_id") or os.environ.get("CLAUDE_CODE_SESSION_ID")
                run["pinned_read"] = pinned_read(run, session)
                db.execute("UPDATE runs SET data = ? WHERE id = ?", (json.dumps(run), run["run_id"]))
            return {"question": helper_prompt(run, a.case_id)}
        db.commit()  # Other helpers can capture their answers while the local query runs.
        return relay_sql(a)
    if a.action == "capture" and a.case_id in old_grades(run):
        del run["graded"][a.case_id]
        run["sending"] = False
    if a.action in ("grade", "capture") and a.answer and a.case_id not in run["graded"]:
        evidence = captured_answer(db, run, a)
        if a.case_id in captured and captured[a.case_id] != evidence:
            raise ValueError("This case already has a different captured answer.")
        captured[a.case_id] = evidence
    if a.action in ("gold", "grade") and (old_grades(run) or run["questions"].keys() - captured.keys() - run["graded"].keys()):
        raise ValueError("Capture every worker's answer before running trusted SQL or grading.")
    if a.action == "gold":
        key = saved_key(db, run)[a.case_id]
        return {"trusted_sql": key["trusted_sql"]} if key.get("expected_rows") is None and key.get("trusted_sql") else {}
    if a.action == "capture":
        out = {"status": "captured", "case_id": a.case_id}
    elif a.action == "grade":
        if a.case_id not in run["graded"]:
            run["graded"][a.case_id] = graded_case(saved_key(db, run)[a.case_id], captured.pop(a.case_id),
                                                  load_file(a.gold_result))
        record = run["graded"][a.case_id]
        out = {"passed": record["passed"], "reason": record["reason"]}
    elif a.action == "send":
        attempts = run.get("submit_attempts", 0)
        if a.resume_retries and attempts > MAX_SUBMIT_RETRIES:
            attempts = run["submit_attempts"] = 1
        run["sending"] = False
        out = progress(run, for_send=True)
        if out["status"] == "retry_limit":
            raise ValueError("Five retries used. The batch is pending. Use send --resume-retries to continue.")
        if out["status"] != "submit":
            raise ValueError("Check the pending questions or recover the previous submit receipt.")
        run["submit_attempts"] = attempts + 1
        run["sending"] = True
    else:
        acknowledge(run, a.batch, json.load(sys.stdin))
        out = progress(run)
    completed = len(run["graded"]) if run.get("local") else len(run["receipts"]) * METRIC_BATCH
    db.execute("UPDATE runs SET data = ?, done = ? WHERE id = ?", (json.dumps(run), completed >= len(run["questions"]),
                                                                   run["run_id"]))
    return out


def metric_commands(parser):
    parser.add_argument("--project", type=pathlib.Path, default=pathlib.Path("."))
    parser.add_argument("--run-id")
    parser.add_argument("--arm", choices=("base", "candidate"))
    cmds = parser.add_subparsers(dest="action", required=True)
    prepare = cmds.add_parser("prepare")
    prepare.add_argument("--metric-id", required=True)
    prepare.add_argument("--proposal-id", required=True)
    prepare.add_argument("--change-id", action="append", required=True)
    prepare.add_argument("--helper-agent", required=True)
    hosts = ("claude-code", "codex", "cursor")
    prepare.add_argument("--harness", choices=hosts, required=True)
    prepare.add_argument("--model")
    prepare.add_argument("--run", type=pathlib.Path)
    prepare.add_argument("--warehouse")
    prepare.add_argument("--as-of")
    for action in ("start", "local-start"):
        start = cmds.add_parser(action)
        start.add_argument("--metric-id")
        start.add_argument("--revision", type=int)
        start.add_argument("--harness", choices=hosts)
        start.add_argument("--prepared")
        start.add_argument("--trace-id")
        start.add_argument("--session-id")
        start.add_argument("--coordinator-id", help="read the start result from this Claude session")
        start.add_argument("--call-id", help="read this start call from the coordinator's Claude JSONL on stdin")
    cmds.add_parser("comparison").add_argument("--result", action="append", type=pathlib.Path, default=[])
    close = cmds.add_parser("close", help="finish an interrupted pair by submitting unscored cases")
    close.add_argument("--reason", help="why collection stopped when no audit refusal was recorded")
    relay = cmds.add_parser("wording")
    relay.add_argument("case_id")
    relay.add_argument("--result", type=pathlib.Path, required=True)
    cmds.add_parser("resume").add_argument("--show-passes", action="store_true")
    cmds.add_parser("read").add_argument("selected")
    cmds.add_parser("executor").add_argument("--run", type=pathlib.Path)
    prompt = cmds.add_parser("prompt")
    prompt.add_argument("case_id")
    prompt.add_argument("--coordinator-id")
    execute = cmds.add_parser("execute", help="run the helper's SQL from stdin on the bound local project")
    execute.add_argument("case_id")
    execute.add_argument("--run", type=pathlib.Path)
    cmds.add_parser("send").add_argument("--resume-retries", action="store_true",
                                          help="continue this batch after its automatic retry limit")
    cmds.add_parser("gold").add_argument("case_id")
    capture, grade = cmds.add_parser("capture"), cmds.add_parser("grade")
    grade.add_argument("--gold-result", type=pathlib.Path)
    for command in (capture, grade):
        command.add_argument("case_id")
        command.add_argument("--answer", type=pathlib.Path, required=command is capture)
        command.add_argument("--result", type=pathlib.Path)
        command.add_argument("--transcript", action="append", type=pathlib.Path)
        command.add_argument("--readback", type=pathlib.Path)
        command.add_argument("--coordinator-id")
        command.add_argument("--agent-id", action="append", help="audit this Claude helper, repeat for a relay")
        trace = command.add_mutually_exclusive_group()
        trace.add_argument("--trace-id")
        trace.add_argument("--session-id")
        command.add_argument("--harness", choices=hosts)
    cmds.add_parser("ack").add_argument("batch", type=int)
    parser.set_defaults(func=cmd_metric)


def cmd_metric(a):
    if a.action == "executor":
        return metric_executor(a.project, a.run)
    if getattr(a, "session_id", None) and not (a.harness or getattr(a, "prepared", None)):
        raise ValueError("Name the worker's harness with its session id.")
    db_file = layout.root(a.project) / layout.EVALS / "metric-checks/coordinator.sqlite"
    if a.action not in ("prepare", "start", "local-start") and not db_file.is_file():
        if a.action == "resume" and not a.run_id:
            project = pending_project_resume(a.project, [])
            if project:
                return project
        raise ValueError("No saved Trident metric check in this project.")
    with closing(metric_database(a)) as db, db:
        return dispatch_metric(db, a)


def blocked_result(a, error):
    action = a.action if a.cmd == "metric" else a.cmd
    if getattr(a, "evals", None):
        folder = pathlib.Path(a.evals).resolve() / "private"
    else:
        project = pathlib.Path(getattr(a, "project", None) or getattr(a, "run", None) or ".").resolve()
        # The project may have been refused because it is inside the worker's run.
        root = next((p for p in (project, *project.parents) if p.name == layout.ROOT), None)
        folder = (root or layout.root(project)) / layout.EVALS / "metric-checks"
    if folder.is_dir() or action not in ("resume", "transcript"):
        try:
            path = private_file(folder, "diagnostics.log")
            fd = os.open(path, os.O_APPEND | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "a") as log:
                print(json.dumps({"command": action, "detail": str(error)}), file=log)
        except (ValueError, OSError):
            pass  # An unavailable private directory must not expose diagnostics on stdout.

    replies = {
        "close": "Select the unfinished proposal test to close.",
        "comparison": "Open the completed test for this proposal.",
        "prepare": "Select the proposal changes and data to test.",
        "local-start": "Choose the metric revision to check on your machine.",
        "wording": "Use the observed result for this question.",
        "start": "Choose the metric and revision to check." if a.cmd == "metric" else "Choose the built agent to check.",
        "resume": "Name the check you want to resume.",
        "read": "Select the metric definition to use for this question.",
        "prompt": "Open the requested metric revision to continue the check.",
        "transcript": "Resume this question in the session where it was answered.",
        "claude-helper": "Resume the check in a fresh session with access to the metric.",
        "capture": "Retry this question in a fresh session with access to the metric.",
        "executor": "Connect a read-only executor for this data.",
        "execute": "Run the question again with the connected read-only executor.",
        "gold": "Finish the pending reference results for this check.",
        "grade": "Resume the check with the complete results for each question.",
        "send": "Resume the pending batch from the saved check.",
        "ack": "Recover the latest confirmation for this batch.",
        "load": "Select a set with a question and reference query for each entry.",
        "show": "Select a loaded set to see its questions.",
        "question": "Select a question from the loaded set.",
        "edit": "Select an unscored question to reword.",
        "drop": "Select the questions to keep in an unscored set.",
        "next": "Open the project that holds the check you want to continue.",
        "link": "Open the saved check in its Atlan workspace.",
    }
    return {"status": "BLOCKED", "reply": replies["capture" if isinstance(error, ExposedAnswer) else action]}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    s = p.add_subparsers(dest="cmd", required=True)
    metric_commands(s.add_parser("metric", help="start, grade or resume a Trident metric check"))
    transcript = s.add_parser("transcript", help="locate the reported Claude session or helper transcript")
    transcript.add_argument("--session-id", default=os.environ.get("CLAUDE_CODE_SESSION_ID"))
    transcript.add_argument("--agent-id")
    transcript.set_defaults(func=lambda a: {"transcript": str(claude_transcript(a.session_id, a.agent_id))})
    helper = s.add_parser("claude-helper", help="Claude Code --agents definition with the project's verified warehouse tool")
    helper.add_argument("--run", type=pathlib.Path, required=True)
    helper.add_argument("--query-tool", required=True)
    helper.add_argument("--core-plugin", type=pathlib.Path, help="installed atlanai plugin folder")
    helper.set_defaults(func=cmd_claude_helper)
    c = s.add_parser("start", help="the built run, where its context lives and the project's eval sets")
    c.add_argument("--project", required=True)
    c.add_argument("--run", help="the run folder to test, when the project holds several")
    c.add_argument("--questions", type=int, default=20,
                   help="how many questions a new set holds, as the generate option names it (the demo uses 8)")
    c.set_defaults(func=cmd_start)
    c = s.add_parser("load", help="a set in a fresh eval folder, trusted answers run or pending")
    c.add_argument("--project", required=True)
    c.add_argument("--file", required=True)
    c.add_argument("--run", help="the run folder to test, when the project holds several")
    c.set_defaults(func=cmd_load)
    c = s.add_parser("gold", help="a warehouse run: read the trusted results the host ran, ready to score")
    c.add_argument("--evals", required=True)
    c.add_argument("--transcript", action="append", help="transcript of the agent that ran the trusted SQL")
    c.add_argument("--allow-missing", action="store_true",
                   help="drop a question whose trusted SQL has no result, instead of stopping")
    c.set_defaults(func=cmd_gold)
    c = s.add_parser("show", help="the loaded set as one markdown table, to read before it runs")
    c.add_argument("--evals", required=True)
    c.set_defaults(func=cmd_show)
    c = s.add_parser("question", help="one question of a check, and the side page opened at it")
    c.add_argument("--evals", required=True)
    c.add_argument("--n", required=True, help="its number in the score, or its id")
    c.set_defaults(func=cmd_question)
    c = s.add_parser("edit", help="reword one question of a loaded set before it is scored")
    c.add_argument("--evals", required=True)
    c.add_argument("--question", required=True, help="its number in the shown table, or its id")
    c.add_argument("--text", required=True, help="the new wording, one full question")
    c.set_defaults(func=cmd_edit)
    c = s.add_parser("drop", help="take questions out of a loaded set before it is scored")
    c.add_argument("--evals", required=True)
    c.add_argument("--questions", required=True, help="numbers in the shown list, or ids, comma separated")
    c.set_defaults(func=cmd_drop)
    c = s.add_parser("next", help="after the result: what to add next, from what this run could not read or left out")
    c.add_argument("--evals", required=True)
    c.add_argument("--run", required=True, help="the run the check tested, as load returned it")
    c.set_defaults(func=cmd_next)
    c = s.add_parser("link", help="the Atlan pages of a check saved to Trident")
    c.add_argument("--evals", required=True)
    c.add_argument("--org", required=True)
    c.add_argument("--origin", default="https://app.atlan.com")
    c.set_defaults(func=cmd_link)
    a = p.parse_args(argv)
    try:
        print(json.dumps(a.func(a), indent=1, default=str))
        return 0
    except (Blocked, ValueError, KeyError, TypeError, AttributeError, OSError, sqlite3.Error) as e:
        print(json.dumps(blocked_result(a, e)))
        return 2


if __name__ == "__main__":
    sys.exit(main())
