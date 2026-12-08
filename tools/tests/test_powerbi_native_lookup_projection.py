"""Related native tables expose both complete projections to the relationship planner."""
import importlib.util
import sys
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
sys.path.insert(0, str(ENGINE / 'src'))


@unittest.skipUnless(all(importlib.util.find_spec(s) for s in ('duckdb', 'sqlglot')),
                     'requires metrics engine dependencies')
class NativeLookupProjectionTest(unittest.TestCase):
    def bind(self, relationship=None, other_edges=(), server='shop.snowflakecomputing.com'):
        from metrics_agent.plugs.readers.mquery import attach_native_statements

        def table(label, name, sql, columns, connection):
            return {'logical_name': label, 'name': name,
                    'source_lineage': {'database': 'SHOP', 'connection': connection,
                                       'object_kind': 'native-sql', 'raw_expression': sql},
                    'columns': [{'name': col, 'source_column': col.lower()} for col in columns]}

        sales = table('Sales', 'shop.raw.sales', 'SELECT store_id, qty * 2 AS volume FROM sales WHERE active',
                      ['store_id', 'volume'], 'shop.snowflakecomputing.com')
        stores = table('Stores', 'shop.raw.stores', 'SELECT id, upper(region) AS area FROM stores WHERE open',
                       ['id', 'area'], server)
        edge = {'from_table': 'Sales', 'from_column': 'store_id', 'to_table': 'Stores',
                'to_column': 'id', 'is_active': True, 'cardinality': 'M:1', 'cross_filter': 'single'}
        return attach_native_statements([sales, stores], [dict(edge, **(relationship or {})), *other_edges])

    def test_related_projections_keep_each_querys_rows_and_output_names(self):
        import duckdb

        sales, stores = self.bind()
        for table in (sales, stores):
            self.assertIn('statement', table['source_lineage'])
        db = duckdb.connect()
        db.execute("CREATE TABLE sales AS SELECT * FROM (VALUES (1,2,true), (1,5,true), "
                   "(2,20,true), (3,40,true), (1,90,false)) x(store_id,qty,active)")
        db.execute("CREATE TABLE stores AS SELECT * FROM (VALUES (1,'west',true), "
                   "(2,'east',true), (3,'west',false)) x(id,region,open)")
        fk, amount = [c['source_column'] for c in sales['columns']]
        pk, label = [c['source_column'] for c in stores['columns']]
        sql = (f"SELECT d.{label}, SUM(f.{amount}), COUNT(*) FROM ({sales['source_lineage']['statement']}) f "
               f"LEFT JOIN ({stores['source_lineage']['statement']}) d ON f.{fk}=d.{pk} ")
        self.assertEqual(db.execute(sql + f"WHERE d.{label}='WEST' GROUP BY 1").fetchall(), [('WEST', 14, 2)])
        self.assertEqual(db.execute(sql + f"WHERE d.{label} IS NULL GROUP BY 1").fetchall(), [(None, 80, 1)])

    def test_only_an_isolated_active_single_direction_many_to_one_pair_is_promoted(self):
        for options in ({'relationship': {'cardinality': 'M:M'}},
                        {'relationship': {'is_active': False}},
                        {'relationship': {'cross_filter': 'both'}},
                        {'other_edges': [{'from_table': 'Sales', 'to_table': 'Calendar'}]},
                        {'server': 'other.snowflakecomputing.com'}):
            with self.subTest(options=options):
                for table in self.bind(**options):
                    self.assertIn('native_sql', table['source_lineage'])

    def test_join_eligibility_follows_every_displayed_measure_to_its_grain(self):
        from metrics_agent.plugs.readers.mquery import native_lookup_aggregates

        formulas = {'rows': "COUNTROWS('Sales')", 'amount': 'SUM(Sales[Amount])',
                    'positive': 'IF([rows] > 0, [amount])',
                    'visitors': 'SUMX(VALUES(Sales[Customer]), [amount])',
                    'difference': '[visitors] - [amount]', 'lookups': 'COUNTROWS(Stores)'}
        measures = {name: {'home_table': 'Sales', 'formula': sql, 'formula_language': 'dax'}
                    for name, sql in formulas.items()}
        self.assertTrue(native_lookup_aggregates(['positive', 'amount'], measures, 'sales'))
        for names in (['amount', 'difference'], ['lookups'], ['missing']):
            self.assertFalse(native_lookup_aggregates(names, measures, 'sales'))
