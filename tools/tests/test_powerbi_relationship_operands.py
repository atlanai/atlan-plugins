"""A relationship modifier applies only to the scalar operand that reads its rows."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

ENGINE = (Path(__file__).resolve().parents[2] / "plugins/atlanai-analytics/skills"
          / "metrics-generation/modules/metrics/engine")
DEPENDENCIES = all(importlib.util.find_spec(p) for p in ("sqlglot", "yaml", "jsonschema", "duckdb"))

if DEPENDENCIES:
    sys.path.insert(0, str(ENGINE / "src"))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile
    from metrics_agent.plugs.readers.bicompile.statements import _composite_form


@unittest.skipUnless(DEPENDENCIES, "the engine dependencies are not installed")
class RelationshipOperandsTest(unittest.TestCase):
    graph = [{"from_table": "visits", "to_table": "sites", "from_column": key,
              "to_column": "SiteId", "cardinality": "M:1", "is_active": active}
             for key, active in (("SiteId", True), ("OtherId", False))]
    table_of = {"visits": "visits", "sites": "sites"}
    measures = {"units": "SUM(Visits[Units])",
                "all sites": "CALCULATE([Units], CROSSFILTER(Visits[SiteId], Sites[SiteId], None))",
                "by other site": "CALCULATE([Units], USERELATIONSHIP(Visits[OtherId], Sites[SiteId]))",
                "share": "DIVIDE([Units], [All Sites])"}

    @classmethod
    def setUpClass(cls):
        table = yaml.safe_load(bicompile.RULES.read_text())
        languages = {r["evidence"] for r in table["rules"]} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, "sources", lambda: (*languages, *evidence.CORE_SOURCES)):
            cls.registry = rules.load(bicompile.RULES)

    def rows(self, **shown):
        unit = {"unit_id": "u", "warehouse_tables": ["visits", "sites"], "join_graph": self.graph,
                "group_by": ["zone"], "group_by_tables": ["sites"], "filters": [],
                "measures": [{"name": name, "formula_language": "dax", "formula": formula}
                             for name, formula in shown.items()]}
        result = bicompile.compile_unit(
            unit, self.registry, "duckdb", measures=self.measures,
            columns={"visits": {"SiteId", "OtherId", "Units"}, "sites": {"SiteId", "zone"}},
            table_of=self.table_of, model_graph=self.graph)
        self.assertTrue(result.sql, result.reason)
        with duckdb.connect() as db:
            db.execute("CREATE TABLE visits (SiteId INTEGER, OtherId INTEGER, Units INTEGER)")
            db.execute("CREATE TABLE sites (SiteId INTEGER, zone VARCHAR)")
            db.execute("INSERT INTO sites VALUES (1, 'north'), (2, 'south')")
            db.execute("INSERT INTO visits VALUES (1, 2, 3), (2, 1, 9)")
            return sorted(db.execute(result.sql).fetchall())

    def test_ratio_keeps_active_relationship_for_numerator(self):
        rows = self.rows(units=self.measures["units"], total=self.measures["all sites"],
                         share=self.measures["share"])
        self.assertEqual(rows, [("north", 3, 12, 0.25), ("south", 9, 12, 0.75)])

    def test_nested_measure_and_inline_alternate_relationship(self):
        rows = self.rows(percentage="100 * [Share]",
                         delta=self.measures["by other site"] + " - [Units]")
        self.assertEqual(rows, [("north", 25, 6), ("south", 75, -6)])

    def test_compare_relationship_endpoints_and_direction(self):
        def composite(left, right):
            return _composite_form(f"DIVIDE({left}, {right})", self.measures,
                                   self.table_of, self.graph, set(), home="visits")

        alternate = self.measures["by other site"]
        self.assertIsNotNone(composite(alternate, alternate.replace("OtherId", "SiteId")))
        disabled = self.measures["all sites"]
        self.assertIsNotNone(composite(disabled, disabled.replace("None", "Both")))
        reversed_ends = disabled.replace("Visits[SiteId], Sites[SiteId]", "Sites[SiteId], Visits[SiteId]")
        self.assertIsNone(composite(disabled, reversed_ends))
