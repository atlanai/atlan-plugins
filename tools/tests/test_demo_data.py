"""The bundled demos: each opens in a working folder, surveys and loads as its manifest says, and
the engine configuration a local setup run writes for itself."""
import contextlib
import importlib.util
import io
import copy
import json
import os
import sys
import re
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest import mock
import zipfile

import test_local_project as fixtures
from project import Project, ProjectError, engine_table
from context_state import resolve_run
import local_data

SKILL = fixtures.ROOT / 'plugins/atlanai-analytics/skills/analytics-demo'
TOOLKIT = fixtures.ROOT / 'plugins/atlanai-analytics/skills/analytics-toolkit'
sys.path.insert(0, str(TOOLKIT / 'scripts'))
import kit.answers  # noqa: E402
import kit.flow  # noqa: E402
import kit.job  # noqa: E402
import kit.metrics  # noqa: E402
import kit.milestone  # noqa: E402
import kit.questions  # noqa: E402
import kit.source  # noqa: E402
SAMPLES = SKILL / 'assets'


class BundledDemos(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()

    def surveyed(self, demo, samples=SAMPLES):
        """Open the demo and survey it into a run placed as the skill places it."""
        placed = kit.source.open_demo(samples, demo, self.folder)
        run_dir = resolve_run(self.folder)
        run = Project(run_dir)
        run.survey(placed['working_folder'])
        return placed, run_dir, run

    def loaded(self, demo):
        placed, run_dir, run = self.surveyed(demo)
        asked = kit.source.requests(SAMPLES, demo, run_dir)
        run.prepare(json.loads(Path(asked['prepare']).read_text()))
        run.bind(asked['database'], schema=asked['schema'])
        return placed, run_dir, run, asked

    def test_own_data_accuracy_never_enters_the_demo(self):
        # PR 270 review: own-data has no toolkit job for the demo's check cards.
        text = (SKILL.parent / 'analytics-build/references/setup/accuracy.md').read_text()
        self.assertIn('`accuracy-check`', text)
        self.assertNotIn('analytics-demo/', text)
        self.assertNotIn('demo.check.', text)
        skill = (SKILL.parent / 'accuracy-check/SKILL.md').read_text()
        self.assertNotIn('analytics-demo/', skill)

    def test_every_demo_has_facts_and_a_manifest(self):
        self.assertEqual(kit.source.demos(SAMPLES), ['yard'])
        for demo in kit.source.demos(SAMPLES):
            facts = kit.source.manifest(SAMPLES, demo)
            self.assertIn(facts['bi'], kit.source.files(SAMPLES, demo), demo)
            self.assertTrue(facts['facts']['dashboard_file'].endswith('-dashboard.html'), demo)
            self.assertEqual(Path(facts['database']).stem, facts['schema'], demo)
            self.assertFalse((SKILL / 'assets' / demo / facts['database']).exists(), demo)

    def test_shipped_files_stay_inside_the_directorys_limits(self):
        # The plugin directory holds a version for review over these: 256 KiB, or a binary file.
        for path in (SKILL / 'assets').rglob('*'):
            if path.is_file():
                data = path.read_bytes()
                self.assertLessEqual(len(data), 256 * 1024, path)
                self.assertNotIn(b'\x00', data, path)

    def split_samples(self):
        """A samples folder with Fixit as shipped and a copy, yard-split, whose projects.csv ships as
        byte pieces with the header in the first only, as a demo too big for one file would."""
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        shutil.copytree(SAMPLES / 'yard', root / 'yard')
        shutil.copytree(SAMPLES / 'yard', root / 'yard-split')
        whole = root / 'yard-split/data/projects.csv'
        data = whole.read_bytes()
        whole.unlink()
        third = len(data) // 3 + 1
        for n in range(3):
            (whole.parent / f'projects.csv.part{n + 1}').write_bytes(data[n * third:(n + 1) * third])
        return root, data

    def test_pieces_are_whole_in_the_working_folder(self):
        samples, data = self.split_samples()
        placed = Path(kit.source.open_demo(samples, 'yard-split', self.folder)['working_folder'])
        projects = (placed / 'data/projects.csv').read_bytes()
        self.assertEqual(projects, data)
        self.assertEqual(sum(line.startswith('project_id,') for line in projects.decode().splitlines()), 1)
        self.assertFalse(list(placed.rglob('*.part*')))
        yard = Path(kit.source.open_demo(SAMPLES, 'yard', self.folder)['working_folder'])
        with zipfile.ZipFile(yard / kit.source.manifest(SAMPLES, 'yard')['bi']) as template:
            self.assertEqual(template.namelist()[0], '[Content_Types].xml')
            self.assertEqual(template.read('Version').decode('utf-16-le'), '1.28')
        self.assertFalse(list(yard.rglob('*.parts')))

    def test_a_missing_part_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            parts = {n: Path(tmp) / f'x.csv.part{n}' for n in (1, 3)}
            for path in parts.values():
                path.write_text('a\n')
            with self.assertRaisesRegex(kit.source.DemoError, 'a part is missing'):
                kit.source.content('data/x.csv', parts)

    def test_each_demo_loads_and_configures_its_engine(self):
        for demo in kit.source.demos(SAMPLES):
            with self.subTest(demo=demo):
                placed, run_dir, run = self.surveyed(demo)
                source = Path(placed['working_folder'])
                self.assertEqual(source, self.folder / '.atlan-analytics' / 'demo' / demo)
                self.assertFalse(run_dir.is_relative_to(source))
                sources = run.current()['sources']
                dashboards = [s for s in sources if s['kind'] in ('powerbi', 'tableau')]
                self.assertEqual([s['path'] for s in dashboards], [kit.source.manifest(SAMPLES, demo)['bi']])
                asked = kit.source.requests(SAMPLES, demo, run_dir)
                self.assertEqual((run_dir / 'demo-prepare.json').stat().st_mode & 0o777, 0o600)
                result = run.prepare(json.loads(Path(asked['prepare']).read_text()))
                self.assertEqual(len(result['tables']), asked['tables'])
                self.assertTrue(all(t['rows'] > 0 for t in result['tables']))
                run.bind(asked['database'], schema=asked['schema'])
                if dashboards[0]['kind'] == 'powerbi':
                    scope = run.scope(json.loads(Path(asked['scope']).read_text()))
                    self.assertEqual(len(scope['selection']['measure_refs']), 4)
                else:
                    self.assertIsNone(asked['scope'])
                with self.assertRaisesRegex(ProjectError, 'PROJECT history'):
                    run.engine_config({'sources': 'all', 'bi': asked['bi']})
                run.history()
                configured = run.engine_config({'sources': 'all', 'bi': asked['bi']})
                self.assertEqual(configured['engine_run'], str(run_dir / 'engine'))
                self.assertNotIn('engine_run', run.current())
                config = json.loads(Path(configured['config']).read_text())
                files = config['settings']['local-files']
                self.assertEqual(files['history'], str(run_dir / 'context/querylog.clean.jsonl'))
                self.assertEqual((files['bi'], files['database']), (str(source / asked['bi']), asked['database']))
                self.assertEqual(files['bi_vendor'], dashboards[0]['kind'])
                self.assertEqual((config['dialect'], config['inputs']['schema']), ('sqlite', []))
                self.assertNotIn('tables', config)
                only = json.loads(Path(run.engine_config({'sources': 'dashboard'})['config']).read_text())
                self.assertEqual(only['inputs']['history'], [])
                self.assertNotIn('history', only['settings']['local-files'])
                kit.source.open_demo(SAMPLES, demo, self.folder)

    def test_a_loaded_database_is_bound_not_prepared_again(self):
        placed, run_dir, run, asked = self.loaded('yard')
        again = kit.source.requests(SAMPLES, 'yard', run_dir)
        self.assertIsNone(again['prepare'])
        self.assertEqual(again['database'], asked['database'])

    def test_only_the_demos_own_csvs_become_tables(self):
        placed, run_dir, run = self.surveyed('yard')
        (Path(placed['working_folder']) / 'data/mine.csv').write_text('a,b\n1,2\n')
        run.survey(placed['working_folder'])
        asked = kit.source.requests(SAMPLES, 'yard', run_dir)
        tables = [t['table'] for t in json.loads(Path(asked['prepare']).read_text())['tables']]
        self.assertEqual(len(tables), 5)
        self.assertNotIn('site.mine', tables)

    def test_reopening_removes_what_the_skill_dropped_and_keeps_the_persons_files(self):
        first = kit.source.open_demo(SAMPLES, 'yard', self.folder)
        source = Path(first['working_folder'])
        ledger = source.parent / '.yard-files.json'
        (source / 'powerbi/model.bim').write_text('{}')
        ledger.write_text(json.dumps(json.loads(ledger.read_text()) + ['powerbi/model.bim', '../../escape.txt']))
        (self.folder / 'escape.txt').write_text('outside')
        notes = source / 'notes.txt'
        notes.write_text('mine')
        database = source / kit.source.manifest(SAMPLES, 'yard')['database']
        database.write_bytes(b'prepared')
        again = kit.source.open_demo(SAMPLES, 'yard', self.folder)
        self.assertEqual((again['status'], again['database_exists']), ('refreshed', True))
        self.assertFalse((source / 'powerbi/model.bim').exists())
        self.assertTrue((self.folder / 'escape.txt').exists())
        self.assertEqual(notes.read_text(), 'mine')
        (source / 'history/querylog.jsonl').write_text('{}\n')
        self.assertTrue(kit.source.open_demo(SAMPLES, 'yard', self.folder)['database_exists'])
        (source / 'data/crew.csv').write_text('stale\n')
        refreshed = kit.source.open_demo(SAMPLES, 'yard', self.folder)
        self.assertEqual((refreshed['status'], refreshed['database_exists']), ('refreshed', False))
        self.assertEqual((source / 'data/crew.csv').read_bytes(), (SKILL / 'assets/yard/data/crew.csv').read_bytes())
        self.assertEqual(kit.source.open_demo(SAMPLES, 'yard', self.folder)['status'], 'current')

    def test_engine_config_refuses_what_it_cannot_configure(self):
        placed, run_dir, run = self.surveyed('yard')
        with self.assertRaisesRegex(ProjectError, 'Bind the local database'):
            run.engine_config({'sources': 'dashboard'})
        placed, run_dir, run, asked = self.loaded('yard')
        with self.assertRaisesRegex(ProjectError, 'Choose sources'):
            run.engine_config({'sources': 'everything'})
        with self.assertRaisesRegex(ProjectError, 'Name one surveyed dashboard.*hard-hat'):
            run.engine_config({'sources': 'dashboard', 'bi': '/elsewhere/report.pbit'})
        folder = Path(placed['working_folder'])
        shutil.copy(folder / asked['bi'], folder / 'powerbi/copy.pbit')
        run.survey(placed['working_folder'])
        with self.assertRaisesRegex(ProjectError, 'Name one surveyed dashboard'):
            run.engine_config({'sources': 'dashboard'})

    def test_a_model_sidecar_is_not_a_second_dashboard(self):
        placed, run_dir, run, asked = self.loaded('yard')
        folder = Path(placed['working_folder'])
        with zipfile.ZipFile(folder / asked['bi']) as template:
            model = template.read('DataModelSchema').decode('utf-16-le').lstrip('\ufeff')
        (folder / 'powerbi/model.bim').write_text(model)
        statuses = {s['path']: s['status'] for s in run.survey(placed['working_folder'])['sources']}
        self.assertEqual(statuses['powerbi/model.bim'], 'model_sidecar')
        config = json.loads(Path(run.engine_config({'sources': 'dashboard'})['config']).read_text())
        self.assertEqual(config['settings']['local-files']['bi'], str(folder / asked['bi']))

    def test_history_tables_are_named_as_the_engine_reads_them(self):
        placed, run_dir, run, asked = self.loaded('yard')
        source_id = json.loads(Path(asked['scope']).read_text())['source_id']
        run.scope({'source_id': source_id, 'pages': ['page1'], 'history_tables': ['site.projects', 'site.crew']})
        run.history()
        config = json.loads(Path(run.engine_config({'sources': 'all'})['config']).read_text())
        self.assertEqual(config['tables'], ['site.site.crew', 'site.site.projects'])
        run.scope({'source_id': source_id, 'pages': ['all']})
        run.history()
        self.assertFalse((run.context / 'history-tables.txt').exists())
        self.assertNotIn('tables', json.loads(Path(run.engine_config({'sources': 'all'})['config']).read_text()))

    def test_history_without_a_dashboard_is_bounded_by_the_bound_tables(self):
        estate = self.folder / 'estate'
        shutil.copytree(SKILL / 'assets/yard/data', estate / 'data')
        shutil.copytree(SKILL / 'assets/yard/history', estate / 'history')
        run = Project(resolve_run(self.folder))
        sources = run.survey(str(estate))['sources']
        result = run.prepare({'database': 'data/site.sqlite', 'tables': [
            {'source_id': s['source_id'], 'table': 'site.' + Path(s['path']).stem}
            for s in sources if s['path'].endswith('.csv')]})
        run.bind(result['database'], schema='site')
        run.history()
        config = json.loads(Path(run.engine_config({'sources': 'all'})['config']).read_text())
        self.assertEqual(config['inputs']['bi'], [])
        self.assertIn('site.site.projects', config['tables'])
        self.assertTrue(all(t.count('.') == 2 for t in config['tables']))
        with self.assertRaisesRegex(ProjectError, 'No surveyed dashboard'):
            run.engine_config({'sources': 'dashboard'})

    def test_the_engines_sqlite_names_run_on_the_bound_database(self):
        placed, run_dir, run, asked = self.loaded('yard')
        def value(sql):
            return run.execute({'sql': sql})['rows'][0][0]
        self.assertEqual(value('SELECT COUNT(*) FROM SITE.SITE.PROJECTS'), value('SELECT COUNT(*) FROM site.projects'))
        self.assertEqual(value('SELECT COUNT(*) FROM "site"."site"."crew"'), value('SELECT COUNT(*) FROM site.crew'))
        self.assertEqual(value("SELECT 'site.site.projects' FROM site.site.projects LIMIT 1"), 'site.site.projects')
        self.assertEqual(local_data.engine_names('SELECT * FROM x.site.site.projects', 'site'),
                         'SELECT * FROM x.site.site.projects')
        run.bind(asked['database'], tables=['site.projects'], schema='site')
        with self.assertRaisesRegex(ValueError, 'outside the selected scope'):
            run.execute({'sql': 'SELECT COUNT(*) FROM site.site.crew'})

    def test_engine_tables_follow_the_database_kind(self):
        self.assertEqual(engine_table({'kind': 'sqlite', 'path': '/x/site.sqlite'}, 'site.crew'), 'site.site.crew')
        self.assertEqual(engine_table({'kind': 'duckdb', 'path': '/x/warehouse.duckdb'}, 'main.crew'), 'warehouse.main.crew')
        self.assertEqual(engine_table({'kind': 'duckdb', 'path': '/x/w.duckdb'}, 'db.main.crew'), 'db.main.crew')

    def test_a_prepared_engine_keeps_its_configuration(self):
        placed, run_dir, run, asked = self.loaded('yard')
        first = run.engine_config({'sources': 'dashboard'})
        Path(first['engine_run']).mkdir()
        self.assertEqual(run.engine_config({'sources': 'dashboard'})['engine_run'], first['engine_run'])
        run.history()
        changed = run.engine_config({'sources': 'all'})
        self.assertEqual(changed['engine_run'], str(run_dir / 'engine-2'))
        self.assertEqual(json.loads(Path(first['config']).read_text())['inputs']['history'], [])

    def test_requests_need_a_survey_of_the_working_folder(self):
        with self.assertRaisesRegex(kit.source.DemoError, 'Survey the demo'):
            kit.source.requests(SAMPLES, 'yard', self.folder / 'run')
        samples, _ = self.split_samples()
        placed, run_dir, run = self.surveyed('yard-split', samples)
        with self.assertRaisesRegex(kit.source.DemoError, 'not the yard working folder'):
            kit.source.requests(samples, 'yard', run_dir)

    def test_unknown_demo_and_missing_folder_are_refused(self):
        with self.assertRaisesRegex(kit.source.DemoError, 'Choose one of: yard[.]'):
            kit.source.open_demo(SAMPLES, '../yard', self.folder)
        with self.assertRaisesRegex(kit.source.DemoError, 'not a folder'):
            kit.source.open_demo(SAMPLES, 'yard', self.folder / 'missing')


if __name__ == '__main__':
    unittest.main()


def exported(run_dir):
    """A run whose engine exported its five files, as metrics-generation's exporter writes them."""
    (run_dir / 'context').mkdir(parents=True, exist_ok=True)
    for name in kit.metrics.EXPORTED:
        f = run_dir / 'engine-export' / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps([{'name': name}]))


