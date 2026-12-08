"""A set captured from the many side restricts the related totals once per key."""
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
sys.path.insert(0, str(ENGINE / 'src'))
NEEDS = ('duckdb', 'sqlglot', 'yaml', 'jsonschema')


@unittest.skipUnless(all(importlib.util.find_spec(n) for n in NEEDS), 'requires engine dependencies')
class CapturedRelatedKeysTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import yaml
        from metrics_agent.lib import evidence, rules
        from metrics_agent.plugs.readers import bicompile
        origins = {r['evidence'] for r in yaml.safe_load(bicompile.RULES.read_text())['rules']}
        with mock.patch.object(evidence, 'sources', lambda: (*origins, *evidence.CORE_SOURCES)):
            cls.rules = rules.load(bicompile.RULES)

    def compile(self, filters=(), groups=(), target='Site[code]', bidirectional=False, text=False):
        from metrics_agent.plugs.readers import bicompile
        formula = ('VAR visited = VALUES ( Visit[station] ) RETURN '
                   f'CALCULATE ( SUM ( Site[capacity] ), KEEPFILTERS ( TREATAS ( visited, {target} ) ) )')
        edge = dict(from_table='visits', from_column='station', to_table='sites', to_column='code',
                    cardinality='M:1', cross_filter='both' if bidirectional else 'single', is_active=True)
        unit = dict(warehouse_tables=['visits', 'sites'], group_by=list(groups),
                    group_by_tables=['visits']*len(groups), filters=list(filters), join_graph=[edge],
                    measures=[dict(name='Capacity in use', formula=formula, formula_language='dax')])
        return bicompile.compile_unit(unit, self.rules, 'duckdb', columns={
            'visits': {'station', 'shift'}, 'sites': {'code', 'capacity', 'region'}},
            types={('visit', 'station'): 'text', ('site', 'code'): 'text',
                   ('visit', 'shift'): 'text'} if text else {}, text_key=text,
            table_of={'visit': 'visits', 'site': 'sites'}, measures={'capacity in use': formula})

    def setUp(self):
        import duckdb
        self.db = duckdb.connect()
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE sites(code INTEGER, capacity INTEGER, region VARCHAR)")
        self.db.execute("INSERT INTO sites VALUES (1,12,'W'), (2,12,'W'), (3,70,'E'), (4,95,'W')")
        self.db.execute("CREATE TABLE visits(station INTEGER, shift VARCHAR)")
        self.db.execute("INSERT INTO visits VALUES (1,'am'), (1,'am'), (2,'am'), (1,'pm'), (3,'pm'), (9,'am')")

    def values(self, filters=(), groups=()):
        result = self.compile(filters, groups)
        self.assertTrue(result.sql, result.reason)
        return sorted(self.db.execute(result.sql).fetchall())

    def test_same_amount_distinct_keys_and_missing_matches(self):
        self.assertEqual(self.values(), [(94,)])
        self.assertEqual(self.values([dict(table='sites', column='region', op='in', value='W')]), [(24,)])
        for station, expected in [(1, 12), (4, None), (9, None)]:
            with self.subTest(station=station):
                self.assertEqual(self.values([dict(table='sites', column='code', op='in', value=station)]),
                                 [(expected,)])

    def test_keys_are_distinct_in_each_visible_group(self):
        self.assertEqual(self.values(groups=['shift']), [('am', 24), ('pm', 82)])
        self.assertEqual(self.values([dict(table='visits', column='shift', op='in', value='pm')]), [(82,)])

    def test_imported_text_keys_and_blank_key(self):
        self.db.execute("ALTER TABLE sites ALTER code TYPE VARCHAR")
        self.db.execute("ALTER TABLE visits ALTER station TYPE VARCHAR")
        self.db.execute("INSERT INTO sites VALUES ('Hull', 5, 'W'), (NULL, 3, 'W')")
        self.db.execute("INSERT INTO visits VALUES ('hull', 'AM'), ('HULL ', 'Am'), (NULL, 'am')")
        result = self.compile(groups=['shift'], text=True)
        self.assertTrue(result.sql, result.reason)
        rows = {label.lower(): capacity for label, capacity in self.db.execute(result.sql).fetchall()}
        self.assertEqual(rows, {'am': 32, 'pm': 82})

    def test_native_routing_requires_the_exact_edge_and_rejects_outer_iterators(self):
        from metrics_agent.plugs.readers.mquery import native_lookup_aggregates
        edge = dict(from_table='Visit', from_column='station', to_table='Site', to_column='code')
        formulas = {'available': ('var seen = values(Visit[station]) return calculate(sum(Site[capacity]), '
                                  'keepfilters(treatas(seen, Site[code])))'),
                    'spent': 'SUM(Visit[duration])', 'left': '[available] - [spent]',
                    'outer': 'SUMX(VALUES(Visit[station]), [left])'}
        measures = {k: dict(formula=f, formula_language='dax', home_table='Visit')
                    for k, f in formulas.items()}
        self.assertTrue(native_lookup_aggregates(['available', 'spent', 'left'], measures, 'visit', edge))
        self.assertFalse(native_lookup_aggregates(['available', 'outer'], measures, 'visit', edge))
        self.assertFalse(native_lookup_aggregates(['available'], measures, 'visit', dict(edge, to_column='area')))

    def test_unproven_target_or_direction_stays_untranslated(self):
        for options in [dict(target='Site[capacity]'), dict(bidirectional=True)]:
            with self.subTest(options=options):
                self.assertFalse(self.compile(**options).sql)
