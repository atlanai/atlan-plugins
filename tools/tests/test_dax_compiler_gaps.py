"""DAX comments, DIVIDE with an alternate, and the prior-year lookup through a date table."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
DEPENDENCIES = all(importlib.util.find_spec(name) for name in ('sqlglot', 'yaml', 'jsonschema'))

if DEPENDENCIES:
    sys.path.insert(0, str(ENGINE / 'src'))
    import yaml
    from metrics_agent.lib import evidence
    from metrics_agent.lib import rules as R
    from metrics_agent.plugs.readers import bicompile

SALES = 'retail.fct_sales'
DATES = 'retail.dim_date'
COLUMNS = {SALES: {'date_sk', 'amount', 'units_sold', 'units_received', 'region'},
           DATES: {'date_sk', 'calendar_date', 'prior_year_date', 'retail_year'}}
TABLE_OF = {'sales': SALES, 'date': DATES}
TYPES = {('date', 'date_sk'): 'int64', ('date', 'calendar_date'): 'dateTime',
         ('date', 'prior_year_date'): 'dateTime', ('sales', 'date_sk'): 'int64'}
EDGE = {'from_table': SALES, 'from_column': 'date_sk', 'to_table': DATES,
        'to_column': 'date_sk', 'cardinality': 'M:1', 'kind': 'relationship',
        'is_active': True}
LOOKUP = ("FILTER(ALL('Date'), 'Date'[calendar_date] IN VALUES('Date'[prior_year_date]))")


def measure(formula, name='M'):
    return {'name': name, 'aggregation': None, 'formula_language': 'dax', 'formula': formula}


def compile_measures(*measures, dialect='duckdb', by_year=False, graph=(EDGE,)):
    unit = {'unit_id': 'u', 'warehouse_tables': [SALES] + ([DATES] if by_year else []),
            'group_by': ['retail_year'] if by_year else [],
            'group_by_tables': [DATES] if by_year else [],
            'measures': list(measures), 'filters': [], 'top_n': None,
            'join_graph': list(graph)}
    return bicompile.compile_unit(unit, RULES, dialect, columns=COLUMNS, table_of=TABLE_OF,
                                  types=TYPES)


@unittest.skipUnless(DEPENDENCIES, 'needs the metrics engine dependencies (sqlglot, PyYAML, jsonschema)')
class DaxCompilerGapsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global RULES
        table = yaml.safe_load(bicompile.RULES.read_text())
        languages = {r['evidence'] for r in table['rules']} - set(evidence.CORE_SOURCES)
        with mock.patch.object(evidence, 'sources', lambda: (*languages, *evidence.CORE_SOURCES)):
            RULES = R.load(bicompile.RULES)

    @unittest.skipUnless(importlib.util.find_spec('duckdb'), 'needs DuckDB')
    def test_row_filter_text_membership(self):
        import duckdb
        source = 'sample.parcels'
        unit = {'unit_id': 'parcels', 'warehouse_tables': [source], 'group_by': [],
                'filters': [], 'join_graph': [], 'measures': []}
        db = duckdb.connect()
        self.addCleanup(db.close)
        db.execute('CREATE SCHEMA sample')
        db.execute('CREATE TABLE sample.parcels(label VARCHAR, weight INTEGER)')
        db.executemany('INSERT INTO sample.parcels VALUES (?, ?)',
                       [('Red ', 2), ('BLUE', 1), ('blue', 0), ('green', 8), (None, 3), ('', 4)])
        for members, expected in [('"red", "Blue"', 2), ('""', 1), ('"red "', None)]:
            with self.subTest(members=members):
                unit['measures'] = [measure('COUNTROWS(FILTER(Parcels, Parcels[label] IN {'
                                            + members + '} && Parcels[weight] > 0))')]
                result = bicompile.compile_unit(
                    unit, RULES, 'duckdb', columns={source: {'label', 'weight'}},
                    table_of={'parcels': source}, types={('parcels', 'label'): 'string'})
                self.assertEqual(result.coverage, 'translated', result.reason)
                self.assertEqual(db.execute(result.sql).fetchone(), (expected,))

    @unittest.skipUnless(importlib.util.find_spec('duckdb'), 'needs DuckDB')
    def test_selected_or_leading_record(self):
        import duckdb
        db = duckdb.connect()
        self.addCleanup(db.close)
        db.execute('CREATE TABLE parts(code VARCHAR, points INTEGER, category VARCHAR, area VARCHAR)')
        db.execute("INSERT INTO parts VALUES ('a', 4, 'A', 'X'), ('B', 4, 'B', 'X'), "
                   "('C', 2, 'C', 'X'), ('D', 3, 'D', 'Y'), ('Z', 0, 'Z', 'Z')")
        db.execute('CREATE TABLE panel(chosen VARCHAR)')
        db.execute("INSERT INTO panel VALUES ('c'), ('M')")
        key = ('VAR p = SELECTEDVALUE(Chooser[chosen]) '
               'VAR good = FILTER(Parts, Parts[points] > 0) '
               'VAR ok = NOT ISBLANK(p) && CONTAINS(good, Parts[code], p) '
               'VAR best = TOPN(1, good, Parts[points], DESC, Parts[code], ASC) '
               'RETURN IF(ok, p, MAXX(best, Parts[code]))')
        lookup = ('VAR k = [Priority] RETURN IF(NOT ISBLANK(k), '
                  'CALCULATE(SELECTEDVALUE(Parts[category]), REMOVEFILTERS(Parts), Parts[code] = k))')
        unit = {'unit_id': 'u', 'warehouse_tables': ['parts'], 'group_by': ['area'],
                'measures': [measure(key, 'Priority'), measure(lookup, 'Category'),
                             measure('COUNTROWS(Parts)', 'Count')],
                'filters': [], 'blank_rows': 'hidden', 'join_graph': [],
                'native_source': {'logical': 'Parts', 'sql': 'SELECT * FROM parts',
                                  'columns': {v: v for v in ('code', 'points', 'category', 'area')}},
                '_isolated_native': {'chooser': {'sql': 'SELECT chosen FROM panel',
                                                 'columns': {'chosen': 'chosen'}}}}
        types = {('parts', c): 'string' for c in ('code', 'category', 'area')}
        types.update({('parts', 'points'): 'int64', ('chooser', 'chosen'): 'string'})
        def rows():
            res = bicompile.compile_unit(unit, RULES, 'duckdb', measures={'priority': key},
                                         types=types, text_key=True)
            self.assertEqual(res.coverage, 'translated', res.reason)
            return sorted(db.execute(res.sql).fetchall())

        self.assertEqual(rows(), [('X', 'a', 'A', 3), ('Y', 'D', 'D', 1), ('Z', None, None, 1)])
        unit['disconnected_filters'] = [{'table': 'Chooser', 'column': 'chosen',
                                         'op': 'in', 'value': 'c', 'stage': 'dimension'}]
        self.assertEqual(rows(), [('X', 'c', 'C', 3), ('Y', 'D', 'D', 1), ('Z', None, None, 1)])
        # REMOVEFILTERS also sees a duplicate ID outside the winner's visual group.
        db.execute("INSERT INTO parts VALUES ('C', -1, NULL, 'Y')")
        self.assertEqual(rows()[0], ('X', 'c', None, 3))
        unit['disconnected_filters'][0]['value'] = 'missing'
        self.assertEqual(rows()[0], ('X', 'a', 'A', 3))
        unit['measures'] = [measure('COUNTROWS(Parts) + IF(ISBLANK(SELECTEDVALUE(Chooser[chosen])),0,1)')]
        unit['group_by'] = []
        unit['disconnected_filters'][0]['value'] = 'c'
        self.assertEqual(rows(), [(7,)])

    # -- comments -------------------------------------------------------------------------
    def test_dax_line_and_block_comments_are_dropped(self):
        toks = bicompile.tokenize('-- DISTINCTCOUNT(T[a])\nCOUNTROWS(VALUES(T[a])) /* old */ + 1 // n')
        self.assertEqual([v for _k, v in toks], ['COUNTROWS', '(', 'VALUES', '(', 'T[a]', ')', ')',
                                                 '+', '1'])

    def test_a_comment_marker_inside_a_name_or_string_is_kept(self):
        toks = bicompile.tokenize('[Net -- Gross] & "a /* b */ -- c" & \'T--x\'[c]')
        self.assertEqual([v for _k, v in toks][0], '[Net -- Gross]')
        self.assertIn('"a /* b */ -- c"', [v for _k, v in toks])
        self.assertIn("'T--x'[c]", [v for _k, v in toks])

    def test_an_unterminated_block_comment_ends_the_formula(self):
        toks = bicompile.tokenize('SUM(T[a]) /* never closed')
        self.assertEqual([v for _k, v in toks], ['SUM', '(', 'T[a]', ')'])

    def test_tableau_keeps_double_minus(self):
        # Tableau has no `--` comment: `[a]--[b]` is a subtraction of a negation.
        toks = bicompile.tokenize('[a]--[b]', dax=False)
        self.assertEqual([v for _k, v in toks], ['[a]', '-', '-', '[b]'])
        self.assertEqual([v for _k, v in bicompile._tokens('[a]--[b]', 'tableau-calc')],
                         ['[a]', '-', '-', '[b]'])

    def test_a_commented_out_old_version_compiles_the_live_one(self):
        res = compile_measures(measure(
            '/* CALCULATE(SUM(Sales[amount]), Sales[region] = "South") */\n'
            '-- SUM(Sales[units_sold])\nSUM(Sales[amount])'))
        self.assertEqual(res.coverage, 'translated', res.reason)
        self.assertIn('SUM(t.amount)', res.sql)
        self.assertNotIn('units_sold', res.sql)

    # -- DIVIDE ---------------------------------------------------------------------------
    def test_divide_with_an_alternate_returns_it_on_a_zero_or_blank_denominator(self):
        res = compile_measures(measure('DIVIDE(SUM(Sales[units_sold]), SUM(Sales[units_received]), 0)'))
        self.assertEqual(res.coverage, 'translated', res.reason)
        self.assertIn('CASE WHEN COALESCE(SUM(t.units_received), 0) = 0 THEN 0 '
                      'ELSE SUM(t.units_sold) / SUM(t.units_received) END', res.sql)

    def test_divide_with_four_arguments_is_still_refused(self):
        res = compile_measures(measure('DIVIDE(SUM(Sales[units_sold]), SUM(Sales[units_received]), 0, 1)'))
        self.assertNotEqual(res.coverage, 'translated')

    # -- prior-year lookup ----------------------------------------------------------------
    def test_prior_year_lookup_reads_the_mapped_dates_through_the_key(self):
        res = compile_measures(measure('SUM(Sales[amount])', 'Sales'),
                               measure(f'CALCULATE(SUM(Sales[amount]), {LOOKUP})', 'Sales LY'),
                               dialect='snowflake', by_year=True)
        self.assertEqual(res.coverage, 'translated', res.reason)
        self.assertIn('engine.dax_date_set_lookup', res.rules_used)
        self.assertIn('d.prior_year_date AS dt', res.sql)
        self.assertIn('JOIN retail.dim_date s ON s.calendar_date = c.dt', res.sql)
        self.assertIn('JOIN retail.fct_sales t ON t.date_sk = c.dt', res.sql)

    def test_a_lookup_without_values_is_not_read_as_a_date_set(self):
        res = compile_measures(measure(
            "CALCULATE(SUM(Sales[amount]), FILTER(ALL('Date'), 'Date'[calendar_date] IN "
            "{DATE(2024, 1, 1)}))"), dialect='snowflake', by_year=True)
        self.assertNotIn('engine.dax_date_set_lookup', res.rules_used)

    def test_a_lookup_with_no_relationship_to_the_date_table_is_not_compiled(self):
        res = compile_measures(measure(f'CALCULATE(SUM(Sales[amount]), {LOOKUP})'),
                               dialect='snowflake', by_year=True, graph=())
        self.assertNotEqual(res.coverage, 'translated')
        self.assertNotIn('engine.dax_date_set_lookup', res.rules_used)


if __name__ == '__main__':
    unittest.main()


# -- second pass: cross-fact measures, dimension context tests, calculated tables, keys -----
DUCKDB = importlib.util.find_spec('duckdb') is not None
FACT, BUDGET, SESSIONS, PRODUCT = 'retail.fct_sales', 'retail.fct_budget', 'retail.fct_sessions', 'retail.dim_product'
COLUMNS2 = {FACT: {'date_sk', 'amount', 'product_key', 'online', 'order_id'},
            BUDGET: {'date_sk', 'budget'}, SESSIONS: {'date_sk', 'sessions'},
            DATES: {'date_sk', 'calendar_date'}, PRODUCT: {'product_key', 'brand_flag'}}
TABLE_OF2 = {'sales': FACT, 'budget': BUDGET, 'sessions': SESSIONS, 'date': DATES, 'product': PRODUCT}


def edge(f, t, fc, tc):
    return {'from_table': f, 'from_column': fc, 'to_table': t, 'to_column': tc,
            'cardinality': 'M:1', 'kind': 'relationship', 'is_active': True}


GRAPH2 = [edge(FACT, DATES, 'date_sk', 'date_sk'), edge(BUDGET, DATES, 'date_sk', 'date_sk'),
          edge(SESSIONS, DATES, 'date_sk', 'date_sk'), edge(FACT, PRODUCT, 'product_key', 'product_key')]
MEASURES2 = {'sales': 'SUM(Sales[amount])', 'budget': 'SUM(Budget[budget])',
             'orders': 'DISTINCTCOUNT(Sales[order_id])', 'sessions': 'SUM(Sessions[sessions])'}


def duck():
    import duckdb
    con = duckdb.connect()
    con.execute('create schema retail')
    con.execute('create table retail.fct_sales(date_sk int, amount double, product_key int, online varchar, order_id int)')
    con.execute('create table retail.fct_budget(date_sk int, budget double)')
    con.execute('create table retail.fct_sessions(date_sk int, sessions int)')
    con.execute('create table retail.dim_date(date_sk int, calendar_date date)')
    con.execute('create table retail.dim_product(product_key int, brand_flag varchar)')
    con.execute("insert into retail.fct_sales values (1,10,1,'Y',1),(1,20,2,'N',2),(2,30,1,'Y',3)")
    con.execute('insert into retail.fct_budget values (1,25),(2,40)')
    con.execute('insert into retail.fct_sessions values (1,100),(2,300)')
    con.execute("insert into retail.dim_date values (1,'2025-01-01'),(2,'2025-01-02')")
    con.execute("insert into retail.dim_product values (1,'Y'),(2,'N')")
    return con


@unittest.skipUnless(DEPENDENCIES, 'needs the metrics engine dependencies (sqlglot, PyYAML, jsonschema)')
class CrossFactAndKeysTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        DaxCompilerGapsTest.setUpClass()

    def compile(self, formula, tables, measures=MEASURES2, renames=None):
        unit = {'unit_id': 'u', 'warehouse_tables': tables, 'group_by': [], 'filters': [],
                'top_n': None, 'join_graph': GRAPH2,
                'measures': [measure(formula, 'M')]}
        return bicompile.compile_unit(unit, RULES, 'duckdb', columns=COLUMNS2, table_of=TABLE_OF2,
                                      measures=measures, model_graph=GRAPH2, renames=renames)

    def value(self, res):
        self.assertEqual(res.coverage, 'translated', res.reason)
        if not DUCKDB:
            self.skipTest('duckdb is not installed')
        return duck().execute(res.sql).fetchall()[0][-1]

    def test_a_variable_holding_a_difference_of_two_facts_is_two_statements(self):
        res = self.compile('VAR v = [Sales] - [Budget] RETURN v', [FACT, BUDGET])
        self.assertEqual(self.value(res), (10 + 20 + 30) - (25 + 40))

    def test_a_variable_used_inside_calculate_is_not_inlined(self):
        self.assertIsNone(bicompile._inline_vars(bicompile.tokenize(
            'VAR v = [Sales] RETURN CALCULATE(v, Sales[online] = "Y")')))

    def test_calculate_over_two_facts_filters_only_the_fact_it_reaches(self):
        # The online filter is on the sales fact; no relationship carries it to sessions.
        res = self.compile('CALCULATE(DIVIDE([Orders], [Sessions], 0), Sales[online] = "Y")',
                           [FACT, SESSIONS])
        self.assertAlmostEqual(self.value(res), 2 / 400)

    def test_selectedvalue_of_an_unfiltered_dimension_reads_the_dimension(self):
        res = self.compile('VAR p = SELECTEDVALUE(Product[brand_flag]) RETURN '
                           'SWITCH(TRUE(), p = "Y", BLANK(), [Budget])', [BUDGET])
        self.assertIn('FROM retail.dim_product h', res.sql)
        self.assertEqual(self.value(res), 65)

    def test_relationship_columns_are_joined_under_the_names_the_tables_read(self):
        graph = [edge(FACT, PRODUCT, 'Product Key', 'Product Key')]
        renames = {('fct_sales', 'product key'): 'product_key', ('dim_product', 'product key'): 'product_key'}
        self.assertEqual(bicompile._renamed_edges(graph, renames)[0]['from_column'], 'product_key')
        self.assertEqual(bicompile._renamed_edges(graph, renames)[0]['to_column'], 'product_key')

    def test_calculated_table_columns_take_the_statements_names(self):
        from metrics_agent.plugs.readers import daxtables
        tables = [{'name': 'Channel', 'columns': [
            {'name': 'Online Flag', 'is_calculated': True, 'source_column': '[online flag]'},
            {'name': 'Label', 'is_calculated': True, 'formula': '"x"'}],
            '_dax_table': 'DATATABLE("Online Flag", STRING, {{"Y"}, {"N"}})'}]
        # The reader loads the rule table itself; its languages are registered by the
        # installed readers, which a checkout without the engine installed does not have.
        with mock.patch.object(daxtables._rules, 'load', lambda *_a, **_k: RULES):
            daxtables.read_calculated_tables(tables, 'snowflake')
        cols = {c['name']: c for c in tables[0]['columns']}
        self.assertEqual(cols['Online Flag']['source_column'], 'Online_Flag')
        self.assertFalse(cols['Online Flag']['is_calculated'])
        self.assertTrue(cols['Label']['is_calculated'])     # a calculated COLUMN stays one
