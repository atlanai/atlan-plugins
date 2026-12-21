"""Exercise release decisions, repository history and writes without a network."""
from datetime import date
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

from tools import release

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = 'plugins/atlanai-analytics/'
ENGINE = 'python/analytics-engine/'
CONSTRAINTS = PLUGIN + 'skills/metrics-generation/modules/metrics/engine/constraints.txt'
PROJECT = PLUGIN + 'pyproject.toml'
PACKAGE = 'atlan-analytics-engine'


class Planning(unittest.TestCase):
    def next_version(self, current='1.2.9', tagged='1.2.9', changed=False, minor=False):
        facts = {'example': (current, tagged, changed, minor)}
        rows = release.plan_releases(facts, None)
        return rows[0]['version'] if rows else None

    def test_untagged(self):
        self.assertEqual(self.next_version(tagged=None), '1.2.9')

    def test_unchanged(self):
        self.assertIsNone(self.next_version())

    def test_patch(self):
        self.assertEqual(self.next_version(changed=True), '1.2.10')

    def test_reviewed_version(self):
        self.assertEqual(self.next_version(current='2.0.0'), '2.0.0')

    def test_regression(self):
        with self.assertRaisesRegex(ValueError, 'example'):
            self.next_version(current='1.2.8')

    def test_engine_includes_addon(self):
        for minor, expected in [(False, '1.2.10'), (True, '1.3.0')]:
            facts = {'analytics-agent': ('1.2.9', '1.2.9', False, minor),
                     'analytics-engine': ('1.0.0', '1.0.0', True, False)}
            rows = release.plan_releases(facts, 'analytics-agent')
            self.assertEqual({r['name']: r['version'] for r in rows},
                             {'analytics-agent': expected, 'analytics-engine': '1.0.1'})

    def test_indexes_both_missing(self):
        opener = Mock(side_effect=HTTPError('index', 404, 'missing', {}, None))
        self.assertEqual(release.published_versions(opener), {'pypi.org': set(), 'test.pypi.org': set()})
        self.assertEqual(opener.call_count, 2)

    def test_versions_taken_on_either_index(self):
        opener = Mock(side_effect=[io.BytesIO(b'{"releases":{"1.0.1":[]}}'),
                                   io.BytesIO(b'{"releases":{"1.0.2":[]}}')])
        found = release.published_versions(opener)
        self.assertEqual([c.args[0] for c in opener.call_args_list],
                         [f'https://{host}/pypi/{PACKAGE}/json' for host in ('pypi.org', 'test.pypi.org')])
        self.assertEqual(found, {'pypi.org': {'1.0.1'}, 'test.pypi.org': {'1.0.2'}})
        facts = {'analytics-engine': ('1.0.0', '1.0.0', True, False)}
        self.assertEqual(release.plan_releases(facts, None, {'1.0.1', '1.0.2'})[0]['version'], '1.0.3')

    def test_an_engine_version_main_already_carries_and_pypi_already_has_is_tagged_not_published(self):
        # A release commit landed, then tagging failed: the next run tags it and uploads nothing.
        facts = {'analytics-engine': ('1.0.1', '1.0.0', False, False), 'analytics-agent': ('1.2.12', '1.2.11', False, False)}
        rows = {r['name']: r for r in release.plan_releases(facts, 'analytics-agent', {'1.0.1'}, landed='1.0.1')}
        self.assertEqual((rows['analytics-engine']['version'], rows['analytics-engine'].get('published')), ('1.0.1', True))
        self.assertEqual(rows['analytics-agent']['version'], '1.2.12')

    def test_a_version_only_testpypi_has_or_main_does_not_pin_is_published_again(self):
        # A first release whose 1.0.0 is on TestPyPI only (third blind review of PR 357) goes to PyPI as 1.0.1.
        facts = {'analytics-engine': ('1.0.0', None, False, False)}
        row, = release.plan_releases(facts, None, {'1.0.0'}, landed=None)
        self.assertEqual((row['version'], row.get('published')), ('1.0.1', None))

    def test_a_retry_keeps_an_engine_that_was_already_published_out_of_the_lock(self):
        facts = {'analytics-engine': ('1.0.1', '1.0.0', False, False)}
        row, = release.plan_releases(facts, None, held_engine='1.0.1', held_published=True)
        self.assertTrue(row.get('published'))


