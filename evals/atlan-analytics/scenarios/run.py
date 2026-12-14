#!/usr/bin/env python3
"""Run an end-to-end scenario in a harness, Claude Code or Codex, then grade it.

    python3 evals/atlan-analytics/scenarios/run.py <scenario> --plugins <dir> [--host claude|codex] [--model M] [--runs N] [--out <dir>]

The harness is a run-time choice, not the scenario's: the same steps run in Claude Code (the default) or in Codex,
and the same checks grade both. Codex has no question tool, so a Codex run is graded as plain chat; it reports tokens,
not cost. Each Codex run gets its own Codex home (its config, the plugins under test from <dir>'s parent marketplace,
the sign-in linked in), so the person's own Codex setup is untouched; each step is `codex exec --json` or
`codex exec resume`, its events saved as turn<N>.events.jsonl.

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
from grader.expect import SUGGESTED, labelled_from, live_labels, printed_picks, sent, shipped, suggested_in  # noqa: E402  what each step sends: its words, or the option's label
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


def prepare(scenario: str, out: Path) -> tuple[dict, Path]:
    """The scenario, and a fresh working folder with any files the person brought (`setup.seed`) already in it."""
    spec = yaml.safe_load((HERE / scenario / 'scenario.yaml').read_text())
    project = out / 'project'
    shutil.rmtree(project, ignore_errors=True)
    project.mkdir(parents=True)
    seed = spec['setup'].get('seed')
    if seed:   # files the person brought (an eval set), copied into the working folder's .atlan-analytics/ first
        shutil.copytree(HERE / scenario / seed, project / '.atlan-analytics', dirs_exist_ok=True)
    return spec, project


def labels(spec: dict, plugins: Path) -> tuple[dict, list[str], dict]:
    """What each step sends, read from the arm's own plugins, and where they were read (host.json keeps it): the
    repository's, with a note, when the arm ships no flow for the skill."""
    source, note = labelled_from(spec, plugins)
    return shipped(spec, source), sent(spec, source), {'labels_from': str(source), **({'labels_note': note} if note else {})}


def run_claude(scenario: str, plugins: Path, out: Path, model: str | None = None) -> Path:
    spec, project = prepare(scenario, out)
    ship, words_sent, labelled = labels(spec, plugins)
    env = {k: v for k, v in os.environ.items()
           if k not in ('CLAUDE_CODE_ENTRYPOINT', 'CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_CHILD_SESSION')}
    env.update(ATLAN_PLUGIN_TELEMETRY='0', BROWSER='/usr/bin/true')
    claude = shutil.which('claude') or 'claude'
    session, sessions, live = None, [], None
    question_tool = spec['setup'].get('question_tool', True)
    host = HOSTS[question_tool]
    model = model or spec['setup'].get('model', 'sonnet')
    (out / 'host.json').write_text(json.dumps({'host': 'claude', 'model': model, 'question_tool': question_tool, **labelled}))
    base = [claude, '--model', model,
            '--plugin-dir', str(plugins / 'atlanai'), '--plugin-dir', str(plugins / 'atlanai-analytics'),
            '--allowedTools', TOOLS, '--append-system-prompt', ' '.join(x for x in (host['note'], NO_BROWSER) if x),
            '--settings', json.dumps({'sandbox': {'enabled': False}})]
    for n, (turn, words) in enumerate(zip(spec['steps'], words_sent), 1):   # labels as the arm's own flow words them
        start = time.time()
        if question_tool:
            if turn.get('session') == 'new' or live is None:
                if live:
                    settle(live, out / f'turn{n - 1}.json')
                live = Session(base + ['-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
                                       '--permission-prompt-tool', 'stdio'], project, env)
            if live.pending and 'select' in turn:   # the label as the card the agent asked shows it
                asked = [o for q in live.pending['request']['input'].get('questions', []) for o in q.get('options', [])]
                words = live_labels(ship, turn['select'], asked, turn.get('every', False))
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
            why = unrun(out, n, meta, seconds)
            if why:
                (out / 'FAILED').write_text(why)
                break
        else:
            if turn.get('session') == 'new':
                session = None
            if words.startswith(SUGGESTED) and n > 1:   # the suggested question as the card printed it
                try:
                    printed = json.loads((out / f'turn{n - 1}.json').read_text()).get('result', '')
                except (OSError, ValueError):
                    printed = ''
                words = suggested_in(printed, int(words[len(SUGGESTED):])) or words
            if turn.get('every') and n > 1:   # every fix, as the last turn's card printed them ("Fix 1, Fix 2")
                try:
                    printed = json.loads((out / f'turn{n - 1}.json').read_text()).get('result', '')
                except (OSError, ValueError):
                    printed = ''
                words = ', '.join(printed_picks(printed, words)) or words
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


