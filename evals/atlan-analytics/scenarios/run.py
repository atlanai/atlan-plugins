#!/usr/bin/env python3
"""Run an end-to-end scenario: its steps in headless Claude Code, then grade it.

    python3 evals/atlan-analytics/scenarios/run.py <scenario> --plugins <dir> [--runs N] [--out <dir>]

<dir> holds the `atlanai` and `atlanai-analytics` plugin folders (this repository's plugins/, or a
checkout of another commit's). With `question_tool: true` (Claude Code and Desktop) one Claude Code
process per session talks stream-json, and the runner is the person at the question tool: a step
answers the question the agent is waiting on (a select clicks its option, a say types its words),
and a step ends when the agent asks its next question or ends its turn. With `question_tool: false`
each step is one `claude -p` that resumes the last session. A step with `session: new` starts a new
session in the same folder. The run lands in --out (default results/<scenario>-<time>/) as
turn<N>.json, .seconds and .err, then grade.py writes grades.json beside them. It costs money and is
not part of `make check`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from grader.expect import live_labels, sent, shipped  # noqa: E402  what each step sends: its words, or the option's label
TOOLS = 'Bash Read Write Edit Glob Grep Skill Agent TodoWrite TaskCreate TaskUpdate AskUserQuestion'
# Every run: a headless run has no one to close a browser window.
NO_BROWSER = 'Never open a browser or an app (no open, osascript or webbrowser); print links instead.'
# setup.question_tool, said to the agent as the host would, never in the person's words.
HOSTS = {
    False: {'note': 'This host has no question tool: ask in plain chat, then stop for the reply.',
            'disallow': 'AskUserQuestion'},
    True: {'note': ''},
}
STEP_TIMEOUT = 40 * 60   # seconds a step may take before the run is marked failed


class Session:
    """One Claude Code process over stream-json, with this runner answering its permission prompts: every tool is
    allowed, and the question tool is answered with the step's option label or words."""

    def __init__(self, args, cwd, env):
        self.proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(line) for line in self.proc.stdout] + [self.lines.put(None)],
                         daemon=True).start()
        self.pending, self.session_id, self.cost, self.usage, self.counted = None, None, 0.0, {}, set()
        self.send({'type': 'control_request', 'request_id': 'init', 'request': {'subtype': 'initialize', 'hooks': None}})

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + '\n')
        self.proc.stdin.flush()

    def answer(self, request, updated):
        self.send({'type': 'control_response', 'response': {'subtype': 'success', 'request_id': request['request_id'],
                                                            'response': {'behavior': 'allow', 'updatedInput': updated}}})

    def step(self, words):
        """Send the step: the answer to the waiting question, or a new message. Returns when the agent asks its
        next question or ends its turn; None when the process ended or timed out."""
        if self.pending:
            inp = self.pending['request']['input']
            self.answer(self.pending, {**inp, 'answers': {q['question']: words for q in inp.get('questions', [])}})
            self.pending = None
        else:
            self.send({'type': 'user', 'message': {'role': 'user', 'content': words}})
        self.usage = {}
        end = time.time() + STEP_TIMEOUT
        while True:
            try:
                line = self.lines.get(timeout=max(1, end - time.time()))
            except queue.Empty:
                return None
            if line is None:
                return None
            try:
                o = json.loads(line)
            except ValueError:
                continue
            self.session_id = o.get('session_id') or self.session_id
            message = o.get('message') or {}
            if o.get('type') == 'assistant' and message.get('id') not in self.counted:
                # Tokens per step, from each message once (a message arrives once per content block).
                self.counted.add(message.get('id'))
                for k, v in (message.get('usage') or {}).items():
                    if isinstance(v, int):
                        self.usage[k] = self.usage.get(k, 0) + v
            if o.get('type') == 'control_request' and o['request'].get('subtype') == 'can_use_tool':
                if o['request'].get('tool_name') == 'AskUserQuestion':
                    self.pending = o
                    return 'asked'
                self.answer(o, o['request']['input'])
            elif o.get('type') == 'result':
                self.cost = o.get('total_cost_usd') or self.cost
                return 'ended'

    def finish(self):
        """The person leaves: a waiting question is declined and the turn runs out, so Claude Code reports the
        session's cost. Returns it."""
        if self.pending:
            self.send({'type': 'control_response', 'response': {
                'subtype': 'success', 'request_id': self.pending['request_id'],
                'response': {'behavior': 'deny', 'message': 'The person closed the session without answering.'}}})
            self.pending = None
            end = time.time() + 120
            while time.time() < end:
                try:
                    line = self.lines.get(timeout=max(1, end - time.time()))
                except queue.Empty:
                    break
                if line is None:
                    break
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if o.get('type') == 'control_request' and o['request'].get('subtype') == 'can_use_tool':
                    self.send({'type': 'control_response', 'response': {
                        'subtype': 'success', 'request_id': o['request_id'],
                        'response': {'behavior': 'deny', 'message': 'The person closed the session.'}}})
                elif o.get('type') == 'result':
                    self.cost = o.get('total_cost_usd') or self.cost
                    break
        return self.cost

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.terminate()
            self.proc.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