class History(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write('plugin.toml', '[plugin]\nname="atlanai"\nversion = "0.5.71"\n'
                   '[[addons]]\nname="analytics-agent"\ndir="atlanai-analytics"\nversion = "1.2.11"\n'
                   '[[mods]]\nname="atlanai-mods"\nversion = "0.4.11"\n')
        self.write(ENGINE + 'pyproject.toml', '[project]\nversion = "1.0.0"\n')
        self.write(PROJECT, '[project]\ndependencies = [\n    "atlan-analytics-engine==1.0.0",\n]\n')
        self.write(CONSTRAINTS, 'atlan-analytics-engine==1.0.0\n')
        for folder in ('plugins/atlanai', PLUGIN):
            self.write(folder + '/skill', 'base')
        self.git('init', '-q')
        self.base = self.commit()
        for name, version in [('atlanai', '0.5.71'), ('analytics-agent', '1.2.11')]:
            self.git('tag', name + '--v' + version)
        self.git('tag', 'atlanai--v0.5.9')
        self.git('tag', 'analytics-engine-v1.0.0')
        self.api = Mock(side_effect=self.pr_api)
        self.events = []
        self.pr_sha = None
        self.merge_sha = None

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, text=True, capture_output=True, check=True).stdout.strip()

    def commit(self):
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')

    def pr_api(self, path, *args):
        self.assertIn('--paginate', args)
        if path.endswith('/pulls'):
            return [[{'number': 7, 'base': {'ref': 'main'}, 'merge_commit_sha': self.merge_sha or self.pr_sha,
                      'merged_at': '2026-01-02T00:00:00Z'}]
                    if self.pr_sha in path else []]
        self.assertTrue(path.endswith('/issues/7/events'))
        return [self.events[:1], self.events[1:]]

    def plan(self, previous=None):
        return release.make_plan('HEAD', git=self.git, gh=self.api,
                                   indexes=lambda: {}, previous=previous)

    def label(self, action, day):
        return {'event': action, 'created_at': f'2026-01-0{day}T00:00:00Z',
                'label': {'name': 'release: minor'}}

    def test_label_timing_and_paths(self):
        self.write('plugins/atlanai/skill', 'core')
        self.pr_sha = self.commit()
        self.write(PLUGIN + 'skill', 'addon')
        self.commit()
        for events, expected in [([self.label('labeled', 1)], '0.6.0'),
                                 ([self.label('labeled', 3)], '0.5.72'),
                                 ([self.label('labeled', 1), self.label('unlabeled', 2)], '0.5.72')]:
            with self.subTest(events=events):
                self.events = events
                versions = {r['name']: r['version'] for r in self.plan()['releases']}
                self.assertEqual(versions['atlanai'], expected)
                self.assertEqual(versions['analytics-agent'], '1.2.12')

    def test_reverted_change_needs_no_label_queries(self):
        self.write(PLUGIN + 'skill', 'temporary change')
        self.commit()
        self.write(PLUGIN + 'skill', 'base')
        self.commit()
        result = release.make_plan('HEAD', git=self.git, gh=Mock(side_effect=AssertionError('no release')))
        self.assertNotIn('analytics-agent', [r['name'] for r in result['releases']])

    def test_pr_merged_before_tag_cannot_promote_later_change(self):
        self.write('plugins/atlanai/skill', 'later change')
        self.pr_sha = self.commit()
        self.merge_sha = self.base
        self.events = [self.label('labeled', 1)]
        versions = {r['name']: r['version'] for r in self.plan()['releases']}
        self.assertEqual(versions['atlanai'], '0.5.72')

    def pending_engine(self):
        self.pr_sha = self.base
        self.write(ENGINE + 'source', 'one')
        self.commit()
        return self.plan()

    def test_retry_stops_on_changed_engine(self):
        plan = self.pending_engine()
        self.write(ENGINE + 'source', 'two')
        self.commit()
        with self.assertRaisesRegex(ValueError, 'engine changed on main after version 1.0.1 was published'):
            self.plan(previous=plan)

    def test_retry_includes_intervening_plugin_change(self):
        plan = self.pending_engine()
        self.write('plugins/atlanai/skill', 'new')
        self.pr_sha = self.commit()
        self.events = [self.label('labeled', 1)]
        result = release.make_plan('HEAD', git=self.git, gh=self.api, previous=plan,
                                     indexes=Mock(side_effect=AssertionError('already published')))
        self.assertEqual(result['head'], self.pr_sha)
        versions = {r['name']: r['version'] for r in result['releases']}
        self.assertEqual(versions['atlanai'], '0.6.0')
        self.assertEqual(versions['analytics-engine'], '1.0.1')

    def test_plugin_only_retry_leaves_unpublished_engine_for_its_build(self):
        self.write('plugins/atlanai/skill', 'core')
        self.pr_sha = self.commit()
        original = self.plan()
        self.write(ENGINE + 'source', 'needs a build')
        self.commit()
        rows = self.plan(previous=original)['releases']
        self.assertIn('atlanai', [r['name'] for r in rows])
        self.assertNotIn('analytics-engine', [r['name'] for r in rows])
        self.assertNotIn('analytics-agent', [r['name'] for r in rows])
        self.assertIn('analytics-engine', [r['name'] for r in self.plan()['releases']])

    def test_apply_preserves_bytes_and_runs_tools(self):
        rows = [{'name': n, 'version': v} for n, v in [('analytics-engine', '1.0.1'),
                ('atlanai', '0.5.72'), ('analytics-agent', '1.3.0'), ('atlanai-mods', '0.4.12')]]
        # The apply fixture uses the complete shipped TOML, including its nested tables and prose.
        real_manifest = (ROOT / 'plugin.toml').read_text()
        self.write('plugin.toml', real_manifest)
        expected_manifest = []
        table = name = None
        targets = {row['name']: row['version'] for row in rows}
        for line in real_manifest.splitlines(keepends=True):
            if line.startswith('['):
                table, name = line.strip(), None
            if table in ('[plugin]', '[[addons]]', '[[mods]]'):
                if line.startswith('name = '):
                    name = tomllib.loads(line)['name']
                if line.startswith('version = ') and name in targets:
                    line = re.sub(r'"[^"]+"', f'"{targets[name]}"', line, count=1)
            expected_manifest.append(line)
        paths = ['plugin.toml', ENGINE + 'pyproject.toml', PROJECT, CONSTRAINTS]
        before = {p: (self.root / p).read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
                  for p in paths}
        for path, data in before.items():
            (self.root / path).write_bytes(data)
        run = Mock()
        release.apply({'releases': rows}, self.root, run, engine_only=True)
        run.assert_not_called()
        for path in ['plugin.toml', PROJECT, CONSTRAINTS]:
            self.assertEqual((self.root / path).read_bytes(), before[path])
        release.apply({'releases': rows}, self.root, run, today=date(2026, 1, 4))
        for path in paths:
            expected = before[path]
            if path == 'plugin.toml':
                expected = ''.join(expected_manifest).replace('\n', '\r\n').encode()
            changes = {ENGINE + 'pyproject.toml': [('1.0.0', '1.0.1')]}
            for old, new in changes.get(path, []):
                expected = expected.replace(f'version = "{old}"'.encode(), f'version = "{new}"'.encode(), 1)
            if path in (PROJECT, CONSTRAINTS):
                expected = expected.replace(b'engine==1.0.0', b'engine==1.0.1')
            self.assertEqual((self.root / path).read_bytes(), expected, path)
        self.assertEqual([c.args[0] for c in run.call_args_list], [
            [sys.executable, 'tools/lock_metrics_runtime.py', '--exclude-newer', '2025-12-27',
             '--exclude-newer-package', PACKAGE + '=2026-01-04'], [sys.executable, 'tools/build.py']])

    def test_commit_uses_expected_head_and_only_changed_files(self):
        self.write('plugins/atlanai/skill', 'released')
        api = Mock(return_value={'data': {'createCommitOnBranch': {'commit': {'oid': 'def'}}}})
        plan = {'head': self.base, 'releases': [{'name': 'atlanai', 'version': '0.5.72'}]}
        sha = release.commit_plan(plan, 'example/repo', self.root, self.git, api)
        self.assertEqual(sha, 'def')
        data = api.call_args.kwargs['payload']['variables']['input']
        self.assertEqual(data['expectedHeadOid'], self.base)
        self.assertEqual(data['branch'], {'repositoryNameWithOwner': 'example/repo', 'branchName': 'main'})
        self.assertEqual(data['message'], {'headline': 'Release atlanai 0.5.72'})
        self.assertEqual(data['fileChanges'], {'additions': [{'path': 'plugins/atlanai/skill', 'contents': 'cmVsZWFzZWQ='}]})

    def test_commit_carries_new_and_deleted_files(self):
        self.write('plugins/atlanai/new-file', 'new')
        (self.root / PLUGIN / 'skill').unlink()
        api = Mock(return_value={'data': {'createCommitOnBranch': {'commit': {'oid': 'def'}}}})
        plan = {'head': self.base, 'releases': [{'name': 'atlanai', 'version': '0.5.72'}]}
        release.commit_plan(plan, 'example/repo', self.root, self.git, api)
        changes = api.call_args.kwargs['payload']['variables']['input']['fileChanges']
        self.assertEqual(changes['additions'], [{'path': 'plugins/atlanai/new-file', 'contents': 'bmV3'}])
        self.assertEqual(changes['deletions'], [{'path': PLUGIN + 'skill'}])

    def test_released_commit_plans_nothing_more(self):
        self.git('tag', 'atlanai-mods--v0.4.11')
        self.write('plugins/atlanai/skill', 'changed')
        self.commit()
        plan = release.make_plan('HEAD', git=self.git, gh=self.api, indexes=dict, labels=False)
        self.assertEqual([(r['name'], r['version']) for r in plan['releases']], [('atlanai', '0.5.72')])
        self.write('plugin.toml', (self.root / 'plugin.toml').read_text().replace('0.5.71', '0.5.72'))
        self.write('plugins/atlanai/manifest', '0.5.72')
        self.git('tag', 'atlanai--v0.5.72', self.commit())
        self.assertEqual(release.make_plan('HEAD', git=self.git, gh=self.api, indexes=dict)['releases'], [])

    def test_plan_without_an_engine_plans_the_plugins(self):
        self.git('tag', 'atlanai-mods--v0.4.11')
        (self.root / ENGINE / 'pyproject.toml').unlink()
        self.write('plugins/atlanai/skill', 'changed')
        self.commit()
        plan = release.make_plan('HEAD', git=self.git, gh=self.api, indexes=dict, labels=False)
        self.assertEqual([r['name'] for r in plan['releases']], ['atlanai'])

    def test_release_relocks_with_the_cutoff_the_reviewed_lock_records(self):
        # A contributor may lock with a cutoff up to seven days old; a release on the same day keeps it.
        self.write(PLUGIN + 'uv.lock', 'version = 1\n[options]\nexclude-newer = "2026-01-02T18:30:00Z"\n')
        rows = [{'name': 'analytics-engine', 'version': '1.0.1'}, {'name': 'analytics-agent', 'version': '1.2.12'}]
        run = Mock()
        release.apply({'releases': rows}, self.root, run, today=date(2026, 1, 9))
        self.assertEqual(run.call_args_list[0].args[0][2], '--keep-recorded-cutoff')

    def test_a_refused_lock_is_not_retried(self):
        rows = [{'name': 'analytics-engine', 'version': '1.0.1'}, {'name': 'analytics-agent', 'version': '1.2.12'}]
        run = Mock(side_effect=subprocess.CalledProcessError(2, 'lock'))
        with self.assertRaises(subprocess.CalledProcessError):
            release.apply({'releases': rows}, self.root, run, today=date(2026, 1, 4), sleep=Mock())
        self.assertEqual(run.call_count, 1)

    def test_lock_waits_for_a_just_published_engine(self):
        rows = [{'name': 'analytics-engine', 'version': '1.0.1'}, {'name': 'analytics-agent', 'version': '1.2.12'}]
        failures = [subprocess.CalledProcessError(1, 'uv lock')] * 2
        run = Mock(side_effect=failures + [None, None])
        sleep = Mock()
        release.apply({'releases': rows}, self.root, run, today=date(2026, 1, 4), sleep=sleep)
        self.assertEqual(run.call_count, 4)
        self.assertEqual(sleep.call_count, 2)
        run = Mock(side_effect=[subprocess.CalledProcessError(1, 'uv lock')] * 9)
        self.write(PROJECT, (self.root / PROJECT).read_text().replace('1.0.1', '1.0.0'))
        self.write(CONSTRAINTS, 'atlan-analytics-engine==1.0.0\n')
        with self.assertRaises(subprocess.CalledProcessError):
            release.apply({'releases': rows}, self.root, run, today=date(2026, 1, 4), sleep=Mock())
        self.assertEqual(run.call_count, release.LOCK_ATTEMPTS)

    def test_a_release_with_nothing_to_write_tags_the_head_without_a_commit(self):
        api = Mock()
        plan = {'head': self.base, 'releases': [{'name': 'atlanai', 'version': '0.5.71'}]}
        self.assertEqual(release.commit_plan(plan, 'example/repo', self.root, self.git, api), self.base)
        api.assert_not_called()

    def test_a_commit_that_landed_although_the_call_failed_counts(self):
        self.write('plugins/atlanai/skill', 'released')
        plan = {'head': self.base, 'releases': [{'name': 'atlanai', 'version': '0.5.72'}]}
        landed = {'sha': 'abc', 'parents': [{'sha': self.base}], 'commit': {'message': 'Release atlanai 0.5.72'}}
        api = Mock(side_effect=[subprocess.CalledProcessError(1, 'gh'), landed])
        self.assertEqual(release.commit_plan(plan, 'example/repo', self.root, self.git, api), 'abc')
        api = Mock(side_effect=[subprocess.CalledProcessError(1, 'gh'), {**landed, 'parents': [{'sha': 'other'}]}])
        with self.assertRaises(subprocess.CalledProcessError):
            release.commit_plan(plan, 'example/repo', self.root, self.git, api)

    def test_a_published_engine_is_not_relocked(self):
        rows = [{'name': 'analytics-engine', 'version': '1.0.1', 'published': True},
                {'name': 'analytics-agent', 'version': '1.2.12'}]
        run = Mock()
        release.apply({'releases': rows}, self.root, run, today=date(2026, 1, 4))
        self.assertEqual([c.args[0][1] for c in run.call_args_list], ['tools/build.py'])

    def test_check_pr_versions(self):
        for path, old, major in [('plugin.toml', '0.5.71', '1.0.0'), (ENGINE + 'pyproject.toml', '1.0.0', '2.0.0')]:
            original = (self.root / path).read_text()
            for version in (major, old, '1.1.0', '1.0.1'):
                self.write(path, original.replace(f'version = "{old}"', f'version = "{version}"'))
                self.write('counter', path + version)
                head = self.commit()
                with self.subTest(path=path, version=version):
                    if version in (old, major):
                        release.check_pr(self.base, head, self.git)
                    else:
                        with self.assertRaisesRegex(ValueError, 'Versions are set by the release workflow'):
                            release.check_pr(self.base, head, self.git)
            self.write(path, original)

    def test_check_pr_says_what_the_pull_request_releases(self):
        self.write('README.md', 'docs only')
        docs = self.commit()
        self.assertEqual(release.check_pr(self.base, docs, self.git),
                         ['This pull request releases nothing: it changes no plugin and not the engine.'])
        self.write(ENGINE + 'src/engine.py', 'changed')
        self.write('plugins/atlanai/skill', 'changed')
        self.assertEqual(release.check_pr(docs, self.commit(), self.git), [
            'analytics-agent: a patch release from 1.2.11 after merge, or minor with the label `release: minor`'
            ' (the engine pin changes)',
            'analytics-engine: a patch release from 1.0.0 after merge, or minor with the label `release: minor`',
            'atlanai: a patch release from 0.5.71 after merge, or minor with the label `release: minor`'])
        self.write('plugins/atlanai-mods/hooks', 'new')
        self.assertEqual(release.check_pr(self.git('rev-parse', 'HEAD'), self.commit(), self.git),
                         ['atlanai-mods: its first release, 0.4.11, after merge'])
        before = self.git('rev-parse', 'HEAD')
        self.write('plugin.toml', (self.root / 'plugin.toml').read_text().replace('0.5.71', '1.0.0'))
        self.assertEqual(release.check_pr(before, self.commit(), self.git),
                         ['atlanai: a major release, 1.0.0, after merge, as edited'])

    def test_check_pr_refuses_a_changed_engine_lock_entry(self):
        lock = ('version = 1\n[[package]]\nname = "atlan-analytics-engine"\nversion = "1.0.0"\n'
                'source = { registry = "https://pypi.org/simple" }\n'
                'wheels = [{ url = "https://files.pythonhosted.org/e-1.0.0.whl", hash = "sha256:aa" }]\n')
        self.write(PLUGIN + 'uv.lock', lock)
        base = self.commit()
        self.write(PLUGIN + 'uv.lock', lock.replace('sha256:aa', 'sha256:bb'))
        with self.assertRaisesRegex(ValueError, 'Versions are set by the release workflow'):
            release.check_pr(base, self.commit(), self.git)

    def test_check_pr_pins(self):
        for path in (PROJECT, CONSTRAINTS):
            original = (self.root / path).read_text()
            self.write(path, original.replace('engine==1.0.0', 'engine==2.0.0'))
            with self.assertRaisesRegex(ValueError, 'Versions are set by the release workflow'):
                release.check_pr(self.base, self.commit(), self.git)
            self.write(path, '\n'.join(s for s in original.splitlines() if 'engine==' not in s))
            missing = self.commit()
            self.write(path, original)
            release.check_pr(missing, self.commit(), self.git)


