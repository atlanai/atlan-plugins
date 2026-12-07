"""Projection names of a positional UNION are taken from its first query."""
import importlib.util
import sys
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2] / "plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine"
sys.path.insert(0, str(ENGINE / "src"))


@unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("duckdb", "sqlglot", "yaml")),
                     "requires metrics engine dependencies")
class NativeUnionOutputTest(unittest.TestCase):
    def role(self, sql):
        from metrics_agent.plugs.readers.mquery import _native_statement_role
        return _native_statement_role({
            "logical_name": "Delivery groups",
            "source_lineage": {"native_sql": sql},
            "columns": [{"name": "Area"}, {"name": "Vehicle Code"}],
        })

    def test_positional_union_uses_left_names_and_retains_all_rows(self):
        import duckdb
        role = self.role(
            'WITH routes AS (SELECT * FROM (VALUES (1), (2)) AS t(n)) '
            'SELECT \'east\' AS "Area", n AS "Vehicle Code" FROM routes UNION ALL '
            'SELECT \'west\' AS other_area, n AS other_id FROM routes WHERE n = 2 UNION ALL '
            'SELECT \'west\', 2')
        self.assertIsNotNone(role)
        _, query, aliases = role
        self.assertEqual([name for _, name in aliases], ["src_area", "src_vehicle_code"])
        self.assertEqual(sorted(duckdb.sql(query).fetchall()),
                         [("east", 1), ("east", 2), ("west", 2), ("west", 2)])

    def test_union_by_name_is_outside_positional_contract(self):
        self.assertIsNone(self.role(
            'SELECT 1 AS "Area", 2 AS "Vehicle Code" UNION ALL BY NAME SELECT 3 AS "Vehicle Code"'))
