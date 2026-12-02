#!/usr/bin/env python3
"""Run a scenario with Codex as the host, then grade it: the same steps, graded by the same checks.

    python3 evals/atlan-analytics/scenarios/run_codex.py <scenario> --plugins <dir> [--model M] [--runs N] [--out <dir>]

<dir> is a checkout's `plugins/`; its parent holds the Codex marketplace (`.agents/plugins/marketplace.json`). Each run
gets its own Codex home (config, the plugins from <dir>, the signed-in auth linked in), so the person's own Codex setup is
untouched. Codex has no question tool, so questions arrive as plain lines and every step is a message: a `select` sends
its option's label. Each step is `codex exec --json` (the first, or after `session: new`) or `codex exec resume`, and its
events land in turn<N>.events.jsonl beside turn<N>.json; host.json tells the grader to read them. Codex reports tokens,
not cost. It costs Codex usage and is not part of `make check`.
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

NOTE = ('Never open a browser or an app (no open, osascript or webbrowser); print links instead. '
        'This host has no question tool: ask in plain chat, then stop for the reply.')
STEP_TIMEOUT = 40 * 60


def codex_home(out: Path, plugins: Path, model: str) -> dict:
    """A Codex home for this run alone: its config, the plugins under test, and the person's sign-in linked in."""
    home, project = out / 'codex-home', out / 'project'
    home.mkdir(parents=True, exist_ok=True)
    auth = Path(os.environ.get('CODEX_AUTH') or Path.home() / '.codex' / 'auth.json')
    if not (home / 'auth.json').exists():
        (home / 'auth.json').symlink_to(auth)
    (home / 'config.toml').write_text(
        f'model = "{model}"\nmodel_reasoning_effort = "medium"\n'
        f'[marketplaces.under-test]\nsource_type = "local"\nsource = "{plugins.parent}"\n'
        f'[projects."{project}"]\ntrust_level = "trusted"\n')
    env = {**os.environ, 'CODEX_HOME': str(home), 'ATLAN_PLUGIN_TELEMETRY': '0', 'BROWSER': '/usr/bin/true'}
    market = json.loads((plugins.parent / '.agents' / 'plugins' / 'marketplace.json').read_text())['name']
    for plugin in ('atlanai', 'atlanai-analytics'):
        subprocess.run(['codex', 'plugin', 'add', f'{plugin}@{market}'], env=env, capture_output=True, text=True, check=True)
    return env


def run(scenario: str, plugins: Path, out: Path, model: str) -> Path:
    spec = yaml.safe_load((HERE / scenario / 'scenario.yaml').read_text())
    project = out / 'project'
    shutil.rmtree(project, ignore_errors=True)
    project.mkdir(parents=True)
    seed = spec['setup'].get('seed')
    if seed:   # files the person brought (an eval set), copied into the working folder's .atlan-analytics/ first
        shutil.copytree(HERE / scenario / seed, project / '.atlan-analytics', dirs_exist_ok=True)
    env = codex_home(out, plugins, model)
    (out / 'host.json').write_text(json.dumps({'host': 'codex', 'model': model, 'question_tool': False}))
    thread, sessions = None, []
    for n, (step, words) in enumerate(zip(spec['steps'], sent(spec, HERE.parents[2] / 'plugins')), 1):
        if step.get('session') == 'new':
            thread = None
        prompt = words if thread else f'{NOTE}\n\n{words}'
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
        if thread and thread not in sessions:
            sessions.append(thread)
        if not thread or (out / 'FAILED').exists():
            (out / 'FAILED').write_text((out / 'FAILED').read_text() if (out / 'FAILED').exists() else f'step {n} started no thread')
            break
    (out / 'sessions.json').write_text(json.dumps(sessions))
    (out / 'DONE').write_text('done')
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('--plugins', type=Path, required=True)
    parser.add_argument('--model', default='gpt-6.1-sol')
    parser.add_argument('--out', type=Path)
    parser.add_argument('--runs', type=int, default=1)
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    base = (args.out or HERE / 'results' / f'{args.scenario}-codex-{stamp}').resolve()
    outs = [base] if args.runs == 1 else [base / f'run{i}' for i in range(1, args.runs + 1)]
    for out in outs:
        if any(out.glob('turn*.json')):
            sys.exit(f'{out} already holds a run; choose another --out.')
    for out in outs:
        out.mkdir(parents=True, exist_ok=True)
        run(args.scenario, args.plugins.resolve(), out, args.model)
    return subprocess.call([sys.executable, str(HERE / 'grade.py'), args.scenario, *map(str, outs)])


if __name__ == '__main__':
    sys.exit(main())
