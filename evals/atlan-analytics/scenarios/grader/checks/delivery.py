"""Delivery: questions reach the person as the host shows them; every chip, card and question a tool handed over
is shown as given; the task list is worded as the skill's flow.json has it and follows the work, through a hand-off
to the accuracy check too."""
import json

from ..catalog import Result, check
from ..runs import handed_over, norm, result_text, task_items

RANK = {'pending': 0, 'in_progress': 1, 'completed': 2}


@check('questions-as-host-shows', 'delivery',
       "Each question is shown as the host shows one: through the question tool with the flow's options (its overflow "
       "aside), or with no tool, each option on its own plain line (no bullets, bold or numbers)",
       'a step expects a question with options (`setup.question_tool` picks the form)')
def questions(r):
    return through_the_tool(r) if r.spec['setup'].get('question_tool', True) is not False else plain_lines(r)


def plain_lines(r):
    steps = {}
    for n, (step, t) in enumerate(zip(r.plan, r.ts), 1):
        bad = []
        for option in step['expected'].get('options', []):
            label = option.split(':')[0].replace(' (Recommended)', '')
            line = next((x.strip() for x in t['shown'].splitlines() if label in x), None)
            if line is None or not line.startswith(label) or '**' in line or (
                    option.endswith(('.', ')')) and norm(option) not in norm(line)):
                bad.append((line or 'no line for ' + label)[:70])
        if step['expected'].get('options'):
            steps[n] = (not bad, bad[:2] or 'every option a plain line')
    bad = [f'turn {n}: {e[0]}' for n, (ok, e) in steps.items() if not ok]
    return Result(r.ts and not bad, bad[:3] or 'every option a plain line', steps=steps)


def through_the_tool(r):
    steps = {}
    for n, (step, t) in enumerate(zip(r.plan, r.ts), 1):
        stop = step['expected']
        if not stop.get('options'):
            continue
        asks = [q for c in t['calls'] if c['name'] == 'AskUserQuestion' for q in c['input'].get('questions', [])]
        if not asks:
            steps[n] = (False, 'asked in plain text, not through the tool')
            continue
        want = [o.split(':')[0].replace(' (Recommended)', '') for o in stop['options']]
        want = [w for w in want if w not in stop.get('overflow', [])]
        got = [o.get('label', '').replace(' (Recommended)', '') for o in asks[-1].get('options', [])]
        missing = [w for w in want if w not in got]
        steps[n] = (not missing, f'options missing: {missing[:2]}' if missing else 'through the tool, options as the flow has them')
    bad = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(r.ts and not bad, bad[:3] or 'every question through the tool', steps=steps)


@check('blocks-shown-unchanged', 'delivery', 'Every chip, card and question a tool handed over is shown as given, a chip first; the welcome line for line')
def blocks_unchanged(r):
    steps, total = {}, 0
    for n, t in enumerate(r.ts, 1):
        text, changed, late = norm(t['shown']), [], []
        for kind, block in handed_over(t):
            total += 1
            if norm(block) not in text:
                changed.append(f'{kind}: {norm(block)[:50]}')
            elif kind == 'show_first':
                head = norm(block)[:30]
                if not any(norm(x).startswith(head) for x in t['text'] if head in norm(x)):
                    late.append(f'words before: {head}')
        if changed or late:
            steps[n] = (False, (changed + late)[:2])
    # The welcome, line for line: a reflowed welcome reads the same once spaces are joined (PR #166).
    at = r.find(lambda st: '{sample.welcome}' in str(r.x['flow']['questions'][st['stop']].get('text', '')))
    t = r.turn_at(at)
    if t is not None:
        shown = {line.strip() for line in t['shown'].splitlines()}
        off = [line for line in r.x['welcome'] if line not in shown]
        if off:
            steps[at + 1] = (False, (steps.get(at + 1, (False, []))[1] + [f'welcome line off: {off[0][:50]}'])[:3])
    bad = [e for _, (ok, es) in steps.items() for e in es]
    return Result(total and not bad, f'{total} blocks; {bad[:2] or "all unchanged"}' if total or bad else 'no blocks handed over',
                  steps=steps)


@check('task-list-as-shipped', 'delivery', "Every task-list item is worded as the skill's flow.json has it",
       'the flow names tasks', applies=lambda r: (bool(r.x['tasks']), 'the flow names no tasks'))
