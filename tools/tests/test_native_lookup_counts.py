"""Count the rows of a native lookup under a one-way fact selection."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPS = all(importlib.util.find_spec(n) for n in ('yaml', 'duckdb', 'sqlglot', 'jsonschema'))
if DEPS:
    sys.path.insert(0, str(ENGINE / 'src'))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(DEPS, 'requires the metrics runtime')
class NativeLookupCounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        languages = {r['evidence'] for r in yaml.safe_load(bicompile.RULES.read_text())['rules']}
        with mock.patch.object(evidence, 'sources', lambda: set(evidence.CORE_SOURCES) | languages):
            cls.rules = rules.load(bicompile.RULES)

    def compile_card(self, rate, selected='yes', direction='single', empty_lookup=False):
        def table(name, columns, sql):
            return {'name': name.lower(), 'logical_name': name, 'storage_mode': 'import',
                    'columns': [{'name': c, 'source_column': c} for c in columns],
                    'source_lineage': {'native_sql': sql, 'native_columns':
                                       [{'name': c, 'column': c} for c in columns]}}
        samples = table('Samples', ['batch', 'kept', 'id'],
                        "SELECT * FROM (VALUES (1,'yes',4),(1,'yes',4),(2,'no',5)) v(batch,kept,id)")
        batches = table('Batches', ['batch'],
                        'SELECT * FROM (VALUES (1),(2),(3),(4)) v(batch)' + (' WHERE FALSE' if empty_lookup else ''))
        measures = [{'name': name, 'formula_language': 'dax', 'formula': formula,
                     'aggregation': None, 'home_table': home} for name, formula, home in [
            ('Samples read', 'COALESCE(DISTINCTCOUNT(Samples[id]), 0)', 'Samples'),
            ('Batches covered', "COUNTROWS('Batches')", 'Batches'),
            ('Per batch', 'DIVIDE([Samples read], [Batches covered])', 'Samples')]]
        edge = {'kind': 'relationship', 'cardinality': 'M:1', 'cross_filter': direction,
                'from_table': 'Samples', 'to_table': 'Batches', 'from_column': 'batch',
                'to_column': 'batch', 'is_active': True}
        facts = {'vendor': 'powerbi', 'tables': [samples, batches], 'measures': measures,
                 'relationships': [edge]}
        home = samples if rate else batches
        unit = {'unit_id': 'u', 'measures': [measures[2 if rate else 1]], 'group_by': [],
                'join_graph': [edge], 'warehouse_tables': [home['name']],
                'filters': [{'stage': 'dimension', 'table': 'samples', 'column': 'kept',
                             'op': 'in', 'value': selected}],
                'native_source': {'logical': home['logical_name'],
                                  'sql': home['source_lineage']['native_sql'],
                                  'columns': {c['name']: c['name'] for c in home['columns']}}}
        reader = bicompile.FormulaCompiler()
        return reader.compile_unit(unit, self.rules, 'duckdb', model=reader.prepare(facts))

    def test_ratio_uses_distinct_selected_samples_per_available_batch(self):
        for selected, expected in [('yes', 0.25), ('none', 0)]:
            with self.subTest(selected=selected):
                result = self.compile_card(True, selected)
                self.assertEqual(result.coverage, 'translated', result.reason)
                self.assertEqual(duckdb.sql(result.sql).fetchall(), [(expected,)])

    def test_lookup_count_ignores_downstream_filter(self):
        result = self.compile_card(False, 'none')
        self.assertEqual(result.coverage, 'translated', result.reason)
        self.assertEqual(duckdb.sql(result.sql).fetchall(), [(4,)])

    def test_empty_denominator_is_blank(self):
        result = self.compile_card(True, empty_lookup=True)
        self.assertEqual(result.coverage, 'translated', result.reason)
        self.assertEqual(duckdb.sql(result.sql).fetchall(), [(None,)])

    def test_bidirectional_edge_requires_filtered_lookup(self):
        result = self.compile_card(True, direction='both')
        self.assertEqual(result.coverage, 'refused')
