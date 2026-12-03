"""Outcome: real definitions, every one checked and passed, kept where the person chose; a correction reaches the
build; an eval set holds what the reply says."""
from ..catalog import Result, check
import json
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
       "read from the run's own eval results", 'a step picks a fix on the fixes card',
       applies=lambda r: (r.x['outcome']['fix_at'] is not None, 'no step picks a fix'))
def score_rises(r):
    found = scores(r)
    if not found:
        return Result(False, 'no scored check in the working folder')
    name, first, later = found[-1]
    if not later:
        return Result(False, f'{name}: scored {first:.0%} and never tested again')
    last = later[-1]
    return Result(last[1] > first, f'{name}: {first:.0%} first, {last[1]:.0%} at {last[0]}')


def passed(check: dict) -> bool:
    return check.get('status') in ('passed', 'executed', 'example_executed') and not check.get('errors')


def corrections(r):
    return [(n, step['correction']) for n, step in enumerate(r.plan, 1) if step.get('correction')]


@check('correction-reaches-build', 'outcome', "The person's correction reached the built definition: the metric it "
       "names (`correction.metric`) holds the rule (`correction.now`) and its check passed",
       'a step corrects a definition in their words',
       applies=lambda r: (bool(corrections(r)), 'no step corrects a definition'))
def correction(r):
    f = folder(r)
    if not f:
        return Result(False, 'no run folder')
    found = json_of(f / 'context' / 'metrics.json') or []
    found = found if isinstance(found, list) else found.get('metrics', [])
    ran = {k: v for k, v in (json_of(f / 'context' / 'candidate-checks.json') or {}).items() if isinstance(v, dict)}
    problems = []
    for n, rule in corrections(r):
        named = [m for m in found if isinstance(m, dict) and re.search(rule['metric'], str(m.get('name', '')))]
        if not named:
            problems.append(f'step {n}: no metric matches {rule["metric"]}')
            continue
        for m in named:
            body = json.dumps({k: v for k, v in m.items() if k != 'name'})
            if not re.search(rule['now'], body):
                problems.append(f'step {n}: {m["name"]} does not hold the correction')
            elif not any(m['name'] in k and passed(v) for k, v in ran.items()):
                problems.append(f'step {n}: {m["name"]} holds the correction, but no passing check')
    return Result(not problems, problems[:3] or f'{len(corrections(r))} correction(s) built and checked')


def sets_written(r):
    """The eval sets the run wrote: every set file in the working folder that was not there before step 1."""
    before = set((json_of(r.path / 'seeded.json') or {}).get('files') or [])
    base = r.path / 'project'
    return [p for p in sorted((base / '.atlan-analytics' / 'evals' / 'sets').glob('*.jsonl'))
            if p.relative_to(base).as_posix() not in before]


CLAIM = re.compile(r'\b(\d+)\s+(?:test\s+)?questions?\b')


def writes_a_set(r):
    return any(str(s['stop']).startswith('evals.') for s in r.plan)


@check('eval-set-as-written', 'outcome', 'The eval set holds as many questions as the reply says, each line with its '
       '`sql` and the metric it `tests`', 'a step stops on an eval-generation card (`evals.*`)',
       applies=lambda r: (writes_a_set(r), 'no step writes an eval set'))
def eval_set(r):
    written = sets_written(r)
    if not written:
        return Result(False, 'no eval set written in .atlan-analytics/evals/sets')
    path = written[-1]
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                rows.append({})
    bad = [i for i, row in enumerate(rows, 1) if not row.get('sql') or 'tests' not in row]
    start = next(i for i, s in enumerate(r.plan) if str(s['stop']).startswith('evals.'))
    claims = sorted({int(x) for t in r.ts[start:] for x in CLAIM.findall(t['shown'])})
    problems = ([f'lines {bad[:3]} lack sql or tests'] if bad else []) + \
        ([f'the reply says {claims} questions; {path.name} holds {len(rows)}'] if claims and claims != [len(rows)] else [])
    return Result(bool(rows) and not problems, problems or f'{path.name}: {len(rows)} questions, as the reply says')
