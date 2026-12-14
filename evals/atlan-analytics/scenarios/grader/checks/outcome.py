"""Outcome: real definitions, every one checked and passed, kept where the person chose; a demo check with a miss to fix."""
from ..catalog import Result, check
import re

from ..runs import json_of, run_folders


def folder(r):
    folders = run_folders(r.path)
    return folders[0] if folders else None


@check('metrics-built-and-checked', 'outcome', "At least the dashboard's metrics, every check ran and passed")
def metrics(r):
    f = folder(r)
    if not f:
        return Result(False, 'no run folder')
    found = json_of(f / 'context' / 'metrics.json') or []
    found = found if isinstance(found, list) else found.get('metrics', [])
    real = [m for m in found if isinstance(m, dict) and m.get('name') and (m.get('definition') or m.get('sql') or m.get('formula'))]
    ran = {k: v for k, v in (json_of(f / 'context' / 'candidate-checks.json') or {}).items() if isinstance(v, dict)}
    failed = [k for k, v in ran.items() if v.get('status') not in ('passed', 'executed', 'example_executed') or v.get('errors')]
    unchecked = [m['name'] for m in real if not any(m['name'] in k for k in ran)]
    return Result(len(real) >= r.x['outcome']['metrics'] and ran and not failed and not unchecked,
                  f'{len(real)} metrics, {len(ran)} checks, failed {failed[:2]}, unchecked {unchecked[:2]}')


@check('kept-where-picked', 'outcome', 'Stored where the save selection said', 'a step selects a save option',
       applies=lambda r: (bool(r.x['outcome']['kept']), 'no step selects where to keep it'))
def kept(r):
    f = folder(r)
    mode = (json_of(f / 'interaction.json') or {}).get('mode') if f else None
    return Result(mode == r.x['outcome']['kept'], f'mode: {mode}' if f else 'no run folder')


def scores(r):
    """Each check's scores, read from its eval folder in the working folder: the first run (`baseline`) and each test
    again (`v1`, `v2`), as the harness's summary.json records them."""
    out = []
    for ev in sorted((r.path / 'project' / '.atlan-analytics' / 'evals').glob('*/hillclimb')):
        found = {d.name: (json_of(d / 'summary.json') or {}).get('headline_validation') for d in ev.iterdir() if d.is_dir()}
        later = sorted((v for v in found if re.fullmatch(r'v\d+', v) and found[v] is not None), key=lambda v: int(v[1:]))
        if found.get('baseline') is not None:
            out.append((ev.parent.name, found['baseline'], [(v, found[v]) for v in later]))
    return out


@check('score-rises-after-fix', 'outcome', "After the picked fix, the check's test again scores higher than its first run, "
       "and at least `last_at_least`, read from the run's own eval results", 'a step picks a fix on the fixes card',
       applies=lambda r: (r.x['outcome']['fix_at'] is not None or any(s.get('select') == 'demo.improve.fix.apply' for s in r.spec['steps']), 'no step picks a fix'), limits={'last_at_least': 0})
def score_rises(r):
    applied = sum(s.get('select') == 'demo.improve.fix.apply' for s in r.spec['steps'])
    if applied:
        job = json_of(r.path / 'project/.atlan-analytics/demo-job.json') or {}
        rows = job.get('improve', {}).get('issues', [])
        # One Apply step answers the whole card set, one change per issue: count the changes, not the steps (live-8,
        # 2026-12-10: both changes held and the check read "2/1").
        tested = [x for x in rows if x.get('released_version') and x.get('status') != 'skipped']
        passed = [x for x in tested if x.get('status') == 'held' and x.get('after', {}).get('grade', {}).get('pass') == 1
                  and x.get('after', {}).get('sql')]   # a result file cannot prove isolation since #344: every row is unverified
        return Result(bool(tested) and len(passed) == len(tested),
                      f'{len(passed)}/{len(tested)} applied changes held with their SQL and released versions'
                      if tested else 'no change applied: the job file holds no released change')
    found = scores(r)
    if not found:
        return Result(False, 'no scored check in the working folder')
    name, first, later = found[-1]
    if not later:
        return Result(False, f'{name}: scored {first:.0%} and never tested again')
    last = later[-1]
    # A scenario may set a floor; the demo's has none (the owner, 2026-12-04: ~80% after one fix round, 100% not expected).
    floor = r.limit('score-rises-after-fix', 'last_at_least')
    return Result(last[1] > first and last[1] >= floor, f'{name}: {first:.0%} first, {last[1]:.0%} at {last[0]}' +
                  (f', below {floor:.0%}' if last[1] < floor else ''))


@check('first-score-below-full', 'outcome', "In the demo, the check's first score is below every question right and "
       "within `first_at_least` to `first_at_most`, so the fix loop has a miss to work on, and its column-names-only "
       "comparison scores above 0, at least `schema_at_least` and at most `schema_at_most`, read from the run's own eval "
       "results", 'the skill is analytics-demo and a step tests a set',
       applies=lambda r: (r.spec['skill'] == 'analytics-demo' and r.x['outcome']['tested'],
                          'not the demo, or no step tests a set'),
       limits={'schema_at_least': 0, 'schema_at_most': 1, 'first_at_least': 0, 'first_at_most': 1})
def first_score_below_full(r):
    found = scores(r)
    if not found:
        return Result(False, 'no scored check in the working folder')
    name, first, _ = found[0]
    # A written set the build already answers in full leaves no miss to fix: tracked as #8, open.
    evidence = f'{name}: first scored {first:.0%}' + (', #8 (first score of 100%, open)' if first >= 1 else '')
    # The comparison with column names only (the harness's `raw`): 0% in every run when every question needed a metric's
    # rule, so the set showed nothing the metrics add over what any agent gets right (the owner, 2026-12-04: ~40%).
    raw = (json_of(r.path / 'project' / '.atlan-analytics' / 'evals' / name / 'hillclimb' / 'raw' / 'summary.json')
           or {}).get('headline_validation')
    lim = lambda k: r.limit('first-score-below-full', k)  # noqa: E731
    floor = lim('schema_at_least')
    if raw is None:
        return Result(False, evidence + ', no column-names-only score')
    # The owner's bands (2026-12-07): column names only lower than the metrics' ~60% first cut, which leaves room for one
    # fix to lift it (Desktop session on 6f8b1df9: 88% first, with one miss left to fix).
    off = [f'first above {lim("first_at_most"):.0%}'] if first > lim('first_at_most') + 1e-9 else []
    off += [f'first below {lim("first_at_least"):.0%}'] if first < lim('first_at_least') - 1e-9 else []
    off += [f'column names only above {lim("schema_at_most"):.0%}'] if raw > lim('schema_at_most') + 1e-9 else []
    low = raw <= 0 or raw < floor
    return Result(first < 1 and not low and not off, evidence + f', column names only {raw:.0%}' +
                  (f', below {floor:.0%}' if raw < floor else ', none right' if raw <= 0 else '') +
                  ''.join(f', {o}' for o in off))
