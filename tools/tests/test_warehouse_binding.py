"""A statement's inputs reach the warehouse one way for checks and answers alike: bound apart from the SQL when the
tool can, written in as a checked literal when it takes finished SQL only, or held. Synthetic inputs only."""
import json
import unittest

import test_local_project as fixtures
from project import ProjectError
import retrieval

SCRIPTS, readbacks = fixtures.SCRIPTS, fixtures.readbacks
ONLY_SQL = {'kind': 'snowflake', 'dialect': 'snowflake', 'via': 'atlan', 'tool': 'warehouse__run_sql', 'binds': 'none'}


class Plan(unittest.TestCase):
    def test_every_placeholder_style_in_code_is_found_and_strings_and_comments_are_not(self):
        sql = ("-- :ignored {{ignored}}\nSELECT x::date, v:field, ':quoted' FROM t "
               "WHERE a = :account AND b = {{ region }} AND c = $tier AND d = %(day)s")
        self.assertEqual(retrieval.placeholders(sql), {'account', 'region', 'tier', 'day'})

    def test_a_tool_that_binds_or_an_older_record_gets_the_sql_and_values_apart(self):
        for execution in ({'kind': 'warehouse'}, {'kind': 'warehouse', 'binds': 'native'}):
            out = retrieval.bind_plan('SELECT 1 FROM t WHERE a = {{account}}', {'account': 'ACCT-0001'}, execution)
            self.assertEqual(out, {'mode': 'native', 'sql': 'SELECT 1 FROM t WHERE a = {{account}}',
                                   'parameters': {'account': 'ACCT-0001'}})

    def test_finished_sql_only_writes_checked_values_into_code_only(self):
        sql = "-- account: :account\nSELECT ':account', n FROM t WHERE a = :account AND b = {{n}} AND c::int > 0"
        out = retrieval.bind_plan(sql, {'account': 'ACCT-0001', 'n': 3}, ONLY_SQL)
        self.assertEqual(out['mode'], 'typed_literal')
        self.assertEqual(out['parameters'], {})
        self.assertEqual(out['sql'], "-- account: :account\nSELECT ':account', n FROM t "
                                     "WHERE a = 'ACCT-0001' AND b = 3 AND c::int > 0")

    def test_literals_are_numbers_or_plain_tokens_and_nothing_else(self):
        self.assertEqual(retrieval.literal(7), '7')
        self.assertEqual(retrieval.literal(2.5), '2.5')
        self.assertEqual(retrieval.literal('2026-11-30'), "'2026-11-30'")
        self.assertEqual(retrieval.literal('example.atlan.com'), "'example.atlan.com'")
        for unsafe in ("x' OR 1=1 --", 'two words', 'a;b', 'back\\slash', '', 'x' * 129,
                       True, None, float('nan'), float('inf'), ['a'], {'a': 1}):
            self.assertIsNone(retrieval.literal(unsafe), unsafe)

    def test_a_value_that_cannot_be_written_in_safely_holds_the_statement(self):
        out = retrieval.bind_plan('SELECT 1 FROM t WHERE a = {{account}}', {'account': "x' OR 1=1 --"}, ONLY_SQL)
        self.assertEqual((out['mode'], out['parameter']), ('held', 'account'))
        self.assertIn("can't safely write the value for account", out['say'])
        self.assertNotIn("OR 1=1", out['say'] + out['reason'])

    def test_a_missing_value_holds_the_statement_and_asks_for_it(self):
        out = retrieval.bind_plan('SELECT 1 FROM t WHERE a = :account', {}, ONLY_SQL)
        self.assertEqual(out['mode'], 'held')
        self.assertEqual(out['say'], 'This needs a value for account before it can run.')

    def test_a_statement_without_inputs_runs_as_it_is(self):
        self.assertEqual(retrieval.bind_plan('SELECT 1', {}, ONLY_SQL)['mode'], 'native')


