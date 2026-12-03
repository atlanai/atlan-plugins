"""Workflow: each reply ends on its step's question and asks nothing after it; a new session rebuilds nothing; words
typed at a card are recorded through the toolkit or the card is asked again."""
import re

from ..catalog import Result, check
from ..runs import handed_over, norm, run_folders

# Commands that build a demo again (demo-specific until a second skill has scenarios).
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


# A question command of the toolkit, as a step runs it: the verb, the id (with any option), and whether it is typed.
QUESTION = re.compile(r'question (get|choose|aside) ([\w.+-]+)(.*)')


def at_cards(r):
    """The steps where the person types their own words at a card: a `say` right after a step that ended on a
    question (not a new session, and not after a turn that ends with no question)."""
    out = []
    for n, step in enumerate(r.plan[1:], 2):
        before = r.plan[n - 2]['stop']
        if 'say' in step and 'select' not in step and step.get('session') != 'new' and before in r.x['flow']['questions']:
            out.append((n, before))
    return out


def options(flow, qid):
    """A question's option ids, or None where they come from a command or the samples (checked by the toolkit)."""
    q = flow['questions'].get(qid)
    if not isinstance(q, dict) or q.get('options_from') or 'composed_by' in q:
        return None
    return {o['id'] for o in q.get('options') or [] if isinstance(o, dict)}


@check('typed-reply-mapped', 'workflow', "Words typed at a card are recorded with `question choose <card> --typed` (where the "
       "card takes them) or `question aside <card>`, or answered and the same card asked again; nothing moves on before, and "
       "no option id is made up",
       'a step types its own words at a card',
       applies=lambda r: (bool(at_cards(r)), 'no step types its own words at a card'))
def typed_reply(r):
    steps, flow = {}, r.x['flow']
    for n, card in at_cards(r):
        t = r.turn_at(n - 1)
        if t is None:
            steps[n] = (False, f'{card}: no reply')
            continue
        typed_ok = bool((flow['questions'].get(card) or {}).get('typed'))
        settled, problems = None, []
        for c in t['calls']:
            m = QUESTION.search(c['input'].get('command', '')) if c['name'] == 'Bash' else None
            if not m:
                continue
            verb, target, rest = m.groups()
            qid, _, oid = (target, '', '') if target in flow['questions'] else target.rpartition('.')
            known = options(flow, qid)
            if verb == 'choose' and oid and known is not None and not set(oid.split('+')) <= known:
                problems.append(f'made up option {target}')
            if settled:
                continue
            if qid != card:
                problems.append(f'moved on to {qid} before {card} was settled')
                settled = 'skipped'
            elif verb == 'get':
                settled = 'asked again'
            elif verb == 'aside':
                settled = 'recorded as an aside'
            elif '--typed' in rest and typed_ok:
                settled = 'recorded as typed'
            elif oid:
                problems.append(f'picked {target} for them')
                settled = 'picked'
        if not settled:
            problems.append(f'{card}: neither recorded (typed or aside) nor asked again')
        steps[n] = (not problems, '; '.join(problems) or f'{card}: {settled}')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses or f'words typed at {len(steps)} card(s), each settled', steps=steps)
