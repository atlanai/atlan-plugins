"""One command fetches a Power BI report link, run in the background while the person is here.

A live session (2026-11-22) assembled setup, the run settings, preparation and the fetch by
hand, ran the fetch in a terminal tab and read that tab with ever longer waits: three minutes
idle after the fetch had finished. `ENGINE powerbi-report` does all four in one background
command that wakes the assistant when it exits. With no terminal, the person still signs in in
their own browser (the command marks itself attended), and the engine's lines, the sign-in
address and "Signed in." among them, are relayed as they come.
"""
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
METRICS = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation'
MODULE = METRICS / 'modules/metrics'
POWERBI = MODULE / 'engine/packages/metrics-agent-powerbi/src'
sys.path.insert(0, str(METRICS))
sys.path.insert(0, str(MODULE))
from modules.metrics import driver  # noqa: E402
import terminal_io  # noqa: E402

DEPENDENCIES = all(importlib.util.find_spec(n) for n in ('sqlglot', 'yaml', 'jsonschema'))
WS = '08E85E27-0000-4000-8000-00000000000A'
REPORT = '3013059b-0000-4000-8000-00000000000b'
CANONICAL = f'https://app.powerbi.com/groups/{WS.lower()}/reports/{REPORT}'


class ReportLink(unittest.TestCase):
    def test_a_page_and_query_are_dropped_and_ids_are_lowercase(self):
        link = f'https://app.powerbi.com/groups/{WS}/reports/{REPORT}/a6b3fb4e221e15d23e78?experience=power-bi'
        self.assertEqual(driver.powerbi_report(link), (CANONICAL, f'powerbi:{WS.lower()}:{REPORT}'))
        self.assertEqual(driver.powerbi_report(CANONICAL + '/')[0], CANONICAL)

    def test_other_links_are_refused_by_name(self):
        for link, words in ((f'http://app.powerbi.com/groups/{WS}/reports/{REPORT}', 'Power BI report link'),
                            (f'https://example.com/groups/{WS}/reports/{REPORT}', 'Power BI report link'),
                            (f'https://app.powerbi.com.example.com/groups/{WS}/reports/{REPORT}',
                             'Power BI report link'),
                            ('https://app.powerbi.com/home', 'Power BI report link'),
                            (f'https://app.powerbi.com/groups/{WS}/list', 'workspace, not one report'),
                            (f'https://app.powerbi.com/groups/me/reports/{REPORT}', 'My workspace')):
            with self.subTest(link=link), self.assertRaisesRegex(ValueError, words):
                driver.powerbi_report(link)


class ExtractionScope(unittest.TestCase):
    """Exercise the extractor with a synthetic provider and no network client."""

    def setUp(self):
        with mock.patch.object(sys, 'path', [str(POWERBI), *sys.path]):
            from metrics_agent_powerbi import credentials, pbi_definition_extract
        self.x = pbi_definition_extract
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(self.x, 'load_env_file'))
        self.provider = self.enterContext(mock.patch.object(credentials, 'TokenProvider'))
        self.client = self.enterContext(mock.patch.object(self.x, 'FabricClient')).return_value
        self.client.limiter = None
        self.client._request.return_value = (200, {}, {'type': 'Report', 'displayName': 'Example'})
        self.client.post_lro.return_value = {'definition': {'parts': []}}
        self.client.get_paged.return_value = []
        self.scan = self.enterContext(mock.patch.object(self.x, 'run_scan', return_value=[]))
        self.probe = self.enterContext(mock.patch.object(self.x, 'probe', return_value={}))
        self.chain = self.enterContext(mock.patch.object(self.x, 'follow_chain', return_value=[]))
        self.export = self.enterContext(mock.patch.object(
            self.x, 'export_report', return_value={'outcome': 'fetched', 'parts': 1, 'file': 'report.pbix'}))

    def extract(self, *args):
        argv = ['extract', *args, '--auth', 'token', '--client-id', 'test', '--out', str(self.out)]
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(sys, 'stdout', io.StringIO()), \
                mock.patch.object(sys, 'stderr', io.StringIO()):
            return self.x.main()

    def test_report_and_bound_model_do_not_list_or_scan_any_workspace(self):
        model = '00000000-0000-4000-8000-000000000003'
        with mock.patch.object(self.x, 'model_for_report', return_value=model):
            self.assertEqual(self.extract(CANONICAL, '--with-model'), 0)
        self.client.get_paged.assert_not_called()
        self.assertEqual(self.client._request.call_args_list, [
            mock.call('GET', f'{self.x.FABRIC_API}/workspaces/{WS.lower()}/items/{item}')
            for item in (REPORT, model)])
        self.assertEqual(self.client.post_lro.call_args_list, [
            mock.call(f'/workspaces/{WS.lower()}/reports/{REPORT}/getDefinition'),
            mock.call(f'/workspaces/{WS.lower()}/semanticModels/{model}/getDefinition')])
        self.probe.assert_not_called()
        self.scan.assert_not_called()
        self.chain.assert_not_called()
        self.export.assert_not_called()

    def test_report_refusal_does_not_download_a_file_without_opt_in(self):
        self.client.post_lro.side_effect = self.x.ApiError(403, 'Forbidden', 'not allowed')
        self.assertEqual(self.extract(CANONICAL), 3)
        self.export.assert_not_called()
        self.assertEqual(self.extract(CANONICAL, '--allow-report-export'), 0)
        self.export.assert_called_once()
        self.scan.assert_not_called()

    def test_explicit_diagnostic_does_not_fetch_or_scan(self):
        self.assertEqual(self.extract(CANONICAL, '--probe'), 0)
        self.probe.assert_called_once_with(self.client, [WS.lower()])
        self.client.post_lro.assert_not_called()
        self.scan.assert_not_called()

    def test_only_whole_workspace_opt_in_scans(self):
        self.assertEqual(self.extract('--workspace', WS), 0)
        self.assertTrue(self.client.get_paged.called)
        self.scan.assert_not_called()
        self.assertEqual(self.extract('--workspace', WS, '--admin-scan'), 0)
        self.scan.assert_called_once_with(self.client, str(self.out), [WS])
        self.probe.assert_not_called()

    def test_explicit_upstream_discovery_still_works(self):
        self.assertEqual(self.extract(CANONICAL, '--with-model', '--follow-upstream'), 0)
        self.chain.assert_called_once()
        self.scan.assert_not_called()

    def test_invalid_item_cannot_expand_to_a_workspace(self):
        for args in ((CANONICAL, '--admin-scan'), (CANONICAL.replace(REPORT, 'missing'),),
                     ('--workspace', CANONICAL), (CANONICAL, '--follow-upstream')):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.extract(*args)
        self.provider.assert_not_called()


