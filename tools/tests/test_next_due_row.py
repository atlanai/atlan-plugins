"""A dated queue over two disconnected import roles, with renamed source columns."""
import datetime
import importlib.util
import sys
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPS = all(importlib.util.find_spec(k) for k in ('duckdb', 'sqlglot', 'jsonschema', 'yaml'))
if DEPS:
    sys.path.insert(0, str(ENGINE / 'src'))
    import duckdb
    from metrics_agent.plugs.readers.bicompile.reader_hooks import FormulaCompiler


@unittest.skipUnless(DEPS, 'needs the engine dependencies')
class NextDueTest(unittest.TestCase):
    def compile(self, selection, group=False, empty=False, selected_column='deadline', negated=False):
        def table(role, fields, query):
            return {'name': 'demo.shared', 'logical_name': role, 'storage_mode': 'import',
                    'columns': [{'name': c, 'source_column': s, 'data_type': t} for c, s, t in fields],
                    'source_lineage': {'native_sql': query, 'native_columns': [
                        {'name': c, 'column': s} for c, s, t in fields]}}
        dates = table('Choice', [('as of', 'd', 'dateTime'), ('label', 'tag', 'string')], """
            SELECT * FROM (VALUES (DATE '2024-01-01', 'A'), (DATE '2024-01-03', 'B'),
            (DATE '2024-01-01', 'A'), (NULL, 'C')) AS p(d, tag)""")
        rows = table('Tasks', [('code', 'id', 'string'), ('team', 'grp', 'string'),
                    ('opened', 'start_dt', 'dateTime'), ('deadline', 'due', 'dateTime'),
                    ('ended', 'end_dt', 'dateTime')], """
            SELECT id, grp, CAST(start_dt AS DATE) AS start_dt, CAST(due AS DATE) AS due,
                   CAST(end_dt AS DATE) AS end_dt FROM (VALUES
            ('c','One','2024-01-01','2024-01-03',NULL), ('b','One','2023-12-25','2024-01-03',NULL),
            ('first','One','2024-01-01','2024-01-01',NULL), ('later','Two','2024-01-02','2024-01-05',NULL),
            ('done','Two','2024-01-01','2024-01-02','2024-01-02'), ('unopened','Two',NULL,'2024-01-02',NULL)
            ) AS t(id,grp,start_dt,due,end_dt)""" + (' WHERE FALSE' if empty else ''))
        cap = 'VAR cutoff = SELECTEDVALUE(Choice[as of]) '
        pool = '''FILTER(Tasks, NOT ISBLANK(Tasks[opened]) && Tasks[opened] <= cutoff &&
                Tasks[deadline] > cutoff && (ISBLANK(Tasks[ended]) || Tasks[ended] > Tasks[deadline]))'''
        def first(attr):
            return cap + 'VAR topRow = TOPN(1, ' + pool + ', Tasks[deadline], ASC, Tasks[code], ASC) ' + (
                f'RETURN IF(NOT ISBLANK(cutoff), MAXX(topRow, Tasks[{attr}]))')
        forms = {'Number': cap + 'RETURN IF(NOT ISBLANK(cutoff), COALESCE(COUNTROWS(' + pool + '), 0))',
                 'Task code': first('code'), 'Due': first(selected_column),
                 'Wait': cap + 'VAR dueDate = [Due] RETURN IF(NOT ISBLANK(dueDate), DATEDIFF(cutoff, dueDate, DAY))'}
        measures = [{'name': k, 'formula': v, 'formula_language': 'dax', 'home_table': 'Tasks'} for k,v in forms.items()]
        usage = {'unit_id': 'tile', 'columns': ['team'] if group else [],
                 'column_tables': ['Tasks'] if group else [], 'filters': [
                     {'table': 'Choice', 'column': 'tag', 'op': 'in', 'stage': 'dimension',
                      'scope': 'slicer', 'value': selection, 'negated': negated}]}
        facts = {'vendor': 'powerbi', 'tables': [rows, dates], 'measures': measures,
                 'usage': [usage], 'relationships': [], 'parameters': []}
        unit = {'unit_id': 'tile', 'measures': measures, 'join_graph': [], 'filters': [],
                'group_by': usage['columns'], 'warehouse_tables': ['demo.shared'], 'blank_rows': 'hidden',
                'native_source': {'logical': 'Tasks', 'sql': rows['source_lineage']['native_sql'],
                                  'columns': {c['name']:c['source_column'] for c in rows['columns']}},
                'totals': [{'kind':'grand_total', 'group_by':[]}] if group else []}
        fc = FormulaCompiler()
        # An unmatched shape continues through the regular rule table.
        from metrics_agent.lib import evidence, rules
        from metrics_agent.plugs.readers import bicompile
        from unittest import mock
        import yaml
        sources = {r['evidence'] for r in yaml.safe_load(bicompile.RULES.read_text())['rules']}
        with mock.patch.object(evidence, 'sources', return_value=(*sources, *evidence.CORE_SOURCES)):
            rule_table = rules.load(bicompile.RULES)
        return fc.compile_unit(unit, rule_table, 'duckdb', model=fc.prepare(facts))

    def test_group_tie_dates_count_and_total(self):
        result = self.compile('a', group=True)
        self.assertEqual(result.coverage, 'translated', result.reason)
        earlier = (2, 'b', datetime.date(2024, 1, 3), 2)
        self.assertEqual(sorted(duckdb.sql(result.sql).fetchall()), [('One', *earlier), ('Two', 0, None, None, None)])
        self.assertEqual(duckdb.sql(result.totals[0]['sql']).fetchall(), [earlier])
        result = self.compile('B')
        self.assertEqual(duckdb.sql(result.sql).fetchall(), [(1, 'later', datetime.date(2024, 1, 5), 2)])

    def test_selectedvalue_and_empty_fact(self):
        for sel in (['A', 'B'], ['A', 'C'], 'missing'):
            result = self.compile(sel)
            self.assertEqual(result.coverage, 'translated', result.reason)
            self.assertEqual(duckdb.sql(result.sql).fetchall(), [(None,) * 4])
        result = self.compile('a', empty=True)
        self.assertEqual(duckdb.sql(result.sql).fetchall(), [(0, None, None, None)])

    def test_unsupported_filter_and_wrong_reference(self):
        for args in ({'negated': True}, {'selected_column': 'code'}):
            result = self.compile('A', **args)
            self.assertNotIn('engine.dax_next_due_row', result.rules_used)
