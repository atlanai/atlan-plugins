#!/usr/bin/env python3
"""Plan, apply and tag releases from reviewed main."""
import argparse
import base64
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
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
ASSETS = 'https://github.com/atlanai/atlan-plugins/releases/download/'
NEXT = 'release/next'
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


def git_cmd(*args):
    result = subprocess.check_output(['git', *args]).decode()
    return result if args[0] == 'show' else result.rstrip('\n')


def gh_api(*args, payload=None):
    data = subprocess.check_output(['gh', 'api', *args], text=True, stderr=subprocess.PIPE,
                                  input=json.dumps(payload) if payload is not None else None)
    return json.loads(data) if data.strip() else None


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


def wheel_url(version):
    numbers(version)
    return f'{ASSETS}{prefix(ENGINE)}{version}/atlan_analytics_engine-{version}-py3-none-any.whl'


def pin_version(dependency):
    if dependency.startswith(PACKAGE + '=='):
        version = dependency.split('==')[1]
    else:
        version = dependency.partition('analytics-engine-v')[2].partition('/')[0]
        if dependency != f'{PACKAGE} @ {wheel_url(version)}':
            raise ValueError('Unexpected engine dependency')
    numbers(version)
    return version


def engine_changed(base, head, git):
    if git('diff', '--name-only', base, head, '--', ENGINE_DIR, ':!' + ENGINE_PROJECT):
        return True

    def normalized(ref):
        return replace_version(git('show', f'{ref}:{ENGINE_PROJECT}').encode(), 'project', '0.0.0')
    return normalized(base) != normalized(head)


def make_plan(head, git=git_cmd, gh=gh_api, labels=True):
    head = git('rev-parse', '--verify', head + '^{commit}')
    tags = git('tag', '-l').splitlines()

    def versions(names, component):
        start = prefix(component)
        return sorted((n[len(start):] for n in names if n.startswith(start)
                       and re.fullmatch(VERSION, n[len(start):])), key=numbers)

    @cache
    def plugins_at(ref):
        return components(tomllib.loads(git('show', f'{ref}:plugin.toml')))

    @cache
    def pages(path):
        return [item for page in gh(REPO + path, '--paginate', '--slurp') for item in page]

    included = {}

    def minor_since(base, folder):
        if not labels:
            return False
        commits = git('log', '--first-parent', '--format=%H', base + '..' + head, '--', folder)
        minor = False
        for sha in commits.splitlines():
            for pr in pages(f'/commits/{sha}/pulls'):
                if not (pr.get('merged_at') and pr['base']['ref'] == 'main' and pr['merge_commit_sha'] == sha):
                    continue
                included[pr['number']] = pr['title']
                minor |= minor_at_merge(pages(f'/issues/{pr["number"]}/events'), pr['merged_at'])
        return minor

    def version_boundary(name, current, previous, end):
        # A busy main can already have another change when the reviewed version is first tagged.
        history = git('log', '--first-parent', '--format=%H', previous + '..' + end, '--', 'plugin.toml')
        for sha in history.splitlines():
            if plugins_at(sha).get(name, (None,))[0] == current and plugins_at(sha + '^').get(name, (None,))[0] != current:
                return sha
        return end

    rows, tag_rows = [], []
    engine_tags = versions(tags, ENGINE)
    if git('ls-tree', '--name-only', head, '--', ENGINE_PROJECT):
        releases = {r['tag_name']: r for r in pages('/releases')}
        published = versions([n for n, r in releases.items() if not r['draft']], ENGINE)
        engine_project = git('show', f'{head}:{ENGINE_PROJECT}')
        current = tomllib.loads(engine_project)['project']['version']
        project = tomllib.loads(git('show', f'{head}:{PROJECT}'))['project']
        pin, = [pin_version(dep) for dep in project['dependencies'] if dep.startswith(PACKAGE)]
        latest = engine_tags[-1] if engine_tags else None
        base = prefix(ENGINE) + latest if latest else None
        changed = not base or engine_changed(base, head, git)
        if changed or numbers(current) > numbers(latest or '0.0.0'):
            minor = bool(base and minor_since(base, ENGINE_DIR))
            version = current if not latest or numbers(current) > numbers(latest) else bump(latest, minor)
            why = 'engine source changed' if changed else 'major version edited'
            while prefix(ENGINE) + version in releases or version in engine_tags:
                draft = releases.get(prefix(ENGINE) + version, {})
                if draft.get('draft') and version not in engine_tags:
                    target = draft['target_commitish']
                    updated = replace_version(engine_project.encode(), 'project', version)
                    branch = stage_branch(head, [addition(ENGINE_PROJECT, updated)])
                    if ref_sha(branch, gh) == target:
                        break
                version = bump(version)
            rows.append(dict(name=ENGINE, current=pin, version=version, why=why))
        elif published and published[-1] != pin:
            version = published[-1]
            rows.append(dict(name=ENGINE, current=pin, version=version, why='published engine pin', published=True))
        if rows and pin in engine_tags and pin != latest:
            minor_since(prefix(ENGINE) + pin, ENGINE_DIR)

    for name, (current, folder) in plugins_at(head).items():
        tagged = versions(tags, name)
        latest = tagged[-1] if tagged else None
        if latest and numbers(current) < numbers(latest):
            raise ValueError(f'{name} version {current} is below tagged version {latest}')
        if latest != current:
            tag_rows.append(dict(name=name, version=current))
            base = version_boundary(name, current, prefix(name) + latest, head) if latest else head
        else:
            base = prefix(name) + latest
            if len(tagged) >= 2:
                base = version_boundary(name, current, prefix(name) + tagged[-2], base)
        changed = differs(git, base, head, folder)
        pin_change = folder == ADDON and any(r['name'] == ENGINE for r in rows)
        if changed or pin_change:
            minor = minor_since(base, folder)
            why = 'release: minor' if minor else ('folder changed' if changed else 'engine pin changed')
            rows.append(dict(name=name, current=current, version=bump(current, minor), why=why))
    return dict(head=head, releases=rows, tags=tag_rows, prs=sorted(included.items()))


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


