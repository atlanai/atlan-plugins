"""A disconnected calendar supplies one observation per visible day."""
import datetime as dt
import unittest

from tools.tests import test_dax_disconnected_bounds as fixtures


@unittest.skipUnless(fixtures.DEPS, 'needs the engine dependencies')
class DailySnapshotTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.DisconnectedBoundsTest.setUpClass()
        cls.rules = fixtures.DisconnectedBoundsTest.rules

    def compile(self, iterator='AVERAGEX', groups=(), empty=False, batch='y', dialect='duckdb'):
        def table(name, cols, sql):
            return {'name': 'example.shared', 'logical_name': name, 'storage_mode': 'import',
                    'columns': [{'name': k, 'source_column': k, 'data_type': t,
                                 'is_calculated': False} for k, t in cols],
                    'source_lineage': {'native_sql': sql, 'native_columns': [
                        {'name': k, 'column': k} for k, _ in cols]}}
        calendar = table('Dates', [('Day', 'dateTime'), ('Batch', 'string')], """
            SELECT * FROM (VALUES (DATE '2024-01-01', 'Y'), (DATE '2024-01-01', 'Y'),
              (DATE '2024-01-04', 'Y'), (DATE '2024-02-01', 'X')) AS d("Day", "Batch")""")
        items = table('Items', [('Key', 'int64'), ('From', 'dateTime'), ('To', 'dateTime'),
                                ('Group', 'string')], """
            SELECT * FROM (VALUES (NULL::INT, DATE '2024-01-04', NULL::DATE, 'B'),
             (1, DATE '2024-01-04', NULL::DATE, 'A'), (1, DATE '2024-01-04', NULL::DATE, 'A'),
             (2, DATE '2023-12-01', DATE '2024-01-04', 'A'),
             (3, DATE '2024-01-04', NULL::DATE, 'A')) AS f("Key", "From", "To", "Group")"""
                      + (' WHERE FALSE' if empty else ''))
        snapshot = {'name': 'Stock', 'formula_language': 'dax', 'home_table': 'Items',
                    'formula': """VAR Last = MAX(Dates[Day]) RETURN COALESCE(CALCULATE(
                       DISTINCTCOUNT(Items[Key]), FILTER(Items, Items[From] <= Last &&
                       (ISBLANK(Items[To]) || Items[To] > Last))), 0)"""}
        metric = {'name': 'Observed', 'formula_language': 'dax', 'home_table': 'Items',
                  'formula': f'{iterator}(VALUES(Dates[Day]), [Stock])'} if iterator else snapshot
        owners = ['Dates' if col == 'Day' else 'Items' for col in groups]
        usage = {'unit_id': 'u', 'columns': list(groups), 'column_tables': owners, 'filters': [
            {'column': 'Batch', 'table': 'Dates', 'scope': 'slicer', 'op': 'in',
             'stage': 'dimension', 'value': batch}]}
        facts = {'vendor': 'powerbi', 'tables': [items, calendar], 'measures': [snapshot, metric],
                 'usage': [usage], 'relationships': [], 'parameters': []}
        unit = {'unit_id': 'u', 'measures': [metric], 'group_by': list(groups), 'filters': [],
                'blank_rows': 'hidden', 'native_source': {'logical': 'Items',
                    'sql': items['source_lineage']['native_sql'],
                    'columns': {c['name']: c['name'] for c in items['columns']}},
                'warehouse_tables': ['example.shared'], 'join_graph': [], 'top_n': None,
                'totals': [{'kind': 'grand_total', 'group_by': []}] if groups else []}
        compiler = fixtures.FormulaCompiler()
        return compiler.compile_unit(unit, self.rules, dialect, model=compiler.prepare(facts))

    def rows(self, result):
        self.assertTrue(result.sql, result.reason)
        return sorted(fixtures.duckdb.sql(result.sql).fetchall())

    def test_average_includes_zero_and_deduplicates_calendar_and_fact(self):
        result = self.compile(groups=['Group'])
        self.assertEqual(self.rows(result), [('A', 1.5), ('B', 0.5)])
        self.assertEqual(fixtures.duckdb.sql(result.totals[0]['sql']).fetchall(), [(2.0,)])

    def test_max_counts_the_blank_key_for_real_rows_only(self):
        self.assertEqual(self.rows(self.compile('MAXX', groups=['Group'])), [('A', 2), ('B', 1)])
        self.assertEqual(self.rows(self.compile(empty=True)), [(0,)])
        self.assertEqual(self.rows(self.compile(batch='missing')), [(None,)])

    def test_direct_snapshot_preserves_dates_when_the_fact_table_is_empty(self):
        result = self.compile(None, groups=['Day'], empty=True)
        self.assertEqual(self.rows(result), [(dt.datetime(2024, 1, 1), 0),
                                             (dt.datetime(2024, 1, 4), 0)])
