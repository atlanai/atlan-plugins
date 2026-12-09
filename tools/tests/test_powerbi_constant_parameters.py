"""Disconnected native integer domains use the existing fixed parameter rules."""
import sys
import importlib.util
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2] / "plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine"
sys.path.insert(0, str(ENGINE / "src"))


@unittest.skipUnless(all(importlib.util.find_spec(n) for n in ("duckdb", "sqlglot", "yaml")),
                     "requires metrics engine dependencies")
class ConstantParametersTest(unittest.TestCase):
    def table(self, sql, data_type="int64"):
        from metrics_agent.plugs.readers.mquery import attach_native_statements
        table = {"name": "demo.panel", "logical_name": "Panel", "source_lineage": {
            "object_kind": "native-sql", "raw_expression": sql}, "columns": [
            {"name": "Threshold", "source_column": "n", "data_type": data_type}]}
        return attach_native_statements([table])[0]

    def test_integer_union_is_the_entire_domain(self):
        from metrics_agent.plugs.readers.fixedtables import index
        table = self.table('SELECT -2 AS "N" UNION ALL SELECT 5 AS "N" UNION ALL SELECT 5 AS "N"')
        self.assertEqual(table.get("fixed_rows"), {"columns": ["N"], "rows": [[-2], [5], [5]]})
        facts = {"tables": [table]}
        self.assertEqual(index(facts, [])["panel"]["rows"], [(-2,), (5,), (5,)])
        self.assertFalse(index(facts, [{"from_table": "Panel", "to_table": "Assets"}]))

    def test_no_assumption_about_other_selects_or_types(self):
        for sql in ("SELECT 5 AS N FROM x", "SELECT 5 AS N WHERE 1=0", "SELECT 2.5 AS N",
                    "SELECT 1 AS other", "SELECT 1 AS N UNION SELECT 1 AS N",
                    "SELECT 9999999999999999999999999 AS N"):
            with self.subTest(sql=sql):
                self.assertNotIn("fixed_rows", self.table(sql))
        self.assertNotIn("fixed_rows", self.table("SELECT 5 AS N", "string"))

    def test_captured_calendar_bounds_select_exact_days(self):
        import duckdb
        import yaml
        from unittest import mock
        from metrics_agent.lib import evidence, rules as rule_loader
        from metrics_agent.plugs.readers import bicompile
        data = yaml.safe_load(bicompile.RULES.read_text())
        langs = {row["evidence"] for row in data["rules"]} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, "sources", lambda: (*langs, *evidence.CORE_SOURCES)):
            rules = rule_loader.load(bicompile.RULES)
        unit = {"unit_id": "observations", "warehouse_tables": ["observations"], "filters": [],
                "group_by": [], "join_graph": [], "measures": [{"name": "Weight", "aggregation": None,
                "formula_language": "dax", "formula": "VAR b = [cutoff] - [days] "
                "VAR a = b - [days] + 1 RETURN CALCULATE(SUM(Observations[weight]), "
                "Observations[d] >= a && Observations[d] <= b)"}]}
        opts = {"measures": {"cutoff": "DATE(2024, 3, 2)", "days": "2"},
                "table_of": {"observations": "observations"},
                "columns": {"observations": {"weight", "d"}},
                "types": {("observations", "d"): "dateTime", ("observations", "weight"): "int64"}}
        result = bicompile.compile_unit(unit, rules, "duckdb", **opts)
        self.assertEqual(result.coverage, "translated", result.reason)
        db = duckdb.connect()
        self.addCleanup(db.close)
        db.execute("CREATE TABLE observations(d DATE, weight INTEGER)")
        db.execute("INSERT INTO observations VALUES ('2024-02-27',1),('2024-02-28',2),"
                   "('2024-02-29',4),('2024-03-01',8),(NULL,16)")
        self.assertEqual(db.execute(result.sql).fetchall(), [(6,)])
        # A fact-dependent offset must not be treated as a literal date.
        opts["measures"]["days"] = "MAX(Observations[weight])"
        self.assertNotEqual(bicompile.compile_unit(unit, rules, "duckdb", **opts).coverage, "translated")
