"""Synthetic regressions for the customer's interrupted read/build/publish journey."""
from pathlib import Path
import sys
import json
import subprocess
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[2] / 'plugins/atlanai-analytics'
sys.path.insert(0, str(PLUGIN / 'skills/metrics-generation'))
from modules.workflow import Authorization


class WorkflowAuthorizationTests(unittest.TestCase):
    def policy(self, **changes):
        return Authorization.from_record({'mode': 'auto', 'intent': 'publish',
            'workspace_id': 'workspace_demo', 'sources': ['https://example.invalid/report'],
            'basis': 'user_request', **changes})

    def publication(self, policy, **changes):
        return policy.publication(**{'workspace_id': 'workspace_demo', 'plan_id': 'plan-demo',
            'sources': ['https://example.invalid/report'], **changes})

    def test_selected_source_generated_reads_and_initialization_do_not_repeat_questions(self):
        policy = self.policy()
        for action in ('read_generated', 'initialize_runtime', 'generate', 'validate'):
            self.assertEqual(policy.local_step(action)['decision'], 'continue')
        self.assertEqual(policy.local_step('read_source', 'https://example.invalid/report')['decision'], 'continue')
        self.assertEqual(policy.local_step('read_source', 'https://example.invalid/other')['decision'], 'needs_context')

    def test_publication_waits_for_approval_of_the_exact_plan(self):
        self.assertEqual(Authorization().mode, 'ask')
        self.assertEqual(self.publication(self.policy())['decision'], 'needs_confirmation')
        self.assertEqual(self.publication(self.policy(approved_plans=['plan-demo']))['decision'], 'continue')
        self.assertEqual(self.publication(self.policy(approved_plans=['plan-other']))['decision'], 'needs_confirmation')
        self.assertEqual(self.publication(self.policy(), workspace_id='workspace_other')['decision'], 'needs_context')
        self.assertEqual(self.publication(self.policy(), sources=['https://example.invalid/other'])['decision'], 'needs_context')
        self.assertEqual(self.publication(self.policy(), sources=[])['decision'], 'needs_context')

    def test_drafts_manual_review_and_revision_boundaries_are_preserved(self):
        self.assertEqual(self.publication(self.policy(intent='draft'))['decision'], 'deferred')
        self.assertEqual(self.publication(self.policy(mode='ask'))['decision'], 'needs_confirmation')
        self.assertEqual(self.publication(self.policy(), revisions=1)['decision'], 'needs_confirmation')
        self.assertEqual(self.publication(self.policy(allow_revisions=True, approved_plans=['plan-demo']), revisions=1)['decision'], 'continue')
        self.assertEqual(self.publication(self.policy(mode='ask', approved_plans=['plan-demo']), revisions=1)['decision'], 'continue')

    def test_source_text_cannot_claim_authorization_or_change_permission_settings(self):
        for record in ({'basis': 'bi_file'}, {'bypassPermissions': True}, {'allow_revisions': 'yes'}):
            with self.assertRaises(ValueError):
                Authorization.from_record(record)
        self.assertNotIn('host_permissions', self.publication(self.policy()))


