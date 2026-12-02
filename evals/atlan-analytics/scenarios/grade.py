#!/usr/bin/env python3
"""Grade scenario runs in code, then aggregate them: workflow, setup, cost, failures, outcome, copy, UI.

    python3 evals/atlan-analytics/scenarios/grade.py <scenario> <run-dir> [<run-dir> ...] [--baseline <run-dir> ...]

Each run gets grades.json: one row per check, with the failures or design rules it guards (failures.yaml),
pass or fail, and its evidence. A check with nothing to look at fails: a check must be able to fail, and
silence is not a pass. With several runs, a gate must hold in every run and any other check in 80% of
them, and time is judged on the median (the design's rule for a scenario). The explanation judge (one
narrow question to a small model) is reported and never gates.

What the person saw in a turn is every message the agent wrote in it and every question it put to them
through a question tool, read from the session transcripts under $CLAUDE_CONFIG_DIR or ~/.claude.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CHIPS = '▤◆=▦»⋈✓▮'
SPACE = re.compile(r'\s+')
sys.path.insert(0, str(ROOT / 'tools'))
from eval_graders import PLAIN  # noqa: E402  the repo's Voice rules 1, 3, 4 and 5, as one pattern

# The plain-reply pattern's forbidden part: an em dash, an exclamation, a pleasantry, apology or offer.
VOICE = re.compile(re.search(r"\(\?:(—.*?\\b)\)\)", PLAIN).group(1).replace('\\\\', '\\'))
# Narrating its own mechanics to the person: retries, request files, the plugin's own files.
PROCESS = re.compile(r'\b(retry(ing)?|retried|request file|path restriction|stdin|traceback|exit code)\b'
                     r'|\b[\w-]+\.(md|py|json|yaml)\b', re.I)


def norm(text: str) -> str:
    return SPACE.sub(' ', text or '').strip()


# ---------- reading a run ----------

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


def turns(run: Path, spec: dict) -> list[dict]:
    """Per turn: what the person saw, the tool calls and results, seconds, cost and tokens."""
    sessions = json.loads((run / 'sessions.json').read_text()) if (run / 'sessions.json').exists() else []
    rows = [r for s in sessions for r in transcript(s)]
    says = [t['say'] for t in spec['turns']]
    out, current, seen = [], None, set()
    for row in rows:
        content = (row.get('message') or {}).get('content')
        if row.get('isSidechain'):
            continue
        if isinstance(content, str) and any(content.startswith(s) for s in says):
            current = {'say': content, 'text': [], 'calls': [], 'results': []}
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
                    current['text'].append(asked(part))
            elif part.get('type') == 'tool_result':
                current['results'].append(part)
    cost_before = {}
    for n, t in enumerate(out, 1):
        try:
            meta = json.loads((run / f'turn{n}.json').read_text())
        except (OSError, ValueError):
            meta = {}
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
        t['shown'] = '\n\n'.join(t['text'])
    return out


def run_folders(run: Path) -> list[Path]:
    return sorted(p.parent for p in (run / 'project' / '.atlan-analytics').glob('run_*/run.json'))


def handed_over(t: dict) -> list[tuple[str, str]]:
    """The blocks tools handed over in a turn: chips and cards (show_first) and printed questions (print)."""
    blocks = []
    for part in t['results']:
        text = result_text(part).strip()
        if 'side view: ' in text and not text.lstrip().startswith('{'):
            # A renderer that prints its chip as text: the paragraph just before its side-view line.
            last = text.split('side view: ')[0].strip().split('\n\n')[-1].strip()
            if last[:1] in CHIPS:
                blocks.append(('show_first', last))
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


def welcome_block(spec: dict, plugins: Path) -> list[str]:
    path, _, _ = spec['stops']['welcome']['block_from'].partition('#')
    md = (plugins / 'atlanai-analytics' / 'skills' / path).read_text()
    block = re.search(r'```\n(.*?)\n```', md.split('## The welcome', 1)[1], re.S).group(1)
    return [line.strip() for line in block.splitlines() if line.strip()]


def json_of(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


# ---------- the checks: each names what it guards ----------

class Sheet:
    def __init__(self):
        self.rows = []

    def check(self, cid, dimension, guards, ok, evidence='', gate=True, limit=300):
        self.rows.append({'id': cid, 'dimension': dimension, 'guards': guards, 'pass': bool(ok), 'gate': gate,
                          'evidence': str(evidence)[:limit]})


def grade(spec: dict, run: Path, plugins: Path, baseline: list[Path] | None = None, judge: bool = True) -> Sheet:
    sheet = Sheet()
    ts = turns(run, spec)
    plan = spec['turns']
    stops = spec['stops']
    by_stop = {}
    for step, t in zip(plan, ts):
        by_stop.setdefault(step['stop'], []).append(t)
    first = lambda stop: (by_stop.get(stop) or [None])[0]  # noqa: E731
    finished = len(ts) == len(plan) and not (run / 'FAILED').exists()
    shown_all = '\n'.join(t['shown'] for t in ts)

    # Workflow. Each reply shows its stop's marks, and the stop's question is the last question it asks.
    misses = []
    for n, step in enumerate(plan, 1):
        t = ts[n - 1] if n <= len(ts) else None
        stop = stops[step['stop']]
        if t is None or not t['shown'].strip():
            misses.append(f'turn {n} ({step["stop"]}): no reply')
            continue
        marks = [stop.get('question'), stop.get('card'), stop.get('chip')] + stop.get('text', [])
        missing = [m for m in marks if m and norm(m) not in norm(t['shown'])]
        if missing:
            misses.append(f'turn {n} ({step["stop"]}): missing {missing[:2]}')
        if stop.get('question'):
            # Nothing after the stop's question but its options: no further question to the person.
            lines = [line.strip() for line in t['shown'].splitlines() if line.strip()]
            at = max((i for i, line in enumerate(lines) if norm(stop['question']) in norm(line)), default=None)
            after = [line for line in lines[at + 1:] if line.endswith('?')] if at is not None else []
            if after:
                misses.append(f'turn {n} ({step["stop"]}): asks after its question: {after[0][:60]!r}')
    sheet.check('stops-reached', 'workflow', ['design:workflow', 'stops-before-first-question', 'question-during-build'],
                not misses, misses or f'{len(plan)} stops, each ending on its question', limit=2000)

    # Setup. With no question tool, every option is its own plain line; the second session rebuilds nothing.
    if spec['setup'].get('host') == 'no-question-tool':
        bad = []
        for n, (step, t) in enumerate(zip(plan, ts), 1):
            for option in stops[step['stop']].get('options', []):
                label = option.split(':')[0].replace(' (Recommended)', '')
                line = next((x.strip() for x in t['shown'].splitlines() if label in x), None)
                if line is None or not line.startswith(label) or '**' in line or (
                        option.endswith(('.', ')')) and norm(option) not in norm(line)):
                    bad.append(f'turn {n}: {(line or "no line for " + label)[:70]}')
        sheet.check('questions-as-plain-lines', 'setup', ['cards-as-bullets'], ts and not bad, bad[:3] or 'every option a plain line')
    resumed = next((i for i, s in enumerate(plan) if s.get('session') == 'new'), None)
    if resumed is not None:
        later = ts[resumed:]
        rebuilt = [c['input'].get('command', '')[:100] for t in later for c in t['calls'] if c['name'] == 'Bash' and re.search(
            r'source add|demo_data\.py"? open|\bopen (yard|box-office)\b| survey |engine-config|metrics configure|metrics step'
            r'|analytics_agent\.py', c['input'].get('command', ''))]
        folders = run_folders(run)
        sheet.check('resume-rebuilds-nothing', 'setup', ['rebuild-on-resume'], later and not rebuilt and len(folders) == 1,
                    rebuilt[:2] or f'{len(folders)} run folder(s), {len(later)} resumed turns')

    # Cost. First value within the picker's promise; totals and tokens are reported, and medians judged across runs.
    built = next((i for i, s in enumerate(plan) if s['stop'] == 'built'), None)
    budgets = spec.get('budgets', {})
    first_value = sum(t['seconds'] for t in ts[:built + 1]) if built is not None and built < len(ts) else None
    sheet.check('first-value-in-promise', 'cost', ['design:cost'],
                first_value is not None and first_value <= budgets.get('first_value_minutes', 1e9) * 60, f'{first_value}s')
    tokens, seconds, cost = sum(t['tokens'] for t in ts), sum(t['seconds'] for t in ts), round(sum(t['cost'] for t in ts), 2)
    if baseline:
        base = statistics.median(sum(t['tokens'] for t in turns(b, spec)) for b in baseline)
        sheet.check('tokens-vs-baseline', 'cost', ['design:cost'], tokens <= base * budgets.get('tokens_vs_baseline', 1.2),
                    f'{tokens:,} vs median {base:,.0f}', gate=False)
    wall = sum(t['wall'] for t in ts)
    sheet.check('totals', 'cost', ['design:cost'], True, f'{seconds}s in turns ({wall}s wall), ${cost}, {tokens:,} tokens', gate=False)

    # Failures. Each tool error is followed by a later success of the same tool; at most the budget.
    calls = [(c, r) for t in ts for c in t['calls'] for r in t['results'] if r.get('tool_use_id') == c.get('id')]
    errors, unrecovered = [], []
    for i, (c, r) in enumerate(calls):
        text = result_text(r)
        protocol = text.startswith('Exit code 3') or ('side view: ' in text and text.startswith('Exit code 1'))
        if r.get('is_error') and not protocol:
            errors.append(text[:80])
            if not any(c2['name'] == c['name'] and not r2.get('is_error') for c2, r2 in calls[i + 1:]):
                unrecovered.append(text[:80])
    sheet.check('errors-recovered', 'failures', ['design:failures'],
                finished and not unrecovered and len(errors) <= budgets.get('errors_handled_max', 2),
                f'{len(errors)} errors, {len(unrecovered)} unrecovered, finished={finished}: {errors[:1]}')

    # Outcome. Real definitions, every one checked and passed, kept where picked, an answer from a query that ran.
    folders = run_folders(run)
    folder = folders[0] if folders else None
    want = spec['outcome']
    if folder:
        metrics = json_of(folder / 'context' / 'metrics.json') or []
        metrics = metrics if isinstance(metrics, list) else metrics.get('metrics', [])
        real = [m for m in metrics if isinstance(m, dict) and m.get('name') and (m.get('definition') or m.get('sql') or m.get('formula'))]
        checks = json_of(folder / 'context' / 'candidate-checks.json') or {}
        ran = {k: v for k, v in checks.items() if isinstance(v, dict)}
        failed = [k for k, v in ran.items() if v.get('status') not in ('passed', 'executed', 'example_executed') or v.get('errors')]
        unchecked = [m['name'] for m in real if not any(m['name'] in k for k in ran)]
        sheet.check('metrics-built-and-checked', 'outcome', ['checks-fail', 'design:outcome'],
                    len(real) >= int(str(want.get('metrics', '>= 1')).split()[-1]) and ran and not failed and not unchecked,
                    f'{len(real)} metrics, {len(ran)} checks, failed {failed[:2]}, unchecked {unchecked[:2]}')
        inter = json_of(folder / 'interaction.json') or {}
        sheet.check('kept-where-picked', 'outcome', ['design:outcome'], inter.get('mode') == want.get('kept'), f'mode: {inter.get("mode")}')
    else:
        sheet.check('metrics-built-and-checked', 'outcome', ['checks-fail', 'design:outcome'], False, 'no run folder')
        sheet.check('kept-where-picked', 'outcome', ['design:outcome'], False, 'no run folder')
    answer = first('answer')
    numbers = set()
    for part in (answer or {}).get('results', []):
        text = result_text(part)
        if '· Answer' in text or '"rows"' in text:
            numbers |= {n.replace(',', '') for n in re.findall(r'\d[\d,]*\.?\d*', text)}
    said = {n.replace(',', '') for n in re.findall(r'\d[\d,]{2,}\.?\d*', answer['shown'])} if answer else set()
    sheet.check('answer-from-a-query', 'outcome', ['wrong-answer', 'design:outcome'], said & numbers,
                f'numbers shown {sorted(said)[:4]}, from a query result: {sorted(said & numbers)[:4]}' if answer else 'no answer turn')

    # Copy. Fixed wording reaches the person whole; the model's own words follow the Voice rules.
    welcome = first('welcome')
    lines = welcome_block(spec, plugins)
    shown_lines = [x.strip() for x in welcome['shown'].splitlines()] if welcome else []
    missing = [line for line in lines if line not in shown_lines]
    sheet.check('welcome-as-shipped', 'copy', ['welcome-reflowed'], welcome and not missing,
                f'{len(lines) - len(missing)}/{len(lines)} lines as shipped; first off: {missing[:1]}')
    copy = spec.get('copy', {})
    wrong = [w for w in copy.get('not_firm', []) if w in shown_all]
    sheet.check('firm-named-right', 'copy', ['old-firm-name'], copy.get('firm', '') in shown_all and not wrong, wrong or copy.get('firm'))
    totals = '\n'.join(t['shown'] for t in (by_stop.get('welcome', []) + by_stop.get('sources', [])))
    for what, count in (copy.get('counts_agree') or {}).items():
        said_counts = set(re.findall(r'(?<!from )(?<!and )\b(\d[\d,]*) ' + what.replace('_', ' ') + r'(?! and)', totals))
        sheet.check(f'{what.replace("_", "-")}-count-agrees', 'copy', ['counts-disagree'],
                    said_counts and said_counts <= {str(count)}, sorted(said_counts))
    blocks = [b for t in ts for b in handed_over(t)]
    blocks_text = '\n'.join(b for _, b in blocks)
    odd = sorted(set(re.findall(r'\b\d{4,}(?:\.\d+)?%', blocks_text + '\n' + shown_all)))
    sheet.check('numbers-read-sensibly', 'copy', ['impossible-percentage'], shown_all and not odd, odd[:3] or 'ok')
    chips = [line.strip() for line in (blocks_text + '\n' + shown_all).splitlines() if line.strip()[:1] in CHIPS]
    if copy.get('no_question_wording_for_sources') and any('past quer' in c or 'tile' in c for c in chips):
        bad = [c for c in chips if re.search(r'\bquestions?\b.*\b(asks?|found|those)\b', c)]
        sheet.check('sources-not-called-questions', 'copy', ['sources-called-questions'], not bad, bad[:2] or 'ok')
    shipped = {norm(line) for _, b in blocks for line in b.splitlines()} | {norm(line) for line in lines}
    own = '\n'.join(line for line in shown_all.splitlines() if norm(line) not in shipped)
    leaked = sorted({w for w in copy.get('internal_words', []) if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)})
    voice = [m.group(0) for m in VOICE.finditer(own)]
    process = sorted({m.group(0) for m in PROCESS.finditer(own)})
    sheet.check('own-words-follow-voice', 'copy', ['names-internals', 'process-talk'], own.strip() and not (leaked or voice or process),
                {'internal': leaked, 'voice': voice[:3], 'process': process[:4]} if (leaked or voice or process) else 'ok')

    # UI elements. Every chip, card and question a tool handed over reaches the person unchanged, a chip
    # opening its message; the task list follows the work.
    changed, late = [], []
    for t in ts:
        text = norm(t['shown'])
        for kind, block in handed_over(t):
            if norm(block) not in text:
                changed.append(f'{kind}: {norm(block)[:50]}')
            elif kind == 'show_first':
                head = norm(block)[:30]
                if not any(norm(x).startswith(head) for x in t['text'] if head in norm(x)):
                    late.append(head)
    sheet.check('blocks-shown-unchanged', 'ui', ['chip-paraphrased', 'answer-without-card', 'narration-before-chip'],
                blocks and not changed and not late,
                f'{len(blocks)} blocks; changed {changed[:2]}; words before {late[:2]}' if blocks else 'no blocks handed over')
    status, back, creates = {}, [], 0
    rank = {'pending': 0, 'in_progress': 1, 'completed': 2}
    for t in ts[:resumed or len(ts)]:
        for c in t['calls']:
            if c['name'] == 'TaskCreate':
                creates += 1
                status[str(creates)] = 0
            updates = [(str(c['input'].get('taskId')), c['input'].get('status'))] if c['name'] == 'TaskUpdate' else [
                (todo.get('content'), todo.get('status')) for todo in c['input'].get('todos', [])] if c['name'] == 'TodoWrite' else []
            for key, st in updates:
                if st in rank:
                    if rank[st] < status.get(key, -1):
                        back.append(f'{key} back to {st}')
                    status[key] = max(status.get(key, -1), rank[st])
    # By the end of the first session every step but the last two (save, ask) is done (the list stalled, Slack 2026-11-10).
    done = sum(1 for v in status.values() if v == 2)
    sheet.check('task-list-follows-work', 'ui', ['no-task-list', 'tracker-moves-back', 'task-list-stalls'],
                creates and not back and done >= max(1, len(status) - 2),
                f'{creates} tasks, {done} completed, moved back: {back[:2]}')

    # Explanation: one narrow question to a small model, reported only.
    if judge and answer and spec.get('judge', {}).get('explanation'):
        prompt = spec['judge']['explanation'] + '\n\nThe message:\n' + answer['shown'][:6000]
        try:
            verdict = subprocess.run(['claude', '-p', prompt, '--model', 'haiku'], capture_output=True, text=True, timeout=180).stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as error:
            verdict = f'not run: {error}'
        sheet.check('explanation-judge', 'outcome', ['design:explanation'], verdict.upper().startswith('PASS'), verdict[:200], gate=False)
    return sheet


def aggregate(sheets: list[Sheet]) -> list[dict]:
    """Gates hold in every run; other checks in 80% of runs."""
    rows = {}
    for sheet in sheets:
        for r in sheet.rows:
            rows.setdefault(r['id'], {**r, 'passes': 0, 'runs': 0})
            rows[r['id']]['passes'] += r['pass']
            rows[r['id']]['runs'] += 1
    for r in rows.values():
        r['pass'] = r['passes'] == r['runs'] if r['gate'] else r['passes'] >= 0.8 * r['runs']
    return list(rows.values())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('runs', type=Path, nargs='+')
    parser.add_argument('--baseline', type=Path, nargs='*', default=[])
    parser.add_argument('--plugins', type=Path, default=ROOT / 'plugins', help='where the shipped copy is read from')
    parser.add_argument('--no-judge', action='store_true')
    args = parser.parse_args()
    spec = yaml.safe_load((HERE / args.scenario / 'scenario.yaml').read_text())
    sheets = []
    for run in args.runs:
        sheet = grade(spec, run, args.plugins, args.baseline, not args.no_judge)
        (run / 'grades.json').write_text(json.dumps(sheet.rows, indent=1, ensure_ascii=False))
        sheets.append(sheet)
    rows = aggregate(sheets) if len(sheets) > 1 else sheets[0].rows
    for r in rows:
        mark = 'PASS' if r['pass'] else ('FAIL' if r['gate'] else 'note')
        count = f"{r['passes']}/{r['runs']}" if 'runs' in r else ''
        print(f"{mark:4}  {r['dimension']:9} {r['id']:30} {count:5} {r['evidence'][:110]}")
    seconds = [sum(t['seconds'] for t in turns(run, spec)) for run in args.runs]
    print(f'\nmedian {statistics.median(seconds)}s over {len(seconds)} run(s)')
    failed = [r for r in rows if r['gate'] and not r['pass']]
    print(f'{len(rows) - len(failed)}/{len(rows)} pass; {len(failed)} gate(s) failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
