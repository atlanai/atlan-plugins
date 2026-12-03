"""Every check, declared once where it is written, and how a scenario names the checks it runs.

A check is a function decorated with @check: its id, dimension, what it validates, when it can apply (in words,
and as `applies(run)`), its limits, and the commit of PR #275 it must pass from (`since`: before it, on an arm graded
with an earlier `--commit`, the check reads n/a). Every check is a gate. A scenario names every check under its dimension:
`run`, `skip: <reason>`, or its limits (which also run it). A limit with no default must be set by the scenario.

    checks:
      workflow:
        stops-reached: run
        resume-rebuilds-nothing: {skip: "one session"}
      cost:
        cost-within-limits: {minutes: 15, cost_usd: 4, tokens: 12000000}

A check the scenario does not name, a name the grader does not know, a check under another dimension, a skip
without a reason, or a limit a check does not have is refused, so a new check makes every scenario decide about it. The README's table is markdown(), kept equal to it by a test:

    python3 evals/atlan-analytics/scenarios/grade.py --catalog
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

DIMENSIONS = ('workflow', 'delivery', 'outcome', 'numbers', 'wording', 'cost', 'failures', 'safety')
REQUIRED = object()   # a limit the scenario must set: a hard number per journey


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
    kind: str                      # 'gate': every check holds in every run it applies to
    validates: str
    when: str                      # when it can apply, in words
    applies: Callable              # run -> (bool, reason when it does not)
    fn: Callable                   # run -> Result
    limits: dict = field(default_factory=dict)
    since: int = 0                 # the commit of PR #275 it must pass from


CHECKS: dict[str, Check] = {}


def always(run):
    return True, ''


def check(cid, dimension, validates, when='always', applies=always, limits=None, kind='gate', since=0):
    assert dimension in DIMENSIONS and kind == 'gate', cid

    def register(fn):
        assert cid not in CHECKS, f'{cid} declared twice'
        CHECKS[cid] = Check(cid, dimension, kind, validates, when, applies, fn, dict(limits or {}), since)
        return fn
    return register


def plan(spec: dict) -> dict:
    """The scenario's checks: {id: limits} to run and {id: reason} to skip, read from `checks:` by dimension."""
    from . import checks  # noqa: F401  registers every check
    block = spec.get('checks') or {}
    run, skip, problems, seen = {}, {}, [], set()
    for dim, entries in block.items():
        if dim not in DIMENSIONS:
            problems.append(f'no dimension {dim} (dimensions: {", ".join(DIMENSIONS)})')
            continue
        for cid, value in (entries or {}).items():
            if cid not in CHECKS:
                problems.append(f'no check named {cid}')
                continue
            if CHECKS[cid].dimension != dim:
                problems.append(f'{cid} is a {CHECKS[cid].dimension} check, not {dim}')
            if cid in seen:
                problems.append(f'{cid} named twice')
            seen.add(cid)
            if isinstance(value, dict) and 'skip' in value:
                if not str(value['skip'] or '').strip():
                    problems.append(f'skip {cid}: give the reason')
                skip[cid] = value['skip']
                continue
            given = value if isinstance(value, dict) else {}
            if value != 'run' and not isinstance(value, dict):
                problems.append(f'{cid}: run, {{skip: <reason>}} or its limits, not {value!r}')
            extra = sorted(set(given) - set(CHECKS[cid].limits))
            if extra:
                problems.append(f'{cid} has no limit {", ".join(extra)} (limits: {", ".join(CHECKS[cid].limits) or "none"})')
            limits = {**CHECKS[cid].limits, **given}
            unset = [k for k, v in limits.items() if v is REQUIRED]
            if unset:
                problems.append(f'{cid} needs its limits set: {", ".join(unset)}')
            run[cid] = limits
    missing = [cid for cid in CHECKS if cid not in seen]
    if missing:
        problems.append(f'not named: {", ".join(missing)} (each under its dimension: run, a skip with its reason, or its limits)')
    if problems:
        raise ValueError('checks: ' + '; '.join(problems))
    return {'run': run, 'skip': skip}


def markdown() -> str:
    """The checks by dimension, as the README shows them."""
    from . import checks  # noqa: F401  registers every check
    rows = []
    for dim in DIMENSIONS:
        rows += ['', f'**{dim}**', '', '| Check | What it validates | Can apply when | Limits |', '| --- | --- | --- | --- |']
        for c in (c for c in CHECKS.values() if c.dimension == dim):
            lim = ', '.join(f'`{k}` ' + ('set by the scenario' if v is REQUIRED else str(v)) for k, v in c.limits.items())
            when = c.when + (f' (from commit {c.since})' if c.since else '')
            rows.append(f'| `{c.id}` | {c.validates} | {when} | {lim} |')
    return '\n'.join(rows).strip()