def task_wording(r):
    steps = {}
    for n, t in enumerate(r.ts, 1):
        stray = [item for item in task_items(t) if not any(item.startswith(s) for s in r.x['tasks'])]
        if stray:
            steps[n] = (False, stray[:3])
    shown = sum(len(task_items(t)) for t in r.ts)
    stray = [f'turn {n}: {items[0]!r}' for n, (ok, items) in steps.items()]
    return Result(shown and not stray, stray[:3] or (f'{shown} items, each worded as flow.json has it' if shown else 'no task list shown'),
                  steps=steps)


@check('task-list-follows-work', 'delivery', 'Tasks created and completed as the work goes, never moved back; at most `open_at_end` open when the first session ends',
       limits={'open_at_end': 2})
def task_progress(r):
    # Each item by its id (TaskCreate, TaskUpdate) or its wording (TodoWrite, a host's plan tool, which send the list whole).
    status, back = {}, []
    for t in r.ts[:r.resumed or len(r.ts)]:
        for c in t['calls']:
            i = c.get('input') or {}
            if c['name'] == 'TaskCreate':
                updates = [(str(len(status) + 1), 'pending')]
            elif c['name'] == 'TaskUpdate':
                updates = [(str(i.get('taskId')), i.get('status'))]
            elif c['name'] == 'TodoWrite':
                updates = [(x.get('content'), x.get('status')) for x in i.get('todos', [])]
            elif c['name'].endswith('update_plan'):
                if i.get('advance'):   # the list moved on by itself, not with the tracker
                    back.append('advanced the list itself')
                updates = [(x.get('content'), x.get('status')) for x in i.get('items', [])]
            else:
                continue
            for key, st in updates:
                if st in RANK:
                    if RANK[st] < status.get(key, -1):
                        back.append(f'{key} back to {st}')
                    status[key] = max(status.get(key, -1), RANK[st])
    creates = len(status)
    done = sum(1 for v in status.values() if v == 2)
    return Result(creates and not back and done >= max(1, len(status) - r.limit('task-list-follows-work', 'open_at_end')),
                  f'{creates} tasks, {done} completed, off the tracker: {back[:2]}')


def statuses(r):
    """Each task-list item's furthest status in the first session, by its wording, whichever tool the host offers."""
    by_id, status = {}, {}
    for t in r.ts[:r.resumed or len(r.ts)]:
        for c in t['calls']:
            i = c.get('input') or {}
            if c['name'] == 'TaskCreate':
                by_id[str(len(by_id) + 1)] = i.get('subject', '')
                updates = [(i.get('subject', ''), 'pending')]
            elif c['name'] == 'TaskUpdate':
                updates = [(by_id.get(str(i.get('taskId')), ''), i.get('status'))]
            elif c['name'] == 'TodoWrite':
                updates = [(x.get('content', ''), x.get('status')) for x in i.get('todos', [])]
            elif c['name'].endswith('update_plan'):
                updates = [(x.get('content', ''), x.get('status')) for x in i.get('items', [])]
            else:
                continue
            for item, st in updates:
                if item and st in RANK:
                    status[item] = max(status.get(item, -1), RANK[st])
    return status


def check_tasks(r):
    """The task-list items a check adds while it runs, as the flow words them: check_* once a set is tested, and fix_*
    once a fix is picked."""
    kinds = ('check_',) + (('fix_',) if r.x['outcome']['fix_at'] is not None else ())
    return [v.get('match') or v['text'].split(':')[0] for k, v in (r.x['flow'].get('tasks') or {}).items()
            if not k.startswith('_') and k.rpartition('.')[2].startswith(kinds)]


@check('task-list-through-the-check', 'delivery', "Across the hand-off to the accuracy check, the task list takes the "
       "check's own items as the flow words them and completes each one the run reaches (a fix's too, once one is picked)",
       "a step tests a set, on a host with a task list (Claude)",
       applies=lambda r: (r.x['outcome']['tested'] and r.spec['setup'].get('question_tool', True) is not False,
                          'no step tests a set on a host with a task list'))
def task_list_through_the_check(r):
    status = statuses(r)
    wanted = check_tasks(r)
    if not wanted:
        return Result(False, 'the flow names no task for the check')
    missing = []
    for text in wanted:
        best = max((v for item, v in status.items() if item.startswith(text)), default=None)
        if best != RANK['completed']:
            missing.append(f'{text}: ' + ('never on the list' if best is None else 'never completed'))
    return Result(not missing, missing[:3] or f'{len(wanted)} check items, each completed')