class Settings(unittest.TestCase):
    def test_the_settings_an_agent_wrote_by_hand(self):
        doc = driver.powerbi_config(CANONICAL, 'snowflake')
        self.assertEqual(doc['inputs'], {'history': [], 'schema': [], 'bi': ['powerbi-fabric'], 'sql_check': None})
        self.assertEqual(doc['settings'], {'powerbi-fabric': {'targets': [CANONICAL], 'with_model': True}})
        self.assertEqual((doc['dialect'], doc['witness_mode'], doc['publish'], doc['observers']),
                         ('snowflake', 'parse', ['files'], []))
        # No sign-in named: the connector picks the browser where one opens, else a code.
        self.assertEqual(driver.powerbi_config(CANONICAL, 'snowflake', 'device')['settings']['powerbi-fabric']['sign_in'],
                         'device')

    def test_only_the_engines_own_line_says_signed_in(self):
        self.assertEqual(driver.sign_in_seen('=== s_fetch_bi ===\nSign in to Power BI...\nSigned in.\n'), 'signed_in')
        self.assertEqual(driver.sign_in_seen('Using your saved Power BI sign-in.\n'), 'saved')
        self.assertEqual(driver.sign_in_seen('Sign in to Power BI in your browser.\n'), 'not_shown')


class OneCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()  # macOS's temporary folder sits behind a link
        self.root = base / 'runtime'
        self.run_dir = base / 'run_1' / 'engine'
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(terminal_io.ATTENDED, None)
        self.calls = []

    def fake_invoke(self, prepare=None, log='Sign in to Power BI.\nSigned in.\n'):
        def invoke(root, command, args):
            self.calls.append((command, args, os.environ.get(terminal_io.ATTENDED)))
            if command == 'prepare':
                return prepare or {'status': 'prepared', 'run': str(self.run_dir)}, 0
            self.run_dir.mkdir(parents=True, exist_ok=True)
            with (self.run_dir / 'engine.log').open('a') as handle:
                handle.write(log)
            return {'status': 'paused', 'gate': {'id': 'a3b'}}, 3
        return invoke

    def fetch(self, invoke, features=(), **kwargs):
        setup = mock.Mock(return_value={'status': 'ready', 'runtime': str(self.root)})
        with mock.patch.object(driver, 'setup', setup), mock.patch.object(driver, 'invoke', invoke):
            result = driver.fetch_powerbi(self.root, self.run_dir, CANONICAL + '/page?x=1', 'Snowflake',
                                          'model-id', features, **kwargs)
        return result, setup

    def test_setup_settings_prepare_and_fetch_in_one_attended_command(self):
        (result, code), setup = self.fetch(self.fake_invoke(), features=['snowflake'])
        self.assertEqual(code, 3)
        setup.assert_called_once_with(self.root, ['powerbi', 'snowflake'])
        self.assertEqual([c[0] for c in self.calls], ['prepare', 'advance'])
        self.assertTrue(all(c[2] == '1' for c in self.calls), 'the engine is told a person is here')
        config = self.run_dir.parent / 'private' / 'engine-config.json'
        self.assertEqual(json.loads(config.read_text()), driver.powerbi_config(CANONICAL, 'snowflake'))
        self.assertIn(str(config), self.calls[0][1])
        self.assertEqual(self.calls[1][1], ['--run', str(self.run_dir), '--model', 'model-id'])
        self.assertEqual(result['sign_in'], 'signed_in')
        self.assertEqual(result['source_id'], f'powerbi:{WS.lower()}:{REPORT}')
        self.assertEqual((result['engine_run'], result['report']), (str(self.run_dir), CANONICAL))

    def test_a_sign_in_from_an_earlier_fetch_is_not_this_ones(self):
        self.run_dir.mkdir(parents=True)
        (self.run_dir / 'engine.log').write_text('Signed in.\n')
        (result, _), _ = self.fetch(self.fake_invoke(log='=== a3_translate ===\n'))
        self.assertEqual(result['sign_in'], 'not_shown')

    def test_a_refused_preparation_stops_before_the_fetch(self):
        refused = {'status': 'NEEDS_CONTEXT', 'requirements': 'synthetic'}
        (result, code), _ = self.fetch(self.fake_invoke(prepare=refused))
        self.assertEqual((result, code), (refused, 2))
        self.assertEqual([c[0] for c in self.calls], ['prepare'])

    def test_running_it_again_resumes_and_other_settings_are_refused(self):
        self.fetch(self.fake_invoke())
        (_, code), _ = self.fetch(self.fake_invoke())
        self.assertEqual(code, 3)
        with self.assertRaisesRegex(ValueError, 'other settings'):
            self.fetch(self.fake_invoke(), sign_in='device')

    def test_a_runtime_with_more_features_is_reused_as_built(self):
        receipt = {'module': 'metrics', 'commit': 'test', 'source_sha256': 'test',
                   'features': ['duckdb', 'powerbi', 'snowflake']}
        driver.write(self.root / 'runtime.json', receipt)
        with (mock.patch.object(driver, 'snapshot', return_value=({'commit': 'test'}, 'test')),
              mock.patch.object(driver.locked_runtime, 'preflight', return_value=None),
              mock.patch.object(driver.locked_runtime, 'check_ready', return_value=None) as check,
              mock.patch.object(driver, 'invoke', self.fake_invoke())):
            _, code = driver.fetch_powerbi(self.root, self.run_dir, CANONICAL, 'snowflake', 'm')
        self.assertEqual(code, 3)
        check.assert_called_once_with(receipt['features'])
        self.assertEqual(json.loads((self.root / 'runtime.json').read_text()), receipt)

    def test_missing_connector_keeps_the_previous_receipt_and_does_not_begin_sign_in(self):
        receipt = {'module': 'metrics', 'commit': 'test', 'source_sha256': 'test',
                   'features': ['duckdb', 'tableau']}
        driver.write(self.root / 'runtime.json', receipt)
        with (mock.patch.object(driver, 'snapshot', return_value=({'commit': 'test'}, 'test')),
              mock.patch.object(driver.locked_runtime, 'preflight', return_value=None),
              mock.patch.object(driver.locked_runtime, 'check_ready', return_value='Set up Power BI.') as check,
              mock.patch.object(driver, 'invoke', self.fake_invoke())):
            result, code = driver.fetch_powerbi(self.root, self.run_dir, CANONICAL, 'snowflake', 'm')
        check.assert_called_once_with(['duckdb', 'powerbi', 'tableau'])
        self.assertEqual((code, result['status'], result['reason']), (2, 'BLOCKED', 'Set up Power BI.'))
        self.assertEqual(json.loads((self.root / 'runtime.json').read_text()), receipt)
        self.assertFalse((self.root / 'source').exists())
        self.assertFalse(self.run_dir.parent.exists())
        self.assertEqual(self.calls, [])

    def test_a_blocked_setup_is_returned_as_it_is(self):
        blocked = {'status': 'BLOCKED', 'reason': 'synthetic'}
        with mock.patch.object(driver, 'setup', return_value=blocked), \
                mock.patch.object(driver, 'invoke', self.fake_invoke()):
            self.assertEqual(driver.fetch_powerbi(self.root, self.run_dir, CANONICAL, 'snowflake', 'm'),
                             (blocked, 2))
        self.assertEqual(self.calls, [])

    def test_workspace_extractor_keeps_link_output_and_auth_mode_as_arguments(self):
        link = f'https://app.powerbi.com/groups/{WS}'
        ready = {'status': 'ready', 'runtime': str(self.root)}
        for mode in ('browser', 'device', 'certificate', 'managed-identity'):
            options = [link, '--with-model', '--out', str(self.run_dir.parent / 'export folder'), '--auth', mode]
            with (self.subTest(mode=mode), mock.patch.object(driver, 'setup', return_value=ready) as setup,
                  mock.patch.object(driver, 'invoke', return_value=(None, 3)) as invoke):
                code = driver.main(['--runtime', str(self.root), 'powerbi-extract', *options])
                self.assertEqual(code, 3)
                setup.assert_called_once_with(self.root, ['powerbi'])
                invoke.assert_called_once_with(self.root, 'powerbi-extract', ['--extract-args', *options])

    def test_the_command_line(self):
        fetch = mock.Mock(return_value=({'status': 'paused'}, 3))
        out = io.StringIO()
        with mock.patch.object(driver, 'fetch_powerbi', fetch), mock.patch.object(sys, 'stdout', out):
            code = driver.main(['--runtime', str(self.root), 'powerbi-report', '--link', CANONICAL,
                                '--run', str(self.run_dir), '--dialect', 'snowflake', '--model', 'm',
                                '--feature', 'snowflake'])
        self.assertEqual(code, 0, 'a pause at the first gate exits 0, so the app does not show it as failed')
        self.assertEqual(json.loads(out.getvalue())['status'], 'paused')
        fetch.assert_called_once_with(self.root, str(self.run_dir), CANONICAL, 'snowflake', 'm',
                                      ['snowflake'], 'auto', None, None)


