"""The improve journey, through the toolkit's own commands as the model runs them, with Atlan stubbed. One test per
thing the person sees or a failure we hit; the cards' wording is flow.json's and is not tested again here."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / 'plugins/atlanai-analytics/skills'
sys.path.insert(0, str(SKILLS / 'analytics-toolkit/scripts'))
import toolkit  # noqa: E402
from kit import account, agent, check, flow, improvement, job  # noqa: E402

FLOW, ASSETS = SKILLS / 'analytics-demo/flow.json', SKILLS / 'analytics-demo/assets'


class Journey(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        self.addCleanup(patch.stopall)
        templates = json.loads((ASSETS / 'yard/trident/issues.json').read_text())
        runs = {r['id']: r for r in json.loads((ASSETS / 'yard/trident/runs.json').read_text())}
        # Atlan, as a person who set the demo up before sees it: two Fixit workspaces, one they only read.
        self.atlan = {
            'registry:/workspaces': [{'id': 'ws1', 'name': 'fixit-agent-demo', 'display_name': 'Fixit agent (demo)', 'created_at': '2026-12-09'},
                                     {'id': 'ws2', 'name': 'fixit-other', 'display_name': 'Fixit other', 'created_at': '2026-12-01'},
                                     {'id': 'ws3', 'name': 'sales', 'display_name': 'Sales'}],
            'agent:/agents': [{'id': 'agent_fixit', 'display_name': 'Fixit job profit agent', 'workspace_id': 'ws1'},
                              {'id': 'agent_other', 'display_name': 'Fixit job profit agent', 'workspace_id': 'ws2'}],
            'agent:/agents/agent_fixit/sessions': [{'id': f'session_{n}'} for n in range(9)],
            'registry:/artifacts/metric': [{'id': 'metric_gm', 'name': 'Gross Margin'}, {'id': 'metric_rc', 'name': 'Rework Cost'}],
            'registry:/artifacts/sql_query': [], '/eval/v1/issues': [], 'registry:/artifacts/file': [],
            'registry:/artifacts/dataset_record': [],
            'registry:/artifacts/dataset': [{'id': 'dataset_evals', 'name': 'fixit-demo-scenarios'}],
            'registry:/artifacts/experiment': [{'id': 'experiment_base', 'name': 'fixit-job-profit-agent-baseline'}]}
        self.heads = {'agent:/agents/agent_fixit': {'permissions': {'update': True}},
                      'registry:/artifacts/experiment/experiment_base': {'metadata': {'experiment_status': 'completed'}},
                      'registry:/workspaces/ws1/members/me': {'role': 'admin'},
                      'registry:/workspaces/ws2/members/me': {'role': 'viewer'}}
        for n, t in enumerate(templates, 1):
            metric = ['metric_gm', 'metric_rc'][n - 1]
            self.atlan['/eval/v1/issues'].append({'id': f'issue_{n}', 'name': t['slug'], 'subject_id': 'agent_fixit'})
            self.heads[f'/eval/v1/issues/issue_{n}'] = {'display_name': t['title'], 'description': 'd', 'reasoning': 'r', 'severity': t['severity']}
            self.atlan[f'/eval/v1/issues/issue_{n}/sessions'] = [{'id': f'session_{n}', 'external_session_id': f'trace_{n}'}]
            self.atlan[f'agent:/sessions/session_{n}/messages'] = runs[t['run']]['messages']
            self.atlan['registry:/artifacts/file'].append({'id': f'file_{n}', 'name': t['slug'] + '-proposal'})
            self.heads[f'registry:/artifacts/file/file_{n}'] = {'source_metadata': {'atlan_improvement': {
                'subject_id': metric, 'subject_name': t['metric'], 'base_version_ordinal': 1, 'improvement_status': 'ready',
                'changes': [{'id': f'chg_{i}', 'op': {'op': 'replace_field', **c}} for i, c in enumerate(t['changes'], 1)]}}}
            self.atlan['registry:/artifacts/dataset_record'].append({'id': f'rec_{n}', 'name': t['slug'] + '-scenario'})
            self.heads[f'registry:/artifacts/dataset_record/rec_{n}'] = {'input': {'question': t['scenario']['question']},
                                                                         'expected': {'sql': t['scenario']['sql'], 'answer': 'Gross margin by job: …'}}
            self.heads['registry:/artifacts/metric/' + metric] = {'version_ordinal': 1, 'etag': 'e1', 'description': 'What it measures.',
                                                                  'definition': {'version': 1, 'examples': []}}
        self.posts = []
        def request(method, path, body=None, **k):
            if method == 'post':
                self.posts.append((path, body))
                return {'version_id': 'v2', 'version_ordinal': 2, 'id': 'new', **({'name': body['name']} if body and 'name' in body else {})}
            if 'channel=latest' in path:
                return {'version_ordinal': 2}   # the append is live
            return copy.deepcopy(self.heads.get(path.split('?')[0], {}))
        listing = lambda path, **q: copy.deepcopy(self.atlan.get(path, []))
        from kit import issue
        for mod in (improvement, agent, account, issue):
            patch.object(mod, 'request', side_effect=request).start()
        for mod in (improvement, agent):
            patch.object(mod, 'listing', side_effect=listing).start()
        self.permissions = ['workspaces_create']
        def cli(*args):
            if args[:2] == ('auth', 'status'):
                return {'state': 'authenticated', 'userID': 'user_fixture', 'orgID': 'org_fixture'}
            return {'permissions': self.permissions}   # registry:/auth/whoami
        patch.object(account, 'cli', side_effect=cli).start()
        patch.object(check, 'local_context').start()
        patch.object(check, 'expected_answer', side_effect=lambda f, j, sc: ('Gross margin by job: Mr Bramley (P08) £46,467', ['P08'])).start()
        patch.object(job, 'project', return_value={}).start()
        from kit import issue
        for mod in (improvement, issue):   # a proposal's file in Atlan: written as Atlan holds it, not tested here
            patch.object(mod, 'save_proposal', side_effect=lambda j, r, p: r.update(proposal=p)).start()
        self.real_reset = improvement.reset_demo
        self.reset = patch.object(improvement, 'reset_demo').start()

    # ---- the toolkit, as the model runs it ----
    def tk(self, *args, stdin=None):
        out = io.StringIO()
        with redirect_stdout(out), patch.object(sys, 'stdin', io.StringIO(stdin or '')):
            toolkit.main(['--folder', self.folder, *args])
        return json.loads(out.getvalue().strip().splitlines()[-1])

    def start(self):
        return self.tk('job', 'start', '--flow', str(FLOW), '--samples', str(ASSETS), '--intent', 'improve')

    def until_card(self, res):
        """Follow each result's next until a card is asked; the card's result."""
        for _ in range(20):
            if 'ask_native' in res or (res.get('print') and res.get('id')):
                return res
            move = res.get('next') or {}
            if move.get('kind') == 'question':
                res = self.tk('question', 'get', move['run'])
            elif move.get('kind') == 'command' and not move['run'].startswith(('agent prepare', 'check start', 'regress start')):
                res = self.tk(*move['run'].split())   # setup and the checks with answering agents are run by a test itself
            else:
                return res
        self.fail('no card reached')

    def tracker(self, res=None):
        res = res or self.tk('job', 'state')
        return [(t['content'], t['status']) for t in (res.get('state') or res)['tracker']]

    def to_gaps(self):
        card = self.until_card(self.start())
        self.assertEqual(card['id'], 'demo.improve.pick_workspace')
        return self.until_card(self.tk('question', 'choose', 'demo.improve.pick_workspace.ws1'))

    # ---- the tests ----
    def test_the_workspace_is_offered_first_and_their_own_words_set_one_up(self):
        # The owner's flow (2026-12-10): "let me find if there is any agent. Found this workspace which may be relevant",
        # then "don't have an agent yet" in their own words: set one up. Only workspaces they can change are offered.
        card = self.until_card(self.start())
        self.assertEqual(card['id'], 'demo.improve.pick_workspace')
        self.assertEqual([o['label'] for o in card['ask_native']['options']], ['Fixit agent (demo)', 'No, set up a demo agent'])
        self.assertEqual(self.tracker(card)[:2], [('Validate sign-in', 'completed'), ('Find your demo workspace', 'in_progress')])
        res = self.tk('question', 'choose', 'demo.improve.pick_workspace', '--typed', '-', stdin="I don't have an agent yet")
        res = self.until_card(res)   # access measured, no agent: setup is next, in a new workspace
        self.assertEqual(res['next']['run'], 'agent prepare --sample yard')
        self.assertTrue(res['show_first'].startswith('Setting up the Fixit job profit agent'))   # codex-9: no silent wait
        self.assertEqual(self.tracker()[1], ('Find your demo workspace: none of yours; setting one up', 'completed'))
        with patch.object(agent, 'ship'), patch.object(agent, 'traces'), patch.object(improvement, 'prepare_issues'), \
                patch('kit.regress.publish_baseline'), patch.object(improvement, 'check_improvements', return_value={}):
            agent.prepare(self.folder, 'yard')
        self.assertEqual(self.posts[0][0], 'registry:/workspaces')   # a new one, though "Fixit agent (demo)" exists
        self.assertNotEqual(self.posts[0][1]['name'], 'fixit-agent-demo')

    def test_creating_a_workspace_needs_the_permission_checked_first(self):
        self.permissions = []
        self.until_card(self.start())
        card = self.until_card(self.tk('question', 'choose', 'demo.improve.pick_workspace.new'))
        self.assertEqual(card['id'], 'demo.improve.create_access')   # measured, not discovered when setup fails
        self.permissions = ['workspaces_create']
        self.assertEqual(self.until_card(self.tk('question', 'choose', 'demo.improve.create_access.retry'))['next']['run'],
                         'agent prepare --sample yard')

    def test_a_picked_workspace_finds_its_agent_and_the_gaps_card_waits_for_a_yes(self):
        card = self.to_gaps()
        self.assertEqual(card['id'], 'demo.improve.gaps')
        self.assertIn('Set up in your Atlan: Fixit job profit agent, with its metrics and 9 recent runs.', card['print'])
        self.assertIn('answered 2 questions wrong', card['print'])
        self.assertEqual(self.tk('job', 'state')['state']['tracker'][2]['content'],
                         'Find or set up the demo agent: found Fixit job profit agent')   # ws1's, not ws2's
        # Desktop, 2026-12-10: Fix was under way while the card asked "fix them?".
        self.assertEqual(self.tracker()[3:5], [("Find gaps in your agent's recent runs", 'in_progress'),
                                               ('Fix what your agent got wrong', 'pending')])

    def test_a_second_session_walks_the_journey_from_the_top(self):
        # Desktop, 2026-12-10: a second "help me improve" resumed the first session's job, opened its list on Fix with
        # "none found" and went straight to the gaps card.
        self.to_gaps()
        self.tk('question', 'choose', 'demo.improve.gaps.fix')
        res = self.start()
        self.assertEqual(res['status'], 'started')
        self.assertEqual({s for _, s in self.tracker(res)[1:]}, {'pending'})
        self.reset.reset_mock()
        self.assertEqual(self.to_gaps()['id'], 'demo.improve.gaps')
        self.reset.assert_called_once()   # the demo's metrics go back as they were

    def test_fixes_are_staged_proved_checked_then_published_with_evals(self):
        self.to_gaps()
        card = self.until_card(self.tk('question', 'choose', 'demo.improve.gaps.fix'))
        first = card['ask_native']['questions'][0]
        self.assertIn('(P08)', first['question'])   # rows the person can match, by name and ID
        self.assertIn('+ Example question:', first['options'][0]['preview'])
        # An option's id counts as that option: passed as their own words, the fix card came round twice (Desktop,
        # 2026-12-10).
        res = self.tk('question', 'choose', 'demo.improve.fix', '--answers', '-',
                      stdin=json.dumps({'Offcut': 'demo.improve.fix.apply', 'Yard tax': 'Apply it'}))
        self.assertEqual([r.get('decision') for r in improvement.issues(job.load_job(self.folder))], ['apply', 'apply'])
        stuck = self.tk('question', 'get', 'demo.improve.fix')   # asked again before they're carried out: the way on
        self.assertEqual(stuck['next']['run'], 'improvement apply --issue 1')
        with patch.object(check, 'validate_sql'):
            while (res.get('next') or {}).get('run', '').startswith('improvement apply'):
                res = self.tk(*res['next']['run'].split())
        self.assertFalse(self.posts)   # applied here only: nothing reaches Atlan before their yes
        j = job.load_job(self.folder)   # the proof and the regression check, as their skills record them
        for row in improvement.issues(j):
            row['status'] = 'held'
        j.update(regress_settled=True, regressions_tested=True); j['picks']['demo.improve.proved'] = 'check'
        improvement.facts(j); job.save_job(self.folder, j)
        card = self.until_card(self.tk('job', 'state'))
        self.assertEqual(card['id'], 'demo.improve.publish')
        self.assertEqual([o['label'] for o in card['ask_native']['options']],
                         ['Publish and add to evals', 'Publish the changes only', 'Not now'])
        self.assertIn('Gross Margin and Rework Cost', card['ask_native']['options'][0]['description'])
        with patch('kit.agent.find_or_create', side_effect=lambda p, b, ws: self.posts.append((p, b)) or {'id': 'rec'}):
            res = self.tk(*self.tk('question', 'choose', 'demo.improve.publish.evals')['next']['run'].split())
        versions = [p for p, _ in self.posts if p.endswith('/versions')]
        records = [b for p, b in self.posts if p.endswith('dataset_record')]
        self.assertEqual(len(versions), 2)
        self.assertEqual(len(records), 2)
        self.assertNotIn('sql', records[0]['expected'])   # the answer key stays local
        closing = self.until_card(res)
        self.assertIn('YOUR AGENT GOT BETTER', closing['ask_native']['question'])
        self.assertIn('Its evals now ask these 2 too.', closing['ask_native']['question'])

    def test_try_another_change_writes_a_new_one(self):
        # Desktop, 2026-12-10: reopened, the card offered the change already in the metric, and the model's own new change
        # was refused for want of the person's words.
        self.to_gaps(); self.tk('question', 'choose', 'demo.improve.gaps.fix')
        j = job.load_job(self.folder)
        rows = improvement.issues(j)
        rows[0].update(status='not held', reason='The agent never read Gross Margin.', staged={'base_version': 1}, previous_version=1)
        rows[1].update(status='held')
        improvement.facts(j); job.save_job(self.folder, j)
        card = self.until_card(self.tk('job', 'state'))
        self.assertEqual(card['id'], 'demo.improve.done')
        self.assertIn('Write a different change to Gross Margin', card['ask_native']['options'][0]['description'])
        picked = self.tk('question', 'choose', 'demo.improve.done.retry')
        res = self.tk(*picked['next']['run'].split())
        self.assertEqual(res['next']['run'], 'improvement revise --issue 1 --input -')
        self.assertIn("Why the last change didn't hold", res['next']['say'])
        self.assertEqual(self.tracker()[4:6], [('Fix what your agent got wrong', 'completed'),   # the list never unticks
                                               ('Prove the changes fix the issues', 'in_progress')])   # a retry is part of Prove
        same = {'metric': 'Gross Margin', 'changes': [{'path': 'examples', 'value': []}], 'reasoning': 'Again.'}
        self.assertEqual(self.tk('improvement', 'revise', '--issue', '1', '--input', '-', stdin=json.dumps(same))['status'], 'refused')

    def test_the_card_waits_for_the_task_list_and_keeps_its_result(self):
        # Desktop, 2026-12-10: told twice, the model asked the card with the list behind; and a card held back for the list
        # came back without the result it carried (codex-6).
        card = self.until_card(self.start())
        self.tk('job', 'tasks', '--kept', 'yes')
        j = job.load_job(self.folder); j['lead'] = 'Before your changes: 0 of 2 right (0%)'; job.save_job(self.folder, j)
        held = self.tk('question', 'get', card['id'])
        self.assertNotIn('ask_native', held)
        self.assertEqual(held['next']['run'], 'job tasks --synced')
        card = self.tk('job', 'tasks', '--synced')
        self.assertTrue(card['ask_native']['question'].startswith('Before your changes: 0 of 2 right (0%)'))

    def test_a_fresh_start_restores_only_a_changed_metric(self):
        # codex-6, 2026-12-10: every session wrote an identical new version of each metric, and cleared the trusted answer.
        self.to_gaps()
        for metric in ('metric_gm', 'metric_rc'):
            self.heads[f'registry:/artifacts/metric/{metric}/versions/1'] = copy.deepcopy(self.heads['registry:/artifacts/metric/' + metric])
        j = job.load_job(self.folder)
        with patch.object(improvement, 'restore_version') as restore, patch.object(improvement, 'save_proposal'), \
                patch.object(improvement, 'fixture', return_value=[]):
            self.real_reset(self.folder, j)
            restore.assert_not_called()
            self.assertTrue(all(r.get('should') for r in improvement.issues(j)))
            self.heads['registry:/artifacts/metric/metric_gm']['description'] = 'What it measures. Your team calls this offcut.'
            self.real_reset(self.folder, j)
            self.assertEqual(restore.call_count, 1)   # only the one that was published

    def test_the_flow_is_valid_and_its_prerequisites_are_facts(self):
        f = json.loads(FLOW.read_text())
        self.assertEqual(flow.check_flow(f, ASSETS), [])
        f['stages']['improve']['requires'][2]['fact'] = 'job:workspace_find'
        self.assertIn('stage group: prerequisite must name a fact, not an action', flow.check_flow(f, ASSETS))


if __name__ == '__main__':
    unittest.main()
