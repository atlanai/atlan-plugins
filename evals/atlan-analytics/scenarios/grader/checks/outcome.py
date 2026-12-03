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
       applies=lambda r: (r.x['outcome']['fix_at'] is not None, 'no step picks a fix'), limits={'last_at_least': 0})
def score_rises(r):
    found = scores(r)
    if not found:
        return Result(False, 'no scored check in the working folder')
    name, first, later = found[-1]
    if not later:
        return Result(False, f'{name}: scored {first:.0%} and never tested again')
    last = later[-1]
    # The demo's fix loop ends with every question right (audit #15, 2026-12-03): the scenario sets the floor.
    floor = r.limit('score-rises-after-fix', 'last_at_least')
    return Result(last[1] > first and last[1] >= floor, f'{name}: {first:.0%} first, {last[1]:.0%} at {last[0]}' +
                  (f', below {floor:.0%}' if last[1] < floor else ''))


@check('first-score-below-full', 'outcome', "In the demo, the check's first score is below every question right, and at "
       "most `at_most`, so the fix loop has misses to work on, read from the run's own eval results",
       'the skill is analytics-demo and a step tests a set',
       applies=lambda r: (r.spec['skill'] == 'analytics-demo' and r.x['outcome']['tested'],
                          'not the demo, or no step tests a set'), limits={'at_most': 0.99})
def first_score_below_full(r):
    found = scores(r)
    if not found:
        return Result(False, 'no scored check in the working folder')
    name, first, _ = found[0]
    # A written set the build already answers in full leaves no miss to fix: tracked as #8, open.
    # The demo's first score starts low enough to show the fix loop's worth (audit #15, 2026-12-03: hard questions near
    # 40%): the scenario sets the ceiling.
    ceiling = r.limit('first-score-below-full', 'at_most')
    return Result(first < 1 and first <= ceiling, f'{name}: first scored {first:.0%}' +
                  (', #8 (first score of 100%, open)' if first >= 1 else f', above {ceiling:.0%}' if first > ceiling else ''))
