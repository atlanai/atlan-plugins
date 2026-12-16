"""A real Tableau workbook read end to end. The retired Ticketfuddle demo (box-office) was the only bundled Tableau
dashboard; its workbook stays here as a test fixture, outside the plugin, so the reader keeps one whole-workbook check:
three custom SQL data sources, seven measures (an IIF average and a FIXED level-of-detail among them) and seven tiles."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine/src'
WORKBOOK = Path(__file__).resolve().parent / 'fixtures/tableau/box-office-pulse.twb'
# The reader imports the engine's compiler, which needs the runtime's packages (PyYAML).
HAVE_ENGINE = importlib.util.find_spec('yaml') is not None
if HAVE_ENGINE:
    sys.path.insert(0, str(ENGINE))
    from metrics_agent.plugs.readers import tableau  # noqa: E402


def setUpModule():
    if not HAVE_ENGINE:
        raise unittest.SkipTest('the metrics engine needs PyYAML; run with the metrics runtime')


class TicketfuddleWorkbookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = tableau.parse(WORKBOOK, dialect='sqlite')

    def test_it_reads_as_a_tableau_model(self):
        self.assertEqual(self.model['vendor'], 'tableau')
        self.assertEqual(self.model['model_name'], 'box-office-pulse')
        self.assertEqual(self.model['relationships'], [])

    def test_each_custom_sql_source_names_the_tables_it_reads(self):
        tables = {t['name']: t['source_lineage'] for t in self.model['tables']}
        self.assertEqual(sorted(tables), ['Box Office', 'Event Sales', 'Fee Ledger'])
        self.assertEqual({lin['object_kind'] for lin in tables.values()}, {'custom-sql'})
        reads = lambda name: sorted(r.rpartition('.')[2] for r in tables[name]['reads'])
        self.assertEqual(reads('Box Office'), ['events', 'orders', 'tickets', 'venues'])
        self.assertEqual(reads('Fee Ledger'), ['events', 'orders', 'refunds', 'tickets'])
        self.assertEqual(reads('Event Sales'), ['events', 'orders', 'tickets', 'venues'])
        self.assertIn('/ n.tick', tables['Box Office']['raw_expression'], 'order fees are shared across the order')

    def test_every_measure_keeps_its_formula_and_home(self):
        got = {m['name']: (m['home_table'], m['formula'], m['formula_language']) for m in self.model['measures']}
        self.assertEqual(len(got), 7)
        self.assertEqual(got['Tickets per Order'][1], 'AVG({FIXED [order_id] : COUNT([ticket_id])})')
        self.assertEqual(got['Avg Ticket Price'][1], 'SUM(IIF([is_comp] = 0, [face_value], 0)) / SUM(IIF([is_comp] = 0, 1, 0))')
        self.assertEqual(got['Sell-Through'][:2], ('Event Sales', 'SUM([tickets_issued]) / SUM([capacity])'))
        self.assertEqual(got['Net Fee Revenue'][:2], ('Fee Ledger', 'SUM([amount])'))
        self.assertEqual({lang for _h, _f, lang in got.values()}, {'tableau-calc'})
        self.assertTrue(all(m['aggregation_at_use_site'] for m in self.model['measures']))

    def test_the_dashboard_has_four_cards_and_three_charts(self):
        tiles = [(u['visual_id'], u['visual_type'], u['measures'], u['columns']) for u in self.model['usage']]
        self.assertEqual(tiles, [
            ('Gross Sales', 'Text', ['Gross Sales'], []),
            ('Fee Take Rate', 'Text', ['Fee Take Rate'], []),
            ('Net Fee Revenue', 'Text', ['Net Fee Revenue'], []),
            ('Sell-Through', 'Text', ['Sell-Through'], []),
            ('Gross Sales by Month', 'Line', ['Gross Sales'], ['MONTH-TRUNC(order_date)']),
            ('Fee Income by Type', 'Bar', ['Net Fee Revenue'], ['fee_type']),
            ('Sell-Through by Event', 'Bar', ['Sell-Through'], ['event_name'])])
        self.assertEqual({d['name'] for u in self.model['usage'] for d in u['dashboards']}, {'Box Office Pulse'})
        self.assertEqual(self.model['usage'][0]['number_format'], 'c"$"#,##0;-"$"#,##0')

    def test_the_workbook_and_its_three_sources_are_assets(self):
        self.assertEqual([(a['role'], a['name']) for a in self.model['assets']],
                         [('workbook', 'box-office-pulse'), ('datasource', 'Box Office'),
                          ('datasource', 'Fee Ledger'), ('datasource', 'Event Sales')])


if __name__ == '__main__':
    unittest.main()
