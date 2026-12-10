"""A grouped daily exposure uses the lookup domain and a scoped distinct count."""
from tools.tests import test_native_lookup_counts as native
import unittest

if native.DEPS:
    import duckdb
    from metrics_agent.plugs.readers import bicompile


@unittest.skipUnless(native.DEPS, 'requires the metrics runtime')
class GroupedLookupExposure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native.NativeLookupCounts.setUpClass()
        cls.rules = native.NativeLookupCounts.rules

    def result(self, selected='ok', mode=2, direction='single', ratio_only=False):
        def table(name, sql, columns):
            return {'name': name.lower(), 'logical_name': name, 'storage_mode': 'import',
                    'source_lineage': {'native_sql': sql, 'native_columns':
                        [{'name': k, 'column': k} for k, t in columns]},
                    'columns': [{'name': k, 'source_column': k, 'data_type': t} for k,t in columns]}
        shifts = table('Shifts', """SELECT * FROM (VALUES
            (DATE '2020-01-03','A'),(DATE '2020-01-04','A'),
            (DATE '2020-01-05','B')) t(dt,section)""", [('dt','dateTime'),('section','string')])
        shifts['columns'].append({'name':'class','source_column':None,'is_calculated':True,'data_type':'string',
            'formula_language':'dax','formula':f'IF(WEEKDAY(Shifts[dt],{mode})>=6,"Off","On")'})
        scans = table('Scans', """SELECT * FROM (VALUES
            (DATE '2020-01-03','x','ok'),(DATE '2020-01-03','X','ok'),
            (DATE '2020-01-03',NULL,'ok'),(DATE '2020-01-04','x','ok'),
            (DATE '2020-01-05','z','skip'),(DATE '2020-01-06','w','skip')
            ) t(d,id,state)""", [('d','dateTime'),('id','string'),('state','string')])
        edge = {'kind':'relationship','cardinality':'M:1','cross_filter':direction,
                'is_active':True,'from_table':'Scans','from_column':'d','to_table':'Shifts','to_column':'dt'}
        measures = [{'name':n,'formula':f,'formula_language':'dax','aggregation':None}
                    for n,f in [('Readers','COALESCE(DISTINCTCOUNT(Scans[id]), 0)'),
                                ('Days',"COUNTROWS('Shifts')"),('Rate','DIVIDE([Readers],[Days])')]]
        facts = {'vendor':'powerbi','tables':[scans,shifts],'measures':measures,'relationships':[edge]}
        unit = {'unit_id':'u','group_by':['section','class'],'group_by_tables':['shifts','shifts'],
                'warehouse_tables':['scans','shifts'],'join_graph':[dict(edge,from_table='scans',to_table='shifts')],
                'measures':measures[-1:] if ratio_only else measures,'blank_rows':'hidden',
                'filters':[{'stage':'dimension','table':'scans','column':'state','op':'in','value':selected}],
                'totals':[{'kind':'grand_total','group_by':[]}]}
        reader = bicompile.FormulaCompiler()
        return reader.compile_unit(unit,self.rules,'duckdb',model=reader.prepare(facts))

    def test_lookup_groups_and_grand_total(self):
        result = self.result()
        self.assertEqual(result.coverage, 'translated', result.reason)
        self.assertCountEqual(duckdb.sql(result.sql).fetchall(), [
            ('A','On',2,1,2),('A','Off',1,1,1),('B','Off',0,1,0),(None,None,0,None,None)])
        self.assertEqual(duckdb.sql(result.totals[0]['sql']).fetchall(), [(2,3,2/3)])

    def test_no_selected_facts(self):
        result = self.result(selected='absent', ratio_only=True)
        self.assertEqual(result.coverage, 'translated', result.reason)
        self.assertCountEqual(duckdb.sql(result.sql).fetchall(), [('A','On',0),('A','Off',0),('B','Off',0)])

    def test_unsupported_context(self):
        for kwargs in [{'mode':1},{'direction':'both'}]:
            with self.subTest(kwargs=kwargs):
                self.assertNotEqual(self.result(**kwargs).coverage, 'translated')
