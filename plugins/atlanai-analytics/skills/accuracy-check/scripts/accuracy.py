#!/usr/bin/env python3
"""accuracy.py: an accuracy check's fixes, the versions they make, its result and its save.

    python3 accuracy.py fixes --evals <evals-run> --file <fixes.json>
    python3 accuracy.py version --evals <evals-run> --run <run> --metric <name> --head-version <N>
    python3 accuracy.py result --evals <evals-run> [--generated]
    python3 accuracy.py saved --evals <evals-run> --agent <agent> --workspace <name> --org <slug> [--released <metric>:<version> ...]

A fix is applied from <evals-run>/fixes.json, so its shape is checked here rather than trusted.
The set is the source of truth: only a question that asks the opposite is redrafted. Prints one
JSON object; exit 2 means something to correct. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
import locked_runtime  # noqa: E402

HARNESS = pathlib.Path(__file__).resolve().parents[2] / "analytics-build" / "scripts" / "analytics_eval.py"
BANNER = (" *   .  '   *    .   '  *   .    '   *  .",
          " '   *   .   {n} OUT OF {n} RIGHT   .   *   '",
          " .   *    '   .    *   '    .   *    '  .")
SOURCE = ("These questions come from what your team already asks. So the score shows your agent can answer those. "
          "It doesn't show how it does on new questions.")

# A phrase that moves with the calendar, and a date or period that does not. A fix that ties the
# first to the second answers this run's question and every later one wrongly.
RELATIVE = re.compile(r"\b(?:last|this|previous|prior|current|past|recent|latest|next)\s+"
                      r"(?:\d+\s+)?(?:day|week|month|quarter|year|fiscal year|fy)s?\b|\b(?:to date|year to date|ytd|mtd|qtd)\b", re.I)
FIXED = re.compile(r"\b(?:19|20)\d{2}-\d{2}(?:-\d{2})?\b|\bQ[1-4]\s*(?:FY)?\s*'?(?:19|20)?\d{2}\b|\bFY\s*'?\d{2,4}\b"
                   r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2},?\s+)?(?:19|20)\d{2}\b", re.I)

FIX_KINDS = ("metric", "shared", "redraft", "new_metric")

# The check's own task-list items, worded as a caller's flow words them (the demo's check_* and fix_* tasks). The result
# that moves one says so, where it applies: a session's list froze for the whole check while the rule to add them was
# read once at its start (Desktop session, PR 270 at 102baf7b, 2026-12-03).
CHECK_TASKS = ("Check your test questions", "Run your agent on each question", "Score the answers")
FIX_TASKS = ("Find what to fix", "Apply the fix", "Test again")
# The check is a phase of its own: its items replace the list, never sit under the build's (Desktop session, PR 270 at
# 1d64d777, 2026-12-03: the build's eight stayed, one still in progress, with the check's three appended).
TASKS_RELAY = ("Before anything else, where you keep a task list: it now holds only the items in `tasks`, the check's "
               "(and its fixes' once picked). Remove every other item (with TodoWrite or the host's plan tool, write the "
               "list as given; with TaskCreate and TaskUpdate, delete the others), then set each item in `tasks` to its "
               "status there, worded exactly so, with your task-list tool (TaskCreate and TaskUpdate, loading them first "
               "if they are deferred, or the host's plan tool). Never tick an item yourself.")


# In a toolkit job's folder the list is the job's: its flow's items, their statuses worked out by `job state` (audit
# #13, 2026-12-03: this skill's own copy of the demo's wording drifted from the flow and the tracker showed none).
JOB_TASKS = ("Before anything else, where you keep a task list: it follows this folder's job. Run analytics-toolkit's "
             "`job state` and set the list to its tracker, as its `tasks` line says. Never tick an item yourself.")


def with_tasks(result: dict, statuses: list, job=None) -> dict:
    """A result that moves the check's task list: `tasks`, each item with its status, and the relay that says to show
    them, ahead of any other relay. In a toolkit job's folder, the relay that sends the list to the job's tracker."""
    if job:
        result["relay"] = " ".join(x for x in (JOB_TASKS, result.get("relay")) if x)
        return result
    result["tasks"] = [{"content": c, "status": s} for c, s in statuses]
    result["relay"] = " ".join(x for x in (TASKS_RELAY, result.get("relay")) if x)
    return result


RESULT_FILE = "result.json"   # ACC result's whole result, kept in the eval folder


class Blocked(Exception):
    pass


def load(path: pathlib.Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def dump(path: pathlib.Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1), encoding="utf-8")


def cmd_fixes(a) -> dict:
    """Check the diagnosed fixes and write <evals-run>/fixes.json, recommended first: a fix is
    applied from there, so its shape is checked here rather than trusted."""
    ev = pathlib.Path(a.evals)
    fixes = load(pathlib.Path(a.file))
    if not isinstance(fixes, list) or not fixes:
        raise Blocked("Give the fixes as a JSON list, the recommended one first.")
    cases = {json.loads(l)["case_id"] for l in (ev / "eval" / "cases.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()} \
        if (ev / "eval" / "cases.jsonl").exists() else set()
    for n, f in enumerate(fixes, 1):
        kind = f.setdefault("kind", "metric")
        if kind not in FIX_KINDS:
            raise Blocked(f"Fix {n}: kind is one of {', '.join(FIX_KINDS)}.")
        missing = [m for m in f.get("misses") or [] if cases and m not in cases]
        if not f.get("misses") or missing:
            raise Blocked(f"Fix {n} names no miss of this set" + (f": {', '.join(missing)}" if missing else "") + ".")
        if not f.get("why"):
            raise Blocked(f"Fix {n} needs why the miss failed.")
        # Read from the rule in plain words, never from the changes: a parameter's default date is not a pin.
        said = str(f.get("rule_proposed") or "")
        pins = kind in ("metric", "shared") and RELATIVE.search(said) and FIXED.search(said)
        if pins:
            raise Blocked(f"Fix {n} ties a period that moves ({RELATIVE.search(said).group(0)}) to a fixed one "
                          f"({FIXED.search(said).group(0)}): it would answer every later question with that "
                          "date. This miss is the question's wording. Offer rewording the question instead: "
                          'kind "redraft", with a why that says the period is relative.')
        if kind == "redraft" and not re.search(r"opposite|relative", f["why"], re.I):
            raise Blocked(f"Fix {n}: the set is the source of truth; a question is redrafted only when it asks "
                          "the opposite of its SQL, or names a relative period its SQL fixes. Fix the context instead.")
        if kind == "metric":
            if not (f.get("metric") and f.get("rule_now") and f.get("rule_proposed") and f.get("changes")):
                raise Blocked(f"Fix {n} needs metric, rule_now, rule_proposed and changes.")
            _check_changes(n, f["changes"])
        if kind == "shared":
            # One rule in plain words, applied to each metric that answers that kind of question: a miss that
            # repeats on another metric is a habit, and fixing one metric at a time moves it to the next.
            each = f.get("metrics") or []
            if not (f.get("rule_now") and f.get("rule_proposed") and len(each) > 1
                    and all(isinstance(m, dict) and m.get("metric") and m.get("changes") for m in each)):
                raise Blocked(f"Fix {n} is shared: it needs rule_now, rule_proposed and metrics, two or more, each "
                              "with its own changes.")
            for m in each:
                _check_changes(n, m["changes"])
    sourced(ev, fixes)
    problem = fix_problem(ev, fixes)
    if problem:
        raise Blocked(f"{problem} Correct it, then write the fixes again.")
    if (ev / "fixes.json").exists() and load(ev / "fixes.json", []) != fixes:
        # Each round's fixes, kept: a new miss is compared with what earlier fixes already changed. The same fixes
        # written again (a resumed session) are no new round (audit #14, 2026-12-03).
        with (ev / "fixes-history.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"fixes": load(ev / "fixes.json", [])}) + "\n")
    dump(ev / "fixes.json", fixes)
    first = fixes[0]
    named = first.get("metric") or (f"{first['metrics'][0]['metric']} and {len(first['metrics']) - 1} more"
                                    if first.get("kind") == "shared" else first["kind"])
    ask = fixes_ask(fixes, getattr(a, "workspace", None), set_numbers(ev))
    dump(ev / "fixes-ask.json", ask)   # the card again, as it was, for a session that resumes before the pick
    card = score_cards_fixes(ev)
    # The way on (validation of PR 270 at bfa8f098: ACC fixes named none): the job's fixes card with this ask, else ask it.
    after = ({"kind": "question", "run": card, "say": f"question get {card} --options {ev / 'fixes-ask.json'}"} if card else
             {"kind": "wait", "say": "ask `ask` as one multiple-choice native question, as it is; apply only the fixes "
                                     "picked, in order, with approval before writing to Atlan, then test again"})
    return with_tasks({"status": "ok", "fixes": len(fixes), "recommended": named, "file": str(ev / "fixes.json"),
                       "ask": ask, "next": after},
                      [(c, "completed") for c in CHECK_TASKS]
                      + list(zip(FIX_TASKS, ("completed", "pending", "pending"))), job_here(ev))


def sourced(ev: pathlib.Path, fixes: list) -> None:
    """Each example a fix adds without a `source` gets this check's own (`accuracy_check:<set>`): the contract needs one,
    and a fix's example comes from the check, so there is nothing for the model to look up (walk at 75db274a,
    2026-12-04: a fix refused for a missing source, rewritten by hand)."""
    name = str((load(ev / "work" / "spec.json", {}) or {}).get("name") or ev.name)
    for f in fixes:
        parts = [f] + [m for m in f.get("metrics") or [] if isinstance(m, dict)] if isinstance(f, dict) else []
        for c in (c for part in parts for c in part.get("changes") or [] if isinstance(c, dict)):
            if str(c.get("path") or "") in ("examples", "definition.examples") and isinstance(c.get("value"), list):
                for ex in c["value"]:
                    if isinstance(ex, dict) and not ex.get("source"):
                        ex["source"] = f"accuracy_check:{name}"


def fix_problem(ev: pathlib.Path, fixes: list):
    """Why a fix cannot be applied to the check's run as written, checked where it is written, or None."""
    from check import fix_problem as checked, job_of  # this skill's own module, imported late: it imports this one
    return checked(ev, fixes, (job_of(ev) or {}).get("run_dir"))


