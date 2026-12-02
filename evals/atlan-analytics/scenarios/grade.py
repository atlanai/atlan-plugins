#!/usr/bin/env python3
"""Grade a scenario run in code: workflow, setup, cost, failures, outcome, copy and UI elements.

    python3 evals/atlan-analytics/scenarios/grade.py <scenario> <run-dir> [--baseline <run-dir>] [--no-judge]

Reads the run's turn files and the session transcripts (under $CLAUDE_CONFIG_DIR or ~/.claude), and
the run folder the demo left. What the person sees in a turn is every message the agent wrote in it,
not only the last. Each check is a row: dimension, name, pass, evidence. The explanation judge
(one narrow question, `claude -p`) is reported and never gates. Writes grades.json; exits 1 on a
failed gate.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CHIPS = '▤◆=▦»⋈✓▮'
SPACE = re.compile(r'\s+')


def norm(text: str) -> str:
    return SPACE.sub(' ', text or '').strip()


# ---------- reading a run ----------

def transcript(session: str) -> list[dict]:
    base = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'
    found = sorted(base.glob(f'*/{session}.jsonl'))
    return [json.loads(line) for line in found[0].open()] if found else []


def turns(run: Path, spec: dict) -> list[dict]:
    """Per turn: what the person saw, the tool calls and results, seconds, cost and tokens."""
    sessions = json.loads((run / 'sessions.json').read_text()) if (run / 'sessions.json').exists() else []
    rows = [r for s in sessions for r in transcript(s)]
    says = [t['say'] for t in spec['turns']]
    out, current, cost_before = [], None, {}
    for row in rows:
        content = (row.get('message') or {}).get('content')
        if row.get('isSidechain'):
            if current is not None:
                current['side'].append(row)
            continue
        if isinstance(content, str) and any(content.startswith(s) for s in says):
            current = {'say': content, 'text': [], 'calls': [], 'results': []}
            out.append(current)
            continue
        if current is None or not isinstance(content, list):
            continue
        for part in content:
            if part.get('type') == 'text' and row['message'].get('role') == 'assistant':
                current['text'].append(part['text'])
            elif part.get('type') == 'tool_use':
                current['calls'].append(part)
            elif part.get('type') == 'tool_result':
                current['results'].append(part)
    for t in out:
        t.setdefault('side', [])
    for n, t in enumerate(out, 1):
        meta = json.loads((run / f'turn{n}.json').read_text()) if (run / f'turn{n}.json').exists() else {}
        t['seconds'] = int((run / f'turn{n}.seconds').read_text()) if (run / f'turn{n}.seconds').exists() else 0
        sid = meta.get('session_id')
        total = meta.get('total_cost_usd') or 0
        t['cost'] = round(total - cost_before.get(sid, 0), 4)   # cumulative within a resumed session
        cost_before[sid] = total
        u = meta.get('usage') or {}
        t['tokens'] = sum(u.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens',
                                                   'cache_creation_input_tokens', 'output_tokens'))
        t['session'] = sid
        t['shown'] = '\n\n'.join(t['text'])
    return out


def run_folder(run: Path) -> Path | None:
    found = sorted((run / 'project' / '.atlan-analytics').glob('run_*/run.json'))
    return found[0].parent if found else None


def result_text(part: dict) -> str:
    body = part.get('content')
    return body if isinstance(body, str) else ''.join(x.get('text', '') for x in body or [] if isinstance(x, dict))


def handed_over(t: dict) -> list[tuple[str, str]]:
    """The blocks a tool handed over in this turn: show_first chips and printed cards."""
    blocks = []
    for part in t['results']:
        text = result_text(part).strip()
        # A renderer that prints its chip as text, then its side-view instruction: PROJECT visual, and the
        # metrics engine after a gate ("show_first, as in this result ...", then the chip).
        if 'side view: ' in text and not text.lstrip().startswith('{'):
            lines = text.split('side view: ')[0].splitlines()
            start = next((i for i, line in enumerate(lines) if line.strip()[:1] in CHIPS), None)
            if start is not None:
                blocks.append(('show_first', '\n'.join(lines[start:]).strip()))
            continue
        for line in text.splitlines()[-1:]:
            try:
                res = json.loads(line)
            except ValueError:
                continue
            if isinstance(res, dict):
                shown = (res.get('show_first') or '').split('side view: ')[0].strip()
                if shown:
                    blocks.append(('show_first', shown))
                if isinstance(res.get('print'), str):
                    blocks.append(('print', res['print']))
    return blocks


# ---------- the checks ----------

class Sheet:
    def __init__(self):
        self.rows = []

    def check(self, dimension, name, ok, evidence='', gate=True):
        self.rows.append({'dimension': dimension, 'check': name, 'pass': bool(ok), 'gate': gate,
                          'evidence': str(evidence)[:300]})


def option_line_ok(shown: str, option: str) -> tuple[bool, str]:
    """An option printed as its own plain line: present, and with no bullet, number or bold of the model's."""
    label = option.split(':')[0].replace(' (Recommended)', '')
    for line in shown.splitlines():
        if label in line:
            stripped = line.strip()
            plain = stripped.startswith(label) and '**' not in stripped
            whole = norm(option) in norm(stripped) if option.endswith(('.', ')')) else True
            return plain and whole, stripped[:120]
    return False, f'no line with {label!r}'


