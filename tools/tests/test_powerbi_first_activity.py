"""A member's first use spans surfaces and dates, but only active members are counted."""
import unittest

from tools.tests.test_dax_conformance_scalar_and_iterator import DEPENDENCIES

if DEPENDENCIES:
    import duckdb
    from metrics_agent.plugs.readers.bicompile import compile_unit


@unittest.skipUnless(DEPENDENCIES, "requires engine runtime")
class FirstActivity(unittest.TestCase):
    def test_lifetime_date_is_independent_of_selected_surface(self):
        import yaml
        from unittest import mock
        from metrics_agent.plugs.readers import bicompile as bi
        from metrics_agent.lib import evidence, rules as rulelib
        sources = {r["evidence"] for r in yaml.safe_load(bi.RULES.read_text())["rules"]}
        with mock.patch.object(evidence, "sources", lambda: (*sources, *evidence.CORE_SOURCES)):
            rules = rulelib.load(bi.RULES)
        formulas = {
            "first": "CALCULATE(MIN(Events[d]), ALLEXCEPT(Events, Events[k]))",
            "fresh": "VAR startDate=MIN(Dates[d]) VAR people=FILTER(VALUES(Events[k]), NOT ISBLANK(Events[k])) RETURN COUNTROWS(FILTER(people, [first]>=startDate))",
            "active": "DISTINCTCOUNTNOBLANK(Events[k])",
            "prior": "[active]-[fresh]",
            "rate": "DIVIDE([prior],[active])",
        }
        edge = dict(from_table="events", from_column="d", to_table="dates", to_column="d",
                    cardinality="M:1", is_active=True, cross_filter="single", kind="relationship")
        u = dict(title="Use", warehouse_tables=["events","dates"], join_graph=[edge], group_by=[],
                 measures=[dict(name=k, formula=formulas[k], formula_language="dax") for k in ("active","fresh","prior","rate")],
                 filters=[dict(table=t,column=c,value=[v],stage="dimension",op="in") for t,c,v in
                          [("events","surface","WEB"),("dates","period","CURRENT")]], blank_rows="hidden")
        roles={"events":"events", "dates":"dates"}
        result=compile_unit(u,rules,"duckdb",measures=formulas,table_of=roles,columns={"events":{"k","d","surface"},"dates":{"d","period"}},model_graph=[edge],types={("events","k"):"string",("events","surface"):"string",("events","d"):"dateTime",("dates","period"):"string",("dates","d"):"dateTime"},text_key=True)
        self.assertEqual(result.coverage,"translated",result.reason)
        db=duckdb.connect()
        db.execute("create table dates as select * from (values (date '2025-01-01','old'),(date '2025-02-01','current'),(date '2025-02-02','current')) v(d,period)")
        db.execute("create table events as select * from (values ('A',date '2025-01-01','other'),('a ',date '2025-02-02','web'),('B',date '2025-02-02','web'),('B',date '2025-02-02','web'),('C',date '2025-02-01','other'),('C',date '2025-02-02','web'),(null,date '2025-02-02','web')) v(k,d,surface)")
        self.assertEqual(db.execute(result.sql).fetchone(),(3,2,1,1/3))
