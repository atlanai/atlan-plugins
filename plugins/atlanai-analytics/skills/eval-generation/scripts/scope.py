#!/usr/bin/env python3
"""scope.py: the use case and the metric-aware question pool for an eval set.

The analytics run already holds what an eval set needs to be about something: its use case
(`interaction.json`), the metrics built for it (`context/metrics.json`), and every dashboard
tile and history shape the engine verified, each linked to the metrics it computes
(`context/queries.json`, `engine/metric_cards.json`). This script turns that into eval-builder
input, picks the set (the focus metric first, then breadth) and writes it. Standard library only.

    python3 scope.py inputs --project <project> [--run <run-dir>] [--use-case "<text>"]
    python3 scope.py pick --gen <gen-dir> [--limit 20] [--spare 4] [--focus-count 2]
    python3 scope.py wait --gen <gen-dir> [--wait 240]
    python3 scope.py emit --gen <gen-dir> --name <set name>
    python3 scope.py confirm --set <set.jsonl>
    python3 scope.py ready --set <set.jsonl>

`emit` writes <project>/.atlan-analytics/evals/sets/<name>.jsonl, one question per line: {"id", "question",
"sql", "tests", "from", "generated"}, the same shape as a set a person brings, so whatever runs a set runs
this one. Every command prints one JSON object. Exit 2 means something the person must supply.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "analytics-build" / "scripts"))
import python_version  # noqa: E402

python_version.require()

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
import locked_runtime  # noqa: E402

from eval_runs import Blocked, built_runs, engine_dir, execution, find_run, question_counts, set_key, use_case  # noqa: E402
import layout  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import contested  # noqa: E402

# Words that say nothing about which metric a use case needs.
_STOP = {"a", "an", "and", "the", "of", "to", "in", "on", "for", "by", "or", "is", "it", "its", "with",
         "which", "what", "why", "how", "that", "this", "build", "agent", "answers", "answer", "each",
         "per", "as", "at", "from", "be", "are", "was", "were", "their", "they", "not", "all", "one"}


def load(path: pathlib.Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def dump(path: pathlib.Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1), encoding="utf-8")


def gen_dir(project: pathlib.Path, run: pathlib.Path) -> pathlib.Path:
    """Where a set is drafted, outside the run: answering agents read the run."""
    return layout.evals(project) / "gen" / run.name


def cmd_inputs(a) -> dict:
    project = pathlib.Path(a.project)
    run = find_run(project, a.run)
    ev = gen_dir(project, run)
    interaction = load(run / "interaction.json", {}) or {}
    intent = use_case(run, a.use_case or "")
    if not (intent.get("domain") or intent.get("purpose")):
        raise Blocked("The run records no use case. When the conversation does not say, ask once: \"What should "
                      "your agent answer, and for whom? One line is enough.\" Pass the reply with --use-case.")
    metrics = load(run / "context" / "metrics.json", []) or []
    queries = load(run / "context" / "queries.json", []) or []
    engine = engine_dir(run)
    cards = load(engine / "metric_cards.json", {}) if engine else {}
    if not metrics or not queries:
        raise Blocked("Your agent has no metrics or saved queries yet. Once I build them, I can write questions to test it.")
    if not (cards or {}).get("metrics"):
        raise Blocked("I can't tie questions to your agent's metrics here. Bring your own questions instead: one "
                      "question and its SQL per line, in .atlan-analytics/evals/sets/.")
    if ev.exists():
        shutil.rmtree(ev)
    refs_by_vq = cards.get("metric_refs_by_vq") or {}
    names = {c.get("metric_ref"): c.get("display_name") or c.get("name") for c in cards.get("metrics") or []}
    focus = (interaction.get("focus") or "").removeprefix("metric:")
    focus_ref = next((r for r, n in names.items() if n == focus), None)

    pool, rows = {}, []
    for q in queries:
        ext = ((q.get("definition") or {}).get("extensions") or {}).get("metrics_agent") or {}
        evid = ext.get("evidence") or {}
        vq = ext.get("vq_id") or evid.get("vq_id")
        sql = (q.get("definition") or {}).get("sql")
        if not vq or not sql:
            continue
        prov = evid.get("provenance") or {}
        hist = prov.get("history") or {}
        lane = "tile" if prov.get("lane") == "bi" else "history"
        pool[vq] = {"source": lane, "metrics": refs_by_vq.get(vq, []),
                    "runs": hist.get("n_exec"), "tile": ((prov.get("bi") or {}).get("visual"))}
        rows.append({"id": vq, "sql": sql, "dialect": (q.get("definition") or {}).get("dialect"),
                     "exec": hist.get("n_exec") or (1 if lane == "history" else None),
                     "users": hist.get("n_distinct_users")})
    verified = len(rows)
    # Hard questions: past queries the build did not keep, and splits of a kept one, each read against the metrics.
    hard = _hard_inputs(run, metrics, cards, queries, rows)
    for r in hard["rows"]:
        pool[r["id"]] = r.pop("pool")
    rows += hard["rows"]
    src = ev / "src"
    src.mkdir(parents=True)
    (src / "pool.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    for schema in ("database-schema.json", "table-schema.json"):  # a local build, a warehouse build
        if (run / "context" / schema).is_file():
            shutil.copy(run / "context" / schema, src / schema)
    tables = sorted({t for m in metrics for t in _tables(m)})
    text = {c.get("metric_ref"): f"{c.get('display_name') or ''} {c.get('description') or ''}"
            for c in cards.get("metrics") or []}
    want = _words(f"{intent.get('domain') or ''} {intent.get('purpose') or ''}")
    scope = {"run": str(run.resolve()), "use_case": intent, "focus": focus_ref,
             "metrics": [{"ref": r, "name": n, "relevance": len(want & _words(text.get(r, "")))}
                         for r, n in names.items()],
             "related": _related(engine, focus_ref), "pool": pool, "profiles": hard["profiles"], "slices": hard["slices"]}
    dump(ev / "scope.json", scope)
    dialect = next((r["dialect"] for r in rows if r.get("dialect")), None) or execution(run).get("dialect") \
        or execution(run).get("kind")
    return {"status": "ok", "run": str(run), "gen": str(ev), "use_case": intent, "focus": names.get(focus_ref) or None,
            "pool": verified, "tiles": sum(1 for p in pool.values() if p["source"] == "tile"),
            "past_queries": sum(1 for p in pool.values() if p["source"] == "unkept"),
            "splits": sum(1 for p in pool.values() if p["source"] == "split"),
            "dialect": dialect, "tables": tables, "src": str(src),
            "evalgen": evalgen(str(ev))}


def _history(run: pathlib.Path) -> list:
    """The run's past queries, as the build read them: its own copy (context/querylog.jsonl), else the history files
    among its sources (a demo's are kept in parts: <file>.part1, .part2, ...). Each row {sql, exec, user}."""
    texts = []
    own = run / "context" / "querylog.jsonl"
    if own.is_file():
        texts.append(own.read_text(encoding="utf-8"))
    else:
        meta = load(run / "run.json", {}) or {}
        root = pathlib.Path(meta.get("source_root") or "")
        for source in meta.get("sources") or []:
            if source.get("kind") != "query_history" or not meta.get("source_root"):
                continue
            path = root / source["path"]
            parts = sorted(path.parent.glob(path.name + ".part*"), key=lambda p: int(re.sub(r"\D", "", p.suffix) or 0))
            texts += [path.read_text(encoding="utf-8")] if path.is_file() else [p.read_text(encoding="utf-8") for p in parts]
    out = []
    for line in "".join(texts).splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        sql = next((row.get(k) for k in ("sql", "statement_text", "query_text", "QUERY_TEXT") if isinstance(row.get(k), str)), None)
        if sql and re.match(r"\s*(with|select)\b", sql, re.I):
            out.append({"sql": sql, "exec": row.get("exec") if isinstance(row.get("exec"), int) else 1,
                        "users": row.get("users") if isinstance(row.get("users"), int) else None,
                        "user": row.get("executed_by") or row.get("user_name")})
    return out


def _hard_inputs(run: pathlib.Path, metrics: list, cards: dict, queries: list, rows: list) -> dict:
    """Past queries the build did not keep, and a split of each metric's simplest kept query by a column its analysts
    use and it does not group by, as pool rows; with each metric's profile (what it measures, on which rule) and the
    columns the history only picks values of. Read from the run's own metrics and history, never a sample's."""
    import hashlib
    refs_by_vq = cards.get("metric_refs_by_vq") or {}
    by_name = {c.get("display_name") or c.get("name"): c.get("metric_ref") for c in cards.get("metrics") or []}
    linked: dict = {}
    for r in rows:
        for ref in refs_by_vq.get(r["id"], []):
            linked.setdefault(ref, []).append(r)
    profiles = {by_name[m.get("name")]: contested.profile(m, [r["sql"] for r in linked.get(by_name[m.get("name")], [])])
                for m in metrics if by_name.get(m.get("name"))}
    history = _history(run)
    kept = {contested.normalize(r["sql"]) for r in rows}
    statements = [h["sql"] for h in history] + [r["sql"] for r in rows]
    slices = contested.slice_columns(statements)
    dialect = next((r["dialect"] for r in rows if r.get("dialect")), None)
    grouped: dict = {}
    for h in history:
        n = contested.normalize(h["sql"])
        if n in kept:
            continue
        g = grouped.setdefault(n, {"sql": h["sql"], "exec": 0, "users": set(), "counted": 0})
        g["exec"] += h["exec"]
        g["counted"] = max(g["counted"], h["users"] or 0)
        if h["user"]:
            g["users"].add(h["user"])
    out = []
    for n, g in grouped.items():
        users = sorted(g["users"])
        out.append({"id": "past-" + hashlib.sha1(n.encode()).hexdigest()[:10], "sql": g["sql"], "dialect": dialect,
                    "exec": g["exec"], "users": len(users) or g["counted"] or None,
                    # the most common issuer, so the eval engine's service-account gate applies to it
                    **({"user_name": users[0]} if len(users) == 1 else {}),
                    "pool": {"source": "unkept", "metrics": [], "runs": g["exec"], "tile": None}})
    # A split of each metric's simplest kept query, by the dimension its analysts use most that the metric lacks.
    schema = {}
    for c in (load(run / "context" / "database-schema.json", {}) or {}).get("columns") or []:
        schema.setdefault(f"{c.get('schema')}.{c.get('table')}".lower(), set()).add(str(c.get("column")).lower())
    asked = contested.asked_dimensions(statements)
    for ref, p in profiles.items():
        for r in sorted(linked.get(ref, []), key=lambda r: -(r.get("exec") or 0)):
            used = {w for pred in contested.predicates(r["sql"]) for w in re.findall(r"[a-z_][a-z0-9_$]*", pred)}
            have = set().union(*(schema.get(t, set()) for t in contested.tables(r["sql"]))) if schema else set()
            options = sorted((c for c in have if c in asked and c not in p["dims"] and c not in used
                              and not c.endswith("_id")), key=lambda c: (-asked[c], c))
            variant = next((v for v in (contested.split_by(r["sql"], c, schema) for c in options) if v), None)
            if variant:
                column = options[[contested.split_by(r["sql"], c, schema) for c in options].index(variant)]
                out.append({"id": "split-" + hashlib.sha1(variant.encode()).hexdigest()[:10], "sql": variant,
                            "dialect": r.get("dialect") or dialect, "exec": r.get("exec"), "users": r.get("users"),
                            "pool": {"source": "split", "metrics": [], "runs": r.get("exec"), "tile": None,
                                     "contests": {"metric": ref, "kind": "breakdown", "asked": [column], "defined": [],
                                                  "why": f"it splits the metric by {column}, which the metric does "
                                                         "not group by"}}})
                break
    return {"rows": out, "profiles": profiles, "slices": sorted(slices)}


def _words(text: str) -> set:
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", text.lower()) if w not in _STOP and len(w) > 2}


def _tables(metric: dict) -> list:
    entity = ((metric.get("definition") or {}).get("source") or {}).get("entity")
    return [entity] if entity else []


def _related(engine: pathlib.Path, focus_ref) -> list:
    """Metrics one edge away from the focus, nearest first."""
    edges = (load(engine / "metric_relationships.json", {}) or {}).get("edges") or []
    out = []
    for e in sorted(edges, key=lambda e: -(e.get("confidence") or 0)):
        for a, b in ((e.get("from_ref"), e.get("to_ref")), (e.get("to_ref"), e.get("from_ref"))):
            if a == focus_ref and b and b not in out:
                out.append(b)
    return out


_SQL_NOISE = re.compile(r"""'(?:[^']|'')*'|--[^\n]*|/\*[\s\S]*?\*/""")
_AGGREGATE = re.compile(r"\b(count|count_if|sum|avg|min|max|median|mode|stddev\w*|var\w*|approx_\w+|percentile_\w+|"
                        r"listagg|array_agg|string_agg|any_value|div0)\s*\(|\bgroup\s+by\b|\bdistinct\b", re.I)
_PROBE = re.compile(r"\bwhere\s+(false|1\s*=\s*0)\b|\blimit\s+0\b", re.I)
# A data test (dbt's wrapper names its result `failures` and `should_warn`) and a freshness check
# (the latest load time of a table) watch the pipeline, not the business: no person asks them.
_DATA_TEST = re.compile(r"\bshould_(warn|error)\b|\bas\s+failures\b", re.I)
_FRESHNESS = re.compile(r"\bmax\s*\(\s*(\w+\.)?(_loaded_at|_fivetran_synced|_airbyte_extracted_at|_sdc_batched_at|"
                        r"_etl_loaded_at|_dbt_updated_at|loaded_at|inserted_at)\s*\)", re.I)


def unfit(sql: str):
    """Why a query cannot anchor a question, or None. A statement that returns no row by design
    is a probe; one with no aggregate lists records, and no one-line question reproduces a list;
    a data test or a freshness check watches the pipeline, and no person asks it."""
    if not (sql or "").strip():
        return None  # nothing to read: the engine's own gate decides
    bare = _SQL_NOISE.sub(" ", sql or "")
    if _PROBE.search(bare):
        return "a test query that returns nothing"
    if _DATA_TEST.search(bare):
        return "a data test, not a business question"
    if _FRESHNESS.search(bare):
        return "a freshness check on when tables last loaded"
    if not _AGGREGATE.search(bare):
        return "lists records, with no total or count"
    return None


def cmd_pick(a) -> dict:
    ev = pathlib.Path(a.gen)
    work = ev / "work"
    scope = load(ev / "scope.json")
    cands = load(work / "candidates.json")
    if not scope or cands is None:
        raise Blocked("Run `inputs`, then eval-builder `build`, before `pick`.")
    skipped = [{"id": c["id"], "why": unfit(c.get("sql"))} for c in cands if unfit(c.get("sql"))]
    cands = [c for c in cands if not unfit(c.get("sql"))]
    want = a.limit + max(0, a.spare)  # spares: a draft can find a question unanswerable
    pool = scope["pool"]
    names = {m["ref"]: m["name"] for m in scope["metrics"]}

    def metric_of(c):
        refs = (pool.get(c.get("query_id")) or {}).get("metrics") or []
        return refs[0] if refs else None

    def strength(c):  # a tile first, then how often analysts ran it, then the engine's own score
        p = pool.get(c.get("query_id")) or {}
        return (p.get("source") != "tile", -(p.get("runs") or 0), -sum((c.get("scores") or {}).values()))

    focus = scope.get("focus")
    relevance = {m["ref"]: m.get("relevance") or 0 for m in scope["metrics"]}
    # Hard questions first: a past query on a built metric's measure whose rule differs (contested), at most one per
    # metric (two at most); with fewer than `hard`, a split of a metric by a column it does not group by (breakdown). Each is a miss a
    # change to that metric fixes, so a demo's first score leaves the fix loop something to fix.
    mix = _mix(a, ev, scope)
    hard_rows = _hard(cands, scope, focus, relevance, min(max(0, mix["hard"] if mix else a.hard), a.limit),
                      max(1, a.hard_per_metric))
    hard_refs = {m for m, _, _ in hard_rows}
    hard_ids = {c["id"] for _, c, _ in hard_rows}
    normal = [c for c in cands if (pool.get(c.get("query_id")) or {}).get("source") not in ("unkept", "split")]
    slices = scope.get("slices") or []
    easy = _easy(cands, pool, hard_ids, slices, mix["easy"]) if mix else []
    if mix:   # the rest test a metric's rule: a question the column names alone answer is not one of them
        normal = [c for c in normal if c["id"] not in {e["id"] for e in easy}
                  and contested.difficulty(c.get("sql") or "", slices) == "rule"]

    by_metric: dict = {}
    for c in normal:
        m = metric_of(c)
        if m:
            by_metric.setdefault(m, []).append(c)
    for lst in by_metric.values():
        lst.sort(key=strength)
    related = [m for m in scope.get("related") or [] if m in by_metric and m != focus]
    order = ([focus] if focus in by_metric else []) + related + \
        sorted((m for m in by_metric if m != focus and m not in related),
               key=lambda m: (-relevance.get(m, 0), strength(by_metric[m][0])))
    # The rest come from the other metrics first: a metric a hard question contests comes last.
    order = [m for m in order if m not in hard_refs] + [m for m in order if m in hard_refs]
    chosen, taken = [(m, c) for m, c, _ in hard_rows] + [(metric_of(c), c) for c in easy], {m: 0 for m in by_metric}
    if focus in by_metric and focus not in hard_refs:
        for c in by_metric[focus][:a.focus_count]:
            chosen.append((focus, c))
            taken[focus] += 1
    lead = focus if focus in by_metric and focus not in hard_refs else None
    breadth = [m for m in order if m != lead] + ([lead] if lead else [])
    while len(chosen) < want:  # breadth: one per metric per pass, the focus metric last
        added = False
        for m in breadth:
            if len(chosen) < want and taken[m] < len(by_metric[m]):
                chosen.append((m, by_metric[m][taken[m]]))
                taken[m] += 1
                added = True
        if not added:
            break
    # Still short: queries the analysts run that no metric computes yet, the most run first. They
    # test what the context does not define, so a set is not only what it was built from.
    loose = sorted((c for c in normal if not metric_of(c) and c["id"] not in hard_ids), key=strength)
    chosen += [(None, c) for c in loose[:max(0, want - len(chosen))]]
    why = {c["id"]: info for _, c, info in hard_rows}
    easy_ids = {c["id"] for c in easy}
    kind = {c["id"]: "hard" if c["id"] in why else "easy" if c["id"] in easy_ids else
            contested.difficulty(c.get("sql") or "", slices) for _, c in chosen}

    keep = {c["id"] for _, c in chosen}
    answers = load(work / "answers.json", {}) or {}
    missing = sorted(keep - set(answers)) if answers else []
    if missing:
        # An earlier, smaller pick pruned the draft slots: drafting now would leave these unanswered.
        raise Blocked(f"{len(missing)} picked question(s) have no draft slot. Run eval-builder `build` again, then `pick`.")
    dump(work / "candidates.json", [c for c in cands if c["id"] in keep])
    dump(work / "answers.json", {k: v for k, v in answers.items() if k in keep})
    for p in (work / "prompts").glob("*.txt") if (work / "prompts").exists() else []:
        if p.stem not in keep:
            p.unlink()
    selection = [{"id": c["id"], "metric": names.get(m, m) or "", "focus": bool(m) and m == focus,
                  "from": _from(pool.get(c["query_id"]) or {}), "class": kind[c["id"]],
                  **({"contests": {"metric": names.get(m, m), "kind": why[c["id"]]["kind"], "why": why[c["id"]]["why"]}}
                     if c["id"] in why else {})}
                 for m, c in chosen]
    for s in selection:   # the draft names the deciding condition, in the analysts' words
        if s.get("contests") and (work / "prompts" / f"{s['id']}.txt").is_file():
            prompt = work / "prompts" / f"{s['id']}.txt"
            prompt.write_text(prompt.read_text(encoding="utf-8").rstrip() + "\n\n" + hard_note(why[s["id"]], s["metric"]) + "\n", encoding="utf-8")
    dump(work / "selection.json", selection)
    dump(work / "pick.json", {"limit": a.limit})
    return {"status": "ok", "picked": len(selection), "limit": a.limit, "of": len(cands), "skipped": skipped,
            "hard": sum(1 for s in selection if s.get("contests")),
            "classes": {k: sum(1 for s in selection[:a.limit] if s["class"] == k) for k in ("easy", "rule", "hard")},
            "metrics_covered": len({s["metric"] for s in selection if s["metric"]}),
            "no_metric": sum(1 for s in selection if not s["metric"]), "selection": selection,
            "next": f"Start the drafting helper (step 4), in ONE message. Then, in the same turn, run SCOPE wait --gen "
                    f"{ev} --wait {WAIT_S}, and again, at once, while it returns `waiting`. " + NO_WORDS,
            "relay": FINISH_NOTICE}


# On Desktop every helper runs in the background, whatever the call asks ("Async agent launched" for all 115 Agent calls
# of 5 sessions), and the drafting helper's finish woke the model for a line ("The test questions are being written; I'll
# continue once they're done.": Desktop session, PR 270 at b2624d3c, 2026-12-03). A command waits for it instead.
WAIT_S = 240
WAIT_MAX_S = 540   # under a host's ten-minute tool limit, so no session improvises a `sleep`
WAIT_POLL_S = 2
NO_WORDS = "A helper's finish notice is no reason to write anything: write nothing, run SCOPE wait again."
# Said last, as its own relay line: inside `next` it did not hold on Desktop ("Drafting helper is done (nothing to act on).
# Continuing: load the set.": PR 270 at 2c94a2a9, 2026-12-04).
FINISH_NOTICE = "A helper's finish notice is not a turn: run SCOPE wait again and write nothing."


def _drafted(entry) -> bool:
    """A draft slot the helper filled: a question, or its finding that none can be asked."""
    return isinstance(entry, dict) and (bool(str(entry.get("question_natural") or "").strip())
                                        or entry.get("answerable") is False)


def cmd_wait(a) -> dict:
    """Wait for the drafting helper: poll work/answers.json until every picked question is drafted, at most `wait` seconds."""
    import time
    work = pathlib.Path(a.gen) / "work"
    if not (work / "selection.json").is_file():
        raise Blocked("Run `pick` before `wait`.")
    ids = [s["id"] for s in load(work / "selection.json", []) or []]
    deadline = time.monotonic() + min(max(0, int(a.wait or 0)), WAIT_MAX_S)
    while True:
        try:
            answers = load(work / "answers.json", {}) or {}
        except json.JSONDecodeError:  # the helper is writing it
            answers = {}
        drafted = sum(1 for i in ids if _drafted(answers.get(i)))
        if drafted == len(ids) or time.monotonic() >= deadline:
            break
        time.sleep(WAIT_POLL_S)
    if drafted < len(ids):
        return {"status": "waiting", "drafted": drafted, "of": len(ids),
                "next": f"Run SCOPE wait --gen {a.gen} --wait {WAIT_S} again now, in this turn. " + NO_WORDS,
                "relay": FINISH_NOTICE}
    return {"status": "done", "drafted": drafted, "of": len(ids),
            "next": f"Every question is drafted: {evalgen(a.gen)} review --name <slug>, then SCOPE emit (step 5)."}


PYTHON = locked_runtime.python_launcher()

# Every result names SCOPE whole, as the toolkit's results name `toolkit`: a Desktop session kept a skill's command in a
# shell variable and zsh ran "$E" as one program name (PR 270 at 2c94a2a9, 2026-12-04 19:41:57).
SCOPE = f'{PYTHON} "{pathlib.Path(__file__).resolve()}"'


def evalgen(gen: str) -> str:
    """One command with quoted paths for the current drafting folder."""
    script = pathlib.Path(__file__).resolve().parent / "evalgen.py"
    return f'{PYTHON} "{script}" --work "{pathlib.Path(gen) / "work"}"'


# The demo's 8 (the owner, 2026-12-04): about 3 a reader of the column names alone answers (easy), 3 that need a metric's
# rule (rule) and 2 that even the metrics miss until a fix (hard), so its first test scores ~40% on column names only,
# ~70% with metrics and ~80% after one round of fixes. Before, every question needed a rule: 0% on column names only in
# every run (Codex final rounds 5-13 and a Desktop session, PR 270, 2026-12-04).
MIX = {"easy": 3, "rule": 3, "hard": 2}


def _mix(a, gen: pathlib.Path, scope: dict):
    """How many easy, rule and hard questions to pick, or None for the metric-first pick. `--mix easy,rule,hard` sets
    it; a demo's run (one a toolkit job holds) takes MIX, scaled to the limit."""
    if a.mix:
        e, r, h = (int(x) for x in a.mix.split(","))
        return {"easy": e, "rule": r, "hard": h}
    if not _caller_job(gen.parents[3], scope.get("run")):
        return None
    total = sum(MIX.values())
    easy, hard = round(a.limit * MIX["easy"] / total), round(a.limit * MIX["hard"] / total)
    return {"easy": easy, "rule": max(0, a.limit - easy - hard), "hard": hard}


def _easy(cands: list, pool: dict, hard_ids: set, slices, quota: int) -> list:
    """Up to `quota` questions a reader of the column names alone likely answers right (contested.difficulty), one per
    table: a split or a filtered total before a table's bare row count, then the most run."""
    found, tables = [], set()
    ranked = sorted((c for c in cands if c["id"] not in hard_ids
                     and (pool.get(c.get("query_id")) or {}).get("source") != "split"
                     and contested.difficulty(c.get("sql") or "", slices) == "easy"),
                    key=lambda c: (contested.bare_count(c.get("sql") or ""),
                                   -((pool.get(c.get("query_id")) or {}).get("runs") or 0), c["id"]))
    for c in ranked:
        words = [t for t, _ in contested.tokens(c.get("sql") or "")]
        table = words[words.index("from") + 1] if "from" in words[:-1] else c["id"]   # the table it counts or sums
        if len(found) < quota and table not in tables:
            found.append(c)
            tables.add(table)
    return found


def _from(p: dict) -> str:
    """Where a question came from, as the person reads it."""
    if p.get("source") == "tile":
        return "dashboard tile"
    n = p.get("runs") or 1
    used = f"past query, used {n} time{'' if n == 1 else 's'}"
    return f"{used}, split by {', '.join((p.get('contests') or {}).get('asked') or [])}" if p.get("source") == "split" else used


def _hard(cands: list, scope: dict, focus, relevance: dict, quota: int, per_metric: int = 2) -> list:
    """(metric, candidate, why) for up to `quota` hard questions, at most `per_metric` per metric: contested past queries
    first, the most run, then splits (the owner, 2026-12-03: one per metric left each sample with one)."""
    pool, profiles, slices = scope.get("pool") or {}, scope.get("profiles") or {}, scope.get("slices") or []
    found: dict = {}
    for c in cands:
        p = pool.get(c.get("query_id")) or {}
        if p.get("source") == "unkept" and profiles:
            info = contested.classify(c.get("original_sql") or c.get("sql") or "", profiles, slices)
        elif p.get("source") == "split":
            info = p.get("contests")
        else:
            continue
        if info:
            found.setdefault(info["kind"], {}).setdefault(info["metric"], []).append((-(p.get("runs") or 0), c["id"], c, info))
    rank = lambda m: (m != focus, -relevance.get(m, 0), m)  # noqa: E731
    out, used = [], {}
    for kind in ("contested", "breakdown"):
        for _ in range(per_metric):   # round by round, so the metrics share the quota before one takes a second
            for m in sorted(found.get(kind, {}), key=rank):
                left = sorted(found[kind][m], key=lambda x: x[:2])
                if len(out) < quota and used.get(m, 0) < per_metric and left:
                    _, _, c, info = left[0]
                    found[kind][m].remove(left[0])
                    out.append((m, c, info))
                    used[m] = used.get(m, 0) + 1
    return out


def hard_note(info: dict, metric: str) -> str:
    """What the draft of a hard question must say: the condition that decides it, in the analysts' own words."""
    if info.get("kind") == "breakdown":
        return (f"This SQL splits {metric} by {', '.join(info.get('asked') or [])}. Ask for {metric} for each "
                f"{', '.join(info.get('asked') or [])}, naming that split in the words the team's analysts use for it.")
    asked = " and ".join(info.get("asked") or []) or "no such condition"
    defined = " and ".join(info.get("defined") or []) or "no such condition"
    return (f"This SQL decides {metric} on its own condition: {asked} (the agent's metric has {defined}). Name the "
            "SQL's condition in the question, in the words the team's analysts would use for it (the status, place, "
            "type or threshold it keeps or leaves out), never in column names or code, so that a reader can count "
            "only one way.")


def cmd_emit(a) -> dict:
    """The picked, drafted questions as a set file beside the project's other sets."""
    gen = pathlib.Path(a.gen)
    spec = load(gen / "work" / "spec.json")
    selection = {s["id"]: s for s in load(gen / "work" / "selection.json", []) or []}
    if not spec:
        raise Blocked("No drafted set: run eval-builder `review` first.")
    rows = [{"id": r["id"], "question": r.get("question"), "sql": r.get("golden_sql"),
             "tests": (selection.get(r["id"]) or {}).get("metric") or "",
             "from": (selection.get(r["id"]) or {}).get("from") or "", "generated": True,
             **({"class": selection[r["id"]]["class"]} if (selection.get(r["id"]) or {}).get("class") else {}),
             **({"contests": selection[r["id"]]["contests"]} if (selection.get(r["id"]) or {}).get("contests") else {})}
            for r in spec.get("records") or []
            if r.get("review_status") != "rejected" and r.get("question") and r.get("golden_sql")]
    if not rows:
        raise Blocked("No question could be kept with SQL that answers it.")
    # In the order they were picked, and no more than asked for: the spares fill in for a draft
    # that found a question unanswerable.
    order = {i: n for n, i in enumerate(selection)}
    rows.sort(key=lambda r: order.get(r["id"], len(order)))
    limit = (load(gen / "work" / "pick.json", {}) or {}).get("limit")
    spare = len(rows) - limit if limit and len(rows) > limit else 0
    rows = rows[:limit] if limit else rows
    name = re.sub(r"[^a-z0-9]+", "-", a.name.lower()).strip("-") or "eval-set"
    out = gen.parents[1] / "sets" / f"{name}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    # The questions in the set, in its order: the chip and the side page list these, not the unused spares
    # (a Codex run, 2026-11-26, said "12 test questions written" for a set of 8).
    dump(gen / "work" / "emitted.json", [r["id"] for r in rows])
    scope = load(gen / "scope.json", {}) or {}
    scope["emitted"] = {**question_counts(name, [r["from"] for r in rows]), "set_key": set_key(out, rows)}
    dump(gen / "scope.json", scope)
    try:  # A usage event: how many questions, never the questions.
        import usage_events
        usage_events.evals_generated(len(rows))
    except Exception:  # noqa: BLE001
        pass
    res = {"status": "ok", "set": str(out), "questions": len(rows), "spares_unused": spare,
           "metrics": sorted({r["tests"] for r in rows if r["tests"]})}
    job = _caller_job(gen.parents[3], scope.get("run"))
    if job:
        card = _set_card(job) or "set"
        # A caller's card asks the set's question (the demo's demo.check.run_set): asked here too, the person saw it twice.
        # The set goes through accuracy-check first: the job's state named the card after an answer, since no check had
        # loaded it, and CHECK load was skipped (validation of PR 270 at bfa8f098, 2026-12-03). The chip's lines ride in
        # the set's card, which CHECK load and CHECK show compose.
        return {**res, "next": f"CHECK load --project <project> --file {out} (accuracy-check), then CHECK show, then the "
                               f"job's {card} card with CHECK show's result on stdin. Write no line of your "
                               "own about the questions or the question to come."}
    res.update(_questions_chip(gen, scope.get("run")))
    return {**res, "ask": test_ask(len(rows)), "relay": ASK_NOW,
            "next": f"Ask `ask` as `relay` says. On Test: SCOPE confirm --set {out}."}


def _set_card(job: dict):
    """The job's card that asks to test a set: its flow's question whose option records the yes (`check.yes`)."""
    flow = load(pathlib.Path(str(job.get("flow") or "")), {}) if job.get("flow") else {}
    return next((qid for qid, q in ((flow or {}).get("questions") or {}).items() if isinstance(q, dict) and any(
        isinstance(o, dict) and o.get("effect") == "check.yes" for o in q.get("options") or [])), None)


def _caller_job(project: pathlib.Path, run):
    """The toolkit job in this working folder that holds this run (a demo's), whose card asks the set's question, or
    None."""
    folder = project / ".atlan-analytics"
    for p in sorted(folder.glob("*-job.json")) if folder.is_dir() and run else []:
        try:
            job = load(p, {}) or {}
        except json.JSONDecodeError:
            continue
        if isinstance(job, dict) and "flow" in job and job.get("run_dir") and \
                pathlib.Path(job["run_dir"]).resolve() == pathlib.Path(run).resolve():
            return job
    return None


# The set's own question, asked once, before anything runs: written questions ran with it never asked (Desktop session,
# PR 270 at 102baf7b, 2026-12-03). A caller's job asks it on its own card, so emit leaves it out there. No line of the
# model's own announces it ("I'll show you the set when it's ready, before anything runs.": Desktop session, PR 270 at
# 1d64d777, 2026-12-03).
ASK_NOW = ("Ask `ask` now, as the next thing the person sees, with its options unchanged. Run nothing until they pick. "
           "On Test: SCOPE confirm --set <set>, then accuracy-check runs the set as it is. On Edit: accuracy-check loads "
           "the set (CHECK load), changes it (CHECK edit, CHECK drop) and asks this same question again. On Skip for now: "
           "the set stays on this machine. Write no line of your own about the questions or the question to come: the "
           "chip says it, and the question asks it.")


def test_ask(n: int) -> dict:
    """The set's question, worded as accuracy-check's run_ask words it (skills can't import each other: a repo test,
    test_eval_scope, holds the two equal)."""
    one = n == 1
    return {"question": "Test your agent on this question?" if one else f"Test your agent on these {n} questions?",
            "options": [{"label": "Test it (Recommended)" if one else "Test them (Recommended)",
                         "description": "I test it with helper agents in this chat, with metrics and with column names only." if one else
                         f"I test all {n} with helper agents in this chat, with metrics and with column names only."},
                        {"label": "Edit the question" if one else "Edit questions",
                         "description": "Reword it before testing." if one else
                         "Reword a question or leave some out before testing."},
                        {"label": "Skip for now",
                         "description": "Keep it on this machine and test later." if one else
                         "Keep the questions on this machine and test later."}]}


def cmd_confirm(a) -> dict:
    """Record the person's yes to a written set, beside it: the check that runs it then asks nothing again."""
    src = pathlib.Path(a.set)
    rows = [json.loads(l) for l in src.read_text(encoding="utf-8").splitlines() if l.strip()] if src.is_file() else []
    if not rows:
        raise Blocked(f"No set at {src}: write it with `emit` first.")
    dump(src.with_suffix(".confirmed.json"), {"set_key": set_key(src, rows)})
    return {"status": "ok", "set": str(src), "confirmed": True,
            "next": "accuracy-check runs the set as it is: CHECK load --file <this set>."}


def _questions_chip(gen: pathlib.Path, run) -> dict:
    """Written questions are an output: their chip comes with the result, drawn whole and marked shown, and the side
    page lists them. Chips a guide only asked for went undrawn in the dry run (2026-11-25)."""
    import side_view
    if not run:  # Drafts made before inputs recorded the selected run, in <project>/.atlan-analytics/evals/gen.
        matches = [r for r in built_runs(gen.parents[3]) if r.name == gen.name]
        run = matches[0] if len(matches) == 1 else None
    return side_view.lifted(side_view.handed(side_view.show_card(run, 'questions', questions_dir=gen))) if run else {}


def cmd_ready(a) -> dict:
    """Prepare a save once. An identical retry keeps its workspace, pending calls and receipts."""
    src = pathlib.Path(a.set).absolute()
    rows = [json.loads(l) for l in src.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not rows or not all(r.get("question") and r.get("sql") for r in rows):
        raise Blocked(f"{src.name} needs a question and its SQL on every line.")
    spec = {"name": src.stem, "source_description": f"eval set {src.name}", "records": [
        {"id": str(r.get("id") or f"q{i}"), "question": r["question"], "question_spec": r.get("note") or "",
         "golden_sql": r["sql"], "review_status": "approved", "provenance": {"source": r.get("from") or "eval set"},
         "modes": []} for i, r in enumerate(rows, 1)]}
    out = src.parents[1] / "saved" / src.stem
    path = out / "work" / "spec.json"
    if src.stem in (".", "..") or any(p.is_symlink() for p in (out.parent, out, path.parent, path)):
        raise Blocked("Use an ordinary set name and save folder without links.")
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        try:
            same = load(path) == spec
        except (OSError, ValueError):
            same = False
        if not same:
            raise Blocked("This name already has a different or unreadable save. "
                          "Use a new set filename and confirm sharing again.")
    else:
        dump(path, spec)
    return {"status": "ok", "dir": str(out), "questions": len(rows), "slug": src.stem}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("inputs", help="eval-builder input and scope.json from the analytics run")
    c.add_argument("--project", required=True, help="the folder holding .atlan-analytics/")
    c.add_argument("--run", help="the run folder to use, when the project holds several")
    c.add_argument("--use-case", help="which agent, answering what, when the run recorded none")
    c.set_defaults(func=cmd_inputs)
    c = s.add_parser("pick", help="the set: the focus metric first, then breadth")
    c.add_argument("--gen", required=True)
    c.add_argument("--limit", type=int, default=20)
    c.add_argument("--spare", type=int, default=4, help="extra questions drafted in case a draft drops some")
    c.add_argument("--focus-count", type=int, default=2)
    c.add_argument("--hard", type=int, default=5, help="at most this many hard questions")
    c.add_argument("--hard-per-metric", type=int, default=2, help="at most this many hard questions on one metric")
    c.add_argument("--mix", help="easy,rule,hard counts (a demo's run takes 3,3,2 of 8 by default)")
    c.set_defaults(func=cmd_pick)
    c = s.add_parser("wait", help="wait for the drafting helper: until answers.json is filled, at most --wait seconds")
    c.add_argument("--gen", required=True)
    c.add_argument("--wait", type=int, default=WAIT_S)
    c.set_defaults(func=cmd_wait)
    c = s.add_parser("emit", help="write the drafted set to .atlan-analytics/evals/sets/<name>.jsonl")
    c.add_argument("--gen", required=True)
    c.add_argument("--name", required=True)
    c.set_defaults(func=cmd_emit)
    c = s.add_parser("confirm", help="record the person's yes to a written set, so its check asks nothing again")
    c.add_argument("--set", required=True)
    c.set_defaults(func=cmd_confirm)
    c = s.add_parser("ready", help="a set file as the approved spec a save publishes from")
    c.add_argument("--set", required=True)
    c.set_defaults(func=cmd_ready)
    a = p.parse_args(argv)
    try:
        result = a.func(a)
        if isinstance(result, dict):   # its command whole; a relay stays the result's last line
            result = {**result, "scope": SCOPE}
            if "relay" in result:
                result["relay"] = result.pop("relay")
        print(json.dumps(result, indent=1))
        return 0
    except Blocked as e:
        print(json.dumps({"status": "BLOCKED", "reason": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
