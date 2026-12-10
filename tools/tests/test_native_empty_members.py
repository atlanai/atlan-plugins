"""Count visible lookup keys whose related distinct count is zero."""
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPS = all(importlib.util.find_spec(n) for n in ('duckdb', 'yaml', 'sqlglot', 'jsonschema'))
if DEPS:
    sys.path.insert(0, str(ENGINE / 'src'))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(DEPS, 'requires the metrics runtime')
class EmptyMembers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        languages = {r['evidence'] for r in yaml.safe_load(bicompile.RULES.read_text())['rules']}
        with mock.patch.object(evidence, 'sources', lambda: set(evidence.CORE_SOURCES) | languages):
            cls.rules = rules.load(bicompile.RULES)

    def card(self, selected='red', coalesce=True, slots='(1),(2),(3),(4)',
             readings="(1,8,'red'),(1,8,'red'),(2,NULL,'red'),(3,8,'blue')",
             predicate='[Signals] = 0', direction='single', no_rows=False):
        def table(name, cols, sql):
            return {'name': name.lower(), 'logical_name': name, 'storage_mode': 'import',
                    'columns': [{'name': k, 'source_column': v, 'data_type': t} for k, v, t in cols],
                    'source_lineage': {'native_sql': sql, 'native_columns':
                                       [{'name': k, 'column': v} for k, v, t in cols]}}
        lookup = table('Slots', [('Slot Key', 'Key Code', 'int64')],
                       'SELECT * FROM (VALUES ' + slots + ') v("Key Code")')
        fact = table('Readings', [('Slot ID', 'Slot No', 'int64'), ('Tag', 'tag', 'string'),
                                 ('Reading', 'id', 'int64')],
                     'SELECT * FROM (VALUES ' + readings + ') v("Slot No",id,tag)')
        if no_rows:
            for table_ in (lookup, fact):
                table_['source_lineage']['native_sql'] += ' WHERE FALSE'
        formula = "COUNTROWS(FILTER(VALUES('Slots'[Slot Key]), " + predicate + "))"
        if coalesce:
            formula = 'COALESCE(' + formula + ', 0)'
        measures = [{'name': name, 'formula_language': 'dax', 'formula': expr,
                     'aggregation': None, 'home_table': 'Readings'} for name, expr in [
                         ('Signals', 'COALESCE(DISTINCTCOUNT(Readings[Reading]),0)'),
                         ('Unoccupied', formula)]]
        edge = {'from_table': 'Readings', 'from_column': 'Slot ID', 'to_table': 'Slots',
                'to_column': 'Slot Key', 'kind': 'relationship', 'cardinality': 'M:1',
                'cross_filter': direction, 'is_active': True}
        facts = {'vendor': 'powerbi', 'tables': [fact, lookup], 'relationships': [edge],
                 'measures': measures}
        unit = {'unit_id': 'u', 'measures': measures[-1:], 'warehouse_tables': ['readings'],
                'join_graph': [edge], 'group_by': [], 'filters': [
                    {'stage': 'dimension', 'column': 'tag', 'table': 'readings',
                     'op': 'in', 'value': selected}],
                'native_source': {'logical': 'Readings', 'sql': fact['source_lineage']['native_sql'],
                                  'columns': {c['name']: c['source_column'] for c in fact['columns']}}}
        reader = bicompile.FormulaCompiler()
        return reader.compile_unit(unit, self.rules, 'duckdb', model=reader.prepare(facts))

    def expect(self, expected, **options):
        result = self.card(**options)
        self.assertEqual(result.coverage, 'translated', result.reason)
        self.assertEqual(duckdb.sql(result.sql).fetchall(), [(expected,)])

    def test_repeated_ids_and_blank_ids_both_occupy_members(self):
        self.expect(2)
        self.expect(3, selected='blue')
        self.expect(4, selected='absent')
        self.expect(4, selected=[])

    def test_orphan_keys_share_one_unknown_member(self):
        orphan_rows = "(8,9,'blue'),(9,8,'blue'),(NULL,NULL,'green'),(1,7,'red')"
        self.expect(4, readings=orphan_rows)
        self.expect(4, readings=orphan_rows, selected='green')
        self.expect(5, readings=orphan_rows, selected='absent', slots='(1),(2),(3),(4),(NULL)')

    def test_empty_count_retains_blank_until_coalesced(self):
        self.expect(None, slots='(1),(2)', readings="(1,3,'red'),(2,3,'red')", coalesce=False)
        self.expect(0, slots='(1),(2)', readings="(1,3,'red'),(2,3,'red')")

    def test_empty_lookup_and_fact(self):
        self.expect(0, no_rows=True)
        self.expect(None, no_rows=True, coalesce=False)

    def test_requires_measure_context_transition_and_one_way_relationship(self):
        for options in ({'predicate': 'DISTINCTCOUNT(Readings[Reading]) = 0'},
                        {'direction': 'both'}):
            with self.subTest(options=options):
                self.assertEqual(self.card(**options).coverage, 'refused')