def welcome_block(spec: dict, plugins: Path) -> list[str]:
    path, _, _ = spec['stops']['welcome']['block_from'].partition('#')
    md = (plugins / 'atlanai-analytics' / 'skills' / path).read_text()
    block = re.search(r'```\n(.*?)\n```', md.split('## The welcome', 1)[1], re.S).group(1)
    return [line.strip() for line in block.splitlines() if line.strip()]


def grade(spec: dict, run: Path, plugins: Path, baseline: Path | None = None, judge: bool = True) -> Sheet:
    sheet = Sheet()
    ts = turns(run, spec)
    folder = run_folder(run)
    stops = spec['stops']
    plan = spec['turns']

    # Workflow: each reply reaches its stop, in order, and asks nothing that belongs to a later one.
    for n, (step, t) in enumerate(zip(plan, ts + [None] * len(plan)), 1):
        if t is None:
            sheet.check('workflow', f'turn {n} reaches {step["stop"]}', False, 'no reply')
            continue
        stop = stops[step['stop']]
        marks = [stop.get('question'), stop.get('card'), stop.get('chip')] + stop.get('text', [])
        marks = [m for m in marks if m]
        missing = [m for m in marks if norm(m) not in norm(t['shown'])]
        later = [s['stop'] for s in plan[n:]]
        early = [s for s in later if stops[s].get('question') and s != step['stop'] and stops[s]['question'] in t['shown']]
        sheet.check('workflow', f'turn {n} reaches {step["stop"]}', not missing and not early,
                    f'missing {missing}' if missing else f'asked early: {early}' if early else 'ok')

    # Setup: no question tool, so questions are plain lines; the second session resumes, never rebuilds.
    for n, (step, t) in enumerate(zip(plan, ts), 1):
        for option in stops[step['stop']].get('options', []):
            ok, line = option_line_ok(t['shown'], option)
            sheet.check('setup', f'turn {n} option as a plain line: {option.split(":")[0]}', ok, line)
    second = [t for s, t in zip(plan, ts) if s.get('session') == 'new']
    if second:
        later = ts[ts.index(second[0]):]
        rebuilt = [c['input'].get('command', '')[:120] for t in later for c in t['calls'] if c['name'] == 'Bash' and re.search(
            r'source add|demo_data\.py"? open|\bopen (yard|box-office)\b| survey |engine-config|metrics configure|analytics_agent\.py.* setup', c['input'].get('command', ''))]
        runs = len(list((run / 'project' / '.atlan-analytics').glob('run_*/run.json')))
        sheet.check('setup', 'resumed session rebuilds nothing', not rebuilt and runs == 1, rebuilt or f'{runs} run folder(s)')

    # Cost: time to first value, the build within the picker's promise, tokens against a baseline.
    built = next((i for i, s in enumerate(plan) if s['stop'] == 'built'), None)
    budgets = spec.get('budgets', {})
    if built is not None and built < len(ts):
        first_value = sum(t['seconds'] for t in ts[:built + 1])
        sheet.check('cost', 'time to first value', first_value <= budgets.get('first_value_minutes', 1e9) * 60, f'{first_value}s')
        sheet.check('cost', 'build within the promise', ts[built]['seconds'] <= budgets.get('build_minutes', 1e9) * 60,
                    f'{ts[built]["seconds"]}s')
    cost, tokens, seconds = round(sum(t['cost'] for t in ts), 2), sum(t['tokens'] for t in ts), sum(t['seconds'] for t in ts)
    if baseline:
        base = turns(baseline, spec)
        btokens, bcost = sum(t['tokens'] for t in base), round(sum(t['cost'] for t in base), 2)
        sheet.check('cost', 'tokens within baseline + 20%', tokens <= btokens * budgets.get('tokens_vs_baseline', 1.2),
                    f'{tokens:,} vs {btokens:,}; ${cost} vs ${bcost}', gate=False)
    sheet.check('cost', 'totals', True, f'{seconds}s, ${cost}, {tokens:,} tokens, {sum(c["name"] == "Agent" for t in ts for c in t["calls"])} subagents', gate=False)

    # Failures: tool errors (an engine gate's exit 3 is its protocol, not an error) and refusals.
    errors, refusals = [], []
    for t in ts:
        for part in t['results']:
            text = result_text(part)
            if part.get('is_error') and not text.startswith('Exit code 3'):
                errors.append(text[:100])
            if '"status": "refused"' in text:
                refusals.append(text[-160:])
    finished = len(ts) == len(plan)
    sheet.check('failures', 'errors handled', finished and len(errors) <= budgets.get('errors_handled_max', 2),
                f'{len(errors)} errors, {len(refusals)} refusals: {errors[:2]}')

    # Outcome: the end state, from the run folder, blind to the path.
    want = spec['outcome']
    if folder:
        metrics = json.loads((folder / 'context' / 'metrics.json').read_text()) if (folder / 'context' / 'metrics.json').exists() else []
        metrics = metrics if isinstance(metrics, list) else metrics.get('metrics', [])
        sheet.check('outcome', 'metrics built', len(metrics) >= int(str(want.get('metrics', '>= 1')).split()[-1]), f'{len(metrics)} metrics')
        checks = json.loads((folder / 'context' / 'candidate-checks.json').read_text()) if (folder / 'context' / 'candidate-checks.json').exists() else {}
        failed = [k for k, v in checks.items() if isinstance(v, dict)
                  and (v.get('status') not in ('passed', 'executed', 'example_executed') or v.get('errors'))]
        sheet.check('outcome', 'checks all passed', checks and not failed, f'{len(checks)} checked, failed: {failed[:3]}')
        inter = json.loads((folder / 'interaction.json').read_text()) if (folder / 'interaction.json').exists() else {}
        sheet.check('outcome', f'kept {want.get("kept")}', inter.get('mode') == want.get('kept'), f'mode: {inter.get("mode")}')
    else:
        sheet.check('outcome', 'a run folder exists', False, 'none')
    answer = next((t for s, t in zip(plan, ts) if s['stop'] == 'answer'), None)
    if answer:
        sheet.check('outcome', 'the answer cites a metric or saved query', re.search(r'\((metric|saved query)\)|, a saved query|from \d+ tiles?', answer['shown']), norm(answer['shown'])[:160])
    sheet.check('outcome', 'closed', finished and stops['close']['text'][0] in ts[-1]['shown'], norm(ts[-1]['shown'])[:100] if ts else '')

    # Copy: the shipped wording reaches the person; the firm's name and counts agree; no internals.
    shown_all = '\n'.join(t['shown'] for t in ts)
    welcome = next((t for s, t in zip(plan, ts) if s['stop'] == 'welcome'), None)
    if welcome:
        lines = welcome_block(spec, plugins)
        missing = [line for line in lines if norm(line) not in norm(welcome['shown'])]
        sheet.check('copy', 'welcome printed whole', not missing, f'{len(lines) - len(missing)}/{len(lines)} lines; first missing: {missing[:1]}')
        kept_breaks = all(line in [x.strip() for x in welcome['shown'].splitlines()] for line in lines[:12])
        sheet.check('copy', 'welcome keeps its line breaks', kept_breaks, 'reflowed' if not kept_breaks else 'ok')
    copy = spec.get('copy', {})
    sheet.check('copy', f'the firm is {copy.get("firm")}', not any(w in shown_all for w in copy.get('not_firm', [])),
                [w for w in copy.get('not_firm', []) if w in shown_all] or 'ok')
    # The totals the welcome and the sources chip state; "from 4 past queries" on one metric is not one.
    totals = '\n'.join(t['shown'] for s, t in zip(plan, ts) if s['stop'] in ('welcome', 'sources'))
    for what, count in (copy.get('counts_agree') or {}).items():
        said = set(re.findall(r'(?<!from )(?<!and )\b(\d[\d,]*) ' + what.replace('_', ' ') + r'(?! and)', totals))
        sheet.check('copy', f'{what.replace("_", " ")} counted the same everywhere', said <= {str(count)}, sorted(said))
    # The model's own words: what it showed, less the shipped copy and the blocks tools handed over.
    shipped = {norm(line) for t in ts for _, block in handed_over(t) for line in block.splitlines()}
    shipped |= {norm(line) for line in welcome_block(spec, plugins)}
    own = '\n'.join(line for line in shown_all.splitlines() if norm(line) not in shipped)
    leaked = sorted({w for w in copy.get('internal_words', []) if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)})
    sheet.check('copy', 'no internal words', not leaked, leaked or 'ok')
    sheet.check('copy', 'no em dash in its own words', '—' not in own, own[max(0, own.find('—') - 40):own.find('—') + 20] if '—' in own else 'ok')
    # A number the tools formatted wrongly, such as a count shown with a rate's percent format.
    blocks_all = '\n'.join(block for t in ts for _, block in handed_over(t))
    odd = sorted(set(re.findall(r'\b\d{4,}(?:\.\d+)?%', blocks_all + '\n' + shown_all)))
    sheet.check('copy', 'numbers read sensibly (no percentage over 1000%)', not odd, odd[:3] or 'ok')
    if copy.get('no_question_wording_for_sources'):
        bad = [line.strip() for line in shown_all.splitlines() if line.strip()[:1] in CHIPS and re.search(r'\bquestions?\b.*\b(asks?|found|those)\b', line)]
        sheet.check('copy', 'sources are named as what they are, not questions', not bad, bad[:2] or 'ok')

    # UI elements: chips open their message, the build shows its steps, the answer card, the task list,
    # and every block a tool handed over reaches the person unchanged.
    sources = next((t for s, t in zip(plan, ts) if s['stop'] == 'sources'), None)
    if sources:
        chip = stops['sources']['chip']
        message = next((x for x in sources['text'] if chip in x), '')
        sheet.check('ui', 'sources chip opens its message', message.lstrip().startswith(chip),
                    norm(message)[:100] or 'no message with the chip')
    if built is not None and built < len(ts):
        chip_lines = [line for line in ts[built]['shown'].splitlines() if line.strip()[:1] in CHIPS]
        sheet.check('ui', 'build steps shown as chips', len(chip_lines) >= 2, f'{len(chip_lines)} chip lines')
        sheet.check('ui', 'side page link', 'http://127.0.0.1' in ts[built]['shown'], 'ok' if 'http://127.0.0.1' in ts[built]['shown'] else 'missing')
    if answer:
        sheet.check('ui', 'answer card', '· Answer' in answer['shown'] and '↗' in answer['shown'], norm(answer['shown'])[:80])
    first_session = [t for t in ts if t['session'] == (ts[0]['session'] if ts else None)]
    creates = sum(1 for t in first_session for c in t['calls'] if c['name'] in ('TaskCreate', 'TodoWrite'))
    sheet.check('ui', 'task list kept', creates >= 1, f'{creates} task-list calls in the first session')
    if second:
        resumed = sum(1 for t in ts[ts.index(second[0]):] for c in t['calls'] if c['name'] in ('TaskCreate', 'TodoWrite'))
        sheet.check('ui', 'task list rebuilt on resume', resumed >= 1, f'{resumed} task-list calls', gate=False)
    # A step the person saw finished never goes back to under way (the list stalled, Slack 2026-11-10).
    rank, seen, back = {'pending': 0, 'in_progress': 1, 'completed': 2}, {}, []
    for t in first_session:
        for c in t['calls']:
            updates = [(c['input'].get('taskId'), c['input'].get('status'))] if c['name'] == 'TaskUpdate' else [
                (todo.get('content'), todo.get('status')) for todo in c['input'].get('todos', [])] if c['name'] == 'TodoWrite' else []
            for key, status in updates:
                if key is None or status not in rank:
                    continue
                if rank[status] < seen.get(key, -1):
                    back.append(f'{key}: back to {status}')
                seen[key] = max(seen.get(key, -1), rank[status])
    sheet.check('ui', 'task list never moves back', not back, back[:3] or f'{len(seen)} steps')
    unchanged, changed = 0, []
    for t in ts:
        text = norm(t['shown'])
        for kind, block in handed_over(t):
            if norm(block) in text:
                unchanged += 1
            else:
                changed.append(f'{kind}: {norm(block)[:60]}')
    sheet.check('ui', 'blocks shown unchanged', not changed, f'{unchanged} unchanged; changed: {changed[:3]}')

    # Explanation: one narrow question to a model, reported only.
    if judge and answer and spec.get('judge', {}).get('explanation'):
        prompt = spec['judge']['explanation'] + '\n\nThe message:\n' + answer['shown'][:6000]
        try:
            verdict = subprocess.run(['claude', '-p', prompt, '--model', 'haiku'], capture_output=True, text=True, timeout=180).stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as error:
            verdict = f'not run: {error}'
        sheet.check('outcome', 'explanation (judge, report only)', verdict.upper().startswith('PASS'), verdict[:200], gate=False)
    return sheet


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('run', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--plugins', type=Path, default=ROOT / 'plugins', help='where the shipped copy is read from')
    parser.add_argument('--no-judge', action='store_true')
    args = parser.parse_args()
    spec = yaml.safe_load((HERE / args.scenario / 'scenario.yaml').read_text())
    sheet = grade(spec, args.run, args.plugins, args.baseline, not args.no_judge)
    (args.run / 'grades.json').write_text(json.dumps(sheet.rows, indent=1, ensure_ascii=False))
    for r in sheet.rows:
        mark = 'PASS' if r['pass'] else ('FAIL' if r['gate'] else 'note')
        print(f"{mark:4}  {r['dimension']:9} {r['check'][:60]:60} {r['evidence'][:110]}")
    failed = [r for r in sheet.rows if r['gate'] and not r['pass']]
    print(f'\n{len(sheet.rows) - len(failed)}/{len(sheet.rows)} pass; {len(failed)} gate(s) failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
