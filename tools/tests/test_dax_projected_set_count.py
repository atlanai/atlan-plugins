"""Count keys across independently filtered fact rows, at the visual's own grain."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPS = all(importlib.util.find_spec(k) for k in ('duckdb', 'yaml', 'sqlglot', 'jsonschema'))
if DEPS:
    sys.path.insert(0, str(ENGINE / 'src'))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(DEPS, 'requires the metrics engine runtime')
class ProjectedSetCountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = yaml.safe_load(bicompile.RULES.read_text())['rules']
        sources = {r['evidence'] for r in rows} | set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, 'sources', lambda: tuple(sources)):
            cls.rules = rules.load(bicompile.RULES)

    def count(self, operation, *, grouped=False, months=(1, 2, 3), distinct=True,
              right_type='string', calculated=False):
        op = f'{operation}(a,b)'
        if distinct:
            op = f'DISTINCT({op})'
        formula = ('VAR a = SELECTCOLUMNS(FILTER(Issues, NOT ISBLANK(Issues[actor])),'
                   ' "k", Issues[actor]) VAR b = SELECTCOLUMNS(FILTER(Changes,'
                   ' NOT ISBLANK(Changes[owner])), "different name", Changes[owner])'
                   f' RETURN COALESCE(COUNTROWS({op}),0)')
        cols = {'issues': {'period', 'actor'}, 'changes': {'bucket', 'owner'}, 'periods': {'n'}}
        graph = [{'from_table': t, 'from_column': c, 'to_table': 'periods', 'to_column': 'n',
                  'cardinality': 'M:1', 'is_active': True, 'kind': 'relationship'}
                 for t, c in [('issues', 'period'), ('changes', 'bucket')]]
        unit = {'warehouse_tables': ['issues', 'periods'], 'group_by': ['n'] if grouped else [],
                'group_by_tables': ['periods'] if grouped else [], 'join_graph': graph,
                'filters': [{'table': 'periods', 'column': 'n', 'op': 'in', 'stage': 'dimension',
                             'value': list(months)}], 'blank_rows': 'hidden',
                'measures': [{'name': 'Population', 'formula': formula, 'formula_language': 'dax'}]}
        return bicompile.compile_unit(unit, self.rules, 'duckdb', columns=cols,
                                     table_of={t: t for t in cols}, measures={'population': formula},
                                     model_graph=graph, text_key=True,
                                     row_formulas={'changes[owner]'} if calculated else set(),
                                     types={('issues', 'actor'): 'string',
                                            ('changes', 'owner'): right_type,
                                            ('periods', 'n'): 'int64'})

    def test_counts_across_periods_and_at_each_period(self):
        with duckdb.connect() as db:
            db.execute('CREATE TABLE periods AS SELECT * FROM (VALUES (1),(2),(3),(4)) v(n)')
            db.execute("CREATE TABLE issues AS SELECT * FROM "
                       "(VALUES (1,'x '),(1,'X'),(2,'y'),(2,NULL),(4,'outside')) v(period,actor)")
            db.execute("CREATE TABLE changes AS SELECT * FROM "
                       "(VALUES (1,'z'),(2,'x'),(2,'X '),(4,'outside')) v(bucket,owner)")
            for op, whole, grouped in [('UNION', 3, [2, 2, 0]), ('INTERSECT', 1, [0, 0, 0]),
                                       ('EXCEPT', 1, [1, 1, 0])]:
                for by, expected in [(False, [(whole,)]), (True, list(enumerate(grouped, 1)))]:
                    with self.subTest(op=op, grouped=by):
                        result = self.count(op, grouped=by)
                        self.assertEqual(result.coverage, 'translated', result.reason)
                        self.assertEqual(sorted(db.execute(result.sql).fetchall()), expected)
            raw = self.count('UNION', distinct=False)
            self.assertEqual(raw.coverage, 'translated', raw.reason)
            self.assertEqual(db.execute(raw.sql).fetchall(), [(6,)])

    def test_incompatible_key_types_and_duplicate_left_set_operations_are_refused(self):
        self.assertFalse(self.count('UNION', right_type='int64').sql)
        self.assertFalse(self.count('UNION', calculated=True).sql)
        for op in ('INTERSECT', 'EXCEPT'):
            self.assertFalse(self.count(op, distinct=False).sql)
