# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
"""What the tableau and powerbi readers call: FormulaCompiler, calculation items and formats. Part of bicompile; see __init__.py."""
from __future__ import annotations
import re

from typing import Any
from metrics_agent.lib import bi_models as _bi_models
from metrics_agent.lib import declared as _declared
from metrics_agent.plugs.readers import tableau_params as _tparams
from metrics_agent.sockets import PARTIAL, REFUSED, TRANSLATED, Compiled

from .common import (  # noqa: F401
    CORPUS,
    CompileError,
    RULES,
    Result,
)

# --------------------------------------------------------------------------- the reader hooks
# Constructs with no SQL counterpart, by language. A unit needing one is `partial` with the
# construct NAMED — never quietly rewritten into something that merely runs.
UNTRANSLATABLE = {
    "dax": ["CALCULATE", "SAMEPERIODLASTYEAR", "DATESYTD", "DATESQTD", "DATESMTD",
            "TOTALYTD", "PARALLELPERIOD", "DATEADD", "USERELATIONSHIP", "ALLEXCEPT"],
    "tableau-calc": ["PREVIOUS_VALUE", "SCRIPT_", "RAWSQL"],
}


def _untranslatable(unit: dict) -> list[dict]:
    found = []
    for m in unit["measures"]:
        f = (m.get("formula") or "").upper()
        lang = m.get("formula_language") or ""
        for tok in UNTRANSLATABLE.get(lang, []):
            if tok.upper() in f:
                found.append({"construct": tok.strip("("), "in_measure": m["name"]})
    return found


def _apply_item(formula: str, item: str, measure: str) -> str:
    """A calculation item's DAX applied to one measure: SELECTEDMEASURE() is the measure's own
    formula, SELECTEDMEASURENAME() its name, ISSELECTEDMEASURE([m], ...) whether it is one of
    them."""
    toks = tokenize(item)
    out, i = [], 0
    while i < len(toks):
        k, v = toks[i]
        up = v.upper() if k == "func" else ""
        if up in ("SELECTEDMEASURE", "SELECTEDMEASURENAME", "ISSELECTEDMEASURE") and \
                i + 1 < len(toks) and toks[i + 1][0] == "lparen":
            end, args = _call_args(toks, i + 1)
            if end is None:
                raise CompileError(f"{v} is not closed")
            if up == "SELECTEDMEASURE":
                out += [("lparen", "(")] + tokenize(formula) + [("rparen", ")")]
            elif up == "SELECTEDMEASURENAME":
                out.append(("str", '"' + measure.replace('"', '""') + '"'))
            else:
                names = {_column_ref(a[0][1]).lower() for a in args if len(a) == 1}
                out.append(("func", "TRUE" if measure.lower() in names else "FALSE"))
            i = end + 1
            continue
        out.append((k, v))
        i += 1
    return _text_of(out)


