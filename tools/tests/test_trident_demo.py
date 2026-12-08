"""Improve commands use recorded evidence and never file preview issues."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / 'plugins/atlanai-analytics/skills'
sys.path.insert(0, str(SKILLS / 'analytics-toolkit/scripts'))
from kit import trident, trident_check, job, questions, source
from kit.flow import FlowError, load_flow


class OpeningIntent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.flow = SKILLS / 'analytics-demo/flow.json'
        self.samples = SKILLS / 'analytics-demo/assets'

    def test_improve_intent_checks_auth_before_first_card_and_resumes(self):
        import toolkit
        args = toolkit.parser().parse_args(['job', 'start', '--flow', str(self.flow), '--intent', 'improve'])
        result = job.start(self.folder, args.flow, self.samples, args.intent)
        self.assertEqual(result['next']['run'], 'trident status')
        self.assertEqual(result['state']['phase'], 'improve')
        self.assertEqual(len(result['state']['tracker']), 8)
        with patch.object(trident, 'request', return_value='state authenticated'):
            result = trident.execute(self.folder, 'status')
        self.assertEqual(result['next']['run'], 'demo.improve.workspace')
        card = questions.get_question(self.folder, 'demo.improve.workspace')
        self.assertIn('ask_native', card)
        for intent in (None, 'improve'):
            result = job.start(self.folder, self.flow, self.samples, intent)
            self.assertEqual(result['next']['run'], 'demo.improve.workspace')

    def test_improve_intent_signed_out_still_requires_sign_in(self):
        job.start(self.folder, self.flow, self.samples, 'improve')
        with patch.object(trident, 'request', return_value='state unauthenticated'):
            result = trident.execute(self.folder, 'status')
        self.assertEqual(result['next']['run'], 'demo.improve.sign_in')
        with self.assertRaises(FlowError):
            trident.execute(self.folder, 'workspace')

    def test_plain_demo_keeps_picker_and_improve_option(self):
        result = job.start(self.folder, self.flow, self.samples)
        self.assertEqual(result['next']['run'], 'demo.setup.pick_demo')
        result = questions.choose(self.folder, 'demo.setup.pick_demo.improve')
        self.assertEqual(result['next']['run'], 'trident status')
        with patch.object(trident, 'request', return_value='state authenticated'):
            result = trident.execute(self.folder, 'status')
        self.assertEqual(result['next']['run'], 'demo.improve.workspace')

    def test_intent_does_not_replace_an_existing_choice(self):
        job.start(self.folder, self.flow, self.samples)
        questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        result = job.start(self.folder, self.flow, self.samples, 'improve')
        self.assertEqual(job.load_job(self.folder)['picks']['demo.setup.pick_demo'], 'yard')
        self.assertEqual(result['next']['run'], 'demo.setup.ready_to_build')

    def test_unknown_intent_creates_no_job(self):
        with self.assertRaisesRegex(FlowError, 'Unknown opening intent'):
            job.start(self.folder, self.flow, self.samples, 'missing')
        self.assertFalse(job.jobs_dir(self.folder).exists())

    def test_flow_rejects_intent_with_missing_option(self):
        from kit.flow import check_flow
        flow = json.loads(self.flow.read_text())
        flow['intents']['improve'] = 'demo.setup.pick_demo.missing'
        self.assertTrue(any('intent improve: no option' in p for p in check_flow(flow)))


class TridentDemo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.samples = SKILLS / 'analytics-demo/assets'
        job.start(self.folder, SKILLS / 'analytics-demo/flow.json', self.samples)
        questions.choose(self.folder, 'demo.setup.pick_demo', typed='Help me improve my existing agent.')

    def test_auth_parses_text_json_and_signed_out(self):
        self.assertEqual(trident.auth_status('state authenticated\nuser U\norg O')['org'], 'O')
        self.assertEqual(trident.auth_status('{"state":"unauthenticated"}')['state'], 'unauthenticated')
        with patch.object(trident, 'request', return_value='state unauthenticated'):
            result = trident.execute(self.folder, 'status')
        self.assertEqual(result['next']['run'], 'demo.improve.sign_in')
        self.assertEqual(result['state']['phase'], 'improve')
        self.assertEqual(len(result['state']['tracker']), 8)
        with self.assertRaises(FlowError):
            trident.execute(self.folder, 'ship')

    def test_signed_in_result_puts_status_in_the_workspace_card(self):
        with patch.object(trident, 'request', return_value='state authenticated'):
            result = trident.execute(self.folder, 'status')
        self.assertEqual(result['show_first'], 'Signed in.')
        card = questions.get_question(self.folder, 'demo.improve.workspace')
        self.assertTrue(card['ask_native']['question'].startswith('Signed in.'))

    def test_workspace_reuses_name_or_id_and_creates_private(self):
        w = {'id': 'workspace_example', 'name': 'fixit-agent-demo', 'display_name': 'Fixit agent (demo)'}
        with patch.object(trident, 'request', return_value={'items': [w]}) as remote:
            self.assertEqual(trident.workspace(w['display_name']), w)
            self.assertEqual(remote.call_count, 1)
        with patch.object(trident, 'request', side_effect=[{'items': []}, w]) as remote:
            self.assertEqual(trident.workspace(w['display_name']), w)
            self.assertEqual(remote.call_args.args[2]['visibility'], 'private')

    def test_fixture_counts_and_no_trident_files_in_survey(self):
        j = job.load_job(self.folder)
        rows = trident.fixture(j, 'context.json')
        self.assertEqual([sum(r['kind'] == k for r in rows) for k in ('metric', 'sql_query')], [7, 28])
        self.assertEqual(len(trident.fixture(j, 'scorers.json')), 2)
        self.assertFalse(any(p.startswith('trident/') for p in source.files(self.samples, 'yard')))
        example = trident_check.proposal(j)['changes'][1]['value'][-1]['question']
        cases = [json.loads(l)['question'] for l in (self.samples / 'yard/evals/demo-check.jsonl').read_text().splitlines()]
        self.assertNotIn(example, cases)

    def test_otlp_has_task_tools_answer_and_recorded_times(self):
        run = trident.fixture(job.load_job(self.folder), 'runs.json')[0]
        ext = trident.external_id('agent_example', run)
        payload = trident.otlp(run, ext)
        spans = payload['resourceSpans'][0]['scopeSpans'][0]['spans']
        self.assertEqual(spans[0]['name'], 'analytics-ask')
        self.assertEqual(spans[-1]['name'], 'answer')
        self.assertEqual(len(ext), 32)
        self.assertTrue(all(s['traceId'] == ext for s in spans))
        self.assertTrue(all(s['parentSpanId'] == spans[0]['spanId'] for s in spans[1:]))
        self.assertLess(int(spans[0]['startTimeUnixNano']), int(spans[0]['endTimeUnixNano']))
        starts = [int(s['startTimeUnixNano']) for s in spans]
        self.assertEqual(starts, sorted(set(starts)))
        self.assertTrue(all(any(a['key'] == 'session.id' and a['value']['stringValue'] == ext
                               for a in s['attributes']) for s in spans))
        self.assertEqual(payload, trident.otlp(run, ext))
        self.assertNotEqual(ext, trident.external_id('agent_other', run))

    def test_trace_completed_runs_skip_without_key_rotation(self):
        j = job.load_job(self.folder)
        runs = trident.fixture(j, 'runs.json')
        j['improve'] = {'agent_id': 'agent_example', 'workspace_id': 'workspace_example',
                        'traces': {trident.external_id('agent_example', r): {'status': 'completed'} for r in runs}}
        with patch.object(trident, 'request') as remote, patch.object(trident, 'agent_key') as key:
            trident.traces(self.folder, j, j['improve'])
        remote.assert_not_called()
        key.assert_not_called()

    def test_resume_messages_does_not_resend_otlp(self):
        j = job.load_job(self.folder)
        run = trident.fixture(j, 'runs.json')[0]
        run['messages'] = [{'message_role': 'user', 'content': run['question']}, {'message_role': 'assistant', 'content': 'answer'}]
        ext = trident.external_id('agent_example', run)
        j['improve'] = {'agent_id': 'agent_example', 'workspace_id': 'workspace_example', 'traces': {
            ext: {'status': 'pending', 'otlp_sent': True, 'session_id': 'session_example', 'messages_sent': 1}}}
        with patch.object(trident, 'fixture', return_value=[run]), patch.object(trident, 'request') as remote:
            trident.traces(self.folder, j, j['improve'])
        self.assertEqual(remote.call_count, 1)
        self.assertEqual(remote.call_args.args[2]['sequence_number'], 2)

    def test_preview_is_labelled_and_issues_are_read_only(self):
        j = job.load_job(self.folder)
        j.update(improve_signed_in=True, improve_insights=True, improve={'workspace_id': 'workspace_example', 'agent_id': 'agent_example', 'scorers': {'test': 'fail'}})
        job.save_job(self.folder, j)
        with patch.object(trident, 'request', return_value={'items': []}) as remote:
            got = trident.execute(self.folder, 'issues')['improve']['issue']
        self.assertTrue(got['preview'])
        self.assertEqual(got['label'], 'What the improvement loop will file')
        self.assertEqual(remote.call_args.args[0], 'get')
        self.assertFalse(trident.issue_view([{'id': 'issue_example'}], {})['preview'])

    def test_missing_or_unexpected_scores_never_finish(self):
        j = job.load_job(self.folder)
        j.update(improve_issues=True, improve_check_added=True, improve={'evals': str(self.folder)})
        for result in ({}, {'all': {'n': 1, 'pass_rate': 1}, 'rows': 1},
                       {'all': {'n': 1, 'pass_rate': 0}, 'rows': 1, 'isolation_unverified': 1}):
            with patch.object(trident_check, 'measured', return_value=result), self.assertRaises(FlowError):
                trident_check.check(self.folder, j, 'before')
        self.assertFalse(j.get('improve_before'))

    def test_remote_completed_run_is_skipped_in_a_new_job(self):
        j = job.load_job(self.folder)
        run = trident.fixture(j, 'runs.json')[0]
        ext = trident.external_id('agent_example', run)
        j['improve'] = {'agent_id': 'agent_example', 'workspace_id': 'workspace_example'}
        messages = [{'sequence_number': n} for n in range(1, len(run['messages']) + 1)]
        with patch.object(trident, 'fixture', return_value=[run]), patch.object(trident, 'request', side_effect=[
                {'items': [{'id': 'session_example', 'source_id': 'trace/' + ext}]}, {'items': messages}]) as remote, \
                patch.object(trident, 'agent_key') as key:
            trident.traces(self.folder, j, j['improve'])
        self.assertTrue(all(c.args[0] == 'get' for c in remote.call_args_list))
        key.assert_not_called()
        self.assertEqual(j['improve']['traces'][ext]['status'], 'completed')

    def test_resume_after_otlp_reconciles_registry_head_and_messages(self):
        j = job.load_job(self.folder)
        run = trident.fixture(j, 'runs.json')[0]
        ext = trident.external_id('agent_example', run)
        j['improve'] = {'agent_id': 'agent_example', 'workspace_id': 'workspace_example',
                        'traces': {ext: {'status': 'pending', 'otlp_sent': True}}}
        messages = [{'sequence_number': n} for n in range(1, len(run['messages']) + 1)]
        with patch.object(trident, 'fixture', return_value=[run]), patch.object(trident, 'request', side_effect=[
                {'items': [{'id': 'session_example', 'source_id': 'trace/' + ext}]}, {'items': messages}]) as remote:
            trident.traces(self.folder, j, j['improve'])
        self.assertTrue(all(c.args[0] == 'get' for c in remote.call_args_list))
        self.assertEqual(j['improve']['traces'][ext]['status'], 'completed')

    def test_improve_cards_carry_native_question_and_delivery(self):
        j = job.load_job(self.folder)
        j.update(improve_status=True, improve_signed_in=True)
        job.save_job(self.folder, j)
        result = questions.get_question(self.folder, 'demo.improve.workspace')
        self.assertIn('ask_native', result)
        self.assertIn('pass ask_native', result['relay'])
        result = job.reply(self.folder, j, {}, {'kind': 'command', 'run': 'trident workspace'})
        self.assertIn('without narration', result['relay'])

    def test_apply_reuses_version_builder_and_editor_with_conditional_append(self):
        from kit import metrics
        j = job.load_job(self.folder)
        j.update(improve_issues=True, improve_before=True, run_dir=str(self.folder),
                 improve={'evals': str(self.folder), 'artifacts': {'metric:Gross Margin': 'metric_example'}})
        j['picks']['demo.improve.fix'] = 'apply'
        head = {'etag': 'head-tag', 'version_ordinal': 1, 'version_id': 'one', 'metadata': {}}
        changed = {'version_id': 'two', 'current_releases': {'latest': {'version_id': 'ver_two'}}}
        with patch.object(trident_check, 'request', side_effect=[head, {}, changed]) as remote, \
                patch.object(trident_check, 'skill_command', return_value={'status': 'ok', 'metadata': {'definition': {}}}) as version, \
                patch.object(metrics, '_edit_fix', return_value=(0, {'status': 'ok'})) as edit, \
                patch.object(job, 'load_job', return_value=j):
            trident_check.apply_fix(self.folder, j)
        self.assertEqual(version.call_args.args[:3], ('accuracy-check', 'accuracy', 'version'))
        self.assertEqual(remote.call_args_list[1].kwargs['if_match'], 'head-tag')
        self.assertEqual(remote.call_args_list[1].args[1], 'registry:/artifacts/metric/metric_example/versions')
        edit.assert_called_once()
        j['picks'].pop('demo.improve.fix')
        with patch.object(trident_check, 'request') as remote, self.assertRaises(FlowError):
            trident_check.apply_fix(self.folder, j)
        remote.assert_not_called()

    def test_applied_verifies_top_level_description_and_nested_definition(self):
        from kit import metrics
        j = job.load_job(self.folder)
        fix = trident_check.proposal(j)
        j.update(improve_issues=True, improve_before=True, run_dir=str(self.folder),
                 improve={'evals': str(self.folder), 'artifacts': {'metric:Gross Margin': 'metric_example'}})
        j['picks']['demo.improve.fix'] = 'apply'
        head = {'description': fix['rule_proposed'], 'metadata': {'definition': {'examples': fix['changes'][1]['value']}},
                'version_id': 'two', 'version_ordinal': 2, 'current_releases': {'latest': {'version_id': 'ver_two'}}}
        with patch.object(metrics, 'fix_in_place', return_value=True), patch.object(trident_check, 'request', return_value=head):
            with patch.object(trident_check, 'apply_fix', return_value={'show_first': 'Standalone edit chip'}):
                result = trident_check.check(self.folder, j, 'apply')
        self.assertNotIn('show_first', result)
        self.assertTrue(j['improve_applied'])
        head['metadata']['definition']['examples'] = []
        with patch.object(metrics, 'fix_in_place', return_value=True), patch.object(trident_check, 'request', return_value=head), \
                self.assertRaisesRegex(FlowError, 'does not contain'):
            trident_check.check(self.folder, j, 'applied')

    def test_baseline_tool_failure_is_not_a_metric_failure(self):
        j = job.load_job(self.folder)
        j.update(improve_issues=True, improve_check_added=True, improve={'evals': str(self.folder)})
        measured = {'all': {'n': 1, 'pass_rate': 0}, 'rows': 1, 'classes': {'no_sql': 1}}
        with patch.object(trident_check, 'measured', return_value=measured), self.assertRaisesRegex(FlowError, 'wrong measure'):
            trident_check.check(self.folder, j, 'before')
        measured['classes'] = {'wrong_result': 1}
        with patch.object(trident_check, 'measured', return_value=measured):
            result = trident_check.check(self.folder, j, 'before')
        self.assertTrue(j['improve_before'])

    def test_remote_evidence_does_not_bury_the_tracker_and_relay(self):
        j = job.load_job(self.folder)
        j['improve'] = {'scorers': {'example': {'verdicts': 'detail' * 10000}},
                        'issue': {'label': 'Preview', 'preview': True, 'insights': 'detail' * 10000}}
        result = job.reply(self.folder, j, {'status': 'ok'})
        self.assertLess(len(json.dumps(result)), 8000)
        self.assertEqual(len(result['state']['tracker']), 8)
        self.assertIn('relay', result)

    def test_fix_precedes_baseline_and_apply_resumes_through_done(self):
        j = job.load_job(self.folder)
        j['run_dir'] = str(self.folder / 'run')
        j['improve'] = {'evals': str(self.folder / 'evals'), 'check': {
            'confirmed': True, 'context_saved_to': None, 'context_source': 'local snapshot',
            'context_files': [str(self.folder / 'run/context/metrics.json')],
            'execution': {'via': 'local'}}}
        for flag in ('status', 'signed_in', 'workspace', 'ship', 'traces', 'insights', 'issues', 'check_added'):
            j['improve_' + flag] = True
        job.save_job(self.folder, j)
        self.assertEqual(job.reply(self.folder, j, {})['next']['run'], 'demo.improve.fix')
        card = questions.get_question(self.folder, 'demo.improve.fix')
        self.assertIn('ask_native', card)
        picked = questions.choose(self.folder, 'demo.improve.fix.apply')
        j = job.load_job(self.folder)
        resumed = job.reply(self.folder, j, {})
        self.assertEqual(picked['next'], resumed['next'])
        self.assertEqual(picked['next']['run'], 'accuracy-check')
        self.assertEqual(json.loads(Path(picked['next']['check_file']).read_text()), picked['next']['check'])
        self.assertEqual(picked['next']['check']['context_files'], j['improve']['check']['context_files'])
        self.assertEqual(picked['show_first'], picked['next']['check']['progress_shown'])
        self.assertIn('starting context', picked['show_first'])
        commands = picked['next']['check']['commands']
        self.assertEqual(len(commands['todo']), 2)
        self.assertIn('--variant baseline', commands['todo'][0])
        self.assertIn('--variant raw', commands['todo'][1])
        self.assertTrue(commands['return'].endswith('trident check before'))
        self.assertIn('--folder', commands['return'])
        self.assertIn('check_file', picked['next']['say'])
        self.assertIn('without narration', picked['relay'])
        j['improve_before'] = True
        self.assertEqual(job.reply(self.folder, j, {})['next']['run'], 'trident check apply')
        j.update(improve_apply_picked=False, improve_applied=True)
        after_result = job.reply(self.folder, j, {})
        self.assertIn('change applied', after_result['show_first'])
        after = after_result['next']
        self.assertEqual(after['kind'], 'skill')
        self.assertEqual(len(after['check']['commands']['todo']), 1)
        self.assertIn('--variant v1', after['check']['commands']['todo'][0])
        self.assertTrue(after['check']['commands']['return'].endswith('trident check after'))
        j['improve_after'] = True
        self.assertEqual(job.reply(self.folder, j, {})['next']['run'], 'trident check save')
        j['improve_scenario'] = True
        job.save_job(self.folder, j)
        done = job.reply(self.folder, j, {})
        self.assertEqual(done['next']['run'], 'demo.improve.done')
        self.assertIn('question tool', done['relay'])
        card = questions.get_question(self.folder, 'demo.improve.done')
        self.assertIn('ask_native', card)
        self.assertIn('no message before or after the tool', card['relay'])
        self.assertIn('end silently', card['relay'])

    def test_local_snapshot_handoff_names_readable_definitions(self):
        j = job.load_job(self.folder)
        run = self.folder / 'run'
        ev = self.folder / '.atlan-analytics/evals/test'
        j.update(improve_issues=True, improve={'artifacts': {}, 'workspace_id': 'workspace_example'})
        with patch.object(trident_check, 'project', return_value={'run_dir': str(run)}), \
                patch.object(source, 'open_demo', return_value={'working_folder': str(self.folder)}), \
                patch.object(source, 'requests', return_value={'database': 'example', 'schema': 'site'}), \
                patch.object(trident_check, 'skill_command', return_value={
                    'status': 'ok', 'questions': 1, 'run': str(run), 'evals': str(ev),
                    'execution': {'via': 'local', 'tables': ['site.projects']}}):
            result = trident_check.check(self.folder, j, 'add')
        handoff = result['check']
        self.assertIsNone(handoff['context_saved_to'])
        self.assertTrue(handoff['confirmed'])
        self.assertEqual(handoff['execution']['via'], 'local')
        self.assertEqual([len(json.loads(Path(p).read_text())) for p in handoff['context_files']], [7, 28])
        self.assertTrue(all(Path(p).is_absolute() for p in handoff['context_files']))
        self.assertTrue((ev / 'work/confirmed.json').is_file())

    def test_skip_does_not_run_baseline_or_apply(self):
        j = job.load_job(self.folder)
        for flag in ('status', 'signed_in', 'workspace', 'ship', 'traces', 'insights', 'issues', 'check_added'):
            j['improve_' + flag] = True
        job.save_job(self.folder, j)
        questions.get_question(self.folder, 'demo.improve.fix')
        self.assertEqual(questions.choose(self.folder, 'demo.improve.fix.skip')['next']['kind'], 'stop')
        self.assertEqual(job.reply(self.folder, job.load_job(self.folder), {})['next']['kind'], 'stop')

    def test_key_is_private_and_rotated_once(self):
        with patch.object(Path, 'home', return_value=self.folder), patch.object(trident, 'request', return_value={
                'api_key': 'opaque-test-key'}) as remote:
            self.assertEqual(trident.agent_key('agent_example'), 'opaque-test-key')
            self.assertEqual(trident.agent_key('agent_example'), 'opaque-test-key')
        self.assertEqual(remote.call_count, 1)
        path = self.folder / '.config/atlan-plugin/agents/agent_example.json'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_done_cannot_claim_an_unmeasured_fix(self):
        with self.assertRaises(FlowError):
            questions.get_question(self.folder, 'demo.improve.done')
        with self.assertRaises(FlowError):
            questions.choose(self.folder, 'demo.improve.done.done')

    def test_accuracy_result_returns_to_its_calling_journey(self):
        sys.path.insert(0, str(SKILLS / 'accuracy-check/scripts'))
        import accuracy
        for step in ('before', 'after'):
            move = {'kind': 'command', 'run': 'trident check ' + step}
            with patch.object(accuracy, 'job_here', return_value={'check_return': {
                    'evals': str(self.folder), 'move': move}}):
                self.assertEqual(accuracy.after_result(self.folder, True), move)

    def test_side_page_reads_improve_state_without_a_build(self):
        import side_page
        state = {'workspace_name': 'Fixit agent (demo)', 'traces': {}, 'issue': {'preview': True},
                 'diff': 'Gross Margin calls it offcut.', 'before': {'score_line': '0 of 1 right'}}
        (self.folder / 'improve.json').write_text(json.dumps(state))
        self.assertEqual(side_page.snapshot(self.folder)['improve'], state)
        state['after'] = {'score_line': '1 of 1 right'}
        (self.folder / 'improve.json').write_text(json.dumps(state))
        self.assertEqual(side_page.snapshot(self.folder)['improve']['after']['score_line'], '1 of 1 right')

    def test_flow_resumes_commands_without_extra_cards(self):
        j = job.load_job(self.folder)
        j['improve_status'] = True
        for flag, expected in [('signed_in', 'demo.improve.workspace'), ('workspace', 'trident ship --sample yard'),
                               ('ship', 'trident traces --sample yard'), ('traces', 'trident insights'),
                               ('insights', 'trident issues'), ('issues', 'trident check add')]:
            j['improve_' + flag] = True
            job.save_job(self.folder, j)
            self.assertEqual(job.reply(self.folder, j, {})['next']['run'], expected)


if __name__ == '__main__':
    unittest.main()
