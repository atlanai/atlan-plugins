"""contested.py: past queries that ask for a built metric's measure on a different rule, read from SQL structure alone.

A demo's first score must leave a miss the fix loop can fix, and a fix edits an existing metric. So a hard question is a
past query that computes a built metric's measure (the same columns aggregated, over the same tables) while its filter,
threshold or grain differs from the metric's definition: "contested". A metric split by a column it does not group by
is the fallback, "breakdown". `difficulty` tells a question a reader of the column names alone answers ("easy") from
one that needs a metric's rule ("rule"). Nothing here knows a sample: every rule is read from the run's own metrics and history.
Standard library only.
"""
from __future__ import annotations

import re

_COMMENT = re.compile(r"--[^\n]*|/\*[\s\S]*?\*/")
_TOKEN = re.compile(r"'(?:[^']|'')*'|\d+(?:\.\d+)?|[a-z_][a-z0-9_$]*(?:\.[a-z_][a-z0-9_$]*)*|<>|!=|<=|>=|\S")
_AGG = {"sum", "count", "avg", "min", "max", "total", "count_if", "median"}
_STARTS = {"where", "having", "when", "on", "and", "or"}
_STOPS = {"and", "or", "then", "group", "order", "limit", "union", "join", "left", "right", "inner", "full", "cross",
          "where", "having", "end", "else", "from", "when", "select", "qualify", "window"}
_COMPARE = {"=", "<>", "!=", "<", ">", "<=", ">=", "in", "is", "like", "between", "ilike"}
_DATE = re.compile(r"'\d{4}-\d{2}")
# Words that are SQL, not columns.
_SQL = set("""select from where and or not in is null as distinct case when then else end cast integer int real float
text varchar decimal numeric date timestamp sum count avg min max total coalesce nullif ifnull round strftime abs iif
between like ilike true false julianday substr substring group by order limit having join on left right inner outer full
cross with over partition desc asc union all lower upper replace trim rtrim ltrim length date_trunc extract year month
day quarter week concat datediff dateadd to_date to_char div0 interval current_date current_timestamp now median
count_if""".split())


def normalize(sql: str) -> str:
    """One spelling of a statement: no comments or identifier quotes, lower case, single spaces, no trailing `;`."""
    s = _COMMENT.sub(" ", sql or "")
    out, i = [], 0
    for m in re.finditer(r"'(?:[^']|'')*'", s):   # lower case outside literals only
        out.append(s[i:m.start()].replace('"', "").replace("`", "").lower())
        out.append(m.group(0).lower())
        i = m.end()
    out.append(s[i:].replace('"', "").replace("`", "").lower())
    return re.sub(r"\s+", " ", "".join(out)).strip().rstrip(";").strip()


def tokens(sql: str) -> list:
    """(token, depth) pairs of a normalized statement; a closing parenthesis carries the depth it returns to."""
    out, depth = [], 0
    for m in _TOKEN.finditer(normalize(sql)):
        t = m.group(0)
        if t == ")":
            depth -= 1
        out.append((t, depth))
        if t == "(":
            depth += 1
    return out


def _bare(t: str) -> str:
    return t if t.startswith("'") else t.rsplit(".", 1)[-1]


def _columns(toks) -> set:
    return {_bare(t) for t, _ in toks if re.fullmatch(r"[a-z_][a-z0-9_$.]*", t) and _bare(t) not in _SQL}


def _span(toks, i):
    """The tokens of the parenthesised group opening at i."""
    d, j = toks[i][1], i + 1
    while j < len(toks) and not (toks[j][0] == ")" and toks[j][1] == d):
        j += 1
    return toks[i + 1:j]


def measure_columns(sql: str) -> set:
    """The columns a statement aggregates."""
    toks = tokens(sql)
    cols = set()
    for i, (t, _) in enumerate(toks[:-1]):
        if t in _AGG and toks[i + 1][0] == "(":
            cols |= _columns(_span(toks, i + 1))
    return cols


def tables(sql: str) -> set:
    toks = tokens(sql)
    return {toks[i + 1][0] for i, (t, _) in enumerate(toks[:-1]) if t in ("from", "join") and "." in toks[i + 1][0]}


def grouped_by(sql: str) -> set:
    """The columns the outermost GROUP BY of a statement names."""
    toks = tokens(sql)
    for i, (t, d) in enumerate(toks[:-1]):
        if t == "group" and toks[i + 1][0] == "by" and d == min(x[1] for x in toks):
            j = i + 2
            while j < len(toks) and not (toks[j][1] == d and toks[j][0] in _STOPS | {")"}):
                j += 1
            return _columns(toks[i + 2:j])
    return set()


