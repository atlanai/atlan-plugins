"""A relationship between two native queries joins their projected rows."""
import importlib.util
import sys
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
sys.path.insert(0, str(ENGINE / 'src'))


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ('duckdb', 'yaml', 'sqlglot', 'jsonschema')),
                     'requires metrics engine dependencies')
class RelatedNativeQueriesTest(unittest.TestCase):
    def test_two_queries_resolving_to_one_object_retain_their_own_rows(self):
        import duckdb
        from metrics_agent.plugs.readers import tabular

        def table(name, select, columns):
            m = ('let Source = Snowflake.Databases("retail.snowflakecomputing.com", "WH"), '
                 'DB = Source{[Name="SHOP",Kind="Database"]}[Data], '
                 'Query = Value.NativeQuery(DB, "' + select.replace('"', '""')
                 + '", null, [EnableFolding=true]) in Query')
            return {'name': name, 'columns': [{'name': col, 'sourceColumn': col, 'dataType': 'string'}
                                              for col in columns], 'partitions': [
                        {'name': name, 'mode': 'import', 'source': {'type': 'm', 'expression': m}}]}

        sales = table('Sales', 'SELECT a AS "Customer Key", v AS "Sales Value" FROM SHOP.RAW.sales_demo',
                      ['Customer Key', 'Sales Value'])
        region = table('Customer Region',
                       'SELECT DISTINCT a AS "Customer Key", lbl AS "Area Label" FROM SHOP.RAW.sales_demo',
                       ['Customer Key', 'Area Label'])
        model = {'tables': [sales, region], 'relationships': [
            {'name': 'rel', 'fromTable': 'Sales', 'fromColumn': 'Customer Key',
             'toTable': 'Customer Region', 'toColumn': 'Customer Key'}]}
        sales, region = tabular.parse_model(model, 'fixture.bim', 'retail')['tables']
        self.assertNotEqual(sales['name'], region['name'])
        db = duckdb.connect()
        db.execute("ATTACH ':memory:' AS shop")
        db.execute('CREATE SCHEMA shop.raw')
        db.execute("create table shop.raw.sales_demo as select * from (values "
                   "(1,8,'west'),(1,3,'west'),(2,4,'east')) x(a,v,lbl)")
        sk, amount = [c['source_column'] for c in sales['columns']]
        rk, area = [c['source_column'] for c in region['columns']]
        rows = db.execute(f"select r.{area},sum(s.{amount}) from ({sales['source_lineage']['statement']}) s "
                          f"left join ({region['source_lineage']['statement']}) r on s.{sk}=r.{rk} group by 1").fetchall()
        self.assertEqual(sorted(rows), [('east', 4), ('west', 11)])

    def test_native_dimension_over_physical_fact_preserves_both_grains(self):
        import duckdb
        from metrics_agent.plugs.readers import tabular

        db_step = ('let Source = Snowflake.Databases("retail.snowflakecomputing.com", "WH"), '
                   'DB = Source{[Name="SHOP",Kind="Database"]}[Data], ')
        physical = db_step + ('S = DB{[Name="RAW",Kind="Schema"]}[Data], '
                              'T = S{[Name="SALES",Kind="Table"]}[Data] in T')
        native = db_step + ('Q = Value.NativeQuery(DB, "SELECT DISTINCT k AS ""Join Key"", '
                            'band AS ""Group Label"" FROM SHOP.RAW.SALES", null, '
                            '[EnableFolding=true]) in Q')

        def table(name, cols, expression):
            return {'name': name, 'columns': [{'name': c, 'sourceColumn': c, 'dataType': 'string'}
                                              for c in cols], 'partitions': [
                        {'name': name, 'mode': 'import', 'source': {'type': 'm', 'expression': expression}}]}

        model = {'tables': [table('Transactions', ['K', 'Amount'], physical),
                            table('Bands', ['Join Key', 'Group Label'], native)],
                 'relationships': [{'name': 'r', 'fromTable': 'Transactions', 'fromColumn': 'K',
                                    'toTable': 'Bands', 'toColumn': 'Join Key'}]}
        fact, dimension = tabular.parse_model(model, 'fixture.bim', 'retail')['tables']
        self.assertEqual(fact['name'], 'shop.raw.sales')
        self.assertNotEqual(dimension['name'], fact['name'])
        db = duckdb.connect()
        db.execute("ATTACH ':memory:' AS shop")
        db.execute('CREATE SCHEMA shop.raw')
        db.execute("CREATE TABLE shop.raw.sales AS SELECT * FROM (VALUES "
                   "(1,3,'a'),(1,5,'a'),(2,10,'b')) rows(k,amount,band)")
        key, label = [c['source_column'] for c in dimension['columns']]
        statement = dimension['source_lineage']['statement']
        rows = db.execute(f"SELECT d.{label}, SUM(f.amount) FROM {fact['name']} f "
                          f"LEFT JOIN ({statement}) d ON d.{key}=f.k GROUP BY 1").fetchall()
        self.assertEqual(sorted(rows), [('a', 8), ('b', 10)])