def set_numbers(ev: pathlib.Path) -> dict:
    """Each question's case id → (its number in the set, its words), as every report numbers them: the spec's order, or
    the order `emit` wrote a written set in."""
    spec = load(ev / "work" / "spec.json", {}) or {}
    records = [r for r in spec.get("records") or [] if isinstance(r, dict)]
    emitted = load(ev / "work" / "emitted.json")
    if isinstance(emitted, list):
        by_id = {r.get("id"): r for r in records}
        records = [by_id[i] for i in emitted if i in by_id]
    return {str(r.get("id")): (n, str(r.get("question") or "")) for n, r in enumerate(records, 1)}


def _sentence(text) -> str:
    """A rule in plain words as a clause after "so": its first letter lowercased (not an acronym's), no full stop."""
    text = " ".join(str(text or "").split()).rstrip(".")
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


def _stop(text) -> str:
    """One full stop at the end, never two."""
    text = " ".join(str(text or "").split()).rstrip(".")
    return text + "." if text else ""


def fixes_ask(fixes: list, workspace=None, numbers=None) -> dict:
    """The "Which fixes should I apply?" card, composed from the checked fixes: one option per fix, never one that
    applies them all, Recommended on the first unless it carries a caution, and Keep the score. It is asked as it is
    (a caller with its own card passes it through it), so its wording is this code's, not the model's. A miss is named
    by its number in the set and its question, as the score showed it, never by its case id (audit #4, 2026-12-03:
    "Miss mined-02", "so When", "..")."""
    numbers = numbers or {}
    lines, options = [], []
    for n, f in enumerate(fixes, 1):
        named = [numbers.get(str(m), (str(m), "")) for m in f.get("misses") or []]
        misses = " and ".join(str(k) for k, _ in named)
        asked = " and ".join(f'"{q}"' for _, q in named if q)
        if f["kind"] == "redraft":
            label, says = f"Reword question {misses}", ("The question names a period that moves, or asks the opposite "
                                                        "of its SQL. I leave your agent's metrics alone and mark the "
                                                        "question to reword.")
        elif f["kind"] == "shared":
            names = [m["metric"] for m in f["metrics"]]
            label = f"Fix {n}: {f.get('answers') or 'every answer of this kind'}"
            says = f"I change {len(names)} metrics, {', '.join(names)}, so {_stop(_sentence(f['rule_proposed']))}"
        else:
            label, says = f"Fix {n}: {f.get('metric') or 'a new metric'}", \
                f"I change {f.get('metric') or 'a new metric'} so {_stop(_sentence(f.get('rule_proposed', '')))}"
        if workspace and f["kind"] != "redraft":
            says += f" I'll ask before saving or releasing changes in {workspace}."
        if n == 1 and not f.get("caution") and f["kind"] != "redraft":
            label += " (Recommended)"
        options.append({"label": label, "description": says})
        head = f"Miss{'es' if len(named) > 1 else ''} {misses}" + (f", {asked}" if asked else "")
        lines.append(f"{head}: {_stop(f['why'])}" + (f" Now: {_stop(f['rule_now'])} Proposed: {_stop(f['rule_proposed'])}"
                                                    if f.get("rule_now") else ""))
    options.append({"label": "Keep the score", "description": "Apply nothing. Keep this score as the bar to beat."})
    return {"question": "Which fixes should I apply?", "text": "\n".join(lines), "options": options}


