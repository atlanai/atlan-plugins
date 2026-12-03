"""Reading what a run left: its turns from the session transcripts, the blocks tools handed over, the task list.

What the person saw in a turn is every message the agent wrote in it and every question it put to them through a
question tool, read from the session transcripts under $CLAUDE_CONFIG_DIR or ~/.claude.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

# The marks a chip opens with, read from the renderer that draws them (analytics-build's visuals.MARKS), so the
# grader cannot miss a new one: a hard-coded copy lacked three.
VISUALS = Path(__file__).resolve().parents[4] / 'plugins' / 'atlanai-analytics' / 'skills' / 'analytics-build' / 'scripts' / 'visuals.py'
CHIPS = ''.join(sorted(set(re.findall(r"'\w+': '(.)'", re.search(r'MARKS = \{(.*?)\}', VISUALS.read_text(), re.S).group(1)))))
SPACE = re.compile(r'\s+')


def norm(text: str) -> str:
    return SPACE.sub(' ', text or '').strip()


def json_of(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def transcript(session: str) -> list[dict]:
    base = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'
    found = sorted(base.glob(f'*/{session}.jsonl'))
    if not found:
        return []
    with found[0].open() as f:
        return [json.loads(line) for line in f]


def result_text(part: dict) -> str:
    body = part.get('content')
    return body if isinstance(body, str) else ''.join(x.get('text', '') for x in body or [] if isinstance(x, dict))


def asked(call: dict) -> str:
    """A question put through the host's question tool, as the person sees it."""
    lines = []
    for q in call['input'].get('questions', []):
        lines.append(q.get('question', ''))
        lines += [f"{o.get('label', '')}: {o.get('description', '')}" for o in q.get('options', [])]
    return '\n'.join(lines)


def answered(content, expected: list, asks: set):
    """The answer a question tool returned, when it is the next step's reply: that step's words, else None.
    Any result returned to a question-tool call is the person's answer, whatever the host words around it. A step
    whose words only the card asked decides (`nth`, expected None) takes any answer to a question-tool call."""
    if not isinstance(content, list) or not expected:
        return None
    for part in content:
        if part.get('type') == 'tool_result' and part.get('tool_use_id') in asks and (
                expected[0] is None or f'="{expected[0]}' in result_text(part)):
            return expected[0] if expected[0] is not None else result_text(part)
    return None


def recorded(run: Path, sent: list) -> list:
    """What each step sent: the run's own record (turn<N>.json `sent`) where it has one, else the scenario's words."""
    out = []
    for n, words in enumerate(sent, 1):
        meta = json_of(run / f'turn{n}.json') or {}
        out.append(meta.get('sent') if isinstance(meta.get('sent'), str) and words is None else words)
    return out