class AttendedRelay(unittest.TestCase):
    def test_without_a_terminal_an_attended_command_relays_each_line(self):
        relayed = io.StringIO()
        code = "import sys; print('SIGN IN AT https://example.invalid', file=sys.stderr); print('{}')"
        with mock.patch.dict(os.environ, {terminal_io.ATTENDED: '1'}), \
                mock.patch.object(terminal_io, 'at_terminal', return_value=False), \
                mock.patch.object(sys, 'stderr', relayed):
            result = terminal_io.run([sys.executable, '-c', code], env=dict(os.environ), timeout=30)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, '{}'))
        self.assertIn('SIGN IN AT', result.stderr)
        self.assertIn('SIGN IN AT', relayed.getvalue())

    def test_an_unattended_command_still_captures_quietly(self):
        relayed = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k != terminal_io.ATTENDED}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(terminal_io, 'at_terminal', return_value=False), \
                mock.patch.object(sys, 'stderr', relayed):
            result = terminal_io.run([sys.executable, '-c', "import sys; print('x', file=sys.stderr)"], env=env)
        self.assertIn('x', result.stderr)
        self.assertEqual(relayed.getvalue(), '')
        self.assertFalse(terminal_io.relaying())


@unittest.skipUnless(DEPENDENCIES, 'needs the metrics engine dependencies (sqlglot, PyYAML, jsonschema)')
class ConnectorSignIn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(MODULE / 'engine/src'))
        sys.path.insert(0, str(POWERBI))
        from metrics_agent_powerbi import pbi_definition_extract as x
        from metrics_agent_powerbi import plug
        cls.x, cls.plug = x, plug

    def test_automatic_preparation_does_not_probe_with_existing_access(self):
        settings = driver.powerbi_config(CANONICAL, 'snowflake')['settings']['powerbi-fabric']
        plug = self.plug.PowerBIFabric(settings)
        with mock.patch.object(self.x, 'probe') as probe, \
                mock.patch.object(self.x, 'token_client_credentials') as login, \
                mock.patch.object(self.x, 'FabricClient') as client:
            for mode in ('spn', 'cached', 'browser', 'certificate', 'managed-identity'):
                with self.subTest(mode=mode), mock.patch.object(self.plug, 'sign_in', return_value=mode):
                    result = plug.check(settings)
                    self.assertTrue(result.ok)
                    self.assertEqual(result.coverage, 'access not checked')
                    self.assertFalse(plug.check({'targets': ['invalid']}).ok)
            login.assert_not_called()
            probe.assert_not_called()
            client.assert_not_called()

    def test_an_attended_command_signs_the_person_in_without_a_terminal(self):
        with tempfile.TemporaryDirectory() as cache, \
                mock.patch.dict(os.environ, {'PATH': '/usr/bin', 'XDG_CACHE_HOME': cache,
                                             self.plug.ATTENDED_ENV: '1'}, clear=True), \
                mock.patch.object(self.plug, 'at_terminal', return_value=False), \
                mock.patch.object(self.x, 'person_sign_in', return_value='browser'):
            self.assertEqual(self.plug.sign_in({}), 'browser')
            self.assertEqual(self.plug.sign_in({'sign_in': 'device'}), 'device')

    def test_the_connector_and_the_module_read_one_variable(self):
        self.assertEqual(self.plug.ATTENDED_ENV, terminal_io.ATTENDED)


if __name__ == '__main__':
    unittest.main()