def set_pin(data, path, version):
    if path == PROJECT:
        pattern = rb'(?m)^([ \t]*")atlan-analytics-engine(?:==[^"]+| @ [^"]+)(")'
        project = tomllib.loads(data.decode())['project']
        old, = [dep for dep in project['dependencies'] if dep.startswith(PACKAGE)]
        replacement = old.replace(pin_version(old), version)
    else:
        pattern = rb'(?m)^()atlan-analytics-engine==[\w.+-]+(?=[ \t#\r\n]|$)()'
        replacement = f'{PACKAGE}=={version}'
    updated, count = re.subn(pattern, lambda m: m[1] + replacement.encode() + m[2], data)
    if count != 1:
        raise ValueError(f'Expected one engine pin in {path}')
    return updated


def set_versions(data, rows):
    source = tomllib.loads(data.decode())
    tables = {source['plugin']['name']: 'plugin'}
    for key in ('addons', 'mods'):
        tables.update((entry['name'], f'[{key}]') for entry in source.get(key, []))
    for row in rows:
        if row['name'] != ENGINE:
            data = replace_version(data, tables[row['name']], row['version'], row['name'])
    return data


def apply(plan, root=Path('.'), run=subprocess.run):
    if not plan['releases']:
        return
    manifest = root / 'plugin.toml'
    manifest.write_bytes(set_versions(manifest.read_bytes(), plan['releases']))
    if version := engine_version(plan):
        project = root / ENGINE_PROJECT
        project.write_bytes(replace_version(project.read_bytes(), 'project', version))
        for path in (PROJECT, CONSTRAINTS):
            target = root / path
            target.write_bytes(set_pin(target.read_bytes(), path, version))
        run([sys.executable, 'tools/lock_metrics_runtime.py', '--keep-recorded-cutoff'], cwd=root, check=True)
    run([sys.executable, 'tools/build.py'], cwd=root, check=True)


