# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Atlan Pte. Ltd.
"""Captured calendar expressions are evaluated before ALL replaces the selected dates."""
import importlib.util
import unittest

from tools.tests import test_dax_compiler_gaps as setup


@unittest.skipUnless(setup.DEPENDENCIES and importlib.util.find_spec("duckdb"), "needs compiler and DuckDB")
class CalendarRangeTest(unittest.TestCase):
    formula = ("VAR Anchor = MAX('Date'[calendar_date]) "
               "VAR StartDate = DATE(YEAR(Anchor), 1 + 3 * (QUARTER(Anchor) - 1), 1) "
               "VAR FromDate = EDATE(StartDate, -3) "
               "RETURN CALCULATE(SUM(Sales[amount]), FILTER(ALL('Date'), "
               "'Date'[calendar_date] >= FromDate && 'Date'[calendar_date] < StartDate))")

    def test_previous_period_is_anchored_to_group_calendar_max_even_without_facts(self):
        import duckdb
        setup.DaxCompilerGapsTest.setUpClass()
        result = setup.compile_measures(setup.measure(self.formula), by_year=True)
        self.assertEqual(result.coverage, "translated", result.reason)
        with duckdb.connect() as db:
            db.execute("create schema retail")
            db.execute("create table retail.dim_date(date_sk int, calendar_date date, retail_year int)")
            db.execute("insert into retail.dim_date values (1,'2023-12-31',2023),"
                       "(2,'2024-01-01',2024),(3,'2024-03-31',2024),(4,'2024-04-01',2024),"
                       "(5,'2025-01-01',2025),(6,'2025-04-01',2025)")
            db.execute("create table retail.fct_sales(date_sk int, amount int)")
            db.execute("insert into retail.fct_sales values (1,90),(2,7),(3,4),(3,5),(5,2),(99,55)")
            self.assertEqual(dict(db.execute(result.sql).fetchall()), {2024:16, 2025:2})