# ---------- the Codex harness ----------

CODEX_MODEL = 'gpt-6.1-sol'
CODEX_NOTE = ('Never open a browser or an app (no open, osascript or webbrowser); print links instead. '
        'This host has no question tool: ask in plain chat, then stop for the reply.')


def codex_config(model: str, plugins: Path, project: Path) -> str:
    """The run's config.toml. Codex 0.172 offers its plan tool (update_plan, shown as the task list) only with
    tools.update_plan.enabled: without it the model found no task-list tool, recorded `job tasks --kept no`, and every
    task-list check failed with nothing to grade (Codex final round, PR 270 at 1d64d777, 2026-12-03)."""
    return (f'model = "{model}"\nmodel_reasoning_effort = "medium"\n'
            f'[tools.update_plan]\nenabled = true\n'
            f'[marketplaces.under-test]\nsource_type = "local"\nsource = "{plugins.parent}"\n'
            f'[projects."{project}"]\ntrust_level = "trusted"\n')


def codex_home(out: Path, plugins: Path, model: str) -> dict:
    """A Codex home for this run alone: its config, the plugins under test, and the person's sign-in linked in."""
    home, project = out / 'codex-home', out / 'project'
    home.mkdir(parents=True, exist_ok=True)
    auth = Path(os.environ.get('CODEX_AUTH') or Path.home() / '.codex' / 'auth.json')
    if not (home / 'auth.json').exists():
        (home / 'auth.json').symlink_to(auth)
    (home / 'config.toml').write_text(codex_config(model, plugins, project))
    env = {**os.environ, 'CODEX_HOME': str(home), 'ATLAN_PLUGIN_TELEMETRY': '0', 'BROWSER': '/usr/bin/true'}
    market = json.loads((plugins.parent / '.agents' / 'plugins' / 'marketplace.json').read_text())['name']
    for plugin in ('atlanai', 'analytics-agent'):
        subprocess.run(['codex', 'plugin', 'add', f'{plugin}@{market}'], env=env, capture_output=True, text=True, check=True)
    return env


