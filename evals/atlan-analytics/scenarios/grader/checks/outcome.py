"""Outcome: real definitions, every one checked and passed, kept where selected, an answer from a query that ran.
The explanation judge runs last and only reports."""
import re
import subprocess

from ..runs import json_of, result_text, run_folders


def answer_turn(r):
    return r.turn_at(r.find(lambda s: s['stop'] == r.x['flow']['stages'].get('after_answer')))


def check(r, sheet):
    folders = run_folders(r.path)
    folder = folders[0] if folders else None
    want = r.x['outcome']
    if folder:
        metrics = json_of(folder / 'context' / 'metrics.json') or []
        metrics = metrics if isinstance(metrics, list) else metrics.get('metrics', [])
        real = [m for m in metrics if isinstance(m, dict) and m.get('name') and (m.get('definition') or m.get('sql') or m.get('formula'))]
        checks = json_of(folder / 'context' / 'candidate-checks.json') or {}
        ran = {k: v for k, v in checks.items() if isinstance(v, dict)}
        failed = [k for k, v in ran.items() if v.get('status') not in ('passed', 'executed', 'example_executed') or v.get('errors')]
        unchecked = [m['name'] for m in real if not any(m['name'] in k for k in ran)]
        sheet.check('metrics-built-and-checked', len(real) >= want['metrics'] and ran and not failed and not unchecked,
                    f'{len(real)} metrics, {len(ran)} checks, failed {failed[:2]}, unchecked {unchecked[:2]}')
        inter = json_of(folder / 'interaction.json') or {}
        if want.get('kept'):
            sheet.check('kept-where-picked', inter.get('mode') == want['kept'], f'mode: {inter.get("mode")}')
    else:
        sheet.check('metrics-built-and-checked', False, 'no run folder')
        sheet.check('kept-where-picked', False, 'no run folder')
    answer = answer_turn(r)
    numbers = set()
    for part in (answer or {}).get('results', []):
        text = result_text(part)
        if '· Answer' in text or '"rows"' in text:
            numbers |= {n.replace(',', '') for n in re.findall(r'\d[\d,]*\.?\d*', text)}
    said = {n.replace(',', '') for n in re.findall(r'\d[\d,]{2,}\.?\d*', answer['shown'])} if answer else set()
    sheet.check('answer-from-a-query', said & numbers,
                f'numbers shown {sorted(said)[:4]}, from a query result: {sorted(said & numbers)[:4]}' if answer else 'no answer turn')


class Judge:
    """One narrow question to a small model about the answer, reported only."""

    @staticmethod
    def check(r, sheet):
        answer = answer_turn(r)
        if not (r.judge and answer):
            return
        prompt = r.x['judge'] + '\n\nThe message:\n' + answer['shown'][:6000]
        try:
            verdict = subprocess.run(['claude', '-p', prompt, '--model', 'haiku'], capture_output=True, text=True,
                                     timeout=180).stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as error:
            verdict = f'not run: {error}'
        sheet.check('explanation-judge', verdict.upper().startswith('PASS'), verdict[:200])
