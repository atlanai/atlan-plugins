#!/usr/bin/env python3
"""Plan, apply and tag releases from reviewed main."""
import argparse
import base64
from datetime import date, timedelta
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tomllib
from urllib.error import HTTPError
from urllib.request import urlopen

if __package__:
    from . import build
else:
    import build

ENGINE = 'analytics-engine'
ENGINE_DIR = 'python/analytics-engine'
ENGINE_PROJECT = ENGINE_DIR + '/pyproject.toml'
ADDON = 'plugins/atlanai-analytics'
PROJECT = ADDON + '/pyproject.toml'
CONSTRAINTS = ADDON + '/skills/metrics-generation/modules/metrics/engine/constraints.txt'
PACKAGE = 'atlan-analytics-engine'
REPO = 'repos/{owner}/{repo}'
# PyPI's simple index can lag a fresh upload by a few minutes.
LOCK_ATTEMPTS = 6
LOCK_WAIT = 30
VERSION = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
GUARD = ('Versions are set by the release workflow after merge. For a minor release, add the label '
         '`release: minor` to this pull request. Edit a version by hand only for a major release.')


def numbers(version):
    if not re.fullmatch(VERSION, version):
        raise ValueError(f'Expected X.Y.Z, got {version}')
    return tuple(map(int, version.split('.')))


def bump(version, minor=False):
    major, middle, patch = numbers(version)
    return f'{major}.{middle + 1}.0' if minor else f'{major}.{middle}.{patch + 1}'


def plan_releases(facts, analytics, taken=(), held_engine=None, landed=None, held_published=False):
    """Each fact carries current version, tagged version, folder difference and minor label."""
    rows = []
    engine_planned = False
    for name in sorted(facts, key=lambda key: key != ENGINE):
        current, tagged, changed, minor = facts[name]
        version = current
        if tagged is None:
            why = 'first release'
        elif numbers(current) > numbers(tagged):
            why = 'version already advanced'
        elif numbers(current) < numbers(tagged):
            raise ValueError(f'{name} version {current} is below tagged version {tagged}')
        elif changed or (name == analytics and engine_planned):
            version = bump(current, minor)
            why = 'release: minor' if minor else ('folder changed' if changed else 'engine pin changed')
        else:
            continue
        row = dict(name=name, current=current, version=version, why=why)
        if name == ENGINE:
            engine_planned = True
            if held_engine:
                row.update(version=held_engine, why='already published in this run')
                if held_published:
                    row['published'] = True
            elif version == current == landed:
                # Main pins a version pypi.org already has: its release commit landed, its tag did not.
                row.update(why='already published', published=True)
            while not row.get('published') and row['version'] in taken:
                row.update(version=bump(row['version']), why='earlier version already uploaded')
        rows.append(row)
    return rows


def published_versions(opener=urlopen):
    """The versions each index already holds, by host."""
    found = {}
    for host in ('pypi.org', 'test.pypi.org'):
        found[host] = set()
        try:
            with opener(f'https://{host}/pypi/{PACKAGE}/json', timeout=30) as response:
                found[host].update(json.load(response)['releases'])
        except HTTPError as error:
            if error.code != 404:
                raise
    return found


def git_cmd(*args):
    return subprocess.check_output(['git', *args], text=True).rstrip('\n')


def gh_api(*args, payload=None):
    data = subprocess.check_output(['gh', 'api', *args], text=True,
                                  input=json.dumps(payload) if payload is not None else None)
    return json.loads(data)


def differs(git, before, after, folder):
    try:
        git('diff', '--quiet', before, after, '--', folder)
    except subprocess.CalledProcessError as error:
        if error.returncode != 1:
            raise
        return True
    return False


def components(source):
    plugin = source['plugin']
    result = {plugin['name']: (plugin['version'], build.core_dir(source))}
    for key, folder in [('addons', build.addon_dir), ('mods', build.mod_dir)]:
        for component in source.get(key, []):
            result[component['name']] = (component['version'], folder(component))
    return result


def prefix(name):
    return name + ('-v' if name == ENGINE else '--v')


def minor_at_merge(events, merged):
    labeled = False
    for event in sorted(events, key=lambda e: e['created_at']):
        if (event['created_at'] <= merged and event.get('label', {}).get('name') == 'release: minor'
                and event['event'] in ('labeled', 'unlabeled')):
            labeled = event['event'] == 'labeled'
    return labeled


def engine_version(plan):
    return next((r['version'] for r in plan['releases'] if r['name'] == ENGINE), None)


def engine_to_publish(plan):
    return next((r['version'] for r in plan['releases'] if r['name'] == ENGINE and not r.get('published')), None)


