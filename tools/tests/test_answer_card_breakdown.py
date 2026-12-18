"""A breakdown's answer card led with its first row. The Ticketfuddle demo run of 2026-11-26 asked "How much net fee
revenue did Ticketfuddle earn by fee type?", got seven rows back in the query's own order, and the card read
"$1,677 · delivery": the delivery fee alone, not the $302,118 the seven rows add up to."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from analytics_run import SCRIPTS, make_run, stop_pages

sys.path.insert(0, str(SCRIPTS))
import run_facts  # noqa: E402
import visuals  # noqa: E402

QUESTION = 'How much net fee revenue did Ticketfuddle earn by fee type?'
# The rows the run's query returned, as its answer.json recorded them.
RESULT = {'columns': [{'name': 'fee_type'}, {'name': 'net_fee_revenue'}],
          'rows': [['delivery', 1677.0], ['demand', 51641.05], ['order_processing', 24655.9], ['refunded', -12175.08],
                   ['resale_buyer', 22963.8], ['resale_seller', 11481.9], ['service', 201873.12]],
          'truncated': False}
SQL = 'SELECT t.fee_type, SUM(t.amount) AS net_fee_revenue FROM ledger t GROUP BY t.fee_type'


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


class BreakdownAnswerCard(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.run = make_run(self.root, local=True)
        write(self.run / 'context' / 'metrics.json', [
            {'name': 'Net Fee Revenue', 'definition': {'formula': 'SUM(ledger.amount)', 'aggregation': {'type': 'sum'},
                                                       'output': {'unit': 'USD'}}},
            {'name': 'Fee Take Rate', 'definition': {'formula': 'SUM(f) / SUM(v)', 'aggregation': {'type': 'ratio'},
                                                     'output': {'unit': 'fraction'}}}])
        self.facts = run_facts.RunFacts(self.run)

    def tearDown(self):
        stop_pages(self.root)
        self.tmp.cleanup()

    def answer(self, result=RESULT, metric='Net Fee Revenue', **sql):
        return visuals.answer_from({'question': QUESTION, 'metrics': [metric]}, result, self.facts, **sql)

    def test_a_breakdown_of_a_metric_that_adds_up_leads_with_the_total(self):
        data = self.answer()
        self.assertEqual(data['headline'], 'Net Fee Revenue: $302,118')
        self.assertNotIn('highlight', data, 'no single row is the answer')
        self.assertEqual(len(data['rows']), 7)
        text = visuals.render('answer', {**data, 'page': ''}, plain=True)
        self.assertIn('$302,118', text.splitlines()[0])
        self.assertNotIn('▶', text)

    def test_a_one_row_answer_to_which_leads_with_its_rows_label(self):
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03), demo-off-script turn 8: "Which event had the most
        # orders?" returned one row (event, date, orders); the chip read "<number> · orders" with no event, and the model
        # named it in its own words before the chip ("a chip first": words before)
        result = {'columns': [{'name': 'event_name'}, {'name': 'event_date'}, {'name': 'orders'}],
                  'rows': [['Spring Gala: Main Stage', '2026-03-14', 517]]}
        data = visuals.answer_from({'question': 'Which event had the most orders?'}, result, self.facts)
        self.assertEqual(data['headline'], 'Spring Gala: Main Stage: 517')
        self.assertEqual(data['highlight'], 'Spring Gala: Main Stage')
        self.assertEqual(visuals.chip('answer', data), '▪ **517** · Spring Gala: Main Stage')
        # One number and nothing to name: as before
        alone = visuals.answer_from({'question': 'How many orders?'}, {'columns': ['orders'], 'rows': [[517]]}, self.facts)
        self.assertEqual(visuals.chip('answer', alone), '▪ **517** · orders')

    def test_a_count_by_venue_from_a_rate_reads_as_a_count(self):
        # The demo eval of 2026-12-02: tickets by venue, answered from Fee Take Rate's table, read "598600%".
        result = {'columns': ['venue', 'tickets'], 'rows': [['Riverside', 5986], ['Gasworks', 2086]], 'truncated': False}
        data = self.answer(result, metric='Fee Take Rate')
        self.assertEqual(data['unit'], 'count')
        text = visuals.render('answer', {**data, 'page': ''}, plain=True)
        self.assertNotIn('%', text)
        self.assertIn('5,986', text)

    def test_a_breakdown_of_a_rate_never_adds_its_rows(self):
        result = {'columns': ['fee_type', 'fee_take_rate'], 'rows': [['primary', 0.27], ['resale', 0.12]]}
        self.assertNotIn('0.39', self.answer(result, 'Fee Take Rate')['headline'])

    def test_a_top_n_or_cut_short_result_never_claims_a_total(self):
        self.assertEqual(self.answer(sql=SQL + ' ORDER BY 2 DESC LIMIT 3')['headline'], 'delivery: $1,677')
        self.assertEqual(self.answer({**RESULT, 'truncated': True})['headline'], 'delivery: $1,677')

    def test_a_null_value_in_the_first_row_keeps_the_card(self):
        # A job with no rework logged returns NULL beside its name; the card was dropped because the first row's value
        # column was read as having no number.
        result = {'columns': ['job', 'net_fee_revenue'], 'rows': [['P01', None], ['P02', 30084.0], ['P03', 3716.0]]}
        data = self.answer(result)
        self.assertEqual(data['headline'], 'Net Fee Revenue: $33,800')
        self.assertEqual(data['rows'], [['P02', 30084.0], ['P03', 3716.0]])



    def test_a_breakdown_leads_with_the_column_named_for_the_metric(self):
        # Desktop session, PR 270 at f0845597, 2026-12-03: gross margin by job returned contract value, labour,
        # materials and the margin, and the card led with contract value, the first number column.
        result = {'columns': [{'name': 'job'}, {'name': 'contract_value'}, {'name': 'net_fee_revenue'}],
                  'rows': [['Job A', 900.0, 120.0], ['Job B', 700.0, 80.0]], 'truncated': False}
        data = self.answer(result)
        self.assertEqual(data['rows'], [['Job A', 120.0], ['Job B', 80.0]])
        self.assertEqual(data['headline'], 'Net Fee Revenue: $200')

    def test_a_saved_querys_answer_leads_with_its_own_answer_column(self):
        # Principles review of PR 270 (2026-12-03): for a saved query the tool decides the column, from the saved
        # query's verified-query record (the column it returns and does not group by), whatever `column` says.
        write(self.run / 'context' / 'queries.json', [{'name': 'margin-by-job', 'definition': {
            'sql': 'SELECT job, SUM(m) AS margin FROM t GROUP BY job', 'extensions': {'metrics_agent': {'vq_id': 'bi-a'}}}}])
        write(self.facts.engine / 'verified_queries.bi.json', {'objects': [
            {'vq_id': 'bi-a', 'group_by': ['job'], 'witness': {'columns': ['job', 'margin'], 'sample': [['Job A', '120.0']]}}]})
        facts = run_facts.RunFacts(self.run)
        result = {'columns': [{'name': 'job'}, {'name': 'contract_value'}, {'name': 'margin'}],
                  'rows': [['Job A', 900.0, 120.0], ['Job B', 700.0, 80.0]], 'truncated': False}
        data = visuals.answer_from({'question': QUESTION, 'metrics': ['margin-by-job'], 'column': 'contract_value'}, result, facts)
        self.assertEqual(data['rows'], [['Job A', 120.0], ['Job B', 80.0]])

    def test_several_number_columns_and_none_named_refuses_naming_the_column_flag(self):
        result = {'columns': [{'name': 'job'}, {'name': 'contract_value'}, {'name': 'margin'}],
                  'rows': [['Job A', 900.0, 120.0], ['Job B', 700.0, 80.0]], 'truncated': False}
        with self.assertRaisesRegex(visuals.AnswerColumnUnclear, '"column"'):
            self.answer(result)
        named = visuals.answer_from({'question': QUESTION, 'metrics': ['Net Fee Revenue'], 'column': 'margin'},
                                    result, self.facts)
        self.assertEqual(named['rows'], [['Job A', 120.0], ['Job B', 80.0]])

if __name__ == '__main__':
    unittest.main()
