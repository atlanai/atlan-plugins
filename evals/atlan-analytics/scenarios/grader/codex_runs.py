"""A Codex run read into the turns the checks use: what the person saw, the tool calls and their results.

run.py --host codex saves each step's `codex exec --json` events as turn<N>.events.jsonl. An `agent_message` is text the person
saw; a `command_execution` is a shell call (its output the result, a non-zero exit an error); a `file_change` is
an Edit of each file it changed (texts and shell calls are also kept in order, as `events`); a `todo_list` is the task
list, read as a host's plan tool: exec starts it at the first update_plan call, updates it at each later one and
completes it with the last at the turn's end, so each started or updated list is one call. Codex reports tokens but no cost, and a thread's tokens as
its running total (turn.completed carries total_token_usage), so a resumed turn's tokens are the difference.
"""
from __future__ import annotations

import json
from pathlib import Path


def host(run: Path) -> dict:
    try:
        return json.loads((run / 'host.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def turns(run: Path, sent: list[str]) -> list[dict]:
    out, totals = [], {}
    for n in range(1, len(sent) + 1):
        events = run / f'turn{n}.events.jsonl'
        if not events.exists():
            break
        t, plans = {'say': sent[n - 1], 'text': [], 'calls': [], 'results': [], 'events': []}, {}
        for line in events.read_text(encoding='utf-8').splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            item = row.get('item') or {}
            kind, iid = item.get('type'), item.get('id', '')
            if kind == 'todo_list' and row.get('type') in ('item.started', 'item.updated', 'item.completed'):
                listed = [{'content': x.get('text', ''), 'status': 'completed' if x.get('completed') else 'pending'}
                          for x in item.get('items', [])]
                if listed != plans.get(iid):  # item.completed repeats the turn's last update
                    plans[iid] = listed
                    t['calls'].append({'type': 'tool_use', 'id': f'{iid}.{len(t["calls"])}', 'name': 'codex_update_plan',
                                       'input': {'items': listed}})
                continue
            if row.get('type') != 'item.completed':
                continue
            if kind == 'agent_message' and item.get('text'):
                t['text'].append(item['text'])
                t['events'].append(('text', item['text']))
            elif kind == 'file_change':  # Codex's own edit tool, read as Edit on each file it changed
                t['calls'] += [{'type': 'tool_use', 'id': f'{iid}.{k}', 'name': 'Edit', 'input': {'file_path': ch.get('path', '')}}
                               for k, ch in enumerate(item.get('changes') or [])]
            elif kind == 'command_execution':
                t['calls'].append({'type': 'tool_use', 'id': iid, 'name': 'Bash', 'input': {'command': item.get('command', '')}})
                t['events'].append(('call', item.get('command', '')))
                failed = item.get('exit_code') not in (0, None) or item.get('status') == 'failed'
                t['results'].append({'type': 'tool_result', 'tool_use_id': iid, 'is_error': failed,
                                     'content': (f"Exit code {item.get('exit_code')}\n" if failed else '') + (item.get('aggregated_output') or '')})
        meta = json.loads((run / f'turn{n}.json').read_text(encoding='utf-8')) if (run / f'turn{n}.json').exists() else {}
        seconds = run / f'turn{n}.seconds'
        t['wall'] = int(seconds.read_text(encoding='utf-8')) if seconds.exists() else 0
        t['seconds'] = round(meta['duration_ms'] / 1000) if meta.get('duration_ms') else t['wall']
        u = meta.get('usage') or {}
        total = sum(u.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens'))
        t['cost'], t['session'] = 0, meta.get('session_id')
        # A resumed thread reports its running total: the turn's own tokens are what it added.
        t['tokens'] = max(0, total - totals.get(t['session'], 0))
        if total:
            totals[t['session']] = total
        t['shown'] = '\n\n'.join(t['text'])
        out.append(t)
    return out