def check_pr(base, head, git=git_cmd, release_branch=False):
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
        pins = [tuple(line for line in lines if line.startswith(PACKAGE))
                for lines in (dependencies, constraints)]
        return versions, pins

    before, pins = snapshot(base)
    after, updated = snapshot(head)
    old_lock, new_lock = engine_lock(base, git), engine_lock(head, git)
    if release_branch:
        rows = [dict(name=name, version=v) for name, v in after.items() if v != before.get(name)]
        check_release_diff(base, head, rows, git)
        return [f"Merging tags {r['name']} {r['version']}" if r['name'] != ENGINE
                else f"Merging pins the published engine {r['version']}" for r in rows]
    migration = pins[1] == updated[1] and source_only_change(old_lock, new_lock, pins[0], updated[0])
    if old_lock and old_lock != new_lock and not migration:
        raise ValueError(GUARD)
    for name in before.keys() & after.keys():
        if before[name] != after[name] and after[name] != f'{numbers(before[name])[0] + 1}.0.0':
            raise ValueError(GUARD)
    if not migration and any(old and old != new for old, new in zip(pins, updated)):
        raise ValueError(GUARD)
    return preview(base, head, before, after, git)


def check_release_diff(base, head, rows, git):
    generated = build.generated_files(build.load())
    lock = ADDON + '/uv.lock'
    changes = git('diff', '--raw', '--no-renames', '-z', base, head).rstrip('\0').split('\0')
    for entry, path in zip(changes[::2], changes[1::2]):
        old_mode, mode = entry.split()[:2]
        if mode != '100644' or old_mode != ':100644' and not (old_mode == ':000000' and path in generated):
            raise ValueError(f'Unexpected release file type or mode change: {path}')
        if path == lock:
            continue
        if path in generated:
            if (build.sync({path: generated[path]}, build.ROOT, check=True)
                    or git('show', f'{head}:{path}') != generated[path]):
                raise ValueError(f'Generated file differs from build output: {path}')
            continue
        if path not in ('plugin.toml', ENGINE_PROJECT, PROJECT, CONSTRAINTS):
            raise ValueError(f'Unexpected release path: {path}')
        before = git('show', f'{base}:{path}').encode()
        after = git('show', f'{head}:{path}').encode()
        if path == 'plugin.toml':
            expected = set_versions(before, rows)
        else:
            version = tomllib.loads(git('show', f'{head}:{ENGINE_PROJECT}'))['project']['version']
            expected = replace_version(before, 'project', version) if path == ENGINE_PROJECT else set_pin(before, path, version)
        if expected != after:
            raise ValueError(f'Unexpected release changes in {path}')


def source_only_change(old, new, before, after):
    if not old or not new or before == after or old[0] != new[0] or len(old[2]) != 1 or len(new[2]) != 1:
        return False
    version = old[0]
    url = wheel_url(version)
    direct, registry = (f'{PACKAGE} @ {url}',), (f'{PACKAGE}=={version}',)
    (asset, digest), = new[2]
    if old[2][0][1] != digest or not re.fullmatch('sha256:[a-f0-9]{64}', digest):
        return False
    if before == registry and after == direct:
        return new[1] == {'url': url} and asset == url
    return (before == direct and after == registry and new[1] == {'registry': 'https://pypi.org/simple'}
            and asset.startswith('https://files.pythonhosted.org/packages/') and asset.endswith('/' + url.split('/')[-1]))


