"""VALUES includes the unknown member reached across a two-way relationship."""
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
class ReachedBlankValueTest(unittest.TestCase):
    def test_only_values_counts_the_unknown_member(self):
        rows = yaml.safe_load(bicompile.RULES.read_text())['rules']
        languages = {r['evidence'] for r in rows} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, 'sources', lambda: (*languages, *evidence.CORE_SOURCES)):
            rulebook = rules.load(bicompile.RULES)
        formulas = {'members': 'COUNTROWS(VALUES(Teams[id]))', 'physical': 'COUNTROWS(Teams)',
                    'distinct ids': 'COUNTROWS(DISTINCT(Teams[id]))',
                    'names': 'COUNTROWS(VALUES(Teams[label]))'}
        graph = [{'kind': 'relationship', 'is_active': True, 'cardinality': 'M:1',
                  'cross_filter': 'both', 'from_table': 'shifts', 'from_column': 'team_id',
                  'to_table': 'teams', 'to_column': 'id'}]
        unit = {'unit_id': 'u', 'warehouse_tables': ['teams', 'shifts'],
                'group_by': ['zone'], 'group_by_tables': ['shifts'],
                'filters': [], 'join_graph': graph, 'blank_rows': 'hidden',
                'measures': [{'name': key, 'aggregation': None, 'formula_language': 'dax',
                              'formula': f} for key, f in formulas.items()]}
        result = bicompile.compile_unit(
            unit, rulebook, 'duckdb', columns={'teams': {'id', 'label'}, 'shifts': {'team_id', 'zone'}},
            table_of={'teams': 'teams', 'shifts': 'shifts'}, model_graph=graph, measures=formulas)
        self.assertTrue(result.sql, result.reason)
        with duckdb.connect() as db:
            db.execute('CREATE TABLE teams (id INTEGER, label VARCHAR)')
            db.execute("INSERT INTO teams VALUES (1, 'first'), (2, NULL), (3, 'unused')")
            db.execute('CREATE TABLE shifts (team_id INTEGER, zone VARCHAR)')
            db.execute("INSERT INTO shifts VALUES (1,'known'), (1,'mixed'), (99,'mixed'), "
                       "(98,'unknown'), (NULL,'unknown'), (2,'blank label'), (99,'blank label')")
            cur = db.execute(result.sql)
            self.assertEqual([c[0] for c in cur.description],
                             ['zone', 'members', 'physical', 'distinct_ids', 'names'])
            self.assertEqual(set(cur.fetchall()), {
                ('known', 1, 1, 1, 1), ('mixed', 2, 1, 1, 2),
                ('unknown', 1, None, None, 1), ('blank label', 2, 1, 1, 1)})
