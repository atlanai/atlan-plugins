"""Physical relationship keys in the test for a dimension's unknown member."""
import importlib.util
from pathlib import Path
import sys
import unittest

ENGINE = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPENDENCIES = all(importlib.util.find_spec(p) for p in ('sqlglot', 'yaml', 'jsonschema'))

if DEPENDENCIES:
    sys.path.insert(0, str(ENGINE / 'src'))
    from metrics_agent.plugs.readers.bicompile.joins import _blank_member_test
    from metrics_agent.plugs.readers.bicompile.statements import _DIALECT


@unittest.skipUnless(DEPENDENCIES, 'the engine dependencies are not installed')
class BlankMemberKeysTest(unittest.TestCase):
    graph = [{'from_table': 'sites', 'to_table': 'visits', 'cardinality': '1:M',
              'columns': [{'from_column': 'Site "Code"', 'to_column': 'Site Code'},
                          {'from_column': 'AreaID', 'to_column': 'area_id'}]}]

    def predicate(self, graph, dialect):
        token = _DIALECT.set(dialect)
        try:
            return _blank_member_test('sites', graph)
        finally:
            _DIALECT.reset(token)

    @unittest.skipUnless(importlib.util.find_spec('duckdb'), 'duckdb is not installed')
    def test_blank_member_requires_an_unmatched_composite_key(self):
        import duckdb
        with duckdb.connect() as db:
            db.execute('CREATE TABLE sites ("Site ""Code""" INTEGER, AreaID INTEGER)')
            db.execute('CREATE TABLE visits ("Site Code" INTEGER, area_id INTEGER)')
            db.execute('INSERT INTO sites VALUES (7, 1), (8, 2)')
            db.execute('INSERT INTO visits VALUES (7, 1), (8, 2)')
            sql = 'SELECT ' + self.predicate(self.graph, 'duckdb')
            self.assertFalse(db.execute(sql).fetchone()[0])
            db.execute('INSERT INTO visits VALUES (7, 2)')
            self.assertTrue(db.execute(sql).fetchone()[0])

    def test_dialect_delimiters_and_ordinary_key_case(self):
        graph = [{'from_table': 'visits', 'to_table': 'sites', 'cardinality': 'M:1',
                  'from_column': 'Site `Code`', 'to_column': 'SiteID'}]
        self.assertIn('y_.SiteID = x_.`Site ``Code```', self.predicate(graph, 'databricks'))
        self.assertIn('y_.SiteID = x_."Site `Code`"', self.predicate(graph, 'snowflake'))
