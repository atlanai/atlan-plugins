"""UI elements: every chip, card and question a tool handed over reaches the person unchanged, a chip opening
its message; the task list is worded as the skill's flow.json has it, and follows the work."""
from ..catalog import Result, check
from ..runs import handed_over, norm, task_items

RANK = {'pending': 0, 'in_progress': 1, 'completed': 2}


@check('blocks-shown-unchanged', 'ui', 'gate', 'Every chip, card and question a tool handed over is shown as given, a chip first')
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
    bad = [e for _, (ok, es) in steps.items() for e in es]
    return Result(total and not bad, f'{total} blocks; {bad[:2] or "all unchanged"}' if total else 'no blocks handed over',
                  steps=steps)


@check('task-list-as-shipped', 'ui', 'gate', "Every task-list item is worded as the skill's flow.json has it",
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


@check('task-list-follows-work', 'ui', 'gate',
       'Tasks created and completed as the work goes, never moved back; at most `open_at_end` open when the first session ends',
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
                  f'{creates} tasks, {done} completed, moved back: {back[:2]}')