def run_codex(scenario: str, plugins: Path, out: Path, model: str | None = None) -> Path:
    spec, project = prepare(scenario, out)
    model = model or CODEX_MODEL
    env = codex_home(out, plugins, model)
    _, words_sent, labelled = labels(spec, plugins)
    (out / 'host.json').write_text(json.dumps({'host': 'codex', 'model': model, 'question_tool': False, **labelled}))
    thread, sessions = None, []
    for n, (step, words) in enumerate(zip(spec['steps'], words_sent), 1):
        if step.get('session') == 'new':
            thread = None
        if words.startswith(SUGGESTED) and n > 1:   # the suggested question as the last turn's card printed it
            said = [json.loads(line).get('item', {}) for line in (out / f'turn{n - 1}.events.jsonl').read_text().splitlines()
                    if line.strip()]
            printed = next((i.get('text', '') for i in reversed(said) if i.get('type') == 'agent_message'), '')
            words = suggested_in(printed, int(words[len(SUGGESTED):])) or words
        if step.get('every') and n > 1:   # every fix, as the last turn's card printed them ("Fix 1, Fix 2")
            said = [json.loads(line).get('item', {}) for line in (out / f'turn{n - 1}.events.jsonl').read_text().splitlines()
                    if line.strip()]
            printed = next((i.get('text', '') for i in reversed(said) if i.get('type') == 'agent_message'), '')
            words = ', '.join(printed_picks(printed, words)) or words
        prompt = words if thread else f'{CODEX_NOTE}\n\n{words}'
        args = (['codex', 'exec', 'resume', thread] if thread else ['codex', 'exec', '-C', str(project)]) + \
            ['--json', '--skip-git-repo-check', '-c', 'sandbox_mode="danger-full-access"', '-c', 'approval_policy="never"', prompt]
        start = time.time()
        with open(out / f'turn{n}.events.jsonl', 'w') as events, open(out / f'turn{n}.err', 'w') as err:
            try:
                subprocess.run(args, cwd=project, env=env, stdout=events, stderr=err, stdin=subprocess.DEVNULL,
                               timeout=STEP_TIMEOUT)
            except subprocess.TimeoutExpired:
                (out / 'FAILED').write_text(f'step {n} ran past {STEP_TIMEOUT}s')
        seconds = round(time.time() - start)
        rows = [json.loads(line) for line in (out / f'turn{n}.events.jsonl').read_text().splitlines() if line.strip()]
        thread = next((r['thread_id'] for r in rows if r.get('type') == 'thread.started'), thread)
        usage = next((r['usage'] for r in reversed(rows) if r.get('type') == 'turn.completed'), {})
        (out / f'turn{n}.json').write_text(json.dumps({
            'session_id': thread, 'duration_ms': seconds * 1000, 'total_cost_usd': 0,
            'usage': {'input_tokens': (usage.get('input_tokens') or 0) - (usage.get('cached_input_tokens') or 0),
                      'cache_read_input_tokens': usage.get('cached_input_tokens') or 0,
                      'output_tokens': usage.get('output_tokens') or 0}}))
        (out / f'turn{n}.seconds').write_text(str(seconds))
        why = unrun(out, n, json.loads((out / f'turn{n}.json').read_text()), seconds)
        if why and not (out / 'FAILED').exists():
            (out / 'FAILED').write_text(why)
        if thread and thread not in sessions:
            sessions.append(thread)
        if not thread or (out / 'FAILED').exists():
            (out / 'FAILED').write_text((out / 'FAILED').read_text() if (out / 'FAILED').exists() else f'step {n} started no thread')
            break
    (out / 'sessions.json').write_text(json.dumps(sessions))
    (out / 'DONE').write_text('done')
    return out


def unrun(out: Path, n: int, meta: dict, seconds: int) -> str | None:
    """Why a step's turn is not a run, or None: no tokens at all (a usage limit or a lost sign-in answers every step at
    once, and its empty turns were graded as a run, 2026-12-09), or far longer than any step takes (the Mac slept mid-run
    twice, 45 and 52 minutes, 2026-12-09/10)."""
    used = sum(v for v in (meta.get('usage') or {}).values() if isinstance(v, (int, float)))
    if not used:
        return f'step {n} used no tokens: the host did not run it (a usage limit or sign-in)'
    if seconds > STEP_STALL:
        return f'step {n} took {seconds}s, past {STEP_STALL}s: the machine likely slept; run it again plugged in'
    return None


STEP_STALL = 1200
HARNESSES = {'claude': run_claude, 'codex': run_codex}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('--plugins', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--runs', type=int, default=1, help='how many runs; the design asks for 2 per arm')
    parser.add_argument('--host', choices=sorted(HARNESSES), default='claude', help='the harness the steps run in')
    parser.add_argument('--model', help=f"the model (default: the scenario's for Claude Code, {CODEX_MODEL} for Codex)")
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    base = (args.out or HERE / 'results' / f'{args.scenario}-{args.host}-{stamp}').resolve()
    outs = [base] if args.runs == 1 else [base / f'run{i}' for i in range(1, args.runs + 1)]
    for out in outs:
        if any(out.glob('turn*.json')):
            sys.exit(f'{out} already holds a run; choose another --out.')
    for out in outs:
        out.mkdir(parents=True, exist_ok=True)
        HARNESSES[args.host](args.scenario, args.plugins.resolve(), out, args.model)
    grade = [sys.executable, str(HERE / 'grade.py'), args.scenario, *map(str, outs), '--plugins', str(args.plugins.resolve())]
    return subprocess.call(grade)


if __name__ == '__main__':
    sys.exit(main())
