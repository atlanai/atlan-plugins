#!/usr/bin/env python3
"""Atlan Trident context contracts, reconciliation and privacy-preserving history intake.

This module does not generate metrics or query shapes. The maintained metrics engine is
the sole authoring pipeline. These shared checks validate its exported definitions,
reconcile existing workspace contracts and retain publication safety checks.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import pathlib
import re
import sys

# The identifying-literal rules live in analytics_eval, beside the query-log filter that uses them
# first: a statement that filter keeps is judged the same way here.
# No __pycache__ is written into the installed plugin's folder.
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from analytics_eval import PII as _SHARED_PII, set_reviewed_values  # noqa: E402
import registry_contract  # noqa: E402

VERSION = "0.1.0"
METRIC_SPEC = "1.0-draft.4"
QUERY_SPEC = "1.0-draft.1"


class Blocked(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def read_jsonl(path) -> list:
    p = pathlib.Path(path)
    if not p.exists():
        return []
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()]


def load_json(path, default=None):
    p = pathlib.Path(path) if path else None
    return json.loads(p.read_text()) if p and p.exists() else default


def dump_json(path, obj) -> None:
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(p)


# ====================================================================== query log intake
# A query-history pull can be 5,000 rows of SQL. These turn whatever holds it (a tool result the
# host saved to a file, CLI output, an export) into querylog.jsonl without the rows passing back
# through the conversation. Only the statement, its run count and a distinct-user count are kept:
# user names are counted while reading and never written.
_SQL_COLS = ("sql", "query_text", "statement_text", "query", "text")
_EXEC_COLS = ("exec", "execs", "executions", "count", "run_count", "runs")
_USERS_COLS = ("users", "user_count", "distinct_users")
_USER_COLS = ("user_name", "executed_by", "executed_by_user_id", "executed_as", "user_id", "user")
_STATUS_COLS = ("execution_status", "status", "state")
_TYPE_COLS = ("query_type", "statement_type")
_OK_STATUS = {"success", "succeeded", "finished"}


def _records(value) -> list:
    """Rows as dicts from any shape a warehouse tool, CLI or export returns them in."""
    if isinstance(value, str):
        try:
            return _records(json.loads(value))
        except ValueError:
            return []
    if isinstance(value, list):
        if not all(isinstance(r, dict) for r in value):
            return []
        if value and all("type" in r and "text" in r for r in value):  # MCP content blocks
            return [x for r in value for x in _records(r["text"])]
        return value
    if not isinstance(value, dict):
        return []
    # A JSONL line is itself a row, not a result envelope. Prefer explicit SQL
    # fields so an MCP {type: text, text: ...} block remains an envelope.
    low = {str(k).lower(): v for k, v in value.items()}
    if any(isinstance(low.get(k), str) for k in _SQL_COLS[:-1]):
        return [value]
    result = value.get("result") if isinstance(value.get("result"), dict) else {}
    cols = value.get("columns") or ((value.get("manifest") or {}).get("schema") or {}).get("columns")
    rows = value.get("rows") if isinstance(value.get("rows"), list) else (value.get("data_array") or result.get("data_array"))
    # Snowflake's SQL API, as its MCP connector returns it: column names under
    # resultSetMetaData.rowType and rows as arrays under data, inside result_set or at the top.
    sf = value.get("result_set") if isinstance(value.get("result_set"), dict) else value
    row_type = (sf.get("resultSetMetaData") or {}).get("rowType") if isinstance(sf.get("resultSetMetaData"), dict) else None
    if isinstance(row_type, list) and isinstance(sf.get("data"), list):
        cols, rows = row_type, sf["data"]
    if isinstance(cols, list) and isinstance(rows, list) and all(isinstance(r, list) for r in rows):
        names = [c.get("name") if isinstance(c, dict) else c for c in cols]
        return [dict(zip(names, r)) for r in rows]
    for key in ("structuredContent", "content", "data", "result", "results", "items", "rows"):
        if key in value:
            got = _records(value[key])
            if got:
                return got
    return []


def _pick(row: dict, names: tuple):
    low = {str(k).lower(): v for k, v in row.items()}
    return next((low[n] for n in names if n in low and low[n] not in (None, "")), None)


def read_querylog_source(path: pathlib.Path) -> list:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".csv":
        import csv
        import io
        return list(csv.DictReader(io.StringIO(text)))
    try:
        return _records(json.loads(text))
    except ValueError:
        return [r for ln in text.splitlines() if ln.strip() for r in _records(ln)]


def cmd_querylog(a) -> dict:
    """Group a history pull into {sql, exec, users} lines; counts only, never the statements."""
    groups: dict = {}
    dst = pathlib.Path(a.dst)
    if a.append:
        for r in read_jsonl(dst):
            groups[r["sql"]] = {"exec": int(r.get("exec") or 0), "users": int(r.get("users") or 0), "seen": set()}
    read = skipped = 0
    # STATEMENTS LEFT OUT FOR SIZE ARE COUNTED, NEVER SILENTLY DROPPED. Generated SQL (a BI
    # tool's compiled query, a dbt model) can run to megabytes; a size bound keeps the pull
    # readable, and the coverage file says how much of the history it left out.
    limit_chars = int(getattr(a, "max_statement_chars", 0) or 0)
    cov_path = dst.with_name(dst.name + ".coverage.json")
    coverage = (json.loads(cov_path.read_text()) if a.append and cov_path.exists() else
                {"max_statement_chars": limit_chars, "over_size_statements": 0,
                 "over_size_runs": 0})
    over_size: set = set()
    for src in a.src:
        rows = read_querylog_source(pathlib.Path(src))
        if not rows:
            raise Blocked(f"No rows found in {src}.", "Pass the saved tool result, CLI output or export that holds "
                          "the history pull, or check it is not an error message.")
        for row in rows:
            read += 1
            sql = _pick(row, _SQL_COLS)
            status = str(_pick(row, _STATUS_COLS) or "success").lower()
            kind = str(_pick(row, _TYPE_COLS) or "select").lower()
            if not isinstance(sql, str) or status not in _OK_STATUS or kind != "select":
                skipped += 1
                continue
            if limit_chars and len(sql) > limit_chars:
                if sql not in over_size:
                    over_size.add(sql)
                    coverage["over_size_statements"] += 1
                coverage["over_size_runs"] += int(_pick(row, _EXEC_COLS) or 1)
                continue
            g = groups.setdefault(sql, {"exec": 0, "users": 0, "seen": set()})
            g["exec"] += int(_pick(row, _EXEC_COLS) or 1)
            given = _pick(row, _USERS_COLS)
            who = _pick(row, _USER_COLS)
            if given is not None:
                g["users"] = max(g["users"], int(given))
            elif who is not None:
                g["seen"].add(hashlib.sha256(str(who).encode()).hexdigest())
                g["users"] = max(g["users"], len(g["seen"]))
    ranked = sorted(groups.items(), key=lambda kv: -kv[1]["exec"])[: a.limit]
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("w") as f:
        for sql, g in ranked:
            f.write(json.dumps({"sql": sql, "exec": g["exec"], "users": g["users"]}) + "\n")
    left_out = getattr(a, "left_out_at_source", None)
    if left_out:
        # Statements a bounded pull never fetched (a `length()` bound in its WHERE) are
        # coverage too: record them once, beside those this intake left out itself.
        coverage["over_size_statements"] += int(left_out[0])
        coverage["over_size_runs"] += int(left_out[1])
    coverage["max_statement_chars"] = limit_chars or coverage.get("max_statement_chars")
    cov_path.write_text(json.dumps(coverage, indent=1))
    return {"status": "ok", "rows_read": read, "skipped": skipped, "statements": len(ranked),
            "dropped_over_limit": max(0, len(groups) - len(ranked)),
            "over_size": {k: coverage[k] for k in ("over_size_statements", "over_size_runs")},
            "coverage": str(cov_path), "out": str(dst)}


# ====================================================================== SQL scanning
# Comments are removed by a scanner that knows where strings end, never by a line regex: a `--`
# inside a string is text, and flattening a statement that still holds a `--` comments out the
# rest of it.
_STR_QUOTES = {"'": "'", '"': '"', "`": "`"}


def scan(sql: str):
    """Yield (kind, text): kind is code, str ('...'), ident ("..." or `...`), dollar ($$...$$) or comment."""
    i, n, start = 0, len(sql), 0
    while i < n:
        c = sql[i]
        two = sql[i:i + 2]
        if two == "--":
            if start < i:
                yield "code", sql[start:i]
            j = sql.find("\n", i)
            j = n if j < 0 else j
            yield "comment", sql[i:j]
            i = start = j
            continue
        if two == "/*":
            if start < i:
                yield "code", sql[start:i]
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            yield "comment", sql[i:j]
            i = start = j
            continue
        if two == "$$":
            if start < i:
                yield "code", sql[start:i]
            j = sql.find("$$", i + 2)
            j = n if j < 0 else j + 2
            yield "dollar", sql[i:j]
            i = start = j
            continue
        if c in _STR_QUOTES:
            if start < i:
                yield "code", sql[start:i]
            q, j = c, i + 1
            while j < n:
                if sql[j] == "\\" and q == "'":
                    j += 2
                    continue
                if sql[j] == q:
                    if j + 1 < n and sql[j + 1] == q:
                        j += 2
                        continue
                    break
                j += 1
            j = min(j + 1, n)
            yield ("str" if q == "'" else "ident"), sql[i:j]
            i = start = j
            continue
        i += 1
    if start < n:
        yield "code", sql[start:n]


def strip_comments(sql: str) -> str:
    out = []
    for kind, text in scan(sql or ""):
        if kind == "comment":
            out.append("\n" if text.startswith("--") else " ")
        else:
            out.append(text)
    return "".join(out).strip().rstrip(";").strip()


def _blank(kind: str, text: str) -> str:
    if kind == "comment":
        return re.sub(r"[^\n]", " ", text)
    if kind in ("str", "dollar"):
        return text[0] + "x" * max(len(text) - 2, 0) + text[-1] if len(text) > 1 else text
    return text


def _code_only(sql: str) -> str:
    """Comments and string contents blanked at the same offsets, so keyword searches never match
    inside a literal and a match's position is its position in the original text."""
    return "".join(_blank(k, t) for k, t in scan(sql or ""))


