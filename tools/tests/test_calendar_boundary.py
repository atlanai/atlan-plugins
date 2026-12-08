# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
import importlib.util
import unittest

from tools.tests import test_dax_compiler_gaps as setup


@unittest.skipUnless(setup.DEPENDENCIES and importlib.util.find_spec("duckdb"), "needs compiler and DuckDB")
class CalendarBoundaryTest(unittest.TestCase):
    def test_opening_and_closing_replace_the_calendar_scope(self):
        import duckdb
        setup.DaxCompilerGapsTest.setUpClass()
        def measure(fn, op):
            return setup.measure(f"VAR Cut = {fn}('Date'[calendar_date]) RETURN CALCULATE("
                                 f"SUM(Sales[amount]), FILTER(ALL('Date'), 'Date'[calendar_date] {op} Cut))", fn)
        result = setup.compile_measures(measure("MIN", "<"), measure("MAX", "<="), by_year=True)
        self.assertEqual(result.coverage, "translated", result.reason)
        with duckdb.connect() as db:
            db.execute("create schema retail")
            db.execute("create table retail.dim_date(date_sk int, calendar_date date, retail_year int)")
            db.execute("insert into retail.dim_date values (1,'2024-02-01',2024),(2,'2024-05-01',2024),(3,'2025-02-01',2025)")
            db.execute("create table retail.fct_sales(date_sk int, amount int)")
            db.execute("insert into retail.fct_sales values (1,12),(1,5),(2,7),(3,14),(99,3)")
            rows = {g:(a,b) for g,a,b in db.execute(result.sql).fetchall()}
            self.assertEqual(rows, {2024:(3,27), 2025:(27,41), None:(None,3)})