def engine_lock(ref, git):
    """The engine's entry in the plugin's uv.lock at a commit: version, index and files. None before it exists."""
    path = ADDON + '/uv.lock'
    if not git('ls-tree', '--name-only', ref, '--', path):
        return None
    entry = next((p for p in tomllib.loads(git('show', f'{ref}:{path}')).get('package', []) if p['name'] == PACKAGE), None)
    return entry and (entry.get('version'), entry.get('source'),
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
    if ENGINE in changed and analytics in changed:
        lines.append('Plugin code must work with the engine pinned now. New installs from main use that engine '
                     'until the release pull request merges.')
    return lines or ['This pull request releases nothing: it changes no plugin and not the engine.']


def tag(plan, sha, gh=gh_api):
    for row in plan['tags']:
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


def verify_wheel(lock, version, digest):
    packages = tomllib.loads(lock.read_text())['package']
    package, = [p for p in packages if p['name'] == PACKAGE and p['version'] == version]
    wheel, = package['wheels']
    name = f'atlan_analytics_engine-{version}-py3-none-any.whl'
    if (not re.fullmatch('[a-f0-9]{64}', digest) or wheel['hash'] != 'sha256:' + digest
            or not wheel['url'].endswith('/' + name)):
        raise ValueError('The locked engine wheel differs from the published wheel')


def ref_sha(branch, gh):
    entries = gh(f'{REPO}/git/matching-refs/heads/{branch}')
    return next((r['object']['sha'] for r in entries if r['ref'] == 'refs/heads/' + branch), None)


def prune_stages(head, gh=gh_api):
    prefix = 'refs/heads/release/stage-'
    stale = [ref for ref in gh(f'{REPO}/git/matching-refs/heads/release/stage-')
             if re.fullmatch(prefix + r'[0-9a-f]{40}-[0-9a-f]{24}', ref['ref'])
             and not ref['ref'].startswith(prefix + head + '-')]
    if not stale:
        return
    commits = {ref['object']['sha'] for ref in stale}
    for page in gh(REPO + '/releases', '--paginate', '--slurp'):
        for item in page:
            if (item['draft'] and item['target_commitish'] in commits and item['author']['login'] == 'github-actions[bot]'
                    and re.fullmatch('analytics-engine-v' + VERSION, item['tag_name'])):
                gh(f"{REPO}/releases/{item['id']}", '-X', 'DELETE')
    for ref in stale:
        gh(f"{REPO}/git/{ref['ref']}", '-X', 'DELETE')


def create_branch(branch, sha, gh):
    gh(REPO + '/git/refs', '--input', '-', payload={'ref': 'refs/heads/' + branch, 'sha': sha})


def open_prs(repo, gh):
    pages = gh(REPO + '/pulls?state=open&base=main&per_page=100', '--paginate', '--slurp')
    return [pr for page in pages for pr in page if pr['user']['login'] == 'github-actions[bot]'
            and pr['head']['repo'] and pr['head']['repo']['full_name'] == repo
            and pr['head']['ref'].startswith(NEXT)]


def pr_text(plan):
    rows = plan['releases']
    title = 'Release ' + ', '.join(f"{r['name']} {r['version']}" for r in rows if r['name'] != ENGINE)
    lines = [f"- {r['name']} {r['current']} to {r['version']} ({r['why']})" for r in rows]
    if digest := plan.get('hash'):
        lines += ['', f'Engine {engine_version(plan)} wheel SHA256: {digest}']
    if plan['prs']:
        lines += ['', 'Included pull requests', '']
        lines.extend(f'- #{number} {title}' for number, title in plan['prs'])
    lines += ['', 'Merging this tags the release.', 'Contains only versions, generated manifests and the engine pin.']
    return title, '\n'.join(lines)


def stage_branch(head, additions):
    # A content-derived ref survives a lost response, including after createCommitOnBranch.
    key = hashlib.sha256(json.dumps(additions, sort_keys=True).encode()).hexdigest()[:24]
    return f'release/stage-{head}-{key}'


def stage_commit(head, repo, additions, headline, gh=gh_api, unchanged=False):
    branch = stage_branch(head, additions)
    sha = ref_sha(branch, gh)
    if not sha:
        create_branch(branch, head, gh)
    elif sha != head:
        commit = gh(f'{REPO}/commits/{sha}')
        if [p['sha'] for p in commit['parents']] != [head] or commit['commit']['message'] != headline:
            raise ValueError('Unexpected release staging commit')
        expected = {}
        for f in additions:
            data = base64.b64decode(f['contents'])
            expected[f['path']] = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if any(f['sha'] != expected.get(f['filename']) for f in commit['files']):
            raise ValueError('Unexpected file in release staging commit')
        if set(expected) != {f['filename'] for f in commit['files']}:
            # A hand-edited engine major already has the requested version on main.
            if commit['files'] or not unchanged:
                raise ValueError('Incomplete release staging commit')
        return sha, branch
    data = {'branch': {'repositoryNameWithOwner': repo, 'branchName': branch},
            'expectedHeadOid': head, 'message': {'headline': headline}, 'fileChanges': {'additions': additions}}
    query = ('mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) '
             '{ commit { oid } } }')
    response = gh('graphql', '--input', '-', payload={'query': query, 'variables': {'input': data}})
    return response['data']['createCommitOnBranch']['commit']['oid'], branch


def addition(path, data):
    return {'path': path, 'contents': base64.b64encode(data).decode()}


def stage_engine(plan, repo, git=git_cmd, gh=gh_api):
    version = engine_version(plan)
    if not engine_to_publish(plan):
        return git('rev-parse', prefix(ENGINE) + version + '^{commit}'), ''
    data = git('show', f"{plan['head']}:{ENGINE_PROJECT}").encode()
    updated = replace_version(data, 'project', version)
    return stage_commit(plan['head'], repo, [addition(ENGINE_PROJECT, updated)], f'Release {ENGINE} {version}', gh,
                        unchanged=data == updated)


def update_pr(plan, repo, sha, gh=gh_api):
    if ref_sha('main', gh) != plan['head']:
        return None
    pulls = open_prs(repo, gh)
    if not plan['releases']:
        for pr in pulls:
            gh(f"{REPO}/pulls/{pr['number']}", '-X', 'PATCH', '--input', '-', payload={'state': 'closed'})
        return None
    if not sha or sha == plan['head']:
        raise ValueError('The release branch needs its own commit')
    branch = pulls[0]['head']['ref'] if pulls else NEXT
    before = ref_sha(branch, gh)
    if before and before != sha:
        try:
            gh(f'{REPO}/git/refs/heads/{branch}', '-X', 'PATCH', '--input', '-', payload={'sha': sha, 'force': True})
        except subprocess.CalledProcessError as error:
            if not re.search(r'workflow|HTTP 403', error.stderr or '', re.I):
                raise
            branch = NEXT + '-' + sha[:12]
            before = ref_sha(branch, gh)
            if before and before != sha:
                raise ValueError(f'Release branch {branch} already exists at another commit')
    if not before:
        create_branch(branch, sha, gh)
    title, body = pr_text(plan)
    details = {'title': title, 'body': body}
    pr = next((p for p in pulls if p['head']['ref'] == branch), None)
    if pr is None:
        pr = gh(REPO + '/pulls', '--input', '-', payload={**details, 'base': 'main', 'head': branch})
    elif any(pr[k] != v for k, v in details.items()):
        gh(f"{REPO}/pulls/{pr['number']}", '-X', 'PATCH', '--input', '-', payload=details)
    for old in pulls:
        if old['number'] != pr['number']:
            gh(f"{REPO}/issues/{old['number']}/comments", '--input', '-',
               payload={'body': f"Replaced by #{pr['number']}."})
            gh(f"{REPO}/pulls/{old['number']}", '-X', 'PATCH', '--input', '-', payload={'state': 'closed'})
    return branch


def publish_engine(version, sha, dist, gh=gh_api, run=subprocess.run, opener=urlopen):
    tag_name = prefix(ENGINE) + version
    wheel = wheel_url(version).rsplit('/', 1)[1]
    names = [wheel, f'atlan_analytics_engine-{version}.tar.gz']
    hashes = {n: hashlib.sha256((dist / n).read_bytes()).hexdigest() for n in names}
    sums = dist / 'SHA256SUMS'
    sums.write_text(''.join(f'{digest}  {name}\n' for name, digest in hashes.items()))
    releases = gh(REPO + '/releases', '--paginate', '--slurp')
    existing = next((r for page in releases for r in page if r['tag_name'] == tag_name), None)
    if not existing:
        run(['gh', 'release', 'create', tag_name, '--draft', '--target', sha, '--title', tag_name,
             '--notes', f'Analytics engine {version}'], check=True)
    if not existing or existing['draft']:
        if existing and existing['target_commitish'] != sha:
            raise ValueError('The draft targets another engine commit')
        run(['gh', 'release', 'upload', tag_name, *[str(dist / n) for n in names], str(sums), '--clobber'], check=True)
        run(['gh', 'release', 'edit', tag_name, '--draft=false'], check=True)
    for name in [*names, sums.name]:
        with opener(f'{ASSETS}{tag_name}/{name}', timeout=60) as asset:
            if hashlib.file_digest(asset, 'sha256').digest() != hashlib.sha256((dist / name).read_bytes()).digest():
                raise ValueError(f'Published {name} differs from the build')
    return hashes[wheel]


def release_context(event, repo, branch, head, gh=gh_api):
    if not branch.startswith(NEXT):
        return False
    if pr := event.get('pull_request'):
        return (pr['user']['login'] == 'github-actions[bot]' and pr['head']['repo']['full_name'] == repo
                and pr['base']['ref'] == 'main' and pr['head']['ref'] == branch)
    if not any(p['head']['ref'] == branch and p['head']['sha'] == head for p in open_prs(repo, gh)):
        raise ValueError('Release branch dispatch needs an open pull request from github-actions[bot]')
    return True


def output(**values):
    if 'GITHUB_OUTPUT' not in os.environ:
        return
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as stream:
        for key, value in values.items():
            print(f'{key}={value}', file=stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    plan = commands.add_parser('plan')
    plan.add_argument('--json', type=Path)
    plan.add_argument('--head', default='HEAD')
    plan.add_argument('--no-labels', action='store_true')
    commands.add_parser('prune-stages')
    check = commands.add_parser('check-pr')
    check.add_argument('--base', required=True)
    check.add_argument('--head', default='HEAD')
    for name in ('tag', 'stage-engine', 'publish', 'apply', 'pr'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--plan', type=Path, required=True)
        if name in ('tag', 'publish'):
            cmd.add_argument('--sha', required=True)
        if name == 'publish':
            cmd.add_argument('--dist', type=Path, required=True)
    args = parser.parse_args()
    repo = os.getenv('GITHUB_REPOSITORY', '')
    if args.command == 'check-pr':
        event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text()) if 'GITHUB_EVENT_PATH' in os.environ else {}
        branch = event.get('pull_request', {}).get('head', {}).get('ref', os.getenv('GITHUB_REF_NAME', ''))
        bot = release_context(event, repo, branch, git_cmd('rev-parse', args.head))
        print('\n'.join(check_pr(args.base, args.head, release_branch=bot)))
        return
    if args.command == 'prune-stages':
        head = git_cmd('rev-parse', 'HEAD')
        if ref_sha('main', gh_api) == head:
            prune_stages(head)
        return
    if args.command == 'plan':
        plan = make_plan(args.head, labels=not args.no_labels)
        if args.json:
            args.json.write_text(json.dumps(plan))
        for tag_row in plan['tags']:
            print('Tag {name} {version}'.format(**tag_row))
        for row in plan['releases']:
            print('{name} {current} -> {version} ({why})'.format(**row))
        output(head=plan['head'], engine=engine_version(plan) or '')
        return
    plan = json.loads(args.plan.read_text())
    if args.command == 'apply':
        apply(plan)
    elif args.command == 'tag':
        tag(plan, args.sha)
    elif args.command == 'stage-engine':
        sha, _ = stage_engine(plan, repo)
        output(sha=sha)
    elif args.command == 'publish':
        output(digest=publish_engine(engine_version(plan), args.sha, args.dist))
    else:
        sha = None
        if ref_sha('main', gh_api) != plan['head']:
            return
        if plan['releases']:
            if version := engine_version(plan):
                digest = os.environ['WHEEL_SHA256']
                verify_wheel(Path(ADDON) / 'uv.lock', version, digest)
                plan['hash'] = digest
            generated = build.generated_files(build.load())
            allowed = {'plugin.toml', ENGINE_PROJECT, PROJECT, CONSTRAINTS, ADDON + '/uv.lock', *generated}
            tracked = git_cmd('diff', '--name-only', '-z', 'HEAD').split('\0')
            untracked = git_cmd('ls-files', '--others', '--exclude-standard', '-z').split('\0')
            files = set(filter(None, tracked)) | (set(untracked) & generated.keys())
            if files - allowed:
                raise ValueError('Unexpected files in the release diff')
            additions = [addition(p, Path(p).read_bytes()) for p in sorted(files)]
            if not additions:
                raise ValueError('Expected a release diff')
            sha, _ = stage_commit(plan['head'], repo, additions, pr_text(plan)[0])
        branch = update_pr(plan, repo, sha)
        if branch:
            output(branch=branch, sha=sha)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.stderr or f'{error.cmd[0]} failed ({error.returncode})')
    except (ValueError, OSError) as error:
        sys.exit(str(error))
