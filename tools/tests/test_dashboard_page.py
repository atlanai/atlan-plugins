"""The dashboard is a tool's page, not the model's. Codex final round 5 (PR 270 at 7592ae64, 2026-12-03), at the demo's
"Build a dashboard" step: the model wrote `.atlan-analytics/run_<id>/build_dashboard.py` and composed each tile's SQL
from the metric cards itself; every earlier Codex dashboard step did the same in /tmp or `.atlan-analytics/`. Now
`PROJECT dashboard-page` runs each metric's statement, the one breakdown the request names, and writes the page."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from analytics_run import SCRIPTS

sys.path.insert(0, str(SCRIPTS))
import dashboard_page  # noqa: E402

# A made-up yard: three jobs, one of which lost money.
METRICS = [
    {'name': 'Margin', 'description': 'Contract value less costs.',
     'definition': {'formula': 'SUM(l.amount)', 'source': {'table': 'ledger l'}, 'output': {'unit': 'GBP'},
                    'dimensions': [{'name': 'Job', 'sql': 'j.name', 'required_join': 'Job'},
                                   {'name': 'Entry', 'sql': 'l.entry'}],
                    'joins': [{'name': 'Job', 'to': 'jobs j', 'sql': 'j.id = l.job_id'}]}},
    {'name': 'On-time rate', 'description': 'Jobs finished on time.',
     'definition': {'formula': 'AVG(CASE WHEN j.late = 0 THEN 1.0 ELSE 0 END)', 'source': {'table': 'jobs j'},
                    'output': {'unit': 'fraction'}, 'mandatory_filters': ['j.done = 1']}},
]


class Run:
    """The parts of a run the page reads."""

    def __init__(self, root, kind='sqlite'):
        self.root, self.context, self.kind = root, root / 'context', kind
        self.context.mkdir(parents=True, exist_ok=True)
        (self.context / 'metrics.json').write_text(json.dumps(METRICS))

    def read(self, path):
        return json.loads(Path(path).read_text())

    def execution_binding(self):
        return {'kind': self.kind, 'tool': 'sql_tool'}


class DashboardPage(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.db = sqlite3.connect(':memory:')
        self.db.executescript(
            "CREATE TABLE jobs(id INT, name TEXT, late INT, done INT);"
            "INSERT INTO jobs VALUES (1,'Shed',0,1),(2,'Porch',1,1),(3,'Gate',0,0);"
            "CREATE TABLE ledger(job_id INT, entry TEXT, amount REAL);"
            "INSERT INTO ledger VALUES (1,'contract',900),(1,'cost',-400),(2,'contract',300),(2,'cost',-350.5),"
            "(3,'contract',200),(3,'cost',-50);")
        self.ran, self.kept = [], []

    def execute(self, sql, parameters, limit):
        self.ran.append(sql)
        cur = self.db.execute(sql, parameters)
        return {'columns': [{'name': d[0]} for d in cur.description], 'rows': [list(r) for r in cur.fetchmany(limit)]}

    def build(self, request, kind='sqlite'):
        run = Run(self.work / '.atlan-analytics' / 'run_test', kind)
        return dashboard_page.build(run, request, self.execute, self.kept.append)

    def test_every_number_on_the_page_is_a_query_result_the_run_keeps(self):
        out = self.build({'title': 'Yard', 'file': 'yard-dashboard.html',
                          'breakdown': {'metric': 'Margin', 'by': 'Job', 'order': 'asc'}})
        self.assertEqual([t['shown'] for t in out['tiles']], ['£599.50', '50.0%'])
        self.assertEqual([(r['label'], r['shown']) for r in out['breakdown']['rows']],
                         [('Porch', '-£50.50'), ('Gate', '£150'), ('Shed', '£500')])
        # Three statements, each kept with its rows: the tiles' two and the breakdown's, joined as the dimension declares.
        self.assertEqual(len(self.kept), 3)
        self.assertIn('JOIN jobs j ON j.id = l.job_id', self.ran[-1])
        page = (self.work / 'yard-dashboard.html').read_text()
        for shown in ('£599.50', '50.0%', '-£50.50', 'Porch', 'Margin by Job'):
            self.assertIn(shown, page)
        self.assertNotIn('<script', page)   # self-contained: nothing loads or computes in the browser
        self.assertEqual(out['url'], (self.work / 'yard-dashboard.html').as_uri())

    def test_the_page_goes_in_the_working_folder_never_the_run(self):
        out = self.build({'file': 'yard-dashboard.html'})
        self.assertEqual(Path(out['file']).parent, self.work)
        self.assertFalse(any((self.work / '.atlan-analytics').rglob('*.html')))

    def test_a_breakdown_by_a_dimension_the_metric_does_not_declare_is_refused(self):
        with self.assertRaisesRegex(dashboard_page.PageError, 'one of its dimensions: Entry, Job'):
            self.build({'breakdown': {'metric': 'Margin', 'by': 'Supplier'}})
        with self.assertRaisesRegex(dashboard_page.PageError, "breakdown's metric as the run names it"):
            self.build({'breakdown': {'metric': 'Profit', 'by': 'Job'}})

    def test_a_metric_that_will_not_run_is_named_and_the_rest_are_drawn(self):
        METRICS.append({'name': 'Broken', 'definition': {'formula': 'SUM(nothing)', 'source': {'table': 'ledger'}}})
        self.addCleanup(METRICS.pop)
        out = self.build({'file': 'yard-dashboard.html'})
        self.assertEqual([f['metric'] for f in out['failed']], ['Broken'])
        self.assertEqual(out['tiles'][-1]['shown'], 'Not available')
        self.assertEqual(out['tiles'][0]['shown'], '£599.50')

    def test_without_a_file_it_returns_the_tiles_for_the_hosts_own_dashboard(self):
        out = self.build({'breakdown': {'metric': 'Margin', 'by': 'Entry'}})
        self.assertNotIn('file', out)
        self.assertIn("host's dashboard", out['next'])
        self.assertFalse(list(self.work.glob('*.html')))

    def test_on_a_warehouse_the_hosts_tool_runs_the_statements_and_their_rows_come_back(self):
        asked = self.build({'file': 'yard-dashboard.html'}, kind='warehouse')
        self.assertEqual(asked['status'], 'run_on_warehouse')
        self.assertEqual([s['key'] for s in asked['statements']], ['metric:Margin', 'metric:On-time rate'])
        self.assertEqual(self.ran, [])
        out = self.build({'file': 'yard-dashboard.html', 'results': {'metric:Margin': {'rows': [[599.5]]},
                                                                     'metric:On-time rate': {'rows': [[0.5]]}}},
                         kind='warehouse')
        self.assertEqual([t['shown'] for t in out['tiles']], ['£599.50', '50.0%'])
        self.assertEqual(len(self.kept), 2)

    def test_the_command_is_on_the_project_helper(self):
        helped = subprocess.run([sys.executable, str(SCRIPTS / 'project.py'), 'dashboard-page', '--help'],
                                capture_output=True, text=True)
        self.assertEqual(helped.returncode, 0, helped.stderr)
        self.assertIn('request', helped.stdout)


if __name__ == '__main__':
    unittest.main()
