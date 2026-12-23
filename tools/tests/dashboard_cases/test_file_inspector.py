import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

spec=importlib.util.spec_from_file_location('file_inspector',Path(__file__).resolve().parents[3]/'plugins/atlanai-analytics/skills/analytics-build/scripts/dashboard_runtime/scripts/inspect_powerbi.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class FileInventory(unittest.TestCase):
    def test_template_reads_all_pages_and_measures_without_connections(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'example.pbit'
            with zipfile.ZipFile(path,'w') as archive:
                archive.writestr('Report/Layout',json.dumps({'sections':[{'name':'p1','displayName':'Overview'},{'name':'p2','displayName':'Details'}]}).encode('utf-16-le'))
                archive.writestr('DataModelSchema',json.dumps({'model':{'tables':[{'name':'Accounts','measures':[{'name':'Accounts','expression':'COUNTROWS(Accounts)'}]}],'dataSources':[{'connectionString':'excluded-fixture'}]}}))
                archive.writestr('Connections','excluded-fixture')
                archive.writestr('../outside','never extracted')
            result=module.inspect(path)
            self.assertEqual(result['counts']['pages'],2)
            self.assertEqual(result['counts']['measures'],1)
            self.assertNotIn('excluded-fixture',json.dumps(result))
            self.assertFalse(result['scope_complete'])
            self.assertFalse((Path(folder)/'outside').exists())

    def test_binary_pbix_reports_gap_not_invented_measures(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'example.pbix'
            with zipfile.ZipFile(path,'w') as archive:
                archive.writestr('DataModel',b'opaque')
                archive.writestr('Report/Layout','{"sections":[]}')
            with mock.patch.object(module.locked_runtime.shutil, 'which', return_value=None), \
                    mock.patch.object(module.subprocess, 'run', side_effect=AssertionError('unexpected decoder')):
                result=module.inspect(path)
            self.assertEqual(result['binary_status'], 'launcher_missing')
            self.assertFalse(result['model_metadata_available'])
            self.assertEqual(result['counts']['measures'],0)
            self.assertIsNone(result['decoder'])
            self.assertIn('uv on PATH', result['next_step'])

    def test_only_binary_input_uses_the_locked_reader(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'example report.pbix'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('DataModel', b'binary marker')
            with mock.patch.object(module.locked_runtime.shutil, 'which', return_value='/usr/bin/uv'), \
                    mock.patch.object(module.subprocess, 'run', return_value=module.subprocess.CompletedProcess(
                        [], 2, stderr='private index error')) as run:
                result = module.inspect(path)
                command = run.call_args.args[0]
                self.assertIn('--offline', command)
                self.assertEqual(command[command.index('--extra') + 1], 'pbix')
                self.assertIn(str(path.absolute()), command)
                self.assertEqual(result['binary_status'], 'runtime_start_failed')
                self.assertNotIn('private index', json.dumps(result))
                self.assertIsNone(result['decoder'])
                self.assertEqual(result['next_step'], module.locked_runtime.failure())
                with zipfile.ZipFile(path, 'a') as archive:
                    archive.writestr('DataModelSchema', json.dumps({'model': {'tables': []}}))
                self.assertTrue(module.inspect(path)['model_metadata_available'])
                run.assert_called_once()

    def test_uncached_binary_reader_keeps_pages_and_points_to_setup_without_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'example report.pbix'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('DataModel', b'binary marker')
                archive.writestr('Report/Layout', '{"sections":[{"name":"Overview"}]}')
            failed = module.subprocess.CompletedProcess([], 1, stderr='Network connectivity is disabled: private index')
            with mock.patch.object(module.locked_runtime.shutil, 'which', return_value='/usr/bin/uv'), \
                    mock.patch.object(module.subprocess, 'run', return_value=failed) as run:
                result = module.inspect(path)
            run.assert_called_once()
            self.assertIn('--offline', run.call_args.args[0])
            self.assertEqual(result['binary_status'], 'runtime_network')
            self.assertIn('Power BI files (.pbix). Type /analytics-agent:setup,', result['next_step'])
            self.assertNotIn('private index', json.dumps(result))
            self.assertEqual(result['pages'][0]['name'], 'Overview')
            self.assertFalse(result['model_metadata_available'])

    def test_incomplete_bundle_never_launches_a_decoder(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'report.pbix'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('DataModel', b'binary marker')
            with mock.patch.object(module.locked_runtime.shutil, 'which', return_value='/usr/bin/uv'), \
                    mock.patch.object(module.locked_runtime, 'ROOT', Path(folder)), \
                    mock.patch.object(module.subprocess, 'run', side_effect=AssertionError('unexpected process')):
                result = module.inspect(path)
            self.assertEqual(result['binary_status'], 'project_incomplete')
            self.assertIsNone(result['decoder'])
            self.assertIn('Refresh the plugin', result['next_step'])

    def test_corrupt_embedded_and_absent_models_are_not_text_models(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'report.pbix'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('Report/Layout', '{"sections":[{"name":"Overview"}]}')
            live = module.inspect(path)
            self.assertIsNone(live['decoder'])
            self.assertIsNone(live['binary_status'])
            self.assertIn('linked semantic model', live['next_step'])
            with zipfile.ZipFile(path, 'a') as archive:
                archive.writestr('DataModel', b'corrupt')
            with mock.patch.object(module, 'binary_metadata', return_value=(None, 'binary_decode_failed')):
                corrupt = module.inspect(path, locked=True)
            self.assertIsNone(corrupt['decoder'])
            self.assertEqual(corrupt['binary_status'], 'binary_decode_failed')
            self.assertIn('fresh Power BI export', corrupt['next_step'])
            self.assertEqual(corrupt['pages'], live['pages'])

    def test_decoder_timeout_is_distinct_from_missing_uv(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'report.pbix'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('DataModel', b'binary marker')
            with mock.patch.object(module, 'locked_inventory', side_effect=module.subprocess.TimeoutExpired([], 110)):
                self.assertEqual(module.inspect(path)['binary_status'], 'binary_decode_timeout')

    def test_a_wrong_package_hash_keeps_its_own_reason(self):
        runtime = module.locked_runtime
        for error, code in ((ValueError(runtime.FAILURES['runtime_integrity']), 'runtime_integrity'),
                            (OSError('private detail'), 'runtime_start_failed')):
            with self.subTest(code=code), mock.patch.object(runtime, 'command', side_effect=error):
                self.assertEqual(module.locked_inventory(Path('report.pbix')), (None, code))

    def test_pbir_pages_and_filters_are_read_without_external_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'example.pbix'
            with zipfile.ZipFile(path,'w') as archive:
                archive.writestr('DataModelSchema',json.dumps({'model':{'tables':[]}}))
                archive.writestr('Report/definition/report.json','{}')
                archive.writestr('Report/definition/pages/pages.json','{"pageOrder":["overview"]}')
                archive.writestr('Report/definition/pages/overview/page.json','{"name":"overview","displayName":"Overview"}')
                archive.writestr('Report/definition/pages/overview/visuals/metric/visual.json',json.dumps({'visual':{'visualType':'card','query':{'queryState':{'Values':{}}}},'filterConfig':{'filters':[]}}))
            result=module.inspect(path)
            self.assertEqual(result['counts']['pages'],1)
            self.assertEqual(result['pages'][0]['visuals'][0]['type'],'card')
            self.assertEqual(result['pages'][0]['visuals'][0]['filters'],{'filters':[]})

    def test_credential_shaped_expressions_are_withheld(self):
        result=module.sanitize({'power_query':[{'Expression':'Password="synthetic-fixture"'}]})
        self.assertNotIn('synthetic-fixture',json.dumps(result))
        self.assertIn('WITHHELD',json.dumps(result))
