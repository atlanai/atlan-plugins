"""A Codex run read into the turns the checks use: what the person saw, the tool calls and their results.

run.py --host codex saves each step's `codex exec --json` events as turn<N>.events.jsonl. An `agent_message` is text the person
saw; a `command_execution` is a shell call (its output the result, a non-zero exit an error); an `mcp_tool_call` is a
call to an MCP server's tool, named as Claude Code names one (`mcp__<server>__<tool>`); a `todo_list` is the task
list, read as a host's plan tool. Codex reports tokens but no cost.
"""
from __future__ import annotations

import json
from pathlib import Path


def host(run: Path) -> dict:
    try:
        return json.loads((run / 'host.json').read_text())
    except (OSError, ValueError):
        return {}


def turns(run: Path, sent: list[str]) -> list[dict]:
    out = []
    for n in range(1, len(sent) + 1):
        events = run / f'turn{n}.events.jsonl'
        if not events.exists():
            break
        t = {'say': sent[n - 1], 'text': [], 'calls': [], 'results': []}
        for line in events.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            item = row.get('item') or {}
            if row.get('type') != 'item.completed':
                continue
            kind, iid = item.get('type'), item.get('id', '')
            if kind == 'agent_message' and item.get('text'):
                t['text'].append(item['text'])
            elif kind == 'command_execution':
                t['calls'].append({'type': 'tool_use', 'id': iid, 'name': 'Bash', 'input': {'command': item.get('command', '')}})
                failed = item.get('exit_code') not in (0, None) or item.get('status') == 'failed'
                t['results'].append({'type': 'tool_result', 'tool_use_id': iid, 'is_error': failed,
                                     'content': (f"Exit code {item.get('exit_code')}\n" if failed else '') + (item.get('aggregated_output') or '')})
            elif kind == 'mcp_tool_call':
                t['calls'].append({'type': 'tool_use', 'id': iid, 'name': f"mcp__{item.get('server', '')}__{item.get('tool', '')}",
                                   'input': item.get('arguments') or {}})
                failed = bool(item.get('error')) or item.get('status') == 'failed'
                t['results'].append({'type': 'tool_result', 'tool_use_id': iid, 'is_error': failed,
                                     'content': json.dumps(item.get('error') or item.get('result') or '')})
            elif kind == 'todo_list':
                t['calls'].append({'type': 'tool_use', 'id': iid, 'name': 'codex_update_plan', 'input': {'items': [
                    {'content': x.get('text', ''), 'status': 'completed' if x.get('completed') else 'pending'}
                    for x in item.get('items', [])]}})
        meta = json.loads((run / f'turn{n}.json').read_text()) if (run / f'turn{n}.json').exists() else {}
        seconds = run / f'turn{n}.seconds'
        t['wall'] = int(seconds.read_text()) if seconds.exists() else 0
        t['seconds'] = round(meta['duration_ms'] / 1000) if meta.get('duration_ms') else t['wall']
        u = meta.get('usage') or {}
        t['tokens'] = sum(u.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens'))
        t['cost'], t['session'] = 0, meta.get('session_id')
        t['started'], t['ended_by'] = meta.get('started'), meta.get('ended_by')
        t['shown'] = '\n\n'.join(t['text'])
        out.append(t)
    return out
