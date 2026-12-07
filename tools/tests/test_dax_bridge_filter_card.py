"""An aggregate under a replacement filter on a many-to-many lookup."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPENDENCIES = all(importlib.util.find_spec(name) for name in ('sqlglot', 'yaml', 'jsonschema'))

if DEPENDENCIES:
    sys.path.insert(0, str(ENGINE / 'src'))
    import yaml
    from metrics_agent.lib import evidence
    from metrics_agent.lib import rules as R
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(DEPENDENCIES and importlib.util.find_spec("duckdb"), "requires engine dependencies")
class BridgeContextTest(unittest.TestCase):
    def test_replacing_a_bridge_selection_counts_each_matching_fact_once(self):
        import duckdb
        table = yaml.safe_load(bicompile.RULES.read_text())
        languages = {r["evidence"] for r in table["rules"]} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, "sources", lambda: (*languages, *evidence.CORE_SOURCES)):
            rules = R.load(bicompile.RULES)
        formula = 'CALCULATE([Units], Bands[Policy] = "wide")'
        graph = [{"from_table": "facts", "from_column": "kind", "to_table": "bands",
                  "to_column": "kind", "cardinality": "M:M", "cross_filter": "single",
                  "kind": "relationship", "is_active": True}]
        original = {"unit_id": "test", "warehouse_tables": ["facts", "bands"], "join_graph": graph,
                    "group_by": [], "filters": [
                        {"column": "policy", "table": "bands", "op": "in", "value": "narrow"},
                        {"column": "period", "table": "facts", "op": "in", "value": 3}],
                    "measures": [{"name": "Wide units", "formula_language": "dax",
                                  "formula": formula, "aggregation": None}]}
        compiled = bicompile.compile_unit(original, rules, "duckdb",
            columns={"facts": {"kind", "units", "period"}, "bands": {"kind", "policy"}},
            measures={"units": "SUM(Facts[units])"}, table_of={"facts": "facts", "bands": "bands"},
            types={("bands", "policy"): "string"}, text_key=True)
        self.assertTrue(compiled.sql, compiled.reason)
        db = duckdb.connect()
        db.execute("CREATE TABLE facts AS SELECT * FROM (VALUES (1,3,2),(1,3,4),(2,3,8),"
                   "(3,3,16),(2,9,32)) AS t(kind,period,units)")
        db.execute("CREATE TABLE bands AS SELECT * FROM (VALUES (1,'wide'),(1,'WIDE'),"
                   "(1,'narrow'),(2,'wide')) AS t(kind,policy)")
        self.assertEqual(db.execute(compiled.sql).fetchall(), [(14,)])
