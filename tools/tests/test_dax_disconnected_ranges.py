"""A disconnected interval table describes overlapping, open-ended bands."""
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENG = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPS = all(importlib.util.find_spec(k) for k in ('duckdb', 'yaml', 'sqlglot', 'jsonschema'))
if DEPS:
    sys.path.insert(0, str(ENG / 'src'))
    import duckdb
    import yaml
    from metrics_agent.lib import evidence, rules
    from metrics_agent.plugs.readers import bicompile
    from metrics_agent.plugs.readers.bicompile.reader_hooks import FormulaCompiler


@unittest.skipUnless(DEPS, 'needs engine dependencies')
class RangeInventoryTest(unittest.TestCase):
    def compile(self, measure='Visible', group=None, selected=None, relationship=False, missing_field="Cases[Due]"):
        def table(role, cs, sql):
            return {'name':role, 'logical_name':role, 'storage_mode':'import', 'columns':[
                {'name':n, 'source_column':n, 'data_type':t, 'is_calculated':False} for n, t in cs],
                'source_lineage':{'native_sql':sql, 'native_columns':[{'name':n, 'column':n} for n, t in cs]}}
        dates = table('Ends', [('Day', 'datetime'), ('Period', 'string')], """SELECT * FROM
        (VALUES (DATE '2023-04-30','Empty'), (DATE '2024-04-30','Early'),
        (DATE '2025-04-30','Late')) AS d("Day","Period")""")
        bands = table('Slots', [('Label', 'string'), ('Lo', 'int64'), ('Hi', 'int64')], """SELECT * FROM
        (VALUES ('A',0,2),('B',2,NULL),('Before',NULL,-1),('Never',NULL,NULL)) AS d("Label","Lo","Hi")""")
        fact = table('Cases', [('Id', 'int64'), ('Due', 'datetime'), ('Begin', 'datetime'), ('End', 'datetime'), ('Team', 'string')], """SELECT * FROM
        (VALUES (1,TIMESTAMP '2025-04-28',DATE '2025-01-01',NULL::DATE,'X'),
        (1,TIMESTAMP '2025-04-28',DATE '2025-01-01',NULL,'X'),
        (2,TIMESTAMP '2025-04-30 05:00',DATE '2025-01-01',NULL,'Y'),
        (3,NULL,DATE '2025-01-01',NULL,'Y'),
        (3,NULL,DATE '2025-01-01',NULL,'Y'),
        (NULL,NULL,DATE '2024-01-01',DATE '2025-03-01','X'),
        (4,NULL,DATE '2025-01-01',DATE '2025-02-01','Z'),
        (NULL,TIMESTAMP '2025-04-30',DATE '2025-01-01',NULL,'X')) AS t("Id","Due","Begin","End","Team")""")
        formulas = {'Pending':'''VAR U = MAX(Ends[Day]) + 1
        RETURN CALCULATE(DISTINCTCOUNT(Cases[Id]),FILTER(Cases,Cases[Begin] < U && (ISBLANK(Cases[End]) || Cases[End] >= U)))''',
        'Range hits':'''VAR Snapshot = MAX(Ends[Day]) RETURN SUMX(Slots,
        VAR A=Slots[Lo] VAR B=Slots[Hi] VAR EmptySlot=Slots[Label]="Never"
        RETURN CALCULATE([Pending], FILTER(VALUES(Cases[Due]),
        VAR T=Cases[Due] VAR Days=INT(Snapshot-T)
        RETURN IF(ISBLANK(T), EmptySlot, NOT(EmptySlot) && (ISBLANK(A)||Days>=A) && (ISBLANK(B)||Days<=B)))))''',
        'Visible':'COALESCE([Range hits],0)', 'Fraction':'DIVIDE([Visible],[Pending])'}
        formulas['Missing'] = f'COALESCE(CALCULATE([Pending], KEEPFILTERS(ISBLANK({missing_field}))), 0)'
        requested = [measure] if isinstance(measure, str) else measure
        ms = [{'name':k, 'formula_language':'dax', 'formula':v, 'home_table':'Cases'} for k, v in formulas.items()]
        cols = [] if group is None else [group[1]]
        filters = [] if selected is None else [{'column':'Label', 'table':'Slots', 'scope':'slicer', 'stage':'dimension', 'op':'in', 'value':selected}]
        usage = {'unit_id':'u', 'columns':cols, 'column_tables':[] if not group else [group[0]], 'filters':filters}
        facts = {'vendor':'powerbi', 'tables':[dates, bands, fact], 'measures':ms, 'usage':[usage],
               'relationships':[{'from_table':'Cases', 'to_table':'Slots', 'from_column':'Id', 'to_column':'Lo'}] if relationship else [], 'parameters':[]}
        native = {'logical':'Cases', 'sql':fact['source_lineage']['native_sql'], 'columns':{c['name']:c['name'] for c in fact['columns']}}
        u = {'unit_id':'u', 'measures':[next(m for m in ms if m['name'] == name) for name in requested], 'group_by':cols, 'filters':[],
           'blank_rows':'hidden', 'native_source':native, 'warehouse_tables':['Cases'], 'join_graph':[],
           'top_n':None, 'totals':[{'kind':'grand_total', 'group_by':[]}] if group else []}
        fc = FormulaCompiler()
        langs = {r['evidence'] for r in yaml.safe_load(bicompile.RULES.read_text())['rules']}
        with mock.patch.object(evidence, 'sources', return_value=(*langs, *evidence.CORE_SOURCES)):
            return fc.compile_unit(u, rules.load(bicompile.RULES), 'duckdb', model=fc.prepare(facts))
    def rows(self, **kw):
        r = self.compile(**kw)
        self.assertTrue(r.sql, r.reason)
        return duckdb.sql(r.sql).fetchall()
    def test_each_range_counts_its_own_distinct_keys(self):
        self.assertEqual(self.rows(), [(5,)])
        self.assertEqual(self.rows(selected=['A', 'Never']), [(3,)])
        self.assertEqual(self.rows(selected=['Missing']), [(0,)])
        self.assertEqual(self.rows(measure='Fraction'), [(1.25,)])
    def test_group_domains_and_total_are_evaluated_at_their_own_grain(self):
        self.assertEqual(sorted(self.rows(group=('Slots', 'Label'))), [('A', 2), ('B', 1), ('Before', 1), ('Never', 1)])
        r = self.compile(group=('Cases', 'Team'))
        self.assertTrue(r.sql, r.reason)
        self.assertEqual(sorted(duckdb.sql(r.sql).fetchall()), [('X', 3), ('Y', 2), ('Z', 0)])
        self.assertEqual(duckdb.sql(r.totals[0]['sql']).fetchall(), [(5,)])
    def test_connected_range_table_stays_outside_rule(self):
        self.assertFalse(self.compile(relationship=True).sql)

    def test_mixed_snapshot_counts_at_each_close_and_total(self):
        result = self.compile(measure=['Visible', 'Pending', 'Missing'],
                              selected=['A', 'B'], group=('Ends', 'Period'))
        self.assertTrue(result.sql, result.reason)
        self.assertEqual(sorted(duckdb.sql(result.sql).fetchall()), [
            ('Early', 0, 1, 1), ('Empty', 0, None, 0), ('Late', 3, 4, 1)])
        self.assertEqual(duckdb.sql(result.totals[0]['sql']).fetchall(), [(3, 4, 1)])

    def test_mixed_snapshot_requires_the_same_stored_fact_date(self):
        for field in ('Ends[Day]', 'Cases[End]'):
            with self.subTest(field=field):
                result = self.compile(measure=['Visible', 'Missing'], missing_field=field)
                self.assertFalse(result.sql)
