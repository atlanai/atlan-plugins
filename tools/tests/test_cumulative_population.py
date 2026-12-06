# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
import unittest

from tools.tests import test_dax_compiler_gaps as setup


@unittest.skipUnless(setup.DEPENDENCIES and setup.DUCKDB, "requires compiler and DuckDB")
class CumulativePopulationTest(unittest.TestCase):
    def test_card_counts_peers_in_the_selected_population(self):
        import duckdb
        setup.DaxCompilerGapsTest.setUpClass()
        formula = """
            VAR members = ADDCOLUMNS(ALLSELECTED(Ledger[segment]), "@Volume", [Net])
            VAR overall = SUMX(members, [@Volume])
            RETURN COALESCE(COUNTROWS(FILTER(members,
                VAR currentValue = [@Volume]
                VAR throughValue = SUMX(FILTER(members, [@Volume] >= currentValue), [@Volume])
                RETURN throughValue * 10 <= overall * 8)), 0)
        """
        measures = {"net": "SUM(Ledger[units])", "within": formula,
                    "members": "DISTINCTCOUNT(Ledger[segment])"}
        unit = {"unit_id": "threshold", "warehouse_tables": ["ledger"], "group_by": [],
                "filters": [{"column":"market", "table":"ledger", "op":"in", "value":"Y"}],
                "join_graph": [], "measures": [setup.measure(formula, "Within")]}
        def compile_card(formula):
            result = setup.bicompile.compile_unit(
                dict(unit, measures=[setup.measure(formula, "Card")]), setup.RULES, "duckdb",
                columns={"ledger": {"units","segment","market"}}, measures=measures,
                table_of={"ledger":"ledger"})
            self.assertEqual("translated", result.coverage, result.reason)
            return result.sql
        within = compile_card(formula)
        outside = compile_card("[Members] - [Within]")
        with duckdb.connect() as db:
            db.execute("CREATE TABLE ledger(segment VARCHAR, units INT, market VARCHAR)")
            db.execute("""INSERT INTO ledger VALUES
                ('a',20,'Y'), ('a',20,'Y'), ('b',25,'Y'), ('c',25,'Y'),
                ('d',10,'Y'), ('a',1000,'N')""")
            self.assertEqual(db.execute(within).fetchone(), (1,))
            self.assertEqual(db.execute(outside).fetchone(), (3,))
            db.execute("INSERT INTO ledger VALUES (NULL,NULL,'Y'), ('x',-10,'Y')")
            self.assertEqual(db.execute(within).fetchone(), (1,))
            db.execute("DELETE FROM ledger")
            self.assertEqual(db.execute(within).fetchone(), (0,))
            self.assertEqual(db.execute(outside).fetchone(), (0,))