def make_plan(head, git=git_cmd, gh=gh_api, indexes=published_versions, previous=None, labels=True):
    head = git('rev-parse', '--verify', head + '^{commit}')
    held = engine_version(previous) if previous else None
    if held and differs(git, previous['head'], head, ENGINE_DIR):
        raise ValueError(f'The engine changed on main after version {held} was published, so nothing was '
                         'committed or tagged. The next release run publishes a new version that includes the change.')
    plugins = components(tomllib.loads(git('show', f'{head}:plugin.toml')))
    analytics = next(name for name, (_, folder) in plugins.items() if folder == ADDON)
    # A plugin-only retry has no published wheel. Its commit leaves the engine tag for the next run.
    if (previous is None or held) and git('ls-tree', '--name-only', head, '--', ENGINE_PROJECT):
        project = tomllib.loads(git('show', f'{head}:{ENGINE_PROJECT}'))
        plugins[ENGINE] = (project['project']['version'], ENGINE_DIR)
    tags = git('tag', '-l').splitlines()

    @cache
    def pages(path):
        return [item for page in gh(REPO + path, '--paginate', '--slurp') for item in page]

    @cache
    def merged_since(tag):
        return set(git('log', '--format=%H', tag + '..' + head).splitlines())

    def minor_commit(sha, tag):
        for pr in pages(f'/commits/{sha}/pulls'):
            if (pr.get('merged_at') and pr['base']['ref'] == 'main'
                    and pr['merge_commit_sha'] in merged_since(tag)):
                if minor_at_merge(pages(f'/issues/{pr["number"]}/events'), pr['merged_at']):
                    return True
        return False

    facts = {}
    for name, (current, folder) in plugins.items():
        start = prefix(name)
        versions = [tag[len(start):] for tag in tags if tag.startswith(start)
                    and re.fullmatch(VERSION, tag[len(start):])]
        tagged = max(versions, key=numbers, default=None)
        changed = tagged == current and differs(git, start + tagged, head, folder)
        facts[name] = current, tagged, changed, False
    rows = plan_releases(facts, analytics, held_engine=held)
    if labels:
        for row in rows:
            name = row['name']
            current, tagged, changed, _ = facts[name]
            if tagged == current and not (name == ENGINE and held):
                tag = prefix(name) + tagged
                commits = git('log', '--format=%H', tag + '..' + head, '--', plugins[name][1])
                facts[name] = current, tagged, changed, any(minor_commit(sha, tag) for sha in commits.splitlines())
    found = indexes() if not held and any(row['name'] == ENGINE for row in rows) else {}
    taken = set().union(*found.values()) if found else set()
    landed = None
    if ENGINE in plugins:
        current = plugins[ENGINE][0]
        if current in found.get('pypi.org', ()) and current in pins_at(head, git):
            landed = current
    held_published = bool(previous and any(r['name'] == ENGINE and r.get('published') for r in previous['releases']))
    return {'head': head, 'releases': plan_releases(facts, analytics, taken, held, landed, held_published)}


def pins_at(ref, git):
    """The engine versions the plugin pins at a commit, in its pyproject.toml."""
    project = tomllib.loads(git('show', f'{ref}:{PROJECT}')).get('project', {})
    return {line.split('==', 1)[1] for line in project.get('dependencies', []) if line.startswith(PACKAGE + '==')}


def replace_version(data, table, version, name=None):
    """Use TOML to identify the entry and replace only its version bytes."""
    numbers(version)
    header = re.compile(rb'^\[' + re.escape(table.encode()) + rb'\][ \t]*(?:#[^\r\n]*)?\r?$', re.M)
    for match in header.finditer(data):
        start = match.end()
        end = data.find(b'\n[', start)
        end = len(data) if end < 0 else end
        body = data[start:end]
        if name and tomllib.loads(body.rstrip(b'\r').decode()).get('name') != name:
            continue
        line = re.search(rb'^(version[ \t]*=[ \t]*")([^"]+)(")', body, re.M)
        if line:
            return data[:start + line.start(2)] + version.encode() + data[start + line.end(2):]
    raise ValueError(f'Missing version in [{table}] for {name or ENGINE}')


def pin_pattern(path):
    quote = b'"' if path == PROJECT else b''
    return re.compile(rb'^([ \t]*' + quote + PACKAGE.encode() + rb'==)([\w.+-]+)(?='
                      + (b'"' if quote else rb'[ \t#\r\n]|$') + b')', re.M)


