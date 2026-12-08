"""Typed equality inside CALCULATE filters on a numeric grouping column."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

ENGINE = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
READY = all(importlib.util.find_spec(name) for name in ('duckdb', 'sqlglot', 'yaml', 'jsonschema'))
if READY:
    sys.path.insert(0, str(ENGINE / 'src'))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence
    from metrics_agent.lib import rules as R
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(READY, 'needs the metrics engine dependencies')
class BlankFilterEqualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        languages = {r['evidence'] for r in yaml.safe_load(bicompile.RULES.read_text())['rules']}
        with mock.patch.object(evidence, 'sources', lambda: (*languages, *evidence.CORE_SOURCES)):
            cls.rules = R.load(bicompile.RULES)

    def compile(self, condition, *, keep=True, kind='int64', show_count=False):
        predicate = f'KEEPFILTERS({condition})' if keep else condition
        unit = {'unit_id': 'u', 'warehouse_tables': ['events'], 'group_by': ['priority'],
                'group_by_tables': ['events'], 'filters': [], 'join_graph': [],
                'measures': [{'name': 'N', 'aggregation': None, 'formula_language': 'dax',
                              'formula': f'CALCULATE(COUNTROWS(Events), {predicate})'}]}
        if show_count:
            unit['measures'].insert(0, {'name': 'All events', 'aggregation': None,
                                        'formula_language': 'dax', 'formula': 'COUNTROWS(Events)'})
        return bicompile.compile_unit(unit, self.rules, 'duckdb', columns={'events': {'priority'}},
                                      table_of={'events': 'events'}, types={('events','priority'): kind})

    def test_count_intersection_and_replacement_of_blank_and_zero(self):
        with duckdb.connect() as db:
            db.execute('CREATE TABLE events(priority INTEGER)')
            db.execute('INSERT INTO events VALUES (NULL), (NULL), (0), (-2), (3)')
            for expression, keep, expected in [
                    ('Events[priority] == 0', True, {(0, 1)}),
                    ('Events[priority] == -2', True, {(-2, 1)}),
                    ('Events[priority] == BLANK()', True, {(None, 2)}),
                    ('Events[priority] = BLANK()', True, {(None, 2), (0, 1)}),
                    ('Events[priority] == 0', False, {(None, 1), (0, 1), (-2, 1), (3, 1)}),
                    ('Events[priority] = BLANK()', False, {(None, 3), (0, 3), (-2, 3), (3, 3)})]:
                with self.subTest(expression=expression, keep=keep):
                    result = self.compile(expression, keep=keep, show_count=True)
                    self.assertTrue(result.sql, result.reason)
                    groups = {None: 2, 0: 1, -2: 1, 3: 1}
                    self.assertEqual(set(db.execute(result.sql).fetchall()),
                                     {(group, count, dict(expected).get(group)) for group, count in groups.items()})

    def test_no_numeric_coercion_on_an_unknown_or_text_column(self):
        for kind in ('', 'string'):
            for condition in ('Events[priority] == 0', 'Events[priority] = BLANK()'):
                with self.subTest(kind=kind, condition=condition):
                    self.assertFalse(self.compile(condition, kind=kind).sql)
