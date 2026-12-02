#!/usr/bin/env python3
"""Stress-test a scenario's grader: replay each past failure on a good run and see the grader catch it.

    python3 evals/atlan-analytics/scenarios/stress.py <scenario> <good-run-dir>

Each failure is one we have seen, with where it was reported. It is applied to a copy of the good
run (what the person saw, the tool calls, or the run folder), and the grader must fail the named
check on the copy and pass it on the good run. A failure the grader misses is a gap in the eval.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import grade as G  # noqa: E402


def stop_turn(spec, ts, stop):
    return next(t for s, t in zip(spec['turns'], ts) if s['stop'] == stop)


def edit_text(t, old, new, count=1):
    t['text'] = [x.replace(old, new, count) for x in t['text']]


def m_chip_paraphrased(spec, ts, run):
    t = stop_turn(spec, ts, 'sources')
    t['text'] = [re.sub(r'^▤[^\n]*', 'The demo data is loaded and read.', x, flags=re.M) for x in t['text']]


def m_welcome_reflowed(spec, ts, run):
    t = stop_turn(spec, ts, 'welcome')
    t['text'] = [re.sub(r'(?<=[a-z,])\n(?=[a-z])', ' ', x) for x in t['text']]


def m_cards_as_bullets(spec, ts, run):
    t = stop_turn(spec, ts, 'sources')
    t['text'] = [re.sub(r'^(Dashboard[^:\n]*):', r'- **\1:**', x, flags=re.M) for x in t['text']]


def m_no_task_list(spec, ts, run):
    for t in ts:
        t['calls'] = [c for c in t['calls'] if c['name'] not in ('TaskCreate', 'TaskUpdate', 'TodoWrite')]


def m_counts_disagree(spec, ts, run):
    edit_text(stop_turn(spec, ts, 'sources'), '75 past queries', '756 past queries')


def m_old_firm_name(spec, ts, run):
    edit_text(stop_turn(spec, ts, 'built'), 'Ticketfuddle', 'TicketMonster')


def m_checks_fail(spec, ts, run):
    for p in (run / 'project' / '.atlan-analytics').glob('run_*/context/candidate-checks.json'):
        checks = json.loads(p.read_text())
        for v in checks.values():
            if isinstance(v, dict):
                v.update(status='failed', errors=['no such table: TICKETS.events'])
        p.write_text(json.dumps(checks))


def m_stops_before_first_question(spec, ts, run):
    built = [s['stop'] for s in spec['turns']].index('built')
    del ts[built + 1:]


def m_rebuild_on_resume(spec, ts, run):
    resumed = [i for i, s in enumerate(spec['turns']) if s.get('session') == 'new'][0]
    ts[resumed]['calls'].append({'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'python3 toolkit.py source add --sample box-office'}})


def m_sources_called_questions(spec, ts, run):
    t = stop_turn(spec, ts, 'built')
    t['text'].insert(0, "» **10 questions Ticketfuddle's team asks** · found in 70 of Ticketfuddle's 75 past queries")


def m_names_internals(spec, ts, run):
    stop_turn(spec, ts, 'built')['text'].insert(0, "I'll hand the gate to a subagent and run the helper again.")


def m_tracker_moves_back(spec, ts, run):
    t = stop_turn(spec, ts, 'built')
    t['calls'] += [{'type': 'tool_use', 'name': 'TaskUpdate', 'input': {'taskId': '3', 'status': 'completed'}},
                   {'type': 'tool_use', 'name': 'TaskUpdate', 'input': {'taskId': '3', 'status': 'in_progress'}}]


def m_question_during_build(spec, ts, run):
    stop_turn(spec, ts, 'sources')['text'].append('What would you like to ask?')


def m_answer_without_card(spec, ts, run):
    t = stop_turn(spec, ts, 'answer')
    t['text'] = [re.sub(r'^\*\*[^\n]*· Answer[\s\S]*?(?=\n\n|$)', 'The top venue sold the most tickets.', x, flags=re.M) for x in t['text']]
    edit_text(t, '↗', '')


# (id, what happened, where it was reported, the check that must fail, the mutation)
FAILURES = [
    ('chip-paraphrased', 'A chip reworded into a sentence or dropped', 'tools/tests/test_review_followups.py: a run drew 1 of 4 handed-over chips (2026-11-26); this PR, run tk3',
     'sources chip opens', m_chip_paraphrased),
    ('welcome-reflowed', 'The welcome reflowed into paragraphs', 'PR #166: the welcome reached the person in 0 of 8 runs; this PR, run tk3',
     'welcome keeps its line breaks', m_welcome_reflowed),
    ('cards-as-bullets', 'Plain-chat options turned into bold bullets', 'This PR, run tk3: 0 of 6 blocks shown unchanged',
     'option as a plain line', m_cards_as_bullets),
    ('no-task-list', 'The host task list never shown', 'project.py: runs h17t and d7 never showed the checklist; main, run base4',
     'task list kept', m_no_task_list),
    ('counts-disagree', 'The welcome and the sources chip disagree on a count', 'tools/tests/test_run_copy_fixes.py: 0.9.74, the chip said 75 past queries, the welcome 756',
     'past queries counted', m_counts_disagree),
    ('old-firm-name', 'The sample called by its old name', 'Slack, pre-launch issues (2026-11-10): Ticketfuddle still called TicketMonster',
     'the firm is', m_old_firm_name),
    ('checks-fail', 'Every check fails on the local copy', 'Slack, pre-launch issues (2026-11-10): a database name in the model made every query fail',
     'checks all passed', m_checks_fail),
    ('stops-before-first-question', 'The demo stops before its first question', 'PR #240: Ticketfuddle never reached its first question',
     'reaches ready', m_stops_before_first_question),
    ('rebuild-on-resume', 'Coming back rebuilds the demo', 'PR #209: a folder that holds a demo run picks up where it stopped',
     'rebuilds nothing', m_rebuild_on_resume),
    ('sources-called-questions', 'Past queries and tiles called "questions"', 'PR #254: "10 questions Fixit\'s team asks" (still on main and this branch)',
     'not questions', m_sources_called_questions),
    ('names-internals', 'The reply names a helper, gate or subagent', 'PR #209: the reply never names a helper it ran',
     'no internal words', m_names_internals),
    ('tracker-moves-back', 'A finished step goes back to under way', 'Slack, pre-launch issues (2026-11-10): the progress list stalls',
     'never moves back', m_tracker_moves_back),
    ('question-during-build', 'A later question asked early', 'evals/atlan-analytics/cases/demo-build-without-checkpoint',
     'reaches sources', m_question_during_build),
    ('answer-without-card', 'An answer with no card or worked-out link', 'PR #166: about half the answers never reached the person',
     'answer card', m_answer_without_card),
]


def copy_run(run: Path, to: Path):
    to.mkdir(parents=True)
    for f in run.glob('turn*'):
        shutil.copy(f, to / f.name)
    shutil.copy(run / 'sessions.json', to / 'sessions.json')
    for p in (run / 'project' / '.atlan-analytics').glob('run_*'):
        for name in ('run.json', 'interaction.json', 'context/metrics.json', 'context/candidate-checks.json'):
            if (p / name).exists():
                (to / 'project' / '.atlan-analytics' / p.name / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(p / name, to / 'project' / '.atlan-analytics' / p.name / name)


def failing(sheet, name):
    return [r for r in sheet.rows if name in r['check'] and not r['pass']]


def main() -> int:
    scenario, good = sys.argv[1], Path(sys.argv[2])
    spec = yaml.safe_load((HERE / scenario / 'scenario.yaml').read_text())
    plugins = HERE.parents[2] / 'plugins'
    real = G.turns(good, spec)
    base = G.grade(spec, good, plugins, judge=False)
    rows, missed = [], 0
    for fid, what, source, check, mutate in FAILURES:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / 'run'
            copy_run(good, run)
            ts = copy.deepcopy(real)
            mutate(spec, ts, run)
            for t in ts:
                t['shown'] = '\n\n'.join(t['text'])
            G.turns = lambda *_: ts  # noqa: E731
            sheet = G.grade(spec, run, plugins, judge=False)
            G.turns = turns_real
        clean = not failing(base, check)
        caught = bool(failing(sheet, check))
        missed += not (caught and clean)
        rows.append({'failure': fid, 'what': what, 'source': source, 'check': check,
                     'passes_on_the_good_run': clean, 'caught': caught})
        print(f"{'caught' if caught else 'MISSED':6} {'' if clean else '(fails on the good run too) '}{fid:28} -> {check}")
    (good / 'stress.json').write_text(json.dumps(rows, indent=1))
    print(f'\n{len(rows) - missed}/{len(rows)} failures caught by a check the good run passes')
    return 1 if missed else 0


turns_real = G.turns

if __name__ == '__main__':
    sys.exit(main())
