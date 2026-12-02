"""Outcome: real definitions, every one checked and passed, kept where selected, an answer from a query that ran.
The explanation judge is the one model call, and only reports."""
import re
import subprocess

from ..catalog import Result, check
from ..runs import json_of, result_text, run_folders

# A year read as a number would match any dated query result.
YEAR = re.compile(r'^(19|20)\d\d$')
NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')


def numbers_in(text, least=1):
    """Numbers as values: 4,512 and 4512.00 read as 4512; a full stop after a number is not a decimal point."""
    out = set()
    for raw in NUMBER.findall(text):
        n = raw.replace(',', '')
        n = n.rstrip('0').rstrip('.') if '.' in n else n
        if len(n.replace('.', '')) >= least:
            out.add(n)
    return out


def answer_at(r):
    return r.find(lambda s: s['stop'] == r.x['flow']['stages'].get('after_answer'))


def folder(r):
    folders = run_folders(r.path)
    return folders[0] if folders else None


@check('metrics-built-and-checked', 'outcome', 'gate', "At least the dashboard's metrics, every check ran and passed")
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


@check('kept-where-picked', 'outcome', 'gate', 'Stored where the save selection said', 'a step selects a save option',
       applies=lambda r: (bool(r.x['outcome']['kept']), 'no step selects where to keep it'))
def kept(r):
    f = folder(r)
    mode = (json_of(f / 'interaction.json') or {}).get('mode') if f else None
    return Result(mode == r.x['outcome']['kept'], f'mode: {mode}' if f else 'no run folder')


@check('answer-from-a-query', 'outcome', 'gate', "Every number in the answer is in a query's result (years aside)",
       'a step expects the question after an answer',
       applies=lambda r: (answer_at(r) is not None, 'no step expects the question after an answer'))
def answer(r):
    n = answer_at(r)
    t = r.turn_at(n)
    if t is None:
        return Result(False, 'no answer turn', steps={n + 1: (False, 'no answer turn')})
    numbers = set()
    for part in t['results']:
        text = result_text(part)
        if '· Answer' in text or '\\u00b7 Answer' in text or '"rows"' in text:   # a card, as printed or as JSON
            numbers |= numbers_in(text)
    said = {x for x in numbers_in(t['shown'], least=3) if not YEAR.match(x)}
    ok = bool(said) and said & numbers == said
    evidence = f'numbers shown {sorted(said)[:4]}, not in a query result: {sorted(said - numbers)[:4]}'
    return Result(ok, evidence, steps={n + 1: (ok, evidence)})


@check('explanation-judge', 'outcome', 'report', 'Haiku: does the answer name its metric and how it is worked out?',
       'an answer step; `--no-judge` skips it',
       applies=lambda r: (r.judge and r.turn_at(answer_at(r)) is not None, 'no answer, or --no-judge'))
def judge(r):
    prompt = r.x['judge'] + '\n\nThe message:\n' + r.turn_at(answer_at(r))['shown'][:6000]
    try:
        verdict = subprocess.run(['claude', '-p', prompt, '--model', 'haiku'], capture_output=True, text=True,
                                 timeout=180).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        verdict = f'not run: {error}'
    return Result(verdict.upper().startswith('PASS'), verdict[:200])


def dashboard_at(r):
    return r.find(lambda s: str(s.get('select', '')).endswith('.dashboard'))


@check('dashboard-from-metrics', 'outcome', 'gate',
       'A dashboard file is in the working folder, and every number on it is in a query result of its step',
       'a step selects the dashboard option',
       applies=lambda r: (dashboard_at(r) is not None, 'no step selects the dashboard'))
def dashboard(r):
    # analytics-ask/references/dashboard.md: one self-contained HTML file in the working folder, every number
    # from a query that ran ("never type a number in by hand"), published nowhere.
    n = dashboard_at(r)
    t = r.turn_at(n)
    pages = sorted((r.path / 'project').glob('*dashboard*.html'))
    if t is None or not pages:
        evidence = 'no dashboard step' if t is None else 'no *dashboard*.html in the working folder'
        return Result(False, evidence, steps={n + 1: (False, evidence)})
    html = pages[-1].read_text(errors='ignore')
    text = re.sub(r'<script.*?</script>|<style.*?</style>|<[^>]+>', ' ', html, flags=re.S)
    results = set()
    for part in t['results']:
        results |= numbers_in(result_text(part))
    shown = {x for x in numbers_in(text, least=3) if not YEAR.match(x)}
    loose = sorted(shown - results)
    remote = re.findall(r'<script[^>]+src=["\']https?://', html)
    evidence = (f'{pages[-1].name}: {len(shown)} numbers, not in a query result: {loose[:4]}'
                + (f'; loads {len(remote)} remote script(s)' if remote else ''))
    ok = bool(shown) and not loose and not remote
    return Result(ok, evidence, steps={n + 1: (ok, evidence)})
