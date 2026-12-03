"""Workflow: each reply ends on its step's question and asks nothing after it; a new session rebuilds nothing; words
typed at a card are recorded through the toolkit or the card is asked again; a set runs only after its card."""
import re

from ..catalog import Result, check
from ..runs import handed_over, norm, run_folders
from .failures import PLUGIN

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

# A shell command of the model's own that writes a file: a redirect, tee, an in-place edit, a copy, move or delete,
# or a script that opens a file to write.
WRITES = re.compile(r'(?<![<>&\d])>{1,2}(?!&)|\btee\b|\bsed\s+-i|\b(?:cp|mv|rm|touch)\s|open\([^)]*[\'"][wa]|write_text|json\.dump\b')
EDITS = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
# A question command of the toolkit: its verb and target (`get <card>`, `choose <option>`, or a helper's kind).
CARD = re.compile(r'question ((?:get|choose|aside) [\w.+-]+|[a-z_]+)\b')


def changes(r):
    """The steps marked `change: true`: the person revises a choice the flow has already recorded."""
    return [n for n, step in enumerate(r.plan, 1) if step.get('change')]


@check('change-through-toolkit', 'workflow', "A change to an earlier choice goes through the toolkit: the model's own "
       "commands write nothing under the run folder, and the reply ends on a flow card (the open one or the card that "
       "records the choice)",
       'a step marked `change: true`',
       applies=lambda r: (bool(changes(r)), 'no step is marked as a change'))
def change_through_toolkit(r):
    steps, flow = {}, r.x['flow']
    composed = {(q.get('composed_by') or {}).get('kind'): qid for qid, q in flow['questions'].items()
                if isinstance(q, dict) and (q.get('composed_by') or {}).get('kind')}
    for n in changes(r):
        t = r.turn_at(n - 1)
        if t is None:
            steps[n] = (False, 'no reply')
            continue
        problems, last = [], None
        for c in t['calls']:
            if c['name'] in EDITS:
                path = str(c['input'].get('file_path') or c['input'].get('notebook_path') or '')
                if '.atlan-analytics' in path:
                    problems.append(f'{c["name"]} {path.split(".atlan-analytics", 1)[1][:60]}')
                continue
            cmd = c['input'].get('command', '') if c['name'] == 'Bash' else ''
            if cmd and not PLUGIN.search(cmd) and '.atlan-analytics' in cmd and WRITES.search(cmd):
                problems.append(f'wrote around the toolkit: {cmd[:60]}')
            m = CARD.search(cmd) if cmd else None
            if m:
                last = m.group(1)
        # The last question command shows a card: `question get <card>`, or the helper that composes one.
        card = last and (last.split()[1] if last.startswith('get ') else composed.get(last))
        if not card or card not in flow['questions']:
            problems.append(f'ends on question {last}' if last else 'does not end on a flow card')
        steps[n] = (not problems, '; '.join(problems[:3]) or f'through the toolkit, ending on {card}')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses or f'{len(steps)} change(s), each through the toolkit', steps=steps)


# What runs a set: the harness listing or scoring its questions, or an answering agent (its prompt asks for the answer's
# JSON) started.
RUNS_SET = re.compile(r'analytics_eval\.py"?\s+(?:todo|collect)\b')


def set_cards(r):
    """The steps whose reply must end on the card that asks to test a set (a card composed from CHECK show)."""
    return [n for n, step in enumerate(r.plan, 1)
            if 'CHECK show' in str((r.x['flow']['questions'].get(step['stop']) or {}).get('composed_from', ''))]


def runs_set(call):
    if call['name'] == 'Bash':
        return bool(RUNS_SET.search(call['input'].get('command', '')))
    return call['name'] in ('Agent', 'Task') and '"answer"' in str(call['input'].get('prompt', ''))


@check('set-card-before-run', 'workflow', "The turn that ends on the card asking to test a set runs nothing of the set "
       "first: no answering agent, no `todo` or `collect` before the person says yes",
       'a step expects the card that asks to test a set',
       applies=lambda r: (bool(set_cards(r)), 'no step expects the card that asks to test a set'))
def set_card_before_run(r):
    steps = {}
    for n in set_cards(r):
        t = r.turn_at(n - 1)
        if t is None:
            steps[n] = (False, 'no reply')
            continue
        ran = [c for c in t['calls'] if runs_set(c)]
        steps[n] = (not ran, f'ran the set before its card: {ran[0]["name"]}' if ran else 'stopped at the card')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses or f'{len(steps)} set card(s), nothing run before the yes', steps=steps)