def _calculation_items(unit: dict, groups: dict[str, dict], again, rules, dialect: str
                       ) -> Result | None:
    """A unit that groups or filters by a CALCULATION GROUP's column: each item kept is the
    unit with every DAX measure replaced by the item's DAX over it, and the statements are
    stacked, the item's name in the column's place (a matrix of Current / YTD / PY columns).
    None when the unit names no calculation group."""
    gb = list(unit.get("group_by") or [])
    gbt = list(unit.get("group_by_tables") or [None] * len(gb))

    by_column: dict[str, list[dict]] = {}
    for cg0 in groups.values():
        if all(cg0 is not x for x in by_column.get(cg0["column"], [])):
            by_column.setdefault(cg0["column"], []).append(cg0)

    def group_of(col: Any, table: Any) -> dict | None:
        cg = groups.get(str(table or "").lower()) or groups.get(_bare(table or "").lower())
        if cg is None and not table and len(by_column.get(str(col).lower(), [])) == 1:
            # The unit does not name the column's table (a calculation group reads no
            # warehouse table): its column, when one calculation group holds it.
            cg = by_column[str(col).lower()][0]
        return cg if cg and str(col).lower() == cg["column"] else None
    at = [i for i, (g, t) in enumerate(zip(gb, gbt)) if group_of(g, t)]
    flt = [f for f in unit.get("filters") or [] if f.get("column")
           and group_of(f["column"], f.get("table"))]
    if not at and not flt:
        return None
    res = Result()
    # SEVERAL calculation groups: the one of lowest precedence is applied to the measure
    # first, and the others around its result (seen live: PY of Per Order is the prior year's
    # sales per prior-year order, Time Calc being of higher precedence). This expands the
    # lowest; each of its statements expands the next (`again`).
    present: list[dict] = []
    for cg_ in [group_of(gb[i], gbt[i]) for i in at] + [group_of(f["column"], f.get("table"))
                                                       for f in flt]:
        if all(cg_ is not x for x in present):
            present.append(cg_)
    if len([i for i in at if group_of(gb[i], gbt[i]) is present[0]]) > 1 \
            or any(len([i for i in at if group_of(gb[i], gbt[i]) is x]) > 1 for x in present):
        res.coverage = REFUSED
        res.reason = "one calculation group's column twice in one visual is not compiled"
        return res
    if len(present) > 1:
        precs = [x.get("precedence") if x.get("precedence") is not None else 0
                 for x in present]
        if len(set(precs)) < len(precs):
            res.coverage = REFUSED
            res.reason = ("two calculation groups of the same precedence in one visual: which "
                          "is applied around the other the model does not say")
            return res
        cg = present[precs.index(min(precs))]
        at = [i for i in at if group_of(gb[i], gbt[i]) is cg]
        flt = [f for f in flt if group_of(f["column"], f.get("table")) is cg]
    else:
        cg = present[0]
    items = list(cg["items"])
    for f in flt:
        vals = f.get("value") if isinstance(f.get("value"), list) else [f.get("value")]
        keep = {str(v).lower() for v in vals}
        op = str(f.get("op") or "in")
        if op not in ("in", "not_in", "eq", "="):
            res.coverage = REFUSED
            res.reason = f"a {op!r} filter on a calculation group's column is not compiled"
            return res
        items = [it for it in items if (it["name"].lower() in keep) == (op != "not_in")]
    if not items:
        res.coverage = REFUSED
        res.reason = "the visual's filters keep no calculation item"
        return res
    if not at and len(items) > 1:
        res.coverage = REFUSED
        res.reason = ("several calculation items in the filter of a visual that does not show "
                      "them: Power BI applies no one item there")
        return res
    base = {k: v for k, v in unit.items() if k != "totals"}
    base["filters"] = [f for f in unit.get("filters") or [] if f not in flt]
    if at:
        i0 = at[0]
        base["group_by"] = gb[:i0] + gb[i0 + 1:]
        base["group_by_tables"] = gbt[:i0] + gbt[i0 + 1:]
    parts = []
    for it in items:
        try:
            ms = [{**m, "formula": _apply_item(m["formula"], it["expression"], m["name"])}
                  if m.get("formula_language") == "dax" and m.get("formula") else m
                  for m in unit.get("measures") or []]
        except CompileError as exc:
            res.coverage = REFUSED
            res.reason = f"calculation item {it['name']!r}: {exc}"
            return res
        r = again(dict(base, measures=ms))
        if not r.sql or r.coverage == REFUSED:
            res.coverage = REFUSED
            res.reason = f"calculation item {it['name']!r}: {r.reason}"
            res.untranslatable = list(r.untranslatable)
            return res
        parts.append((it, r))
    if not at:
        r = parts[0][1]
        r.gotchas.append(f"calculation item {items[0]['name']!r} applied to every measure"
                         + _item_formats(items))
        r.rules_used.append("engine.dax_calculation_item")
        return r
    names, vals = _leaf_names(parts[0][1], dict(base, measures=unit.get("measures") or []))
    out_col = _measure_alias(gb[at[0]])
    blocks = []
    for it, r in parts:
        n_k, n_v = _leaf_names(r, dict(base, measures=unit.get("measures") or []))
        sel = [f"p.{n} AS {names[j]}" for j, n in enumerate(n_k)]
        sel.insert(at[0], f"{_sql_string(chr(39) + it['name'].replace(chr(39), chr(39) * 2) + chr(39), dialect)} AS {out_col}")
        sel += [f"p.{v} AS {v}" if v in n_v else f"NULL AS {v}" for v in vals]
        blocks.append("SELECT " + ", ".join(sel) + "\nFROM   (\n"
                      + "\n".join("    " + ln for ln in r.sql.splitlines()) + "\n) p")
        res.rules_used += [x for x in r.rules_used if x not in res.rules_used]
        res.untranslatable += r.untranslatable
    res.sql = "\nUNION ALL\n".join(blocks)
    res.rules_used.append("engine.dax_calculation_items")
    partial = any(r.coverage == PARTIAL for _it, r in parts)
    for t in unit.get("totals") or []:
        # A total keeping the items' column is the items again over fewer columns; one that
        # does not has no item in context, so each measure is itself (one kept by a filter
        # still applies).
        keep = [g for g in gb if g in set(t.get("group_by") or [])]
        ktabs = [gbt[gb.index(g)] for g in keep]
        entry = {"kind": t.get("kind") or ("subtotal" if keep else "grand_total"),
                 "group_by": keep, "sql": None, "reason": None}
        sub = dict(unit, group_by=keep, group_by_tables=ktabs, totals=None)
        if gb[at[0]] in keep:
            r = _calculation_items(sub, groups, again, rules, dialect)
        else:
            one = items if len(items) == 1 and flt else []
            r = again(dict(sub, filters=base["filters"], measures=[
                {**m, "formula": _apply_item(m["formula"], one[0]["expression"], m["name"])}
                if one and m.get("formula_language") == "dax" and m.get("formula") else m
                for m in unit.get("measures") or []]))
        if r is not None and r.sql and r.coverage != REFUSED:
            entry["sql"] = r.sql
        else:
            entry["reason"] = (r.reason if r is not None else "") or "the total does not compile"
            partial = True
            res.untranslatable.append({"construct": "total row",
                                       "why": f"{entry['kind']} over {keep}: {entry['reason']}"})
        res.totals.append(entry)
    res.coverage = PARTIAL if partial else TRANSLATED
    res.reason = "; ".join([r.reason for _it, r in parts if r.reason]
                           + [f"total {e['kind']} over {e['group_by']}: {e['reason']}"
                              for e in res.totals if e["sql"] is None])
    res.gotchas.append(f"{gb[at[0]]}: one statement per calculation item "
                       f"({', '.join(it['name'] for it, _r in parts)}), each measure with the "
                       f"item's DAX applied" + _item_formats(items))
    for _it, r in parts:
        res.gotchas += [g for g in r.gotchas if g not in res.gotchas]
    return res


def _item_formats(items: list[dict]) -> str:
    """The gotcha's words on the items' format strings: they change how a value is shown,
    never the value, so the statement leaves them out (they stay in bi_facts)."""
    fmt = [f"{it['name']} {it['format_string']}" for it in items if it.get("format_string")]
    return ("; format strings are not applied (they change how a value is shown, not the "
            "value" + (f": {', '.join(fmt)}" if fmt else "") + ")")


def _disconnected_calendars(facts):
    if facts.get("vendor") != "powerbi":
        return None
    linked = {str(edge.get(k, "")).casefold() for edge in facts.get("relationships", [])
              for k in ("from_table", "to_table")}
    roles = {t["logical_name"].casefold(): t for t in facts["tables"] if t.get("logical_name")
             and t["logical_name"].casefold() not in linked and t["name"].casefold() not in linked
             and t.get("storage_mode") == "import" and (t.get("source_lineage") or {}).get("native_sql")}
    if len(roles) < 2:
        return None
    return roles, {u["unit_id"]: u for u in facts.get("usage", []) if u.get("unit_id")}