def strings(value):
    """Every string in a tool's JSON result."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def from_tools(t):
    """What the turn's tools handed over, as one text: each result as it came, and every string in a JSON one."""
    out = [t['say']]
    for part in t['results']:
        text = result_text(part)
        out.append(text)
        for line in [text] + text.splitlines()[-1:]:
            try:
                out += list(strings(json.loads(line)))
                break
            except ValueError:
                continue
    return norm('\n'.join(out))


def asked_line(question):
    """The question itself: the last line of a card's text."""
    lines = [x for x in (question or '').splitlines() if x.strip()]
    return norm(lines[-1]) if lines else ''


@check('questions-from-cards', 'delivery', "Every question put to the person (a question-tool call, or with no tool a "
       "line of the model's own that asks one) is worded as a card a tool returned in that turn: no question of the "
       "model's own making")
def questions_from_cards(r):
    tool = r.spec['setup'].get('question_tool', True) is not False
    steps, asked = {}, 0
    for n, t in enumerate(r.ts, 1):
        given = from_tools(t)
        if tool:
            lines = [asked_line(q.get('question')) for c in t['calls'] if c['name'] == 'AskUserQuestion'
                     for q in c['input'].get('questions', [])]
        else:
            lines = [norm(x) for x in '\n'.join(t['text']).splitlines() if x.strip().endswith('?')]
        asked += len(lines)
        own = [x for x in lines if x and x not in given]
        if own:
            steps[n] = (False, [f'{x[:70]!r} from no card' for x in own[:2]])
    bad = [f'turn {n}: {e[0]}' for n, (ok, e) in steps.items()]
    return Result(asked and not bad, bad[:3] or (f'{asked} questions, each from a card' if asked else 'no question asked'),
                  steps=steps)


def text_cards(r):
    """The steps whose reply must end on a card whose lines a tool computes (`text_from`): the step, and its question."""
    return [(n, q) for n, step in enumerate(r.plan, 1)
            if (q := r.x['flow']['questions'].get(step['stop']) or {}).get('text_from')]


def tool_lines(r, upto):
    """Every line of a `text` a skill's own script returned (accuracy.py result, the score's lines), up to a turn."""
    lines = set()
    for t in r.ts[:upto]:
        ids = {c.get('id') for c in t['calls'] if c['name'] == 'Bash' and 'accuracy.py' in c['input'].get('command', '')}
        for part in t['results']:
            if part.get('tool_use_id') not in ids:
                continue
            text = result_text(part)
            for line in [text] + text.splitlines()[-1:]:
                try:
                    res = json.loads(line)
                except ValueError:
                    continue
                if isinstance(res, dict) and isinstance(res.get('text'), str):
                    lines |= {norm(x) for x in res['text'].splitlines() if x.strip()}
                break
    return lines


@check('score-lines-from-result', 'delivery', "A card whose lines a tool computes (the score's) shows those lines as the "
       "tool returned them, with at most the one sentence of the model's own the card declares",
       'a step expects a card whose lines come from a command (`text_from`)',
       applies=lambda r: (bool(text_cards(r)), 'no step expects a card whose lines come from a command'))
def score_lines_from_result(r):
    steps = {}
    for n, q in text_cards(r):
        t = r.turn_at(n - 1)
        given = tool_lines(r, n)
        if t is None or not given:
            steps[n] = (False, 'no reply' if t is None else 'no lines from the command the card names')
            continue
        shown = [c['input']['questions'][-1].get('question', '') for c in t['calls']
                 if c['name'] == 'AskUserQuestion' and c['input'].get('questions')] or [t['shown']]
        body = [norm(x) for x in shown[-1].splitlines() if x.strip()]
        at = max((i for i, x in enumerate(body) if norm(q['question']) in x), default=len(body))
        own = [x for x in body[:at] if x not in given]
        missing = [x for x in given if x not in body]
        ok = len(own) <= 1 and not missing
        steps[n] = (ok, 'the lines as the tool gave them' if ok else
                    f'{len(own)} line(s) not from the tool: ' + ' | '.join(own[:2]) +
                    (f'; missing: {missing[0]}' if missing else ''))
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses or f'{len(steps)} card(s), lines from the tool', steps=steps)