def _check_changes(n: int, changes: list) -> None:
    for c in changes:
        head = str(c.get("path") or "").split(".")[0]
        if not head or head in ("version", "spec_version") or "value" not in c:
            raise Blocked(f"Fix {n}: each change is a definition field, description or display_name, with a value.")


def _changes_for(fixes: list, metric: str) -> list:
    """A metric's changes: its own fix, or its part of a shared one."""
    for f in fixes or []:
        if f.get("metric") == metric and f.get("changes"):
            return f["changes"]
        for m in f.get("metrics") or [] if f.get("kind") == "shared" else []:
            if isinstance(m, dict) and m.get("metric") == metric and m.get("changes"):
                return m["changes"]
    return []


CARD_KEPT = ("metric_ref", "measure_id", "source_id", "gotchas", "tier", "tier_basis")


def cmd_version(a) -> dict:
    """The next version of a saved metric with its fix applied: the `metadata` for
    registry__append_artifact_version, built from this run's definition, never retyped. The check makes
    the same edit on this machine right after, so this run stays at the version Atlan holds."""
    ev, run = pathlib.Path(a.evals), pathlib.Path(a.run)
    changes = _changes_for(load(ev / "fixes.json", []), a.metric)
    if not changes:
        raise Blocked(f"No fix with changes for {a.metric} in {ev / 'fixes.json'}.")
    body = next((b for b in load(run / "context" / "metrics.json", []) or []
                 if a.metric in (b.get("name"), b.get("display_name"))), None)
    if not body:
        raise Blocked(f"{a.metric} is not in this run's context.")
    d = json.loads(json.dumps(body["definition"]))
    if int(d.get("version") or 1) != a.head_version:
        raise Blocked(f"Atlan holds version {a.head_version} of {a.metric}, but the saved definition here is version "
                      f"{d.get('version') or 1}: someone changed it since. Propose the fix for its owner instead.")
    meta = {"display_name": body.get("display_name") or a.metric, "description": body.get("description")}
    for c in changes:
        keys = c["path"].split(".")
        if keys[0] in ("description", "display_name") and len(keys) == 1:
            meta[keys[0]] = c["value"]
            continue
        node = d
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        node[keys[-1]] = c["value"]
    d["version"] = a.head_version + 1
    # The engine card restates the whole first proposal (its SQL, joins and BI formulas), which is
    # stale once a rule changes and doubles what has to be sent. Atlan keeps its notes and identity.
    engine = (d.get("extensions") or {}).get("metrics_agent")
    if isinstance(engine, dict) and isinstance(engine.get("card"), dict):
        engine["card"] = {k: v for k, v in engine["card"].items() if k in CARD_KEPT}
    meta["definition"] = d
    return {"status": "ok", "metric": a.metric, "version": d["version"], "metadata": meta}


