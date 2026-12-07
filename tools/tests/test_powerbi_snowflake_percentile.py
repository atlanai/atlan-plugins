"""Snowflake's ordered-set percentile matches DAX's inclusive column percentile."""
import importlib.util
import unittest

from tools.tests import test_dax_conformance_scalar_and_iterator as fixtures

if fixtures.DEPENDENCIES:
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(fixtures.DEPENDENCIES and importlib.util.find_spec('duckdb'), 'needs engine dependencies')
class SnowflakePercentileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.DaxConformanceTest.setUpClass()
        cls.rules = fixtures.DaxConformanceTest.rules

    def compile(self, formula, native=None):
        unit = {'unit_id': 'synthetic', 'warehouse_tables': ['observations'],
                'group_by': ['cohort'], 'group_by_tables': ['observations'],
                'filters': [], 'join_graph': [], 'native_source': native,
                'measures': [{'name': 'Result', 'formula_language': 'dax', 'formula': formula}]}
        return bicompile.compile_unit(unit, self.rules, 'snowflake',
                                      columns={'observations': {'cohort', 'score', 'eligible'}},
                                      table_of={'observations': 'observations'})

    def test_inclusive_column_percentile_by_group(self):
        import duckdb
        import sqlglot

        with duckdb.connect() as db:
            db.execute('CREATE TABLE observations(cohort VARCHAR, score DOUBLE, eligible INTEGER)')
            db.execute("INSERT INTO observations VALUES ('A',NULL,1), ('A',4,1), "
                       "('A',8,1), ('A',24,0), ('B',16,1)")
            for fraction, expected in [('0', 4), ('0.25', 5), ('1', 8)]:
                with self.subTest(fraction=fraction):
                    result = self.compile(
                        f'CALCULATE(PERCENTILE.INC(Observations[Score], {fraction}), Observations[Eligible] = 1)')
                    self.assertTrue(result.sql, result.reason)
                    sqlglot.parse_one(result.sql, read='snowflake')
                    self.assertIn('WITHIN GROUP', result.sql.upper())
                    self.assertCountEqual(db.execute(result.sql).fetchall(), [('A', expected), ('B', 16)])

    def test_exclusive_and_iterator_rank_semantics_are_distinct(self):
        for formula in ['PERCENTILE.EXC(Observations[Score], 0.25)',
                        'PERCENTILEX.INC(Observations, Observations[Score], 0.25)',
                        'PERCENTILE.INC(Observations[Score], 1.5)']:
            with self.subTest(formula=formula):
                self.assertFalse(self.compile(formula).sql)

    def test_native_percentile_binds_its_own_projected_column(self):
        import duckdb

        native = {'sql': 'SELECT grp AS "Group", x AS "Points" FROM observations',
                  'logical': 'Sample Scores', 'columns': {'cohort': 'Group', 'score': 'Points'}}
        with duckdb.connect() as db:
            db.execute("CREATE TABLE observations AS SELECT * FROM "
                       "(VALUES ('A', 1), ('A', 3), ('B', 8)) AS values_table(grp, x)")
            result = self.compile("PERCENTILE.INC('Sample Scores'[Score], 0.5)", native=native)
            self.assertTrue(result.sql, result.reason)
            self.assertCountEqual(db.execute(result.sql).fetchall(), [('A', 2), ('B', 8)])
        for table, column in [('Another Model', 'Score'), ('Sample Scores', 'Missing')]:
            result = self.compile(f"PERCENTILE.INC('{table}'[{column}], 0.5)", native=native)
            self.assertFalse(result.sql)
