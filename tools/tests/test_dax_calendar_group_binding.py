"""Physical grouping columns on the calendar for a shifted date set."""
import importlib.util
import unittest

from tools.tests import test_dax_compiler_gaps as fixture


@unittest.skipUnless(fixture.DEPENDENCIES and importlib.util.find_spec("duckdb"), "requires compiler and DuckDB")
class CalendarGroupBindingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.DaxCompilerGapsTest.setUpClass()

    def compile(self, name, dialect="duckdb", expression=None):
        columns = {t: set(fields) for t, fields in fixture.COLUMNS.items()}
        if expression is None:
            columns[fixture.DATES].add(name)
        unit = {
            "unit_id": "calendar-balance", "warehouse_tables": [fixture.SALES, fixture.DATES],
            "group_by": [name], "group_by_tables": [fixture.DATES],
            "measures": [fixture.measure("CLOSINGBALANCEYEAR(SUM(Sales[amount]),'Date'[calendar_date])")],
            "filters": [], "join_graph": [fixture.EDGE], "expression_language": "dax",
        }
        return fixture.bicompile.compile_unit(unit, fixture.RULES, dialect, columns=columns,
                                              table_of=fixture.TABLE_OF, types=fixture.TYPES,
                                              measures={name.lower(): expression} if expression else None)

    def test_quoted_physical_group_keeps_its_grain_in_the_shifted_calendar(self):
        import duckdb

        with duckdb.connect() as db:
            db.execute("CREATE SCHEMA retail")
            db.execute('CREATE TABLE retail.fct_sales(date_sk INT, amount INT)')
            db.execute('INSERT INTO retail.fct_sales VALUES (1, 7), (2, 11), (3, 19)')
            for name in ('Accounting Cycle', 'cycle.tag', 'Cycle "ID"'):
                with self.subTest(name=name):
                    col = '"' + name.replace('"', '""') + '"'
                    db.execute(f'CREATE OR REPLACE TABLE retail.dim_date(date_sk INT, calendar_date DATE, {col} INT)')
                    db.execute("""INSERT INTO retail.dim_date VALUES
                               (1,'2023-12-30',2023), (2,'2023-12-31',2023), (3,'2024-12-31',2024)""")
                    result = self.compile(name)
                    self.assertEqual(result.coverage, "translated", result.reason)
                    self.assertEqual(sorted(db.execute(result.sql).fetchall()), [(2023, 11), (2024, 19)])
        spark = self.compile('Accounting Cycle', dialect='databricks')
        self.assertEqual(spark.coverage, 'translated', spark.reason)
        self.assertIn('d.`Accounting Cycle`', spark.sql)

    def test_date_expression_is_not_a_physical_group(self):
        result = self.compile("Computed Cycle", expression="'Date'[retail_year] + 1")
        self.assertEqual(result.coverage, "refused")
        self.assertIn('expression over the date table', result.reason)
