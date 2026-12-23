"""Deterministic fixtures and probes for the Phase A capture."""
from calendar import month_name
import json
import re

UNFILTERED_COUNT_SQL = re.compile(
    r'(?is)^\s*select\s+(count\(\s*\*\s*\))(?:\s+(?:as\s+)?(?:"[^"]+"|\w+))?\s+from\s+[^\s;]+\s*;?\s*$')

TABLES = {
    "projects": ("Recorded Jobs", "project_id"),
    "material_orders": ("Material Orders", "order_id"),
    "work_logs": ("Crew Work Logs", "log_id"),
}
COUNTS = {
    "projects": ("Total Jobs", "The number of projects Fixit has recorded."),
    "material_orders": ("Total Material Orders", "The number of material orders Fixit has recorded."),
    "work_logs": ("Total Work Logs", "The number of work logs Fixit has recorded."),
}
MEASURES = {
    "gross_margin": ("Gross Margin", "projects", "Contract value less labour and material costs for jobs that were not cancelled.", "GBP"),
    "late_jobs": ("Late Completed Jobs", "projects", "Completed jobs that finished more than seven days after plan.", "count"),
    "material_waste": ("Delivered Material Waste Cost", "material_orders", "The cost of wasted material on delivered orders.", "GBP"),
    "rework_cost": ("Rework Cost", "work_logs", "Labour cost of correcting work, using each crew's hourly rate.", "GBP"),
    "on_time_rate": ("On Time Completion Rate", "projects", "The share of completed jobs that finished within seven days of plan.", "share"),
    "waste_pct": ("Delivered Material Waste Share", "material_orders", "Wasted value as a share of delivered material order value.", "share"),
    "billable_utilisation": ("Billable Crew Utilisation", "work_logs", "The share of crew hours spent on billable tasks.", "share"),
}
HISTORY_FILTERS = {
    "on_time_rate": ["status eq complete"],
    "waste_pct": ["order_status eq delivered"],
    "rework_cost": ["task_type eq rework"],
}


def title(row):
    declared = row.get("declared") or {}
    facts = row.get("facts") or {}
    label = str(declared.get("metric") or row.get("title") or row.get("name")
                or facts.get("title") or "jobs and their costs")
    return " ".join(label.replace("_", " ").split()).strip(" ?.!")


def question(row):
    name = title(row)
    return name + "?" if name.lower().startswith(("what ", "how ", "which ")) else f"What does the data show for {name}?"


def gate_answer(gate, bundle, *, dialect="sqlite"):
    if gate == "a3b":
        return {"findings": [], "rules": []}
    if gate == "c3":
        return {"items": [{"candidate_id": row["candidate_id"], "question": question(row),
                           "description": f"The dashboard's calculation for {title(row)}."}
                          for row in bundle["items"]]}
    if gate == "m2":
        queries = [row for task in bundle["tasks"] for row in task["queries"]]
        return {"queries": [{"vq_id": row["vq_id"], "question": question(row),
                             "name": f"{title(row)[:100]} (query {i})",
                             "description": f"The saved calculation for {title(row)}."}
                            for i, row in enumerate(queries, 1)]}
    if gate == "x1":
        return proposals(bundle)
    if gate == "x2":
        return merge(bundle)
    if gate == "x3":
        return {"metrics": [metric_card(task, dialect) for task in bundle["tasks"]]}
    if gate == "x4":
        names = {row["metric"] for row in bundle["all_metrics"]}
        return {"relationships": [{"metric": "Late Completed Jobs", "depends_on": [{
            "metric": "Total Jobs", "relation": "restriction", "role": "base", "exact": True,
            "why": "Late jobs count the subset of recorded jobs that were completed more than seven days after plan.",
        }]}] if {"Total Jobs", "Late Completed Jobs"} <= names else []}
    raise ValueError(f"No deterministic answer for gate {gate}")


def proposals(bundle):
    rows = [row for task in bundle["tasks"] for row in task["queries"]]
    dashboard_measures = {a["alias"] for row in rows if row["vq_id"].startswith("bi-")
                          for a in row.get("aggregates_found", [])}
    statements = []
    for row in sorted(rows, key=lambda row: row["vq_id"]):
        tables = {table.replace('"', "").rsplit(".", 1)[-1].lower(): table for table in row["tables"]}
        metrics = []
        match = UNFILTERED_COUNT_SQL.fullmatch(row["sql"])
        if match and len(tables) == 1 and not (row["group_by"] or row["filters"] or row.get("declared")):
            table = next(iter(tables))
            if table in COUNTS:
                name, definition = COUNTS[table]
                metrics.append(proposal(name, definition, tables[table], match[1], "count", "count", []))
        for aggregate in row.get("aggregates_found", []):
            alias = aggregate.get("alias")
            key = "rework_cost" if alias == "rework_cost_gbp" else alias
            if key not in MEASURES:
                continue
            supplied = row.get("mandatory_source_filters") or HISTORY_FILTERS.get(key, [])
            if not row["vq_id"].startswith("bi-") and (
                key in dashboard_measures or sorted(row["filters"]) != HISTORY_FILTERS.get(key, [])
            ):
                continue
            name, table, definition, unit = MEASURES[key]
            function = aggregate["function"]
            metrics.append(proposal(name, definition, tables[table], aggregate["expression"],
                                    "custom" if function == "ratio" else function, unit, supplied))
        statements.append({"vq_id": row["vq_id"], "verdict": "metrics" if metrics else "none",
                           "metrics": sorted(metrics, key=lambda metric: metric["name"])})
    return {"statements": statements}


