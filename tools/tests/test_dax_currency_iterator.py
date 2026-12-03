"""Execute row-level currency arithmetic with the types declared by a synthetic DAX model."""
from decimal import Decimal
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
class CurrencyIteratorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = yaml.safe_load(bicompile.RULES.read_text())['rules']
        languages = {r['evidence'] for r in rows} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, 'sources', lambda: (*languages, *evidence.CORE_SOURCES)):
            cls.rules = rules.load(bicompile.RULES)

    def evaluate(self, expression, values):
        types = {'unit fee': 'decimal', 'units': 'int64', 'factor': 'double'}
        measure = {'name': 'charge', 'aggregation': None, 'formula_language': 'dax',
                   'formula': f'SUMX ( Fees, {expression} )'}
        unit = {'unit_id': 'u', 'warehouse_tables': ['fees'], 'group_by': [], 'filters': [],
                'join_graph': [], 'measures': [measure]}
        got = bicompile.compile_unit(unit, self.rules, 'duckdb', columns={'fees': set(types)},
                                     table_of={'fees': 'fees'},
                                     types={('fees', k): v for k, v in types.items()})
        self.assertTrue(got.sql, got.reason)
        with duckdb.connect() as db:
            db.execute('CREATE TABLE fees ("unit fee" DECIMAL(19, 4), units BIGINT, factor DOUBLE)')
            db.executemany('INSERT INTO fees VALUES (?, ?, ?)', values)
            return db.execute(got.sql).fetchone()[0]

    def test_round_each_row_before_summing(self):
        data = [('2.0001', 3, 0.125)] * 8 + [(None, 3, 0.125)]
        for expr, expected in (
            ('Fees[unit fee] / (2)', '8.0008'),
            ('(Fees[units] * Fees[unit fee]) / 2', '24.0016'),
            ('Fees[factor] * Fees[unit fee]', '2.0000'),
        ):
            with self.subTest(expr=expr):
                self.assertEqual(self.evaluate(expr, data), Decimal(expected))

    def test_exact_large_negative_quotient(self):
        self.assertEqual(self.evaluate('Fees[unit fee] / -2', [('800000000000001.0001', 1, 1)]),
                         Decimal('-400000000000000.5001'))

    def test_currency_denominator_and_float_stay_unrounded(self):
        data = [('4.0000', 1, 0.00012)]
        self.assertAlmostEqual(self.evaluate('Fees[factor] / Fees[unit fee]', data), 0.00003)
        self.assertAlmostEqual(self.evaluate('Fees[factor] / 2', data), 0.00006)
