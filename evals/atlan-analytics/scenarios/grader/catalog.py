"""Every check, declared once where it is written, and how a scenario names the checks it runs.

A check is a function decorated with @check: its id, dimension, whether it gates, what it validates, when it can
apply (in words, and as `applies(run)`), and its limits with their defaults. A scenario names every check in its
`checks:` block, to run or to skip with a reason, and may change a check's limits:

    checks:
      run: [stops-reached, errors-recovered, ...]
      skip: {questions-as-plain-lines: "the host has a question tool"}
      limits: {errors-recovered: {errors_max: 3}}

A check the scenario does not name, or a name the grader does not know, is refused, so a new check makes every
scenario decide about it. The README's table is markdown(), kept equal to it by a test:

    python3 evals/atlan-analytics/scenarios/grade.py --catalog
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

DIMENSIONS = ('workflow', 'setup', 'cost', 'failures', 'outcome', 'copy', 'ui')
# Across runs a gate holds in every run it applies to; a report in this share of them.
REPORT_SHARE = 0.8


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
    when: str                      # when it can apply, in words
    applies: Callable              # run -> (bool, reason when it does not)
    fn: Callable                   # run -> Result
    limits: dict = field(default_factory=dict)


CHECKS: dict[str, Check] = {}


def always(run):
    return True, ''


def check(cid, dimension, kind, validates, when='always', applies=always, limits=None):
    assert dimension in DIMENSIONS and kind in ('gate', 'report'), cid

    def register(fn):
        assert cid not in CHECKS, f'{cid} declared twice'
        CHECKS[cid] = Check(cid, dimension, kind, validates, when, applies, fn, dict(limits or {}))
        return fn
    return register


def plan(spec: dict) -> dict:
    """The scenario's checks: {id: limits} to run and {id: reason} to skip. Refuses a check it does not name, a
    name the grader does not know, and a limit a check does not have."""
    from . import checks  # noqa: F401  registers every check
    block = spec.get('checks') or {}
    run, skip, limits = list(block.get('run') or []), dict(block.get('skip') or {}), dict(block.get('limits') or {})
    problems = []
    named = run + list(skip)
    unknown = sorted(set(named) - set(CHECKS))
    if unknown:
        problems.append(f'no check named {", ".join(unknown)}')
    missing = [cid for cid in CHECKS if cid not in named]
    if missing:
        problems.append(f'not named: {", ".join(missing)} (put each under run, or under skip with a reason)')
    both = sorted(set(run) & set(skip))
    if both:
        problems.append(f'both run and skipped: {", ".join(both)}')
    problems += [f'skip {cid}: give the reason' for cid, why in skip.items() if not str(why or '').strip()]
    for cid, values in limits.items():
        if cid not in run:
            problems.append(f'limits for {cid}, which does not run')
        elif cid in CHECKS:
            extra = sorted(set(values) - set(CHECKS[cid].limits))
            if extra:
                problems.append(f'{cid} has no limit {", ".join(extra)} (limits: {", ".join(CHECKS[cid].limits) or "none"})')
    if problems:
        raise ValueError('checks: ' + '; '.join(problems))
    return {'run': {cid: {**CHECKS[cid].limits, **limits.get(cid, {})} for cid in run if cid in CHECKS}, 'skip': skip}


def markdown() -> str:
    from . import checks  # noqa: F401  registers every check
    rows = ['| Check | Dimension | Kind | What it validates | Can apply when | Limits |', '| --- | --- | --- | --- | --- | --- |']
    rows += [f'| `{c.id}` | {c.dimension} | {c.kind} | {c.validates} | {c.when} | '
             f'{", ".join(f"`{k}` {v}" for k, v in c.limits.items()) or ""} |' for c in CHECKS.values()]
    return '\n'.join(rows)