def _runs(ev: pathlib.Path) -> list:
    """The scored runs of the check, first to last: baseline, then each test again."""
    found = [d.name for d in (ev / "hillclimb").glob("*") if (d / "results.jsonl").is_file()]
    later = sorted((v for v in found if re.fullmatch(r"v\d+", v)), key=lambda v: int(v[1:]))
    return (["baseline"] if "baseline" in found else []) + later


def _score(ev: pathlib.Path, variant: str) -> dict:
    out = subprocess.run([sys.executable, str(HARNESS), "summary", "--dir", str(ev), "--variant", variant],
                         capture_output=True)
    try:
        s = json.loads(locked_runtime.decode_utf8(out.stdout))
    except UnicodeDecodeError:
        raise Blocked(f"No score for {variant}: unreadable result.") from None
    except json.JSONDecodeError:
        detail = locked_runtime.decode_utf8(out.stdout or out.stderr, errors="replace")
        raise Blocked(f"No score for {variant}: {detail[-200:]}")
    v = s.get("validation") or {}
    n = int(v.get("n") or 0)
    # The score line's own rounding, from the count right rather than the rounded rate: 23 of 40 is 58% in both.
    right = round(float(v.get("pass_rate") or 0) * n)
    return {"line": s.get("score_line") or "", "n": n, "pct": (200 * right + n) // (2 * n) if n else 0}


def _questions(n) -> str:
    return f"{n} question" if n == 1 else f"{n} questions"


def _compare(ev: pathlib.Path, after: str) -> dict:
    """The before-and-after comparison: column names only against the context, on the same questions, with the
    result's numbers (`result`) and a widget (`widget`)."""
    try:
        out = subprocess.run([sys.executable, str(HARNESS), "before-after", "--dir", str(ev),
                              "--before", "raw", "--after", after], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, encoding="utf-8")
        got = json.loads(out.stdout)
    except ValueError:
        got = {}
    if not got.get("report"):
        raise Blocked("This check has no raw-source pass to compare with. Run the before-and-after pass, "
                      "then ask for the result again.")
    return got


def cmd_result(a) -> dict:
    """The numbers the result is written from, and `text`, the score's lines a card after the result shows as they are;
    the assistant adds one sentence by its outcome (ahead, tie, behind, small set). The banner, when every question is
    right, is put as it is."""
    ev = pathlib.Path(a.evals)
    runs = _runs(ev)
    if not runs:
        raise Blocked("This eval folder has no scored run yet.")
    # Before and after the fix, each as its own run's comparison has it, so the line beside "Accuracy" counts the same
    # questions: a summary of the whole run left a question out on one side only (audit #7, 2026-12-03: "Up from 88%
    # before the fix" beside "Accuracy: 86%."). The first run's is drawn first, so the latest run's card is the last.
    before_fix = (_compare(ev, runs[0]).get("result") or {}) if len(runs) > 1 else None
    # Every check runs the raw-source pass, so every result is against column names only, on the latest run.
    compared = _compare(ev, runs[-1])
    res = compared.get("result") or {}
    if not res or (before_fix is not None and "accuracy" not in before_fix):
        raise Blocked("The comparison has no result numbers. Run the before-and-after again, then ask for the result.")
    frm, to = (before_fix or res)["accuracy"], res["accuracy"]
    right = bool(res.get("all_right"))
    out = {"status": "ok", "banner": "\n".join(b.format(n=res["questions"]) for b in BANNER) if right else "",
           **{k: res[k] for k in ("accuracy", "baseline", "lift", "outcome", "questions", "small_set", "misses",
                                  "turned_around", "lost", "left_out", "lines")},
           "all_right": right, "fixed": len(runs) > 1, "from": frm, "to": to,
           # Where the questions came from is the set's own record (CHECK load writes it), else the caller's flag.
           "source": SOURCE if (load(ev / "work" / "spec.json", {}) or {}).get("generated", a.generated) else ""}
    if compared.get("show_first"):
        # The card it hands over draws the before and after: the same in a line of the text said it twice (Codex final
        # round 4, PR 270 at 66e6706a, turns 8 and 10: "With column names only: 0%. With metrics: 63%." above the score).
        out["lines"] = {**out["lines"], "before_after": ""}
    if len(runs) > 1:
        out["lines"] = {**out["lines"], "fixed": f"Up from {frm}% before the fix." if to > frm else
                        f"Down from {frm}% before the fix." if to < frm else "The same as before the fix."}
        # Which run this one is compared with, where it lives and the questions that changed, as `EVAL report` words
        # it: a line the card carries, not one the model adds (Codex final round 5, PR 270 at 7592ae64, turn 10: run.md
        # said to add it, and the model wrote its own version above the card's lines).
        out["lines"]["compared"] = str(report(ev).get("compared_text") or "")
    # Once the score is answered ("keep", or the card after it), its reply line asks nothing more: after keep it still
    # offered fix or keep (validation of PR 270 at 89466741, 2026-12-04).
    # A job's score card with buttons (Fix one, Keep this score, 2026-12-07) asks in its place: no reply line either.
    out["reply_line"] = "" if answered_since_score(ev, score_cards(ev)) or score_has_buttons(ev) else \
        reply_line(len(res.get("misses") or []))
    # The score's lines for the card that follows the result, as they are: the card draws the before and after.
    released = [f"{name} version {version} is released in {getattr(a, 'workspace', None)}." for name, _, version in
                (r.rpartition(":") for r in getattr(a, "released", None) or [])]
    out["text"] = "\n".join(x for x in [out["lines"].get("accuracy"), out["lines"].get("fixed"),
                                         out["lines"].get("compared"), *released,
                                         out["lines"].get("small_set"), out["lines"].get("isolation"), out["source"]] if x)
    # The score with its misses, as a card shows it: the lines, each miss under its number, and the reply line that ends
    # the turn (audit #5 and #8, 2026-12-03: the misses and the reply line were the model's to assemble).
    out["misses_text"] = misses_text(ev) if out["misses"] else ""
    out["score_text"] = "\n\n".join(x for x in (out["text"], out["misses_text"], out["reply_line"]) if x)
    # The same score for a card with buttons (fix one or keep it), which asks in their place: no reply line (owner,
    # 2026-12-07: "Reply fix" read as an instruction where every other step has a card).
    out["score_lines"] = "\n\n".join(x for x in (out["text"], out["misses_text"]) if x)
    out["next"] = after_result(ev, bool(out["misses"]))
    out.update({k: compared[k] for k in ("show_first", "visual", "side_view") if k in compared})
    if a.widget:
        out["widget"] = compared.get("widget") or ""
    # The result kept as a file, as `ACC fixes` keeps its card: the card after the score takes it as --options <file>
    # and its one sentence on stdin. Both on stdin cannot be, and the walk at 75db274a (2026-12-04) went back and forth
    # between "--options -" (the flow) and "--free-text -" (the toolkit).
    out["file"] = str(ev / RESULT_FILE)
    done = with_tasks(out, [(c, "completed") for c in CHECK_TASKS + (FIX_TASKS if len(runs) > 1 else ())], job_here(ev))
    dump(ev / RESULT_FILE, done)
    return done


def job_here(ev: pathlib.Path):
    """The toolkit job that holds this check's run, or None."""
    from check import job_of  # this skill's own module, imported late: it imports this one
    return job_of(ev)


def report(ev: pathlib.Path) -> dict:
    """`EVAL report`'s result for the check's last run, or {}."""
    try:
        out = subprocess.run([sys.executable, str(HARNESS), "report", "--dir", str(ev)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
        got = json.loads(out.stdout)
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def misses_text(ev: pathlib.Path) -> str:
    """The misses under their numbers, as `EVAL report` prints them."""
    return str(report(ev).get("misses_text") or "")


def score_cards_fixes(ev: pathlib.Path):
    """In a toolkit job's folder, its card that asks which fixes to apply, or None."""
    from check import job_of  # this skill's own module, imported late: it imports this one
    job = job_of(ev) or {}
    flow = load(pathlib.Path(str(job["flow"])), {}) if job.get("flow") else {}
    return next((qid for qid, q in ((flow or {}).get("questions") or {}).items()
                 if isinstance(q, dict) and "ACC fixes" in str(q.get("composed_from") or "")), None)


def score_cards(ev: pathlib.Path) -> dict:
    """In a toolkit job's folder, its cards after a result, read from the job's flow as data: `score` (a printed card
    whose lines are ACC result's, with misses) and `after` (the card with options after the score)."""
    from check import job_of  # this skill's own module, imported late: it imports this one
    job = job_of(ev) or {}
    flow = load(pathlib.Path(str(job["flow"])), {}) if job.get("flow") else {}
    cards = {}
    for qid, q in ((flow or {}).get("questions") or {}).items():
        if isinstance(q, dict) and "ACC result" in str(q.get("text_from") or ""):
            # The score is the card that takes "fix" or "keep", printed or with buttons; the other is the card after it.
            ids = {o.get("id") for o in q.get("options") or [] if isinstance(o, dict)}
            cards.setdefault("score" if {"fix", "keep"} <= ids else "after", qid)
    return cards


def score_has_buttons(ev: pathlib.Path) -> bool:
    """In a toolkit job's folder, whether its score card asks with options a person sees (not a typed reply)."""
    from check import job_of  # this skill's own module, imported late: it imports this one
    job = job_of(ev) or {}
    flow = load(pathlib.Path(str(job["flow"])), {}) if job.get("flow") else {}
    q = ((flow or {}).get("questions") or {}).get(score_cards(ev).get("score") or "", {})
    return any(isinstance(o, dict) and not o.get("hidden") for o in (q or {}).get("options") or [])


def after_result(ev: pathlib.Path, misses: bool) -> dict:
    """Where the check goes after its result, by outcome: with misses the score ends the turn on its reply line, else
    the check asks what next. In a job's folder, the job's own card, with this result's file as its options. A score
    already answered is not asked again: after "keep" the card after the score, and once that is answered the job's
    next (walk at 75db274a, 2026-12-04: ACC result run again after "keep" named the score card once more)."""
    cards = score_cards(ev)
    answered = answered_since_score(ev, cards)
    if cards.get("after") and cards["after"] in answered:
        return {"kind": "command", "run": "job state",
                "say": "the score is answered: go on with the job's next, which job state names"}
    card = cards.get("after" if not misses or answered else "score")
    result = ev / RESULT_FILE
    if card and card == cards.get("after"):
        return {"kind": "question", "run": card,
                "say": f"write the one sentence its card asks for, then question get {card} --options {result} "
                       "--free-text - <<'EOF' with the sentence on the lines before EOF (never in double quotes: the "
                       "shell drops a $ figure)"}
    if card:
        return {"kind": "question", "run": card, "say": f"question get {card} --options {result}"}
    if misses:
        return {"kind": "wait", "say": "show score_text as it is, as the last message of the turn: it ends on reply_line. "
                                       "On \"fix\", improve the score; on \"keep\", ask for more (CHECK next)."}
    return {"kind": "command", "run": f"CHECK next --evals {ev} --run <the run CHECK load returned>",
            "say": "ask for more, with the score's lines as its question's text"}


def answered_since_score(ev: pathlib.Path, cards: dict) -> set:
    """The job's score cards picked since the check's latest scored run: the score's "keep" (or the fixes card's Keep the
    score), and the card after the score."""
    from check import job_of  # this skill's own module, imported late: it imports this one
    job = job_of(ev) or {}
    runs = [ev / "hillclimb" / r / "results.jsonl" for r in _runs(ev)]
    scored_at = max((r.stat().st_mtime for r in runs if r.is_file()), default=0)
    picks, at = job.get("picks") or {}, job.get("picked_at") or {}
    fixes = score_cards_fixes(ev)
    kept = {cards.get("score"): "keep", fixes: "keep"}
    out = {c for c, opt in kept.items() if c and picks.get(c) == opt and (at.get(c) or 0) > scored_at}
    if cards.get("after") and cards["after"] in picks and (at.get(cards["after"]) or 0) > scored_at:
        out.add(cards["after"])
    return out


def reply_line(misses: int) -> str:
    """The last line of a score with misses, which ends the turn: the person replies fix or keep. Fixed copy, so it is
    this code's, not the model's; empty when every question is right."""
    if not misses:
        return ""
    if misses == 1:
        return ('1 still wrong. Reply "fix" and I\'ll find the change behind it. '
                'Reply "keep" to keep this score as the bar to beat.')
    return (f'{misses} still wrong. Reply "fix" and I\'ll find the change behind each miss. '
            'Reply "keep" to keep this score as the bar to beat.')


def cmd_saved(a) -> dict:
    """What saving the check put in Atlan Trident, word for word, for the next question's text."""
    ev = pathlib.Path(a.evals)
    runs = _runs(ev)
    first, last = _score(ev, runs[0]), _score(ev, runs[-1])
    scored = (f"1 round scored {last['pct']}%" if len(runs) == 1
              else f"{len(runs)} rounds scored from {first['pct']}% to {last['pct']}%")
    lines = [f"Saved to {a.workspace}:", f"  {a.agent or 'This check'}, with {_questions(last['n'])} and {scored}"]
    if (ev / "hillclimb" / "raw" / "results.jsonl").is_file():
        lines.append(f"  column names only: {_score(ev, 'raw')['pct']}%")
    for state, given in (("released", a.released), ("withdrawn", a.withdrawn)):
        for r in given or []:
            name, _, version = r.rpartition(":")
            if not name or not version.isdigit():
                raise Blocked(f"--{state} takes <metric>:<version>, not {r!r}.")
            lines.append(f"  {name} version {version}, {state}")
    ids = (load(ev / "state.json", {}) or {}).get("ids") or {}
    agent, exps = ids.get("agent_id"), ids.get("experiments") or {}
    if not exps or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", a.org):
        raise Blocked("Save the check first, and pass the organization's URL slug (--org).")
    base = f"{a.origin}/{a.org}/registry/evals/experiments"
    # The last run's page compares it with the run before it; a saved agent has a page of its own.
    page = f"{base}/agent/{agent}?ws=all" if str(agent).startswith("agent_") else f"{base}/{list(exps.values())[-1]}?ws=all"
    lines.append(f"See the scores in Atlan Trident: {page}")
    return {"status": "ok", "text": "\n".join(lines)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("fixes", help="check the diagnosed fixes and write fixes.json, recommended first")
    c.add_argument("--evals", required=True)
    c.add_argument("--file", required=True, help="a JSON list of fixes")
    c.add_argument("--workspace", help="the Atlan Trident workspace the metrics are saved to, if any")
    c.set_defaults(func=cmd_fixes)
    c = s.add_parser("version", help="the next version of a saved metric with its fix applied")
    c.add_argument("--evals", required=True)
    c.add_argument("--run", required=True)
    c.add_argument("--metric", required=True)
    c.add_argument("--head-version", type=int, required=True, help="the version_ordinal Atlan holds now")
    c.set_defaults(func=cmd_version)
    c = s.add_parser("result", help="the numbers the result is written from, and the banner when every question is right")
    c.add_argument("--evals", required=True)
    c.add_argument("--agent", help="unused; accepted so an older call still runs")
    c.add_argument("--firm", help="unused; accepted so an older call still runs")
    c.add_argument("--generated", action="store_true", help="CHECK load returned generated: true")
    c.add_argument("--widget", action="store_true", help="also return the comparison's widget: the result card, drawn before the result")
    c.add_argument("--released", action="append", help="<metric>:<version>, once per version a fix released")
    c.add_argument("--workspace", help="the Atlan Trident workspace a fix released in")
    c.set_defaults(func=cmd_result)
    c = s.add_parser("saved", help="what saving the check put in Atlan Trident, word for word")
    c.add_argument("--evals", required=True)
    c.add_argument("--agent", required=True)
    c.add_argument("--workspace", required=True)
    c.add_argument("--org", required=True, help="the organization's URL slug, as the proof links use")
    c.add_argument("--origin", default="https://app.atlan.com")
    c.add_argument("--released", action="append", help="<metric>:<version>, once per released version")
    c.add_argument("--withdrawn", action="append", help="<metric>:<version>, once per withdrawn release")
    c.set_defaults(func=cmd_saved)
    a = p.parse_args(argv)
    try:
        from check import with_toolkit  # this skill's own module, imported late: it imports this one
        print(json.dumps(with_toolkit(a.func(a), a), indent=1))
        return 0
    except Blocked as e:
        print(json.dumps({"status": "BLOCKED", "reason": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
