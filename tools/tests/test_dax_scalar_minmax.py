"""Execute two-value DAX MIN and MAX alongside their one-column aggregates."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock


ENGINE = (Path(__file__).resolve().parents[2] /
          'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine')
DEPENDENCIES = all(importlib.util.find_spec(name)
                   for name in ('duckdb', 'sqlglot', 'yaml', 'jsonschema'))
if DEPENDENCIES:
    sys.path.insert(0, str(ENGINE / 'src'))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(DEPENDENCIES, 'the engine dependencies are not installed')
class ScalarMinMaxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = yaml.safe_load(bicompile.RULES.read_text())['rules']
        languages = {r['evidence'] for r in rows} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, 'sources', lambda: (*languages, *evidence.CORE_SOURCES)):
            cls.rules = rules.load(bicompile.RULES)

    def compile(self, formulas, grouped=False):
        types = {'points': 'int64', 'team': 'string'}
        unit = {'unit_id': 'u', 'warehouse_tables': ['scores'], 'filters': [], 'join_graph': [],
                'group_by': ['team'] if grouped else [], 'group_by_tables': ['scores'] if grouped else [],
                'measures': [{'name': f'result{i}', 'aggregation': None, 'formula_language': 'dax',
                              'formula': expr} for i, expr in enumerate(formulas)]}
        return bicompile.compile_unit(unit, self.rules, 'duckdb', columns={'scores': set(types)},
                                      table_of={'scores': 'scores'}, measures={'total': 'SUM(Scores[points])'},
                                      types={('scores', k): v for k, v in types.items()})

    def execute(self, formulas, grouped=False):
        got = self.compile(formulas, grouped)
        self.assertTrue(got.sql, got.reason)
        with duckdb.connect() as db:
            db.execute('CREATE TABLE scores (points INTEGER, team VARCHAR)')
            db.execute("INSERT INTO scores VALUES (-7,'loss'), (7,'gain'), (0,'tie'), (NULL,'empty')")
            return set(db.execute(got.sql).fetchall())

    def test_numeric_and_blank_select_the_winning_operand(self):
        for fn, bound in [('MAX', -8), ('MIN', 9)]:
            with self.subTest(fn=fn):
                args = [f'{fn}(BLANK(), BLANK())', f'{fn}(0, BLANK())', f'{fn}(BLANK(), 0)',
                        f'{fn}({bound}, BLANK())', f'{fn}(BLANK(), {bound})',
                        f'{fn}("", BLANK())', f'{fn}(BLANK(), "")']
                self.assertEqual(self.execute(args), {(None, 0, 0, None, None, '', '')})

    def test_scalar_measure_and_one_argument_aggregates(self):
        forms = ['MIN([Total], 3)', 'MAX([Total], -3)', 'MIN(Scores[points])',
                 'MAX(Scores[points])']
        self.assertEqual(self.execute(forms, grouped=True), {
            ('empty', None, None, None, None), ('gain', 3, 7, 7, 7),
            ('loss', -7, -3, -7, -7), ('tie', 0, 0, 0, 0)})

    def test_mixed_types_and_model_collation_are_refused(self):
        for expr in ('MIN(TRUE(), 0)', 'MAX([Total] > 0, 1)', 'MIN("East", "West")',
                     'MAX(DATE(2020, 1, 1), 0)'):
            with self.subTest(expr=expr):
                got = self.compile([expr])
                self.assertFalse(got.sql)
                self.assertIn('two-value', got.reason)
