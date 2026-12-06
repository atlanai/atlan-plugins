# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
import unittest

from tools.tests import test_dax_compiler_gaps as setup


@unittest.skipUnless(setup.DEPENDENCIES and setup.DUCKDB, "requires compiler and DuckDB")
class CumulativeShareTest(unittest.TestCase):
    def test_tied_values_share_the_same_running_fraction(self):
        import duckdb
        setup.DaxCompilerGapsTest.setUpClass()
        share = """
        VAR currentValue = [Volume]
        VAR members = ADDCOLUMNS(ALLSELECTED('Ledger'[segment]), "@Qty", [Volume])
        VAR running = SUMX(FILTER(members, [@Qty] >= currentValue), [@Qty])
        RETURN IF(ISINSCOPE('Ledger'[segment]), DIVIDE(running, SUMX(members, [@Qty])))
        """
        tier = 'VAR p = [Fraction] RETURN IF(NOT ISBLANK(p), SWITCH(TRUE(), p <= 0.7, "Top", "Tail"))'
        unit = {"unit_id": "share", "warehouse_tables": ["ledger"], "group_by": ["segment"],
                "group_by_tables": ["ledger"], "join_graph": [],
                "filters": [{"table":"ledger","column":"region","op":"in","value":"X"}],
                "measures": [setup.measure(share, "Fraction"), setup.measure(tier, "Tier")]}
        def compile_shape(formula):
            return setup.bicompile.compile_unit(unit, setup.RULES, "duckdb",
                measures={"volume": formula, "fraction": share}, table_of={"ledger":"ledger"},
                columns={"ledger":{"segment","qty","region"}})
        # The logical table and physical source can have different names.
        unit["native_source"] = {"logical": "Ledger", "sql": "SELECT * FROM ledger",
                                 "columns": {name: name for name in ("region", "qty", "segment")}}
        unit["warehouse_tables"] = unit["group_by_tables"] = ["raw_fact"]
        res = compile_shape("SUM('Ledger'[qty])")
        self.assertEqual(res.coverage, "translated", res.reason)
        with duckdb.connect() as db:
            db.execute("create table ledger(segment varchar, qty int, region varchar)")
            db.execute("""insert into ledger values ('a',6,'X'),('a',4,'X'),('b',5,'X'),
                        ('c',5,'X'),('d',NULL,'X'),('c',30,'Y')""")
            rows = sorted(db.execute(res.sql).fetchall())
            self.assertEqual([tuple(row) for row in rows],
                             [('a', .5, 'Top'), ('b', 1, 'Tail'), ('c', 1, 'Tail'), ('d', 1, 'Tail')])
            db.execute("update ledger set qty = 0")
            self.assertTrue(all(row[1:] == (None,None) for row in db.execute(res.sql).fetchall()))
            db.execute("delete from ledger")
            self.assertEqual(db.execute(res.sql).fetchall(), [])
        self.assertNotEqual(compile_shape("COUNTROWS('Ledger')").coverage, "translated")