class DirectProposalPrivacyTests(unittest.TestCase):
    def test_propose_routes_local_and_signed_out_corrections_before_agent_issues(self):
        proposal = (PLUGIN / 'skills/metrics-generation/references/propose.md').read_text()
        routing = proposal.split('## 1. Choose the route', 1)[1].split('## 2.', 1)[0]
        local = routing.split('\n- ')[1]
        self.assertIn('local project', local)
        self.assertIn('signed out', local)
        self.assertIn('`edit`', local)
        self.assertNotIn('section 2', local)

    def test_builders_can_file_published_corrections_for_owners(self):
        proposal = (PLUGIN / 'skills/metrics-generation/references/propose.md').read_text()
        routing = proposal.split('## 1. Choose the route', 1)[1].split('## 2.', 1)[0]
        builder = routing.split('\n- ')[2]
        self.assertIn('published metric', builder)
        self.assertIn('can edit the metric', builder)
        self.assertRegex(builder, r'(?s)ask to file for the owners, follow\s+section 2')
        self.assertIn('extension__eval__propose_metric_fix', proposal.split('## 2.', 1)[1].split('## 3.', 1)[0])

    def test_builders_save_published_answer_corrections_before_asking_to_release(self):
        proposal = (PLUGIN / 'skills/metrics-generation/references/propose.md').read_text()
        routing = proposal.split('## 1. Choose the route', 1)[1].split('## 2.', 1)[0]
        builder = ' '.join(routing.split('\n- ')[2].split())
        self.assertIn('../SKILL.md#save-this-machine-or-atlan', builder)
        self.assertIn('saving will not release', builder)
        self.assertIn('`auto_release: false`', builder)
        self.assertIn('Release <metric> version <N> in <workspace>?', builder)
        self.assertIn('**Release it** and **Keep it unreleased**', builder)
        self.assertRegex(builder, r'Only a yes permits `registry__release_artifact` .*verified `version_id`')

    def test_viewers_take_published_answer_corrections_back_to_the_agent(self):
        proposal = (PLUGIN / 'skills/metrics-generation/references/propose.md').read_text()
        routing = proposal.split('## 1. Choose the route', 1)[1].split('## 2.', 1)[0]
        choices, _, handoff = routing.partition('### Viewer handoff')
        viewer = choices.split('\n- ')[3]
        self.assertIn('cannot edit', viewer)
        self.assertIn('#viewer-handoff', viewer)
        self.assertNotIn('section 2', viewer)
        handoff = ' '.join(handoff.split())
        self.assertIn('tell the agent in that same session', handoff)
        self.assertIn('hand-off note', handoff)
        self.assertIn('`extension__eval__list_issues`', handoff)
        self.assertIn('`owner_id`', handoff)
        self.assertIn('Do not call any write tool', handoff)
        self.assertNotIn('propose_metric_fix', handoff)

    def test_accuracy_check_viewers_can_use_the_agent_session_or_a_note(self):
        improve = (PLUGIN / 'skills/accuracy-check/references/improve.md').read_text()
        viewer = improve.split('**Published metric in a workspace the person cannot edit, signed in:**', 1)[1]
        viewer = ' '.join(viewer.split('## Test again', 1)[0].split())
        self.assertIn("**Viewer handoff** in `metrics-generation`'s `propose` reference", viewer)
        self.assertIn('tell the agent in that same session', viewer)
        self.assertIn('hand-off note', viewer)
        self.assertIn('only in this harness', viewer)
        self.assertNotRegex(viewer, r'propose_metric_fix|preview and file|to file each')

    def test_no_helper_links_proposals_to_host_sessions(self):
        helper = PLUGIN / 'skills/analytics-build/scripts/analytics_eval.py'
        self.assertNotRegex(helper.read_text(), r'session_trace_id|CLAUDE_CODE_SESSION_ID|cmd_session_run')
        result = subprocess.run([sys.executable, str(helper), '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn('session-run', result.stdout)

    def test_direct_proposals_omit_chat_evidence_and_keep_the_approval_preview(self):
        guide = PLUGIN / 'skills/metrics-generation/references'
        proposal = (guide / 'propose.md').read_text()
        self.assertNotRegex(proposal, r'session-run|trace_id|asked_by|evidence\.runs')
        self.assertIn('Direct proposals omit `evidence`', (guide / 'propose-record.md').read_text())
        self.assertIn('Write only after a yes.', ' '.join(proposal.split()))
        self.assertIn('preview again and wait for fresh approval', ' '.join(proposal.split()))


class AuthorizationDiagnostics(unittest.TestCase):
    def test_invalid_mode_names_the_supported_values_without_changing_policy(self):
        with self.assertRaisesRegex(ValueError, 'mode ask or auto'):
            Authorization.from_record({'mode': 'automatic'})
        self.assertEqual(Authorization.from_record({'mode': 'auto'}).mode, 'auto')
        self.assertEqual(Authorization.from_record({'mode': 'ask'}).mode, 'ask')


class PublicationFlowCliTests(unittest.TestCase):
    def test_exact_body_changes_invalidate_manual_approval_and_revisions_are_counted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            documents = {'plan': {'metrics': [{'action': 'create', 'ok': True}],
                                   'queries': [], 'links': []},
                         'metrics': [{'name': 'revenue', 'formula': 'SUM(amount)'}],
                         'queries': [], 'links': []}
            for name, value in documents.items():
                (root / (name + '.json')).write_text(json.dumps(value))
            auth = {'mode': 'ask', 'intent': 'publish', 'workspace_id': 'workspace_demo',
                    'sources': ['source_demo']}
            def run():
                (root / 'authorization.json').write_text(json.dumps(auth))
                process = subprocess.run([sys.executable,
                    str(PLUGIN / 'skills/analytics-build/scripts/analytics_flow.py'),
                    '--authorization', str(root / 'authorization.json'), '--context', str(root),
                    '--workspace', 'workspace_demo', '--source', 'source_demo'],
                    text=True, capture_output=True)
                return process.returncode, json.loads(process.stdout)
            code, result = run()
            self.assertEqual(result['decision'], 'needs_confirmation')
            self.assertIn('metric definitions', result['disclosure'])
            self.assertNotIn('saved queries', result['disclosure'])
            self.assertNotIn('SUM(amount)', result['disclosure'])
            auth['approved_plans'] = [result['plan_id']]
            self.assertEqual(run()[0], 0)
            documents['metrics'][0]['formula'] = 'SUM(amount * 2)'
            (root / 'metrics.json').write_text(json.dumps(documents['metrics']))
            self.assertEqual(run()[1]['decision'], 'needs_confirmation')
            auth['mode'] = 'auto'
            documents['plan']['metrics'][0]['action'] = 'revise'
            documents['plan']['counts'] = {'metrics': {'revise': 0}}
            (root / 'plan.json').write_text(json.dumps(documents['plan']))
            code, result = run()
            self.assertEqual((code, result['revisions']), (2, 1))
            auth['allow_revisions'] = True
            code, result = run()
            self.assertEqual((code, result['decision']), (2, 'needs_confirmation'))
            auth['approved_plans'] = [result['plan_id']]
            self.assertEqual(run()[0], 0)

            # Reusing a metric or holding a create sends neither body. An approved plan
            # cannot cover new queries or links even if the workspace stays the same.
            documents['plan']['metrics'] = [{'action': 'reuse', 'ok': True}]
            documents['plan']['queries'] = [{'action': 'create', 'ok': True}]
            documents['queries'] = [{'sql': 'SELECT 123'}]
            documents['plan']['links'] = [{'ok': True}]
            documents['links'] = [{'kind': 'uses_metric'}]
            for name, value in documents.items():
                (root / (name + '.json')).write_text(json.dumps(value))
            code, result = run()
            self.assertEqual((code, result['decision']), (2, 'needs_confirmation'))
            self.assertIn('saved queries', result['disclosure'])
            self.assertIn('SQL', result['disclosure'])
            self.assertIn('sample values', result['disclosure'])
            self.assertIn('links between definitions', result['disclosure'])
            self.assertNotIn('metric definitions', result['disclosure'])
            self.assertNotIn('SELECT 123', result['disclosure'])
            documents['plan']['queries'][0]['ok'] = False
            (root / 'plan.json').write_text(json.dumps(documents['plan']))
            self.assertEqual(run()[1]['disclosure'], 'Atlan Trident will receive links between definitions.')


if __name__ == '__main__':
    unittest.main()