def apply(plan, root=Path('.'), run=subprocess.run, engine_only=False, today=None, sleep=time.sleep):
    version = engine_version(plan)
    if version:
        project = root / ENGINE_PROJECT
        project.write_bytes(replace_version(project.read_bytes(), 'project', version))
    if engine_only:
        if not version:
            raise ValueError('No engine release in plan')
        return
    manifest = root / 'plugin.toml'
    data = manifest.read_bytes()
    source = tomllib.loads(data.decode())
    tables = {source['plugin']['name']: 'plugin'}
    for key in ('addons', 'mods'):
        tables.update((entry['name'], f'[{key}]') for entry in source.get(key, []))
    for row in plan['releases']:
        if row['name'] != ENGINE:
            data = replace_version(data, tables[row['name']], row['version'], row['name'])
    manifest.write_bytes(data)
    if engine_to_publish(plan):
        for path in (PROJECT, CONSTRAINTS):
            target = root / path
            data, count = pin_pattern(path).subn(lambda m: m[1] + version.encode(), target.read_bytes())
            if count != 1:
                raise ValueError(f'Expected one engine pin in {path}')
            target.write_bytes(data)
        today = today or date.today()
        # The reviewed lock's own cutoff: a contributor may choose one up to seven days old.
        recorded = root / ADDON / 'uv.lock'
        kept = recorded.is_file() and tomllib.loads(recorded.read_text(encoding='utf-8')).get('options', {}).get('exclude-newer')
        cutoff = ['--keep-recorded-cutoff'] if kept else ['--exclude-newer', str(today - timedelta(days=8))]
        lock = [sys.executable, 'tools/lock_metrics_runtime.py', *cutoff, '--exclude-newer-package', f'{PACKAGE}={today}']
        for attempt in range(1, LOCK_ATTEMPTS + 1):
            try:
                run(lock, cwd=root, check=True)
                break
            except subprocess.CalledProcessError as error:
                # 2 is the lock tool refusing its arguments: waiting cannot change that.
                if attempt == LOCK_ATTEMPTS or error.returncode == 2:
                    raise
                sleep(LOCK_WAIT * attempt)
    run([sys.executable, 'tools/build.py'], cwd=root, check=True)


def check_pr(base, head, git=git_cmd):
    def snapshot(ref):
        def read(path):
            return git('show', f'{ref}:{path}') if git('ls-tree', '--name-only', ref, '--', path) else ''
        plugins = components(tomllib.loads(read('plugin.toml')))
        versions = {name: value for name, (value, _) in plugins.items()}
        if data := read(ENGINE_PROJECT):
            versions[ENGINE] = tomllib.loads(data)['project']['version']
        project = tomllib.loads(read(PROJECT)).get('project', {})
        dependencies = project.get('dependencies', [])
        constraints = [line.partition('#')[0].strip() for line in read(CONSTRAINTS).splitlines()]
        pins = [tuple(line for line in lines if line.startswith(PACKAGE + '=='))
                for lines in (dependencies, constraints)]
        return versions, pins

    before, pins = snapshot(base)
    after, updated = snapshot(head)
    old_lock, new_lock = engine_lock(base, git), engine_lock(head, git)
    if old_lock and old_lock != new_lock:
        raise ValueError(GUARD)
    for name in before.keys() & after.keys():
        if before[name] != after[name] and after[name] != f'{numbers(before[name])[0] + 1}.0.0':
            raise ValueError(GUARD)
    if any(old and old != new for old, new in zip(pins, updated)):
        raise ValueError(GUARD)
    return preview(base, head, before, after, git)


def engine_lock(ref, git):
    """The engine's entry in the plugin's uv.lock at a commit: version, index and files. None before it exists."""
    path = ADDON + '/uv.lock'
    if not git('ls-tree', '--name-only', ref, '--', path):
        return None
    entry = next((p for p in tomllib.loads(git('show', f'{ref}:{path}')).get('package', []) if p['name'] == PACKAGE), None)
    return entry and (entry.get('version'), json.dumps(entry.get('source'), sort_keys=True),
                      sorted((w.get('url'), w.get('hash')) for w in entry.get('wheels', [])))


def preview(base, head, before, after, git):
    """What merging this pull request releases, for its CI summary."""
    folders = {name: folder for name, (_, folder) in
               components(tomllib.loads(git('show', f'{head}:plugin.toml'))).items()}
    folders[ENGINE] = ENGINE_DIR
    changed = {name for name, folder in folders.items() if name in after and differs(git, base, head, folder)}
    analytics = next(name for name, folder in folders.items() if folder == ADDON)
    edited = {name for name in after if name in before and before[name] != after[name]}
    released = changed | edited | ({analytics} if ENGINE in changed else set())
    tags = git('tag', '-l').splitlines()
    lines = []
    for name in sorted(released):
        if name in edited:
            lines.append(f'{name}: a major release, {after[name]}, after merge, as edited')
        elif not any(tag.startswith(prefix(name)) for tag in tags):
            lines.append(f'{name}: its first release, {after[name]}, after merge')
        else:
            why = '' if name in changed else ' (the engine pin changes)'
            lines.append(f'{name}: a patch release from {after[name]} after merge, or minor with the label '
                         f'`release: minor`{why}')
    return lines or ['This pull request releases nothing: it changes no plugin and not the engine.']


