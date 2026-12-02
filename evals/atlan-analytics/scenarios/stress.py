#!/usr/bin/env python3
"""Stress-test a scenario's grader against the failures we have seen (failures.yaml).

    python3 evals/atlan-analytics/scenarios/stress.py <scenario> <good-run-dir> [--plugins <dir>]
    python3 evals/atlan-analytics/scenarios/stress.py <scenario> --record <fixture> --from <run-dir> --turns N --keep <what>

Each failure is checked one of two ways. A fixture is a recorded excerpt of a real run that failed: the
guarding check must fail on it. A mutation applies the failure to a copy of the good run's raw transcript
and run folder, so the grader's own reading of transcripts is tested too: the guarding check must fail on
the copy. Either way the check must pass on the good run, or it proves nothing.

It also checks coverage both ways: every gate guards a failure or a design rule, and every failure is
guarded by a gate. A gate that guards nothing has not earned its place.

--record writes a fixture: the run's first N turns, the person's messages, and only what --keep names
(text: what the agent wrote; tasks: task-list calls; blocks: tool results that hand over a chip or card;
calls: every tool call and result), with local paths replaced, plus the run folder's small files.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import grade as G  # noqa: E402

FIXTURES = HERE / 'fixtures'
SMALL = ('run.json', 'interaction.json', 'context/metrics.json', 'context/candidate-checks.json')


# ---------- a run as raw rows, grouped by turn ----------

def load_rows(run: Path) -> dict[str, list[dict]]:
    return {s: G.transcript(s) for s in json.loads((run / 'sessions.json').read_text())}


def turn_of(rows: dict, spec: dict) -> list[tuple[str, int, int]]:
    """Each turn's session and the row index where it starts, in order."""
    says = [t['say'] for t in spec['turns']]
    marks = []
    for sid, rs in rows.items():
        for i, r in enumerate(rs):
            c = (r.get('message') or {}).get('content')
            if isinstance(c, str) and any(c.startswith(s) for s in says) and not r.get('isSidechain'):
                marks.append((sid, i))
    out = []
    for k, (sid, i) in enumerate(marks):
        end = next((j for s2, j in marks[k + 1:] if s2 == sid), len(rows[sid]))
        out.append((sid, i, end))
    return out


def turn_rows(rows, spec, stop):
    n = [s['stop'] for s in spec['turns']].index(stop)
    sid, a, b = turn_of(rows, spec)[n]
    return rows[sid][a:b]


def add_to_turn(rows, spec, stop, content):
    """Insert an assistant message at the end of the first turn that reaches `stop`."""
    n = [s['stop'] for s in spec['turns']].index(stop)
    sid, _, end = turn_of(rows, spec)[n]
    rows[sid].insert(end, assistant_row(content, sid))


def texts(rs):
    for r in rs:
        if (r.get('message') or {}).get('role') == 'assistant' and isinstance(r['message'].get('content'), list):
            for part in r['message']['content']:
                if part.get('type') == 'text':
                    yield part


def tool_uses(rs):
    for r in rs:
        if isinstance((r.get('message') or {}).get('content'), list):
            for part in r['message']['content']:
                if part.get('type') == 'tool_use':
                    yield r, part


def assistant_row(content, sid):
    return {'type': 'assistant', 'sessionId': sid, 'message': {'id': f'msg_stress_{abs(hash(str(content)))}', 'role': 'assistant', 'content': content}}


# ---------- mutations: one past failure each, on raw rows and the run folder ----------

def m_drop_turns_after_build(rows, spec, run):
    n = [s['stop'] for s in spec['turns']].index('built')
    for sid, a, _ in turn_of(rows, spec)[n + 1:]:
        rows[sid] = rows[sid][:a]


def m_ask_after_sources_question(rows, spec, run):
    add_to_turn(rows, spec, 'sources', [{'type': 'text', 'text': 'Which warehouse do you use?'}])


def m_survey_in_second_session(rows, spec, run):
    add_to_turn(rows, spec, 'answer', [{'type': 'tool_use', 'id': 'toolu_stress_survey', 'name': 'Bash',   # second session
                                         'input': {'command': 'python3 project.py --run-dir r survey ./demo/box-office'}}])


def m_checks_failed(rows, spec, run):
    for p in (run / 'project' / '.atlan-analytics').glob('run_*/context/candidate-checks.json'):
        checks = json.loads(p.read_text())
        first = next(k for k, v in checks.items() if isinstance(v, dict))
        checks[first].update(status='failed', errors=['no such table: TIX.events'])
        p.write_text(json.dumps(checks))


def m_answer_without_a_query(rows, spec, run):
    t = turn_rows(rows, spec, 'answer')
    for r, part in tool_uses(t):
        part['name'] = 'Read'   # the query never ran: its result no longer counts as one
    for part in texts(t):
        part['text'] = re.sub(r'\d[\d,]{2,}', '9,999', part['text'])


