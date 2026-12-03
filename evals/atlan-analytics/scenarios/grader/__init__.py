"""The scenario grader: checks in code, each declared once with @check (catalog.py), grouped by dimension.

    runs.py      reading a run: turns, the blocks tools handed over, the task list
    expect.py    what each step should show, read from what the plugin ships
    arm.py       the arm's own scripts (by path) and commands, read from its plugins
    catalog.py   @check, the limits, and the table the README shows
    checks/      one module per dimension: workflow, delivery, outcome, numbers, wording, cost, failures
    codex_runs.py  a Codex run (host.json says so) read into the same turns

Every check writes a row: pass, fail, skipped (with the scenario's reason), or n/a with the reason it does not apply. A check made of one look per step
also writes its result on each step, so a failure points at the scenario line behind it. Every gate has unit test
cases where it fails (tools/tests/test_scenario_grader.py).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from pathlib import Path

from . import checks  # noqa: F401  registers every check, in dimension order
from . import arm as arms
from .catalog import CHECKS, plan as read_plan
from .codex_runs import host as host_of
from .expect import expand, labelled_from, sent
from .runs import turns


@dataclass
class Run:
    """One run, read once, with what its scenario expects."""
    spec: dict
    path: Path
    x: dict
    ts: list
    plan_: dict
    at: int = 0                    # the arm's commit in PR #275 (`--commit`): 0 for main and commit 0
    arm: Path | None = None        # the arm's own plugins folder, which its scripts and commands are read from

    @property
    def host(self):
        return host_of(self.path)

    @property
    def roots(self):
        # Where the host loaded the plugins (host.json), and for a Codex run recorded before it said so, its install.
        host = dict(self.host)
        host['plugin_roots'] = list(host.get('plugin_roots') or []) + sorted(
            str(p) for name in arms.PLUGINS for p in (self.path / 'codex-home' / 'plugins' / 'cache').glob(f'*/{name}/*'))
        return arms.roots(self.arm, host) if self.arm else []

    def plugin_script(self, command):
        """The plugin script a shell command runs, matched by path (arm.py), else None."""
        return arms.plugin_script(command, self.roots)

    @property
    def named(self):
        return arms.named(str(self.arm)) if self.arm else frozenset()

    @property
    def project(self):
        return self.path / 'project'

    @property
    def plan(self):
        return self.x['turns']

    def limit(self, cid, name):
        return self.plan_['run'][cid][name]

    def turn_at(self, i):
        return self.ts[i] if i is not None and i < len(self.ts) else None

    def find(self, test):
        return next((i for i, s in enumerate(self.plan) if test(s)), None)

    @property
    def resumed(self):
        return self.find(lambda s: s.get('session') == 'new')

    @property
    def finished(self):
        return len(self.ts) == len(self.plan) and not (self.path / 'FAILED').exists()

    @property
    def shown_all(self):
        return '\n'.join(t['shown'] for t in self.ts)


class Sheet:
    """A run's grades: one row per check, and each step's results."""

    def __init__(self, plan, labels=None):
        self.rows = []
        self.labels = labels or {}
        self.steps = [{'step': n, **{k: s[k] for k in ('say', 'select', 'session') if k in s}, 'expect': s['stop'],
                       'checks': {}} for n, s in enumerate(plan, 1)]

    def as_json(self):
        return {'checks': self.rows, 'steps': self.steps, **({'labels': self.labels} if self.labels else {})}


def grade(spec: dict, run: Path, plugins: Path, at: int = 0) -> Sheet:
    """Every check on one run. `plugins` is the arm's; `at` its commit in PR #275 (F stops and checks from a later
    commit read n/a)."""
    if host_of(run).get('question_tool') is False:   # the run's host had no question tool (Codex): grade it as plain chat
        spec = {**spec, 'setup': {**spec['setup'], 'question_tool': False}}
    arm = Path(plugins)
    plugins, note = labelled_from(spec, plugins)   # the arm's own plugins, or the repository's with a note
    words = sent(spec, plugins)
    checks = read_plan(spec)
    r = Run(spec, run, expand(spec, plugins, at), turns(run, words), checks, at, arm)
    sheet = Sheet(r.plan, {'plugins': str(plugins), **({'note': note} if note else {})})
    for c in CHECKS.values():
        row = {'id': c.id, 'dimension': c.dimension, 'gate': c.kind == 'gate'}
        if c.id in checks['skip']:
            sheet.rows.append({**row, 'status': 'skipped', 'pass': True, 'evidence': checks['skip'][c.id]})
            continue
        if c.since > at:
            sheet.rows.append({**row, 'status': 'n/a', 'pass': True,
                               'evidence': f'must pass from commit {c.since}; this arm is graded at commit {at}'})
            continue
        applies, reason = c.applies(r)
        if not applies:
            sheet.rows.append({**row, 'status': 'n/a', 'pass': True, 'evidence': reason})
            continue
        res = c.fn(r)
        row.update(status='pass' if res.ok else 'fail', evidence=str(res.evidence)[:2000 if res.steps else 300])
        row['pass'] = bool(res.ok)
        if res.value is not None:
            row['value'] = res.value
        sheet.rows.append(row)
        for n, (ok, evidence) in (res.steps or {}).items():
            sheet.steps[n - 1]['checks'][c.id] = {'pass': bool(ok), 'evidence': str(evidence)[:200]}
    return sheet


def fmt(v) -> str:
    return f'{v:,.0f}' if abs(v) >= 100 else f'{v:g}'


def aggregate(sheets: list[Sheet]) -> list[dict]:
    """Across runs: a check holds in every run it applies to. A measured check is shown on its median and each run's
    value; another that failed shows the first failing run's evidence."""
    rows = {}
    for n, sheet in enumerate(sheets, 1):
        for row in sheet.rows:
            agg = rows.setdefault(row['id'], {**row, 'passes': 0, 'runs': 0, 'values': [], 'failing': None, 'na': None})
            if row['status'] in ('n/a', 'skipped'):
                agg['na'] = agg['na'] or row['evidence']
                agg['quiet'] = row['status']
                continue
            agg['passes'] += row['pass']
            agg['runs'] += 1
            if 'value' in row:
                agg['values'].append(row['value'])
            if not row['pass'] and agg['failing'] is None:
                agg['failing'] = f'run {n}: {row["evidence"]}'
    for agg in rows.values():
        values, failing, na = agg.pop('values'), agg.pop('failing'), agg.pop('na')
        agg.pop('value', None)
        quiet = agg.pop('quiet', 'n/a')
        if not agg['runs']:
            agg.update(status=quiet, evidence=na)
            continue
        agg['pass'] = agg['passes'] == agg['runs']
        agg['status'] = 'pass' if agg['pass'] else 'fail'
        if values and all(isinstance(v, dict) for v in values):
            agg['evidence'] = 'median ' + ', '.join(f'{k} {fmt(statistics.median(v[k] for v in values))}' for k in values[0]) + \
                f' over {len(values)} runs'
        elif values:
            agg['evidence'] = f'median {fmt(statistics.median(values))} over {len(values)} runs ({", ".join(fmt(v) for v in values)})'
        elif failing:
            agg['evidence'] = failing
    return list(rows.values())


def aggregate_steps(sheets: list[Sheet]) -> list[dict]:
    """Each step with the checks that failed on it, and in how many runs."""
    out = []
    for i, step in enumerate(sheets[0].steps):
        failed = {}
        for sheet in sheets:
            for cid, res in sheet.steps[i]['checks'].items():
                if not res['pass']:
                    failed.setdefault(cid, {'runs': 0, 'evidence': res['evidence']})['runs'] += 1
        out.append({k: v for k, v in step.items() if k != 'checks'} | {'failed': failed})
    return out