def tag(plan, sha, gh=gh_api):
    for row in plan['releases']:
        name = prefix(row['name']) + row['version']
        ref = 'refs/tags/' + name
        matches = gh(f'{REPO}/git/matching-refs/tags/{name}')
        entry = next((r['object'] for r in matches if r['ref'] == ref), None)
        if entry is None:
            gh(REPO + '/git/refs', '-X', 'POST', '-f', f'ref={ref}', '-f', f'sha={sha}')
            continue
        while entry['type'] == 'tag':
            entry = gh(f'{REPO}/git/tags/{entry["sha"]}')['object']
        if entry['sha'] != sha:
            raise ValueError(f'{name} already points to {entry["sha"]}')


def verify_wheel(lock, wheel, version):
    packages = tomllib.loads(lock.read_text())['package']
    package, = [p for p in packages if p['name'] == PACKAGE and p['version'] == version]
    expected = 'sha256:' + hashlib.sha256(wheel.read_bytes()).hexdigest()
    if not any(w['url'].endswith('/' + wheel.name) and w['hash'] == expected for w in package['wheels']):
        raise ValueError('The locked engine wheel differs from the built wheel')


def commit_plan(plan, repo, root=Path('.'), git=git_cmd, gh=gh_api):
    changed = git('diff', '--name-only', '-z', 'HEAD').split('\0')
    changed += git('ls-files', '--others', '--exclude-standard', '-z').split('\0')
    files = sorted({path for path in changed if path})
    additions = [{'path': path, 'contents': base64.b64encode((root / path).read_bytes()).decode()}
                 for path in files if (root / path).exists()]
    deletions = [{'path': path} for path in files if not (root / path).exists()]
    if not (additions or deletions):
        # Nothing to write: the versions on main are the release, so its head is what gets tagged.
        return plan['head']
    headline = 'Release ' + ', '.join(r['name'] + ' ' + r['version'] for r in plan['releases'])
    data = {'branch': {'repositoryNameWithOwner': repo, 'branchName': 'main'},
            'expectedHeadOid': plan['head'], 'message': {'headline': headline},
            'fileChanges': {'additions': additions, **({'deletions': deletions} if deletions else {})}}
    query = ('mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) '
             '{ commit { oid } } }')
    try:
        result = gh('graphql', '--input', '-', payload={'query': query, 'variables': {'input': data}})
    except subprocess.CalledProcessError:
        # The call can fail after GitHub applied the commit: main's head is then this release.
        head = gh(f'{REPO}/commits/main')
        if [p['sha'] for p in head['parents']] == [plan['head']] and head['commit']['message'] == headline:
            return head['sha']
        raise
    return result['data']['createCommitOnBranch']['commit']['oid']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    plan = commands.add_parser('plan')
    plan.add_argument('--head', default='HEAD')
    plan.add_argument('--json', type=Path)
    plan.add_argument('--previous', type=Path, help='Keep the engine version published by this run.')
    plan.add_argument('--no-labels', action='store_true')
    check = commands.add_parser('check-pr')
    check.add_argument('--base', required=True)
    check.add_argument('--head', default='HEAD')
    for name in ('apply', 'commit', 'tag', 'verify-wheel'):
        command = commands.add_parser(name)
        command.add_argument('--plan', type=Path, required=True)
        if name == 'apply':
            command.add_argument('--engine-only', action='store_true')
        if name == 'tag':
            command.add_argument('--sha', required=True)
        if name == 'verify-wheel':
            command.add_argument('--wheel', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'plan':
        if args.no_labels:
            print('Warning: ignoring PR labels, assuming patch for automatic bumps.', file=sys.stderr)
        previous = json.loads(args.previous.read_text()) if args.previous else None
        result = make_plan(args.head, previous=previous, labels=not args.no_labels)
        if args.json:
            args.json.write_text(json.dumps(result, indent=2) + '\n')
        for row in result['releases']:
            print('{name} {current} -> {version} ({why})'.format(**row))
        if not result['releases']:
            print('nothing to release')
    elif args.command == 'check-pr':
        print('\n'.join(check_pr(args.base, args.head)))
    else:
        result = json.loads(args.plan.read_text())
        if args.command == 'apply':
            apply(result, engine_only=args.engine_only)
        elif args.command == 'commit':
            print(commit_plan(result, os.environ['GITHUB_REPOSITORY']))
        elif args.command == 'tag':
            tag(result, args.sha)
        else:
            verify_wheel(Path(ADDON) / 'uv.lock', args.wheel, engine_version(result))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