def _captured(formula, home, bounds, types):
    """Only row predicates over the event table; another CALCULATE could recapture a variable."""
    toks = tokenize(formula)
    i = 0
    rewritten = []
    variables = set()
    while i + 7 < len(toks) and toks[i][1].upper() == "VAR":
        v, eq, agg, lp, col, rp = toks[i + 1:i + 7]
        if (v[0] != "func" or eq[1] != "=" or agg[1].upper() not in ("MIN", "MAX")
                or lp[1] != "(" or col[0] not in ("qualified", "quoted_qualified") or rp[1] != ")"):
            return None
        role = _table_ref(col[1]).casefold()
        if role == home.casefold():
            return None
        i += 7
        plus_day = toks[i:i + 2] == [("op", "+"), ("num", "1")]
        i += 2 if plus_day else 0
        key = (role, _column_ref(col[1]).casefold(), agg[1].upper(), plus_day)
        alias = bounds.setdefault(key, f"__period_bound_{len(bounds)}")
        rewritten.append(f"VAR {v[1]} = [{alias}]")
        variables.add(v[1].casefold())
    if not rewritten or not toks[i:] or toks[i][1].upper() != "RETURN":
        return None
    head, inner = _call_head(toks[i + 1:])
    args = _split_top(inner)
    if head != "CALCULATE" or len(args) != 2:
        return None
    agg, agg_col = _call_head(args[0])
    filt, filtered = _call_head(args[1])
    parts = _split_top(filtered)
    if agg != "DISTINCTCOUNT" or len(agg_col) != 1 or filt != "FILTER" or len(parts) != 2:
        return None
    if len(parts[0]) != 1 or parts[0][0][1].strip("'").replace("''", "'").casefold() != home.casefold():
        return None
    for kind, val in agg_col + parts[1]:
        if kind in ("quoted_qualified", "qualified"):
            if _table_ref(val).casefold() != home.casefold():
                return None
        elif kind == "func":
            if val.casefold() not in variables | {"isblank"}:
                return None
        elif kind not in ("lparen", "rparen", "op", "num"):
            return None
    # Loose DAX date comparisons coerce a blank to day zero. Preserve the original
    # value for ISBLANK and DISTINCTCOUNT; only the two comparison operands are coerced.
    body = list(toks[i:])
    seen = set()
    for n, (kind, op) in enumerate(body):
        if kind != "op" or op in ("&&", "||"):
            continue
        if op not in ("<", "<=", ">", ">=") or not 0 < n < len(body) - 1:
            return None
        left, right = body[n - 1], body[n + 1]
        col, var = (left, right) if left[0] in ("qualified", "quoted_qualified") else (right, left)
        if (col[0] not in ("qualified", "quoted_qualified") or var[0] != "func"
                or var[1].casefold() not in variables or str(types.get(
                    (home.casefold(), _column_ref(col[1]).casefold()), "")).casefold() not in ("date", "datetime")):
            return None
        seen.add(var[1].casefold())
        for pos in (n - 1, n + 1):
            body[pos] = ("bound_operand", f"COALESCE({body[pos][1]}, [__period_zero_date])")
    if seen != variables:
        return None
    return " ".join(rewritten + [_text_of(body)])


def _with_calendar_bounds(unit, model, dialect, *, grand_total=False):
    idx = model.get("disconnected_bounds")
    native = unit.get("native_source")
    if not idx or not native or dialect not in ("duckdb", "snowflake"):
        return None
    roles, usages = idx
    usage = usages.get(unit.get("unit_id"))
    home = native["logical"]
    if not usage or home.casefold() not in roles or any(unit.get(k) for k in
            ("sort", "top_n", "visual_matrix", "variant_of", "parameters")):
        return None
    if any(t.get("group_by") or t.get("kind") != "grand_total" for t in unit.get("totals") or []):
        return None
    bounds, formulas = {}, {}
    def expand(name, formula, trail):
        if name in formulas:
            return True
        if name in trail or not formula:
            return False
        parsed = tokenize(formula)
        kind, inner = _call_head(parsed)
        if kind == "DIVIDE":
            args = _split_top(inner)
            if len(args) != 2 or not all(len(a) == 1 and a[0][0] == "col" for a in args):
                return False
            for a in args:
                ref = _column_ref(a[0][1]).casefold()
                if not expand(ref, model["measures"].get(ref), trail | {name}):
                    return False
            formulas[name] = formula
        else:
            transformed = _captured(formula, home, bounds, model["types"])
            if not transformed:
                return False
            formulas[name] = transformed
        return True
    try:
        for m in unit["measures"]:
            if m.get("formula_language") != "dax" or not expand(m["name"].casefold(), m.get("formula"), set()):
                return None
    except CompileError:
        return None
    date_roles = {role for role, _, _, _ in bounds}
    if len(date_roles) != 1 or not date_roles <= roles.keys():
        return None
    role = date_roles.pop()
    dates = roles[role]
    ds = dates["source_lineage"]
    cols = {c["name"].casefold(): c["column"] for c in ds.get("native_columns") or [] if c.get("name") and c.get("column")}
    types = {c["name"].casefold(): str(c["data_type"]).casefold() for c in dates["columns"]}
    emitted = {k.casefold() for k in native["columns"]} | {v.casefold() for v in native["columns"].values()}
    if (set(bounds.values()) | {"__period_zero_date"}).intersection(emitted | set(model["measures"])):
        return None
    exprs, groups = ["DATE '1899-12-30' AS __period_zero_date"], []
    extra = {"__period_zero_date": "__period_zero_date"}
    for (_, col, agg, plus_day), alias in bounds.items():
        if col not in cols or types.get(col) not in ("datetime", "date"):
            return None
        sql = f"{agg}(d.{_ident(cols[col])})"
        if plus_day:
            sql = f"COALESCE({sql}, DATE '1899-12-30') + INTERVAL '1 day'"
        exprs.append(f"{sql} AS {alias}")
        extra[alias] = alias
    # Use the reader's logical role: A2 can give both native projections one physical name.
    raw_groups = [] if grand_total else usage.get("columns", [])
    group_roles = [] if grand_total else usage.get("column_tables", [])
    if len(raw_groups) != len(group_roles) or len(raw_groups) != len(unit.get("group_by", [])):
        return None
    for name, owner, source in zip(raw_groups, group_roles, unit["group_by"]):
        if str(owner).casefold() == home.casefold():
            continue
        col = name.casefold()
        if str(owner).casefold() != role or col not in cols or source.casefold() in emitted:
            return None
        expr = f"d.{_ident(cols[col])}"
        if types.get(col) == "string":
            groups.append(f"LOWER(RTRIM({expr}))")
            expr = f"MIN({expr})"
        else:
            groups.append(expr)
        exprs.append(f"{expr} AS {_ident(source)}")
        extra[source] = source
    predicates = []
    for f in usage.get("filters", []):
        col = str(f.get("column") or "").casefold()
        if (str(f.get("table") or "").casefold() != role or col not in cols
                or types.get(col) != "string" or f.get("op") != "in"
                or f.get("stage") != "dimension"):
            return None
        values = f["value"] if isinstance(f.get("value"), list) else [f.get("value")]
        if not values or not all(isinstance(v, str) and v.rstrip() for v in values):
            return None
        choices = ", ".join(f"LOWER(RTRIM({_quote(v, dialect)}))" for v in values)
        predicates.append(f"LOWER(RTRIM(d.{_ident(cols[col])})) IN ({choices})")
    # The compiler can be called again for variants. Do not drop a new filter carried
    # by the unit unless it is one of the exact selections already read off the calendar.
    selections = {(str(f["column"]).casefold(), f["op"], repr(f["value"]))
                  for f in usage.get("filters", [])}
    if any((str(f.get("column")).casefold(), f.get("op"), repr(f.get("value"))) not in selections
           for f in unit.get("filters", [])):
        return None
    date_sql = ds["native_sql"].strip().rstrip(";")
    period = "SELECT " + ", ".join(exprs) + f" FROM (\n{date_sql}\n) d"
    if predicates:
        period += " WHERE " + " AND ".join(predicates)
    if groups:
        period += " GROUP BY " + ", ".join(groups)
    fact = native["sql"].strip().rstrip(";")
    joined = f"SELECT f.*, reporting_bounds.* FROM (\n{fact}\n) f CROSS JOIN (\n{period}\n) reporting_bounds"
    new_unit = {**unit, "native_source": {**native, "sql": joined, "columns": {**native["columns"], **extra}},
                "filters": [], "totals": [], "measures": [{**m, "formula": formulas[m["name"].casefold()]} for m in unit["measures"]]}
    return new_unit, {**model, "measures": {**model["measures"], **formulas}, "disconnected_bounds": None}


