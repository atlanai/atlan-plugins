"""The review of the per-measure fallback, each point as a test: a share of total in any
spelling, column aliases read back as the compiler numbered them, identifiers quoted by
dialect, packing within a compile budget, measure references by language, the size cap in
bytes, and the caveat a visual-context bound carries."""
import unittest

import test_compiler_unit_fallback as F
from test_compiler_unit_fallback import COLUMNS, GRAPH, MEASURES, SITE, TABLE_OF, TYPES, measure, names, unit

if F.DEPENDENCIES:
    import sqlglot
    from metrics_agent import sockets
    from metrics_agent.lib import bi_tags, slugs
    from metrics_agent.plugs.readers import bicompile
    from metrics_agent.stages import a3_translate


def compile_(u, dialect='duckdb', columns=None, measures=None):
    return bicompile.compile_unit(u, F.RULES, dialect, columns=columns or COLUMNS,
                                  table_of=TABLE_OF, measures={**MEASURES, **(measures or {})},
                                  model_graph=GRAPH, types=TYPES)


@unittest.skipUnless(F.DEPENDENCIES, 'needs the metrics engine dependencies (sqlglot, PyYAML, jsonschema)')
class CompilerReviewPointsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        F.CompilerUnitFallbackTest.setUpClass()

    # -- a share of total, in any spelling -----------------------------------------------------
    def assertRefusedShare(self, formula, measures=None):
        res = compile_(unit(measure('Sales', 'SUM(Sales[amount])'), measure('Share', formula)),
                       measures=measures)
        self.assertIn('Share', [g.get('in_measure') for g in res.untranslatable], res.reason)
        self.assertNotIn(' AS share', res.sql or '')
        self.assertIn("'Site'[profile]", res.reason)

    def test_a_share_written_with_the_division_operator_is_refused(self):
        self.assertRefusedShare("[Sales] / CALCULATE([Sales], REMOVEFILTERS('Site'[profile]))")

    def test_a_share_over_allselected_is_refused(self):
        self.assertRefusedShare("DIVIDE(SUM(Sales[amount]), CALCULATE(SUM(Sales[amount]), "
                                "ALLSELECTED('Site'[profile])))")

    def test_a_measure_that_only_names_a_share_is_refused(self):
        self.assertRefusedShare('[Profile Share]', measures={
            'profile share': "DIVIDE([Sales], CALCULATE([Sales], ALL('Site'[profile])))"})

    def test_a_division_by_another_number_is_not_a_share(self):
        res = compile_(unit(measure('Half', '[Sales] / 2')))
        self.assertEqual(res.coverage, sockets.TRANSLATED, res.reason)
        self.assertIsNone(bicompile._share_ratio(bicompile.tokenize('[Sales] / 2 * 3')))

    def test_a_division_share_over_the_removed_column_still_compiles(self):
        res = compile_(unit(measure('Share', "[Sales] / CALCULATE([Sales], "
                                             "ALLSELECTED('Site'[profile]))"),
                            group_by=['profile'], group_by_tables=[SITE]))
        self.assertNotIn('Share', [g.get('in_measure') for g in res.untranslatable], res.reason)

    # -- column aliases read back as the compiler numbered them ---------------------------------
    def test_bi_tags_traces_each_numbered_column_to_its_own_measure(self):
        shown = [{'name': 'Cost $', 'formula': 'SUM(x)'}, {'name': 'Cost ($)', 'formula': 'SUM(y)'}]
        own = slugs.unique_column_aliases([m['name'] for m in shown])
        self.assertEqual(own, {'Cost ($)': 'cost_usd_2'})
        self.assertEqual(own, bicompile._unique_aliases(unit(*[measure(m['name'], 'x')
                                                               for m in shown])))
        st = {'provenance': {'bi': {'bi_context': {'workbook': 'm', 'measures': shown},
                                    'column_aliases': own}}}
        for column, expected in (('cost_usd', 'Cost $'), ('cost_usd_2', 'Cost ($)')):
            defs = bi_tags.definitions([('q1', st)], {'q1': {column}})
            self.assertEqual([d['measure'] for d in defs], [expected], column)

    # -- identifiers quoted by dialect ----------------------------------------------------------
    def test_a_column_name_with_a_space_is_quoted_as_each_dialect_reads_it(self):
        cols = {**COLUMNS, SITE: COLUMNS[SITE] | {'Store Name'}}
        u = unit(measure('Sales', 'SUM(Sales[amount])'), group_by=['Store Name'],
                 group_by_tables=[SITE])
        for dialect, quoted in (('snowflake', '"Store Name"'), ('duckdb', '"Store Name"'),
                                ('databricks', '`Store Name`'), ('bigquery', '`Store Name`')):
            res = compile_(u, dialect, columns=cols)
            self.assertEqual(res.coverage, sockets.TRANSLATED, (dialect, res.reason))
            self.assertIn(quoted, res.sql, dialect)
            tree = sqlglot.parse_one(res.sql, read=dialect)
            self.assertIn('Store Name', {c.name for c in tree.find_all(sqlglot.exp.Column)},
                          dialect)
        self.assertIsNone(bicompile._DIALECT.get())             # reset after the compile

    # -- packing within a compile budget --------------------------------------------------------
    def test_packing_measures_that_never_share_stays_linear(self):
        calls = []

        def stub(u):
            calls.append(1)
            kept = names(u)[:1] if len(names(u)) == 1 else []
            return sockets.Compiled(sql='SELECT 1' if kept else '',
                                    coverage=sockets.TRANSLATED if kept else sockets.REFUSED,
                                    reason=None if kept else 'cannot share')
        for n in (10, 65, 200):
            calls.clear()
            u = unit(*[measure(f'M{i}', 'x') for i in range(n)])
            parts, dropped = a3_translate.split_measures(u, stub, stub(u))
            self.assertEqual(len(parts), n)
            self.assertFalse(dropped)
            # The budget (`_PACK_BUDGET` per measure) plus the unit's own compile: was 56,
            # 2,146 and 20,101.
            self.assertLessEqual(len(calls), a3_translate._PACK_BUDGET * n + 1, n)

    def test_measures_that_all_share_compile_once_together(self):
        calls = []

        def stub(u):
            calls.append(len(names(u)))
            bad = 'Bad' in names(u)
            return sockets.Compiled(sql='' if bad else 'SELECT 1',
                                    coverage=sockets.REFUSED if bad else sockets.TRANSLATED)
        u = unit(*[measure(f'M{i}', 'x') for i in range(50)], measure('Bad', 'y'))
        parts, dropped = a3_translate.split_measures(u, stub, stub(u))
        self.assertEqual([len(names(p)) for p, _r in parts], [50])
        self.assertEqual([m['name'] for m, _w in dropped], ['Bad'])

    # -- measure references by language --------------------------------------------------------
    def test_a_measure_reference_is_read_in_the_formula_s_own_language(self):
        def stub(u):
            ok = 'Bad' not in names(u)
            return sockets.Compiled(sql='SELECT 1' if ok else '',
                                    coverage=sockets.TRANSLATED if ok else sockets.REFUSED,
                                    reason=None if ok else 'no')

        def lang(name, formula, language):
            return {**measure(name, formula), 'formula_language': language}
        u = unit(lang('Bad', 'x', 'dax'),
                 lang('Dax Reader', '[Bad] + 1', 'dax'),
                 lang('Dax Column', "Sales[Bad] + 1", 'dax'),
                 lang('Tableau Reader', 'SUM([Bad])', 'tableau-calc'),
                 lang('Tableau Column', 'SUM([Region])', 'tableau-calc'),
                 lang('Looker Reader', '${bad} * 2', 'lookml'),
                 lang('Other', '[Bad]', None))
        _parts, dropped = a3_translate.split_measures(u, stub, stub(u))
        self.assertEqual(sorted(m['name'] for m, _w in dropped),
                         ['Bad', 'Dax Reader', 'Looker Reader', 'Tableau Reader'])

    # -- the size cap in bytes ------------------------------------------------------------------
    def test_the_size_cap_counts_utf8_bytes(self):
        text = 'é' * 60                                      # 60 characters, 120 bytes

        def stub(u):
            return sockets.Compiled(sql=f"SELECT '{text * len(names(u))}'",
                                    coverage=sockets.TRANSLATED)
        u = unit(measure('A', 'x'), measure('B', 'y'))
        whole = stub(u)
        self.assertLess(len(whole.sql), 200)
        parts, _dropped = a3_translate.split_measures(u, stub, whole, max_bytes=200)
        self.assertEqual([names(p) for p, _r in parts], [['A'], ['B']])

    def test_the_cap_is_a_policy_key_in_bytes(self):
        from metrics_agent.lib import policy
        self.assertEqual(policy.load().get('compiler.max_statement_bytes'), 60000)

    # -- the caveat a visual-context bound carries ----------------------------------------------
    def test_a_context_bound_says_a_breakdown_must_bound_each_slice(self):
        res = compile_(unit(measure('Moved To Gold', F.CompilerUnitFallbackTest.MOVED),
                            tables=(F.MOVES,)))
        self.assertEqual(res.coverage, sockets.TRANSLATED, res.reason)
        self.assertTrue(any('retail.dim_date' in g and 'each slice' in g for g in res.gotchas),
                        res.gotchas)

    # -- the corpus gate holds the new patterns ------------------------------------------------
    def test_the_corpus_gate_runs_the_large_model_patterns_and_passes(self):
        from metrics_agent.lib import rules as R
        cases = R.load_corpus(bicompile.CORPUS)
        grouped = [c for c in cases if c['_file'].startswith('dax_large_model_patterns.json#')]
        self.assertEqual(len(grouped), 8)
        self.assertEqual(R.run_corpus(cases, F.RULES, bicompile.compile_unit), [])


if __name__ == '__main__':
    unittest.main()
