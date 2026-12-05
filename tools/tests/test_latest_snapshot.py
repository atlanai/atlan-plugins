# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
import unittest

from tools.tests import test_dax_compiler_gaps as setup


@unittest.skipUnless(setup.DEPENDENCIES and setup.DUCKDB, "requires compiler and DuckDB")
class LatestSnapshotTest(unittest.TestCase):
    def test_latest_visible_date_sums_ties_within_each_group(self):
        import duckdb
        setup.DaxCompilerGapsTest.setUpClass()
        formula = "VAR close = MAX(S[day]) RETURN CALCULATE(SUM(S[amount]), S[day] = close)"
        unit = {"unit_id": "snapshot", "warehouse_tables": ["snap"], "group_by": ["dept"],
                "filters": [], "join_graph": [], "measures": [setup.measure(formula, "Closing")]}
        def compile_unit(unit):
            return setup.bicompile.compile_unit(
                unit, setup.RULES, "duckdb", columns={"snap": {"dept", "day", "amount"}},
                types={("s", "day"): "dateTime"}, table_of={"s": "snap"},
                measures={"closing": formula})
        result = compile_unit(unit)
        self.assertEqual(result.coverage, "translated", result.reason)
        with duckdb.connect() as db:
            db.execute("create table snap(dept varchar, day date, amount int)")
            db.execute("""insert into snap values ('A','2025-01-01',100),
                ('A','2025-02-01',12), ('A','2025-02-01',18), ('B','2025-01-01',25),
                ('C',NULL,7),('D',NULL,4),('D','1899-12-30',9)""")
            self.assertEqual(dict(db.execute(result.sql).fetchall()), {"A":30,"B":25,"C":7,"D":13})
            card = compile_unit(dict(unit, group_by=[]))
            self.assertEqual(db.execute(card.sql).fetchone(), (30,))
            db.execute("delete from snap")
            self.assertEqual(db.execute(card.sql).fetchone(), (None,))
