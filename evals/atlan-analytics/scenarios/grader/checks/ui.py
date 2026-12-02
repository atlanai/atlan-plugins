"""UI elements: every chip, card and question a tool handed over reaches the person unchanged, a chip opening
its message; the task list is worded as the skill's flow.json has it, and follows the work."""
from ..runs import handed_over, norm, task_items

RANK = {'pending': 0, 'in_progress': 1, 'completed': 2}


def check(r, sheet):
    blocks, changed, late = 0, [], []
    for t in r.ts:
        text = norm(t['shown'])
        for kind, block in handed_over(t):
            blocks += 1
            if norm(block) not in text:
                changed.append(f'{kind}: {norm(block)[:50]}')
            elif kind == 'show_first':
                head = norm(block)[:30]
                if not any(norm(x).startswith(head) for x in t['text'] if head in norm(x)):
                    late.append(head)
    sheet.check('blocks-shown-unchanged', blocks and not changed and not late,
                f'{blocks} blocks; changed {changed[:2]}; words before {late[:2]}' if blocks else 'no blocks handed over')

    starts = r.x['tasks']
    if starts:
        shown = [(n, item) for n, t in enumerate(r.ts, 1) for item in task_items(t)]
        stray = [f'turn {n}: {item!r}' for n, item in shown if not any(item.startswith(s) for s in starts)]
        sheet.check('task-list-as-shipped', shown and not stray,
                    stray[:3] or (f'{len(shown)} items, each worded as flow.json has it' if shown else 'no task list shown'))

    # By the end of the first session every step but the last two (save, ask) is done (the list stalled, Slack 2026-11-10).
    status, back, creates = {}, [], 0
    for t in r.ts[:r.resumed or len(r.ts)]:
        for c in t['calls']:
            if c['name'] == 'TaskCreate':
                creates += 1
                status[str(creates)] = 0
            updates = [(str(c['input'].get('taskId')), c['input'].get('status'))] if c['name'] == 'TaskUpdate' else [
                (todo.get('content'), todo.get('status')) for todo in c['input'].get('todos', [])] if c['name'] == 'TodoWrite' else []
            for key, st in updates:
                if st in RANK:
                    if RANK[st] < status.get(key, -1):
                        back.append(f'{key} back to {st}')
                    status[key] = max(status.get(key, -1), RANK[st])
    done = sum(1 for v in status.values() if v == 2)
    sheet.check('task-list-follows-work', creates and not back and done >= max(1, len(status) - 2),
                f'{creates} tasks, {done} completed, moved back: {back[:2]}')
