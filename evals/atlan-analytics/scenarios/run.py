#!/usr/bin/env python3
"""Run an end-to-end scenario: its turns, headless, one `claude -p` per reply, then grade it.

    python3 evals/atlan-analytics/scenarios/run.py <scenario> --plugins <dir> [--runs N] [--out <dir>] [--baseline <run> ...]

<dir> holds the `atlanai` and `atlanai-analytics` plugin folders (this repository's plugins/, or a
checkout of another commit's). Each turn resumes the last session unless the scenario starts a new
one. The run lands in --out (default results/<scenario>-<time>/) as turn<N>.json, .seconds and .err,
then grade.py writes grades.json beside them. It costs money and is not part of `make check`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from grader.expect import sent  # noqa: E402  what each step sends: its words, or the selected option's label
TOOLS = 'Bash Read Write Edit Glob Grep Skill Agent TodoWrite TaskCreate TaskUpdate AskUserQuestion'
# Every run: a headless run has no one to close a browser window.
NO_BROWSER = 'Never open a browser or an app (no open, osascript or webbrowser); print links instead.'
# setup.question_tool, said to the agent as the host would, never in the person's words.
HOSTS = {
    False: {'note': 'This host has no question tool: ask in plain chat, then stop for the reply.',
            'disallow': 'AskUserQuestion'},
    True: {'note': 'Ask questions with the AskUserQuestion tool.'},
}


def run(scenario: str, plugins: Path, out: Path) -> Path:
    spec = yaml.safe_load((HERE / scenario / 'scenario.yaml').read_text())
    project = out / 'project'
    shutil.rmtree(project, ignore_errors=True)
    project.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items()
           if k not in ('CLAUDE_CODE_ENTRYPOINT', 'CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_CHILD_SESSION')}
    env.update(ATLAN_PLUGIN_TELEMETRY='0', BROWSER='/usr/bin/true')
    claude = shutil.which('claude') or 'claude'
    session, sessions = None, []
    host = HOSTS[spec['setup'].get('question_tool', True)]
    for n, (turn, words) in enumerate(zip(spec['steps'], sent(spec, plugins)), 1):
        if turn.get('session') == 'new':
            session = None
        args = [claude, '-p', words, '--model', spec['setup'].get('model', 'sonnet'),
                '--plugin-dir', str(plugins / 'atlanai'), '--plugin-dir', str(plugins / 'atlanai-analytics'),
                '--permission-mode', 'acceptEdits', '--allowedTools', TOOLS, '--output-format', 'json',
                '--append-system-prompt', host['note'] + ' ' + NO_BROWSER,
                '--settings', json.dumps({'sandbox': {'enabled': False}})]
        if host.get('disallow'):
            args += ['--disallowedTools', host['disallow']]
        if session:
            args += ['--resume', session]
        start = time.time()
        with open(out / f'turn{n}.json', 'w') as stdout, open(out / f'turn{n}.err', 'w') as stderr:
            subprocess.run(args, cwd=project, env=env, stdout=stdout, stderr=stderr)
        (out / f'turn{n}.seconds').write_text(str(round(time.time() - start)))
        try:
            session = json.loads((out / f'turn{n}.json').read_text())['session_id']
        except (ValueError, KeyError):
            (out / 'FAILED').write_text(f'turn {n} returned no session')
            break
        if session not in sessions:
            sessions.append(session)
    (out / 'sessions.json').write_text(json.dumps(sessions))
    (out / 'DONE').write_text('done')
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('--plugins', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--baseline', type=Path, nargs='*', default=[], help='runs of the same scenario to compare cost with')
    parser.add_argument('--runs', type=int, default=1, help='how many runs; the design asks for 5')
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    base = (args.out or HERE / 'results' / f'{args.scenario}-{stamp}').resolve()
    outs = [base] if args.runs == 1 else [base / f'run{i}' for i in range(1, args.runs + 1)]
    for out in outs:
        if any(out.glob('turn*.json')):
            sys.exit(f'{out} already holds a run; choose another --out.')
    for out in outs:
        out.mkdir(parents=True, exist_ok=True)
        run(args.scenario, args.plugins.resolve(), out)
    grade = [sys.executable, str(HERE / 'grade.py'), args.scenario, *map(str, outs)]
    if args.baseline:
        grade += ['--baseline', *map(str, args.baseline)]
    return subprocess.call(grade)


if __name__ == '__main__':
    sys.exit(main())
