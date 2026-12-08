# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
import importlib.util
import unittest

from tools.tests import test_dax_compiler_gaps as fixture


@unittest.skipUnless(fixture.DEPENDENCIES and importlib.util.find_spec("duckdb"), "requires DuckDB and compiler")
class BalanceSnapshotTest(unittest.TestCase):
    def test_open_and_close_select_dates_before_reading_fact_rows(self):
        import duckdb
        fixture.DaxCompilerGapsTest.setUpClass()
        measures = [fixture.measure(f'{op}BALANCEYEAR(SUM(Sales[amount]),'
                                    f'\'Date\'[calendar_date], "6/30")', op)
                    for op in ("OPENING", "CLOSING")]
        result = fixture.compile_measures(*measures, by_year=True)
        self.assertEqual(result.coverage, 'translated', result.reason)
        with duckdb.connect() as db:
            db.execute('create schema retail')
            db.execute('create table retail.dim_date(date_sk int, calendar_date date, retail_year int)')
            db.execute("""insert into retail.dim_date values
                        (1,'2023-06-29',2023),(2,'2023-06-30',2023),(3,'2023-07-01',2024),
                        (4,'2024-06-29',2024),(5,'2024-06-30',2024),(6,'2024-07-01',2025),
                        (7,'2024-12-31',2025)""")
            db.execute('create table retail.fct_sales(date_sk int, amount int)')
            db.execute('insert into retail.fct_sales values (1,80),(2,10),(2,4),(4,50),(7,17),(99,43)')
            rows = {year:(opening,closing) for year,opening,closing in db.execute(result.sql).fetchall()}
            self.assertEqual(rows, {2023:(None,14),2024:(14,None),2025:(None,17)})
