"""Current Atlan Trident wire contract and bounded schema parsing, without network."""
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'plugins/atlanai-analytics/skills/analytics-build/scripts'))
from registry_inspection import parse_response, inspect_contract, ReadCLI

TARGET={'workspace_id':'workspace_example','gateway_origin':'https://registry.example.invalid'}

class Inspector(unittest.TestCase):
    def setUp(self):
        nested={'type':'string'}
        for _ in range(16): nested={'properties':{'field':nested}}
        self.kind={'kind':'metric','status':'active','manifest':{'properties':{'definition':nested}}}
        self.workspace={'id':'workspace_example','workspace_status':'active','permissions':{'can_create_content':True}}
        self.calls=[]
    def api(self,target,method,path,fields=()):
        self.assertEqual(target,TARGET);self.assertEqual(method,'get');self.calls.append(path)
        return parse_response(json.dumps(self.kind if path=='/kinds/metric' else self.workspace))
    def test_current_status_and_deep_schema_use_direct_kind_read(self):
        # This realistic schema nesting failed the old user-input depth limit.
        nested={'type':'string'}
        for _ in range(8): nested={'properties':{'field':nested}}
        self.kind['manifest']['properties']['definition']=nested
        result=inspect_contract(self,TARGET)
        self.assertEqual(result['write_permission'],'observed_allowed')
        self.assertEqual(self.calls,['/kinds/metric','/workspaces/workspace_example'])
    def test_permission_is_not_inferred_from_workspace_existence(self):
        self.kind['manifest']['properties']['definition']={}
        for permissions in ({},{'can_create_content':False},{'can_create_content':'true'}):
            self.workspace['permissions']=permissions
            self.assertEqual(inspect_contract(self,TARGET)['write_permission'],'unverified_or_denied')
    def test_wrong_workspace_and_conflicting_status_are_refused(self):
        self.kind['manifest']['properties']['definition']={}
        self.workspace['id']='workspace_other'
        with self.assertRaisesRegex(ValueError,'workspace_contract'):inspect_contract(self,TARGET)
        self.kind['kind_status']='inactive'
        with self.assertRaisesRegex(ValueError,'metric_unsupported'):inspect_contract(self,TARGET)
    def test_bounded_response_and_ambiguous_json_remain_refused(self):
        for raw in ('{"a":1,"a":2}','{"a":NaN}','['*40+'0'+']'*40,'"'+'x'*2_000_000+'"'):
            with self.assertRaises(ValueError):parse_response(raw)
    def test_read_cli_refuses_other_destinations_before_a_call(self):
        client=ReadCLI();client.run=lambda args:self.fail('unexpected CLI call')
        for method,path in [('post','/kinds/metric'),('get','/workspaces/workspace_other'),('get','https://other.invalid')]:
            with self.assertRaises(ValueError):client.api(TARGET,method,path)

class AiregReads(unittest.TestCase):
    """ReadCLI reads through `aireg --json atlan api`, against the registry aireg names this gateway."""
    def client(self, replies):
        import subprocess
        client = ReadCLI(); client.executable = '/usr/bin/aireg'; calls = []
        def run(argv, stdin, stdout, stderr, timeout, check):
            calls.append(argv[1:])
            self.assertEqual(argv[1], '--json'); self.assertIs(stdin, subprocess.DEVNULL)
            code, body = replies(argv[2:])
            stdout.write(json.dumps(body).encode()); stderr.write(b'private stderr')
            return subprocess.CompletedProcess(argv, code)
        return client, calls, run
    def lists(self, args):
        if args == ['registry', 'list', '-g']:
            return 0, {'ok': True, 'data': {'scope': 'user', 'registries': [
                {'registry': 'other', 'address': 'https://elsewhere.example.invalid', 'config': {}},
                {'registry': 'trident', 'address': 'https://registry.example.invalid/', 'config': {}}]}}
        if args == ['registry', 'list']:
            return 2, {'ok': False, 'error': {'code': 'usage', 'message': 'not in a project'}}
        return None
    def test_reads_the_gateway_registry_through_atlan_api(self):
        from unittest.mock import patch
        def replies(args):
            return self.lists(args) or (0, {'ok': True, 'data': {'status': 200, 'body': {'id': 'workspace_example'}}})
        client, calls, run = self.client(replies)
        with patch('registry_inspection.subprocess.run', side_effect=run):
            body = client.api(TARGET, 'get', '/workspaces/workspace_example', fields=(('include', 'permissions'),))
        self.assertEqual(body, {'id': 'workspace_example'})
        self.assertEqual(calls[-1], ['--json', 'atlan', 'api', 'get',
                                     '/registry/v1/workspaces/workspace_example?include=permissions',
                                     '--registry', 'trident'])
        self.assertFalse(any('atlanai' in ' '.join(c) for c in calls))
    def test_error_codes_map_without_echoing_details(self):
        from unittest.mock import patch
        for code, expected in (('unauthorized', 'registry_auth_required'), ('forbidden', 'registry_permission_denied'),
                               ('unavailable', 'registry_call_failed')):
            def replies(args, code=code):
                return self.lists(args) or (4, {'ok': False, 'error': {'code': code, 'message': 'private'}})
            client, _, run = self.client(replies)
            with self.subTest(code=code), patch('registry_inspection.subprocess.run', side_effect=run):
                with self.assertRaisesRegex(ValueError, '^' + expected + '$'):
                    client.api(TARGET, 'get', '/kinds/metric')
    def test_undeclared_gateway_needs_a_sign_in(self):
        from unittest.mock import patch
        client, calls, run = self.client(lambda args: (0, {'ok': True, 'data': {'registries': []}}))
        with patch('registry_inspection.subprocess.run', side_effect=run):
            with self.assertRaisesRegex(ValueError, 'registry_auth_required'):
                client.api(TARGET, 'get', '/kinds/metric')
        self.assertFalse(any(c[1] == 'atlan' for c in calls))
    def test_missing_aireg_is_not_installed(self):
        client = ReadCLI(); client.executable = None
        with self.assertRaisesRegex(ValueError, 'registry_not_installed'):
            client.api(TARGET, 'get', '/kinds/metric')