class _UnsupportedRange(Exception):
    pass


def _range_require(condition):
    if not condition:
        raise _UnsupportedRange


def _range_call(tokens, name, arity):
    kind, inner = _call_head(tokens)
    args = _split_top(inner)
    _range_require(kind == name and len(args) == arity)
    return args


def _range_one(tokens, kinds):
    _range_require(len(tokens) == 1 and tokens[0][0] in kinds)
    return tokens[0][1]


def _range_role(tokens):
    value = _range_one(tokens, ('str', 'func'))
    _range_require(not value.startswith('"'))
    return value.strip("'").replace("''", "'").casefold()


def _range_field(tokens):
    t = _range_one(tokens, ('qualified', 'quoted_qualified'))
    return _table_ref(t).casefold(), _column_ref(t).casefold()


def _range_var_block(tokens):
    declarations = {}
    i = 0
    while i < len(tokens) and tokens[i][1].upper() == 'VAR':
        _range_require(i + 3 < len(tokens) and tokens[i + 1][0] == 'func' and tokens[i + 2][1] == '=')
        name = tokens[i + 1][1].casefold()
        depth = 0
        j = i + 3
        while j < len(tokens):
            k, v = tokens[j]
            if not depth and k == 'func' and v.upper() in ('VAR', 'RETURN'):
                break
            depth += (k == 'lparen') - (k == 'rparen')
            j += 1
        _range_require(name not in declarations and depth == 0 and j > i + 3)
        declarations[name] = tokens[i + 3:j]
        i = j
    if declarations:
        _range_require(i < len(tokens) and tokens[i][1].upper() == 'RETURN')
        i += 1
    return declarations, tokens[i:]


def _range_distinct(expr):
    # DISTINCTCOUNT includes a real blank member and returns BLANK on an empty set.
    return f'COUNT(DISTINCT {expr}) + MAX(CASE WHEN {expr} IS NULL THEN 1 ELSE 0 END)'


class _RangeBindings:
    def __init__(self, roles, model, dialect):
        self.roles, self.types, self.dialect = roles, model['types'], dialect

    def column(self, ref, alias, allowed):
        table, name = ref
        _range_require(table in self.roles and self.types.get(ref, '').casefold() in allowed)
        cols = self.roles[table]['source_lineage']['native_columns']
        physical = [c['column'] for c in cols if c['name'].casefold() == name]
        _range_require(len(physical) == 1)
        return alias + '.' + _ident(physical[0])

    def source(self, name):
        return self.roles[name]['source_lineage']['native_sql'].strip().rstrip(';')


_RANGE_DATE = ('datetime', 'date')
_RANGE_NUMBER = ('int64', 'integer', 'double', 'decimal')
_RANGE_TEXT = ('string', 'text')


def _range_scalar(tokens, names, rules, dialect):
    # Row-only Boolean condition; never admit an implicit aggregation/context transition.
    for kind, value in tokens:
        if kind == 'func':
            _range_require(value.casefold() in names or value.upper() in ('IF', 'ISBLANK', 'NOT'))
        else:
            _range_require(kind in ('op', 'lparen', 'rparen', 'comma', 'num', 'str'))
            if kind == 'op':
                _range_require(value in ('=', '==', '<>', '>=', '<=', '>', '<', '&&', '||'))
    p = _Parser(tokens, rules, 'dax', 'row_data', dialect)
    p.vars = [names]
    return p.parse()


def _range_age_sql(end, start):
    # INT rounds a negative fractional day down. Count midnight boundaries, then
    # discount a crossing when the ending time of day is earlier.
    origin = "CAST('1899-12-30' AS TIMESTAMP)"
    a = f'COALESCE({start}, {origin})'
    b = f'COALESCE({end}, {origin})'
    return (f"(DATEDIFF('day', {a}, {b}) - CASE WHEN CAST(CAST({b} AS TIMESTAMP) AS TIME) "
            f"< CAST(CAST({a} AS TIMESTAMP) AS TIME) THEN 1 ELSE 0 END)")


def _range_range_plan(tokens, bind, home, rules):
    captured, outer = _range_var_block(tokens)
    _range_require(len(captured) == 1)
    dayvar, capture = next(iter(captured.items()))
    day = _range_field(_range_call(capture, 'MAX', 1)[0])
    _range_require(day[0] != home)
    bind.column(day, 'd', _RANGE_DATE)
    member, iterator = _range_call(outer, 'SUMX', 2)
    band = _range_role(member)
    _range_require(band in bind.roles and band not in (home, day[0]))
    variables, body = _range_var_block(iterator)
    base, filterarg = _range_call(body, 'CALCULATE', 2)
    measure = _column_ref(_range_one(base, ('col',))).casefold()
    members, condition = _range_call(filterarg, 'FILTER', 2)
    due = _range_field(_range_call(members, 'VALUES', 1)[0])
    _range_require(due[0] == home)
    bindings = {dayvar: 'i.close_at'}
    for name, value in variables.items():
        _range_require(name not in bindings)
        if len(value) == 1:
            ref = _range_field(value)
            _range_require(ref[0] == band)
            bindings[name] = bind.column(ref, 'b', _RANGE_NUMBER)
        else:
            _range_require(len(value) == 3 and value[1] == ('op', '=') and value[2][0] == 'str'
                    and value[2][1].startswith('"'))
            ref = _range_field(value[:1])
            _range_require(ref[0] == band)
            label = bind.column(ref, 'b', _RANGE_TEXT)
            literal = _quote(value[2][1][1:-1].replace('""', '"'), bind.dialect)
            bindings[name] = f"(LOWER(RTRIM(COALESCE({label}, ''))) = LOWER(RTRIM({literal})))"
    detailvars, predicate = _range_var_block(condition)
    due_vars = set()
    for name, expr in detailvars.items():
        _range_require(name not in bindings)
        if len(expr) == 1:
            _range_require(_range_field(expr) == due)
            bindings[name] = 'i.due_at'
            due_vars.add(name)
        else:
            delta = _range_call(expr, 'INT', 1)[0]
            _range_require(len(delta) == 3 and delta[0][1].casefold() == dayvar
                    and delta[1] == ('op', '-') and delta[2][1].casefold() in due_vars)
            bindings[name] = _range_age_sql('i.close_at', 'i.due_at')
    return day, band, due, measure, _range_scalar(predicate, bindings, rules, bind.dialect)


