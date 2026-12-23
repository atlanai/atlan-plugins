"""Exercise release decisions, repository history and writes without a network."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import Mock
import zipfile

from tools import release

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = 'plugins/atlanai-analytics/'
ENGINE = 'python/analytics-engine/'
CONSTRAINTS = PLUGIN + 'skills/metrics-generation/modules/metrics/engine/constraints.txt'
PROJECT = PLUGIN + 'pyproject.toml'
PACKAGE = 'atlan-analytics-engine'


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
        self.releases = []
        self.api = Mock(side_effect=self.pr_api)
        self.events = []
        self.pr_sha = None
        self.merge_sha = None

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)

    def git(self, *args):
        result = subprocess.check_output(['git', *args], cwd=self.root, stderr=subprocess.PIPE).decode()
        return result if args[0] == 'show' else result.rstrip('\n')

    def commit(self):
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')

    def pr_api(self, path, *args):
        if '/git/matching-refs/heads/' in path:
            return []
        self.assertIn('--paginate', args)
        if path.endswith('/releases'):
            return [self.releases]
        if path.endswith('/pulls'):
            return [[{'number': 7, 'title': 'Keep `quotes` and $(value) "literal"', 'base': {'ref': 'main'}, 'merge_commit_sha': self.merge_sha or self.pr_sha,
                      'merged_at': '2026-01-02T00:00:00Z'}]
                    if self.pr_sha and self.pr_sha in path else []]
        self.assertTrue(path.endswith('/issues/7/events'))
        return [self.events[:1], self.events[1:]]

    def plan(self):
        return release.make_plan('HEAD', git=self.git, gh=self.api)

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

    def test_a_minor_engine_change_makes_a_minor_plugin_release(self):
        self.write(ENGINE + 'source', 'new feature')
        self.pr_sha = self.commit()
        self.events = [self.label('labeled', 1)]
        versions = {r['name']: r['version'] for r in self.plan()['releases']}
        self.assertEqual(versions['analytics-agent'], '1.3.0')

    def test_reverted_change_needs_no_label_queries(self):
        self.write(PLUGIN + 'skill', 'temporary change')
        self.commit()
        self.write(PLUGIN + 'skill', 'base')
        self.commit()
        result = self.plan()
        self.assertFalse(any('/issues/' in str(call) for call in self.api.call_args_list))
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

    def test_another_merge_updates_the_same_bump_and_lists_literal_pr_titles(self):
        self.write('plugins/atlanai/skill', 'first')
        self.pr_sha = self.commit()
        first = self.plan()
        self.write('plugins/atlanai/skill', 'second')
        self.commit()
        second = self.plan()
        self.assertEqual(first['releases'], second['releases'])
        self.assertIn('Keep `quotes` and $(value) "literal"', release.pr_text(second)[1])

    def test_release_merged_before_the_latest_change_and_tag_retry(self):
        self.write('plugin.toml', (self.root / 'plugin.toml').read_text().replace('0.5.71', '0.5.72'))
        self.write('plugins/atlanai/manifest', '0.5.72')
        boundary = self.commit()
        self.assertFalse(self.plan()['releases'])
        self.write('plugins/atlanai/skill', 'another change')
        self.commit()
        plan = self.plan()
        self.assertIn({'name': 'atlanai', 'version': '0.5.72', 'sha': boundary}, plan['tags'])
        self.assertIn({'name': 'atlanai-mods', 'version': '0.4.11', 'sha': self.base}, plan['tags'])
        self.assertEqual(plan['releases'][0]['version'], '0.5.73')
        self.git('tag', 'atlanai--v0.5.72', boundary)
        self.assertEqual(self.plan()['releases'], plan['releases'])

    def test_published_engine_is_pinned_without_another_publication(self):
        plan = self.pending_engine()
        self.assertEqual(release.engine_to_publish(plan), '1.0.1')
        self.write(ENGINE + 'pyproject.toml', '[project]\nversion = "1.0.1"\n')
        published = self.commit()
        self.git('tag', 'analytics-engine-v1.0.1', published)
        self.releases.append({'tag_name': 'analytics-engine-v1.0.1', 'draft': False})
        self.write(ENGINE + 'pyproject.toml', '[project]\nversion = "1.0.0"\n')
        self.commit()
        retry = self.plan()
        self.assertIsNone(release.engine_to_publish(retry))
        self.assertEqual(release.engine_version(retry), '1.0.1')
        self.assertIn('analytics-agent', [row['name'] for row in retry['releases']])

    def test_hand_edited_majors(self):
        self.write('plugin.toml', (self.root / 'plugin.toml').read_text().replace('0.5.71', '1.0.0'))
        self.write(ENGINE + 'pyproject.toml', '[project]\nversion = "2.0.0"\n')
        self.commit()
        plan = self.plan()
        self.assertIn({'name': 'atlanai', 'version': '1.0.0', 'sha': plan['head']}, plan['tags'])
        self.assertEqual(release.engine_to_publish(plan), '2.0.0')
        self.assertEqual(release.stage_engine(plan, 'example/repo', self.git, self.api), (plan['head'], ''))

    def test_release_diff_refuses_extra_lines_and_files(self):
        original = (self.root / 'plugin.toml').read_text()
        self.write('plugin.toml', original.replace('0.5.71', '0.5.72'))
        with unittest.mock.patch.object(release.build, 'generated_files', return_value={}):
            self.assertTrue(release.check_pr(self.base, self.commit(), self.git, release_branch=True))
            self.write('plugin.toml', original + '# more\n')
            with self.assertRaisesRegex(ValueError, 'plugin.toml'):
                release.check_pr(self.base, self.commit(), self.git, release_branch=True)
            self.write('plugin.toml', original)
            self.write('unexpected', 'x')
            with self.assertRaisesRegex(ValueError, 'unexpected'):
                release.check_pr(self.base, self.commit(), self.git, release_branch=True)

    def test_release_guard_uses_build_output_and_refuses_other_dependency_edits(self):
        generated = {'generated.md': 'Expected bytes\n'}
        self.write('generated.md', 'Expected bytes\n')
        head = self.commit()
        with (unittest.mock.patch.object(release.build, 'ROOT', self.root),
              unittest.mock.patch.object(release.build, 'load', return_value={}),
              unittest.mock.patch.object(release.build, 'generated_files', return_value=generated)):
            release.check_pr(self.base, head, self.git, release_branch=True)
            self.write('generated.md', 'different\n')
            with self.assertRaisesRegex(ValueError, 'build output'):
                release.check_pr(self.base, self.commit(), self.git, release_branch=True)
            self.write('generated.md', 'Expected bytes\n')
            for path in (PROJECT, CONSTRAINTS, ENGINE + 'pyproject.toml'):
                original = (self.root / path).read_text()
                self.write(path, original + '# unrelated change\n')
                with self.assertRaisesRegex(ValueError, 'Unexpected release changes'):
                    release.check_pr(self.base, self.commit(), self.git, release_branch=True)
                self.write(path, original)

    def test_release_lock_preserves_other_entries_and_metadata(self):
        path = PLUGIN + 'uv.lock'
        lock = (ROOT / path).read_text()
        self.write(path, lock)
        base = self.commit()
        version = next(p['version'] for p in tomllib.loads(lock)['package'] if p['name'] == PACKAGE)
        updated = lock.replace(release.wheel_url(version), release.wheel_url(release.bump(version)))
        self.write(path, updated)
        release.check_pr(base, self.commit(), self.git, release_branch=True)
        for other in ('\n[unrelated]\nvalue = true\n', '\n# unrelated\n'):
            self.write(path, updated + other)
            with self.assertRaisesRegex(ValueError, 'uv.lock'):
                release.check_pr(base, self.commit(), self.git, release_branch=True)

    def test_first_release_regression_and_engine_absent(self):
        self.assertIn({'name': 'atlanai-mods', 'version': '0.4.11', 'sha': self.base}, self.plan()['tags'])
        (self.root / ENGINE / 'pyproject.toml').unlink()
        self.write('plugins/atlanai/skill', 'changed')
        self.commit()
        self.assertEqual([r['name'] for r in self.plan()['releases']], ['atlanai'])
        self.git('tag', 'atlanai--v3.0.0')
        with self.assertRaisesRegex(ValueError, 'below tagged version'):
            self.plan()

    def test_release_apply_preserves_bytes_and_relocks_only_for_engine(self):
        self.write(PROJECT, f'[project]\ndependencies = [\n    "{PACKAGE} @ {release.wheel_url("1.0.0")}",\n]\n')
        for path in ('plugin.toml', PROJECT, CONSTRAINTS, ENGINE + 'pyproject.toml'):
            file = self.root / path
            file.write_bytes(file.read_bytes().replace(b'\n', b'\r\n'))
        before = {p: (self.root / p).read_bytes() for p in ('plugin.toml', PROJECT, CONSTRAINTS, ENGINE + 'pyproject.toml')}
        run = Mock()
        release.apply({'releases': [{'name': 'atlanai', 'version': '0.5.72'}]}, self.root, run)
        self.assertEqual([c.args[0][1:] for c in run.call_args_list], [['tools/build.py']])
        run.reset_mock()
        plan = {'releases': [{'name': release.ENGINE, 'version': '1.0.1', 'published': True},
                             {'name': 'analytics-agent', 'version': '1.2.12'}]}
        release.apply(plan, self.root, run)
        for path, data in before.items():
            expected = data.replace(b'1.0.0', b'1.0.1').replace(b'0.5.71', b'0.5.72').replace(b'1.2.11', b'1.2.12')
            self.assertEqual((self.root / path).read_bytes(), expected)
        self.assertEqual([c.args[0][1:] for c in run.call_args_list],
                         [['tools/lock_metrics_runtime.py', '--keep-recorded-cutoff'], ['tools/build.py']])

    def test_both_source_and_plugin_changes_warn_about_the_current_pin(self):
        self.write(ENGINE + 'source', 'feature')
        self.write(PLUGIN + 'skill', 'consumer')
        self.assertIn('engine pinned now', release.check_pr(self.base, self.commit(), self.git)[-1])

    def test_draft_and_tag_collisions_do_not_reuse_occupied_versions(self):
        self.write(ENGINE + 'source', 'feature')
        self.commit()
        self.git('tag', 'analytics-engine-v1.0.1', self.base)
        self.releases = [{'tag_name': 'analytics-engine-v1.0.2', 'draft': True, 'target_commitish': 'a' * 40}]
        self.assertEqual(release.engine_to_publish(self.plan()), '1.0.3')

    def test_a_draft_from_the_engine_stage_keeps_its_version(self):
        self.pending_engine()
        self.releases = [{'tag_name': 'analytics-engine-v1.0.1', 'draft': True,
                          'author': {'login': 'github-actions[bot]'}}]
        self.assertEqual(release.engine_to_publish(self.plan()), '1.0.1')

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

    def test_reviewed_wheel_source_can_change_without_changing_the_artifact(self):
        version = '1.0.0'
        url = release.wheel_url(version)
        name = url.rsplit('/', 1)[1]
        def lock(source, asset, digest):
            return (f'[[package]]\nname="{PACKAGE}"\nversion="{version}"\nsource = {{ {source} }}\n'
                    f'wheels = [{{ url = "{asset}", hash = "sha256:{digest}" }}]\n')
        registry = 'registry = "https://pypi.org/simple"'
        asset = 'https://files.pythonhosted.org/packages/fixture/' + name
        self.write(PLUGIN + 'uv.lock', lock(registry, asset, 'a' * 64))
        base = self.commit()
        self.write(PROJECT, f'[project]\ndependencies = [\n    "{PACKAGE} @ {url}",\n]\n')
        self.write(PLUGIN + 'uv.lock', lock(f'url = "{url}"', url, 'a' * 64))
        head = self.commit()
        release.check_pr(base, head, self.git)
        release.check_pr(head, base, self.git)
        self.write(PLUGIN + 'uv.lock', lock(f'url = "{url}"', url, 'b' * 64))
        with self.assertRaisesRegex(ValueError, 'Versions are set'):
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
        plan = {'tags': [{'name': 'example', 'version': '1.2.3', 'sha': 'abc'}]}
        ref = 'refs/tags/example--v1.2.3'
        api = Mock(side_effect=[[], {}])
        release.tag(plan, api)
        self.assertIn('ref=' + ref, api.call_args.args)
        self.assertIn('sha=abc', api.call_args.args)
        api = Mock(return_value=[{'ref': ref, 'object': {'type': 'commit', 'sha': 'abc'}}])
        release.tag(plan, api)
        self.assertEqual(api.call_count, 1)
        with self.assertRaisesRegex(ValueError, 'example--v1.2.3'):
            plan['tags'][0]['sha'] = 'def'
            release.tag(plan, api)

    def test_lock_hash_must_match_built_wheel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wheel = root / 'atlan_analytics_engine-1.0.1-py3-none-any.whl'
            wheel.write_bytes(b'wheel bytes')
            digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
            lock = root / 'uv.lock'
            lock.write_text(f'[[package]]\nname="{PACKAGE}"\nversion="1.0.1"\n'
                            f'wheels=[{{url="https://files.pythonhosted.org/{wheel.name}",hash="sha256:{digest}"}}]')
            release.verify_wheel(lock, '1.0.1', hashlib.sha256(wheel.read_bytes()).hexdigest())
            wheel.write_bytes(b'different')
            with self.assertRaisesRegex(ValueError, 'wheel'):
                release.verify_wheel(lock, '1.0.1', hashlib.sha256(wheel.read_bytes()).hexdigest())

    def test_engine_must_use_the_release_wheel_even_before_a_tag_exists(self):
        from tools.tests.test_metrics_runtime_locks import AnalyticsLock
        case = AnalyticsLock('test_every_distribution_has_pypi_wheels_with_hashes_and_ci_versions')
        case.setUp()
        engine = next(p for p in case.packages if p['name'] == PACKAGE)
        engine['source'] = {'registry': 'http://localhost/simple'}
        with self.assertRaises(AssertionError):
            case.test_every_distribution_has_pypi_wheels_with_hashes_and_ci_versions()


class ReleaseBranch(unittest.TestCase):
    def setUp(self):
        self.plan = {'head': 'main-sha', 'releases': [{'name': 'atlanai', 'current': '1.0.0', 'version': '1.0.1',
                                                       'why': 'folder changed'}], 'prs': [(7, 'Use `code` $(x) "y"')]}
        self.repo = 'example/repo'
        self.pulls = []
        self.calls = []
        self.refs = {'main': 'main-sha'}
        self.refused = False
        self.author = 'github-actions[bot]'
        self.race = False

    def api(self, path, *args, payload=None):
        self.calls.append((path, payload))
        if '/git/matching-refs/heads/' in path:
            branch = path.split('/heads/')[1]
            return [{'ref': 'refs/heads/' + branch, 'object': {'sha': self.refs[branch]}}] if branch in self.refs else []
        if '/commits/' in path:
            return {'author': {'login': self.author}}
        if path.endswith('/git/refs'):
            self.refs[payload['ref'].removeprefix('refs/heads/')] = payload['sha']
        elif path == release.REPO:
            return {'node_id': 'repository'}
        elif path == 'graphql':
            update, = payload['variables']['input']['refUpdates']
            branch = update['name'].removeprefix('refs/heads/')
            if self.race:
                self.refs[branch] = 'concurrent'
            if self.refused or update['beforeOid'] != self.refs[branch]:
                raise subprocess.CalledProcessError(1, 'gh', stderr='no details')
            self.refs[branch] = update['afterOid']
        elif '/pulls?' in path:
            return [[pr for pr in self.pulls if pr['state'] == 'open']]
        elif path.endswith('/pulls'):
            self.pulls.append({'number': len(self.pulls) + 1, 'head': {'ref': payload['head'],
                               'repo': {'full_name': self.repo}}, 'user': {'login': 'github-actions[bot]'},
                               'state': 'open', **{k: payload[k] for k in ('title', 'body')}})
            return self.pulls[-1]
        elif '/pulls/' in path:
            self.pulls[int(path.split('/')[-1]) - 1].update(payload)
        elif '/comments' not in path:
            raise AssertionError(path)

    def test_retries_after_commit_and_pr_keep_one_pr_and_the_literal_title(self):
        for attempt in range(3):
            self.assertEqual(release.update_pr(self.plan, self.repo, 'commit', self.api), 'release/next')
            self.assertEqual(self.refs['release/next'], 'commit')
        self.assertEqual(len(self.pulls), 1)
        self.assertTrue(self.pulls[0]['body'].startswith('Approve the workflow runs below, then review and merge. Merging tags the release.'))
        self.assertIn('#7 Use `code` $(x) "y"', self.pulls[0]['body'])
        self.assertEqual(self.pulls[0]['title'], 'Release atlanai 1.0.1')
        self.assertFalse(any(p and p.get('ref') == 'refs/heads/release/next' and p.get('sha') == 'main-sha'
                             for _, p in self.calls))

    def test_refused_update_opens_replacement_before_closing_and_comments(self):
        release.update_pr(self.plan, self.repo, 'first', self.api)
        self.refused = True
        name = release.update_pr(self.plan, self.repo, 'abcdef0123456789', self.api)
        self.assertTrue(name.startswith('release/next-'))
        self.assertEqual(self.refs[name], 'abcdef0123456789')
        self.assertEqual([pr['state'] for pr in self.pulls], ['closed', 'open'])
        self.assertTrue(any('/comments' in path and '#2' in data['body'] for path, data in self.calls))

    def test_human_branch_is_left_in_place(self):
        self.refs['release/next'] = 'human'
        self.author = 'contributor'
        self.assertEqual(release.update_pr(self.plan, self.repo, 'child', self.api), 'release/next-child')
        self.assertEqual(self.refs['release/next'], 'human')

    def test_update_cannot_overwrite_a_concurrent_branch_change(self):
        self.refs['release/next'] = 'bot'
        self.race = True
        with self.assertRaises(subprocess.CalledProcessError):
            release.update_pr(self.plan, self.repo, 'child', self.api)
        self.assertEqual(self.refs['release/next'], 'concurrent')

    def test_empty_plan_closes_and_stale_main_leaves_the_pr_alone(self):
        release.update_pr(self.plan, self.repo, 'first', self.api)
        self.plan['releases'] = []
        self.refs['main'] = 'moved'
        self.assertFalse(release.update_pr(self.plan, self.repo, None, self.api))
        self.assertEqual(self.pulls[0]['state'], 'open')
        self.refs['main'] = self.plan['head']
        self.assertFalse(release.update_pr(self.plan, self.repo, None, self.api))
        self.assertEqual(self.pulls[0]['state'], 'closed')


def archive(content, compression=zipfile.ZIP_DEFLATED):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', compression) as z:
        z.writestr(zipfile.ZipInfo('engine.py'), content * 50, compression)
    return data.getvalue()


class Staging(unittest.TestCase):
    def test_fresh_stage_for_each_attempt(self):
        response = {'data': {'createCommitOnBranch': {'commit': {'oid': 'child'}}}}
        for attempt in ('1', '2'):
            api = Mock(side_effect=[{}, response])
            with unittest.mock.patch.dict('os.environ', GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT=attempt):
                _, branch = release.stage_commit('base', 'example/repo', [], 'Release fixture', api)
            self.assertEqual(branch, 'release/stage-123-' + attempt)
            self.assertEqual(api.call_args.kwargs['payload']['variables']['input']['expectedHeadOid'], 'base')

    def test_draft_upload_and_retry_after_publication_check_the_original_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            dist = Path(directory)
            wheel = 'atlan_analytics_engine-1.0.1-py3-none-any.whl'
            sdist = 'atlan_analytics_engine-1.0.1.tar.gz'
            (dist / wheel).write_bytes(archive(b'engine'))
            (dist / sdist).write_bytes(b'sdist')
            digest = hashlib.sha256((dist / wheel).read_bytes()).hexdigest()
            release_info = {'tag_name': 'analytics-engine-v1.0.1', 'draft': True, 'target_commitish': 'old', 'id': 7, 'author': {'login': 'github-actions[bot]'}}
            def public(url, timeout):
                return io.BytesIO((dist / url.split('/')[-1]).read_bytes())
            for existing, commands in [([], ['create', 'upload', 'edit']), ([release_info], ['create', 'upload', 'edit']),
                                       ([{**release_info, 'draft': False}], [])]:
                run = Mock()
                api = Mock(return_value=[existing])
                self.assertEqual(release.publish_engine('1.0.1', 'sha', dist, api, run, public), digest)
                if existing and existing[0]['draft']:
                    self.assertEqual(api.call_args.args, (release.REPO + '/releases/7', '-X', 'DELETE'))
                self.assertEqual([call.args[0][2] for call in run.call_args_list], commands)
                if commands:
                    upload = run.call_args_list[-2].args[0]
                    self.assertTrue(all(str(dist / n) in upload for n in (wheel, sdist, 'SHA256SUMS')))
            with self.assertRaisesRegex(ValueError, 'differs from the build'):
                release.publish_engine('1.0.1', 'sha', dist, Mock(return_value=[[{**release_info, 'draft': False}]]),
                                       Mock(), lambda *a, **kw: io.BytesIO(archive(b'different')))
            # Another machine's zlib packs the same files into different bytes: the published wheel stands.
            repacked = archive(b'engine', zipfile.ZIP_STORED)
            self.assertNotEqual(repacked, (dist / wheel).read_bytes())
            self.assertEqual(release.publish_engine('1.0.1', 'sha', dist, Mock(return_value=[[{**release_info, 'draft': False}]]),
                                                    Mock(), lambda *a, **kw: io.BytesIO(repacked)),
                             hashlib.sha256(repacked).hexdigest())

    def test_only_own_bot_pr_on_its_release_branch_gets_version_permissions(self):
        pr = {'user': {'login': 'github-actions[bot]'}, 'head': {'repo': {'full_name': 'example/repo'},
              'ref': 'release/next', 'sha': 'child'}, 'base': {'ref': 'main'}}
        pr['base']['sha'] = 'base'
        for login, verified, parents, count, expected in [
            ('github-actions[bot]', True, ['parent'], '1', True),
            ('contributor', True, ['parent'], '1', False),
            ('github-actions[bot]', False, ['parent'], '1', False),
            ('github-actions[bot]', True, ['other'], '2', False),
            ('github-actions[bot]', True, ['parent', 'other'], '1', False),
        ]:
            api = Mock(return_value={'author': {'login': login}, 'parents': [{'sha': p} for p in parents],
                                     'commit': {'verification': {'verified': verified}}})
            self.assertEqual(release.release_context({'pull_request': pr}, 'example/repo', api,
                                                     Mock(return_value=count)), expected)
            self.assertTrue(api.call_args.args[0].endswith('/commits/child'))
        self.assertFalse(release.release_context({}, 'example/repo'))
        for author, repo in [('contributor', 'example/repo'), ('github-actions[bot]', 'fork/repo')]:
            pr['user']['login'] = author
            pr['head']['repo']['full_name'] = repo
            self.assertFalse(release.release_context({'pull_request': pr}, 'example/repo'))

    def test_only_attempt_stages_are_pruned(self):
        refs = [{'ref': 'refs/heads/release/stage-' + suffix} for suffix in ('123-2', 'manual')]
        api = Mock(side_effect=[refs, None])
        release.prune_stages(api)
        self.assertEqual(api.call_args.args, (release.REPO + '/git/refs/heads/release/stage-123-2', '-X', 'DELETE'))
