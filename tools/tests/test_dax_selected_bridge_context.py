"""SELECTEDVALUE evaluates the lookup context before a CALCULATE replacement."""
import importlib.util
from unittest import TestCase, mock, skipUnless
from tools.tests import test_dax_bridge_filter_card as fixture


@skipUnless(fixture.DEPENDENCIES and importlib.util.find_spec("duckdb"), "requires engine dependencies")
class SelectedBridgeContextTest(TestCase):
    def test_card_uses_actual_visible_members_and_preserves_fact_filter(self):
        import duckdb
        rules_table = fixture.yaml.safe_load(fixture.bicompile.RULES.read_text())
        languages = {r["evidence"] for r in rules_table["rules"]} - set(fixture.evidence.CORE_SOURCES)
        with mock.patch.object(fixture.evidence, "sources", lambda: (*languages, *fixture.evidence.CORE_SOURCES)):
            rules = fixture.R.load(fixture.bicompile.RULES)
        formula = ('VAR Choice = SELECTEDVALUE(Options[Policy], "base") '
                   'RETURN CALCULATE([Units], Options[Policy] = Choice)')
        edge = {"from_table": "facts", "from_column": "kind", "to_table": "options",
                "to_column": "kind", "cardinality": "M:M", "cross_filter": "single",
                "kind": "relationship", "is_active": True}
        with duckdb.connect() as db:
            db.execute("CREATE TABLE facts AS SELECT * FROM (VALUES "
                       "(1,5,2),(2,5,4),(3,5,8),(4,5,16),(1,8,32),(5,5,64)) AS t(kind,period,units)")
            db.execute("CREATE TABLE options AS SELECT * FROM (VALUES "
                       "(1,'BASE'),(1,'base'),(2,'BASE'),(2,'upside'),(3,'UPSIDE'),(4,NULL)) AS t(kind,policy)")
            for selection, expected in [(['UPSIDE'],12), (['Upside','missing'],12), (['missing'],6),
                                        (['base','upside'],6), ([None],16), ([None,'upside'],6), (None,6)]:
                with self.subTest(selection=selection):
                    filters=[{"column":"period","table":"facts","op":"in","value":5}]
                    if selection is not None:
                        filters.append({"column":"policy","table":"options","op":"in","value":selection})
                    unit={"unit_id":"test","warehouse_tables":["facts","options"],"join_graph":[edge],
                          "group_by":[],"filters":filters,"measures":[{"name":"Selected units",
                          "formula_language":"dax","formula":formula,"aggregation":None}]}
                    out=fixture.bicompile.compile_unit(unit,rules,"duckdb",columns={"facts":{"kind","period","units"},
                        "options":{"kind","policy"}},measures={"units":"SUM(Facts[units])"},
                        table_of={"facts":"facts","options":"options"},types={("options","policy"):"string"},text_key=True)
                    self.assertTrue(out.sql,out.reason)
                    self.assertEqual(db.execute(out.sql).fetchall(),[(expected,)])
