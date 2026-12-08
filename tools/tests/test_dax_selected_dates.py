"""Distinct counts intersect a fact date with the visible dates of a disconnected role."""
import unittest

from tools.tests import test_dax_disconnected_bounds as fixtures


@unittest.skipUnless(fixtures.DEPS, 'needs the engine dependencies')
class SelectedDatesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.DisconnectedBoundsTest.setUpClass()
        cls.rules = fixtures.DisconnectedBoundsTest.rules

    def compile(self, pace=False, groups=(), empty=False, batch='a', keep=True):
        def table(name, columns, sql):
            return {'name': 'example.shared', 'logical_name': name, 'storage_mode': 'import',
                    'columns': [{'name': k, 'source_column': k, 'data_type': t,
                                 'is_calculated': False} for k, t in columns],
                    'source_lineage': {'native_sql': sql, 'native_columns': [
                        {'name': k, 'column': k} for k, _ in columns]}}
        dates = table('Review', [('Day', 'dateTime'), ('Batch', 'string')], """
            SELECT * FROM (VALUES (DATE '2024-01-01', 'A'), (DATE '2024-01-01', 'A'),
              (DATE '2024-01-03', 'A'), (NULL::DATE, 'B')) AS d("Day", "Batch")""")
        items = table('Items', [('Key', 'int64'), ('Event', 'dateTime'), ('Kind', 'string')], """
            SELECT * FROM (VALUES (1, DATE '2024-01-01', 'R'), (1, DATE '2024-01-03', 'R'),
                (NULL::INT, DATE '2024-01-03', 'R'), (2, DATE '2024-01-02', 'S'),
                (3, NULL::DATE, 'S')) AS f("Key", "Event", "Kind")"""
                      + (' WHERE FALSE' if empty else ''))
        closed = {'name': 'Members', 'formula_language': 'dax', 'formula': """
            COALESCE(CALCULATE(DISTINCTCOUNT(Items[Key]),
                KEEPFILTERS(TREATAS(VALUES(Review[Day]), Items[Event]))), 0)"""}
        rate = {'name': 'Rate', 'formula_language': 'dax',
                'formula': 'DIVIDE([Members], COUNTROWS(VALUES(Review[Day])))'}
        filters = [{'column': 'Batch', 'table': 'Review', 'scope': 'slicer', 'op': 'in',
                    'stage': 'dimension', 'value': batch}]
        if not keep:
            closed['formula'] = closed['formula'].replace('KEEPFILTERS(TREATAS', 'TREATAS').replace(
                'Items[Event])))', 'Items[Event]))')
        usage = {'unit_id': 'u', 'columns': list(groups), 'column_tables': [
                     'Review' if g == 'Batch' else 'Items' for g in groups],
                 'filters': filters}
        facts = {'vendor': 'powerbi', 'tables': [items, dates], 'measures': [closed, rate],
                 'usage': [usage], 'relationships': [], 'parameters': []}
        unit = {'unit_id': 'u', 'measures': [rate if pace else closed], 'group_by': list(groups),
                'filters': [], 'blank_rows': 'hidden', 'native_source': {'logical': 'Items',
                    'sql': items['source_lineage']['native_sql'],
                    'columns': {c['name']: c['name'] for c in items['columns']}},
                'warehouse_tables': ['example.shared'], 'join_graph': [], 'top_n': None,
                'totals': [{'kind': 'grand_total', 'group_by': []}] if groups else []}
        compiler = fixtures.FormulaCompiler()
        return compiler.compile_unit(unit, self.rules, 'duckdb', model=compiler.prepare(facts))

    def rows(self, result):
        self.assertTrue(result.sql, result.reason)
        return sorted(fixtures.duckdb.sql(result.sql).fetchall())

    def test_noncontiguous_dates_deduplicate_members_across_days_and_keep_zero_groups(self):
        result = self.compile(groups=['Kind'])
        self.assertEqual(self.rows(result), [('R', 2), ('S', 0)])
        self.assertEqual(fixtures.duckdb.sql(result.totals[0]['sql']).fetchall(), [(2,)])
        self.assertEqual(self.rows(self.compile(pace=True)), [(1.0,)])

    def test_empty_fact_and_calendar_have_distinct_denominator_semantics(self):
        self.assertEqual(self.rows(self.compile(pace=True, empty=True)), [(0,)])
        self.assertEqual(self.rows(self.compile(empty=True, batch='B')), [(0,)])
        self.assertEqual(self.rows(self.compile(pace=True, batch='missing')), [(None,)])

    def test_blank_calendar_member_matches_blank_fact_date(self):
        self.assertEqual(self.rows(self.compile(pace=True, batch='B')), [(1,)])

    def test_each_calendar_and_fact_group_gets_its_own_count_and_rate(self):
        self.assertEqual(self.rows(self.compile(pace=True, groups=['Batch', 'Kind'], batch=['A', 'B'])),
                         [('A', 'R', 1), ('A', 'S', 0), ('B', 'R', 0), ('B', 'S', 1)])

    def test_filter_replacement_does_not_use_the_intersection_rule(self):
        result = self.compile(groups=['Event'], keep=False)
        self.assertNotIn('__member_hit', result.sql)
