"""Every check, declared once where it is written, and the limits a scenario may change.

A check is a function decorated with @check: its id, dimension, whether it gates, what it validates, and when it
applies, as words for people and as `applies(run)` for the grader. A check that does not apply still writes its
row, as n/a with the reason, so silence never reads as a pass. The README's table is markdown(), kept equal to it
by a test:

    python3 evals/atlan-analytics/scenarios/grade.py --catalog
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

DIMENSIONS = ('workflow', 'setup', 'cost', 'failures', 'outcome', 'copy', 'ui')

# The limits a scenario may override under `grading:`, with their defaults. The time promise is not one: it is the
# sample's own ("About 15 to 20 minutes"), so the check follows the picker's words.
LIMITS = {
    'tokens_vs_baseline': 1.2,     # tokens at most this times the baseline's median
    'errors_max': 2,               # tool errors in a run, each recovered
    'tasks_open_at_end': 2,        # task-list items still open when the first session ends (save, ask)
    'report_share': 0.8,           # a report check holds in this share of runs; a gate in every run
}


@dataclass
class Result:
    ok: bool
    evidence: object = ''
    value: object = None           # a measured check's number (or numbers), judged on its median across runs
    steps: dict | None = None      # step number -> (ok, evidence), for a check made of one look per step


@dataclass
class Check:
    id: str
    dimension: str
    kind: str                      # 'gate' or 'report'
    validates: str
    when: str                      # when it applies, in words
    applies: Callable              # run -> (bool, reason when it does not)
    fn: Callable                   # run -> Result


CHECKS: dict[str, Check] = {}


def always(run):
    return True, ''


def check(cid, dimension, kind, validates, when='always', applies=always):
    assert dimension in DIMENSIONS and kind in ('gate', 'report'), cid

    def register(fn):
        assert cid not in CHECKS, f'{cid} declared twice'
        CHECKS[cid] = Check(cid, dimension, kind, validates, when, applies, fn)
        return fn
    return register


def limits(spec: dict) -> dict:
    """The grader's limits with the scenario's overrides; a name the grader does not know is refused."""
    overrides = spec.get('grading') or {}
    unknown = sorted(set(overrides) - set(LIMITS))
    if unknown:
        raise ValueError(f'grading: no limit named {", ".join(unknown)} (limits: {", ".join(LIMITS)})')
    return {**LIMITS, **overrides}


def markdown() -> str:
    from . import checks  # noqa: F401  registers every check
    rows = ['| Check | Dimension | Kind | What it validates | Applies when |', '| --- | --- | --- | --- | --- |']
    rows += [f'| `{c.id}` | {c.dimension} | {c.kind} | {c.validates} | {c.when} |' for c in CHECKS.values()]
    rows += ['', '| Limit | Default |', '| --- | --- |'] + [f'| `{k}` | {v} |' for k, v in LIMITS.items()]
    return '\n'.join(rows)