class Tagging(unittest.TestCase):
    def test_missing_identical_and_conflicting_tags(self):
        plan = {'releases': [{'name': 'example', 'version': '1.2.3'}]}
        ref = 'refs/tags/example--v1.2.3'
        api = Mock(side_effect=[[], {}])
        release.tag(plan, 'abc', api)
        self.assertIn('ref=' + ref, api.call_args.args)
        self.assertIn('sha=abc', api.call_args.args)
        api = Mock(return_value=[{'ref': ref, 'object': {'type': 'commit', 'sha': 'abc'}}])
        release.tag(plan, 'abc', api)
        self.assertEqual(api.call_count, 1)
        with self.assertRaisesRegex(ValueError, 'example--v1.2.3'):
            release.tag(plan, 'def', api)

    def test_lock_hash_must_match_built_wheel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wheel = root / 'fixture.whl'
            wheel.write_bytes(b'wheel bytes')
            digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
            lock = root / 'uv.lock'
            lock.write_text(f'[[package]]\nname="{PACKAGE}"\nversion="1.0.1"\n'
                            f'wheels=[{{url="https://files.pythonhosted.org/fixture.whl",hash="sha256:{digest}"}}]')
            release.verify_wheel(lock, wheel, '1.0.1')
            wheel.write_bytes(b'different')
            with self.assertRaisesRegex(ValueError, 'wheel'):
                release.verify_wheel(lock, wheel, '1.0.1')

    def test_pending_and_tagged_engine_lock(self):
        from tools.tests import test_metrics_runtime_locks as locks
        case = locks.AnalyticsLock('test_every_distribution_has_pypi_wheels_with_hashes_and_ci_versions')
        case.setUp()
        engine = next(p for p in case.packages if p['name'] == PACKAGE)
        engine['source'] = {'registry': 'http://localhost/simple'}
        engine['wheels'][0]['url'] = 'http://localhost/engine.whl'
        with unittest.mock.patch.object(subprocess, 'check_output', return_value='') as git:
            case.test_every_distribution_has_pypi_wheels_with_hashes_and_ci_versions()
            self.assertIn('analytics-engine-v' + engine['version'], git.call_args.args[0])
        with unittest.mock.patch.object(subprocess, 'check_output', return_value='tag'):
            with self.assertRaises(AssertionError):
                case.test_every_distribution_has_pypi_wheels_with_hashes_and_ci_versions()
