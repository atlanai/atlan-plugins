"""Compile a Power BI measure with a disconnected, model-defined parameter table."""
import importlib.util
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPENDENCIES = all(importlib.util.find_spec(name) for name in ('sqlglot', 'yaml', 'jsonschema'))

if DEPENDENCIES:
    sys.path.insert(0, str(ENGINE / 'src'))
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(DEPENDENCIES, 'needs the metrics engine dependencies')
class PowerBIFixedTableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        table = yaml.safe_load(bicompile.RULES.read_text())
        languages = {r['evidence'] for r in table['rules']} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, 'sources', lambda: (*languages, *evidence.CORE_SOURCES)):
            cls.rules = rules.load(bicompile.RULES)
        cls.measure = {'name': 'Scaled', 'formula_language': 'dax',
                       'formula': 'SUM(Sales[amount]) * SELECTEDVALUE(Scale[factor], 1)'}
        cls.compiler = bicompile.FormulaCompiler()
        cls.model = cls.compiler.prepare({
            'tables': [{'name': 'Sales', 'columns': [{'name': 'amount', 'source_column': 'amount'}]},
                       {'name': 'Scale', 'columns': [{'name': 'factor', 'source_column': 'factor'}],
                        'fixed_rows': {'columns': ['factor'], 'rows': [[2], [3]]}}],
            'measures': [cls.measure], 'relationships': []})

    def compile_grouped(self, **overrides):
        unit = {'unit_id': 'u', 'warehouse_tables': ['Sales'], 'measures': [self.measure],
                'group_by': ['factor'], 'group_by_tables': ['Scale'], 'filters': []}
        return self.compiler.compile_unit({**unit, **overrides}, self.rules, 'sqlite',
                                          model=self.model)

    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE Sales AS SELECT 10 AS amount')

    def test_filtered_out_groups_have_a_reason(self):
        result = self.compile_grouped(filters=[
            {'table': 'Scale', 'column': 'factor', 'op': 'in', 'value': [5]}])
        self.assertEqual(result.coverage, 'refused')
        self.assertIn('keep none of its values', result.reason)
        self.assertFalse(result.sql)

    def test_empty_filter_card_preserves_the_slicer_selection(self):
        card = {'table': 'Scale', 'column': 'factor', 'op': 'filter',
                'value': None, 'value_kind': 'absent'}
        slicer = {'table': 'Scale', 'column': 'factor', 'op': 'in', 'value': [3]}
        result = self.compile_grouped(filters=[card, slicer])
        self.assertEqual(result.coverage, 'translated', result.reason)
        self.assertEqual(self.db.execute(result.sql).fetchall(), [(3, 30)])

        filtered = {**self.measure, 'formula': 'IF(ISFILTERED(Scale[factor]), 0, SUM(Sales[amount]))'}
        scalar = self.compile_grouped(group_by=[], group_by_tables=[], filters=[card],
                                      measures=[filtered])
        self.assertEqual(scalar.coverage, 'translated', scalar.reason)
        self.assertEqual(self.db.execute(scalar.sql).fetchall(), [(10,)])

    def test_grouped_and_capped_parameters_return_the_saved_values(self):
        full = self.compile_grouped()
        self.assertEqual(full.coverage, 'translated', full.reason)
        self.assertCountEqual(self.db.execute(full.sql).fetchall(), [(2, 20), (3, 30)])
        capped = self.compile_grouped(max_values_grouped=1)
        self.assertEqual(capped.coverage, 'partial')
        self.assertIn('variant_cap', capped.reason)
        self.assertEqual(self.db.execute(capped.sql).fetchall(), [(2, 20)])
