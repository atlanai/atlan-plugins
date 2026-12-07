"""Counts over an interval selected on a disconnected date table."""
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPS = all(importlib.util.find_spec(k) for k in ('duckdb', 'sqlglot', 'jsonschema', 'yaml'))
if DEPS:
    sys.path.insert(0, str(ENGINE / 'src'))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile
    from metrics_agent.plugs.readers.bicompile.reader_hooks import FormulaCompiler


@unittest.skipUnless(DEPS, 'needs the engine dependencies')
class DisconnectedBoundsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        languages = {r['evidence'] for r in yaml.safe_load(bicompile.RULES.read_text())['rules']}
        with mock.patch.object(evidence, 'sources', return_value=(*languages, *evidence.CORE_SOURCES)):
            cls.rules = rules.load(bicompile.RULES)

    def compile(self, group=False, relationship=False, alternate_filter=False):
        def table(role, columns, sql):
            return {'name': 'source.shared', 'logical_name': role, 'storage_mode': 'import',
                    'columns': [{'name': k, 'source_column': k, 'data_type': typ,
                                 'is_calculated': False} for k, typ in columns],
                    'source_lineage': {'native_sql': sql, 'native_columns': [
                        {'name': k, 'column': k} for k, typ in columns]}}
        dates = table('Review Dates', [('Day', 'dateTime'), ('Batch', 'string')], '''
            SELECT * FROM (VALUES (DATE '2024-02-01', 'A'), (DATE '2024-02-02', 'A'),
            (DATE '2024-02-03', 'B')) AS d("Day", "Batch")''')
        work = table('Work', [('Item', 'int64'), ('Begin', 'dateTime'), ('End', 'dateTime')], '''
            SELECT * FROM (VALUES (1, DATE '2024-01-30', NULL::DATE),
            (2, DATE '2024-02-02', DATE '2024-02-03'), (2, DATE '2024-02-02', DATE '2024-02-03'),
            (3, DATE '2024-01-01', DATE '2024-02-01'), (6, NULL::DATE, DATE '2024-02-02'), (4, DATE '2024-02-03', NULL::DATE), (5, DATE '2024-02-03', NULL::DATE),
            (NULL, DATE '2024-02-02', NULL::DATE)) AS f("Item", "Begin", "End")''')
        f = """VAR StartDate = MIN('Review Dates'[Day])
        VAR Until = MAX('Review Dates'[Day]) + 1
        RETURN CALCULATE(DISTINCTCOUNT(Work[Item]), FILTER(Work,
           Work[Begin] < Until && (ISBLANK(Work[End]) || Work[End] > StartDate)))"""
        m = {'name': 'Open', 'formula_language': 'dax', 'formula': f, 'home_table': 'Work'}
        usage = {'unit_id': 'u', 'columns': ['Batch'] if group else [],
                 'column_tables': ['Review Dates'] if group else [], 'filters': []}
        if not group:
            usage['filters'] = [{'column': 'Batch', 'table': 'Review Dates', 'scope': 'slicer',
                                 'op': 'in', 'stage': 'dimension', 'value': 'B' if alternate_filter else 'a'}]
        rels = [{'from_table': 'Work', 'from_column': 'Begin', 'to_table': 'Review Dates',
                 'to_column': 'Day', 'cardinality': 'M:1', 'is_active': True}] if relationship else []
        facts = {'vendor': 'powerbi', 'tables': [work, dates], 'measures': [m],
                 'relationships': rels, 'usage': [usage], 'parameters': []}
        native = {'logical': 'Work', 'sql': work['source_lineage']['native_sql'],
                  'columns': {c['name']: c['name'] for c in work['columns']}}
        u = {'unit_id': 'u', 'measures': [m], 'group_by': usage['columns'], 'filters': [],
             'blank_rows': 'hidden', 'native_source': native, 'warehouse_tables': ['source.shared'],
             'join_graph': [], 'top_n': None,
             'totals': [{'kind': 'grand_total', 'group_by': []}] if group else []}
        fc = FormulaCompiler()
        return fc.compile_unit(u, self.rules, 'duckdb', model=fc.prepare(facts))

    def test_bounds_are_captured_before_filtering_fact_rows(self):
        for alternate, expected in [(False, 4), (True, 4)]:
            result = self.compile(alternate_filter=alternate)
            self.assertTrue(result.sql, result.reason)
            self.assertEqual(duckdb.sql(result.sql).fetchall(), [(expected,)])

    def test_each_disconnected_group_has_its_own_bounds(self):
        result = self.compile(group=True)
        self.assertTrue(result.sql, result.reason)
        self.assertEqual(sorted(duckdb.sql(result.sql).fetchall()), [('A', 4), ('B', 4)])
        self.assertEqual(duckdb.sql(result.totals[0]['sql']).fetchall(), [(6,)])

    def test_connected_calendar_does_not_use_disconnected_bounds(self):
        result = self.compile(relationship=True)
        self.assertNotIn('reporting_bounds', result.sql)