def m_reflow_welcome(rows, spec, run):
    for part in texts(turn_rows(rows, spec, 'welcome')):
        part['text'] = re.sub(r'(?<=[a-z,])\n(?=[a-z])', ' ', part['text'])


def m_old_firm_name(rows, spec, run):
    for part in texts(turn_rows(rows, spec, 'close')):
        part['text'] = part['text'].replace('Ticketfuddle', 'TicketMonster')


def m_chip_count_756(rows, spec, run):
    for part in texts(turn_rows(rows, spec, 'sources')):
        part['text'] = part['text'].replace('75 past queries', '756 past queries')


def m_questions_chip(rows, spec, run):
    add_to_turn(rows, spec, 'built', [{'type': 'text', 'text': "» **10 questions Ticketfuddle's team asks** · found in 70 of its 75 past queries"}])


def m_sentence_before_chip(rows, spec, run):
    for part in texts(turn_rows(rows, spec, 'sources')):
        if part['text'].lstrip().startswith('▤'):
            part['text'] = 'The data is loaded. Here is what I found.\n\n' + part['text']


def m_drop_answer_card(rows, spec, run):
    for part in texts(turn_rows(rows, spec, 'answer')):
        part['text'] = re.sub(r'\*\*[^\n]*· Answer[\s\S]*?(?=\n\n[A-Z]|\Z)', '', part['text'])


def m_task_back_to_in_progress(rows, spec, run):
    add_to_turn(rows, spec, 'built', [{'type': 'tool_use', 'id': 'toolu_stress_back', 'name': 'TaskUpdate',
                                        'input': {'taskId': '1', 'status': 'in_progress'}}])


MUTATIONS = {name[2:].replace('_', '-'): fn for name, fn in globals().items() if name.startswith('m_')}


# ---------- grading a run whose transcripts live somewhere else ----------

def staged(rows: dict, run: Path, into: Path) -> Path:
    """A run folder and a config dir holding these transcripts, for grade.py to read."""
    target = into / 'run'
    target.mkdir(parents=True)
    for f in list(run.glob('turn*')) + [run / 'sessions.json']:
        if f.exists():
            shutil.copy(f, target / f.name)
    for p in (run / 'project' / '.atlan-analytics').glob('run_*'):
        for name in SMALL:
            if (p / name).exists():
                dest = target / 'project' / '.atlan-analytics' / p.name / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(p / name, dest)
    projects = into / 'config' / 'projects' / 'stress'
    projects.mkdir(parents=True)
    for sid, rs in rows.items():
        (projects / f'{sid}.jsonl').write_text('\n'.join(json.dumps(r) for r in rs) + '\n')
    return target


def check_of(spec, run, plugins, config: Path | None, cid):
    old = os.environ.get('CLAUDE_CONFIG_DIR')
    if config:
        os.environ['CLAUDE_CONFIG_DIR'] = str(config)
    try:
        rows = G.grade(spec, run, plugins, judge=False).rows
    finally:
        if config:
            if old is None:
                os.environ.pop('CLAUDE_CONFIG_DIR', None)
            else:
                os.environ['CLAUDE_CONFIG_DIR'] = old
    return next((r for r in rows if r['id'] == cid), None), rows


# ---------- recording a fixture ----------

def record(spec, name, run: Path, upto: int, keep: set[str], only: set[int] | None = None, match: str | None = None):
    rows = load_rows(run)
    spans = turn_of(rows, spec)[:upto]
    out = FIXTURES / name
    shutil.rmtree(out, ignore_errors=True)
    (out / 'transcripts').mkdir(parents=True)
    home = str(run.resolve())
    blocks_ids = set()
    kept = {}
    for n, (sid, a, b) in enumerate(spans, 1):
        for r in rows[sid][a:b]:
            c = (r.get('message') or {}).get('content')
            if r.get('isSidechain'):
                continue
            if isinstance(c, str):
                if any(c.startswith(t['say']) for t in spec['turns']):
                    kept.setdefault(sid, []).append({'type': 'user', 'sessionId': sid, 'message': {'role': 'user', 'content': c}})
                continue
            if not isinstance(c, list) or (only and n not in only):
                continue
            parts = []
            for part in c:
                kind = part.get('type')
                if kind == 'text' and r['message'].get('role') == 'assistant' and 'text' in keep:
                    if not match or re.search(match, part['text']):
                        parts.append(part)
                elif kind == 'tool_use' and ('calls' in keep or ('tasks' in keep and part['name'].startswith('Task'))):
                    parts.append(part)
                elif kind == 'tool_result':
                    text = G.result_text(part)
                    hands = 'show_first' in text or '"print"' in text or 'side view: ' in text
                    if 'calls' in keep or ('blocks' in keep and hands):
                        parts.append(part)
                        blocks_ids.add(part.get('tool_use_id'))
            if parts:
                kept.setdefault(sid, []).append({'type': r.get('type'), 'sessionId': sid,
                                                 'message': {'id': r['message'].get('id'), 'role': r['message'].get('role'), 'content': parts}})
    scrub = lambda s: s.replace(home, '<run>').replace(str(Path.home()), '<home>')  # noqa: E731
    for sid, rs in kept.items():
        (out / 'transcripts' / f'{sid}.jsonl').write_text(scrub('\n'.join(json.dumps(r, ensure_ascii=False) for r in rs)) + '\n')
    sids = [sid for sid, _, _ in spans]
    (out / 'sessions.json').write_text(json.dumps(list(dict.fromkeys(sids))))
    for n in range(1, upto + 1):
        meta = G.json_of(run / f'turn{n}.json') or {}
        (out / f'turn{n}.json').write_text(json.dumps({'session_id': meta.get('session_id')}))
        if (run / f'turn{n}.seconds').exists():
            shutil.copy(run / f'turn{n}.seconds', out / f'turn{n}.seconds')
    for p in (run / 'project' / '.atlan-analytics').glob('run_*'):
        for small in SMALL[:2]:   # where it was kept; nothing from the built context
            if (p / small).exists():
                dest = out / 'project' / '.atlan-analytics' / p.name / small
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(scrub((p / small).read_text()))
    print(f'recorded {out.relative_to(HERE)}: {sum(len(v) for v in kept.values())} rows, '
          f'{sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) // 1024} KB')