class DemoFlow(unittest.TestCase):
    """The demo's flow.json, as the toolkit reads it: every name it uses is one the toolkit knows,
    and a pick the question does not offer is refused."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()

    def test_the_demo_flow_is_valid(self):
        self.assertEqual(kit.flow.check_flow(json.loads((SKILL / 'flow.json').read_text())), [])

    def test_an_unknown_condition_or_effect_is_named(self):
        flow = json.loads((SKILL / 'flow.json').read_text())
        flow['stages']['stages'][0]['done_when'] = ['finished:sources']
        flow['questions']['demo.save.where_to_keep']['options'][0]['effect'] = 'storage.upload'
        problems = ' '.join(kit.flow.check_flow(flow))
        self.assertIn("unknown condition 'finished:sources'", problems)
        self.assertIn("unknown effect 'storage.upload'", problems)

    def test_a_pick_on_a_card_that_offers_no_options_is_refused(self):
        # Validation of PR 270 at 89466741 (2026-12-04): `question choose demo.wrap.close.x` was recorded.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.wrap.close'
        kit.job.save_job(self.folder, job)
        for pick in ('x', '1'):
            with self.assertRaisesRegex(kit.flow.FlowError, 'offers no options'):
                kit.questions.choose(self.folder, f'demo.wrap.close.{pick}')
        self.assertNotIn('demo.wrap.close', kit.job.load_job(self.folder)['picks'])

    def test_a_pick_the_question_does_not_offer_is_refused(self):
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        with self.assertRaisesRegex(kit.flow.FlowError, "has no option 'nope'"):
            kit.questions.choose(self.folder, 'demo.setup.pick_demo.nope')
        picked = kit.questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        self.assertEqual(picked['state']['next_question'], 'demo.setup.ready_to_build')

    def test_job_status_reads_as_job_state(self):
        # Codex final round 3, PR 270 at b2624d3c (2026-12-03): the model ran `toolkit.py job status`, which argparse
        # refused as an invalid verb.
        import subprocess
        tool = TOOLKIT / 'scripts' / 'toolkit.py'
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        got = [json.loads(subprocess.run([sys.executable, str(tool), '--folder', str(self.folder), 'job', verb],
                                         capture_output=True, text=True).stdout) for verb in ('state', 'status')]
        self.assertEqual(got[0]['state']['next_question'], 'demo.setup.pick_demo')
        self.assertEqual(got[1]['state'], got[0]['state'])

    def test_without_a_job_every_command_says_how_to_start_one(self):
        with self.assertRaisesRegex(kit.flow.FlowError, 'job start --flow'):
            kit.job.state(self.folder)

    def test_a_command_before_its_pick_is_refused_naming_the_pick(self):
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        with self.assertRaisesRegex(kit.flow.FlowError, 'source add needs picked:demo.setup.ready_to_build.start'):
            kit.source.add_sample(self.folder, 'yard')
        with self.assertRaisesRegex(kit.flow.FlowError, 'Not now: the job is at setup'):
            kit.questions.get_question(self.folder, 'demo.save.where_to_keep')

    def test_a_card_has_one_shape_and_every_result_says_what_comes_next(self):
        started = kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        self.assertEqual(started['next'], {'kind': 'question', 'run': 'demo.setup.pick_demo'})
        card = kit.questions.get_question(self.folder, 'demo.setup.pick_demo')
        self.assertEqual(card['next']['kind'], 'wait')
        options = card['ask_native']['options']
        self.assertEqual([o['label'] for o in options], [line.split(':')[0] for line in card['print'].split('\n')[-len(options):]])
        picked = kit.questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        self.assertEqual(picked['next'], {'kind': 'question', 'run': 'demo.setup.ready_to_build'})
        started = kit.questions.choose(self.folder, 'demo.setup.ready_to_build.start')
        self.assertEqual(started['next'], {'kind': 'command', 'run': 'source add --sample yard'})
        self.assertIn('tasks', started['state'], 'the task list is asked for once "Start building" is picked')

    def test_sample_records_versioned_runtime_without_persisting_a_python_path(self):
        kit.job.start(self.folder, SKILL / 'flow.json', SAMPLES)
        kit.questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        kit.questions.choose(self.folder, 'demo.setup.ready_to_build.start')
        runtime = str(self.folder / '.atlan-analytics/runtime-aaaaaaaaaaaa')
        ready = {'status': 'ready', 'runtime': runtime}
        with mock.patch.object(kit.job, 'run', return_value=ready) as setup, \
                mock.patch.object(kit.source, 'project', return_value={'run_dir': str(self.folder)}) as project, \
                mock.patch.object(kit.source, 'requests', return_value={'prepare': 'request', 'database': 'db', 'schema': 's'}), \
                mock.patch.object(kit.source, 'chip', return_value={}), mock.patch.object(kit.source, 'reply'):
            kit.source.add_sample(self.folder, 'yard')
        self.assertEqual(setup.call_args.args[0][-3:], ['setup', '--new-run', '--demo'])
        project.assert_any_call(str(self.folder), 'prepare', 'request')
        self.assertNotIn('python', kit.job.load_job(self.folder))
        self.assertEqual(kit.job.load_job(self.folder)['runtime'], runtime)

    def test_a_samples_own_words_come_from_its_demo_json_by_field(self):
        # PR 270 design review #6: the toolkit named the welcome as a text source of its own; the text is the sample's.
        sample = json.loads((SKILL / 'assets/yard/demo.json').read_text())
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        kit.questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        card = kit.questions.get_question(self.folder, 'demo.setup.ready_to_build')
        self.assertTrue(card['print'].startswith('\n'.join(sample['welcome']).strip() + '\n'), card['print'][:80])
        stopped = kit.questions.choose(self.folder, 'demo.setup.ready_to_build.not_now')
        self.assertEqual(stopped['print'], 'See the firm any time: ' + sample['facts']['ready']['tour'])
        self.assertEqual(stopped['next'], {'kind': 'stop'})
        self.assertIn('End your message with print exactly', stopped['relay'])
        with self.assertRaisesRegex(kit.flow.FlowError, 'has no facts.nope'):
            kit.flow.fill('{sample.facts.nope}', {}, sample)
        with self.assertRaisesRegex(kit.flow.FlowError, 'Pick a sample first'):
            kit.flow.fill('{sample.welcome}', {})

    def test_a_cards_sample_facts_are_read_by_field_and_the_toolkit_names_none(self):
        sample = json.loads((SKILL / 'assets/yard/demo.json').read_text())
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        kit.questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.scope.build_from'
        kit.job.save_job(self.folder, job)
        card = kit.questions.get_question(self.folder, 'demo.scope.build_from', free_text='Most past queries are about job margin.')
        self.assertIn(f"one number {sample['facts']['firm']} cares about", card['print'])
        self.assertIn(f"The dashboard's {sample['dashboard_metrics']} metrics. Fastest.", card['print'])
        for module in sorted((TOOLKIT / 'scripts').rglob('*.py')):
            self.assertEqual(re.findall(r'\bfirm\b|dashboard_metrics', module.read_text()), [], module.name)

    def test_a_flag_effect_sets_the_job_flag_and_journey_step_the_flow_names(self):
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job.update(dataset='yard', run_dir=str(self.folder / 'run'), expect='demo.ask.after_answer')
        kit.job.save_job(self.folder, job)
        calls = []
        with mock.patch.object(kit.questions, 'project', side_effect=lambda *a, **k: calls.append(a) or {}):
            kit.questions.choose(self.folder, 'demo.ask.after_answer.dashboard_built')
        self.assertTrue(kit.job.load_job(self.folder)['dashboard_built'])
        self.assertEqual(calls, [(str(self.folder / 'run'), 'journey', 'dashboard', '--answer', 'built')])
        for module in sorted((TOOLKIT / 'scripts').rglob('*.py')):
            self.assertEqual(re.findall(r'dashboard[._]built', module.read_text()), [], module.name)
        flow = json.loads((SKILL / 'flow.json').read_text())
        del flow['questions']['demo.ask.after_answer']['options'][-1]['flag']
        self.assertIn('a job.flag effect names its flag', ' '.join(kit.flow.check_flow(flow)))

    def test_a_typed_reply_is_recorded_where_the_question_takes_one(self):
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        with self.assertRaisesRegex(kit.flow.FlowError, 'takes no typed reply'):
            kit.questions.choose(self.folder, 'demo.setup.pick_demo', typed='the fast one')
        job = kit.job.load_job(self.folder)
        job['picks'].update({'demo.setup.pick_demo': 'yard'})
        job['expect'] = 'demo.ask.ready'
        kit.job.save_job(self.folder, job)
        typed = kit.questions.choose(self.folder, 'demo.ask.ready', typed='Which job lost the most?')
        self.assertEqual(typed['next']['kind'], 'skill')
        self.assertIn("answer record --question - with it on stdin (<<'EOF')", typed['next']['say'])


    def test_the_question_after_an_answer_carries_that_answer_card(self):
        # Scenario runs ab6 and ab7 (2026-12-02): with the answer and the next question in one message, the card was dropped.
        run = self.folder / 'run'
        run.mkdir()
        (run / 'answer.json').write_text(json.dumps({'question': 'Which job lost the most?'}))
        job = {'run_dir': str(run), 'answers': ['Which job lost the most?'], 'answered_last': True}
        drawn = {'text': '**4** · Answer\n  Which job lost the most?\nside view: {}'}
        with mock.patch.object(kit.questions, 'project', return_value=drawn):
            self.assertEqual(kit.questions.last_answer_card(job), '**4** · Answer\n  Which job lost the most?')
            job['answers'].append('A question with no card yet')
            self.assertIsNone(kit.questions.last_answer_card(job), 'a card from an earlier answer is never shown again')

    def test_the_answer_card_rides_only_on_the_card_right_after_an_answer(self):
        # Audit #12 (2026-12-03): after "Skip for now" on the set's card, the card after an answer showed the last answer
        # card again, as if it were new. It rides only when the last recorded step was `answer record`.
        run = self.folder / 'run'
        run.mkdir()
        (run / 'answer.json').write_text(json.dumps({'question': 'Which job lost the most?'}))
        self.set_card()
        kit.questions.choose(self.folder, 'demo.check.run_set.skip')
        job = kit.job.load_job(self.folder)
        job.update(run_dir=str(run))
        kit.job.save_job(self.folder, job)
        drawn = {'text': '**4** · Answer\n  Which job lost the most?\nside view: {}'}
        with mock.patch.object(kit.questions, 'project', return_value=drawn), \
                mock.patch.object(kit.answers, 'project', return_value={}):
            kit.answers.record_answer(self.folder, 'Which job lost the most?')
            card = kit.questions.get_question(self.folder, 'demo.ask.after_answer', free_text='Job 7 lost the most.')
            self.assertTrue(card['print'].startswith('**4** · Answer'), 'right after an answer: its card')
            kit.questions.choose(self.folder, 'demo.ask.after_answer.check')
            kit.questions.get_question(self.folder, 'demo.check.run_set', options=str(self.folder / 'set.json'))
            kit.questions.choose(self.folder, 'demo.check.run_set.skip')
            card = kit.questions.get_question(self.folder, 'demo.ask.after_answer')
        self.assertNotIn('· Answer', card['print'], 'after a skipped set: no answer card again')

    def test_the_approval_question_names_metrics_in_either_host(self):
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        question_id = 'demo.check.studio_approval'
        job = kit.job.load_job(self.folder)
        job['expect'] = question_id
        kit.job.save_job(self.folder, job)
        card = kit.questions.get_question(self.folder, question_id)
        self.assertEqual(card['ask_native']['question'], 'Did you approve the fix in metrics?')
        self.assertIn('Did you approve the fix in metrics?', card['print'])

    def test_the_question_after_an_answer_shows_its_card_in_either_host(self):
        # Scenario run ab10 (2026-12-02): through a question tool the person saw the question without the card.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['picks'].update({'demo.setup.pick_demo': 'yard'})
        job.update(dataset='yard', expect='demo.ask.after_answer')
        kit.job.save_job(self.folder, job)
        with mock.patch.object(kit.questions, 'last_answer_card', return_value='**4** · Answer'):
            card = kit.questions.get_question(self.folder, 'demo.ask.after_answer', free_text='Job 7 lost the most.')
        self.assertTrue(card['ask_native']['question'].startswith('**4** · Answer'))
        self.assertTrue(card['print'].startswith('**4** · Answer'))
        self.assertNotIn('show_first', card)

    def test_a_free_text_with_a_dollar_figure_reaches_the_card_intact_on_stdin(self):
        # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 12: `--free-text "... $550,272.60 ..."` in double quotes,
        # and the card read "are ,272.60". The call form every relay shows (stdin, a quoted heredoc) keeps it; a text the
        # shell already cut is refused with that form as the way forward.
        import subprocess
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['picks'].update({'demo.setup.pick_demo': 'yard'})
        job.update(dataset='yard', expect='demo.ask.after_answer')
        kit.job.save_job(self.folder, job)
        tool = TOOLKIT / 'scripts' / 'toolkit.py'
        sentence = 'Weekend sales are $1,272.60, against $5.00 a ticket.'
        call = (f'"{sys.executable}" "{tool}" --folder "{self.folder}" question get demo.ask.after_answer --free-text - '
                f"<<'EOF'\n{sentence}\nEOF\n")
        for shell in ('bash', 'zsh'):
            if not shutil.which(shell):
                continue
            card = json.loads(subprocess.run([shell, '-c', call], capture_output=True, text=True).stdout)
            self.assertIn(sentence, card['print'], shell)
            self.assertIn(sentence, card['ask_native']['question'], shell)
        cut = json.loads(subprocess.run([sys.executable, str(tool), '--folder', str(self.folder), 'question', 'get',
                                         'demo.ask.after_answer', '--free-text', 'Weekend sales are ,272.60.'],
                                        capture_output=True, text=True).stdout)
        self.assertEqual(cut['status'], 'refused')
        self.assertIn("--free-text - <<'EOF'", cut['reason'])
        needs = kit.questions.get_question(self.folder, 'demo.ask.after_answer')
        self.assertIn("question get demo.ask.after_answer --free-text - <<'EOF'", needs['next']['say'])
        self.assertIn("--typed - <<'EOF'", kit.questions.wait_for('demo.ask.after_answer',
                                                                    kit.job.load_job(self.folder)['_flow']['questions']['demo.ask.after_answer'])['say'])

    def test_a_chip_handed_over_before_a_question_opens_that_question(self):
        # Codex final round, PR 270 at 1d64d777, 2026-12-03: `source add` handed over its chip with the next question,
        # and the model wrote its own sentence and the card, without the chip.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        kit.questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        job = kit.job.load_job(self.folder)
        added = kit.job.reply(self.folder, job, {'status': 'ok', 'show_first': '▤ 10 tables'},
                              {'kind': 'question', 'run': 'demo.setup.ready_to_build'})
        card = kit.questions.get_question(self.folder, 'demo.setup.ready_to_build')
        self.assertTrue(card['print'].startswith('▤ 10 tables\n\n'))
        self.assertTrue(card['ask_native']['question'].startswith('▤ 10 tables\n\n'))
        self.assertNotIn('Open your message with show_first', added['relay'], 'shown twice: before the question and in it')
        again = kit.questions.get_question(self.folder, 'demo.setup.ready_to_build')
        self.assertFalse(again['print'].startswith('▤'), 'a chip opens one question once')

    def test_a_chip_drawn_as_a_widget_never_rides_in_a_question_as_its_code(self):
        # Desktop session, PR 270 at 1c3b8ac1, 2026-12-04: the desktop app draws the chip with show_widget, so `source
        # add` returned it as HTML, and the native question "What should I build your agent from?" began with its CSS.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        kit.questions.choose(self.folder, 'demo.setup.pick_demo.yard')
        job = kit.job.load_job(self.folder)
        widget = ('<style>.a{color-scheme:light dark}</style><div class="a oc" role="note" '
                  'aria-label="826 rows of Fixit&#x27;s data">826 rows of Fixit\'s data</div>')
        added = kit.job.reply(self.folder, job, {'status': 'ok', 'show_first': widget},
                              {'kind': 'question', 'run': 'demo.setup.ready_to_build'})
        self.assertIn('draw it as side_view says', added['relay'])
        self.assertNotIn('lead', kit.job.load_job(self.folder))
        card = kit.questions.get_question(self.folder, 'demo.setup.ready_to_build')
        for text in (card['print'], card['ask_native']['question']):
            self.assertNotIn('<', text)
        # A job a session saved with the widget as its lead still opens the question as text.
        job = kit.job.load_job(self.folder)
        job['lead'] = widget
        kit.job.save_job(self.folder, job)
        card = kit.questions.get_question(self.folder, 'demo.setup.ready_to_build')
        self.assertNotIn('<', card['ask_native']['question'])

    def test_a_composed_card_prints_the_composing_tools_own_plain_words(self):
        # Review of #270 (finding 9): the toolkit edited analytics-build's question text for plain chat by string
        # replace. The composing tool now gives both forms; the toolkit prints its plain one and edits neither.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.ask.ready'
        kit.job.save_job(self.folder, job)
        made = {'header': 'Ask', 'question': 'Ask? Type it in Other.', 'plain': 'Ask? Type it.',
                'options': [{'label': 'A', 'description': 'a'}, {'label': 'B', 'description': 'b'}]}
        with mock.patch.object(kit.questions, 'project', return_value=made):
            card = kit.questions.get_question(self.folder, 'demo.ask.ready')
        self.assertTrue(card['ask_native']['question'].endswith('Ask? Type it in Other.'))
        self.assertIn('Ask? Type it.\nA: a', card['print'])
        self.assertNotIn('in Other', card['print'])
        made.pop('plain')
        with mock.patch.object(kit.questions, 'project', return_value=made):
            card = kit.questions.get_question(self.folder, 'demo.ask.ready')
        self.assertIn('Ask? Type it in Other.', card['print'], 'without a plain form the words are printed as written')
        self.assertNotIn('in Other', (TOOLKIT / 'scripts' / 'kit' / 'questions.py').read_text())

    def test_the_toolkit_hands_the_run_its_samples_facts_with_data(self):
        # Review of #270 (finding 13): analytics-build read the facts from a file beside the run by name. The toolkit
        # now passes them with `--data` on every chip and on a card the flow says takes facts; the run keeps that copy.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job.update(dataset='yard', run_dir=str(self.folder / 'run'), expect='demo.save.where_to_keep')
        kit.job.save_job(self.folder, job)
        sample = json.loads((SKILL / 'assets' / 'yard' / 'demo.json').read_text())
        calls = []
        def project(*args, **_):
            calls.append(args)
            return {'text': 'chip'} if 'visual' in args else {'header': 'Save', 'question': 'Where?', 'options': [
                {'label': 'A', 'description': 'a'}, {'label': 'B', 'description': 'b'}]}
        with mock.patch.object(kit.milestone, 'project', side_effect=project), \
                mock.patch.object(kit.questions, 'project', side_effect=project):
            kit.milestone.chip(self.folder, kit.job.load_job(self.folder), 'sources')
            kit.questions.get_question(self.folder, 'demo.save.where_to_keep')
        self.assertEqual(len(calls), 2)
        for args in calls:
            given = Path(args[args.index('--data') + 1])
            self.assertEqual(json.loads(given.read_text()), sample.get('facts') or {})

    def test_a_step_without_its_chip_gets_the_due_one_from_the_run(self):
        # Desktop test (2026-12-02): the merge step's result had no chip; its instructions said to run `visual next`,
        # which the demo ran on the toolkit and failed. The toolkit now draws the due chip itself.
        drawn = {'text': '▦ **7 metrics** · merged from 10\nside view: {"next": "..."}'}
        with mock.patch.object(kit.milestone, 'project', return_value=drawn):
            self.assertEqual(kit.milestone.due_chip('/run', '/run/engine'), '▦ **7 metrics** · merged from 10')
        line = {'text': 'side view: {"say": "4 metrics · no duplicates to merge", "next": "The side page shows this step."}'}
        with mock.patch.object(kit.milestone, 'project', return_value=line):
            self.assertEqual(kit.milestone.due_chip('/run', '/run/engine'), '4 metrics · no duplicates to merge')
        with mock.patch.object(kit.milestone, 'project', return_value={'next': 'Nothing new to show yet: carry on.'}):
            self.assertEqual(kit.milestone.due_chip('/run', '/run/engine'), '')

    def test_a_composed_card_takes_the_flow_ids_and_refuses_what_it_did_not_offer(self):
        # Decision 1 (2026-12-02): the accuracy check's questions live in flow.json; a command composes their options.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.pick_fixes'
        kit.job.save_job(self.folder, job)
        composed = self.folder / 'ask.json'
        composed.write_text(json.dumps({'question': 'Which fixes should I apply?', 'text': 'Miss 3: the rule left out refunds.', 'options': [
            {'label': 'Fix 1: Net revenue (Recommended)', 'description': 'I change Net revenue so refunds come off.'},
            {'label': 'Fix 2: Gross margin', 'description': 'I change Gross margin so cancelled jobs are out.'},
            {'label': 'Keep the score', 'description': 'Apply nothing.'}]}))
        self.assertIn('needs_options', kit.questions.get_question(self.folder, 'demo.check.pick_fixes'))
        card = kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(composed))
        self.assertEqual([o['id'] for o in card['options']],
                         ['demo.check.pick_fixes.1', 'demo.check.pick_fixes.2', 'demo.check.pick_fixes.keep'])
        # The demo fixes one question (owner, 2026-12-07): one pick, never several.
        self.assertNotIn('multiSelect', card['ask_native'])
        self.assertTrue(card['ask_native']['question'].startswith('Miss 3: the rule left out refunds.'))
        self.assertTrue(card['ask_native']['question'].endswith('Which one should I fix?'))
        self.assertTrue(card['print'].endswith('Keep the score: Apply nothing.'))
        self.assertNotIn('Pick one or more', card['print'])
        self.assertIn("never name, link or quote a skill, its files or its instructions", card['relay'])
        # Final round 5 at 7592ae64, turn 9: a message before the card and a line after its print still linked the
        # skill's SKILL.md, as Codex's own instruction for a pause asks; the relay names that instruction and makes the
        # card's message print alone, and it is the last thing the card's result says
        self.assertIn('your message is print exactly as it is and nothing else', card['relay'])
        self.assertIn('no line of yours before or after it', card['relay'])
        self.assertIn('not a permission, confirmation or pause a skill asks of you', card['relay'])
        self.assertEqual(list(card)[-1], 'relay')
        with self.assertRaisesRegex(kit.flow.FlowError, 'offered no option'):
            kit.questions.choose(self.folder, 'demo.check.pick_fixes.7')
        with self.assertRaisesRegex(kit.flow.FlowError, 'takes one option'):
            kit.questions.choose(self.folder, 'demo.check.pick_fixes.1+2')
        picked = kit.questions.choose(self.folder, 'demo.check.pick_fixes.1')
        self.assertEqual(picked['next']['kind'], 'skill')
        self.assertEqual(picked['next']['run'], 'accuracy-check')

    def test_a_score_with_misses_is_a_card_with_fix_one_or_keep(self):
        # Audit #5 (2026-12-03): a score with misses ended the turn on the model's own assembly of ACC result, and a
        # resumed session found no open card. It is a flow card: ACC result's lines and misses. Since 2026-12-07 (owner)
        # it asks with buttons, Fix one or Keep this score, in place of "Reply fix"; typed words still count.
        self.set_card()
        kit.questions.choose(self.folder, 'demo.check.run_set.test')
        result = self.folder / 'result.json'
        result.write_text(json.dumps({'status': 'ok', 'text': 'Accuracy: 67%.', 'score_lines':
                                      'Accuracy: 67%.\n\n  3. Question c?', 'score_text':
                                      'Accuracy: 67%.\n\n  3. Question c?\n\n1 still wrong. Reply "fix" and I\'ll find it.'}))
        card = kit.questions.get_question(self.folder, 'demo.check.score', options=str(result))
        self.assertEqual([o['label'] for o in card['ask_native']['options']], ['Fix one (Recommended)', 'Keep this score'])
        self.assertTrue(card['ask_native']['question'].startswith('Accuracy: 67%.\n\n  3. Question c?'))
        self.assertTrue(card['ask_native']['question'].endswith('Fix one of these, or keep this score?'))
        self.assertNotIn('Reply', card['print'])
        self.assertEqual(kit.job.state(self.folder)['next_question'], 'demo.check.score', 'a resumed session lands on it')
        fix = kit.questions.choose(self.folder, 'demo.check.score.fix')
        self.assertEqual((fix['next']['kind'], fix['next']['run']), ('skill', 'accuracy-check'))
        self.assertIn('ACC fixes', fix['next']['say'])
        kit.questions.get_question(self.folder, 'demo.check.score', options=str(result))
        keep = kit.questions.choose(self.folder, 'demo.check.score', typed='Keep.')
        self.assertEqual((keep['next']['kind'], keep['next']['run']), ('question', 'demo.check.after_score'))

    def test_the_wait_after_a_card_follows_the_options_it_offered(self):
        # Validation of PR 270 at bfa8f098 (2026-12-03), r02: the ready card (composed, with suggested questions) was
        # handed over with the printed card's say, --typed only, never an option id; the fixes card's say never named the
        # several-picks form a+b.
        flow = kit.flow.load_flow(SKILL / 'flow.json')
        ready = flow['questions']['demo.ask.ready']
        said = kit.questions.wait_for('demo.ask.ready', ready, {'options': [{'id': 'demo.ask.ready.1', 'label': 'Q?'}]})['say']
        self.assertIn('question choose <option id>', said)
        self.assertNotIn('end the turn on it', said)
        score = flow['questions']['demo.check.score']
        said = kit.questions.wait_for('demo.check.score', score, {'options': [{'id': 'demo.check.score.fix'}]})['say']
        self.assertIn('question choose <option id>', said)
        card = self.fixes_card()
        self.assertNotIn('<a>+<b>', card['next']['say'], 'the demo fixes one question')

    def test_done_after_the_score_finishes_the_demo(self):
        # Validation of PR 270 at bfa8f098 (2026-12-03), r65-r66: "I'm done" after the score led to the card after an
        # answer, which asked for a sentence on an answer nobody had just given.
        self.set_card()
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.after_score'
        kit.job.save_job(self.folder, job)
        done = kit.questions.choose(self.folder, 'demo.check.after_score.done')
        self.assertEqual(done['next'], {'kind': 'question', 'run': 'demo.wrap.close'})
        with mock.patch.object(kit.questions, 'project', return_value={'text': 'Your agent is built and ready.'}):
            closed = kit.questions.get_question(self.folder, 'demo.wrap.close')
        self.assertEqual(closed['print'], 'Your agent is built and ready.')

    def test_a_composed_card_takes_its_commands_result_piped_whole(self):
        # Audit #4 (2026-12-03): the flow says to pipe `ACC fixes`'s output, which holds the card in `ask`; the toolkit
        # took only a bare ask and refused the result as it came.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.pick_fixes'
        kit.job.save_job(self.folder, job)
        result = self.folder / 'fixes.json'
        result.write_text(json.dumps({'status': 'ok', 'fixes': 1, 'ask': {
            'question': 'Which fixes should I apply?', 'text': 'Miss 2, "How busy were the crews?": a rule.', 'options': [
                {'label': 'Fix 1: Utilisation (Recommended)', 'description': 'I change Utilisation so it is per crew.'},
                {'label': 'Keep the score', 'description': 'Apply nothing.'}]}}))
        card = kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(result))
        self.assertEqual([o['id'] for o in card['options']], ['demo.check.pick_fixes.1', 'demo.check.pick_fixes.keep'])
        self.assertTrue(card['ask_native']['question'].startswith('Miss 2, "How busy were the crews?"'))
        self.assertTrue(card['ask_native']['question'].endswith('Which one should I fix?'), 'the flow asks for one')

    def test_the_score_card_takes_its_lines_from_the_result_and_one_sentence_from_the_model(self):
        # Desktop session, PR 270 at 102baf7b (2026-12-03): the after-score card's lines were the model's free text.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.after_score'
        kit.job.save_job(self.folder, job)
        result = self.folder / 'result.json'
        result.write_text(json.dumps({'status': 'ok', 'text': 'Accuracy: 88%.\nUp from 63% before the fix.'}))
        get = lambda **kw: kit.questions.get_question(self.folder, 'demo.check.after_score', **kw)  # noqa: E731
        self.assertIn('needs_free_text', get())
        self.assertEqual(get(free_text='One rule turned the answers around.')['needs_options'],
                         "accuracy-check's ACC result (its text: the score's lines)")
        card = get(free_text='One rule turned the answers around.', options=str(result))
        self.assertTrue(card['ask_native']['question'].startswith(
            'Accuracy: 88%.\nUp from 63% before the fix.\nOne rule turned the answers around.\n\nWhat would you like'))
        result.write_text(json.dumps({'status': 'ok'}))
        with self.assertRaisesRegex(kit.flow.FlowError, 'whose `text` holds its lines'):
            get(free_text='x', options=str(result))

    def in_check(self, misses=True):
        """A job inside a check on its set, with ACC result's file in the check's eval folder: (the folder, the file)."""
        run = self.folder / '.atlan-analytics' / 'run_x'
        run.mkdir(parents=True)
        self.set_card()
        job = kit.job.load_job(self.folder)
        job['run_dir'] = str(run)
        kit.job.save_job(self.folder, job)
        kit.questions.choose(self.folder, 'demo.check.run_set.test')
        ev = self.folder / '.atlan-analytics' / 'evals' / 'run_x'
        (ev / 'work').mkdir(parents=True)
        (ev / 'work' / 'spec.json').write_text(json.dumps({'records': [{'id': 'a'}, {'id': 'b'}]}))
        (ev / 'work' / 'confirmed.json').write_text('{}')
        (ev / 'hillclimb' / 'baseline').mkdir(parents=True)
        (ev / 'hillclimb' / 'baseline' / 'results.jsonl').write_text('{"prompt_id": "a"}\n{"prompt_id": "b"}\n')
        result = ev / 'result.json'
        result.write_text(json.dumps({'status': 'ok', 'text': 'Accuracy: 50%.', 'file': str(result), 'score_lines':
                                      'Accuracy: 50%.\n\n  2. Question b?', 'score_text':
                                      'Accuracy: 50%.\n\n  2. Question b?\n\n1 still wrong. Reply "fix" or "keep".'}))
        return ev, result

    def test_following_the_relays_after_keep_composes_the_score_card_in_one_call(self):
        # Walk at 75db274a (2026-12-04), steps 33-35: the flow said `--options -` with ACC result on stdin, the toolkit
        # then asked for the sentence as `--free-text -` on stdin, and its next relay for `--options -` again. The card's
        # result is a file in the eval folder, the sentence on stdin: the relay, run as it says, asks the card.
        import subprocess
        ev, result = self.in_check()
        kit.questions.get_question(self.folder, 'demo.check.score', options=str(result))
        keep = kit.questions.choose(self.folder, 'demo.check.score', typed='keep')
        say = keep['next']['say']
        self.assertIn(f'--options {result}', say)
        self.assertIn("--free-text - <<'EOF'", say)
        self.assertNotIn('--options -', say)
        needs = kit.questions.get_question(self.folder, 'demo.check.after_score')
        self.assertEqual({'needs_free_text', 'needs_options'} & set(needs), {'needs_free_text', 'needs_options'},
                         'what the card lacks, asked in one move')
        self.assertIn(f'--options {result}', needs['next']['say'])
        self.assertIn("--free-text - <<'EOF'", needs['next']['say'])
        call = re.search(r'question get (\S+) --options (\S+) --free-text -', needs['next']['say'])
        tool = TOOLKIT / 'scripts' / 'toolkit.py'
        got = subprocess.run([sys.executable, str(tool), '--folder', str(self.folder), 'question', 'get', call[1],
                              '--options', call[2], '--free-text', '-'], input='Sell-Through\'s rule cost $5.00.\n',
                             capture_output=True, text=True, env={k: v for k, v in os.environ.items()
                                                                  if k != 'CLAUDE_CODE_ENTRYPOINT'})
        card = json.loads(got.stdout)
        self.assertTrue(card['ask_native']['question'].startswith('Accuracy: 50%.\nSell-Through\'s rule cost $5.00.'),
                        got.stdout[:400])

    def test_a_resumed_job_with_fixes_picked_applies_them_and_each_card_names_its_command(self):
        # Walk at 75db274a (2026-12-04): resumed between picking fixes and applying them, the job said the set was
        # running and to start both passes again, on the old rules; a resumed card named no command that composes it.
        ev, result = self.in_check()
        start = lambda: kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')  # noqa: E731
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.score'
        kit.job.save_job(self.folder, job)
        score = start()['next']
        self.assertEqual(score['run'], 'demo.check.score')
        self.assertIn(f'ACC result --evals {ev}', score['say'])
        self.assertIn(f'question get demo.check.score --options {result}', score['say'])
        kit.questions.get_question(self.folder, 'demo.check.score', options=str(result))
        kit.questions.choose(self.folder, 'demo.check.score', typed='fix')
        (ev / 'fixes.json').write_text('[]')
        (ev / 'fixes-ask.json').write_text(json.dumps({'question': 'Which fixes should I apply?', 'text': 'Miss 2: a rule.',
            'options': [{'label': 'Fix 1: Margin (Recommended)', 'description': 'x'}, {'label': 'Keep the score', 'description': 'y'}]}))
        fixes = start()['next']
        self.assertIn(f'question get demo.check.pick_fixes --options {ev / "fixes-ask.json"}', fixes['say'])
        kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(ev / 'fixes-ask.json'))
        kit.questions.choose(self.folder, 'demo.check.pick_fixes.1')
        (ev / 'fixes.json').write_text(json.dumps([{'kind': 'metric', 'metric': 'Margin', 'misses': ['b'], 'changes': []}]))
        for moved in (start()['next'], kit.job.state(self.folder)['check']):
            self.assertIn('metrics edit', moved['say'])
            self.assertIn(f'--evals {ev} --fix 1', moved['say'])
            self.assertNotIn('EVAL todo', moved['say'])
            self.assertNotIn('set is running', moved['say'])
        (ev / 'hillclimb' / 'v1').mkdir()
        (ev / 'hillclimb' / 'v1' / 'results.jsonl').write_text('{"prompt_id": "a"}\n')
        self.assertIn('EVAL todo', start()['next']['say'], 'the test again started: it is the run that resumes')

    def test_each_picked_fix_is_named_with_its_misses_until_every_one_is_applied(self):
        # Validation of PR 270 at 4abe142f (2026-12-04), steps 31-44: the move said "apply the picked fixes (1+2)" with
        # no --misses (the edit card named no missed question) and said it again after both were applied.
        ev, result = self.in_check()
        (ev / 'fixes.json').write_text('[]')   # the card is checked against the run's metrics, which this run has none of
        fixes = json.dumps([
            {'kind': 'metric', 'metric': 'Gross Sales', 'misses': ['q-01', 'q-11'], 'changes': []},
            {'kind': 'shared', 'misses': ['q-12'], 'metrics': [{'metric': 'Sell-Through', 'changes': []}]},
            {'kind': 'metric', 'metric': 'Not Picked', 'misses': ['q-04'], 'changes': []}])
        asked = ev / 'fixes-ask.json'
        asked.write_text(json.dumps({'question': 'Which fixes should I apply?', 'options': [
            {'label': 'Fix 1', 'description': 'x'}, {'label': 'Fix 2', 'description': 'x'},
            {'label': 'Fix 3', 'description': 'x'}, {'label': 'Keep the score', 'description': 'y'}]}))
        kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(asked))
        kit.questions.choose(self.folder, 'demo.check.pick_fixes.2')
        (ev / 'fixes.json').write_text(fixes)
        run = self.folder / '.atlan-analytics' / 'run_x'
        say = kit.job.state(self.folder)['check']['say']
        self.assertIn(f'toolkit.py" metrics edit --run-dir {run} --evals {ev} --fix 2', say)
        self.assertIn('Sell-Through', say, 'the picked fix, a shared one, by its metric')
        self.assertNotIn('Gross Sales', say)
        self.assertNotIn('Not Picked', say)
        kept = self.folder / '.atlan-analytics' / 'metric-versions' / 'run_x'
        kept.mkdir(parents=True)
        (kept / 'sell-through-v3.json').write_text('{}')
        say = kit.job.state(self.folder)['check']['say']
        self.assertNotIn('metrics edit', say)
        self.assertIn('test the same questions again', say)
        old = time.time() - 3600
        os.utime(kept / 'sell-through-v3.json', (old, old))
        self.assertIn('--fix 2', kit.job.state(self.folder)['check']['say'],
                      'a version kept before the pick is an earlier change, not this fix')

    def picked_fixes(self, pick='1'):
        """In a check with two fixes offered and `pick` chosen on the fixes card: (eval folder, the choose result)."""
        ev, _ = self.in_check()
        (ev / 'fixes.json').write_text(json.dumps([
            {'kind': 'metric', 'metric': 'Gross Sales', 'misses': ['q-01'], 'changes': []},
            {'kind': 'metric', 'metric': 'Sell-Through', 'misses': ['q-12'], 'changes': []}]))
        asked = ev / 'fixes-ask.json'
        asked.write_text(json.dumps({'question': 'Which fixes should I apply?', 'options': [
            {'label': 'Fix 1', 'description': 'x'}, {'label': 'Fix 2', 'description': 'x'},
            {'label': 'Keep the score', 'description': 'y'}]}))
        with mock.patch.object(kit.metrics, 'check_fixes'):   # the run has no metrics: the card's own check is elsewhere
            kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(asked))
        return ev, kit.questions.choose(self.folder, f'demo.check.pick_fixes.{pick}')

    def test_picking_fixes_returns_the_first_fixs_exact_command(self):
        # Validation of PR 270 at 89466741 (2026-12-04): `question choose demo.check.pick_fixes.1+2` returned only "apply
        # only the fixes picked, in order"; job state alone named the command.
        ev, picked = self.picked_fixes()
        self.assertIn(f'metrics edit --run-dir {self.folder / ".atlan-analytics" / "run_x"} --evals {ev} --fix 1',
                      picked['next']['say'])
        self.assertIn('toolkit.py"', picked['next']['say'])
        self.assertEqual(picked['next'], kit.job.state(self.folder)['check'], 'the same move job state names')

    def test_keep_the_score_after_a_fix_changed_a_metric_leads_to_the_test_again(self):
        # Validation of PR 270 at 89466741 (2026-12-04): back at the fixes card after fixes were applied, Keep the score
        # opened the after-score card on the pre-fix result.
        kept = self.folder / '.atlan-analytics' / 'metric-versions' / 'run_x'
        kept.mkdir(parents=True)
        (kept / 'gross-sales-v1.json').write_text('{}')
        later = time.time() + 60
        os.utime(kept / 'gross-sales-v1.json', (later, later))
        _, keep = self.picked_fixes('keep')
        self.assertNotEqual(keep['next'].get('run'), 'demo.check.after_score')
        self.assertIn('test the same questions again', keep['next']['say'])
        self.assertIn('test the same questions again', kit.job.state(self.folder)['check']['say'])

    def test_keep_the_score_with_no_change_since_it_opens_the_after_score_card(self):
        _, keep = self.picked_fixes('keep')
        self.assertIn('question get demo.check.after_score', keep['next']['say'])

    def test_the_score_card_before_acc_result_wrote_its_file_names_acc_result(self):
        # Validation of PR 270 at 89466741 (2026-12-04): question get demo.check.score with no result.json was refused
        # with no way on.
        ev, result = self.in_check()
        result.unlink()
        with self.assertRaises(kit.flow.FlowError) as refused:
            kit.questions.get_question(self.folder, 'demo.check.score', options=str(result))
        self.assertIn(f'ACC result --evals {ev}', refused.exception.next['say'])
        self.assertIn(f'question get demo.check.score --options {result}', refused.exception.next['say'])

    def test_a_scored_test_again_leads_to_the_score_never_to_the_old_fixes_card(self):
        # Validation of PR 270 at 4abe142f (2026-12-04), snap-after-fixed: the test again scored 100%, and `job state`
        # named that round's fixes card (demo.check.pick_fixes) again, because the pick is older than the new score.
        ev, result = self.in_check()
        (ev / 'fixes.json').write_text('[]')
        asked = ev / 'fixes-ask.json'
        asked.write_text(json.dumps({'question': 'Which fixes should I apply?', 'text': 'Miss 2: a rule.',
            'options': [{'label': 'Fix 1: Margin (Recommended)', 'description': 'x'}, {'label': 'Keep the score', 'description': 'y'}]}))
        kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(asked))
        kit.questions.choose(self.folder, 'demo.check.pick_fixes.1')
        later = time.time() + 60
        (ev / 'hillclimb' / 'v1').mkdir()
        (ev / 'hillclimb' / 'v1' / 'results.jsonl').write_text('{"prompt_id": "a"}\n{"prompt_id": "b"}\n')
        os.utime(ev / 'hillclimb' / 'v1' / 'results.jsonl', (later, later))
        os.utime(result, (later - 30, later - 30))   # the first round's result, older than the test again
        moved = kit.job.state(self.folder)['check']
        self.assertNotEqual(moved.get('run'), 'demo.check.pick_fixes')
        self.assertIn(f'ACC result --evals {ev}', moved['say'], 'the new score is read first')
        for card, misses in (('demo.check.after_score', False), ('demo.check.score', True)):
            with self.subTest(card=card):
                job = kit.job.load_job(self.folder)
                job.pop('expect', None)
                kit.job.save_job(self.folder, job)
                result.write_text(json.dumps({'status': 'ok', 'next': {'kind': 'question', 'run': card,
                                                                       'say': f'question get {card} --options {result}'}}))
                os.utime(result, (later + 5, later + 5))
                self.assertEqual(kit.job.state(self.folder)['next_question'], card, 'what ACC result returned')
        asked.write_text(asked.read_text())
        os.utime(asked, (later + 10, later + 10))
        job = kit.job.load_job(self.folder)
        job.pop('expect', None)
        kit.job.save_job(self.folder, job)
        self.assertEqual(kit.job.state(self.folder)['next_question'], 'demo.check.pick_fixes',
                         "a new round's fixes, written after the score, are asked")

    def test_a_flow_never_reads_another_skills_files(self):
        # The owner, 2026-12-02: a flow hands off to another skill by name, never to its references.
        flow = json.loads((SKILL / 'flow.json').read_text())
        flow['questions']['demo.ask.after_answer']['options'][2]['leads_to'] = {
            'kind': 'reference', 'run': 'skills/analytics-ask/references/dashboard.md'}
        self.assertTrue(any('hand off to another skill by name' in p for p in kit.flow.check_flow(flow)))
        flow['questions']['demo.ask.after_answer']['options'][2]['leads_to'] = {
            'kind': 'reference', 'run': '../analytics-ask/references/dashboard.md'}
        self.assertTrue(any('hand off to another skill by name' in p for p in kit.flow.check_flow(flow)))
        flow['questions']['demo.ask.after_answer']['options'][2]['leads_to'] = {'kind': 'reference', 'run': 'references/x.md'}
        self.assertEqual(kit.flow.check_flow(flow), [])
        shipped = json.loads((SKILL / 'flow.json').read_text())
        moves = re.findall(r'"kind": "reference"', json.dumps(shipped))
        self.assertEqual(moves, [], 'the demo has no references of its own')

    def test_the_build_runs_every_check_itself_once_the_engine_exports(self):
        # The owner, 2026-12-02: build-check.md's "run every check" is the toolkit's metrics step, not a reference.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        run_dir = self.folder / '.atlan-analytics' / 'run_x'
        exported(run_dir)
        job.update(run_dir=str(run_dir), engine_config='cfg.json', engine_prepared=True, dataset='yard',
                   picks={'demo.setup.ready_to_build': 'start', 'demo.scope.build_from': 'dashboard'})
        kit.job.save_job(self.folder, job)
        calls = []

        def project(run, *args, **kw):
            calls.append(args)
            return {'status': 'ok', 'ran': 6, 'passed': 6, 'failed': []} if args[:1] == ('check-all',) else {}
        with mock.patch.object(kit.metrics, 'engine', return_value=(0, '', {'status': 'complete'}, '')), \
                mock.patch.object(kit.metrics, 'project', side_effect=project), \
                mock.patch.object(kit.milestone, 'project', side_effect=project), \
                mock.patch.object(kit.job, 'state', return_value={'due': [], 'next_question': 'demo.save.where_to_keep'}):
            out = kit.metrics.step_metrics(self.folder, 'm')
        self.assertIn(('check-all',), calls)
        self.assertEqual(out['checks']['passed'], 6)
        self.assertEqual(out['next'], {'kind': 'question', 'run': 'demo.save.where_to_keep'})

    def test_the_build_installs_its_export_into_the_context_before_it_checks(self):
        # Desktop session, PR 270 at 102baf7b (2026-12-03): metrics step exported, recorded the engine run and checked an
        # empty context ("ran": 0, "ok"); the model then copied the five files into the context by hand.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        run_dir = self.folder / '.atlan-analytics' / 'run_x'
        exported(run_dir)
        (run_dir / 'context' / 'candidate-checks.json').write_text('{}')   # survey and history leave this empty
        job.update(run_dir=str(run_dir), engine_config='cfg.json', engine_prepared=True, dataset='yard',
                   picks={'demo.setup.ready_to_build': 'start', 'demo.scope.build_from': 'dashboard'})
        kit.job.save_job(self.folder, job)
        seen = {}

        def project(run, *args, **kw):   # the run's helpers; the install itself is the toolkit's, and real
            if args[:1] == ('check-all',):
                seen['context'] = sorted(p.name for p in (run_dir / 'context').iterdir())
                return {'status': 'ok', 'ran': 2, 'passed': 2, 'failed': []}
            return {}
        with mock.patch.object(kit.metrics, 'engine', return_value=(0, '', {'status': 'complete'}, '')), \
                mock.patch.object(kit.metrics, 'project', side_effect=project), \
                mock.patch.object(kit.job, 'state', return_value={'due': [], 'next_question': 'demo.save.where_to_keep'}):
            out = kit.metrics.step_metrics(self.folder, 'm')
            self.assertEqual(out['installed'], list(kit.metrics.EXPORTED))
            for name in kit.metrics.EXPORTED:
                self.assertEqual((run_dir / 'context' / name).read_bytes(), (run_dir / 'engine-export' / name).read_bytes())
            self.assertTrue(set(kit.metrics.EXPORTED) <= set(seen['context']), 'checked before the install')
            again = kit.metrics.step_metrics(self.folder, 'm')   # the same export again is already installed
            self.assertEqual(again['installed'], list(kit.metrics.EXPORTED))

    def test_an_export_over_an_earlier_build_is_refused_with_the_way_forward(self):
        run_dir = self.folder / 'run_x'
        exported(run_dir)
        (run_dir / 'context' / 'metrics.json').write_text('[{"name": "Checked earlier"}]')
        with self.assertRaisesRegex(kit.flow.FlowError, r'already holds an earlier build \(metrics.json\).*job state'):
            kit.metrics.install_export(run_dir, run_dir / 'engine-export')
        self.assertEqual((run_dir / 'context' / 'metrics.json').read_text(), '[{"name": "Checked earlier"}]')
        (run_dir / 'context' / 'metrics.json').unlink()
        (run_dir / 'run.json').write_text('{"publication": {"workspace_id": "w"}}')
        with self.assertRaisesRegex(kit.flow.FlowError, 'a save to Atlan Trident'):
            kit.metrics.install_export(run_dir, run_dir / 'engine-export')

    def test_a_completed_build_that_checked_nothing_is_a_failure(self):
        # The same session: "checks": {"status": "ok", "ran": 0} read as a finished build.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        run_dir = self.folder / '.atlan-analytics' / 'run_x'
        exported(run_dir)
        job.update(run_dir=str(run_dir), engine_config='cfg.json', engine_prepared=True, dataset='yard',
                   picks={'demo.setup.ready_to_build': 'start', 'demo.scope.build_from': 'dashboard'})
        kit.job.save_job(self.folder, job)
        checked = lambda run, *args, **kw: {'status': 'ok', 'ran': 0, 'passed': 0, 'failed': []} if args[:1] == ('check-all',) else {}  # noqa: E731
        with mock.patch.object(kit.metrics, 'engine', return_value=(0, '', {'status': 'complete'}, '')), \
                mock.patch.object(kit.metrics, 'project', side_effect=checked), \
                self.assertRaisesRegex(kit.flow.FlowError, 'none of its metrics or saved queries was checked'):
            kit.metrics.step_metrics(self.folder, 'm')

    def test_the_metrics_commands_lead_on_from_their_own_stage_whatever_its_name(self):
        # The toolkit looked up a stage named "build", one skill's stage id; the stage the command runs in leads on.
        flow = json.loads((SKILL / 'flow.json').read_text())
        stage = next(s for s in flow['stages']['stages'] if s['id'] == 'build')
        stage.update(id='make', after={'kind': 'question', 'run': 'demo.save.where_to_keep', 'say': 'after'})
        (self.folder / 'flow.json').write_text(json.dumps(flow))
        kit.job.start(self.folder, self.folder / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        run_dir = self.folder / '.atlan-analytics' / 'run_x'
        exported(run_dir)
        job.update(run_dir=str(run_dir), engine_config='cfg.json', engine_prepared=True, dataset='yard',
                   picks={'demo.setup.ready_to_build': 'start', 'demo.scope.build_from': 'dashboard'})
        kit.job.save_job(self.folder, job)
        done = ({'sources': 'completed'}, {})
        with mock.patch.object(kit.metrics, 'steps', return_value=done), \
                mock.patch.object(kit.job, 'steps', return_value=done), \
                mock.patch.object(kit.metrics, 'project', return_value={'config': 'c.json', 'engine_run': 'engine'}), \
                mock.patch.object(kit.metrics, 'engine', return_value=(0, 'chip', {'status': 'complete'}, '')):
            configured = kit.metrics.configure_metrics(self.folder, 'dashboard')
            stepped = kit.metrics.step_metrics(self.folder, 'm')
        self.assertEqual(configured['next'], stage['next'])
        self.assertEqual(stepped['next']['say'], 'after')
        self.assertNotIn("'build'", (TOOLKIT / 'scripts/kit/metrics.py').read_text())

    def test_every_skill_move_names_a_skill_of_the_plugin(self):
        # PR 270 design review #12: a misspelt skill name passed check_flow and failed only in a session. The toolkit
        # stays skill-agnostic; this test knows the plugin's skills.
        skills = SKILL.parent
        for path in sorted(skills.glob('*/flow.json')):
            moves, todo = [], [kit.flow.load_flow(path)]
            while todo:   # every move, wherever the flow keeps it
                node = todo.pop()
                if isinstance(node, dict):
                    moves += [node] if node.get('kind') == 'skill' else []
                    todo += node.values()
                elif isinstance(node, list):
                    todo += node
            self.assertTrue(moves, path)
            for m in moves:
                with self.subTest(flow=path.parent.name, skill=m['run']):
                        self.assertTrue((skills / m['run'] / 'SKILL.md').is_file(), f"{path}: no skill {m['run']}")

    def test_a_shared_move_is_written_once_and_resolved_on_load(self):
        # PR 270 design review #7: the accuracy-check move was copied word for word into two options.
        self.assertEqual((SKILL / 'flow.json').read_text().count("Check this demo's run: CHECK start"), 1)
        raw = json.loads((SKILL / 'flow.json').read_text())
        next(o for o in raw['questions']['demo.ask.after_answer']['options'] if o['id'] == 'check')['leads_to'] = \
            {'same_as': 'demo.ask.ready.nothing'}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'flow.json').write_text(json.dumps(raw))
            with self.assertRaisesRegex(kit.flow.FlowError, 'same_as demo.ask.ready.nothing names no option'):
                kit.flow.load_flow(Path(d) / 'flow.json')

    def test_the_ready_card_offers_questions_only_and_the_check_comes_after_an_answer(self):
        # The owner's Desktop run, PR 270 at b2624d3c (2026-12-03): the ready card offered "Check how accurate it is" and
        # "I'm done"; main's demo offers up to three suggested questions there, and the check after the first answer.
        flow = kit.flow.load_flow(SKILL / 'flow.json')
        ready = flow['questions']['demo.ask.ready']
        self.assertEqual(kit.flow.options_of(ready), [], 'no flow option on the ready card: its options are questions')
        self.assertNotIn('--accuracy', ready['composed_by'].get('flags', []))
        after = {o['id'] for o in kit.flow.options_of(flow['questions']['demo.ask.after_answer'])}
        self.assertTrue({'check', 'dashboard', 'done'} <= after, after)

    def test_the_rule_change_is_a_flow_question_that_ends_on_the_next_question(self):
        # PR 270 review: edit-metric.md held the rule-change options in prose; both branches end on after_answer.
        flow = json.loads((SKILL / 'flow.json').read_text())
        q = flow['questions']['demo.rule.pick_change']
        self.assertEqual([o['id'] for o in q['options']], ['proposed', 'own', 'leave'])
        self.assertEqual(q['options'][0]['leads_to']['kind'], 'command')
        self.assertTrue(q['options'][0]['leads_to']['run'].startswith('metrics edit '))
        self.assertEqual(q['options'][0]['leads_to']['then'][-1], {'kind': 'question', 'run': 'demo.ask.after_answer'})
        self.assertEqual(q['options'][2]['leads_to'], {'kind': 'question', 'run': 'demo.ask.after_answer'})
        change = next(o for o in flow['questions']['demo.ask.after_answer']['options'] if o['id'] == 'change_rule')
        self.assertEqual(change['leads_to'], {'kind': 'question', 'run': 'demo.rule.pick_change'})
        self.assertEqual(flow['questions']['demo.rule.save_to_trident']['options'][1]['leads_to']['run'],
                         'demo.ask.after_answer')

    def at(self, done, **picks):
        """A job whose task list has `done` completed and these picks made, its steps read without a run."""
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['picks'].update(picks)
        kit.job.save_job(self.folder, job)
        listed = ({k: 'completed' for k in done}, {})
        for module in (kit.job, kit.questions):
            patcher = mock.patch.object(module, 'steps', return_value=listed)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_every_card_a_skill_move_names_is_askable_right_after_its_pick(self):
        # PR 270 at 1d64d777 (2026-12-03, Desktop and Codex): "Check how accurate it is" on the ready card left the job at
        # ask, so the card its say names (then "CHECK show's ask as demo.check.run_set") was refused. Each option is picked
        # where its question is first asked, and every card its move asks a skill's question as must then be askable.
        flow = kit.flow.load_flow(SKILL / 'flow.json')
        stages = flow['stages']['stages']
        cases = []
        for qid, q in flow['questions'].items():
            if qid.startswith('_') or not isinstance(q, dict):
                continue
            for o in kit.flow.options_of(q):
                move = o.get('leads_to') or {}
                # A card the move hands the skill's own question to: "<the skill's ask> as <card>"
                named = [c for c in re.findall(r'\bas ([a-z][\w-]*(?:\.[\w-]+)+)', move.get('say', '')) if c in flow['questions']]
                if move.get('kind') == 'skill' and named:
                    cases.append((qid, o['id'], named))
        self.assertTrue(cases, 'no skill move names a card')
        for qid, oid, named in cases:
            at = next(i for i, st in enumerate(stages) if qid in st.get('questions', []))
            conds = [c for st in stages[:at] for c in st.get('done_when', [])]
            done = [c[5:] for c in conds if c.startswith('step:')]
            picks = {}
            for c in conds:
                if c.startswith('picked:'):
                    name = c[7:]
                    q2, _, o2 = name.rpartition('.') if name.count('.') > 2 else (name, '', 'any')
                    picks[q2] = o2
            with self.subTest(option=f'{qid}.{oid}'):
                self.at(done, **picks)
                job = kit.job.load_job(self.folder)
                job['run_dir'] = str(self.folder / 'no-run-yet')   # a job flag is set once there is a run
                kit.job.save_job(self.folder, job)
                kit.questions.choose(self.folder, f'{qid}.{oid}')
                for card in named:
                    try:
                        kit.questions.get_question(self.folder, card)
                    except kit.flow.FlowError as refused:
                        self.assertNotIn('Not now', str(refused), f'{qid}.{oid} names {card}')
                mock.patch.stopall()

    def set_card(self):
        """The set's card, asked right after "Check how accurate it is" on the card after the first answer, with CHECK
        show's ask."""
        self.at(['sources', 'test', 'save'], **{'demo.setup.pick_demo': 'yard', 'demo.setup.ready_to_build': 'start',
                                                'demo.scope.build_from': 'dashboard', 'demo.save.where_to_keep': 'local',
                                                'demo.ask.ready': '1'})
        job = kit.job.load_job(self.folder)
        job.update(run_dir=str(self.folder / 'no-run-yet'), dataset='yard')
        kit.job.save_job(self.folder, job)
        kit.questions.choose(self.folder, 'demo.ask.after_answer.check')
        ask = self.folder / 'set.json'
        ask.write_text(json.dumps({'question': 'Test your agent on these 8 questions?', 'options': [
            {'label': 'Test them (Recommended)', 'description': 'I test all 8.'},
            {'label': 'Edit questions', 'description': 'Reword or leave some out.'},
            {'label': 'Skip for now', 'description': 'Keep them on this machine.'}]}))
        return kit.questions.get_question(self.folder, 'demo.check.run_set', options=str(ask))

    def test_the_written_set_is_asked_on_its_card_and_only_test_is_the_yes(self):
        # The owner, 2026-12-03 (audit #1): after "Check how accurate it is", one question asks before the written set
        # runs, "Test your agent on these 8 questions?". Picking the check is not the yes; Test on that card is, recorded
        # in the job for CHECK confirm, until the next pick.
        flow = json.loads((SKILL / 'flow.json').read_text())
        self.assertIn("CHECK show's ask as demo.check.run_set", next(
            o for o in flow['questions']['demo.ask.after_answer']['options'] if o['id'] == 'check')['leads_to']['say'])
        card = self.set_card()
        self.assertEqual(card['ask_native']['question'].splitlines()[-1], 'Test your agent on these 8 questions?')
        job = kit.job.load_job(self.folder)
        self.assertEqual(job['expect'], 'demo.check.run_set')
        self.assertNotIn('check_picked', job, 'picking the check is not the yes to the set')
        picked = kit.questions.choose(self.folder, 'demo.check.run_set.test')
        self.assertEqual((picked['next']['kind'], picked['next']['run']), ('skill', 'accuracy-check'))
        self.assertEqual(kit.job.load_job(self.folder)['check_picked'], 'demo.check.run_set.test')
        job = kit.job.load_job(self.folder)
        job['given']['demo.check.pick_fixes'] = ['1', 'keep']
        kit.job.save_job(self.folder, job)
        kit.questions.choose(self.folder, 'demo.check.pick_fixes.keep')
        self.assertNotIn('check_picked', kit.job.load_job(self.folder))

    def test_skip_on_the_sets_card_keeps_the_questions_and_asks_what_next(self):
        self.set_card()
        skipped = kit.questions.choose(self.folder, 'demo.check.run_set.skip')
        self.assertEqual(skipped['next']['run'], 'demo.ask.after_answer')
        self.assertNotIn('check_picked', kit.job.load_job(self.folder))
        card = kit.questions.get_question(self.folder, 'demo.ask.after_answer')
        self.assertTrue(card['print'].startswith('The questions stay on this machine.\n'), card['print'][:80])

    def test_edit_on_the_sets_card_waits_then_asks_the_card_again(self):
        self.set_card()
        edit = kit.questions.choose(self.folder, 'demo.check.run_set.edit')
        self.assertEqual(edit['next']['kind'], 'wait')
        self.assertEqual(edit['next']['then']['run'], 'demo.check.run_set')
        self.assertEqual(kit.job.load_job(self.folder)['expect'], 'demo.check.run_set')
        self.assertNotIn('check_picked', kit.job.load_job(self.folder))

    def test_the_check_cards_open_right_after_check_on_the_after_answer_card(self):
        # Codex final round, PR 270 at 1d64d777 (2026-12-03), turn 6: question choose demo.ask.ready.check, then the
        # check's own card (then demo.check.run_set) was refused ("Not now: the job is at ask"). The check is now offered
        # after the first answer only, with the job still at ask.
        card = self.fixes_card()
        self.assertEqual(card['id'], 'demo.check.pick_fixes')
        self.assertEqual(kit.job.load_job(self.folder)['expect'], 'demo.check.pick_fixes')

    def test_a_composed_card_keeps_the_question_its_command_gave(self):
        # Desktop session, PR 270 at f0845597, 2026-12-03: question get <card> --options - with the composing command's
        # ask on stdin returned ask_native with "question": "" (options kept), and the model typed the question itself.
        # The demo's pick of its questions (2026-12-07) has no question of its own in the flow: CHECK start's is kept.
        card = self.pick_set_card()
        self.assertEqual(card['ask_native']['question'].splitlines()[-1], "Use the 8 questions Fixit's analysts already ask, or write new ones?")
        self.assertEqual([o['label'] for o in card['ask_native']['options']], ['Use the 8 existing questions', 'Write 8 new questions'])

    def test_a_composed_card_with_no_question_is_refused(self):
        # Principles review of PR 270 (2026-12-03): a composed card whose flow and command both give no question was
        # handed over with "question": "", which the model fills in its own words.
        with self.assertRaisesRegex(kit.flow.FlowError, 'no question'):
            self.pick_set_card(question=None)

    def test_picking_the_existing_questions_is_the_yes_and_leads_to_loading_them(self):
        # Owner, 2026-12-07: "do you want to use the existing questions or generate from scratch? load should happen
        # after that". The pick is the yes to test them (no second card), and its move loads with CHECK start's command.
        card = self.pick_set_card()
        self.assertEqual([o['id'] for o in card['options']], ['demo.check.pick_set.existing', 'demo.check.pick_set.new'])
        picked = kit.questions.choose(self.folder, 'demo.check.pick_set.existing')
        self.assertEqual(kit.job.load_job(self.folder)['check_picked'], 'demo.check.pick_set.existing')
        self.assertEqual((picked['next']['kind'], picked['next']['run']), ('skill', 'accuracy-check'))
        self.assertIn('load_command', picked['next']['say'])
        self.assertIn('CHECK confirm', picked['next']['say'])

    def pick_set_card(self, question="Use the 8 questions Fixit's analysts already ask, or write new ones?"):
        """The card that asks whether to use the sample's questions or write new ones, with CHECK start's ask."""
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.pick_set'
        kit.job.save_job(self.folder, job)
        ask = {'text': 'I test your agent on 8 questions.', 'options': [
            {'label': 'Use the 8 existing questions', 'description': 'x'}, {'label': 'Write 8 new questions', 'description': 'y'}]}
        if question:
            ask['question'] = question
        started = self.folder / 'start.json'
        started.write_text(json.dumps({'status': 'ok', 'ask': ask}))
        return kit.questions.get_question(self.folder, 'demo.check.pick_set', options=str(started))

    def fixes_card(self, question='Which fixes should I apply?'):
        """The fixes card, asked right after "Check how accurate it is" on the card after the first answer, with ACC
        fixes's ask."""
        self.at(['sources', 'test', 'save'], **{'demo.setup.pick_demo': 'yard', 'demo.setup.ready_to_build': 'start',
                                                'demo.scope.build_from': 'dashboard', 'demo.save.where_to_keep': 'local',
                                                'demo.ask.ready': '1'})
        job = kit.job.load_job(self.folder)
        job['run_dir'] = str(self.folder / 'no-run-yet')
        kit.job.save_job(self.folder, job)
        kit.questions.choose(self.folder, 'demo.ask.after_answer.check')
        ask = self.folder / 'ask.json'
        ask.write_text(json.dumps({**({'question': question} if question else {}), 'text': '1. Net revenue: a rule.', 'options': [
            {'label': 'Fix 1: Net revenue (Recommended)', 'description': 'Change its rule.'},
            {'label': 'Keep the score', 'description': 'Leave the rules as they are.'}]}))
        return kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(ask))

    def test_each_task_names_what_completes_it(self):
        # The owner's review of PR 270 (2026-12-03): a task item named nothing that completes it, so no check could see
        # it ticked by another step. "Check your test questions" is done by the step that writes and shows the
        # questions, as on main.
        flow = json.loads((SKILL / 'flow.json').read_text())
        self.assertEqual(flow['tasks']['demo.task.check_questions']['done_by'], 'skill:accuracy-check CHECK load')
        self.assertEqual(kit.flow.check_flow(flow), [])
        for dangling in ('question:demo.check.nope', 'command:metrics bake', 'skill:accuracy-check CHECK nope',
                         'skill:no-such-skill CHECK load', None):
            broken = copy.deepcopy(flow)
            if dangling is None:
                del broken['tasks']['demo.task.check_questions']['done_by']
            else:
                broken['tasks']['demo.task.check_questions']['done_by'] = dangling
            with self.subTest(done_by=dangling):
                self.assertTrue(any(p.startswith('demo.task.check_questions: done_by') for p in kit.flow.check_flow(broken)))

    def test_a_wait_names_where_the_flow_goes_after_it(self):
        # demo-off-script (2026-12-03), turn 11: "Your own change" waited with the way back in another option's say.
        flow = json.loads((SKILL / 'flow.json').read_text())
        del next(o for o in flow['questions']['demo.rule.pick_change']['options'] if o['id'] == 'own')['leads_to']['then']
        self.assertIn('demo.rule.pick_change.own: a wait move names where the flow goes after the reply, in then',
                      kit.flow.check_flow(flow))
        own = next(o for o in kit.flow.load_flow(SKILL / 'flow.json')['questions']['demo.rule.pick_change']['options']
                   if o['id'] == 'own')['leads_to']
        self.assertTrue(own['then']['run'].startswith('metrics edit '), 'own change goes on as the proposed one does')

    def test_a_wait_asks_its_question_in_fixed_words(self):
        # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 11: "Your own change" waited with only a say, and the model
        # asked "Which metric would you like to change, and what should it count differently?" in its own words.
        flow = json.loads((SKILL / 'flow.json').read_text())
        del next(o for o in flow['questions']['demo.rule.pick_change']['options'] if o['id'] == 'own')['leads_to']['print']
        self.assertIn('demo.rule.pick_change.own: a wait move asks its question in print, the words to show',
                      kit.flow.check_flow(flow))
        self.at(['sources', 'test', 'save', 'ask'], **{'demo.setup.pick_demo': 'yard', 'demo.save.where_to_keep': 'local'})
        own = kit.questions.choose(self.folder, 'demo.rule.pick_change.own')
        self.assertEqual(own['print'], 'Which metric should I change, and what should it count instead?')
        self.assertNotIn('print', own['next'])
        self.assertIn('End your message with print exactly as it is', own['relay'])

    def test_an_off_script_reply_at_the_save_card_is_answered_then_the_card_again(self):
        # demo-off-script (2026-12-03), turn 5: a data question at the save card; the card was never asked again.
        self.at(['sources', 'test'], **{'demo.setup.pick_demo': 'yard', 'demo.setup.ready_to_build': 'start',
                                        'demo.scope.build_from': 'dashboard'})
        with self.assertRaisesRegex(kit.flow.FlowError, 'not the open card'):
            kit.questions.aside(self.folder, 'demo.rule.pick_change', 'How many jobs?')
        aside = kit.questions.aside(self.folder, 'demo.save.where_to_keep', 'How many jobs ran in total?')
        self.assertEqual((aside['next']['kind'], aside['next']['run']), ('question', 'demo.save.where_to_keep'))
        self.assertIn('detour', aside)
        self.assertNotIn('takes their own words', aside['detour'], 'the save card takes no typed words')
        job = kit.job.load_job(self.folder)
        self.assertNotIn('demo.save.where_to_keep', job['picks'], 'an aside picks nothing for them')
        self.assertEqual(job['asides'], [{'question': 'demo.save.where_to_keep', 'typed': 'How many jobs ran in total?'}])
        job['run_dir'] = str(self.folder / 'run')
        kit.job.save_job(self.folder, job)
        calls = []
        with mock.patch.object(kit.answers, 'project', side_effect=lambda *a, **k: calls.append(a) or {}):
            answered = kit.answers.record_answer(self.folder, 'How many jobs ran in total?')
        self.assertEqual((answered['next']['kind'], answered['next']['run']), ('question', 'demo.save.where_to_keep'))
        self.assertEqual(calls, [], 'an answer on a detour ticks no step')

    def test_a_card_asked_again_after_a_detour_is_its_question_and_options(self):
        # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 5: the save card asked again after a data question carried
        # the whole build summary again; the model cut it and reworded the options. Asked again, it is the question and
        # its options, as given.
        self.at(['sources', 'test'], **{'demo.setup.pick_demo': 'yard', 'demo.setup.ready_to_build': 'start',
                                        'demo.scope.build_from': 'dashboard'})
        job = kit.job.load_job(self.folder)
        job['run_dir'] = str(self.folder / 'run')
        kit.job.save_job(self.folder, job)
        made = {'header': 'Save', 'question': 'Your agent is built.\nI checked it.\n\nWhere do you want to store your context?',
                'options': [{'label': 'Save to Atlan Trident', 'description': 'Everyone with access.'},
                            {'label': 'Keep it on this machine', 'description': 'Only here.'}]}
        with mock.patch.object(kit.questions, 'project', return_value=made):
            first = kit.questions.get_question(self.folder, 'demo.save.where_to_keep')
            kit.questions.aside(self.folder, 'demo.save.where_to_keep', 'How many jobs ran in total?')
            again = kit.questions.get_question(self.folder, 'demo.save.where_to_keep')
            after = kit.questions.get_question(self.folder, 'demo.save.where_to_keep')
        self.assertTrue(first['print'].startswith('Your agent is built.'))
        self.assertEqual(again['print'], 'Where do you want to store your context?\n'
                                         'Save to Atlan Trident: Everyone with access.\nKeep it on this machine: Only here.')
        self.assertEqual(again['ask_native']['question'], 'Where do you want to store your context?')
        self.assertEqual(after['print'], first['print'], 'only the get right after the detour is short')

    def test_an_off_script_reply_after_an_answer_returns_to_that_card(self):
        # demo-off-script (2026-12-03), turn 12: a follow-up after an answer, answered with no card after it.
        self.at(['sources', 'test', 'save', 'ask'], **{'demo.setup.pick_demo': 'yard'})
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.ask.after_answer'
        kit.job.save_job(self.folder, job)
        typed = kit.questions.choose(self.folder, 'demo.ask.after_answer', typed='How does that split by month?')
        self.assertEqual(typed['next']['kind'], 'skill', 'their question at a card that takes it is its typed reply')
        self.assertIn("answer record --question - with it on stdin (<<'EOF')", typed['next']['say'])
        answered = kit.answers.record_answer(self.folder, 'How does that split by month?')
        self.assertEqual((answered['next']['kind'], answered['next']['run']), ('question', 'demo.ask.after_answer'))
        # demo-off-script at aa79bcd8 (2026-12-04), turn 13: with a bare move the model asked its own "What would you like
        # next: ...?"; the move says to get the card, with its sentence on stdin, and to add no question of its own.
        self.assertIn("question get demo.ask.after_answer now, with the card's one sentence as --free-text - on stdin",
                      answered['next']['say'])
        self.assertIn('no question or words of your own', answered['next']['say'])

    def test_an_aside_at_a_card_that_takes_typed_words_leaves_it_open(self):
        # demo-off-script at fc1e83f6 (2026-12-03), turn 7: "Can you use the past queries too?" (a change) went through
        # question aside at demo.ask.ready, was recorded as its typed reply, and the job moved on to after_answer.
        self.at(['sources', 'test', 'save'], **{'demo.setup.pick_demo': 'yard', 'demo.save.where_to_keep': 'local'})
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.ask.ready'
        kit.job.save_job(self.folder, job)
        self.assertTrue(kit.flow.load_flow(SKILL / 'flow.json')['questions']['demo.ask.ready'].get('typed'))
        aside = kit.questions.aside(self.folder, 'demo.ask.ready', 'Can you use the past queries too?')
        self.assertEqual((aside['next']['kind'], aside['next']['run']), ('question', 'demo.ask.ready'))
        job = kit.job.load_job(self.folder)
        self.assertNotIn('demo.ask.ready', job['picks'], 'an aside is never a pick or a typed reply')
        self.assertNotIn('demo.ask.ready', job.get('typed', {}))
        self.assertEqual(job['expect'], 'demo.ask.ready', 'the card stays open: the job does not move on')
        self.assertIn('This card takes their own words: if this is their reply to the card, use question choose '
                      'demo.ask.ready --typed instead.', aside['detour'])
        self.assertEqual(kit.job.state(self.folder)['next_question'], 'demo.ask.ready')

    def test_an_aside_in_the_words_of_one_of_the_card_s_options_is_refused_as_that_pick(self):
        # Codex final round 13, PR 270 at 1c3b8ac1, turn 7: "Check how accurate it is" at demo.ask.after_answer went
        # through question aside, the check ran unpicked, demo.check.run_set was refused, and the task list never moved.
        self.at(['sources', 'test', 'save', 'ask'], **{'demo.setup.pick_demo': 'yard'})
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.ask.after_answer'
        kit.job.save_job(self.folder, job)
        with self.assertRaises(kit.flow.FlowError) as refused:
            kit.questions.aside(self.folder, 'demo.ask.after_answer', 'Check how accurate it is')
        self.assertIn('question choose demo.ask.after_answer.check', str(refused.exception))
        self.assertEqual(refused.exception.next['run'], 'question choose demo.ask.after_answer.check')
        job = kit.job.load_job(self.folder)
        self.assertFalse(job.get('asides'), 'nothing is recorded as an aside')
        aside = kit.questions.aside(self.folder, 'demo.ask.after_answer', 'Which venue sold the most?')
        self.assertEqual(aside['aside'], 'Which venue sold the most?', 'a real detour is still an aside')

    def test_an_out_of_stage_get_is_refused_with_the_open_card_as_next(self):
        # demo-off-script at fc1e83f6 (2026-12-03), turn 7: "Not now: the job is at ask, ..." with no way forward,
        # and the model went on past it.
        self.at(['sources', 'test', 'save'], **{'demo.setup.pick_demo': 'yard', 'demo.setup.ready_to_build': 'start',
                                                'demo.scope.build_from': 'dashboard', 'demo.save.where_to_keep': 'local'})
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.ask.ready'
        kit.job.save_job(self.folder, job)
        with self.assertRaises(kit.flow.FlowError) as refused:
            kit.questions.get_question(self.folder, 'demo.scope.build_from')
        self.assertEqual(refused.exception.next, {'kind': 'question', 'run': 'demo.ask.ready'})
        self.assertIn('question get demo.ask.ready', str(refused.exception))
        spec = importlib.util.spec_from_file_location('toolkit_cli', TOOLKIT / 'scripts' / 'toolkit.py')
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['--folder', str(self.folder), 'question', 'get', 'demo.scope.build_from'])
        result = json.loads(out.getvalue())
        self.assertEqual((result['status'], result['next']), ('refused', {'kind': 'question', 'run': 'demo.ask.ready'}))

    def test_a_rule_change_in_their_words_ends_on_the_next_question(self):
        # demo-off-script (2026-12-03), turn 11: the edits' string `next` ended the turn on the model's own summary.
        self.at(['sources', 'test', 'save', 'ask'], **{'demo.setup.pick_demo': 'yard', 'demo.save.where_to_keep': 'local'})
        own = kit.questions.choose(self.folder, 'demo.rule.pick_change.own')
        self.assertEqual(own['next']['kind'], 'wait')
        self.assertEqual(own['next']['then']['then'], {'kind': 'question', 'run': 'demo.ask.after_answer'})
        out = self.edited()
        self.assertEqual((out['next']['kind'], out['next']['run']), ('question', 'demo.ask.after_answer'))
        self.assertIn('show_first', out['next']['say'])
        job = kit.job.load_job(self.folder)
        job['picks'].update({'demo.save.where_to_keep': 'atlan', 'demo.ask.after_answer': 'change_rule'})
        kit.job.save_job(self.folder, job)
        kit.questions.choose(self.folder, 'demo.rule.pick_change.proposed')
        self.assertEqual(self.edited()['next']['run'], 'demo.rule.save_to_trident', 'saved to Atlan Trident: its own card')

    def edited(self):
        """`metrics edit` in this job's folder, the change itself stubbed: its printed result."""
        import contextlib
        import io
        out = io.StringIO()
        (self.folder / 'request.json').write_text('{}')
        with mock.patch.object(kit.metrics, 'Project'), mock.patch.object(kit.metrics, 'layout'), \
                mock.patch.object(kit.metrics, 'edit_metric', return_value={'status': 'ok', 'next': kit.metrics.DONE}), \
                contextlib.redirect_stdout(out):
            kit.metrics.edit('run', str(self.folder / 'request.json'), self.folder)
        return json.loads(out.getvalue())

    def test_a_fixs_edit_card_shows_the_missed_question_and_asks_for_a_judgement_when_nothing_moved(self):
        # Audit #6, the walk on Fixit (2026-12-03): the fix's edit card showed the metric's total before and after,
        # "31% → 31%", for a miss the total never showed (per crew member), with the rule words the model wrote. With
        # --evals and --misses the card names the missed question, its known answer and the agent's last answer, and
        # "on the next test"; the arrow only where a computed field changed; and when no number moved, a judgement.
        import contextlib
        import io
        import side_view
        ev = self.folder / 'ev'
        (ev / 'work').mkdir(parents=True)
        (ev / 'work' / 'spec.json').write_text(json.dumps({'records': [{'id': 'm1', 'question': 'What did labour cost?'},
                                                                      {'id': 'm2', 'question': 'How busy were the crews?'}]}))
        (ev / 'eval' / 'gold').mkdir(parents=True)
        (ev / 'eval' / 'gold' / 'm2.json').write_text(json.dumps({'rows': [['Crew A', 0.8]]}))
        (ev / 'hillclimb' / 'baseline' / 'answers').mkdir(parents=True)
        (ev / 'hillclimb' / 'baseline' / 'answers' / 'm2_rep0.json').write_text(json.dumps({'answer': 'Crews were 61% busy.'}))
        words = kit.metrics.missed_words(ev, ['m2'])
        self.assertEqual(words, {'before': 'Question 2, "How busy were the crews?": known answer Crew A, 0.8; your agent '
                                           'answered Crews were 61% busy.', 'after': 'On the next test.'})
        drawn = []
        with mock.patch.object(side_view, 'show_card', side_effect=lambda run, kind, data: drawn.append(data) or ''), \
                mock.patch.object(kit.metrics, '_checked', return_value=0.31):
            kit.metrics._edit_card(mock.Mock(root=self.folder), 'metric', {'name': 'util'}, words, {}, 0.31, computed=False)
        self.assertEqual(drawn[0]['values'], [['util', '', '']], 'no arrow where no computed field changed')
        self.at(['sources', 'test', 'save', 'ask'], **{'demo.setup.pick_demo': 'yard'})
        (self.folder / 'request.json').write_text('{"name": "util", "changes": [{"path": "description", "value": "x"}]}')
        sent = []

        def run(computed, checked):
            out = io.StringIO()
            with mock.patch.object(kit.metrics, 'Project'), mock.patch.object(kit.metrics, 'layout'), \
                    mock.patch.object(kit.metrics, 'edit_metric', side_effect=lambda r, req: sent.append(req) or {
                        'status': 'ok', 'next': kit.metrics.DONE, 'computed': computed, 'checked': checked}), \
                    contextlib.redirect_stdout(out):
                kit.metrics.edit('run', str(self.folder / 'request.json'), self.folder, str(ev), 'm2')
            return json.loads(out.getvalue())
        judged = run(False, [0.31, 0.31])
        self.assertEqual(judged['next']['kind'], 'judgement')
        self.assertIn('apply the next picked fix', judged['next']['then']['say'])
        self.assertIn('question get demo.check.pick_fixes', judged['next']['say'])
        self.assertEqual(sent[0]['before'], words['before'])
        self.assertEqual(run(True, [0.31, 0.31])['next']['kind'], 'judgement', 'a computed change that moved nothing')
        moved = run(True, [0.31, 0.27])['next']
        self.assertNotEqual(moved.get('kind') if isinstance(moved, dict) else moved, 'judgement')

    def test_an_answer_on_the_edit_card_is_cut_at_a_word_with_an_ellipsis(self):
        # Codex improve loop at aa79bcd8 (2026-12-04), turn 10: the edit card's "your agent answered" was cut at 160
        # characters mid-word: "... (including venue facili." and "... test ve.".
        answer = ('Monthly fee take rate, calculated as service, demand, processing and delivery fees divided by total '
                  'primary ticket payments (including venue facility fees and order fees), month by month.')
        cut = kit.metrics.clipped(answer)
        self.assertTrue(cut.endswith('…'), cut)
        self.assertLessEqual(len(cut), 161)
        self.assertTrue(answer.startswith(cut[:-1]), 'cut, never reworded')
        self.assertIn(answer[len(cut) - 1], ' ,', 'cut where a word ends')
        self.assertEqual(kit.metrics.clipped('Two jobs lost money.'), 'Two jobs lost money')

    def test_the_checks_items_read_a_closed_check_from_its_folder(self):
        # Validation of aa79bcd8 (2026-12-04): flow_items read `pos.get('confirmed')` after a branch that allowed no
        # position. Outside an open check the position is {}, and the items' statuses come from the check's folder.
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        ev = self.folder / 'ev'
        (ev / 'work').mkdir(parents=True)
        (ev / 'work' / 'spec.json').write_text('{}')
        for position in (None, {}):
            with self.subTest(position=position), \
                    mock.patch.object(kit.job, 'check_position', return_value=position), \
                    mock.patch.object(kit.job, 'check_folder', return_value=ev), \
                    mock.patch.object(kit.job, 'scored_runs', return_value=[(1.0, 1)]):
                items = {i['id']: i['status'] for i in kit.job.flow_items(job, 'check', {})}
            self.assertEqual(items['check_questions'], 'completed')
            self.assertEqual(items['check_score'], 'completed', 'one full run in the folder: scored')

    def test_a_fixs_refused_edit_names_the_way_on(self):
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03), turn 10: `metrics edit` returned blocked, "The new rule
        # failed its test, so the old rule stays", with no way on, and the model sent the same edit again.
        import contextlib
        import io
        self.at(['sources', 'test', 'save', 'ask'], **{'demo.setup.pick_demo': 'yard'})
        (self.folder / 'request.json').write_text('{"name": "util", "changes": [{"path": "description", "value": "x"}]}')
        out = io.StringIO()
        with mock.patch.object(kit.metrics, 'Project'), mock.patch.object(kit.metrics, 'layout'), \
                mock.patch.object(kit.metrics, 'edit_metric', side_effect=ProjectError('The new rule failed its test')), \
                contextlib.redirect_stdout(out):
            code = kit.metrics.edit('run', str(self.folder / 'request.json'), self.folder, str(self.folder / 'ev'), 'm2')
        got = json.loads(out.getvalue())
        self.assertEqual((code, got['status']), (2, 'blocked'))
        say = got['next']['say']
        for way in ('Revise this fix', 'ACC fixes', 'next picked fix', 'question get demo.check.pick_fixes'):
            self.assertIn(way, say)

    def test_a_fix_whose_new_rule_fails_its_test_is_refused_before_its_card_offers_it(self):
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03): a fix's example grouped by a dimension the metric does not
        # declare; the fixes card offered it, and `metrics edit` refused it once picked.
        from context_contracts import METRIC_SPEC
        metric = {'name': 'Net Revenue', 'display_name': 'Net Revenue', 'description': 'Revenue after refunds.',
                  'definition': {'spec_version': METRIC_SPEC, 'version': 1, 'dialect': 'sqlite',
                                 'formula': 'SUM(S.ORDERS.AMOUNT)', 'aggregation': {'type': 'sum'},
                                 'output': {'alias': 'net_revenue', 'datatype': 'decimal'},
                                 'source': {'entity': 'S.ORDERS', 'alias': 'orders', 'table': 'S.ORDERS'},
                                 'dimensions': [{'name': 'Region', 'kind': 'categorical', 'sql': 'S.ORDERS.REGION',
                                                 'datatype': 'string'}]}}
        fix = {'misses': ['q1'], 'why': 'Monthly', 'metric': 'Net Revenue', 'rule_now': 'one total', 'rule_proposed': 'by month'}
        fixes = self.folder / 'fixes.json'

        def check(example):
            fixes.write_text(json.dumps([{**fix, 'changes': [{'path': 'examples', 'value': [example]}]}]))
            with mock.patch.object(kit.metrics, 'Project'), mock.patch.object(kit.metrics, 'layout'), \
                    mock.patch.object(kit.metrics, '_context', return_value=([metric], [])):
                kit.metrics.check_fixes('run', fixes, 'demo.check.pick_fixes')
        with self.assertRaises(kit.flow.FlowError) as refused:
            check({'source': 'past-query', 'sql': 'SELECT 1', 'group_by': ['Order Month']})
        self.assertIn("Fix 1 would fail its test on Net Revenue", str(refused.exception))
        self.assertIn("'Order Month', which is not a declared dimension", str(refused.exception))
        self.assertIn('ACC fixes', refused.exception.next['say'])
        self.assertIn('question get demo.check.pick_fixes', refused.exception.next['say'])
        check({'source': 'past-query', 'sql': 'SELECT 1', 'group_by': ['Region']})   # a declared dimension: offered

    def test_acc_fixes_refuses_a_fix_that_would_fail_its_test_so_the_card_is_never_refused(self):
        # Codex final round 5, PR 270 at 7592ae64 (2026-12-03), turn 9: `ACC fixes` wrote a fix whose example had no
        # `source`; only the fixes card refused it ("the toolkit refused the expected card"). The check runs where the
        # fixes are written, against the run's metrics, and names the fix and the error.
        sys.path.insert(0, str(SKILL.parent / 'accuracy-check' / 'scripts'))
        import accuracy
        import argparse
        from context_contracts import METRIC_SPEC
        project = self.folder / 'proj'
        run = project / '.atlan-analytics' / 'run_a'
        ev = project / '.atlan-analytics' / 'evals' / 'run_a'
        (run / 'context').mkdir(parents=True)
        (ev / 'eval').mkdir(parents=True)
        (ev / 'eval' / 'cases.jsonl').write_text('{"case_id": "q1"}\n')
        metric = {'name': 'Net Revenue', 'display_name': 'Net Revenue', 'description': 'Revenue after refunds.',
                  'definition': {'spec_version': METRIC_SPEC, 'version': 1, 'dialect': 'sqlite',
                                 'formula': 'SUM(S.ORDERS.AMOUNT)', 'aggregation': {'type': 'sum'},
                                 'output': {'alias': 'net_revenue', 'datatype': 'decimal'},
                                 'source': {'entity': 'S.ORDERS', 'alias': 'orders', 'table': 'S.ORDERS'}}}
        (run / 'context' / 'metrics.json').write_text(json.dumps([metric]))
        fix = {'misses': ['q1'], 'why': 'Monthly', 'metric': 'Net Revenue', 'rule_now': 'one total', 'rule_proposed': 'by month'}
        given = self.folder / 'proposed.json'

        def write(example):
            given.write_text(json.dumps([{**fix, 'changes': [{'path': 'examples', 'value': [example]}]}]))
            with mock.patch.object(accuracy, 'job_here', return_value=None), \
                    mock.patch.object(accuracy, 'score_cards_fixes', return_value=None), \
                    mock.patch('check.job_of', return_value={'run_dir': str(run)}):
                return accuracy.cmd_fixes(argparse.Namespace(evals=str(ev), file=str(given), workspace=None))
        with self.assertRaises(accuracy.Blocked) as refused:
            write({'sql': 'SELECT 1', 'source': 'accuracy-check', 'group_by': ['Order Month']})
        self.assertIn("Fix 1 would fail its test on Net Revenue: definition.examples[0].group_by names 'Order Month'",
                      str(refused.exception))
        # Walk at 75db274a (2026-12-04): the refusal names the dimensions the metric declares, the way on
        self.assertIn('(this metric declares: none)', str(refused.exception))
        self.assertIn('write the fixes again', str(refused.exception))
        self.assertFalse((ev / 'fixes.json').exists())   # nothing written, so no card offers it
        # The same walk: an example with no source was refused, and the model had to make one up. It is the check's own.
        self.assertEqual(write({'sql': 'SELECT 1'})['status'], 'ok')
        self.assertEqual(json.loads((ev / 'fixes.json').read_text())[0]['changes'][0]['value'][0]['source'],
                         'accuracy_check:run_a')

    def test_acc_fixes_refuses_a_new_metric_and_a_metric_the_run_does_not_have(self):
        # Codex final round 5, PR 270 at 7592ae64 (2026-12-03), turn 10: the fixes card offered "I change Fee Take Rate",
        # a `new_metric` fix; nothing applies one, and `metrics edit` refused it: "Select a metric or saved query in this
        # run by name". Both are refused where the fixes are written, naming the run's metrics as the way on.
        from context_contracts import fix_problem
        metrics = [{'name': 'Gross Sales', 'display_name': 'Gross Sales'}]
        queries = [{'name': 'sales-by-month'}]
        fix = {'misses': ['q1'], 'why': 'w', 'rule_now': 'a', 'rule_proposed': 'b', 'changes': []}
        n, why = fix_problem([{**fix, 'kind': 'new_metric', 'metric': 'Fee Take Rate'}], metrics, queries)
        self.assertEqual(n, 1)
        self.assertIn('nothing applies a new metric', why)
        self.assertIn('in its examples with the SQL that answers it', why)
        self.assertIn('The run has: Gross Sales.', why, 'metrics only (walk at 75db274a): a saved query is no fix target to offer')
        self.assertIn('nothing applies a new metric', fix_problem([{**fix, 'kind': 'new_metric'}], None)[1])   # no run: still
        n, why = fix_problem([{**fix, 'kind': 'metric', 'metric': 'Gross Sales'},
                              {**fix, 'kind': 'metric', 'metric': 'Fee Take Rate'}], metrics, queries)
        self.assertEqual((n, why), (2, 'Fix 2 changes Fee Take Rate, which the run does not have: name one of Gross Sales.'))
        self.assertIsNone(fix_problem([{**fix, 'kind': 'metric', 'metric': 'sales-by-month'}], metrics, queries))

    def test_the_fixes_card_is_composed_in_code(self):
        sys.path.insert(0, str(SKILL.parent / 'accuracy-check' / 'scripts'))
        import accuracy
        ask = accuracy.fixes_ask([
            {'kind': 'metric', 'metric': 'Net revenue', 'misses': [3], 'why': 'Refunds counted.', 'rule_now': 'all orders',
             'rule_proposed': 'refunds come off'},
            {'kind': 'redraft', 'misses': [5], 'why': 'Names a relative period.'}])
        self.assertEqual([o['label'] for o in ask['options']],
                         ['Fix 1: Net revenue (Recommended)', 'Reword question 5', 'Keep the score'])
        self.assertEqual(ask['question'], 'Which fixes should I apply?')

    def test_the_score_workspace_card_takes_its_wording_from_the_flow_and_its_options_from_the_list(self):
        # Desktop session, PR 270 at 102baf7b: the workspace question is a fixed card; CHECK workspaces gives its options
        sys.path.insert(0, str(SKILL.parent / 'accuracy-check' / 'scripts'))
        import check
        flow = json.loads((SKILL / 'flow.json').read_text())
        import argparse
        listed = {'items': [{'id': 'workspace_o', 'kind': 'default', 'display_name': 'All', 'org_wide': True},
                            {'id': 'workspace_t', 'kind': 'default', 'display_name': 'Team space', 'can_manage': True},
                            {'id': 'workspace_p', 'kind': 'user_default', 'display_name': 'Mine'}]}
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps(listed))
        try:
            got = check.cmd_workspaces(argparse.Namespace(source='-'))
        finally:
            sys.stdin = old
        self.assertEqual(got['question'], flow['questions']['demo.check.score_workspace']['question'])
        self.assertEqual([o['label'] for o in got['options']], ['Your personal workspace', 'Share with Team space',
                                                                'Keep it on this machine'])
        self.assertEqual(got['workspaces'], ['workspace_p', 'workspace_t'])
        self.assertIn('only you', got['options'][0]['description'])
        self.assertIn('Everyone with access', got['options'][1]['description'])
        self.set_card()
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.after_score'
        kit.job.save_job(self.folder, job)
        review = kit.questions.choose(self.folder, 'demo.check.after_score.save_score')
        self.assertEqual((review['next']['kind'], review['next']['run']), ('question', 'demo.check.score_workspace'))
        options = self.folder / 'options.json'
        options.write_text(json.dumps(got))
        card = kit.questions.get_question(self.folder, 'demo.check.score_workspace', options=str(options))
        self.assertNotIn('default', card)
        self.assertEqual(card['ask_native']['question'], got['question'])
        self.assertIn(got['question'], card['print'])
        self.assertEqual(card['ask_native']['options'], got['options'])
        chosen = kit.questions.choose(self.folder, card['options'][1]['id'])
        self.assertEqual((chosen['next']['kind'], chosen['next']['run']), ('skill', 'accuracy-check'))
        self.assertIn("explicit choice", chosen['next']['say'])

    def test_the_workspace_card_keeps_a_way_back_and_a_pick_needs_its_card_open(self):
        # Audit #11 (2026-12-03): the workspace card offered only workspaces, so "Save this score" could not be undone;
        # and `question choose` recorded a pick of a card that was never asked, moving the job past the open one.
        self.set_card()
        with self.assertRaisesRegex(kit.flow.FlowError, 'Not now: demo.save.where_to_keep is not open'):
            kit.questions.choose(self.folder, 'demo.save.where_to_keep.local')
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.score_workspace'
        kit.job.save_job(self.folder, job)
        listed = self.folder / 'ws.json'
        listed.write_text(json.dumps({'options': [
            {'label': 'Your personal workspace', 'description': 'Send these results for only you to see.'},
            {'label': 'Keep it on this machine', 'description': 'Send nothing to Atlan Trident.'}]}))
        card = kit.questions.get_question(self.folder, 'demo.check.score_workspace', options=str(listed))
        self.assertIn('generated SQL', card['ask_native']['question'])
        self.assertEqual([o['id'] for o in card['options']],
                         ['demo.check.score_workspace.personal', 'demo.check.score_workspace.keep_local'])
        kept = kit.questions.choose(self.folder, 'demo.check.score_workspace.keep_local')
        self.assertEqual((kept['next']['kind'], kept['next']['run']), ('question', 'demo.ask.after_answer'))

    def test_the_score_and_the_set_carry_their_fixed_copy(self):
        # PR 270 review: the reply line and the set's chat message were prose in the demo's accuracy.md.
        sys.path.insert(0, str(SKILL.parent / 'accuracy-check' / 'scripts'))
        import accuracy
        import check
        self.assertEqual(accuracy.reply_line(0), '')
        self.assertTrue(accuracy.reply_line(1).startswith('1 still wrong. Reply "fix"'))
        self.assertIn('behind each miss', accuracy.reply_line(3))
        message = check.show_message(4, '| # | Question |')
        self.assertTrue(message.startswith('4 questions to test your agent on.'))
        self.assertIn('| # | Question |', message)
        self.assertTrue(check.show_message(1, 't').startswith('1 question to test'))

    def test_the_task_list_is_worded_as_the_flow_has_it(self):
        flow = json.loads((SKILL / 'flow.json').read_text())
        job = {'_flow': flow}
        item = lambda i, c: kit.job.worded(job, {'id': i, 'content': c}, [])  # noqa: E731
        self.assertEqual(item('sources', 'Load the demo data: 10 tables'), 'Load the demo data: 10 tables')
        self.assertEqual(item('write', 'Add detailed information to 4 metrics'), 'Add detailed information to 4 metrics')
        self.assertEqual(item('scope', 'Pick what to build from'), 'Choose what to build your agent from')
        flow['tasks']['demo.task.oops'] = {'text': 'Merge', 'match': 'Split'}
        self.assertIn('match must be the start of its text', ' '.join(kit.flow.check_flow(flow)))

    def test_the_checks_items_come_from_the_flow_with_statuses_from_its_folder(self):
        # Audit #13 (2026-12-03): in the check the toolkit's tracker listed nothing (the run's checklist holds the build's
        # items only), and accuracy-check carried its own copy of the wording. The items are the flow's, each status
        # from what completes it: a pick, or its command's mark in the check's folder.
        run = self.folder / '.atlan-analytics' / 'run_x'
        run.mkdir(parents=True)
        self.set_card()
        job = kit.job.load_job(self.folder)
        job['run_dir'] = str(run)
        kit.job.save_job(self.folder, job)
        listed = {'checklist': [{'id': 'ask', 'content': '', 'status': 'completed'}]}
        status = lambda: [(x['content'], x['status']) for x in kit.job.state(self.folder)['tracker']]  # noqa: E731
        ev = self.folder / '.atlan-analytics' / 'evals' / 'run_x'
        with mock.patch.object(kit.job, 'project', return_value=listed):
            self.assertEqual(status(), [('Check your test questions', 'in_progress'),
                                        ('Run your agent on each question', 'pending'), ('Score the answers', 'pending')])
            (ev / 'work').mkdir(parents=True)
            (ev / 'work' / 'spec.json').write_text(json.dumps({'records': [{'id': 'a'}, {'id': 'b'}]}))
            # Validation of PR 270 at bfa8f098 (2026-12-03): before Test, the run is not in progress.
            self.assertEqual([s for _, s in status()], ['completed', 'pending', 'pending'])
            (ev / 'work' / 'confirmed.json').write_text('{}')
            self.assertEqual([s for _, s in status()], ['completed', 'in_progress', 'pending'])
            (ev / 'hillclimb' / 'baseline').mkdir(parents=True)
            (ev / 'hillclimb' / 'baseline' / 'results.jsonl').write_text('{"prompt_id": "a"}\n')
            self.assertEqual([s for _, s in status()], ['completed', 'in_progress', 'pending'],
                             'one question of two scored: the run is not done')
            (ev / 'hillclimb' / 'baseline' / 'results.jsonl').write_text('{"prompt_id": "a"}\n{"prompt_id": "b"}\n')
            self.assertEqual([s for _, s in status()], ['completed', 'completed', 'completed'])
            (ev / 'fixes.json').write_text('[]')
            self.assertEqual(status()[3:], [('Find what to fix', 'completed'), ('Apply the fix', 'pending'),
                                            ('Test again', 'pending')], 'Apply waits for the pick')
            job = kit.job.load_job(self.folder)
            job['picks']['demo.check.pick_fixes'] = '1'
            job.setdefault('picked_at', {})['demo.check.pick_fixes'] = __import__('time').time() + 1
            kit.job.save_job(self.folder, job)
            self.assertEqual(status()[4][1], 'in_progress')
            # Codex final round 5, PR 270 at 7592ae64 (2026-12-03), turn 10: a fix refused at its edit was revised through
            # ACC fixes after the pick; fixes.json, newer than the pick, took the pick back ("Apply the fix" pending)
            picked_at = job['picked_at']['demo.check.pick_fixes']
            os.utime(ev / 'fixes.json', (picked_at + 5, picked_at + 5))
            self.assertEqual(status()[4][1], 'in_progress', 'the pick holds for its round until the next score')
            (ev / 'hillclimb' / 'v1').mkdir()
            (ev / 'hillclimb' / 'v1' / 'results.jsonl').write_text('{"prompt_id": "a"}\n{"prompt_id": "b"}\n')
            self.assertEqual({s for _, s in status()}, {'completed'})
            # Turn 11: "I'm done" at the card after the score closed the check, and the fix's items fell back to pending
            job = kit.job.load_job(self.folder)
            job['picks']['demo.check.after_score'] = 'done'
            job['picked_at']['demo.check.after_score'] = picked_at + 10
            kit.job.save_job(self.folder, job)
            self.assertEqual({s for _, s in status()}, {'completed'}, 'a closed check keeps what it completed')

    def test_a_resumed_job_lands_where_the_check_stopped(self):
        # Audit #14, the walk on Fixit (2026-12-03): a session resumed mid-check landed on the card after an answer; the
        # set's run, or the fixes written and never picked, were lost. job start reads the check's folder.
        run = self.folder / '.atlan-analytics' / 'run_x'
        run.mkdir(parents=True)
        self.set_card()
        job = kit.job.load_job(self.folder)
        job['run_dir'] = str(run)
        kit.job.save_job(self.folder, job)
        ev = self.folder / '.atlan-analytics' / 'evals' / 'run_x'
        (ev / 'work').mkdir(parents=True)
        (ev / 'work' / 'spec.json').write_text(json.dumps({'records': [{'id': 'a'}, {'id': 'b'}]}))
        loaded = kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        self.assertEqual(loaded['next']['run'], 'demo.check.run_set', 'loaded, never said yes to: its card again')
        kit.questions.choose(self.folder, 'demo.check.run_set.test')
        (ev / 'work' / 'confirmed.json').write_text('{}')
        (ev / 'hillclimb' / 'baseline').mkdir(parents=True)
        (ev / 'hillclimb' / 'baseline' / 'results.jsonl').write_text('{"prompt_id": "a"}\n')
        resumed = kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        self.assertEqual((resumed['next']['kind'], resumed['next']['run']), ('skill', 'accuracy-check'))
        # A new session's helpers are gone: both passes start again (validation of PR 270 at bfa8f098, 2026-12-03, r40).
        self.assertIn('EVAL todo', resumed['next']['say'])
        self.assertIn('both passes', resumed['next']['say'])
        (ev / 'hillclimb' / 'baseline' / 'results.jsonl').write_text('{"prompt_id": "a"}\n{"prompt_id": "b"}\n')
        (ev / 'fixes.json').write_text('[]')
        (ev / 'fixes-ask.json').write_text(json.dumps({'question': 'Which fixes should I apply?', 'text': 'Miss 2: a rule.',
            'options': [{'label': 'Fix 1: Margin (Recommended)', 'description': 'x'}, {'label': 'Keep the score', 'description': 'y'}]}))
        resumed = kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        self.assertEqual((resumed['next']['run'], kit.job.load_job(self.folder)['expect']),
                         ('demo.check.pick_fixes', 'demo.check.pick_fixes'))
        self.assertIn(str(ev / 'fixes-ask.json'), resumed['next']['say'])
        card = kit.questions.get_question(self.folder, 'demo.check.pick_fixes', options=str(ev / 'fixes-ask.json'))
        self.assertTrue(card['ask_native']['question'].endswith('Which one should I fix?'))
        kit.questions.choose(self.folder, 'demo.check.pick_fixes.keep')
        self.assertNotEqual(kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')['next'].get('run'),
                            'demo.check.pick_fixes', 'once picked, the fixes card is not asked again')

    def test_inside_a_check_the_state_names_the_checks_step_and_a_skip_is_kept(self):
        # Validation of PR 270 at bfa8f098 (2026-12-03): mid-check `job state` named demo.ask.after_answer (r53, r60) and
        # every check relay sends the model there; a resumed job after Skip asked the set's card again (r30); a resumed
        # session was told only which task items changed, with no list of its own.
        run = self.folder / '.atlan-analytics' / 'run_x'
        run.mkdir(parents=True)
        self.set_card()
        job = kit.job.load_job(self.folder)
        job.update(run_dir=str(run), tasks_kept=True, tasks_kept_recorded=True)
        kit.job.save_job(self.folder, job)
        ev = self.folder / '.atlan-analytics' / 'evals' / 'run_x'
        (ev / 'work').mkdir(parents=True)
        (ev / 'work' / 'spec.json').write_text(json.dumps({'records': [{'id': 'a'}, {'id': 'b'}]}))
        tested = kit.questions.choose(self.folder, 'demo.check.run_set.test')
        self.assertEqual([x['status'] for x in tested['state']['tracker']], ['completed', 'in_progress', 'pending'],
                         'after Test the run is in progress')
        (ev / 'work' / 'confirmed.json').write_text('{}')
        st = kit.job.state(self.folder)
        self.assertIsNone(st['next_question'], 'no card while the set runs')
        moved = kit.job.next_move(kit.job.load_job(self.folder), st)
        self.assertEqual((moved['kind'], moved['run']), ('skill', 'accuracy-check'))
        self.assertNotIn('demo.ask.after_answer', json.dumps(moved))
        resumed = kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        self.assertIn('A new session: put the whole tracker', resumed['state']['tasks'])
        # A card open when the session ended (the score's) is where a resumed job lands.
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.score'
        kit.job.save_job(self.folder, job)
        self.assertEqual(kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')['next']['run'], 'demo.check.score')
        job = kit.job.load_job(self.folder)
        job.pop('expect')
        kit.job.save_job(self.folder, job)
        # Skip for now on a second load: marked in its folder, so a resumed job goes on to the card after an answer.
        (ev / 'work' / 'confirmed.json').unlink()
        job = kit.job.load_job(self.folder)
        job['expect'] = 'demo.check.run_set'
        kit.job.save_job(self.folder, job)
        kit.questions.choose(self.folder, 'demo.check.run_set.skip')
        self.assertTrue((ev / 'work' / 'skipped.json').is_file())
        self.assertEqual(kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')['next']['run'],
                         'demo.ask.after_answer')

    def test_the_check_move_names_check_start_whole(self):
        # Desktop session, PR 270 at 2c94a2a9 (2026-12-04 19:41:48): the move said "--questions 8 to CHECK start", and
        # `check.py start --questions 8` failed "the following arguments are required: --project". A command a move names
        # is given whole, with the job's folder and run filled in, as the `toolkit` field is.
        run = self.folder / '.atlan-analytics' / 'run_x'
        run.mkdir(parents=True)
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job.update(dataset='yard', run_dir=str(run), tasks_kept_recorded=True, tasks_kept=False,
                   expect='demo.ask.after_answer')
        job['picks']['demo.setup.ready_to_build'] = 'start'
        kit.job.save_job(self.folder, job)
        with mock.patch.object(kit.job, 'project', return_value={}), \
                mock.patch.object(kit.questions, 'project', return_value={}):
            say = kit.questions.choose(self.folder, 'demo.ask.after_answer.check')['next']['say']
        folder = str(self.folder.resolve())
        self.assertIn(f'CHECK start --project "{folder}" --run "{run}" --questions 8', say)
        self.assertNotRegex(say, r'\{(?:folder|run)\}', 'every placeholder filled')

    def test_a_new_phase_replaces_the_task_list(self):
        # Desktop session, PR 270 at 1d64d777 (2026-12-03): the check's three items were appended under the build's eight,
        # "Ask your agent a question" still in progress. The owner's decision: a new phase replaces the list.
        build = ['sources', 'scope', 'draft', 'merge', 'write', 'test', 'save', 'ask']
        listed = {'checklist': [{'id': k, 'content': '', 'status': 'in_progress' if k == 'ask' else 'completed'} for k in build]}
        (self.folder / 'run').mkdir()
        kit.job.start(self.folder, SKILL / 'flow.json', SKILL / 'assets')
        job = kit.job.load_job(self.folder)
        job.update(dataset='yard', run_dir=str(self.folder / 'run'), tasks_kept_recorded=True, tasks_kept=True)
        job['picks']['demo.setup.ready_to_build'] = 'start'
        job['expect'] = 'demo.ask.after_answer'
        kit.job.save_job(self.folder, job)
        with mock.patch.object(kit.job, 'project', return_value=listed), \
                mock.patch.object(kit.questions, 'project', return_value={}):
            st = kit.job.state(self.folder)
            self.assertEqual(st['phase'], 'build')
            self.assertEqual([t['id'] for t in st['tracker']], build)
            picked = kit.questions.choose(self.folder, 'demo.ask.after_answer.check')
            st = picked['state']
            check_items = ['check_questions', 'check_run', 'check_score']
            self.assertEqual((st['phase'], [x['id'] for x in st['tracker']]), ('check', check_items),
                             'the build\'s items are not the check\'s')
            self.assertIn('now holds only the tracker\'s items', st['tasks'])
            self.assertIn('remove every other item', st['tasks'])
            self.assertIn(kit.job.TRACKER_ONLY, st['tasks'])
            self.assertTrue(picked['relay'].startswith('Before anything else: The task list now holds only'))
            # Back at the demo's cards after the check: the build's items are never handed over again.
            back = kit.job.state(self.folder)
            self.assertEqual((back['phase'], [x['id'] for x in back['tracker']]), ('check', check_items))
            self.assertNotIn('tasks', back)
        flow = json.loads((SKILL / 'flow.json').read_text())
        flow['tasks']['demo.task.ask']['phase'] = 'wrap'
        del flow['tasks']['demo.task.save']['phase']
        problems = ' '.join(kit.flow.check_flow(flow))
        self.assertIn("demo.task.ask: phase 'wrap' is not one of stages.phases (build, check)", problems)
        self.assertIn('demo.task.save: phase None', problems)
        flow['stages']['phases']['check'] = 'checked:yes'
        self.assertIn("phase check: unknown condition 'checked:yes'", ' '.join(kit.flow.check_flow(flow)))

SCHEMAS = TOOLKIT / 'schemas'


def schema_errors(value, schema, root, where='$'):
    """The subset of JSON Schema the toolkit's schemas use, checked with the standard library only."""
    if '$ref' in schema:
        target = root
        for part in schema['$ref'].lstrip('#/').split('/'):
            target = target[part]
        return schema_errors(value, target, root, where)
    errors = []
    if 'oneOf' in schema:
        if sum(not schema_errors(value, s, root, where) for s in schema['oneOf']) != 1:
            errors.append(f'{where}: matches none of oneOf')
        return errors
    kind = schema.get('type')
    types = {'object': dict, 'array': list, 'string': str, 'integer': int, 'boolean': bool}
    if kind and not isinstance(value, types[kind]):
        return [f'{where}: not {kind}']
    if 'enum' in schema and value not in schema['enum']:
        errors.append(f'{where}: {value!r} not in {schema["enum"]}')
    if 'const' in schema and value != schema['const']:
        errors.append(f'{where}: {value!r} is not {schema["const"]!r}')
    if 'pattern' in schema and isinstance(value, str) and not re.search(schema['pattern'], value):
        errors.append(f'{where}: {value!r} does not match {schema["pattern"]}')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0):
            errors.append(f'{where}: fewer than {schema["minItems"]} items')
        for i, item in enumerate(value):
            errors += schema_errors(item, schema.get('items', {}), root, f'{where}[{i}]')
    if isinstance(value, dict):
        errors += [f'{where}: missing {k}' for k in schema.get('required', []) if k not in value]
        for key, item in value.items():
            if 'propertyNames' in schema:
                errors += schema_errors(key, schema['propertyNames'], root, f'{where} key {key}')
            if key in schema.get('properties', {}):
                errors += schema_errors(item, schema['properties'][key], root, f'{where}.{key}')
                continue
            matched = [s for p, s in schema.get('patternProperties', {}).items() if re.search(p, key)]
            for s in matched:
                errors += schema_errors(item, s, root, f'{where}.{key}')
            extra = schema.get('additionalProperties', True)
            if not matched and extra is False:
                errors.append(f'{where}: {key} is not in the schema')
            elif not matched and isinstance(extra, dict):
                errors += schema_errors(item, extra, root, f'{where}.{key}')
    return errors