def _balanced(text: str, open_at: int) -> int:
    """Index just past the parenthesis that closes the one at `open_at`."""
    depth = 0
    for k in range(open_at, len(text)):
        if text[k] == "(":
            depth += 1
        elif text[k] == ")":
            depth -= 1
            if depth == 0:
                return k + 1
    return len(text)


# ====================================================================== Trident contracts
METRIC_FIELDS = set(registry_contract.schema('metric')['properties'])
RETIRED = {"status", "approved_by", "approved_at", "owner", "domain"}
AGG_TYPES = {"sum", "count", "count_distinct", "min", "max", "ratio", "custom"}
DATATYPES = {"integer", "decimal", "string", "boolean", "date", "timestamp"}
STRUCT_FIELDS = {
    "aggregation": ({"type"}, {"reaggregation", "null_handling", "zero_denominator"}),
    "output": ({"alias", "datatype"}, {"unit"}),
    "source": ({"entity", "alias"}, {"table", "sql", "timeframe_column", "parameters"}),
    "parameters": ({"name", "datatype", "default"}, set()),
    "joins": ({"name", "to", "sql", "cardinality", "origin"}, set()),
    "dimensions": ({"name", "kind", "sql", "datatype"}, {"filter_form", "values", "values_truncated", "value_map",
                                                         "required_join", "description"}),
    "examples": ({"source", "sql"}, {"question", "group_by", "filters", "parameters", "result"}),
    "result": ({"columns", "row_count", "hash", "executed_at", "rows"}, set()),
}
BODY_FIELDS = {"name", "display_name", "description", "search_text", "source_id", "source_type", "source_version",
               "definition", "owner_id"}
# A fixed date is a reporting period that should move, so it is refused. DAX's zero date,
# 30 December 1899, is not one: it is how a compiled DAX measure compares a blank date, a
# constant that carries the measure's meaning and never names a period.
_DATE = re.compile(r"'(?!1899-12-30')\d{4}-\d{2}-\d{2}")
_PARAM = re.compile(r"\{\{\s*(\w+)\s*\}\}")
_EMAIL = _SHARED_PII["email"]
_SQL_IN_PROSE = re.compile(r"\bselect\b[\s\S]+\bfrom\b|\b(?:count|sum)\s*\(", re.I)
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")


def _struct(path: str, obj, kind: str, errs: list) -> None:
    need, may = STRUCT_FIELDS[kind]
    if not isinstance(obj, dict):
        errs.append(f"{path} must be an object")
        return
    for k in need:
        if obj.get(k) in (None, "") and not (kind == "parameters" and k == "default" and k in obj):
            errs.append(f"{path}.{k} is required")
    for k in obj:
        if k not in need | may:
            errs.append(f"{path}.{k} is not a field Atlan Trident declares")


def outer_function(formula: str):
    """The aggregate that wraps the whole formula, with DISTINCT folded in, or None."""
    f = formula.strip()
    m = re.match(r"(\w+)\s*\(", f)
    if not m or _balanced(f, m.end() - 1) != len(f):
        return None
    fn = m.group(1).lower()
    if fn == "count" and re.match(r"count\s*\(\s*distinct\b", f, re.I):
        return "count_distinct"
    return fn


def _top_level_divide(formula: str) -> bool:
    depth = 0
    for kind, text in scan(formula):
        if kind != "code":
            continue
        for ch in text:
            depth += 1 if ch == "(" else -1 if ch == ")" else 0
            if ch == "/" and depth == 0:
                return True
    return False


def _sql_fields(d: dict) -> list:
    src = d.get("source") or {}
    out = [("formula", d.get("formula") or ""), ("source.sql", src.get("sql") or "")]
    out += [(f"filters[{i}]", f) for i, f in enumerate(d.get("filters") or [])]
    out += [(f"mandatory_filters[{i}]", f) for i, f in enumerate(d.get("mandatory_filters") or [])]
    return out


# A literal compared with a person's, customer's or record's ID, whatever its length; a UUID; a
# prefixed ID such as 'cus_8Hk2Lm9'. A heuristic, as the query-log filter is: the person still
# reviews the preview before anything is saved.


def _pii(text: str, names: bool = True):
    if _EMAIL.search(text or ""):
        return "an email address"
    return None