def predicates(sql: str, slices=()) -> set:
    """The conditions that decide which rows count: WHERE, HAVING, ON and CASE WHEN terms, qualifiers dropped. A join
    key, a null guard, a fixed period (a date literal) and a slice (one value of a column queried for many values) say
    which part is asked about, not how the measure is defined, and are left out."""
    toks, out = tokens(sql), set()
    for i, (t, d) in enumerate(toks):
        if t not in _STARTS:
            continue
        j = i + 1
        while j < len(toks) and not (toks[j][1] < d or (toks[j][1] == d and toks[j][0] in _STOPS)):
            j += 1
        term = toks[i + 1:j]
        if not any(x in _COMPARE for x, e in term if e == d):
            continue
        words = [_bare(x) for x, _ in term]
        text = " ".join(words)
        if _DATE.search(text) or re.fullmatch(r"[a-z_][a-z0-9_$]* (=|<>|!=) [a-z_][a-z0-9_$]*", text) or \
                re.search(r"\bis (not )?null$", text):
            continue
        head = re.match(r"([a-z_][a-z0-9_$]*) (=|<>|!=|in|not in) ", text + " ")
        if head and head.group(1) in slices and "'" in text:
            continue
        out.add(text)
    return out


def slice_columns(statements) -> set:
    """Columns compared with three or more different literals across the history: a value picked, not a rule."""
    seen: dict = {}
    for sql in statements:
        toks = tokens(sql)
        for i in range(len(toks) - 2):
            a, op, v = toks[i][0], toks[i + 1][0], toks[i + 2][0]
            if op == "=" and v.startswith("'") and not _DATE.match(v):
                seen.setdefault(_bare(a), set()).add(v)
    return {c for c, vals in seen.items() if len(vals) >= 3}


def _resolve(alias: str, toks) -> set:
    """The columns behind `<expr> AS alias` in a derived table's select list."""
    cols = set()
    for k in range(1, len(toks) - 1):
        if toks[k][0] == "as" and toks[k + 1][0] == alias:
            d, j = toks[k][1], k - 1
            while j >= 0 and not (toks[j][1] == d and toks[j][0] in (",", "select", "distinct")) and toks[j][1] >= d:
                j -= 1
            cols |= _columns(toks[j + 1:k])
    return cols


def profile(metric: dict, linked=()) -> dict:
    """What a built metric measures and on which rule: its aggregated columns (through its source's aliases and the
    saved queries linked to it), its tables, its definition's conditions and the columns it groups by."""
    d = metric.get("definition") or {}
    src = (d.get("source") or {}).get("sql") or ""
    formula = d.get("formula") or ""
    stoks = tokens(src)
    cols = set()
    for c in measure_columns(formula):
        cols |= _resolve(c, stoks) or {c}
    cols |= measure_columns(src)
    for sql in linked:
        cols |= measure_columns(sql)
    entity = ((d.get("source") or {}).get("entity") or "").lower()
    # Each part read on its own: a source that is a bare join list would otherwise run its last ON into the formula.
    rule = [f"select * from {src}" if src else "", f"select {formula}" if formula else ""]
    rule += [f"select 1 where {f}" for f in d.get("mandatory_filters") or [] if isinstance(f, str)]
    rule += [f"select 1 where {f.get('sql') or f.get('expression') or ''}" if isinstance(f, dict) else f"select 1 where {f}"
             for f in d.get("filters") or []]
    return {"cols": sorted(cols), "tables": sorted(tables(src) | {t for s in linked for t in tables(s)} |
                                                  ({entity} if "." in entity else set())),
            "rule": [r for r in rule if r], "dims": sorted({_bare((x.get("sql") or "").lower()) for x in d.get("dimensions") or []
                                                  if isinstance(x, dict)})}


def classify(sql: str, profiles: dict, slices=()) -> dict | None:
    """The metric a past query asks for on another rule, and why, or None. `contested`: its conditions differ from the
    metric's definition; `breakdown`: the same rule, split by a column the metric does not group by."""
    cols = measure_columns(sql)
    if not cols:
        return None
    best = None
    for ref, p in profiles.items():
        mine = set(p["cols"])
        if not (tables(sql) & set(p["tables"])) or not mine:
            continue
        overlap = len(cols & mine) / len(cols | mine)
        if len(cols & mine) / len(cols) >= 0.75 and overlap >= 0.5 and (best is None or overlap > best[0]):
            best = (overlap, ref)
    if not best:
        return None
    ref, p = best[1], profiles[best[1]]
    slices = set(slices)
    # A value of a column the metric groups by picks a part of it ("for this supplier"), not another rule.
    slices = slices | set(p["dims"])
    asked, defined = predicates(sql, slices), set().union(*(predicates(r, slices) for r in p["rule"]))
    if asked != defined:
        only_asked, only_defined = sorted(asked - defined), sorted(defined - asked)
        why = "; ".join(x for x in (
            f"it counts only where {' and '.join(only_asked)}" if only_asked else "",
            f"the metric's definition has {' and '.join(only_defined)}" if only_defined else "") if x)
        return {"metric": ref, "kind": "contested", "why": why, "asked": only_asked, "defined": only_defined}
    split = sorted(grouped_by(sql) - set(p["dims"]))
    if split:
        return {"metric": ref, "kind": "breakdown", "why": f"it splits the metric by {', '.join(split)}, which the "
                                                           "metric does not group by", "asked": split, "defined": []}
    return None