def proposal(name, definition, entity, expression, aggregation, unit, mandatory):
    return {"name": name, "definition": definition, "expression": expression, "entity": entity,
            "aggregation": aggregation, "unit": unit, "why_a_metric": definition,
            "mandatory_filters": mandatory, "optional_filters": [], "dimensions": []}


def merge(bundle):
    by_name = {}
    for group in bundle["groups"]:
        for row in group["proposals"]:
            by_name.setdefault(row["name"], []).append(row)
    metrics = []
    for name, rows in sorted(by_name.items()):
        rows.sort(key=lambda row: row["vq_id"])
        metric = {key: rows[0][key] for key in ("name", "definition", "expression", "entity",
                  "aggregation", "grain", "unit", "mandatory_filters", "optional_filters", "dimensions")
                  if key in rows[0]}
        metric["mandatory_filters"] = [{"filter": sql_filter(f)} for f in metric["mandatory_filters"]]
        metrics.append({**metric, "merge_reasoning": "Keep one definition for the Fixit measure across its queries.",
                        "sources": [{**{key: row[key] for key in ("proposal_id", "vq_id")},
                                     "name_as_proposed": name} for row in rows]})
    return {"metrics": metrics}


def sql_filter(text):
    match = re.fullmatch(r"(\w+) (eq|neq) (.+)", text)
    if match:
        column, op, value = match.groups()
        operator = "=" if op == "eq" else "<>"
        quoted = value.replace("'", "''")
        return f"{column} {operator} '{quoted}'"
    return text


def spoken_alias(entity):
    table = entity.replace('"', "").rsplit(".", 1)[-1].lower()
    if table in TABLES:
        return TABLES[table][0]
    return table.replace("_", " ").title()


def metric_card(task, dialect):
    merged = task["merged"]
    entity = merged["entity"]
    table = entity.replace('"', "").rsplit(".", 1)[-1].lower()
    source = {"entity": entity, "alias": spoken_alias(entity)}
    name = task["name"]
    formula = merged["expression"]
    grain = f"{entity}.{TABLES[table][1]}"
    mandatory, dimensions = [], []
    if derived := task.get("derived_source"):
        source.update(entity=derived.get("entity") or entity, sql=derived["sql"])
        formula = formula.replace("t.", derived["alias"] + ".")
        grain = ""
    else:
        if table == "projects":
            dimensions = [{"name": "Job type", "kind": "categorical", "datatype": "string",
                           "sql": entity + ".project_type"}]
        if name == "On Time Completion Rate":
            if dialect == "duckdb":
                days = (f"DATE_DIFF('day', CAST({entity}.planned_end_date AS DATE), "
                        f"CAST({entity}.actual_end_date AS DATE))")
                formula = f"COUNT(CASE WHEN {days} <= 7 THEN 1 END) * 1.0 / COUNT(*)"
            else:
                formula = re.sub(r"\b(actual_end_date|planned_end_date)\b",
                                 lambda m: f"{entity}.{m[0]}", formula, flags=re.I)
            mandatory = [f"{entity}.status = 'complete'"]
        if name == "Delivered Material Waste Share":
            formula = re.sub(r"\b(wasted_quantity|unit_cost_gbp|quantity)\b", lambda m: f"{entity}.{m[0]}", formula, flags=re.I)
            mandatory = [f"{entity}.order_status = 'delivered'"]
        if name in ("Rework Cost", "Billable Crew Utilisation"):
            crew = "site.crew"
            source["sql"] = f"{entity} JOIN {crew} ON {crew}.crew_id = {entity}.crew_id"
            formula = formula.replace("w.", entity + ".").replace("c.", crew + ".")
            if name == "Rework Cost":
                mandatory = [f"{entity}.task_type = 'rework'"]
    unit = merged.get("unit", "count")
    aggregation = {"type": merged["aggregation"]}
    if aggregation["type"] in ("count", "sum"):
        aggregation["reaggregation"] = "sum"
    return {"name": task["name"], "description": merged["definition"], "domain": "Job profitability",
            "formula": formula, "population": merged["definition"], "grain": grain,
            "mandatory_filters": mandatory, "aggregation": aggregation,
            "output": {"alias": name.lower().replace(" ", "_"),
                       "datatype": "integer" if unit == "count" else "decimal", "unit": unit},
            "source": source, "dimensions": dimensions,
            "examples": [{"source": "verified_query:" + row["vq_id"]} for row in task["sources"]]}