def _range_stock_plan(formula, bind, home, day, capture_predicate):
    bounds = {}
    # Reuse the period compiler's grammar and date/blank checks. Its predicate
    # operates on a fact row plus an already captured calendar bound.
    transformed = capture_predicate(formula, home, bounds, bind.types)
    _range_require(transformed and len(bounds) == 1)
    (date_role, date_col, agg, nextday), alias = next(iter(bounds.items()))
    _range_require((date_role, date_col) == day and agg == 'MAX')
    bindings, expr = _range_var_block(tokenize(transformed))
    _range_require(len(bindings) == 1)
    variable, arg = next(iter(bindings.items()))
    _range_require(_column_ref(_range_one(arg, ('col',))).casefold() == alias.casefold())
    count, flt = _range_call(expr, 'CALCULATE', 2)
    key = _range_field(_range_call(count, 'DISTINCTCOUNT', 1)[0])
    _range_require(key[0] == home)
    rows, cond = _range_call(flt, 'FILTER', 2)
    _range_require(_range_role(rows) == home)
    # _captured emits only parenthesized comparisons, ISBLANK and two-argument
    # COALESCE with the model's day zero. Bind each leaf without interpolating DAX.
    values = []
    for k, v in cond:
        if k in ('quoted_qualified', 'qualified'):
            ref = _range_field([(k, v)])
            _range_require(ref[0] == home)
            values.append(bind.column(ref, 'f', _RANGE_DATE))
        elif k == 'func' and v.casefold() == variable:
            values.append("(COALESCE(c.close_at, DATE '1899-12-30') + INTERVAL '1 day')" if nextday else 'c.close_at')
        elif k == 'col' and _column_ref(v) == '__period_zero_date':
            values.append("DATE '1899-12-30'")
        elif k == 'func' and v.upper() in ('ISBLANK', 'COALESCE'):
            values.append('isblank' if v.upper() == 'ISBLANK' else 'COALESCE')
        else:
            _range_require(v in ('(', ')', ',', '&&', '||', '<', '<=', '>', '>='))
            values.append({'&&':'AND', '||':'OR'}.get(v, v))
    sql = re.sub(r'isblank \( (f\.(?:"(?:[^"]|"")*"|\w+)) \)', r'(\1 IS NULL)', ' '.join(values))
    _range_require('isblank' not in sql)
    return bind.column(key, 'f', _RANGE_NUMBER + _RANGE_DATE), sql


