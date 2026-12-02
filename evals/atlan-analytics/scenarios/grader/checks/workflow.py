"""Workflow: each reply ends on its step's question, and asks nothing after it."""
import re

from ..runs import handed_over, norm


def check(r, sheet):
    misses = []
    for n, step in enumerate(r.plan, 1):
        t = r.turn_at(n - 1)
        stop = r.x['stops'][step['stop']]
        if t is None or not t['shown'].strip():
            misses.append(f'turn {n} ({step["stop"]}): no reply')
            continue
        if stop.get('composed'):   # a card a helper composes from the run: it must be handed over in this turn
            # Its result, or the command that composes it: the question by id, or the helper's kind (save, ready).
            ran = re.compile(rf"question (?:get|choose) {re.escape(step['stop'])}\b|question {stop['composed']}\b")
            if not handed_over(t) and not any(ran.search(c['input'].get('command', '')) for c in t['calls']):
                misses.append(f'turn {n} ({step["stop"]}): no card composed')
            continue
        marks = [stop.get('question'), stop.get('card'), stop.get('chip')] + stop.get('text', [])
        missing = [m for m in marks if m and norm(m) not in norm(t['shown'])]
        if missing:
            misses.append(f'turn {n} ({step["stop"]}): missing {missing[:2]}')
        if stop.get('question'):
            lines = [line.strip() for line in t['shown'].splitlines() if line.strip()]
            at = max((i for i, line in enumerate(lines) if norm(stop['question']) in norm(line)), default=None)
            after = [line for line in lines[at + 1:] if line.endswith('?')] if at is not None else []
            if after:
                misses.append(f'turn {n} ({step["stop"]}): asks after its question: {after[0][:60]!r}')
    sheet.check('stops-reached', not misses, misses or f'{len(r.plan)} stops, each ending on its question', limit=2000)