def settle(live, last_turn):
    """End a session and put its cost, known only when its turn ends, on its last step."""
    cost = live.finish()
    live.close()
    try:
        meta = json.loads(last_turn.read_text())
        meta['total_cost_usd'] = cost
        last_turn.write_text(json.dumps(meta))
    except (OSError, ValueError):
        pass


def run(scenario: str, plugins: Path, out: Path) -> Path:
    spec = yaml.safe_load((HERE / scenario / 'scenario.yaml').read_text())
    project = out / 'project'
    shutil.rmtree(project, ignore_errors=True)
    project.mkdir(parents=True)
    seed = spec['setup'].get('seed')
    if seed:   # files the person brought (an eval set), copied into the working folder's .atlan-analytics/ first
        shutil.copytree(HERE / scenario / seed, project / '.atlan-analytics', dirs_exist_ok=True)
    ship = shipped(spec, HERE.parents[2] / 'plugins')
    env = {k: v for k, v in os.environ.items()
           if k not in ('CLAUDE_CODE_ENTRYPOINT', 'CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_CHILD_SESSION')}
    env.update(ATLAN_PLUGIN_TELEMETRY='0', BROWSER='/usr/bin/true')
    claude = shutil.which('claude') or 'claude'
    session, sessions, live = None, [], None
    question_tool = spec['setup'].get('question_tool', True)
    host = HOSTS[question_tool]
    base = [claude, '--model', spec['setup'].get('model', 'sonnet'),
            '--plugin-dir', str(plugins / 'atlanai'), '--plugin-dir', str(plugins / 'atlanai-analytics'),
            '--allowedTools', TOOLS, '--append-system-prompt', ' '.join(x for x in (host['note'], NO_BROWSER) if x),
            '--settings', json.dumps({'sandbox': {'enabled': False}})]
    for n, (turn, words) in enumerate(zip(spec['steps'], sent(spec, HERE.parents[2] / 'plugins')), 1):   # labels as this branch's flow words them
        start = time.time()
        if question_tool:
            if turn.get('session') == 'new' or live is None:
                if live:
                    settle(live, out / f'turn{n - 1}.json')
                live = Session(base + ['-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
                                       '--permission-prompt-tool', 'stdio'], project, env)
            if live.pending and 'select' in turn:   # the label as the card the agent asked shows it
                asked = [o for q in live.pending['request']['input'].get('questions', []) for o in q.get('options', [])]
                words = live_labels(ship, turn['select'], asked)
            ended = live.step(words)
            seconds = round(time.time() - start)
            meta = {'session_id': live.session_id, 'duration_ms': seconds * 1000, 'total_cost_usd': live.cost,
                    'usage': live.usage, 'ended_by': ended}
            (out / f'turn{n}.json').write_text(json.dumps(meta))
            (out / f'turn{n}.seconds').write_text(str(seconds))
            (out / f'turn{n}.err').write_text('')
            session = live.session_id
            if ended is None:
                (out / 'FAILED').write_text(f'step {n} got no question or end of turn')
                break
        else:
            if turn.get('session') == 'new':
                session = None
            args = base + ['-p', words, '--permission-mode', 'acceptEdits', '--output-format', 'json',
                           '--disallowedTools', host['disallow']]
            if session:
                args += ['--resume', session]
            with open(out / f'turn{n}.json', 'w') as stdout, open(out / f'turn{n}.err', 'w') as stderr:
                subprocess.run(args, cwd=project, env=env, stdout=stdout, stderr=stderr)
            (out / f'turn{n}.seconds').write_text(str(round(time.time() - start)))
            try:
                session = json.loads((out / f'turn{n}.json').read_text())['session_id']
            except (ValueError, KeyError):
                (out / 'FAILED').write_text(f'turn {n} returned no session')
                break
        if session and session not in sessions:
            sessions.append(session)
    if live:
        settle(live, out / f'turn{n}.json')
    (out / 'sessions.json').write_text(json.dumps(sessions))
    (out / 'DONE').write_text('done')
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('--plugins', type=Path, required=True)
    parser.add_argument('--out', type=Path)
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
    return subprocess.call(grade)


if __name__ == '__main__':
    sys.exit(main())
