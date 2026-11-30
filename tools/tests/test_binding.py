"""The binding decision: how a statement's inputs reach a warehouse tool, shared by the checks and the answers.

A Customer 360 end-to-end run (2026-11-30) found a warehouse tool that takes one `sql` field. The checks pasted the
account ID into the SQL, and the answers held every parameterised query. These tests hold the one rule both now use.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'plugins/atlanai-analytics/skills/analytics-build/scripts'))
import retrieval

SQL = ('SELECT MAX(DATEDIFF(day, CURRENT_DATE, CONTRACT_END_DATE)) AS DAYS_TO_RENEWAL\n'
       'FROM AI_INPUTS.CX.ACCOUNT_OVERVIEW\nWHERE SALESFORCE_ID = :SFID')
ID = '0015e00000EXAMPLE1'
TYPES = {'SFID': 'salesforce_id'}
SQL_ONLY = {'kind': 'warehouse', 'dialect': 'snowflake', 'tool': 'example_sql_tool', 'read_only': True, 'binds': 'none'}
BINDS = {**SQL_ONLY, 'binds': 'native', 'bind_field': 'bindings'}


class Decision(unittest.TestCase):
    def test_a_tool_that_binds_gets_the_values_apart(self):
        out = retrieval.bind(SQL, {'SFID': ID}, TYPES, BINDS)
        self.assertEqual(out['mode'], 'native')
        self.assertEqual((out['parameters'], out['bind_field']), ({'SFID': ID}, 'bindings'))
        self.assertTrue(out['sql'].endswith('= :SFID'))
        self.assertNotIn(ID, out['sql'])

    def test_a_valid_salesforce_id_is_written_in_as_one_quoted_literal(self):
        out = retrieval.bind(SQL, {'SFID': ID}, TYPES, SQL_ONLY)
        self.assertEqual(out['mode'], 'typed_literal')
        self.assertEqual(out['sql'], SQL.replace(':SFID', "'%s'" % ID))
        self.assertIn("WHERE SALESFORCE_ID = '0015e00000EXAMPLE1'", out['sql'])
        self.assertIn('valid Salesforce ID', out['good_to_know'])
        self.assertEqual(retrieval.bind(SQL, {'SFID': ID[:15]}, TYPES, SQL_ONLY)['mode'], 'typed_literal')

    def test_an_old_record_without_a_capability_is_treated_as_sql_only(self):
        old = {k: v for k, v in SQL_ONLY.items() if k != 'binds'}
        self.assertEqual(retrieval.bind(SQL, {'SFID': ID}, TYPES, old)['mode'], 'typed_literal')
        self.assertEqual(retrieval.bind(SQL, {'SFID': ID}, TYPES, {**old, 'binds': 'native'})['mode'], 'typed_literal')

    def test_injection_a_short_id_and_an_untyped_string_are_held(self):
        for value in ("x' OR 1=1 --", ID[:17], ID + "'", ID[:15] + '\\x'):
            out = retrieval.bind(SQL, {'SFID': value}, TYPES, SQL_ONLY)
            self.assertEqual(out['mode'], 'held', value)
            self.assertNotIn('sql', out)
            self.assertIn("I haven't run this.", out['say'])
            self.assertIn('18-character Salesforce ID', out['say'])
        untyped = retrieval.bind(SQL, {'SFID': ID}, {}, SQL_ONLY)
        self.assertEqual(untyped['mode'], 'held')
        self.assertIn('no declared type', untyped['reason'])
        self.assertEqual(retrieval.bind(SQL, {'SFID': ID}, {'SFID': 'string'}, SQL_ONLY)['mode'], 'held')

    def test_placeholders_in_strings_and_comments_are_left_alone(self):
        sql = ("SELECT ':SFID' AS a, '{{SFID}}' AS b -- :SFID {{SFID}}\n/* :SFID */ FROM t "
               'WHERE id = {{SFID}} AND x::DATE > CURRENT_DATE AND payload:field IS NOT NULL')
        self.assertEqual(retrieval.names(sql), {'SFID'})
        out = retrieval.bind(sql, {'SFID': ID}, TYPES, SQL_ONLY)
        self.assertEqual(out['sql'], sql.replace('id = {{SFID}}', "id = '%s'" % ID))

    def test_both_placeholder_styles_are_rewritten(self):
        for sql in ('SELECT 1 FROM t WHERE id = {{SFID}}', 'SELECT 1 FROM t WHERE id = {{ SFID }}',
                    'SELECT 1 FROM t WHERE id = :SFID'):
            self.assertEqual(retrieval.bind(sql, {'SFID': ID}, TYPES, SQL_ONLY)['sql'],
                             "SELECT 1 FROM t WHERE id = '%s'" % ID)
            self.assertEqual(retrieval.bind(sql, {'SFID': ID}, TYPES, BINDS)['sql'], 'SELECT 1 FROM t WHERE id = :SFID')

    def test_a_missing_input_asks_once_and_runs_nothing(self):
        out = retrieval.bind(SQL, {}, TYPES, SQL_ONLY)
        self.assertEqual((out['mode'], out['missing']), ('missing', ['SFID']))
        self.assertEqual(out['ask'], 'Which account? Give its 18-character Salesforce ID.')
        self.assertEqual(retrieval.bind(SQL, {'SFID': None}, TYPES, BINDS)['ask'],
                         'Which account? Give its name or Salesforce ID.')

    def test_local_databases_keep_their_own_bindings(self):
        self.assertEqual(retrieval.bind('SELECT {{k}}', {'k': 'free text'}, {}, {'kind': 'duckdb'})['sql'], 'SELECT $k')
        self.assertEqual(retrieval.bind('SELECT {{k}}', {'k': 'free text'}, {}, {'kind': 'sqlite'})['sql'], 'SELECT :k')
        self.assertEqual(retrieval.bind('SELECT 1', {}, {}, SQL_ONLY)['mode'], 'no_inputs')


class Literals(unittest.TestCase):
    def test_numbers_are_parsed_and_printed_back(self):
        self.assertEqual(retrieval.literal('integer', '42'), '42')
        self.assertEqual(retrieval.literal('integer', -3), '(-3)')
        self.assertEqual(retrieval.literal('number', '1.50'), '1.50')
        self.assertEqual(retrieval.literal('number', 2.5), '2.5')
        for bad in ('1e9', '1; DROP', True, float('nan'), '0x10', ' 1'):
            self.assertIsNone(retrieval.literal('number', bad), bad)
            self.assertIsNone(retrieval.literal('integer', bad), bad)

    def test_dates_are_iso_and_real(self):
        self.assertEqual(retrieval.literal('date', '2026-11-30'), "DATE '2026-11-30'")
        for bad in ('2026-02-30', '30/11/2026', "2026-11-30' --"):
            self.assertIsNone(retrieval.literal('date', bad))

    def test_a_negative_number_cannot_open_a_comment(self):
        out = retrieval.bind('SELECT a -:n FROM t', {'n': -5}, {'n': 'integer'}, SQL_ONLY)
        self.assertEqual(out['sql'], 'SELECT a -(-5) FROM t')


class Types(unittest.TestCase):
    def test_types_come_from_the_extension_then_a_sufficient_datatype(self):
        metric = {'source': {'parameters': [{'name': 'SFID', 'datatype': 'string', 'default': None},
                                            {'name': 'n', 'datatype': 'integer', 'default': 1}]},
                  'extensions': {'atlan_analytics': {'parameter_types': {'SFID': 'salesforce_id'}}}}
        self.assertEqual(retrieval.declared_types(metric), {'SFID': 'salesforce_id', 'n': 'integer'})
        query = {'parameters': [{'name': 'day', 'data_type': 'date'}, {'name': 'who', 'data_type': 'string'}]}
        self.assertEqual(retrieval.declared_types(query), {'day': 'date'})

    def test_authoring_refuses_an_unknown_type_or_an_undeclared_name(self):
        definition = {'extensions': {'atlan_analytics': {'parameter_types': {'SFID': 'salesforce_id', 'X': 'text'}}}}
        errs = retrieval.type_errors(definition, {'SFID'})
        self.assertEqual(len(errs), 2)
        self.assertEqual(retrieval.type_errors({'extensions': {}}, set()), [])

    def test_the_query_check_runs_the_type_check(self):
        import context_contracts as mine
        body = {'name': 'renewal', 'display_name': 'Renewal', 'definition': {
            'spec_version': mine.QUERY_SPEC, 'question': 'How many days until this account renews?',
            'dialect': 'snowflake', 'sql': SQL, 'parameters': [{'name': 'SFID', 'data_type': 'string'}],
            'extensions': {'atlan_analytics': {'parameter_types': {'SFID': 'salesforce_id'}}}}}
        self.assertEqual(mine.check_query(body)[0], [])
        body['definition']['extensions']['atlan_analytics']['parameter_types'] = {'SFID': 'free_text'}
        self.assertTrue(any('parameter_types.SFID' in e for e in mine.check_query(body)[0]))


class Capability(unittest.TestCase):
    def test_the_customer_360_tool_takes_finished_sql_only(self):
        described = {'name': 'example_sql_tool', 'input_schema': {
            'properties': {'sql': {'type': 'string', 'description': 'Single SQL query to execute.'}}, 'required': []}}
        out = retrieval.capability(described)
        self.assertEqual(out['binds'], 'none')
        self.assertNotIn('bind_field', out)
        self.assertEqual(len(out['tool_schema_hash']), 16)

    def test_a_name_keyed_bindings_object_is_native(self):
        schema = {'properties': {'sql': {'type': 'string'}, 'bindings': {'type': 'object'}}}
        self.assertEqual(retrieval.capability(schema)['bind_field'], 'bindings')
        positional = {'properties': {'sql': {'type': 'string'}, 'bindings': {'type': 'array'}}}
        self.assertEqual(retrieval.capability(positional)['binds'], 'none')

    def test_a_schema_without_a_sql_field_is_refused(self):
        with self.assertRaises(ValueError):
            retrieval.capability({'properties': {'table': {'type': 'string'}}})


if __name__ == '__main__':
    unittest.main()