class Answers(unittest.TestCase):
    setUp = fixtures.LocalProject.setUp

    def published(self, warehouse, sql='SELECT SUM(cost) FROM site.work WHERE account = :account'):
        fixtures.LocalProject.seed(self)
        self.run.survey(self.estate)
        self.run.write(self.run.root / 'state.json', {'warehouse': warehouse})
        payload = readbacks(sql)
        payload['artifacts'][0]['metadata']['definition']['dialect'] = 'snowflake'
        self.run.publication(payload)
        return payload

    def test_finished_sql_only_answers_with_the_value_written_in(self):
        payload = self.published(ONLY_SQL)
        plan = self.run.answer({'readbacks': payload, 'artifact_id': 'sql_query_example',
                                'parameters': {'account': 'ACCT-0001'}})
        self.assertEqual((plan['status'], plan['binding_mode'], plan['binding_style']),
                         ('execute_in_host', 'typed_literal', 'literal'))
        self.assertIn("account = 'ACCT-0001'", plan['sql'])
        self.assertEqual(plan['parameters'], {})
        self.assertIn('Send `sql` exactly as given', plan['next'])

    def test_finished_sql_only_holds_an_unsafe_value_and_sends_nothing(self):
        payload = self.published(ONLY_SQL)
        plan = self.run.answer({'readbacks': payload, 'artifact_id': 'sql_query_example',
                                'parameters': {'account': 'two words'}})
        self.assertEqual((plan['status'], plan['binding_mode'], plan['parameter']), ('held', 'held', 'account'))
        self.assertNotIn('sql', plan)
        self.assertIn('Send nothing to the warehouse', plan['next'])

    def test_a_tool_that_binds_keeps_the_values_apart(self):
        payload = self.published({**ONLY_SQL, 'binds': 'native'})
        plan = self.run.answer({'readbacks': payload, 'artifact_id': 'sql_query_example',
                                'parameters': {'account': 'ACCT-0001'}})
        self.assertEqual((plan['status'], plan['binding_mode']), ('execute_in_host', 'native'))
        self.assertIn(':account', plan['sql'])
        self.assertEqual(plan['parameters'], {'account': 'ACCT-0001'})

    def test_sql_written_from_a_metric_takes_the_same_route(self):
        self.published(ONLY_SQL)
        sql = 'SELECT SUM(cost) FROM site.work WHERE account = {{account}}'
        plan = self.run.warehouse_sql({'sql': sql, 'parameters': {'account': 'ACCT-0001'}})
        self.assertEqual((plan['status'], plan['binding_mode']), ('execute_in_host', 'typed_literal'))
        self.assertIn("account = 'ACCT-0001'", plan['sql'])
        self.assertEqual(self.run.warehouse_sql({'sql': sql, 'parameters': {'account': 'a b'}})['status'], 'held')
        with self.assertRaises(ProjectError):
            self.run.warehouse_sql({'sql': sql, 'parameters': {}})


class Checks(unittest.TestCase):
    setUp = fixtures.LocalProject.setUp

    def seed(self, warehouse):
        fixtures.LocalProject.seed(self)
        self.run.survey(self.estate)
        self.run.write(self.run.root / 'state.json', {'warehouse': warehouse})
        statement = readbacks('SELECT SUM(cost) FROM site.work WHERE account = :account')['artifacts'][0]
        query = {k: statement[k] for k in ('name', 'display_name')} | {'definition': statement['metadata']['definition']}
        query['definition']['dialect'] = 'snowflake'
        self.run.write(self.run.context / 'metrics.json', [])
        self.run.write(self.run.context / 'queries.json', [query])

    def checks(self):
        path = self.run.context / 'candidate-checks.json'
        return self.run.read(path) if path.exists() else {}

    def test_finished_sql_only_hands_over_the_statement_with_its_value_written_in_and_records_it(self):
        self.seed(ONLY_SQL)
        handed = self.run.check_query({'name': 'work-total', 'parameters': {'account': 'ACCT-0001'}})
        self.assertEqual((handed['status'], handed['binding_mode']), ('run_on_warehouse', 'typed_literal'))
        self.assertIn("account = 'ACCT-0001'", handed['sql'])
        self.assertEqual(handed['parameters'], {})
        done = self.run.check_query({'name': 'work-total', 'parameters': {'account': 'ACCT-0001'},
                                     'result': {'rows': [[34.75]]}})
        self.assertEqual(done['status'], 'recorded')
        self.assertEqual(self.checks()['sql_query:work-total']['binding'], 'typed_literal')

    def test_a_held_check_runs_nothing_and_takes_no_result(self):
        self.seed(ONLY_SQL)
        held = self.run.check_query({'name': 'work-total'})
        self.assertEqual((held['status'], held['parameter']), ('held', 'account'))
        with self.assertRaises(ProjectError):
            self.run.check_query({'name': 'work-total', 'result': {'rows': [[1]]}})
        self.assertEqual(self.checks(), {})

    def test_a_check_on_a_tool_that_binds_keeps_today_s_hand_over(self):
        self.seed({k: v for k, v in ONLY_SQL.items() if k != 'binds'})
        handed = self.run.check_query({'name': 'work-total', 'parameters': {'account': 'ACCT-0001'}})
        self.assertEqual((handed['status'], handed['binding_mode']), ('run_on_warehouse', 'native'))
        self.assertIn(':account', handed['sql'])
        self.assertEqual(handed['parameters'], {'account': 'ACCT-0001'})


class Record(unittest.TestCase):
    setUp = fixtures.LocalProject.setUp

    def test_either_warehouse_record_says_what_the_tool_takes(self):
        fixtures.LocalProject.seed(self)
        self.run.survey(self.estate)
        self.run.write(self.run.root / 'state.json', {'warehouse': ONLY_SQL})
        self.run.bind_warehouse('snowflake', 'warehouse__run_sql')
        self.assertEqual(self.run.execution_binding()['binds'], 'none')
        self.run.bind_warehouse('snowflake', 'warehouse__run_sql', 'native')
        self.assertEqual(self.run.execution_binding()['binds'], 'native')
        with self.assertRaises(ProjectError):
            self.run.bind_warehouse('snowflake', 'warehouse__run_sql', 'sometimes')


if __name__ == '__main__':
    unittest.main()