def _pii_value(column: str, value) -> str | None:
    """A sample value under a named column: a dimension's values, an example's result cell."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value)
    if _EMAIL.search(text):
        return "an email address"
    return None


def _pii_prose(text: str) -> str | None:
    if _EMAIL.search(text or ""):
        return "an email address"
    return None


def _privacy_fields(body: dict) -> list:
    """Every field of a metric card that is published, as (where, how, text): `sql` is checked as
    SQL, `value` as a sample under its column, `prose` for addresses and identifiers. The fields
    _sql_fields covers are checked there already."""
    d = body.get("definition") or {}
    out: list = []
    for k in ("display_name", "description", "search_text"):
        out.append((k, "prose", body.get(k) or ""))
    src = d.get("source") if isinstance(d.get("source"), dict) else {}
    for i, p in enumerate(src.get("parameters") or []):
        if isinstance(p, dict) and isinstance(p.get("default"), str):
            out.append((f"source.parameters[{i}].default", "sql", f"'{p['default']}'"))
    for i, j in enumerate(d.get("joins") or []):
        if isinstance(j, dict):
            out.append((f"joins[{i}].sql", "sql", j.get("sql") or ""))
    for i, dim in enumerate(d.get("dimensions") or []):
        if not isinstance(dim, dict):
            continue
        col = str(dim.get("name") or "")
        out.append((f"dimensions[{i}].sql", "sql", dim.get("sql") or ""))
        out.append((f"dimensions[{i}].description", "prose", dim.get("description") or ""))
        for v in dim.get("values") or []:
            out.append((f"dimensions[{i}].values", "value", (col, v)))
        vm = dim.get("value_map") if isinstance(dim.get("value_map"), dict) else {}
        for k, v in vm.items():
            out.append((f"dimensions[{i}].value_map", "value", (col, k)))
            out.append((f"dimensions[{i}].value_map", "value", (col, v)))
    for i, ex in enumerate(d.get("examples") or []):
        if not isinstance(ex, dict):
            continue
        out.append((f"examples[{i}].sql", "sql", ex.get("sql") or ""))
        out.append((f"examples[{i}].question", "prose", ex.get("question") or ""))
        for f in ex.get("filters") or []:
            out.append((f"examples[{i}].filters", "sql", f if isinstance(f, str) else json.dumps(f)))
        params = ex.get("parameters") if isinstance(ex.get("parameters"), dict) else {}
        for k, v in params.items():
            out.append((f"examples[{i}].parameters.{k}", "value", (k, v)))
        res = ex.get("result") if isinstance(ex.get("result"), dict) else {}
        cols = [c.get("name") if isinstance(c, dict) else c for c in res.get("columns") or []]
        for row in res.get("rows") or []:
            for c, v in zip(cols, row if isinstance(row, list) else []):
                out.append((f"examples[{i}].result", "value", (str(c or ""), v)))
    return out


def _named_by_source(body: dict) -> bool:
    """The metric carries the name its source model declares for it (a metric view's measure,
    a semantic model's measure): the engine names such a card as declared, so its author
    cannot reword it. Read from the card the engine exported with the definition."""
    d = body.get("definition") if isinstance(body.get("definition"), dict) else {}
    ext = d.get("extensions") if isinstance(d.get("extensions"), dict) else {}
    agent = ext.get("metrics_agent") if isinstance(ext.get("metrics_agent"), dict) else {}
    card = agent.get("card") if isinstance(agent.get("card"), dict) else {}

    def words(text) -> str:
        return " ".join(str(text or "").replace("_", " ").split()).lower()
    mine = {words(body.get("display_name")), words(body.get("name"))} - {""}
    return any(isinstance(b, dict) and words(b.get("measure")) in mine
               for b in card.get("bi_definitions") or [])


def _from_report(body: dict) -> bool:
    """A saved query the engine compiled from a report or model, not mined from query history."""
    d = body.get("definition") if isinstance(body.get("definition"), dict) else {}
    ext = d.get("extensions") if isinstance(d.get("extensions"), dict) else {}
    agent = ext.get("metrics_agent") if isinstance(ext.get("metrics_agent"), dict) else {}
    evidence = agent.get("evidence") if isinstance(agent.get("evidence"), dict) else {}
    if (evidence.get("provenance") or {}).get("lane") == "bi":
        return True
    # A metric names the statements it came from; those the engine compiled from a report are `bi-`.
    derived = agent.get("derived_from")
    return bool(derived) and isinstance(derived, list) and all(str(v).startswith("bi-") for v in derived)


def _privacy_errors(body: dict) -> list:
    errs, seen = [], set()
    # A report's own SQL ships as its author wrote it, names included: the owner decided a name a
    # report hardcodes (an exclusion list, say) is part of its rule. Query history keeps the name
    # check, and emails and identifiers are refused wherever they come from.
    names = not _from_report(body)
    for where, how, text in _privacy_fields(body):
        why = _pii(text, names) if how == "sql" else _pii_value(*text) if how == "value" else _pii_prose(text)
        if why and (where, why) not in seen:
            seen.add((where, why))
            errs.append(f"{where} holds {why}")
    return errs


# Statements that change data or grants. Read-only checks look for them anywhere in the code, not
# only at the start: `WITH d AS (DELETE ... RETURNING *) SELECT ...` begins with WITH.
# SELECT ... INTO makes a table in PostgreSQL and SQL Server.
_WRITES = re.compile(r"\b(insert|update|delete|merge|upsert|truncate|drop|create|alter|grant|revoke|copy|call|into)\b",
                     re.I)


def _writes(sql: str):
    """The first data- or grant-changing keyword in the SQL's code, outside strings, quoted names
    and comments, or None."""
    for kind, text in scan(sql or ""):
        if kind == "code":
            m = _WRITES.search(text)
            if m:
                return m.group(1).upper()
    return None


def check_metric(body: dict) -> tuple:
    errs, warns = [], []
    if not isinstance(body, dict):
        return ['artifact must be an object'], warns
    for field in ('name', 'display_name', 'description'):
        if field in body and body[field] is not None and not isinstance(body[field], str):
            errs.append(field + ' must be a string')
    errs.extend(registry_contract.definition_errors('metric', body.get('definition')))
    if errs:
        return errs, warns
    for k in body:
        if k not in BODY_FIELDS:
            errs.append(f"{k} is not an artifact field")
    for k in ("name", "display_name", "description", "definition"):
        if not body.get(k):
            errs.append(f"{k} is required")
    d = body.get("definition") or {}
    if not isinstance(d, dict):
        return ["definition must be an object"], warns
    for k in d:
        if k in RETIRED:
            errs.append(f"definition.{k} is retired and refused by Atlan Trident")
        elif k not in METRIC_FIELDS:
            errs.append(f"definition.{k} is not a field Atlan Trident declares")
    if d.get("spec_version") != METRIC_SPEC:
        errs.append(f"definition.spec_version must be {METRIC_SPEC}")
    if not isinstance(d.get("version"), int) or d.get("version", 0) <= 0:
        errs.append("definition.version must be an integer above 0")
    for k in ("dialect", "formula"):
        if not d.get(k):
            errs.append(f"definition.{k} is required")
    for k in ("aggregation", "output", "source"):
        if k in d:
            _struct(f"definition.{k}", d[k], k, errs)
        else:
            errs.append(f"definition.{k} is required")
    src = d.get("source") or {}
    if isinstance(src, dict):
        if bool(src.get("table")) == bool(src.get("sql")):
            errs.append("definition.source takes exactly one of table and sql")
        if re.match(r"\s*(select|with)\b", src.get("sql") or "", re.I):
            errs.append("definition.source.sql is the FROM clause, never a SELECT")
        for i, p in enumerate(src.get("parameters") or []):
            _struct(f"definition.source.parameters[{i}]", p, "parameters", errs)
    names = {}
    for kind in ("joins", "dimensions", "examples"):
        seen = set()
        for i, item in enumerate(d.get(kind) or []):
            _struct(f"definition.{kind}[{i}]", item, kind, errs)
            if kind != "examples" and isinstance(item, dict):
                n = item.get("name")
                if n in seen:
                    errs.append(f"definition.{kind}: {n!r} appears twice")
                seen.add(n)
            if kind == "examples" and isinstance(item, dict) and item.get("result"):
                _struct(f"definition.examples[{i}].result", item["result"], "result", errs)
                res = item["result"]
                if isinstance(res, dict) and any(len(r) != len(res.get("columns") or []) for r in res.get("rows") or []):
                    errs.append(f"definition.examples[{i}].result rows and columns differ in width")
        names[kind] = seen
    for i, dim in enumerate(d.get("dimensions") or []):
        rj = isinstance(dim, dict) and dim.get("required_join")
        if rj and rj not in names["joins"]:
            errs.append(f"definition.dimensions[{i}].required_join {rj!r} is not a declared join")
        if isinstance(dim, dict) and dim.get("datatype") not in DATATYPES | {"unknown"}:
            warns.append(f"definition.dimensions[{i}].datatype {dim.get('datatype')!r} is outside the vocabulary")
    for i, ex in enumerate(d.get("examples") or []):
        for g in (ex.get("group_by") or []) if isinstance(ex, dict) else []:
            if g not in names["dimensions"]:
                # The way on with the refusal: the dimensions it may name (walk at 75db274a, 2026-12-04: a fix named
                # 'Promoter', then 'Order Month', guessing).
                declared = ", ".join(sorted(str(x) for x in names["dimensions"] if x)) or "none"
                errs.append(f"definition.examples[{i}].group_by names {g!r}, which is not a declared dimension "
                            f"(this metric declares: {declared})")
    agg = (d.get("aggregation") or {}).get("type") if isinstance(d.get("aggregation"), dict) else None
    formula = d.get("formula") or ""
    if agg == "avg":
        errs.append("aggregation.type has no avg: a mean is custom")
    elif agg and agg not in AGG_TYPES:
        warns.append(f"aggregation.type {agg!r} is outside the vocabulary and is stored with a permanent warning")
    fn = outer_function(formula)
    if agg and formula:
        if _top_level_divide(formula):
            if agg not in ("ratio", "custom"):
                errs.append(f"aggregation.type {agg!r} disagrees with a formula that divides: use ratio")
        elif fn in ("count", "count_distinct", "sum", "min", "max") and agg in AGG_TYPES and agg != fn and agg != "custom":
            errs.append(f"aggregation.type {agg!r} disagrees with the formula's {fn.upper()}")
    if agg == "ratio" and not (d.get("aggregation") or {}).get("zero_denominator"):
        warns.append("a ratio with no aggregation.zero_denominator is stored with a permanent warning")
    if not d.get("examples"):
        warns.append("no examples: Atlan Trident stores a permanent warning")
    out = d.get("output") or {}
    if isinstance(out, dict) and out.get("datatype") and out["datatype"] not in DATATYPES:
        warns.append(f"output.datatype {out['datatype']!r} is outside the vocabulary")
    if _SQL_IN_PROSE.search(body.get("description") or ""):
        errs.append("description holds SQL: describe the number in words")
    dims = {str(x.get("name", "")).lower() for x in d.get("dimensions") or [] if isinstance(x, dict)}
    m = re.search(r"\s(?:by|per)\s+(.+)$", body.get("display_name") or body.get("name") or "", re.I)
    if m:
        if m.group(1).strip().lower() in dims and _named_by_source(body):
            # The source's own name for its measure: often the level it is computed at
            # ("Sales per Customer"), and not the author's to change.
            warns.append(f"the name reads like its own cut ({m.group(0).strip()!r}); kept, because it is the name its source declares")
        elif m.group(1).strip().lower() in dims:
            errs.append(f"the name carries its own cut ({m.group(0).strip()!r}): name the measure, keep the cut a dimension")
        else:
            warns.append(f"the name reads like a cut ({m.group(0).strip()!r}); keep it only if that is the measure")
    declared = {p.get("name") for p in src.get("parameters") or [] if isinstance(p, dict)} if isinstance(src, dict) else set()
    used = set()
    for where, text in _sql_fields(d):
        used |= set(_PARAM.findall(text))
        if _DATE.search(text):
            errs.append(f"{where} holds a fixed date: make it a parameter with that date as its default")
        why = _pii(text, not _from_report(body))
        if why:
            errs.append(f"{where} holds {why}")
        if _writes(text):
            errs.append(f"{where} holds {_writes(text)}: a metric reads, it never changes data")
    errs += _privacy_errors(body)
    for p in sorted(used - declared):
        errs.append(f"{{{{{p}}}}} is used but not declared in source.parameters")
    for p in sorted(declared - used):
        errs.append(f"parameter {p!r} is declared but nothing uses it")
    ev = ((d.get("extensions") or {}).get("atlan_analytics") or {}) if isinstance(d.get("extensions"), dict) else {}
    ma = ((d.get("extensions") or {}).get("metrics_agent") or {}) if isinstance(d.get("extensions"), dict) else {}
    if not (ev.get("shapes") or ev.get("declared") or ev.get("by_hand") or ma.get("derived_from")):
        errs.append("no evidence: extensions.atlan_analytics needs shapes, declared or by_hand")
    return errs, warns


def changed_errors(body: dict, changes: list) -> list:
    """The contract errors a metric's changes bring, as `metrics edit` applies them (a definition field, dotted, or the
    metric's description or display_name): the ones it had before are not the change's."""
    changed = copy.deepcopy(body)
    for c in changes or []:
        if not isinstance(c, dict):
            continue
        path = str(c.get("path") or "")
        keys = (path[len("definition."):] if path.startswith("definition.") else path).split(".")
        if not all(keys) or keys[0] in ("version", "spec_version"):
            return ["a change names a definition field, description or display_name, never version or spec_version"]
        node = changed if keys in (["description"], ["display_name"]) else changed.setdefault("definition", {})
        for key in keys[:-1]:
            node = node.setdefault(key, {}) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            return [f"{path} is not a field inside a definition object"]
        node[keys[-1]] = c.get("value")
    was = set(check_metric(body)[0])
    return [e for e in check_metric(changed)[0] if e not in was]


def fix_problem(fixes: list, metrics=None, queries=()):
    """Why a check's fix cannot be applied as written, as its number and the reason, or None. A fix changes a metric or
    saved query the run has, and each metric's changes pass its contract as `metrics edit` will check them; with no run
    to read (`metrics` None), only what no run can apply. Checked where the fixes are written (`ACC fixes`) and again
    before the fixes card offers them. Codex final round 5 (PR 270 at 7592ae64, 2026-12-03): a fix's example had no
    `source`, refused only at the card; and the card offered "I change Fee Take Rate", a new metric (`new_metric`) that
    no step applies, so `metrics edit` could not select it."""
    # The targets a refusal offers are metrics: a fix changes a metric's rule, and the saved queries listed beside them
    # read as metrics to pick (walk at 75db274a, 2026-12-04).
    names = [str(b.get("name") or "") for b in metrics or [] if isinstance(b, dict)]
    for n, f in enumerate(fixes or [], 1):
        if not isinstance(f, dict):
            continue
        if f.get("kind") == "new_metric":
            return n, (f"Fix {n} adds a metric, and a fix changes one the run has: nothing applies a new metric. Put the "
                       "rule on the metric that answers this kind of question, the missed question in its examples with "
                       "the SQL that answers it, as kind \"metric\"" + (f". The run has: {', '.join(names)}." if names else "."))
        if metrics is None:
            continue
        parts = [(f.get("metric"), f.get("changes"))] if f.get("kind", "metric") == "metric" else \
            [(m.get("metric"), m.get("changes")) for m in f.get("metrics") or [] if isinstance(m, dict)] \
            if f.get("kind") == "shared" else []
        for name, changes in parts:
            body = next((b for b in metrics if isinstance(b, dict) and name in (b.get("name"), b.get("display_name"))), None)
            if body is None and not any(isinstance(q, dict) and name in (q.get("name"), q.get("display_name"),
                                                                         "sql_query:" + str(q.get("name"))) for q in queries):
                return n, f"Fix {n} changes {name}, which the run does not have: name one of {', '.join(names)}."
            errors = changed_errors(body, changes) if body is not None else []
            if errors:
                return n, f"Fix {n} would fail its test on {name}: {'; '.join(errors[:3])}."
    return None


def check_query(body: dict) -> tuple:
    errs, warns = [], []
    if not isinstance(body, dict):
        return ['artifact must be an object'], warns
    for field in ('name', 'display_name', 'description'):
        if field in body and body[field] is not None and not isinstance(body[field], str):
            errs.append(field + ' must be a string')
    errs.extend(registry_contract.definition_errors('sql_query', body.get('definition')))
    if errs:
        return errs, warns
    for k in ("name", "display_name", "definition"):
        if not body.get(k):
            errs.append(f"{k} is required")
    if body.get("name") and not _SLUG.match(body["name"]):
        errs.append("name must be a lower-case slug")
    d = body.get("definition") or {}
    if not isinstance(d, dict):
        return errs + ['definition must be an object'], warns
    if d.get('extensions') is not None and not isinstance(d['extensions'], dict):
        errs.append('definition.extensions must be an object')
    if d.get("spec_version") != QUERY_SPEC:
        errs.append(f"definition.spec_version must be {QUERY_SPEC}")
    for k in ("sql", "question", "dialect"):
        if not d.get(k):
            errs.append(f"definition.{k} is required")
    sql = strip_comments(d.get("sql") or "")
    if sql and not re.match(r"(select|with)\b", sql, re.I):
        errs.append("definition.sql must be one SELECT or WITH statement")
    if ";" in _code_only(sql):
        errs.append("definition.sql holds more than one statement")
    if sql and _writes(sql):
        errs.append(f"definition.sql holds {_writes(sql)}: a saved query only reads")
    why = _pii(d.get("sql") or "", not _from_report(body))
    if why:
        errs.append(f"definition.sql holds {why}")
    for k in ("question", "description"):
        why = _pii_prose(d.get(k) or body.get(k) or "")
        if why:
            errs.append(f"{k} holds {why}")
    if d.get('review_status') == 'rejected':
        errs.append('The saved query was rejected in review; repair and review it before publication.')
    if d.get("review_status") not in (None, "unreviewed", "reviewed", "verified", "needs_review", "rejected"):
        warns.append(f"definition.review_status {d.get('review_status')!r} is unusual")
    return errs, warns


def _canon(text: str) -> str:
    """Compare tokens without merging names or changing quoted identifiers/literals."""
    parts = []
    for kind, text in scan(text or ""):
        if kind == "comment":
            continue
        if kind in ('str', 'dollar', 'ident'):
            parts.append((kind, text))
        else:
            parts.extend(('code', token.lower()) for token in re.findall(
                r'[\w$]+|<>|!=|<=|>=|::|\|\||[^\s]', text))
    if parts and parts[-1] == ('code', ';'):
        parts.pop()
    return json.dumps(parts, ensure_ascii=False)


def identity(body: dict) -> str:
    """What a metric measures: entity, FROM clause, formula and mandatory filters, literals
    included. Never its name."""
    d = body.get("definition") or {}
    src = d.get("source") or {}
    parts = [_canon(src.get("entity") or ""), _canon(src.get("sql") or src.get("table") or ""),
             _canon(d.get("formula") or ""),
             "|".join(sorted(_canon(f) for f in d.get("mandatory_filters") or []))]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


def _same(a: dict, b: dict) -> bool:
    # The same contract rules preserve unknown constraints and producer bindings.
    return query_identity(a) == query_identity(b)


def definition_hash(body):
    return hashlib.sha256(json.dumps(body.get('definition'), sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def reconciliation_hash(body):
    """Bind a local review to identity, prose and the complete definition, never just SQL."""
    value = {key: body.get(key) for key in ('name', 'display_name', 'description', 'source_id', 'definition')}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def query_identity(body: dict) -> str:
    """Exact executable contract, independent of producer scope and descriptive prose.

    Do not use the history shape normalizer: it removes literal values. SQL is kept
    byte-for-byte (apart from surrounding whitespace), including quoted identifiers.
    Unknown definition fields and extension namespaces remain part of the contract.
    Binding constraints nested in producer evidence also remain part of it.
    """
    definition = body.get('definition') or {}
    if not isinstance(definition, dict):
        return 'invalid-definition'
    contract = {k: v for k, v in definition.items() if k not in (
        'question', 'description', 'review_status', 'version', 'extensions')}
    contract['sql'] = str(contract.get('sql') or '').strip()
    extensions = definition.get('extensions') or {}
    if not isinstance(extensions, dict):
        return 'invalid-extensions'
    contract['extensions'] = {k: v for k, v in extensions.items()
                              if k not in ('metrics_agent', 'atlan_analytics')}
    constraints = []
    def bindings(value, path=()):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ('viewer_binds', 'withheld_binds', 'parameters', 'bindings',
                           'mandatory_filters', 'required_filters') and child:
                    constraints.append((path + (key,), child))
                elif isinstance(child, (dict, list)):
                    bindings(child, path + (key,))
        elif isinstance(value, list):
            for i, child in enumerate(value):
                bindings(child, path + (str(i),))
    bindings({k: extensions[k] for k in ('metrics_agent', 'atlan_analytics') if k in extensions})
    contract['producer_constraints'] = constraints
    return hashlib.sha256(json.dumps(contract, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False).encode()).hexdigest()


def parameterized_candidate(candidate, live):
    """Find exact template coverage for review, never prove equivalence or authorize reuse."""
    a, b = candidate.get('definition', {}), live.get('definition', {})
    if a.get('dialect') != b.get('dialect') or a.get('parameters') or not b.get('parameters'):
        return False
    names, pieces = [], []
    for kind, text in scan(b.get('sql') or ''):
        if kind != 'code':
            pieces.append(re.escape(text))
            continue
        start = 0
        for marker in re.finditer(r'\{\{\s*([A-Za-z_][A-Za-z_0-9]*)\s*\}\}', text):
            pieces.append(re.escape(text[start:marker.start()]))
            pieces.append(r"('(?:''|[^'])*'|[-+]?\d+(?:\.\d+)?|TRUE|FALSE|NULL)")
            names.append(marker.group(1))
            start = marker.end()
        pieces.append(re.escape(text[start:]))
    declared = {p.get('name') for p in b['parameters'] if isinstance(p, dict)}
    if not names or set(names) != declared:
        return False
    match = re.fullmatch(''.join(pieces), a.get('sql') or '')
    if not match:
        return False
    literals = {}
    for name, literal in zip(names, match.groups()):
        if name in literals and literals[name] != literal:
            return False
        literals[name] = literal
    return True


# The edges a layer may ask for, as (source kind, target kind). `metric` declares only
# depends_on and replaced_by, and the metric app writes both from the definition.
LINK_TYPES = {"depends_on": ("metric", "metric"), "source_of": ("sql_query", "metric"),
              "uses_metric": ("sql_query", "metric")}


def check_publication_holds(directory, metrics=None, queries=None, links=None):
    """Enforce engine hold evidence without adding a dependency to legacy authored contexts."""
    root = pathlib.Path(directory)
    if not (root / "metrics-source.json").exists() and not (root / "publication-holds.json").exists():
        return None
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "metrics-generation"))
    try:
        from modules.metrics.holds import enforce_context
        return enforce_context(root, metrics, queries, links)
    except (ValueError, OSError, ImportError) as exc:
        raise Blocked(str(exc), "Repair the reviewed engine outputs and export into a new context; do not edit hold records.") from None


def cmd_check(a) -> dict:
    """Check every authored body, decide create, revise or reuse against the workspace, write plan.json."""
    d = pathlib.Path(a.dir)
    # The values the person reviewed as business values for this run, in the run's state beside its context.
    state = load_json(d.parent / "run.json", {}) if (d.parent / "run.json").is_file() else {}
    set_reviewed_values(state.get("reviewed_values") if isinstance(state, dict) else None)
    metrics = load_json(d / "metrics.json", []) or []
    queries = load_json(d / "queries.json", []) or []
    links = load_json(d / "links.json", []) or []
    check_publication_holds(d, metrics, queries, links)
    existing = load_json(d / "existing.json", []) or []
    local_checks = load_json(d / "candidate-checks.json", {}) or {}
    from reconciliation import Review
    review = Review(d, load_json, dump_json, reconciliation_hash, definition_hash)
    def held_execution(kind, body):
        record = local_checks.get(kind + ':' + str(body.get('name')), {})
        revision = hashlib.sha256(json.dumps(body.get('definition'), sort_keys=True, ensure_ascii=False,
                                            allow_nan=False, separators=(',', ':')).encode()).hexdigest()
        if record.get('definition_hash') == revision and any(
                sample.get('status') == 'failed' for sample in record.get('samples', {}).values()):
            return ['A current parameter sample failed execution; correct and recheck it before publishing.']
        return []
    shapes = {s["shape_id"] for s in read_jsonl(d / "shapes.jsonl")}
    if not metrics and not queries:
        raise Blocked("Nothing to check: metrics.json and queries.json are both empty or missing.",
                      "Generate metrics with the metrics engine and export the completed run first.")
    live_m = [e for e in existing if e.get("kind", "metric") == "metric"]
    live_q = [e for e in existing if e.get("kind") == "sql_query"]
    by_sid = {}
    for row in live_m:
        if row.get('source_id'):
            by_sid.setdefault(row['source_id'], []).append(row)
    by_ident: dict = {}
    for e in live_m:
        by_ident.setdefault(identity(e), []).append(e)
    live_names = {(e.get("kind", "metric"), e.get("name")): e for e in existing}

    plan, refused, warnings = {"metrics": [], "queries": [], "links": []}, [], []
    seen_names, seen_display, seen_ident = {}, {}, {}
    adopted = {}
    metric_matches = []
    for i, body in enumerate(metrics):
        label = body.get("name") or f"metrics[{i}]"
        errs, warns = check_metric(body)
        errs += held_execution('metric', body)
        ident = identity(body)
        if not body.get("source_id"):
            body["source_id"] = f"metric:{ident}"
        for key, store, what in ((body.get("name"), seen_names, "name"),
                                 (body.get("display_name"), seen_display, "display_name"),
                                 (ident, seen_ident, "what it measures")):
            if key in store:
                errs.append(f"same {what} as {store[key]!r}: one metric, or two names that say how they differ")
            store[key] = label
        shp = (((body.get("definition") or {}).get("extensions") or {}).get("atlan_analytics") or {}).get("shapes") or []
        missing = [s for s in shp if shapes and s not in shapes]
        if missing:
            errs.append(f"cites shapes that are not in shapes.jsonl: {', '.join(missing[:5])}")
        action, match = "create", None
        decision, selected, error = review.decision('metric', body, live_m)
        if error:
            errs.append(error)
        sid_matches = by_sid.get(body['source_id'], [])
        if len(sid_matches) > 1 and not decision:
            errs.append('multiple live metrics have this source identity; resolve the ambiguity before publishing')
        hit = sid_matches[0] if len(sid_matches) == 1 else None
        from_sid = hit is not None
        if decision:
            hit = selected if decision['action'] != 'create' else None
        if hit is None and len(by_ident.get(ident, [])) == 1:
            if not decision:
                hit = by_ident[ident][0]
        elif hit is None and len(by_ident.get(ident, [])) > 1:
            if not decision:
                errs.append('multiple live metrics match this calculation; compare their definitions before selecting one')
                review.request('metric', body, by_ident[ident])
        if hit is None and not decision:
            names = {str(body.get(k) or '').casefold().replace('_', ' ').replace('-', ' ')
                     for k in ('name', 'display_name')} - {''}
            possible = [row for row in live_m if any(
                str(row.get(k) or '').casefold().replace('_', ' ').replace('-', ' ') in names
                for k in ('name', 'display_name'))]
            if possible:
                review.request('metric', body, possible)
                errs.append('An existing metric may already answer this question; compare meaning and coverage before creating another.')
        if hit is not None:
            match = hit.get("id")
            if not match:
                errs.append('Read the complete existing metric with its artifact id before reconciling.')
            live_errors, _ = check_metric({k: v for k, v in hit.items() if k in BODY_FIELDS})
            if live_errors:
                errs.append('The existing metric fails local validation; review its definition before adopting it.')
            if not decision and review.stale_adoption('metric', body, hit):
                review.request('metric', body, [hit])
                errs.append('The reused metric changed remotely; review the new definition before continuing.')
            action = decision['action'] if decision else "reuse" if _same(body, hit) else "revise"
            if identity(hit) != ident:
                warns.append(f"changes what live {hit.get('name')!r} measures (its source, formula or mandatory "
                             "filters): show the person both definitions before it is revised")
            if from_sid and not decision and hit.get("name") != body.get("name"):
                errs.append(f"revises {hit.get('name')!r} under a new name: a name is frozen at create")
        elif ("metric", body.get("name")) in live_names:
            errs.append("a different live metric already holds this name")
        plan["metrics"].append({"name": body.get("name"), "action": action, "match_id": match,
                                "source_id": body["source_id"], "ok": not errs})
        metric_matches.append((body, hit, label, errs, warns, decision, from_sid))
    # Resolve dependency names for comparison without changing candidate definitions first.
    proposed_names = {label: hit['name'] for _, hit, label, errs, _, _, _ in metric_matches if hit and not errs}
    for (body, hit, label, errs, warns, decision, from_sid), item in zip(metric_matches, plan['metrics']):
        original = copy.deepcopy(body)
        compared = copy.deepcopy(body)
        if isinstance(compared['definition'].get('depends_on'), list):
            compared['definition']['depends_on'] = [proposed_names.get(n, n) for n in compared['definition']['depends_on']]
        if hit and not decision and not from_sid and not _same(compared, hit):
            review.request('metric', body, [hit])
            errs.append('The calculation matches but definition coverage differs; review reuse or an intentional revision.')
        if hit:
            item['action'] = decision['action'] if decision else 'reuse' if _same(compared, hit) else 'revise'
        if hit and not errs:
            if item['action'] == 'reuse':
                review.adopt('metric', body, hit, local_checks, decision, original)
            else:
                body['name'] = hit['name']
                body['display_name'] = hit.get('display_name') or body['display_name']
                body['source_id'] = hit.get('source_id') or body['source_id']
                current_version = hit.get('definition', {}).get('version')
                if type(current_version) is not int or current_version < 1:
                    errs.append('Read the current positive metric version before preparing a revision.')
                else:
                    body['definition']['version'] = current_version + 1
            adopted[('metric', label)] = body['name']
        item.update(name=body['name'], source_id=body['source_id'], ok=not errs)
        refused += [{'kind': 'metric', 'item': label, 'error': e} for e in errs]
        warnings += [{'kind': 'metric', 'item': label, 'warning': w} for w in warns]
    q_names = set()
    q_by_sid = {}
    for row in live_q:
        if row.get('source_id'):
            q_by_sid.setdefault(row['source_id'], []).append(row)
    q_by_contract = {}
    for row in live_q:
        if isinstance(row.get('definition'), dict) and isinstance(row['definition'].get('sql'), str):
            q_by_contract.setdefault(query_identity(row), []).append(row)
    for i, body in enumerate(queries):
        label = body.get("name") or f"queries[{i}]"
        errs, warns = check_query(body)
        errs += held_execution('sql_query', body)
        if not body.get("source_id"):
            errs.append("source_id is required: <slug>/<shape or vq id>")
        if body.get("name") in q_names:
            errs.append("name appears twice")
        q_names.add(body.get("name"))
        original = copy.deepcopy(body)
        decision, selected, error = review.decision('sql_query', body, live_q)
        if error:
            errs.append(error)
        sid_matches = q_by_sid.get(body.get('source_id'), [])
        if len(sid_matches) > 1 and not decision:
            errs.append('multiple live saved queries have this source identity; resolve the ambiguity before publishing')
        hit = sid_matches[0] if len(sid_matches) == 1 else None
        if decision:
            hit = selected if decision['action'] != 'create' else None
        equivalent = q_by_contract.get(query_identity(body), [])
        if hit is None and not decision and len(equivalent) == 1:
            hit = equivalent[0]
            warns.append('same SQL and binding contract as live ' + repr(hit['name']) + ': reuse without replacing its documentation')
        elif hit is None and not decision and len(equivalent) > 1:
            review.request('sql_query', body, equivalent)
            errs.append('multiple live saved queries have this execution contract: choose the existing artifact before publishing')
        action = ("reuse" if hit and query_identity(body) == query_identity(hit) else "revise") if hit else "create"
        if decision:
            action = decision['action']
        if hit and not hit.get('id'):
            errs.append('Read the complete existing query with its artifact id before reconciling.')
        if hit and check_query(hit)[0]:
            errs.append('The existing query fails local validation; review its definition before adopting it.')
        if hit and not decision and review.stale_adoption('sql_query', body, hit):
            review.request('sql_query', body, [hit])
            errs.append('The reused query changed remotely; review the new definition before continuing.')
        if hit and hit.get('definition', {}).get('review_status') == 'rejected':
            errs.append('The matching live query was rejected in review; do not reuse or replace it automatically.')
        if not hit and ("sql_query", body.get("name")) in live_names:
            errs.append("a different live saved query already holds this name")
        if not hit and not decision:
            possible = [row for row in live_q if parameterized_candidate(body, row)]
            if possible:
                review.request('sql_query', body, possible)
                errs.append('An existing parameterized query may cover this statement; review its bindings and constraints before creating another.')
        if hit and not errs:
            if action == 'reuse':
                review.adopt('sql_query', body, hit, local_checks, decision, original)
            else:
                body['source_id'] = hit.get('source_id') or body['source_id']
                body['name'] = hit['name']
                body['display_name'] = hit.get('display_name') or body['display_name']
            adopted[('sql_query', label)] = body['name']
        for e in errs:
            refused.append({"kind": "sql_query", "item": label, "error": e})
        warnings += [{"kind": "sql_query", "item": label, "warning": w} for w in warns]
        plan["queries"].append({"name": body.get("name"), "action": action, "match_id": hit.get("id") if hit else None,
                                "source_id": body.get("source_id"), "ok": not errs})
    # Adopt identities as a graph operation, not just a change to the metric body.
    # Kind is part of every key: a query and a metric may share a name.
    for body, item in zip(metrics, plan['metrics']):
        definition = body.get('definition') or {}
        if item['action'] != 'reuse' and isinstance(definition.get('depends_on'), list):
            definition['depends_on'] = [adopted.get(('metric', name), name)
                                        for name in definition['depends_on']]
    for link in links:
        for end in ('from', 'to'):
            endpoint = link.get(end) or {}
            key = (endpoint.get('kind'), endpoint.get('name'))
            if key in adopted:
                endpoint['name'] = adopted[key]
    for kind, items in (('metric', plan['metrics']), ('sql_query', plan['queries'])):
        targets = {}
        for item in items:
            targets.setdefault(item['name'], []).append(item)
        for name, matches in targets.items():
            if len(matches) > 1:
                for item in matches:
                    item['ok'] = False
                refused.append({'kind': kind, 'item': name,
                                'error': 'multiple candidates resolve to this identity; combine their evidence before publishing'})
    m_names = {m.get("name") for m in metrics} | {e.get("name") for e in live_m}
    all_q = {q.get('name') for q in queries} | {e.get("name") for e in live_q}
    refused_ends = {(kind, item['name']) for kind, items in
                    (('metric', plan['metrics']), ('sql_query', plan['queries']))
                    for item in items if not item['ok']}
    pairs = set()
    for i, ln in enumerate(links):
        frm, to, rel = ln.get("from") or {}, ln.get("to") or {}, ln.get("rel_type")
        errs = []
        for end, who in (("from", frm), ("to", to)):
            pool = m_names if who.get("kind") == "metric" else all_q if who.get("kind") == "sql_query" else None
            if pool is None or who.get("name") not in pool:
                errs.append(f"{end} {who.get('kind')}:{who.get('name')} is not in this layer or the workspace")
            elif (who.get('kind'), who.get('name')) in refused_ends:
                errs.append(f"{end} endpoint is refused in this plan; resolve it before writing the relationship")
        if frm == to:
            errs.append("a link from a metric to itself")
        if rel == "alternative":
            errs.append("metric declares no alternative edge: record a grain variant or alternative on both "
                        "metrics' definition.extensions.related instead")
        elif rel not in LINK_TYPES:
            errs.append(f"rel_type {rel!r} is not one the metric and sql_query kinds declare")
        elif LINK_TYPES[rel] != (frm.get("kind"), to.get("kind")):
            errs.append(f"{rel} runs from a {LINK_TYPES[rel][0]} to a {LINK_TYPES[rel][1]}")
        elif rel == "depends_on":
            # The metric app writes this edge from the definition, so the definition must name it.
            src = next((m for m in metrics if m.get("name") == frm.get("name")), None)
            named = {str(n).strip() for n in ((src or {}).get("definition") or {}).get("depends_on") or []}
            if src is None:
                errs.append("depends_on from a metric outside this layer needs a revision of that metric")
            elif to.get("name") not in named:
                errs.append(f"add {to.get('name')!r} to {frm.get('name')!r}'s definition.depends_on: "
                            "the metric app writes depends_on from the definition")
        key = (frm.get("name"), to.get("name"), rel)
        if key in pairs:
            errs.append("asserted twice")
        pairs.add(key)
        for e in errs:
            refused.append({"kind": "link", "item": f"links[{i}]", "error": e})
        plan["links"].append({**ln, "ok": not errs})
    check_publication_holds(d, metrics, queries, links)
    review.save()
    if (d / 'candidate-checks.json').exists():
        dump_json(d / 'candidate-checks.json', local_checks)
    dump_json(d / "metrics.json", metrics)
    dump_json(d / "queries.json", queries)
    dump_json(d / "links.json", links)
    counts = {k: {a_: sum(1 for x in plan[k] if x.get("action") == a_ and x["ok"]) for a_ in ("create", "revise", "reuse")}
              for k in ("metrics", "queries")}
    counts["links"] = sum(1 for x in plan["links"] if x["ok"])
    plan.update({"counts": counts, "refused": refused, "warnings": warnings,
                 'coverage': review.coverage(metrics, queries)})
    dump_json(d / "plan.json", plan)
    return {"status": "ok" if not refused else "REFUSED", "counts": counts, "refused": len(refused),
            "warnings": len(warnings), "first_refusals": refused[:10], "plan": str(d / "plan.json")}


# ====================================================================== a finished metrics-agent run


# ====================================================================== selftest
def selftest() -> dict:
    import tempfile
    checks, failed = [], []

    def ok(name, cond):
        checks.append(name)
        if not cond:
            failed.append(name)

    sql = "-- weekly: 'x'\nSELECT region, SUM(o.amount) AS rev /* gross */ FROM db.s.orders o WHERE o.status = 'paid' -- note\n AND o.dt >= '2026-01-01' GROUP BY region"
    ok("comments go, strings stay", strip_comments(sql).count("'paid'") == 1 and "gross" not in strip_comments(sql)
       and "note" not in strip_comments(sql))
    ok("a -- inside a string is text", "--" in strip_comments("select '--x' as a from t"))
    ok("outer function", outer_function("COUNT(DISTINCT t.id)") == "count_distinct" and outer_function("SUM(a)/SUM(b)") is None)
    ok("top-level divide", _top_level_divide("SUM(a) / NULLIF(SUM(b), 0)") and not _top_level_divide("SUM(a/b)"))

    good = {"name": "paid_revenue", "display_name": "Paid Revenue", "description": "Revenue from paid orders.",
            "definition": {"spec_version": METRIC_SPEC, "version": 1, "dialect": "snowflake",
                           "formula": "SUM(DB.S.ORDERS.AMOUNT)", "aggregation": {"type": "sum"},
                           "output": {"alias": "paid_revenue", "datatype": "decimal"},
                           "source": {"entity": "DB.S.ORDERS", "alias": "orders", "table": "DB.S.ORDERS"},
                           "mandatory_filters": ["DB.S.ORDERS.STATUS = 'paid'"],
                           "dimensions": [{"name": "Region", "kind": "categorical", "sql": "DB.S.ORDERS.REGION",
                                           "datatype": "string"}],
                           "examples": [{"source": "shape:s-1", "sql": "select 1", "group_by": ["Region"]}],
                           "extensions": {"atlan_analytics": {"shapes": ["s-1"]}}}}
    e, _ = check_metric(good)
    ok("a good card passes", not e)
    ok("a business value of two capitalised words is not a person's name",
       _pii("where stage = 'Closed Won'") is None)
    ok("a label compared with a category column, or written by a CASE into one, is not a person's name",
       _pii("UPPER(RTRIM(\"Engagement Status\")) = 'Actively Worked'") is None
       and _pii("CASE WHEN s >= 4 THEN 'Well Covered' ELSE 'No Coverage' END AS coverage_tier") is None
       and _pii("CASE WHEN on_track THEN 'On Pace' END") is None)
    ok("no name rule refuses a value until the security team sets new ones (2026-11-23)",
       _pii("status = 'Open' and owner_name = 'Jane Smith'") is None and _pii("where title = 'Enterprise Architect'") is None)
    bad = json.loads(json.dumps(good))
    bad["display_name"] = "Paid Revenue by Region"
    bad["definition"].update({"aggregation": {"type": "count"}, "owner": "x", "filters": ["DB.S.ORDERS.DT >= '2026-01-01'"]})
    bad["definition"]["extensions"] = {}
    e, _ = check_metric(bad)
    ok("a bad card is refused: retired", any("retired" in x for x in e))
    # Typed admission precedes semantic inspection. Check semantics on a typed body.
    bad["definition"].pop("owner")
    e, _ = check_metric(bad)
    for frag in ("disagrees", "its own cut", "fixed date", "no evidence"):
        ok(f"a bad card is refused: {frag}", any(frag in x for x in e))
    declared = json.loads(json.dumps(good))
    declared.update({"name": "paid_revenue_per_region", "display_name": "Paid Revenue Per Region"})
    cut = "the name carries its own cut"
    e, _ = check_metric(declared)
    ok("an authored name that carries its own cut is refused", any(cut in x for x in e))
    declared["definition"].setdefault("extensions", {}).setdefault("metrics_agent", {})["card"] = {
        "bi_definitions": [{"model": "demo.sales.orders_mv", "measure": "paid_revenue_per_region"}]}
    e, w = check_metric(declared)
    ok("the same name is kept, with a warning, when it is the name its source declares",
       not any(cut in x for x in e) and any("the name its source declares" in x for x in w))
    declared["definition"]["extensions"]["metrics_agent"]["card"]["bi_definitions"][0]["measure"] = "paid_revenue"
    e, _ = check_metric(declared)
    ok("a source that declares another name does not excuse it", any(cut in x for x in e))
    ok("identity ignores the name", identity(good) == identity({**good, "name": "other"}))
    def variant(**changes):
        body = json.loads(json.dumps(good))
        body["definition"].update(changes)
        return body
    for what, a_def, b_def in (
            ("paid vs refunded", {}, {"mandatory_filters": ["DB.S.ORDERS.STATUS = 'refunded'"]}),
            ("included vs excluded", {}, {"mandatory_filters": ["DB.S.ORDERS.STATUS <> 'paid'"]}),
            ("thresholds", {"formula": "SUM(CASE WHEN AMOUNT > 100 THEN AMOUNT END)"},
             {"formula": "SUM(CASE WHEN AMOUNT > 1000 THEN AMOUNT END)"}),
            ("currency", {"mandatory_filters": ["DB.S.ORDERS.CURRENCY = 'USD'"]},
             {"mandatory_filters": ["DB.S.ORDERS.CURRENCY = 'EUR'"]}),
            ("conditional formula", {"formula": "SUM(IFF(CHANNEL = 'web', AMOUNT, 0))"},
             {"formula": "SUM(IFF(CHANNEL = 'store', AMOUNT, 0))"})):
        ok(f"identity keeps literals: {what}", identity(variant(**a_def)) != identity(variant(**b_def)))
    ok("identity ignores spacing, case and comments",
       identity(variant(formula="sum( db.s.orders.amount ) -- gross")) == identity(good))
    for text in ("with d as (delete from orders returning *) select count(*) from d",
                 "with x as (select 1) insert into t select * from x",
                 "select * into backup from orders"):
        q = {"name": "q", "display_name": "Q", "definition": {"spec_version": QUERY_SPEC, "question": "x",
                                                              "dialect": "postgres", "sql": text}}
        ok(f"a writing statement is refused: {text[:24]}", any("only reads" in x for x in check_query(q)[0]))
    q = {"name": "q", "display_name": "Q", "definition": {"spec_version": QUERY_SPEC, "question": "x", "dialect": "snowflake",
         "sql": "select count(*) as updates, 'delete' as label from t where \"update\" > 0 -- insert"}}
    ok("write words in names, strings and comments are not writes", not check_query(q)[0])
    for text in ("select * from t where customer_id = 'cus_8Hk2Lm9'", "select * from t where user_id = 42",
                 "select * from t where ref = 'ord_ab12cd'",
                 "select * from t where k = '3f2b8c1e-9a4d-4e7b-8c2a-1d5e6f7a8b9c'"):
        # The ID rules were removed (2026-11-23) until the security team sets new ones.
        ok(f"identifier literal passes: {text[22:]}", _pii(text) is None)
    def leaks(**changes) -> list:
        body = json.loads(json.dumps(good))
        body["definition"].update(changes.pop("definition", {}))
        body.update(changes)
        return [x for x in check_metric(body)[0] if " holds " in x]
    ok("an email in an example's SQL is refused",
       leaks(definition={"examples": [{"source": "shape:s-1", "sql": "select 1 from o where e = 'ann@example.com'"}]}))
    ok("an email in an example's result is refused",
       leaks(definition={"examples": [{"source": "shape:s-1", "sql": "select 1",
                                       "result": {"columns": ["contact"], "rows": [["ann@example.com"]],
                                                  "row_count": 1, "hash": "h", "executed_at": "t"}}]}))
    ok("a sample value under a name column is not refused for its column alone (2026-11-23)",
       not leaks(definition={"examples": [{"source": "shape:s-1", "sql": "select 1",
                                       "result": {"columns": ["customer_name", "revenue"], "rows": [["Ann Lee", "3"]],
                                                  "row_count": 1, "hash": "h", "executed_at": "t"}}]}))
    ok("an id in a join or a dimension value passes; an email in a default or the description is refused", all((
        not leaks(definition={"joins": [{"name": "c", "to": "C", "cardinality": "many_to_one", "origin": "declared",
                                         "sql": "o.c = c.id and c.id = '3f2a9c1e-5b7d-4e8a-9c21-7d4e5f6a8b90'"}]}),
        not leaks(definition={"dimensions": [{"name": "Account", "kind": "categorical", "sql": "o.account_id",
                                              "datatype": "string", "values": ["cus_8Hk2Lm9"]}]}),
        leaks(definition={"source": {**good["definition"]["source"],
                                     "parameters": [{"name": "who", "datatype": "string", "default": "ann@example.com"}]}}),
        leaks(description="Revenue for ann@example.com."))))
    ok("business values in dimensions and results pass",
       not leaks(definition={"dimensions": [{"name": "Region", "kind": "categorical", "sql": "DB.S.ORDERS.REGION",
                                             "datatype": "string", "values": ["North America", "United States"]}],
                             "examples": [{"source": "shape:s-1", "sql": "select 1", "group_by": ["Region"],
                                           "result": {"columns": ["region_name", "rev"], "rows": [["North America", "3"]],
                                                      "row_count": 1, "hash": "h", "executed_at": "t"}}]}))
    ok("an email after an allowed value is still refused",
       _pii("where stage = 'Closed Won' and owner = 'jane@example.com'") is not None)
    ok("joins on ids are not literals",
       _pii("select 1 from o join c on o.customer_id = c.customer_id where o.status = 'paid'") is None)

    with tempfile.TemporaryDirectory() as td:
        t = pathlib.Path(td)
        # Historical shape evidence can be validated without retaining its retired generator.
        good["definition"]["extensions"]["atlan_analytics"]["shapes"] = ["shape-example"]
        dump_json(t / "run" / "metrics.json", [good])
        dump_json(t / "run" / "existing.json", [{"id": "metric_1", "kind": "metric", "name": "paid_rev",
                                                  "display_name": good['display_name'], "description": good['description'],
                                                  "source_id": "x", "definition": good["definition"]}])
        r = cmd_check(argparse.Namespace(dir=str(t / "run")))
        plan = load_json(t / "run" / "plan.json")
        ok("check adopts a live metric that measures the same", r["status"] == "ok"
           and plan["metrics"][0]["action"] == "reuse" and plan["metrics"][0]["name"] == "paid_rev")
        refunded = variant(mandatory_filters=["DB.S.ORDERS.STATUS = 'refunded'"])
        refunded.update({"name": "refunded_revenue", "display_name": "Refunded Revenue",
                         "description": "Revenue from refunded orders."})
        refunded["definition"]["output"]["alias"] = "refunded_revenue"
        refunded.pop("source_id", None)
        dump_json(t / "run" / "metrics.json", [refunded])
        r = cmd_check(argparse.Namespace(dir=str(t / "run")))
        plan = load_json(t / "run" / "plan.json")
        ok("a different population is a new metric, never a revision", plan["metrics"][0]["action"] == "create"
           and plan["metrics"][0]["match_id"] is None and plan["metrics"][0]["name"] == "refunded_revenue")
        moved = json.loads(json.dumps(refunded))
        moved.update({"name": "paid_rev", "source_id": "x"})
        dump_json(t / "run" / "metrics.json", [moved])
        cmd_check(argparse.Namespace(dir=str(t / "run")))
        ok("revising a live metric's population is called out", any(
            "changes what live 'paid_rev' measures" in w["warning"] for w in load_json(t / "run" / "plan.json")["warnings"]))
        base = json.loads(json.dumps(refunded))
        child = json.loads(json.dumps(refunded))
        child.update({"name": "refunded_share", "display_name": "Refunded Share",
                      "description": "Share of revenue refunded."})
        child["definition"]["output"]["alias"] = "refunded_share"
        child["definition"]["formula"] = "SUM(DB.S.ORDERS.AMOUNT) / COUNT(*)"
        child["definition"]["aggregation"] = {"type": "custom"}
        dump_json(t / "run" / "metrics.json", [base, child])
        link = {"from": {"kind": "metric", "name": "refunded_share"}, "to": {"kind": "metric", "name": "refunded_revenue"},
                "attributes": {"why": "numerator"}}
        dump_json(t / "run" / "links.json", [{**link, "rel_type": "alternative"}, {**link, "rel_type": "depends_on"}])
        cmd_check(argparse.Namespace(dir=str(t / "run")))
        errors = [x["error"] for x in load_json(t / "run" / "plan.json")["refused"] if x["kind"] == "link"]
        ok("links: alternative is refused toward extensions.related", any("extensions.related" in e for e in errors))
        ok("links: depends_on the definition does not name is refused", any("definition.depends_on" in e for e in errors))
        child["definition"]["depends_on"] = ["refunded_revenue"]
        dump_json(t / "run" / "metrics.json", [base, child])
        dump_json(t / "run" / "links.json", [{**link, "rel_type": "depends_on"},
                                             {"from": {"kind": "metric", "name": "refunded_revenue"},
                                              "to": {"kind": "metric", "name": "refunded_share"}, "rel_type": "uses_metric",
                                              "attributes": {"why": "x"}}])
        cmd_check(argparse.Namespace(dir=str(t / "run")))
        plan = load_json(t / "run" / "plan.json")
        ok("links: a depends_on the definition names passes; uses_metric runs from a saved query",
           [x["ok"] for x in plan["links"]] == [True, False])
        dump_json(t / "run" / "links.json", [])
    with tempfile.TemporaryDirectory() as d:
        t = pathlib.Path(d)
        (t / "tool.json").write_text(json.dumps({"isError": False, "content": [{"type": "text", "text": json.dumps(
            {"columns": ["SQL", "EXEC", "USERS"], "rows": [["select 1 from t", 3, 2], ["select 2 from t", 1, 1]]})}]}))
        (t / "dbx.json").write_text(json.dumps({"manifest": {"schema": {"columns": [{"name": "sql"}, {"name": "exec"},
                                     {"name": "users"}]}}, "result": {"data_array": [["select 1 from t", "2", "1"]]}}))
        (t / "api.json").write_text(json.dumps([
            {"query_text": "select 3 from t", "user_name": "ann@example.com", "status": "FINISHED", "statement_type": "SELECT"},
            {"query_text": "select 3 from t", "user_name": "bob@example.com", "status": "FINISHED", "statement_type": "SELECT"},
            {"query_text": "delete from t", "user_name": "eve", "status": "FINISHED", "statement_type": "DELETE"},
            {"query_text": "select 4 from t", "user_name": "eve", "status": "FAILED", "statement_type": "SELECT"}]))
        (t / "export.csv").write_text("QUERY_TEXT,COUNT,USERS\nselect 5 from t,7,3\n")
        out = t / "querylog.jsonl"
        res = cmd_querylog(argparse.Namespace(src=[str(t / n) for n in ("tool.json", "dbx.json", "api.json")],
                                              dst=str(out), append=False, limit=5000))
        log = {r["sql"]: r for r in read_jsonl(out)}
        ok("querylog reads a saved tool result, a Databricks statement and the history API", res["statements"] == 3
           and log["select 1 from t"]["exec"] == 5 and log["select 3 from t"] == {"sql": "select 3 from t", "exec": 2, "users": 2})
        ok("querylog keeps only successful SELECTs", res["skipped"] == 2 and "delete from t" not in log)
        ok("querylog never writes a user name", "example.com" not in out.read_text() and "eve" not in out.read_text())
        (t / "snow.json").write_text(json.dumps([{"type": "text", "text": json.dumps({"query_id": "q", "result_set": {
            "data": [["select 9 from t", "4", "2"]],
            "resultSetMetaData": {"rowType": [{"name": "SQL"}, {"name": "EXEC"}, {"name": "USERS"}]}}})}]))
        snow = t / "snow.jsonl"
        cmd_querylog(argparse.Namespace(src=[str(t / "snow.json")], dst=str(snow), append=False, limit=5000))
        ok("querylog reads a Snowflake connector result saved by the host",
           read_jsonl(snow) == [{"sql": "select 9 from t", "exec": 4, "users": 2}])
        cmd_querylog(argparse.Namespace(src=[str(t / "export.csv")], dst=str(out), append=True, limit=5000))
        ok("querylog --append merges the next page", len(read_jsonl(out)) == 4 and read_jsonl(out)[0]["exec"] == 7)
        (t / "err.json").write_text(json.dumps({"isError": True, "content": [{"type": "text", "text": "permission denied"}]}))
        try:
            cmd_querylog(argparse.Namespace(src=[str(t / "err.json")], dst=str(out), append=True, limit=5000))
            ok("an error result is refused, not read as an empty log", False)
        except Blocked:
            ok("an error result is refused, not read as an empty log", True)
    return {"status": "ok" if not failed else "ERROR", "checks": len(checks), "failed": failed}


# ====================================================================== CLI
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="context_contracts.py", description=__doc__.split("\n\n")[0])
    s = p.add_subparsers(dest="cmd", required=True)

    c = s.add_parser("querylog", help="turn a saved history pull into querylog.jsonl without printing it")
    c.add_argument("src", nargs="+", help="a tool result saved to a file, CLI JSON output, or a JSONL or CSV export")
    c.add_argument("dst", help="querylog.jsonl: {sql, exec, users} per line")
    c.add_argument("--append", action="store_true", help="merge into dst's existing lines, for the next page")
    c.add_argument("--limit", type=int, default=5000)
    c.add_argument("--max-statement-chars", type=int, default=0,
                   help="leave out statements longer than this and count them in <dst>.coverage.json "
                        "(0 keeps every statement)")
    c.add_argument("--left-out-at-source", nargs=2, type=int, metavar=("STATEMENTS", "RUNS"),
                   help="statements and runs the pull itself left out (a length bound in its SQL), "
                        "recorded in the same coverage file")
    c.set_defaults(func=cmd_querylog)

    c = s.add_parser("check", help="check authored bodies against Atlan Trident's contracts and the workspace")
    c.add_argument("--dir", required=True)
    c.set_defaults(func=cmd_check)

    c = s.add_parser("selftest", help="offline checks of SQL privacy and the contracts")
    c.set_defaults(func=lambda a: selftest())
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        out = args.func(args)
    except Blocked as e:
        print(json.dumps({"status": "BLOCKED", "reason": e.reason, "fix": e.fix}, indent=1))
        return 2
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"status": "ERROR", "error": f"{type(e).__name__}: {e}"}, indent=1))
        return 1
    print(json.dumps(out, indent=1, default=str))
    return {"ERROR": 1, "BLOCKED": 2, "REFUSED": 1}.get(out.get("status"), 0)


if __name__ == "__main__":
    sys.exit(main())
