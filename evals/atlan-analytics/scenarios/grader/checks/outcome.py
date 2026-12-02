"""Outcome: real definitions, every one checked and passed, kept where the person chose."""
from ..catalog import Result, check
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