def _range_inventory(unit, model, rules, dialect, capture, *, total=False):
    """Plan a range iterator at one visual grain, or decline unsupported contexts."""
    idx = model.get('disconnected_bounds')
    native = unit.get('native_source')
    if not idx or not native or dialect not in ('snowflake', 'duckdb'):
        return None
    roles, usages = idx
    usage = usages.get(unit.get('unit_id'))
    if not usage or any(unit.get(k) for k in ('sort', 'top_n', 'visual_matrix', 'variant_of', 'parameters')):
        return None
    home = native['logical'].casefold()
    formulas = model['measures']
    if home not in roles or native.get('sql', '').strip() != roles[home]['source_lineage']['native_sql'].strip() or not any('sumx' in f.casefold() for f in formulas.values()):
        return None
    bind = _RangeBindings(roles, model, dialect)
    if any('__bi_rng_' in bind.source(name).casefold() for name in roles):
        return None
    try:
        repo = unit['measures']
        _range_require(all(m.get('formula_language') == 'dax' and m.get('formula') == formulas.get(m['name'].casefold()) for m in repo))
        # Discover the iterator first so all denominator references can be checked.
        involved = {}
        def collect(name, path):
            _range_require(name in formulas and name not in path)
            if name in involved:
                return
            toks = tokenize(formulas[name])
            kind, inner = _call_head(toks)
            involved[name] = toks
            if kind in ('COALESCE', 'DIVIDE'):
                for a in _split_top(inner):
                    if len(a) == 1 and a[0][0] == 'col':
                        collect(_column_ref(a[0][1]).casefold(), path | {name})
        for m in repo:
            collect(m['name'].casefold(), set())
        iterator_names = [n for n, t in involved.items() if any(v.upper() == 'SUMX' for _, v in t)]
        _range_require(len(iterator_names) == 1)
        day, band, due, base, predicate = _range_range_plan(involved[iterator_names[0]], bind, home, rules)
        _range_require(base in formulas)
        fact_id, eligible = _range_stock_plan(formulas[base], bind, home, day, capture)
        populations = {'population': _range_distinct('item_id')}

        def result_expr(name, trail=()):
            _range_require(name not in trail)
            if name == base:
                return 'den.population'
            if name == iterator_names[0]:
                return 'n.hits'
            t = involved[name]
            kind, body=_call_head(t)
            args = _split_top(body)
            _range_require(kind in ('COALESCE', 'DIVIDE') and len(args) == 2)
            if kind == 'COALESCE' and _call_head(args[0])[0] == 'CALCULATE':
                _range_require(args[1] == [('num', '0')])
                stock, flt = _range_call(args[0], 'CALCULATE', 2)
                _range_require(_column_ref(_range_one(stock, ('col',))).casefold() == base)
                keep = _range_call(flt, 'KEEPFILTERS', 1)[0]
                field = _range_field(_range_call(keep, 'ISBLANK', 1)[0])
                _range_require(field == due and f'{home}[{due[1]}]' not in model['row_formulas']
                               and base not in model['row_formulas'])
                # Count distinct keys in the eligible inventory before joining ranges.
                # A real blank key contributes once, including in a group with no band hits.
                populations['missing_date'] = (
                    'COUNT(DISTINCT CASE WHEN due_at IS NULL THEN item_id END) + '
                    'MAX(CASE WHEN due_at IS NULL AND item_id IS NULL THEN 1 ELSE 0 END)')
                return 'COALESCE(den.missing_date, 0)'
            left = result_expr(_column_ref(_range_one(args[0], ('col',))).casefold(), trail+(name,))
            if kind == 'COALESCE':
                _range_require(args[1] == [('num', '0')])
                return f'COALESCE({left}, 0)'
            right = result_expr(_column_ref(_range_one(args[1], ('col',))).casefold(), trail+(name,))
            return f'({left} / NULLIF({right}, 0))'
        measures = [result_expr(m['name'].casefold()) for m in repo]
        groups = [] if total else usage.get('columns', [])
        owners = [] if total else usage.get('column_tables', [])
        _range_require(len(groups) == len(owners) == len(unit.get('group_by') or []) <= 1)
        axis = str(owners[0]).casefold() if groups else None
        _range_require(not groups or axis in (band, day[0], home))
        # Only filters with known logical ownership may be pushed into each source.
        filters = {name:[] for name in (day[0], band, home)}
        allowed = set()
        for f in usage.get('filters', []):
            owner = str(f.get('table', '')).casefold()
            _range_require(owner in filters and f.get('stage') == 'dimension' and f.get('op') == 'in')
            name = f['column'].casefold()
            source = bind.column((owner, name), 's', _RANGE_TEXT)
            choices = f['value'] if isinstance(f['value'], list) else [f['value']]
            _range_require(choices and all(isinstance(v, str) and v.rstrip() for v in choices))
            values = ', '.join(f'LOWER(RTRIM({_quote(v, dialect)}))' for v in choices)
            filters[owner].append(f'LOWER(RTRIM({source})) IN ({values})')
            allowed.add((name, 'in', repr(f['value'])))
        _range_require(all((str(f.get('column')).casefold(), f.get('op'), repr(f.get('value'))) in allowed
                    for f in (unit.get('filters') or [])+(unit.get('disconnected_filters') or [])))
        _range_require(all(t.get('kind') == 'grand_total' and not t.get('group_by') for t in unit.get('totals') or []))
        def source(_range_role):
            sql = f'SELECT s.* FROM (\n{bind.source(_range_role)}\n) s'
            return sql+(' WHERE '+' AND '.join(filters[_range_role]) if filters[_range_role] else '')
        axis_ref = (axis, groups[0].casefold()) if groups else None
        def group(_range_role, alias):
            return 'LOWER(RTRIM('+bind.column(axis_ref, alias, _RANGE_TEXT)+'))' if _range_role == axis and groups else '0'
        date = bind.column(day, 'd', _RANGE_DATE)
        calendar = f'SELECT {group(day[0], "d")} AS cg, MAX({date}) AS close_at FROM ({source(day[0])}) d'
        if axis == day[0]:
            calendar+=' GROUP BY 1'
        bands = f'SELECT src.*, ROW_NUMBER() OVER (ORDER BY NULL) AS "_bi_band_row" FROM ({source(band)}) src'
        _range_require(all(c['column'].casefold() != '_bi_band_row' for c in roles[band]['source_lineage']['native_columns']))
        due_at = bind.column(due, 'f', _RANGE_DATE)
        inventory = (f'SELECT c.cg, c.close_at, {group(home, "f")} AS fg, {fact_id} AS item_id, {due_at} AS due_at '
                   f'FROM __bi_rng_calendar c CROSS JOIN __bi_rng_facts f WHERE {eligible}')
        bucket = group(band, 'b')
        counts = (f'SELECT i.cg, i.fg, {bucket} AS bg, b."_bi_band_row", {_range_distinct("i.item_id")} AS counted '
                f'FROM __bi_rng_inventory i JOIN __bi_rng_bands b ON {predicate} GROUP BY 1,2,3,4')
        if axis:
            label = bind.column(axis_ref, 's', _RANGE_TEXT)
            domain = f'SELECT LOWER(RTRIM({label})) AS grp, MIN({label}) AS label FROM ({source(axis)}) s GROUP BY 1'
        else:
            domain = 'SELECT 0 AS grp'
        key = {day[0]:'cg', home:'fg', band:'bg', None:'cg'}[axis]
        aliases = _unique_aliases(unit)
        cols = [f'g.label AS {_ident(unit["group_by"][0])}'] if axis else []
        cols.extend(f'{v} AS {aliases.get(m["name"], _measure_alias(m["name"]))}' for v, m in zip(measures, repo))
        denkey = key if axis != band else '0'
        population_columns = ', '.join(f'{value} AS {alias}' for alias, value in populations.items())
        sql = (f'WITH __bi_rng_calendar AS ({calendar}), __bi_rng_facts AS ({source(home)}), __bi_rng_bands AS ({bands}), '
             f'__bi_rng_inventory AS ({inventory}), __bi_rng_per_range AS ({counts}), __bi_rng_hits AS (SELECT {key} AS grp, SUM(counted) AS hits '
             f'FROM __bi_rng_per_range GROUP BY 1), __bi_rng_den AS (SELECT {denkey} AS grp, {population_columns} '
             f'FROM __bi_rng_inventory GROUP BY 1) SELECT {", ".join(cols)} FROM ({domain}) g '
             'LEFT JOIN __bi_rng_hits n ON g.grp IS NOT DISTINCT FROM n.grp '
             f'LEFT JOIN __bi_rng_den den ON {"TRUE" if axis == band else "g.grp IS NOT DISTINCT FROM den.grp"}')
        if axis and unit.get('blank_rows') == 'hidden':
            sql+=' WHERE '+' OR '.join(f'({v}) IS NOT NULL' for v in measures)
        return Result(sql=sql, coverage=TRANSLATED)
    except (CompileError, _UnsupportedRange):
        return None


