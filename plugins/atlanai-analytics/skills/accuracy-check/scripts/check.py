#!/usr/bin/env python3
"""check.py: run any eval set against the context built in a project.

An eval set is a JSONL file in <project>/.atlan-analytics/evals/sets/, one question per line: {"id",
"question", "sql"}, plus optional "tests" (the metric it checks), "from" (where the question came
from) and "note" (the rule the SQL encodes). A generated set and a brought one look the same.

    python3 check.py start --project <project> [--run <run-dir>]
    python3 check.py load --project <project> --file <set.jsonl> [--run <run-dir>]
    python3 check.py gold --evals <eval-dir>
    python3 check.py show --evals <eval-dir>
    python3 check.py confirm --evals <eval-dir>
    python3 check.py edit --evals <eval-dir> --question <number> --text "<new wording>"
    python3 check.py drop --evals <eval-dir> --questions <numbers or ids>
    python3 check.py next --evals <eval-dir> --run <run-dir>
    python3 check.py link --evals <eval folder> --org <organization slug>
    python3 check.py workspaces --from <workspace list .json | ->

`start` finds the built run, where its context lives, how its SQL is executed and the sets the
project holds. `load` puts a set in a fresh eval folder in .atlan-analytics/evals/ and gets each question's
trusted answer. On a run bound to a local database it runs each trusted SQL there and sets the
questions up for scoring. On a warehouse run nothing on this machine can run SQL, so `load` writes
each trusted SQL to a file and returns `pending_gold`: the host runs each one with the warehouse
query tool, which exports its result to the case's result file. `gold` reads those files and sets
the questions up for scoring. `link` gives the Atlan pages of a saved check:
the agent's runs and the last run. `next`, after the result, names what to add next from what the
run could not read or left out. Every command prints one JSON object; exit 2 means something
the person must supply. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import subprocess
import sys

BUILD = pathlib.Path(__file__).resolve().parents[2] / "analytics-build" / "scripts"
RUNNER, HARNESS = BUILD / "project.py", BUILD / "analytics_eval.py"
sys.path.insert(0, str(BUILD))
import python_version  # noqa: E402

python_version.require()

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
import locked_runtime  # noqa: E402

from eval_runs import Blocked, execution, find_run, fix_problem, load, questions, questions_chip, questions_folder, run_of, set_key, use_case  # noqa: E402,F401  (fix_problem: ACC fixes)
import analytics_eval as harness  # noqa: E402
from run_facts import report_name  # noqa: E402
import layout  # noqa: E402
from accuracy import CHECK_TASKS, with_tasks  # noqa: E402  (this skill's own task-list items)


def dump(path: pathlib.Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")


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
        rows = [l for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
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


# A demo's sample ships the set its check runs, stored whole (questions, trusted SQL, the metric each tests, its class)
# with no answers: the owner, 2026-12-04. The demo drafts no questions; own data still generates them.
DEMO_SET = "demo-check.jsonl"


def firm_of(project: pathlib.Path, run: pathlib.Path) -> str:
    """A demo's firm, from its facts file beside the job, or ''."""
    job = job_for(project, run) or {}
    facts = layout.evals(project).parent / f"{job.get('dataset')}-facts.json" if job.get("dataset") else None
    return str((load(facts, {}) or {}).get("firm") or "") if facts and facts.is_file() else ""


def install_demo_set(project: pathlib.Path, run: pathlib.Path) -> None:
    """In a demo's folder, put its sample's set in the project's sets, once: the job names the sample."""
    job = job_for(project, run) or {}
    if not (job.get("samples") and job.get("dataset")):
        return
    shipped = pathlib.Path(job["samples"]) / job["dataset"] / "evals" / DEMO_SET
    dest = layout.evals(project) / "sets" / DEMO_SET
    if shipped.is_file() and not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(shipped.read_bytes())