class DataFormats(unittest.TestCase):
    """flow.json and each sample's demo.json follow the toolkit's schemas, and the schemas name
    exactly the conditions, moves, effects and sources the toolkit knows."""
    def schema(self, name):
        """The toolkit's one schema file: a flow at its root, a sample at $defs/sample."""
        return json.loads((SCHEMAS / 'toolkit.schema.json').read_text())

    def test_the_demo_flow_follows_the_flow_schema(self):
        schema = self.schema('flow')
        self.assertEqual(schema_errors(json.loads((SKILL / 'flow.json').read_text()), schema, schema), [])

    def test_the_flow_schema_wants_a_tasks_completer(self):
        schema = self.schema('flow')
        flow = json.loads((SKILL / 'flow.json').read_text())
        del flow['tasks']['demo.task.check_questions']['done_by']
        self.assertTrue(any('missing done_by' in e for e in schema_errors(flow, schema, schema)))

    def test_each_sample_follows_the_sample_schema(self):
        schema = {**self.schema('flow')['$defs']['sample'], '$defs': self.schema('flow')['$defs']}
        for manifest in sorted((SKILL / 'assets').glob('*/demo.json')):
            self.assertEqual(schema_errors(json.loads(manifest.read_text()), schema, schema), [], manifest.parent.name)

    def test_the_flow_schema_and_the_toolkit_know_the_same_names(self):
        d = self.schema('flow')['$defs']
        kinds = re.search(r'\(([^)]*)\)', d['condition']['pattern']).group(1).split('|')
        self.assertEqual(tuple(kinds), kit.flow.CONDITIONS)
        self.assertEqual(tuple(d['move']['properties']['kind']['enum']), kit.flow.NEXT_KINDS)
        self.assertEqual(tuple(d['option']['properties']['effect']['enum']), kit.flow.EFFECTS)
        self.assertEqual(tuple(d['question']['properties']['options_from']['enum']), kit.flow.OPTION_SOURCES)

    def test_a_task_names_its_phase_in_the_schema(self):
        schema = self.schema('flow')
        flow = json.loads((SKILL / 'flow.json').read_text())
        del flow['tasks']['demo.task.ask']['phase']
        flow['stages']['phases']['Check'] = 'job:x'
        errors = ' '.join(schema_errors(flow, schema, schema))
        self.assertIn('missing phase', errors)
        self.assertIn('Check', errors)

    def test_a_flow_with_a_field_the_schema_does_not_know_is_caught(self):
        schema = self.schema('flow')
        flow = json.loads((SKILL / 'flow.json').read_text())
        flow['questions']['demo.scope.build_from']['options'][0]['colour'] = 'red'
        self.assertTrue(any('colour is not in the schema' in e for e in schema_errors(flow, schema, schema)))