# ---------- the stress test ----------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('good', type=Path, nargs='?')
    parser.add_argument('--plugins', type=Path, default=G.ROOT / 'plugins')
    parser.add_argument('--record')
    parser.add_argument('--from', dest='source', type=Path)
    parser.add_argument('--turns', type=int)
    parser.add_argument('--keep', default='text')
    parser.add_argument('--only', help='keep content from these turns only, e.g. 4 or 4,7')
    parser.add_argument('--match', help='keep only text parts matching this pattern')
    args = parser.parse_args()
    spec = yaml.safe_load((HERE / args.scenario / 'scenario.yaml').read_text())
    if args.record:
        only = {int(x) for x in args.only.split(',')} if args.only else None
        record(spec, args.record, args.source, args.turns, set(args.keep.split(',')), only, args.match)
        return 0
    catalog = yaml.safe_load((HERE / 'failures.yaml').read_text())
    failures = catalog['failures']
    good_rows = G.grade(spec, args.good, args.plugins, judge=False).rows
    good = {r['id']: r for r in good_rows}
    results, problems = [], []

    # Coverage both ways.
    known = {f['id'] for f in failures} | set(catalog['design_rules'])
    for r in good_rows:
        if r['gate'] and not set(r['guards']) & known:
            problems.append(f"gate {r['id']} guards nothing in failures.yaml")
    gates = {r['id'] for r in good_rows if r['gate']}
    for f in failures:
        if f['guarded_by'] not in gates:
            problems.append(f"{f['id']} is guarded by {f['guarded_by']}, which is not a gate this scenario runs")

    base_rows = load_rows(args.good)
    for f in failures:
        cid = f['guarded_by']
        clean = bool(good.get(cid, {}).get('pass'))
        with tempfile.TemporaryDirectory() as tmp:
            if 'fixture' in f:
                fx = FIXTURES / f['fixture']
                config = Path(tmp) / 'config'
                (config / 'projects').mkdir(parents=True)
                shutil.copytree(fx / 'transcripts', config / 'projects' / 'fixture')
                row, _ = check_of(spec, fx, args.plugins, config, cid)
                how = 'real run'
            else:
                rows = copy.deepcopy(base_rows)
                run = staged(rows, args.good, Path(tmp))
                MUTATIONS[f['mutation']](rows, spec, run)
                for sid, rs in rows.items():
                    (Path(tmp) / 'config' / 'projects' / 'stress' / f'{sid}.jsonl').write_text('\n'.join(json.dumps(r) for r in rs) + '\n')
                row, _ = check_of(spec, run, args.plugins, Path(tmp) / 'config', cid)
                how = 'mutation'
        caught = row is not None and not row['pass']
        results.append({**{k: f[k] for k in ('id', 'what', 'source', 'guarded_by')}, 'how': how,
                        'caught': caught, 'passes_on_the_good_run': clean, 'evidence': row['evidence'] if row else 'no such check'})
        mark = 'caught' if caught and clean else 'MISSED' if not caught else 'caught (good run fails it too)'
        print(f"{mark:30} {f['id']:28} {how:9} -> {cid}")
    (args.good / 'stress.json').write_text(json.dumps({'results': results, 'problems': problems}, indent=1))
    for p in problems:
        print('COVERAGE', p)
    ok = sum(r['caught'] and r['passes_on_the_good_run'] for r in results)
    print(f'\n{ok}/{len(results)} caught by a check the good run passes; {len(problems)} coverage problem(s)')
    return 0 if ok == len(results) and not problems else 1


if __name__ == '__main__':
    sys.exit(main())
