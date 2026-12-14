"""Bounded source detection. Detection is not a claim that a format was parsed."""
from pathlib import Path
import os
import re

SKIP = {'node_modules', 'venv', '__pycache__', 'dist', 'build', 'vendor'}
SENSITIVE = ('credential', 'secret', 'password', 'token', 'keychain')
# Keep the credential folders barred by Atlan's publish helper and local analytics profiles
# out of setup even when a person starts inside one. A hidden worktree can still be a project.
CREDENTIAL_DIRS = {'.ssh', '.aws', '.gnupg', '.kube', '.docker', '.azure', 'gcloud',
                   '.snowflake', '.databricks', '.dbt'}


def in_credential_folder(workspace):
    # Match complete words in ancestors, so e.g. a project under "tokenization" is unaffected.
    for part in workspace.parts:
        name = part.lower()
        if name in CREDENTIAL_DIRS or any(word.removesuffix('s') in SENSITIVE for word in re.split('[^a-z0-9]+', name)):
            return True
    return False


def source_kind(path):
    path = Path(path)
    suffix, name = path.suffix.lower(), path.name.lower()
    if name == 'dim_measure.csv' or name.endswith(('.metric-catalogue.json', '.metric-catalogue.csv')):
        return 'metric_catalogue'
    if suffix in ('.pbix', '.pbit', '.bim'):
        return 'powerbi'
    if suffix in ('.tmdl', '.pbip', '.pbir') or name in ('page.json', 'visual.json', 'report.json', 'pages.json'):
        return 'powerbi_project'
    if suffix in ('.twb', '.tds', '.twbx', '.tdsx'):
        return 'tableau'
    if name.endswith('.coverage.json'):
        # A history pull's coverage sidecar (`querylog.jsonl.coverage.json`) counts what the pull left out: it is part of
        # that history, never a second source (0.9.74 read "Find your sources: 2 found" for one table).
        return None
    if suffix == '.duckdb':
        return 'duckdb'
    if suffix in ('.sqlite', '.sqlite3'):
        return 'sqlite'
    if suffix in ('.jsonl', '.json', '.csv') and any(
            s in str(path).lower() for s in ('history', 'querylog', 'query_log')):
        return 'query_history'
    if suffix == '.sql':
        return 'saved_sql'
    if name == 'rowsets.json':
        return 'rowsets'
    if name == 'manifest.json' or suffix in ('.lkml', '.yml', '.yaml'):
        return 'model_candidate'
    if suffix in ('.js', '.ts') and any(p.lower() in ('cubes', 'cube') for p in path.parts[:-1]):
        return 'model_candidate'
    if suffix in ('.html', '.htm'):
        return 'dashboard_html'
    if suffix in ('.csv', '.parquet'):
        return 'data_file'
    return None


def discover(root, excluded=None, limit=5000, selected=None, *, listing=False):
    paths, inspected = [], 0
    if selected:
        kind = source_kind(selected)
        return ([(selected, kind)] if kind else []), False

    incomplete = False

    def skipped(_error):
        nonlocal incomplete
        incomplete = True

    def include(directory, name):
        child = directory / name
        if name.startswith('.') or name in SKIP or any(s in name.lower() for s in SENSITIVE):
            return False
        if listing and name.lower() in CREDENTIAL_DIRS:
            return False
        try:
            return not child.is_symlink() and not _plugin_files(directory, name) and child.resolve() != excluded
        except OSError as exc:
            # Testing for a plugin manifest can fail before os.walk enters a restricted folder.
            if not listing:
                raise
            skipped(exc)
            return False

    for directory, dirs, files in os.walk(root, followlinks=False, onerror=skipped if listing else None):
        dirs[:] = sorted(d for d in dirs if include(Path(directory), d))
        for name in sorted(files):
            inspected += 1
            if inspected > limit:
                return paths, True
            path = Path(directory) / name
            if name.startswith('.') or any(s in name.lower() for s in SENSITIVE):
                continue
            kind = source_kind(path.relative_to(root))
            try:
                if path.is_symlink():
                    continue
                # A Power BI fetch writes its own manifest.json beside the report, not a model.
                if kind == 'model_candidate' and name == 'manifest.json' and any(
                        (Path(directory) / d).is_dir() for d in ('reports', 'semanticModels')):
                    continue
                if kind and path.is_file():
                    paths.append((path, kind))
            except OSError as exc:
                if not listing:
                    raise
                skipped(exc)
    return paths, incomplete


def _plugin_files(directory, name):
    """A plugin's own test reports and demo assets, never a person's sources (walk 4 was offered two eval
    `report.html` files and a demo workbook): an `evals` folder, or a skill's `assets`."""
    folder = directory / name
    return (name == 'evals' or (name == 'assets' and (directory / 'SKILL.md').is_file())
            # An installed or checked-out plugin: its skills, scripts and test data are its own.
            or (folder / '.claude-plugin').is_dir() or ((folder / 'plugin.json').is_file() and (folder / 'skills').is_dir()))


# What each detected kind is to a person, and its place in the build order: reports and models
# hold agreed rules, query history shows what people ask, table data lets the rules run.
ROLES = {'powerbi': ('bi', 'Power BI report or model'), 'powerbi_project': ('bi', 'Power BI project'),
         'tableau': ('bi', 'Tableau workbook'), 'model_candidate': ('bi', 'semantic model'),
         'metric_catalogue': ('bi', 'governed metric catalogue'),
         'dashboard_html': ('bi', 'HTML dashboard'), 'query_history': ('history', 'past queries export'),
         'saved_sql': ('history', 'SQL files'), 'rowsets': ('data', 'saved row sets'),
         'duckdb': ('data', 'DuckDB database'), 'sqlite': ('data', 'SQLite database'),
         'data_file': ('data', 'data file')}
ORDER = ('bi', 'history', 'data')
# Where Analytics Agent's own demo lives in a working folder: never part of a person's setup.
DEMO = ('atlan-analytics-demo', 'analytics-agent-accelerator')


def summarize(root, limit=5000, per_role=12):
    """Names and sizes only, grouped by role in build order. Reads no file contents and creates
    nothing, so the setup survey can say what a folder offers before a run exists."""
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError('Select an existing folder to look in.')
    paths, limited = discover(root, limit=limit, listing=True)
    groups = {role: [] for role in ORDER}
    demo = 0
    for path, kind in paths:
        if any(part in DEMO for part in path.relative_to(root).parts):
            demo += 1
            continue
        try:
            size = path.stat().st_size
        except OSError:
            limited = True
            continue
        role, label = ROLES.get(kind, ('data', kind))
        groups[role].append({'path': path.relative_to(root).as_posix(), 'kind': kind, 'label': label,
                             'size_bytes': size})
    return {'folder': str(root), 'limited': limited, 'created': False, 'remote_writes': False,
            'demo_files_skipped': demo,
            'counts': {role: len(items) for role, items in groups.items()},
            'sources': {role: sorted(items, key=lambda i: (-i['size_bytes'], i['path']))[:per_role]
                        for role, items in groups.items()},
            'omitted': {role: max(0, len(items) - per_role) for role, items in groups.items()}}