def asked_dimensions(statements) -> dict:
    """How often the history groups by or picks one value of each column: the dimensions its analysts use."""
    seen: dict = {}
    for sql in statements:
        toks = tokens(sql)
        cols = grouped_by(sql) | {_bare(toks[i][0]) for i in range(len(toks) - 2)
                                  if toks[i + 1][0] == "=" and toks[i + 2][0].startswith("'") and not _DATE.match(toks[i + 2][0])}
        for c in cols:
            seen[c] = seen.get(c, 0) + 1
    return seen


_TOP = re.compile(r"\b(order\s+by|limit|group\s+by|union|having|qualify|window)\b", re.I)


def _top_level(sql: str):
    """(position, keyword) of each clause keyword outside parentheses, literals and comments."""
    out, depth, i = [], 0, 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            j = i + 1
            while j < len(sql) and not (sql[j] == "'" and sql[j + 1:j + 2] != "'"):
                j += 2 if sql[j:j + 2] == "''" else 1
            i = j + 1
            continue
        if sql.startswith("--", i):
            i = sql.find("\n", i) % (len(sql) + 1) or len(sql)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_")):
            m = _TOP.match(sql, i)
            if m:
                out.append((i, re.sub(r"\s+", " ", m.group(1).lower())))
        i += 1
    return out


def split_by(sql: str, column: str, schema: dict):
    """A saved query that returns one total, split by `column`: one row per value. None when the statement is not a
    single SELECT this can split safely (a WITH, a UNION, DISTINCT, a GROUP BY already), or no table of it holds the
    column. `schema` maps each table (schema.table, lower case) to its columns."""
    s = (sql or "").strip().rstrip(";").strip()
    head = re.match(r"select\s+", s, re.I)
    if not head or re.match(r"select\s+distinct\b", s, re.I):
        return None
    clauses = _top_level(s)
    if any(k in ("group by", "union", "having", "qualify", "window") for _, k in clauses):
        return None
    toks = tokens(s)
    where = None
    for i, (t, d) in enumerate(toks[:-1]):   # the outermost FROM and JOINs only: a derived table's aliases are hidden
        table = toks[i + 1][0]
        if d or t not in ("from", "join") or "." not in table or table.startswith("'"):
            continue
        alias = toks[i + 2][0] if i + 2 < len(toks) else ""
        alias = toks[i + 3][0] if alias == "as" and i + 3 < len(toks) else alias
        if column in schema.get(table, ()):
            where = alias if re.fullmatch(r"[a-z_][a-z0-9_$]*", alias) and alias not in _SQL else table
            break
    if not where:
        return None
    col = f"{where}.{column}"
    cut = min([p for p, k in clauses if k in ("order by", "limit")] or [len(s)])
    return f"{s[:head.end()]}{col}, {s[head.end():cut].rstrip()} GROUP BY {col}" + (f" {s[cut:]}" if cut < len(s) else "")


# A rule the column names do not say: a computed date gap, a bucket, a formula across columns or aggregates.
_DATE_MATH = {"julianday", "datediff", "date_diff", "dateadd", "date_add", "date_sub", "timestampdiff", "timestamp_diff",
              "datetime_diff", "months_between", "age", "interval", "date_part"}
_ARITH = {"+", "-", "*", "/", "%", "||"}


def difficulty(sql: str, slices=()) -> str:
    """`easy` when a reader of the column names alone likely writes the same SQL: one SELECT over at most two tables,
    plain aggregates of one column each, no condition beyond a fixed period or one value of a column queried for many
    (`slices`), no CASE, no date arithmetic, no formula. `rule` otherwise: the SQL holds a filter, threshold or formula
    that only a metric's definition says. Read from the SQL's structure alone."""
    toks = tokens(sql)
    words = [t for t, _ in toks]
    if not words or words[0] != "select" or "case" in words or set(words) & {"union", "with", "having", "over", "qualify"}:
        return "rule"
    if any(t == "select" and d > 0 for t, d in toks):   # a subquery
        return "rule"
    if sum(1 for t in words if t in ("from", "join")) > 2 or set(words) & _DATE_MATH:
        return "rule"
    for i, t in enumerate(words):   # arithmetic, past a `*` that means every column or row
        if t in _ARITH and not (t == "*" and i and words[i - 1] in ("(", "select", ",")):
            return "rule"
    if not any(t in _AGG and i + 1 < len(words) and words[i + 1] == "(" for i, t in enumerate(words)):
        return "rule"
    if set(words) & {"<>", "!="} or any(t == "not" and words[i + 1:i + 2] in (["in"], ["like"]) for i, t in enumerate(words)):
        return "rule"   # leaving a value out is a rule, even of a column queried for many values
    return "rule" if predicates(sql, slices) else "easy"


def bare_count(sql: str) -> bool:
    """A count of every row of one table, with no condition or split: a look at a table's size more than a question."""
    words = [t for t, _ in tokens(sql)]
    return not set(words) & {"where", "group", "join"} and "count" in words