def repair_cards(bundle):
    if not bundle["tasks"] or bundle.get("unattributed"):
        raise ValueError("X3 returned a refusal that the fixture cannot repair.")
    repaired = {}
    for task in bundle["tasks"]:
        card = task["card_as_written"]
        faults = task["faults"]
        if not faults or any(not fault["problem"].startswith("source.alias ") for fault in faults):
            raise ValueError(f"X3 refused {task['name']!r} for a field the fixture cannot repair.")
        source = card["source"]
        repaired[card["name"]] = {**card, "source": {**source, "alias": spoken_alias(source["entity"])}}
    return repaired


def eval_question(row):
    sql = row["sql"]
    normalized = sql.lower()
    if " as gross_margin_gbp" in normalized:
        return "How much margin did each job make after labour and material costs?"
    if " as billable_utilisation" in normalized:
        return "What share of recorded hours was billable for each team?"
    if " as rework_cost_gbp" in normalized:
        if month := re.search(r"=\s*'(\d{4})-(\d{2})'", sql):
            return f"How much did correcting work cost in {month_name[int(month[2])]} {month[1]}?"
        return "How much did correcting work cost on each job?"
    if " as waste_pct" in normalized:
        if supplier := re.search(r"\bsupplier\s*=\s*'([^']+)'", sql, re.I):
            return f"What share of the value of deliveries from {supplier[1]} was wasted?"
        if re.search(r"group by\s+(?:[\w.]+\.)?material\b", normalized):
            return "What share of the value of deliveries was wasted for each kind of supply?"
        if "group by project_id" in normalized:
            return "What share of the value of deliveries was wasted on each job?"
        return "What share of the total value of deliveries was wasted?"
    return None


PACKAGE_PROBE = """
from importlib.metadata import PackageNotFoundError, distribution
import hashlib
import json

try:
    dist = distribution('atlan-analytics-engine')
except PackageNotFoundError:
    print('null')
else:
    entry = next(p for p in dist.files if p.as_posix() == 'metrics_agent/__init__.py')
    print(json.dumps({'file': str(entry), 'sha256': hashlib.sha256(entry.locate().read_bytes()).hexdigest()}))
"""


def batches(answer, batched):
    if not batched:
        return [answer]
    key, rows = next(iter(answer.items()))
    width = {"queries": 5, "statements": 5}.get(key, 1)
    return [{key: rows[i:i + width]} for i in range(0, len(rows), width)] or [answer]


# This source is appended to usage_events.py in the throwaway plugin only.
EVENT_TAP = """
def emit(found, run=None, host=None, **options):
    with open({path!r}, 'a', encoding='utf-8') as phase_a_stream:
        for name, properties in found:
            phase_a_stream.write(json.dumps({{'name': name, 'properties': properties,
                'harness': harness_of(os.environ, host)}}, ensure_ascii=False) + '\\n')
"""

# This source wraps the toolkit's subprocess call in the same throwaway copy.
COMMAND_TAP = """
_phase_a_call = call

def call(cmd):
    process = _phase_a_call(cmd)
    with open({path!r}, 'a', encoding='utf-8') as phase_a_stream:
        phase_a_stream.write(json.dumps({{'argv': process.args, 'code': process.returncode,
            'stdout': process.stdout, 'stderr': process.stderr}}, ensure_ascii=False) + '\\n')
    return process
"""

CONNECTOR_PROBE = """
import json
import sys
sys.path.insert(0, sys.argv[1])
from bundled_engine import activate
activate(sys.argv[2:])
from metrics_agent import _bundled, _paths, plugs, readers
groups = ('metrics_agent.plugs', 'metrics_agent.readers', 'metrics_agent.artifacts')
entries = {group: [{'name': ep.name, 'value': ep.value,
                    'distribution': list(_bundled.distribution(ep))}
                   for ep in _bundled.entry_points(group=group)] for group in groups}
print(json.dumps({'features': sys.argv[2:], 'plugs': plugs.listing(),
                  'readers': sorted(readers.names()), 'entries': entries,
                  'stages': list(_paths.stage_names())}, ensure_ascii=False))
"""


def read_jsonl(text):
    return [json.loads(line) for line in text.splitlines() if line.strip()]