def cmd_start(a) -> dict:
    project = pathlib.Path(a.project)
    run = find_run(project, a.run)
    install_demo_set(project, run)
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
    with_tasks(out, list(zip(CHECK_TASKS, ("in_progress", "pending", "pending"))), job_for(project, run))
    if not found:
        out["next"] = "generate"
        return out
    # A demo's sample ships its set: the person chooses it or new questions first, and it loads only then (owner,
    # 2026-12-07: "do you want to use the existing questions or generate from scratch? load should happen after that").
    demo = [s for s in found if pathlib.Path(s["file"]).name == DEMO_SET]
    if demo:
        n = demo[0]["questions"]
        load_cmd = f'{CHECK} load --project "{project}" --file "{demo[0]["file"]}" --run "{run}"'
        team = f"{firm_of(project, run)}'s analysts" if firm_of(project, run) else "your team"
        out["ask"] = {
            "question": f"Use the {n} questions {team} already ask, or write new ones?",
            "text": (f"I test your agent on {n} questions {team} already ask, each with a known answer. Each is answered "
                     "with metrics, and again with column names only. Helper agents in this chat write any new "
                     "questions and answer each one."),
            "options": [{"label": f"Use the {n} existing questions",
                         "description": "Each with its known answer. I test them straight away."},
                        {"label": f"Write {a.questions} new questions",
                         "description": "From scratch, from the dashboard and past queries. You see them before they run."}]}
        return {**out, "next": "ask", "load": demo[0]["file"], "load_command": load_cmd,
                "say": "Ask `ask` through the caller's card. On the existing questions, run load_command as given, "
                       "drafting no questions."}
    # The one set is the questions written for this agent: the person picked the check, and "Which questions?" offered
    # only those (2026-11-26).
    if len(found) == 1 and found[0]["written"]:
        # The next command whole, with this check's values filled: a bare "load" left --project for the model to
        # remember, which is how CHECK start failed on Desktop (validation of PR 270 at 7dca52d0).
        load = f'{CHECK} load --project "{project}" --file "{found[0]["file"]}" --run "{run}"'
        return {**out, "next": "load", "load": found[0]["file"], "load_command": load,
                "say": f"Load the set, drafting no questions: {load}"}
    # With a set the person brought, they choose, even when it is the only one: a caller that skips
    # this question tests questions nobody picked.
    q = lambda n: f"{n} question{'' if n == 1 else 's'}"  # noqa: E731
    names = ", ".join(f"{s['name']} ({q(s['questions'])})" for s in found)
    out["ask"] = {
        "question": "Which questions should I test your agent with?",
        "text": ("I test your agent on questions with known answers. "
                 f"This folder has {len(found)} set{'s' if len(found) != 1 else ''}: {names}.\n"
                 "A helper agent in this chat answers each question fresh with metrics, "
                 "and a second with column names only. I compare both answers with the known one. "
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
        rq.write_text(json.dumps({"sql": r["golden_sql"], "limit": 1000}), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(RUNNER), "--run-dir", str(run), "--full", "execute", str(rq)],
                              capture_output=True, timeout=120)
        try:
            res = json.loads(locked_runtime.decode_utf8(proc.stdout))
        except UnicodeDecodeError:
            res = {"status": "error", "message": "The local query runner returned no readable result."}
        except json.JSONDecodeError:
            detail = locked_runtime.decode_utf8(proc.stderr or proc.stdout, errors="replace")
            res = {"status": "error", "message": detail[:300]}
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


def gold_host(ev: pathlib.Path, records: list) -> dict:
    """Read only the query exports designated for this set by CHECK load."""
    out, failed, missing = [], [], []
    for r in records:
        case = r["id"]
        try:
            harness.artifact_name(case)
            given = harness.eval_path(ev, pathlib.Path("eval", "gold-in", f"{case}.json"))
            if not given.is_file():
                missing.append({"id": case, "why": "no query result file yet"})
                continue
            exported = harness.result_json(given)
            # A plain connector export uses the case's assigned filename. A replay envelope
            # additionally binds that result to the exact statement on the frozen question.
            if isinstance(exported, dict) and "sql" in exported and "result" in exported:
                res = harness.read_replay(given, r["golden_sql"])
            else:
                res = harness.saved_query_result(exported)
        except (harness.Blocked, ValueError, OSError, TypeError, AttributeError) as exc:
            raise Blocked(f"Cannot read the query export for {case}. Save the warehouse result "
                          "as JSON at its assigned result_file, then run gold again.") from exc
        why = _keep(res)
        if why:
            failed.append({"id": r["id"], "why": why})
            continue
        gold = {"columns": res.get("columns") or [], "rows": res["rows"], "source": "file",
                "ran_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
        try:
            target = harness.eval_path(ev, pathlib.Path("eval", "gold", f"{case}.json"))
        except harness.Blocked as exc:
            raise Blocked(f"The gold output for {case} must stay in this eval folder.") from exc
        dump(target, gold)
        out.append({"id": r["id"], "rows": len(gold["rows"]), "first": gold["rows"][0][:4]})
    return {"ran": out, "failed": failed, "missing": missing}


def stage(ev: pathlib.Path, slug: str) -> None:
    """Set the questions up for scoring (EVAL init and import-spec). Nothing is stored anywhere new."""
    for step in (["init", "--slug", slug], ["import-spec", "--spec", str(ev / "work" / "spec.json")]):
        proc = subprocess.run([sys.executable, str(HARNESS), step[0], "--dir", str(ev), *step[1:]],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if proc.returncode:
            raise Blocked(f"Setting the questions up for scoring failed at {step[0]}: {(proc.stdout or proc.stderr)[-300:]}")


def read_set(src: pathlib.Path) -> list:
    rows = []
    ids = set()
    for n, line in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            raise Blocked(f"{src.name} line {n} is not JSON.")
        if not isinstance(r, dict) or not all(isinstance(r.get(key), str) and r[key].strip()
                                              for key in ("question", "sql")):
            raise Blocked(f"{src.name} line {n} needs a question and its SQL.")
        try:
            case = harness.artifact_name(str(r.get("id") or f"q{len(rows) + 1}"))
        except harness.Blocked as exc:
            raise Blocked(f"{src.name} line {n} needs an id suitable for a result filename.") from exc
        if case.casefold() in ids:
            raise Blocked(f"{src.name} line {n} repeats a question id.")
        ids.add(case.casefold())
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
    return side_view.lifted(side_view.handed(chip(side_view.show_card(run, "questions", questions_dir=ev))))


def show_agent(run: pathlib.Path) -> dict:
    """What a check works on, as it starts: the agent this folder holds. Not when this sitting already showed it or the
    build's own card."""
    import side_view
    return side_view.lifted(side_view.handed(chip(side_view.welcome(run))))


# A chip's side-view line says to run "this" again with `--widget`; no command of this skill takes it (audit #2,
# 2026-12-03: `CHECK load`'s chip said so). The command draws the widget itself where the host shows one.
RERUN = (" If you have a `show_widget` tool, run this again with `--widget`, pass the HTML to it instead, and add "
         "`--widget` to every later `visual` call.")


def chip(shown: str) -> str:
    """A chip handed over by this skill's commands: its side-view lines without the advice to run it again with a flag."""
    out = []
    for line in str(shown or "").split("\n"):
        if line.startswith("side view: "):
            try:
                said = json.loads(line[len("side view: "):])
            except ValueError:
                said = None
            if isinstance(said, dict) and isinstance(said.get("next"), str):
                said["next"] = said["next"].replace(RERUN, "")
                line = "side view: " + json.dumps(said, ensure_ascii=False)
        out.append(line)
    return "\n".join(out)


def chip_lines(shown: str) -> str:
    """A plain chip's own lines, without its side-view line, for a question's text; empty for a widget (HTML)."""
    lines = str(shown or "").split("\n\nside view: ")[0].strip()
    return "" if lines.startswith("<") else lines


def finish(ev: pathlib.Path, plan: dict, ran: dict) -> dict:
    """Keep the questions whose trusted SQL ran, write the spec and selection, and stage them."""
    name, rows, records = plan["set"], plan["rows"], plan["records"]
    kept = {g["id"] for g in ran["ran"]}
    records = [r for r in records if r["id"] in kept]
    if not records:
        raise Blocked(f"I couldn't work out the known answer to any question in {name} from your data: " +
                      "; ".join(f"{f['id']}: {f['why']}" for f in ran["failed"]))
    by_id = {str(r.get("id") or f"q{i}"): r for i, r in enumerate(rows, 1)}
    # eval-generation marks each question it wrote; a set the person brought carries no mark. ACC result reads it here.
    generated = all(r.get("generated") is True for r in rows)
    dump(ev / "work" / "spec.json", {"name": name, "source_description": f"eval set {name}.jsonl", "records": records,
                                     "set_key": set_key(plan["file"], rows), "generated": generated})
    dump(ev / "work" / "selection.json", [{"id": rec["id"], "metric": by_id[rec["id"]].get("tests") or "",
                                           "from": by_id[rec["id"]].get("from") or f"eval set {name}",
                                           "expected": next(g["first"] for g in ran["ran"] if g["id"] == rec["id"])}
                                          for rec in records])
    stage(ev, re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "eval-set")
    run = pathlib.Path(plan["run"])
    # A set the person brought runs once they pick it: the pick is the yes. A written set they said yes to when it was
    # written (eval-generation's SCOPE confirm, beside the set) is not asked about again. A set written for this check is
    # shown and asked before it runs: the owner wants one question, "Test your agent on these 8 questions?", even after
    # the person picked the check (2026-12-03).
    said_yes = load(pathlib.Path(plan["file"]).with_suffix(".confirmed.json"), {}) or {}
    # In a job's folder its card asks every time, a second check too: a yes given to the set when it was written held
    # for every later check, which then ran with no question (audit #10, 2026-12-03).
    if not generated or (said_yes.get("set_key") == set_key(plan["file"], rows) and not yes_card(job_of(ev) or {})):
        confirm(ev)
    out = {"status": "ok", "run": str(run), "evals": str(ev), "context_saved_to": saved_to(run), "set": name,
           "generated": generated, "execution": plan["execution"],
           "questions": len(records), "dropped": ran["failed"], "selection": str(ev / "work" / "selection.json"),
           "confirmed": confirmed(ev),
           # Not again when writing the set just showed it.
           **show_questions(run, since=0 if not job_of(ev) or confirmed(ev) else None, ev=ev)}
    if out["confirmed"]:
        out["next"] = "Run the set and score it: EVAL todo, then the answering agents and EVAL collect. " + NO_ANNOUNCE
        return with_tasks(out, list(zip(CHECK_TASKS, ("completed", "in_progress", "pending"))), job_of(ev))
    # The chip's lines go in the set's question, which CHECK show composes: its side-view line said to put them in "the
    # next native question's text", which a card composed by a tool cannot take (audit #2, 2026-12-03).
    lines = chip_lines(out.get("show_first"))
    if lines:
        (ev / "work" / CHIP).write_text(lines, encoding="utf-8")
        out.pop("show_first", None)
        out.pop("visual", None)
        # Its side view said to show `show_first`, which this result no longer has (walk at 75db274a, 2026-12-04).
        out.pop("side_view", None)
    out["next"] = f"CHECK show --evals {ev}, then its card{card_hint(ev)}, before anything runs. " + NO_ANNOUNCE
    return with_tasks(out, list(zip(CHECK_TASKS, ("completed", "pending", "pending"))), job_of(ev))


def job_for(project: pathlib.Path, run: pathlib.Path):
    """The toolkit's job in this working folder that holds this run (a demo's), read as data, or None."""
    folder = project / ".atlan-analytics"
    for p in sorted(folder.glob("*-job.json")) if folder.is_dir() else []:
        job = load(p, {}) or {}
        if isinstance(job, dict) and "flow" in job and job.get("run_dir") and \
                pathlib.Path(job["run_dir"]).resolve() == pathlib.Path(run).resolve():
            return job
    return None


def with_toolkit(result, a):
    """A result in a toolkit job's folder names `toolkit`, the exact command that runs the toolkit, as the job records
    it: results that name toolkit steps (question get ...) carried none (validation of PR 270 at 89466741, 2026-12-04)."""
    try:
        job = job_of(pathlib.Path(a.evals)) if isinstance(result, dict) and getattr(a, "evals", None) else None
    except (OSError, ValueError):
        job = None
    if isinstance(result, dict):   # CHECK and ACC whole, as `toolkit` is (Desktop session, PR 270 at 2c94a2a9, 2026-12-04)
        result = {**result, "check": CHECK, "acc": ACC}
    return {**result, "toolkit": job["toolkit"]} if job and job.get("toolkit") else result


PYTHON = locked_runtime.python_launcher()

# The commands this skill's results name whole: a model that kept one in a shell variable ran it as one program name.
CHECK = f'{PYTHON} "{pathlib.Path(__file__).resolve()}"'
ACC = f'{PYTHON} "{pathlib.Path(__file__).resolve().with_name("accuracy.py")}"'


def job_of(ev: pathlib.Path):
    """The toolkit's job that holds this check's run, or None."""
    run = run_of(ev)
    return job_for(ev.resolve().parents[2], run) if run else None


def yes_card(job: dict):
    """The job's card that asks to test a shown set: the flow question whose option records the yes (`check.yes`)."""
    flow = load(pathlib.Path(str(job.get("flow") or "")), {}) if job.get("flow") else {}
    for qid, q in ((flow or {}).get("questions") or {}).items():
        if isinstance(q, dict) and any(isinstance(o, dict) and o.get("effect") == "check.yes" for o in q.get("options") or []):
            return qid
    return None


def yes_options(job: dict) -> set:
    """Every option of the job's flow that records a yes to a set (`check.yes`), as `<card>.<option>`."""
    flow = load(pathlib.Path(str(job.get("flow") or "")), {}) if job.get("flow") else {}
    return {f"{qid}.{o.get('id')}" for qid, q in ((flow or {}).get("questions") or {}).items() if isinstance(q, dict)
            for o in q.get("options") or [] if isinstance(o, dict) and o.get("effect") == "check.yes"}


def card_hint(ev: pathlib.Path) -> str:
    """In a job's folder, the card that asks the set's question: its id and how to pass CHECK show's ask to it."""
    card = yes_card(job_of(ev) or {})
    return (f", asked as the job's {card}: question get {card} --options - with CHECK show's result on stdin (analytics-toolkit)"
            if card else ": ask its question")


def page_url(run: pathlib.Path):
    """The run's side page while it serves, so it lists the questions as they run; else None."""
    try:
        import side_page
        return side_page.running(run)
    except Exception:  # noqa: BLE001 - no page reads as no page
        return None


# The person's yes to a set, before anything runs: the run's answers and scores refuse to start without it. Written
# questions ran with no question asked (Desktop session, PR 270 at 102baf7b, 2026-12-03).
CONFIRMED = "confirmed.json"
# The set's chip lines, kept by `load` for the question `show` composes.
CHIP = "questions-chip.txt"


def confirm(ev: pathlib.Path) -> None:
    spec = load(ev / "work" / "spec.json", {}) or {}
    dump(ev / "work" / CONFIRMED, {"set_key": spec.get("set_key"), "questions": len(spec.get("records") or [])})


def confirmed(ev: pathlib.Path) -> bool:
    return (ev / "work" / CONFIRMED).is_file()


def cmd_load(a) -> dict:
    project = pathlib.Path(a.project)
    run = find_run(project, a.run)
    src = pathlib.Path(a.file)
    rows = read_set(src)
    gone = dropped_before(project, run, src.stem)
    ev = evals_dir(project, run)
    records = [{"id": str(r.get("id") or f"q{i}"), "question": r["question"], "question_spec": r.get("note") or "",
                "golden_sql": r["sql"], "review_status": "approved", "provenance": {"source": f"eval set {src.stem}"},
                "modes": []} for i, r in enumerate(rows, 1)]
    if gone and len(gone) < len(records):
        # The person took these out of this set before it was scored: loading it again keeps them out (audit #9).
        records = [r for r in records if r["id"] not in gone]
        dump(ev / "work" / "dropped-by-person.json", sorted(gone))
    how = execution(run)
    plan = {"set": src.stem, "file": str(src.resolve()), "run": str(run), "execution": how, "rows": rows, "records": records}
    if how["via"] == "local":
        return finish(ev, plan, gold_local(run, ev, records))
    # A warehouse run: the host runs each trusted SQL. Keep the plan so `gold` can finish it.
    dump(ev / "work" / "load.json", plan)
    pending = []
    (ev / "eval" / "gold-in").mkdir(parents=True, exist_ok=True)
    for r in records:
        sql = ev / "eval" / "requests" / f"{r['id']}.sql"
        sql.parent.mkdir(parents=True, exist_ok=True)
        sql.write_text(r["golden_sql"].strip() + "\n", encoding="utf-8")
        pending.append({"id": r["id"], "sql_file": str(sql), "result_file": str(ev / "eval" / "gold-in" / f"{r['id']}.json")})
    return {"status": "pending_gold", "run": str(run), "evals": str(ev), "set": src.stem, "execution": how,
            "questions": len(records), "pending": pending,
            "next": "Run each sql_file exactly as written with the read-only warehouse tool or CLI. Export "
                    "the complete JSON response directly to its result_file, then run `check.py gold --evals <evals>`. "
                    "If the runner cannot export the result, report the check as pending."}


def dropped_before(project: pathlib.Path, run: pathlib.Path, name: str) -> set:
    """The questions the person took out of this set in its newest load for this run that was never scored."""
    found = [ev for ev in layout.evals(project).glob(run.name + "*") if (ev / "work" / "spec.json").is_file()
             and (load(ev / "work" / "spec.json", {}) or {}).get("name") == name]
    if not found:
        return set()
    ev = max(found, key=lambda e: (e / "work" / "spec.json").stat().st_mtime)
    if any((d / "results.jsonl").is_file() for d in (ev / "hillclimb").glob("*")):
        return set()
    return set(load(ev / "work" / "dropped-by-person.json", []) or [])


def cmd_gold(a) -> dict:
    ev = pathlib.Path(a.evals)
    plan = load(ev / "work" / "load.json")
    if not plan:
        raise Blocked(f"No pending set in {ev}: run `check.py load` first.")
    if (ev / "work" / "spec.json").is_file():
        raise Blocked(f"The set in {ev} is already set up for scoring.")
    ran = gold_host(ev, plan["records"])
    if ran["missing"] and not a.allow_missing:
        raise Blocked("No result yet for " + "; ".join(f"{m['id']}: {m['why']}" for m in ran["missing"]) +
                      ". Run each sql_file exactly as written and export the query result to its assigned "
                      "result_file, then run `gold` again.")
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
    out = {"status": "ok", "questions": asked["total"], "table": table(asked), "confirmed": confirmed(ev)}
    if out["confirmed"]:
        return {**out, "next": "The person said yes to these questions: run them."}
    chip_text = (ev / "work" / CHIP).read_text(encoding="utf-8") if (ev / "work" / CHIP).is_file() else ""
    ask = run_ask(asked["total"], "\n\n".join(x for x in (chip_text.strip(), listed(asked)) if x))
    if scored_before(ev):
        # A second check of a set already scored: new questions are on offer beside it, before Skip (audit #10).
        ask["options"].insert(2, {"label": f"Write {asked['total']} new question{'' if asked['total'] == 1 else 's'}",
                                  "description": "From what your team already asks, in place of these."})
    return {**out, "show_first": show_message(asked["total"], table(asked)), "ask": ask,
            "relay": ASK_NOW, "next": f"Show show_first, then ask `ask`{card_hint(ev)}. On Test, CHECK confirm --evals {ev}, "
                                      "then run the set."}


def scored_before(ev: pathlib.Path) -> bool:
    """Whether an earlier check of this run scored the same set."""
    name = (load(ev / "work" / "spec.json", {}) or {}).get("name")
    return any(other != ev and (load(other / "work" / "spec.json", {}) or {}).get("name") == name
               and any((d / "results.jsonl").is_file() for d in (other / "hillclimb").glob("*"))
               for other in ev.parent.glob(re.sub(r"-\d+$", "", ev.name) + "*"))


def listed(asked: dict) -> str:
    """The set in the question's own text, one plain line a question: its number, its words and the metric it tests. The
    question is what the person says yes to, so it carries what they say yes to: on Desktop the table in `show_first` was
    saved to a file and never shown, and the person read "Test your agent on these 8 questions?" with none of the 8
    (Desktop session, PR 270 at 1c3b8ac1, 2026-12-04). Known answers stay in the table and on the side page."""
    clean = lambda t: " ".join(str(t or "").split())  # noqa: E731
    return "\n".join(f"{r['n']}. {clean(r['question'])}" + (f" ({clean(r['metric'])})" if clean(r["metric"]) else "")
                     for r in asked["rows"])


def table(asked: dict) -> str:
    """The set as one markdown table: the number each question keeps, the question, the metric it tests, its known answer."""
    clean = lambda t: " ".join(str(t or "").split()).replace("|", "/")  # noqa: E731
    lines = ["| # | Question | Metric it tests | Known answer |", "| ---: | --- | --- | --- |"]
    lines += [f"| {r['n']} | {clean(r['question'])} | {clean(r['metric']) or 'No metric yet'} | {clean(r['known'])} |"
              for r in asked["rows"]]
    return "\n".join(lines)


# The model's own lines around the set's question: "I'll show you the set when it's ready, before anything runs." and
# "Before I run anything, I need your go-ahead." (Desktop session, PR 270 at 1d64d777, 2026-12-03). Main: "add no line
# of your own about the questions or the page".
NO_ANNOUNCE = ("Write no line of your own about the questions or the question to come, before or after them: the chip "
               "and the table say it, and the question asks it.")

# A reword keeps the question's trusted SQL and known answer, so it may change the words, never what is asked: a reword
# that changes the meaning is scored against the old answer (validation of PR 270 at 4abe142f, 2026-12-04). Said where
# an edit is made and in its result.
REWORD = ("A reword keeps the question's meaning: its trusted SQL and known answer stay as they are. A change that asks "
          "for something else (another period, measure, filter or grouping) is not a reword: drop that question with "
          "CHECK drop instead.")

# How the set and its question reach the person, said with them: a check ran its set with this question never asked,
# and a Desktop run (PR 270 at 1d64d777, 2026-12-03) asked it with the questions never shown.
ASK_NOW = ("Show `show_first` as it is, as its own chat message: the same words, the table exactly as printed, nothing "
           "before it. Then ask `ask`, with nothing of your own between: through the caller's card when it has one (`ask` "
           "passed to that card as it is), else as one native question, its `text` first in the question's text, with "
           "its options unchanged. Run "
           "nothing until they pick: no answering agent, no collect. On Test, record it with CHECK confirm; on Edit, "
           "change the set (CHECK edit, CHECK drop) and show it again. " + REWORD + " On Skip, stop the check. " + NO_ANNOUNCE)


def cmd_confirm(a) -> dict:
    """Record the person's yes to the loaded set (their Test on the set's question): its run and score start only then."""
    ev = pathlib.Path(a.evals)
    if not (ev / "work" / "spec.json").is_file():
        raise Blocked(f"No loaded set in {ev}: run `check.py load` (and `gold` on a warehouse run) first.")
    job = job_of(ev)
    card = yes_card(job) if job is not None else None
    # Any card's yes counts: the set's own card (Test them) or the demo's pick of its existing questions; never another
    # option of those cards (write new ones).
    if card and str((job or {}).get("check_picked") or "") not in yes_options(job):
        # In a job's folder the yes is the person's Test on the job's card, recorded by the toolkit: never the model's.
        raise Blocked(f"The person has not said yes on this folder's card: ask {card} (question get {card} --options - "
                      "with CHECK show's result on stdin, analytics-toolkit), and on Test confirm again.")
    confirm(ev)
    return with_tasks({"status": "ok", "evals": str(ev), "confirmed": True,
                       "next": "Run the set and score it: EVAL todo, then the answering agents and EVAL collect."},
                      list(zip(CHECK_TASKS, ("completed", "in_progress", "pending"))), job)


def show_message(n: int, table: str) -> str:
    """The set as a chat message, where no side page lists it: fixed copy around the table, sent as it is."""
    one = n == 1
    head = ("1 question to test your agent on. It comes from a dashboard tile or a past query your team wrote. "
            "The known answer is what that tile or query returns." if one else
            f"{n} questions to test your agent on. Each comes from a dashboard tile or a past query your team wrote. "
            "The known answer is what that tile or query returns.")
    tail = ("It is answered twice from a clean start: once with metrics, and once with column names only." if one else
            "Each question is answered twice from a clean start: once with metrics, and once with column names only.")
    return f"{head}\n\n{table}\n\n{tail} About {max(n, 2)} minutes."


def cmd_question(a) -> dict:
    """One question of a check, for a person who asked to see it (the accuracy card's marks ask by number): its record,
    and the side page's address opened at it while the page serves."""
    import eval_runs
    ev = pathlib.Path(a.evals)
    rows = (questions(ev) or {}).get("rows") or []
    row = next((r for r in rows if str(a.n) in (str(r["n"]), r["id"])), None)
    if row is None:
        raise Blocked(f"No question {a.n} in this check. Name it by its number, 1 to {len(rows)}.")
    run = eval_runs.run_of(ev)
    url = page_url(run) if run else None
    return {"status": "ok", "question": row, **({"page": f"{url}#l=tests&t={row['n']}"} if url else {})}


def run_ask(n: int, text: str = "") -> dict:
    """The question that asks to run a shown set, worded for one question or for several, with `text` (the set's chip
    lines) first in its text."""
    one = n == 1
    return {**({"text": text} if text else {}), "question": "Test your agent on this question?" if one else f"Test your agent on these {n} questions?",
            "options": [{"label": "Test it (Recommended)" if one else "Test them (Recommended)",
                         "description": "I test it with helper agents in this chat, with metrics and with column names only." if one else
                         f"I test all {n} with helper agents in this chat, with metrics and with column names only."},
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
    # The person's wording, copied: `-` reads it from stdin, in a quoted heredoc, where the shell leaves a $ figure as it
    # is (walk at 75db274a, 2026-12-04: --text took only an argument).
    text = " ".join((sys.stdin.read() if a.text == "-" else a.text or "").split())
    if len(text) < 8 or not text.endswith("?"):
        raise Blocked("Give the new wording as one full question, ending with a question mark.")
    before = rec["question"]
    rec["question"] = text
    dump(ev / "work" / "spec.json", spec)
    dump(ev / "work" / "edited-by-person.json",
         (load(ev / "work" / "edited-by-person.json", []) or []) + [{"id": rec["id"], "from": before, "to": text}])
    set_file = ev.parent / "sets" / f"{spec.get('name')}.jsonl"
    if set_file.is_file():
        rows = [json.loads(l) for l in set_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        for n, r in enumerate(rows, 1):
            if str(r.get("id") or f"q{n}") == rec["id"]:
                r["question"] = text
        set_file.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    stage(ev, re.sub(r"[^a-z0-9]+", "-", str(spec.get("name") or "eval-set").lower()).strip("-") or "eval-set")
    (ev / "work" / CONFIRMED).unlink(missing_ok=True)   # the yes was to the set as it stood: show it and ask again
    number = next(n for n, r in enumerate(records, 1) if r is rec)
    return {"status": "ok", "evals": str(ev), "question": number, "id": rec["id"], "from": before, "to": text,
            "set_file": str(set_file) if set_file.is_file() else None, "keeps": REWORD,
            "next": f"{REWORD} {changed_next(ev)}"}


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
    (ev / "work" / CHIP).unlink(missing_ok=True)   # its count was the set's before the drop
    for i in ids:
        (ev / "eval" / "gold" / f"{i}.json").unlink(missing_ok=True)
    stage(ev, re.sub(r"[^a-z0-9]+", "-", str(spec.get("name") or "eval-set").lower()).strip("-") or "eval-set")
    (ev / "work" / CONFIRMED).unlink(missing_ok=True)
    return {"status": "ok", "evals": str(ev), "questions": len(kept), "dropped": sorted(ids), "next": changed_next(ev)}


def changed_next(ev: pathlib.Path) -> str:
    """After a change to the set (validation of PR 270 at bfa8f098: edit and drop named no way on): the set again, and
    its question, before anything runs."""
    return f"Another change, or CHECK show --evals {ev}, then its card{card_hint(ev)}. Nothing runs before Test."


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
    history_used = bool(inputs.get("history")) or (log.is_file() and any(l.strip() for l in log.read_text(encoding="utf-8").splitlines()))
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
    tail = ([{"key": "save", "label": "Review sharing in Atlan Trident",
              "description": "Review who can see questions, answers, generated SQL and scores for every run. "
                             "Nothing is sent yet."}] if questions >= SMALL_SET else []) \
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


def cmd_workspaces(a) -> dict:
    """One consent card for the whole check. Keep workspace IDs in option order, with no ID for the local choice."""
    try:
        got = json.loads(sys.stdin.read() if a.source == "-" else pathlib.Path(a.source).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Blocked(f"Pass the workspace list as the tool returned it, as JSON: {e}")
    items = got.get("items") if isinstance(got, dict) else got
    items = [w for w in items or [] if isinstance(w, dict) and w.get("id") and w.get("workspace_status", "active") == "active"]
    own = [w for w in items if w.get("kind") == "user_default"][:1]
    # Leave room for the local choice even on a four-option host.
    shared = [w for w in items if w.get("kind") != "user_default" and w.get("can_manage")][:3 - len(own)]
    if not own + shared:
        raise Blocked("The check stays here. Choose a personal workspace or one you manage to share it.")
    options = [{"label": "Your personal workspace", "description": "Send these results for only you to see."} for _ in own]
    for w in shared:
        name = w.get("display_name") or w.get("name") or w["id"]
        options.append({"label": f"Share with {name}", "description": "Everyone with access to this workspace can see these results."})
    options.append({"label": "Keep it on this machine", "description": "Send nothing to Atlan Trident."})
    question = ("Sharing sends every run of this check (column names only, with metrics and all retests) to Atlan Trident. "
                "It includes questions, tags, scores, run details and any recorded answers, generated SQL, timing, "
                "context IDs and versions. Only a hash of the trusted SQL is sent. "
                "Which workspace should receive the results, or should I keep them here?")
    return {"status": "ok", "question": question, "options": options,
            "workspaces": [w["id"] for w in own + shared]}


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


def main(argv=None) -> int:
    # A pipe on Windows is read in its code page, which turns the person's "René" and "£" into other characters.
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8-sig")   # Windows PowerShell also puts a byte order mark first
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("start", help="the built run, where its context lives and the project's eval sets")
    c.add_argument("--project", required=True)
    c.add_argument("--run", help="the run folder to test, when the project holds several")
    c.add_argument("--questions", type=int, default=20,
                   help="how many questions a new set holds, as the generate option names it (a caller passes its own)")
    c.set_defaults(func=cmd_start)
    c = s.add_parser("load", help="a set in a fresh eval folder, trusted answers run or pending")
    c.add_argument("--project", required=True)
    c.add_argument("--file", required=True)
    c.add_argument("--run", help="the run folder to test, when the project holds several")
    c.set_defaults(func=cmd_load)
    c = s.add_parser("gold", help="a warehouse run: read the trusted results the host ran, ready to score")
    c.add_argument("--evals", required=True)
    c.add_argument("--allow-missing", action="store_true",
                   help="drop a question whose trusted SQL has no result, instead of stopping")
    c.set_defaults(func=cmd_gold)
    c = s.add_parser("show", help="the loaded set as one markdown table, to read before it runs")
    c.add_argument("--evals", required=True)
    c.set_defaults(func=cmd_show)
    c = s.add_parser("confirm", help="record the person's yes to the loaded set: its run starts only then")
    c.add_argument("--evals", required=True)
    c.set_defaults(func=cmd_confirm)
    c = s.add_parser("question", help="one question of a check, and the side page opened at it")
    c.add_argument("--evals", required=True)
    c.add_argument("--n", required=True, help="its number in the score, or its id")
    c.set_defaults(func=cmd_question)
    c = s.add_parser("edit", help="reword one question of a loaded set before it is scored")
    c.add_argument("--evals", required=True)
    c.add_argument("--question", required=True, help="its number in the shown table, or its id")
    c.add_argument("--text", required=True, help="the new wording, one full question; - reads it from stdin: pass it in a "
                   "quoted heredoc (<<'EOF'), never in double quotes, where the shell drops a $ figure")
    c.set_defaults(func=cmd_edit)
    c = s.add_parser("drop", help="take questions out of a loaded set before it is scored")
    c.add_argument("--evals", required=True)
    c.add_argument("--questions", required=True, help="numbers in the shown list, or ids, comma separated")
    c.set_defaults(func=cmd_drop)
    c = s.add_parser("next", help="after the result: what to add next, from what this run could not read or left out")
    c.add_argument("--evals", required=True)
    c.add_argument("--run", required=True, help="the run the check tested, as load returned it")
    c.set_defaults(func=cmd_next)
    c = s.add_parser("workspaces", help="ask whether and where to share this check, from the workspace list")
    c.add_argument("--from", dest="source", required=True,
                   help="registry__list_workspaces's result as JSON: a file, or - for stdin")
    c.set_defaults(func=cmd_workspaces)
    c = s.add_parser("link", help="the Atlan pages of a check saved to Trident")
    c.add_argument("--evals", required=True)
    c.add_argument("--org", required=True)
    c.add_argument("--origin", default="https://app.atlan.com")
    c.set_defaults(func=cmd_link)
    a = p.parse_args(argv)
    try:
        print(json.dumps(with_toolkit(a.func(a), a), indent=1, default=str))
        return 0
    except Blocked as e:
        print(json.dumps({"status": "BLOCKED", "reason": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