def turns(run: Path, sent: list[str]) -> list[dict]:
    """Per turn: what the person saw, the tool calls and results, seconds, cost and tokens. `sent` is what each
    step sent, in order: its words, or the label of the option it selects."""
    from . import codex_runs
    sent = recorded(run, sent)
    if codex_runs.host(run).get('host') == 'codex':   # a Codex run: its own event files, read into the same shape
        return codex_runs.turns(run, sent)
    sessions = json_of(run / 'sessions.json') or []
    rows = [r for s in sessions for r in transcript(s)]
    out, current, seen, asks = [], None, set(), set()
    for row in rows:
        content = (row.get('message') or {}).get('content')
        if row.get('isSidechain'):
            continue
        nxt = sent[len(out)] if len(out) < len(sent) else ''
        if isinstance(content, str) and row.get('type') == 'user' and (
                nxt is None or any(s is not None and content.startswith(s) for s in sent)):
            current = {'say': content, 'text': [], 'calls': [], 'results': []}
            out.append(current)
            continue
        # With a question tool the person's reply is the tool's answer, not a new message: it starts the next turn.
        answer = answered(content, sent[len(out):len(out) + 1], asks)
        if answer is not None:
            current = {'say': answer, 'text': [], 'calls': [], 'results': []}
            out.append(current)
            continue
        if current is None or not isinstance(content, list):
            continue
        for part in content:
            # A transcript can hold the same message twice; count each part once.
            key = (row['message'].get('id'), part.get('id') or part.get('tool_use_id') or part.get('text', '')[:200])
            if key in seen:
                continue
            seen.add(key)
            if part.get('type') == 'text' and row['message'].get('role') == 'assistant':
                current['text'].append(part['text'])
            elif part.get('type') == 'tool_use':
                current['calls'].append(part)
                if part['name'] == 'AskUserQuestion':
                    asks.add(part.get('id'))
                    current['text'].append(asked(part))
            elif part.get('type') == 'tool_result':
                current['results'].append(part)
    cost_before = {}
    for n, t in enumerate(out, 1):
        meta = json_of(run / f'turn{n}.json') or {}
        seconds = run / f'turn{n}.seconds'
        t['wall'] = int(seconds.read_text()) if seconds.exists() else 0
        # The turn's own time, as Claude Code reports it: a stall in the host before the turn starts is not the
        # plugin's (a resumed turn waited 902 s before its first row, then ran in 43 s).
        t['seconds'] = round(meta['duration_ms'] / 1000) if meta.get('duration_ms') else t['wall']
        sid = meta.get('session_id')
        total = meta.get('total_cost_usd') or 0
        t['cost'] = round(total - cost_before.get(sid, 0), 4)   # cumulative within a resumed session
        cost_before[sid] = total
        u = meta.get('usage') or {}
        t['tokens'] = sum(u.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens',
                                                   'cache_creation_input_tokens', 'output_tokens'))
        t['session'] = sid
        t['started'] = meta.get('started')
        t['ended_by'] = meta.get('ended_by')
        t['shown'] = '\n\n'.join(t['text'])
    return out


def run_folders(run: Path) -> list[Path]:
    return sorted(p.parent for p in (run / 'project' / '.atlan-analytics').glob('run_*/run.json'))


def handed_over(t: dict) -> list[tuple[str, str]]:
    """The blocks tools handed over in a turn: chips and cards (show_first), printed questions (print), and
    cards a helper composed (a question with options, or a closing message)."""
    blocks = []
    for part in t['results']:
        text = result_text(part).strip()
        if 'side view: ' in text and not text.lstrip().startswith('{'):
            # A renderer that prints its chip as text: the paragraph just before its side-view line.
            last = text.split('side view: ')[0].strip().split('\n\n')[-1].strip()
            if last and last[0] in CHIPS:
                blocks.append(('show_first', last))
            continue
        # A helper prints one JSON object, on one line or indented (accuracy-check's commands): read it whole first.
        for line in [text] + text.splitlines()[-1:]:
            try:
                res = json.loads(line)
            except ValueError:
                continue
            if isinstance(res, dict):
                shown = (res.get('show_first') or '').split('side view: ')[0].strip()
                if shown:
                    blocks.append(('show_first', shown))
                native = res.get('ask_native')
                if isinstance(native, dict) and any(c['name'] == 'AskUserQuestion' for c in t['calls']):
                    # Through the question tool the person sees ask_native, not print.
                    blocks.append(('question', asked({'input': {'questions': [native]}})))
                elif isinstance(res.get('print'), str):
                    blocks.append(('print', res['print']))
                # A card a helper composed from the run (save, ready), or its closing message, called directly.
                if isinstance(res.get('question'), str) and isinstance(res.get('options'), list):
                    blocks.append(('card', res['question']))
                if set(res) == {'text'} and isinstance(res['text'], str):
                    blocks.append(('card', res['text']))
                if isinstance(res.get('reply_line'), str) and res['reply_line']:   # a score's last line, fixed copy
                    blocks.append(('line', res['reply_line']))
                break
    return blocks


def task_items(t: dict) -> list[str]:
    """What the turn put in a task list, whichever tool the host offers: TaskCreate, TodoWrite, or a plan tool
    (Claude Desktop's update_plan)."""
    items = []
    for c in t['calls']:
        i = c.get('input') or {}
        if c['name'] == 'TaskCreate':
            items.append(i.get('subject', ''))
        elif c['name'] == 'TodoWrite':
            items += [x.get('content', '') for x in i.get('todos', [])]
        elif c['name'].endswith('update_plan'):
            items += [x.get('content', '') for x in i.get('items', [])]
    return [x for x in items if x]
