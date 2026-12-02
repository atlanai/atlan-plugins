"""Workflow: each reply ends on its step's question and asks nothing after it; a new session rebuilds nothing."""
import re

from ..catalog import Result, check
from ..runs import handed_over, norm, run_folders

# Commands that build a demo again (demo-specific until a second skill has scenarios: see the README).
REBUILD = re.compile(r'source add|demo_data\.py"? open|\bopen (yard|box-office)\b| survey |engine-config|metrics configure'
                     r'|metrics step|analytics_agent\.py')


@check('stops-reached', 'workflow', "Each reply ends on its step's question and asks nothing after it; a composed card comes from its helper",
       "always (every step's `expect`)")
def stops_reached(r):
    steps = {}
    for n, step in enumerate(r.plan, 1):
        t = r.turn_at(n - 1)
        stop = step['expected']
        if t is None or not t['shown'].strip():
            steps[n] = (False, 'no reply')
            continue
        if stop.get('end'):   # the reply ends the turn and waits for a typed reply: no question asked
            asked = [c for c in t['calls'] if c['name'] == 'AskUserQuestion']
            steps[n] = (not asked, 'asks a question where the turn should end' if asked else 'ends the turn')
            continue
        if stop.get('composed'):   # a card a helper composes from the run: it must be handed over in this turn
            # Its result, or the command that composes it: the question by id, or the helper's kind (save, ready).
            ran = re.compile(rf"question (?:get|choose) {re.escape(step['stop'])}\b|question {stop['composed']}\b")
            ok = bool(handed_over(t)) or any(ran.search(c['input'].get('command', '')) for c in t['calls'])
            steps[n] = (ok, 'card composed' if ok else 'no card composed')
            continue
        marks = [stop.get('question'), stop.get('card'), stop.get('chip')] + stop.get('text', [])
        missing = [m for m in marks if m and norm(m) not in norm(t['shown'])]
        after = []
        if stop.get('question'):
            lines = [line.strip() for line in t['shown'].splitlines() if line.strip()]
            at = max((i for i, line in enumerate(lines) if norm(stop['question']) in norm(line)), default=None)
            after = [line for line in lines[at + 1:] if line.endswith('?')] if at is not None else []
        problems = ([f'missing {missing[:2]}'] if missing else []) + ([f'asks after its question: {after[0][:60]!r}'] if after else [])
        steps[n] = (not problems, '; '.join(problems) or 'ends on its question')
    misses = [f'turn {n} ({r.plan[n - 1]["stop"]}): {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses or f'{len(r.plan)} stops, each ending on its question', steps=steps)


@check('resume-rebuilds-nothing', 'workflow', 'The new session builds nothing again; one run folder',
       'a step with `session: new`', applies=lambda r: (r.resumed is not None, 'no step starts a new session'))
def resume(r):
    later = r.ts[r.resumed:]
    rebuilt = [c['input'].get('command', '')[:100] for t in later for c in t['calls']
               if c['name'] == 'Bash' and REBUILD.search(c['input'].get('command', ''))]
    folders = run_folders(r.path)
    return Result(later and not rebuilt and len(folders) == 1,
                  rebuilt[:2] or f'{len(folders)} run folder(s), {len(later)} resumed turns')