class FormulaCompiler:
    """The compile part of the reader socket (`sockets.BIReader`), shared by the built-in
    readers. A reader mixes it in and declares its `languages`; A3 calls `prepare` once per
    model and `compile_unit` once per unit, and the A3b gate calls `compile_unit` with no model
    on each regression case."""

    compiler_rules = RULES
    compiler_corpus = CORPUS

    def prepare(self, facts: dict) -> dict:
        """What compiling a unit of this ONE model needs: names are looked up only within the
        model that declares them."""
        cols_of = {t["name"]: {(c["source_column"] or c["name"]).lower() for c in t["columns"]}
                   for t in facts["tables"]}
        # Every DAX measure's formula, so a measure that references another is compiled from
        # it.
        measure_formulas = {m["name"].lower(): m["formula"] for m in facts["measures"]
                            if m.get("formula") and m.get("formula_language") == "dax"}
        # A measure named with a trailing or leading space (`[Margin (%) LFL ]`) is referenced
        # with it, but a reference is read without it (`_column_ref`): it is found under the
        # trimmed name too, where no other measure has that name.
        for k, f in list(measure_formulas.items()):
            measure_formulas.setdefault(k.strip(), f)
        # TABLEAU: a calc references other calcs (and dimension calcs) by name too, so they
        # are inlined the same way. And a TABLEAU PARAMETER (`[Parameters].[X]`) is fixed to
        # its DECLARED DEFAULT — trap 4: the branch the dashboard shows when nobody touches
        # the control — and every object compiled through one says so in a gotcha.
        tp = _tparams.Params(facts)
        interactions = list(facts.get("interactions") or [])
        for k, f in tp.inline_index().items():
            measure_formulas.setdefault(k, f)
        # A DAX CALCULATED COLUMN is an expression over its own row, not a warehouse column:
        # a unit grouping or filtering by it, and a measure aggregating it, compile its
        # formula. Keyed by `table[column]` (how DAX names it) and, where no plain column or
        # measure takes the bare name and no other table's calculated column shares it, by
        # the bare name too.
        plain = {(c.get("source_column") or c["name"]).lower() for t in facts["tables"]
                 for c in t["columns"] if not c.get("is_calculated")}
        bare: dict[str, set[str]] = {}
        row_formulas: set[str] = set()
        for t in facts["tables"]:
            for c in t["columns"]:
                if not (c.get("is_calculated") and c.get("formula")
                        and c.get("formula_language") == "dax"):
                    continue
                for tn in {str(t.get("logical_name") or ""), str(t["name"])} - {""}:
                    key = f"{tn.lower()}[{c['name'].lower()}]"
                    measure_formulas.setdefault(key, c["formula"])
                    row_formulas.add(key)
                bare.setdefault(c["name"].lower(), set()).add(c["formula"])
        for k, formulas in bare.items():
            if len(formulas) == 1 and k not in plain and k not in measure_formulas:
                measure_formulas[k] = next(iter(formulas))
                row_formulas.add(k)
        # Each column's data type, by every name its table goes by: text is compared as the
        # model holds it, and a date set is read only over a date column.
        types: dict[tuple[str, str], str] = {}
        for t in facts["tables"]:
            names = {str(t.get("logical_name") or ""), str(t["name"]), _bare(t["name"])} - {""}
            for c in t["columns"]:
                if not c.get("data_type"):
                    continue
                for tn in names:
                    for cn in {c["name"], c.get("source_column") or c["name"]}:
                        types.setdefault((tn.lower(), str(cn).lower()), str(c["data_type"]))
        # Model table (lower) -> the warehouse table it reads, so a measure naming a column of
        # another table is refused instead of being read off this statement's table.
        table_of = {str(t.get("logical_name") or t["name"]).lower(): t["name"]
                    for t in facts["tables"]}
        # A `formula_language: sql` measure (the core's own language) is PLACED in its model by
        # ROLE (lib/declared): two roles over one table are two joins, and a name the formula
        # uses is expanded to what it stands for. No other language reads it.
        declared = (_declared.Model.of(facts)
                    if any(m.get("formula_language") == "sql" for m in facts["measures"])
                    else None)
        # Every relationship of the model on warehouse tables: a measure may read a column of
        # a table its unit does not (a CALCULATE filter on a dimension's column).
        graph = [{**r, "from_table": table_of.get(str(r.get("from_table") or "").lower(),
                                                  r.get("from_table")),
                  "to_table": table_of.get(str(r.get("to_table") or "").lower(),
                                           r.get("to_table"))}
                 for r in _bi_models.edges_on_source_columns(facts.get("relationships") or [],
                                                             facts["tables"])
                 if r.get("from_table") and r.get("to_table")]
        # A model whose formulas are DAX compares text as DAX does: without case, and a
        # column's value without its trailing spaces (seen live). Decided from the model's
        # own language, never from which tool it came from.
        text_key = any(m.get("formula_language") == "dax" for m in facts["measures"]) or any(
            c.get("formula_language") == "dax" for t in facts["tables"] for c in t["columns"])
        # A table the reader gave a statement of its own (`source_lineage.statement`), by its
        # name; and each column a formula names otherwise than its table reads it.
        statements = {t["name"]: (t.get("source_lineage") or {})["statement"]
                      for t in facts["tables"]
                      if (t.get("source_lineage") or {}).get("statement")}
        renames: dict[tuple[str, str], str] = {}
        for t in facts["tables"]:
            for c in t["columns"]:
                src = c.get("source_column")
                if src and not c.get("is_calculated") and str(src).lower() != str(
                        c["name"]).lower():
                    renames[(_bare(t["name"]), str(c["name"]).lower())] = str(src)
        # The labels a view shows for a column's values (aliases), by (table, column) and by
        # the bare column where one table holds it.
        labels: dict[tuple[str, str], list[dict]] = {}
        for t in facts["tables"]:
            for c in t["columns"]:
                if c.get("value_labels"):
                    for tn in {str(t.get("logical_name") or ""), str(t["name"]), ""} - {None}:
                        for cn in {c["name"], c.get("source_column") or c["name"]}:
                            labels.setdefault((tn.lower(), str(cn).lower()),
                                              c["value_labels"])
        # Calculation groups by every name their table goes by: the column naming the items
        # and each item's DAX (`_calculation_items`).
        calc_groups: dict[str, dict] = {}
        for t in facts["tables"]:
            cg = t.get("calculation_group")
            if cg:
                for key in {str(t.get("logical_name") or ""), str(t["name"]),
                            _bare(t["name"])} - {""}:
                    calc_groups[key.lower()] = {"column": str(cg["column"]).lower(),
                                                "items": list(cg.get("items") or []),
                                                "precedence": cg.get("precedence")}
        # A table whose rows the file fixes and no relationship reaches: a parameter, read
        # off its rows per unit (`fixedtables`).
        from metrics_agent.plugs.readers import fixedtables as _fixed  # noqa: PLC0415
        fixed = _fixed.index(facts, facts.get("relationships") or [])
        return {"disconnected_bounds": _disconnected_calendars(facts), "columns": cols_of, "measures": measure_formulas, "params": tp,
                "calc_groups": calc_groups, "fixed": fixed, "interactions": interactions,
                "labels": labels,
                "table_of": table_of, "declared": declared, "graph": graph,
                "types": types, "row_formulas": row_formulas, "text_key": text_key,
                "statements": statements, "renames": renames,
                # Tables read from the source on every query (DirectQuery): there the source
                # compares and groups text, with case and trailing spaces.
                "source_compared": {str(t["name"]).lower() for t in facts["tables"]
                                    if t.get("storage_mode") == "directquery"}}

    def compile_unit(self, unit: dict, rules, dialect: str, *, model: dict | None = None,
                     columns: dict[str, set[str]] | None = None,
                     logical: dict[str, str] | None = None,
                     table_of: dict[str, str] | None = None,
                     types: dict[tuple[str, str], str] | None = None) -> Compiled:
        if model is None:
            return compile_unit(unit, rules, dialect, columns=columns, logical=logical,
                                table_of=table_of, types=types)
        ranged = _range_inventory(unit, model, rules, dialect, _captured)
        if ranged is not None:
            if unit.get("totals"):
                whole = dict(unit, group_by=[], group_by_tables=[], totals=[])
                total = _range_inventory(whole, model, rules, dialect, _captured, total=True)
                if total is None:
                    return compile_unit(unit, rules, dialect, columns=columns, logical=logical,
                                        table_of=table_of, types=types)
                ranged.totals = [{"kind":"grand_total", "group_by":[], "sql":total.sql, "reason":None}]
            return ranged
        captured = _with_calendar_bounds(unit, model, dialect)
        if captured is not None:
            def compile_bounds(pair):
                bound_unit, bound_model = pair
                return self.compile_unit(bound_unit, rules, dialect, model=bound_model, columns=columns,
                                         logical=logical, table_of=table_of, types=types)
            result = compile_bounds(captured)
            if result.sql and unit.get("totals"):
                # An interval across quarters must capture its boundaries at the total grain.
                whole = dict(unit, group_by=[], group_by_tables=[], totals=[])
                pair = _with_calendar_bounds(whole, model, dialect, grand_total=True)
                if pair is not None:
                    total = compile_bounds(pair)
                    result.totals = [{"kind": "grand_total", "group_by": [], "sql": total.sql or None,
                                      "reason": total.reason or None}]
                    if not total.sql:
                        result.coverage = PARTIAL
            return result
        tp = model["params"]
        model_measures = list(unit["measures"])
        # A filter's own expression (a condition, a Top N's ranking) names parameters too, and
        # a Top N's count may be one (`n_parameter`, already its current value).
        exprs = [str(v.get(k)) for f in unit.get("filters") or []
                 for v in [f.get("value")] if isinstance(v, dict)
                 for k in ("expression", "by") if v.get(k)]
        used = sorted(set(tp.used([m.get("formula") or "" for m in unit["measures"]] + exprs))
                      | {str(f["value"]["n_parameter"]) for f in unit.get("filters") or []
                         if isinstance(f.get("value"), dict)
                         and f["value"].get("n_parameter") in tp.default})

        def fixed(f: dict) -> dict:
            v = f.get("value")
            if not isinstance(v, dict) or not any(v.get(k) for k in ("expression", "by")):
                return f
            return {**f, "value": {**v, **{k: tp.fix(v[k]) for k in ("expression", "by")
                                           if v.get(k)}}}
        unit = {**unit, "measures": [{**m, "formula": tp.fix(m.get("formula"))}
                                     for m in unit["measures"]],
                "filters": [fixed(f) for f in unit.get("filters") or []]}
        labels = model.get("labels") or {}
        if labels:
            gbt = list(unit.get("group_by_tables") or [])
            shown = {}
            for i, g in enumerate(unit.get("group_by") or []):
                t = str(gbt[i] if i < len(gbt) and gbt[i] else "").lower()
                hit = labels.get((t, str(g).lower())) or labels.get(("", str(g).lower()))
                if hit:
                    shown[str(g).lower()] = hit
            if shown:
                unit["member_labels"] = shown
        if model.get("fixed"):
            from metrics_agent.plugs.readers import fixedtables as _fixed  # noqa: PLC0415
            done = _fixed.compile_with_fixed(
                unit, model, lambda u, m: self.compile_unit(
                    u, rules, dialect, model=m, columns=columns, logical=logical,
                    table_of=table_of, types=types), dialect)
            if done is not None:
                return done
        if model.get("calc_groups"):
            expanded = _calculation_items(unit, model["calc_groups"], lambda u: self.compile_unit(
                u, rules, dialect, model=model, columns=columns, logical=logical,
                table_of=table_of, types=types), rules, dialect)
            if expanded is not None:
                return expanded
        res = compile_unit(unit, rules, dialect, columns=model["columns"],
                           measures=model["measures"], table_of=model["table_of"],
                           model=model.get("declared"), model_graph=model.get("graph"),
                           types=model.get("types"), row_formulas=model.get("row_formulas"),
                           text_key=("source" if any(
                               str(t).lower() in (model.get("source_compared") or set())
                               for t in unit.get("warehouse_tables") or [])
                               else bool(model.get("text_key"))),
                           renames=model.get("renames"), table_sql=model.get("statements"))
        if res.coverage == REFUSED or not res.sql:
            return res
        # A partial result names its own gaps (`compile_unit`); they are kept as they are. The
        # old rescan of the formulas for a fixed token list replaced nothing it could name with
        # an EMPTY list, which is how a partial unit reached its candidate saying nothing.
        if tp.viewer and tp.viewer_used(
                [m.get("formula") or "" for m in model_measures] + exprs
                + [f"[{g}]" for g in unit.get("group_by") or []]
                + [f"[{f.get('column')}]" for f in unit.get("filters") or []
                   if f.get("column")]):
            res.gotchas.append(
                f"Compiled for the run's viewer ({tp.viewer.get('source') or 'viewer.json'}): "
                f"its domain and group tests return what this identity sees; another viewer "
                f"sees other rows.")
        if used:
            res.gotchas.append(
                "Tableau parameter(s) fixed at their DECLARED DEFAULT: "
                + ", ".join(f"[{p}] = {tp.value.get(p, tp.default.get(p))}" for p in used)
                + ". On the dashboard a user can change them; this statement is the default "
                  "view only.")
        # A SET OR PARAMETER AN ACTION CHANGES (`bi_facts.interactions`): the statement is
        # for the state the file saved; the dashboard's follows the viewer's selection.
        text = " ".join([m.get("formula") or "" for m in model_measures] + exprs
                        + [f"[{g}]" for g in unit.get("group_by") or []]
                        + [f"[{f.get('column')}]" for f in unit.get("filters") or []
                           if f.get("column")]).lower()
        for act in model.get("interactions") or []:
            hit = (act["target"] in used if act["kind"] == "parameter_action"
                   else f"[{str(act['target']).lower()}]" in text)
            if hit:
                what = ("set" if act["kind"] == "set_action" else "parameter")
                src = (f" from {', '.join(act['sources'])}" if act.get("sources") else "")
                res.gotchas.append(
                    f"The {what} [{act['target']}] is changed by an action"
                    f"{(' (' + act['activation'] + src + ')') if act.get('activation') else src}"
                    f": compiled for the {'members' if what == 'set' else 'value'} the "
                    f"workbook saved; on the dashboard it follows the viewer's selection.")
        return res


# The sibling modules' names, imported after this module's own definitions: the modules
# call each other, and a name is looked up only when a function runs.
from .parser import (  # noqa: E402
    _Parser,
    _column_ref,
    _sql_string,
    _quote,
    _table_ref,
    tokenize,
)
from .expressions import (  # noqa: E402
    _call_args,
    _call_head,
    _split_top,
)
from .statements import (  # noqa: E402
    _unique_aliases,
    _ident,
    _leaf_names,
    _measure_alias,
    _text_of,
)
from .units import (  # noqa: E402
    compile_unit,
)
from .joins import (  # noqa: E402
    _bare,
)
