"""The scenario grader: checks in code, grouped by what they look at, each named in catalog.py.

    runs.py      reading a run: turns, the blocks tools handed over, the task list
    expect.py    what each step should show, read from what the plugin ships
    catalog.py   every check and limit, the one list the README and the rows are checked against
    checks/      one module per dimension: workflow, setup, cost, failures, outcome, copy, ui

A check with nothing to look at fails: silence is not a pass. Every gate has unit test cases where it fails
(tools/tests/test_scenario_grader.py).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from pathlib import Path

from . import catalog
from .expect import expand, sent
from .runs import turns


class Sheet:
    """A run's rows. A row's dimension and kind come from the catalog, so a row cannot disagree with it."""

    def __init__(self):
        self.rows = []

    def check(self, cid, ok, evidence='', limit=300, value=None):
        dimension, kind, *_ = catalog.CHECKS[cid]
        row = {'id': cid, 'dimension': dimension, 'pass': bool(ok), 'gate': kind == 'gate', 'evidence': str(evidence)[:limit]}
        if value is not None:
            row['value'] = value
        self.rows.append(row)


@dataclass
class Run:
    """One run, read once, with what its scenario expects."""
    spec: dict
    path: Path
    x: dict
    ts: list
    limits: dict
    baseline: list = field(default_factory=list)
    judge: bool = True

    @property
    def plan(self):
        return self.x['turns']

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


def grade(spec: dict, run: Path, plugins: Path, baseline: list[Path] | None = None, judge: bool = True) -> Sheet:
    from .checks import ORDER
    words = sent(spec, plugins)
    r = Run(spec, run, expand(spec, plugins), turns(run, words), catalog.limits(spec),
            [turns(b, words) for b in baseline or []], judge)
    sheet = Sheet()
    for module in ORDER:
        module.check(r, sheet)
    return sheet


def fmt(v) -> str:
    return f'{v:,.0f}' if abs(v) >= 100 else f'{v:g}'


def aggregate(sheets: list[Sheet]) -> list[dict]:
    """Gates hold in every run; reports in 80% of runs. A measured check is shown on its median across runs;
    any other check that failed in some run shows the first failing run's evidence."""
    rows = {}
    for n, sheet in enumerate(sheets, 1):
        for row in sheet.rows:
            agg = rows.setdefault(row['id'], {**row, 'passes': 0, 'runs': 0, 'values': [], 'failing': None})
            agg['passes'] += row['pass']
            agg['runs'] += 1
            if 'value' in row:
                agg['values'].append(row['value'])
            if not row['pass'] and agg['failing'] is None:
                agg['failing'] = f'run {n}: {row["evidence"]}'
    for agg in rows.values():
        agg['pass'] = agg['passes'] == agg['runs'] if agg['gate'] else agg['passes'] >= 0.8 * agg['runs']
        values, failing = agg.pop('values'), agg.pop('failing')
        agg.pop('value', None)
        if values and all(isinstance(v, dict) for v in values):
            agg['evidence'] = 'median ' + ', '.join(f'{k} {fmt(statistics.median(v[k] for v in values))}' for k in values[0]) + \
                f' over {len(values)} runs'
        elif values and all(v is not None for v in values):
            agg['evidence'] = f'median {fmt(statistics.median(values))} over {len(values)} runs ({", ".join(fmt(v) for v in values)})'
        elif failing:
            agg['evidence'] = failing
    return list(rows.values())
