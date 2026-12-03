#!/usr/bin/env python3
"""Run an end-to-end scenario in a harness, Claude Code or Codex, then grade it.

    python3 evals/atlan-analytics/scenarios/run.py <scenario> --plugins <dir> [--host claude|codex] [--model M] [--runs N] [--out <dir>]

The harness is a run-time choice, not the scenario's: the same steps run in Claude Code (the default) or in Codex,
and the same checks grade both. Codex has no question tool, so a Codex run is graded as plain chat; it reports tokens,
not cost. Each Codex run gets its own Codex home (its config, the plugins under test from <dir>'s parent marketplace,
the sign-in linked in), so the person's own Codex setup is untouched; each step is `codex exec --json` or
`codex exec resume`, its events saved as turn<N>.events.jsonl.

<dir> holds the `atlanai` and `atlanai-analytics` plugin folders (this repository's plugins/, or a
checkout of another commit's). Each run gets its own staged copy of them (`stage/`, with the marketplace beside it),
whose `atlanai` connection is the gateway emulator, a signed-out emulator or none (`setup.atlan`), never the live
Atlan server: a stage that names one is refused. Before step 1 the working folder gets what the person brought:
`setup.seed` (files into .atlan-analytics/), `setup.own_data` (a sample's BI file, data, past queries and a metric
catalogue derived from the BI file, laid out as the person's own) and `setup.project` (a built project, the
`project/` of a finished run given with --project-from); seeded.json records what it started with. With `question_tool: true` (Claude Code and Desktop) one Claude Code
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
import csv
import html
import json
import os
import re
import shutil
import sqlite3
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
from grader.expect import (INTERRUPTED, answers, labelled_from, live_labels, message, sent,  # noqa: E402
                           shipped, stop_id)  # what each step sends: its words, or the option's label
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
REPO_PLUGINS = HERE.parents[2] / 'plugins'
EMULATOR = HERE.parents[1] / 'atlan' / 'emulator' / 'atlan_emulator.py'
SAMPLES = REPO_PLUGINS / 'atlanai-analytics' / 'skills' / 'analytics-demo' / 'assets'
PLUGINS = ('atlanai', 'atlanai-analytics')
ATLAN = ('emulator', 'signed_out', 'none')   # setup.atlan: the connection a run's `atlanai` plugin gets
LIVE = re.compile(r'https?://|api\.atlan\.com')


# ---------- the stage: the plugins under test, offline ----------

def stage(plugins: Path, out: Path, atlan: str = 'none') -> Path:
    """A copy of the arm's plugins for this run alone, with the marketplace beside them (Codex installs from it), and
    the `atlanai` plugin's `atlan` server rewritten: the gateway emulator (`emulator`), the emulator signed out
    (`signed_out`), or no server (`none`). The tool names stay the live plugin's. Refused if anything in it still
    names a live MCP server."""
    if atlan not in ATLAN:
        raise ValueError(f'setup.atlan {atlan!r}: one of {", ".join(ATLAN)}')
    root = out / 'stage'
    shutil.rmtree(root, ignore_errors=True)
    for name in PLUGINS:
        shutil.copytree(plugins / name, root / 'plugins' / name, ignore=shutil.ignore_patterns('__pycache__', 'evals'))
    market = plugins.parent / '.agents' / 'plugins' / 'marketplace.json'
    (root / '.agents' / 'plugins').mkdir(parents=True)
    shutil.copy2(market, root / '.agents' / 'plugins' / 'marketplace.json')
    servers = {}
    if atlan != 'none':
        env = {'ATLAN_EMULATOR_LOG': str(out / 'emulator.jsonl'), 'ATLAN_EMULATOR_ANALYTICS': '1'}
        if atlan == 'signed_out':
            env['ATLAN_EMULATOR_SIGNED_OUT'] = '1'
        servers['atlan'] = {'type': 'stdio', 'command': sys.executable, 'args': [str(EMULATOR)], 'env': env}
    (root / 'plugins' / 'atlanai' / '.mcp.json').write_text(json.dumps({'mcpServers': servers}, indent=2) + '\n')
    offline(root)
    return root


def offline(root: Path) -> None:
    """Refuse a stage whose MCP configuration names a live server (an http URL, api.atlan.com)."""
    for path in sorted(root.rglob('*.json')):
        if path.name not in ('.mcp.json', 'plugin.json'):
            continue
        try:
            data = json.loads(path.read_text(errors='ignore'))
        except ValueError:
            continue
        servers = data.get('mcpServers') if isinstance(data, dict) else None
        if path.name == '.mcp.json' and servers is None:
            servers = data
        if isinstance(servers, (dict, list)) and LIVE.search(json.dumps(servers)):
            raise SystemExit(f'refused: {path.relative_to(root)} names a live MCP server; a scenario runs on the '
                             'emulator or offline (setup.atlan)')


def installed(home: Path) -> list[str]:
    """Where Codex installed the plugins under test (its plugin cache)."""
    return sorted(str(p) for name in PLUGINS for p in (home / 'plugins' / 'cache').glob(f'*/{name}/*') if p.is_dir())


# ---------- what the person brought ----------

PART = re.compile(r'(?P<name>.+)\.part(?P<n>[1-9][0-9]*)')


def whole(folder: Path) -> dict:
    """A sample folder's files as a person has them: {name: bytes}, a file shipped in parts joined in order."""
    parts, out = {}, {}
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        if path.is_dir():
            raise ValueError(f'{path.name}: a file shipped as a folder of entries is not supported as own data yet')
        m = PART.fullmatch(path.name)
        if m:
            parts.setdefault(m['name'], {})[int(m['n'])] = path
        else:
            out[path.name] = path.read_bytes()
    for name, found in parts.items():
        out[name] = b''.join(found[n].read_bytes() for n in sorted(found))
    return out


def column_type(values):
    for name, cast in (('INTEGER', int), ('REAL', float)):
        try:
            [cast(v) for v in values if v != '']
            return name
        except ValueError:
            pass
    return 'TEXT'


def sqlite_from(csvs: dict, database: Path) -> None:
    """The person's data as one SQLite file: a table per CSV, named after it, each column typed from its values."""
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as con:
        for name, data in sorted(csvs.items()):
            header, *rows = list(csv.reader(data.decode('utf-8').splitlines()))
            table = Path(name).stem
            types = [column_type([r[i] for r in rows]) for i in range(len(header))]
            con.execute(f'CREATE TABLE "{table}" (' + ', '.join(f'"{h}" {t}' for h, t in zip(header, types)) + ')')
            con.executemany(f'INSERT INTO "{table}" VALUES (' + ', '.join('?' * len(header)) + ')',
                            [[None if v == '' else v for v in r] for r in rows])


# A measure a BI file defines as sums of its fields, the one shape that reads the same as SQL.
SUMS = re.compile(r'[\s()+\-*/.\d]*(?:SUM\(\[\w+\]\)[\s()+\-*/.\d]*)+')


def catalogue_from(bi: str, model: str) -> dict:
    """A metric catalogue export (`*.metric-catalogue.json`) derived only from the BI file's own measure definitions:
    each calculated measure that is a sum of fields, as SQL over its data source's own query. Nothing else of the
    sample goes in: no facts, no answers, no eval set."""
    rows, seen = [], set()
    for source in re.finditer(r'<datasource caption="([^"]+)"[^>]*>(.*?)</datasource>', bi, re.S):
        query = re.search(r"<relation [^>]*type='text'>(.*?)</relation>", source.group(2), re.S)
        if not query:
            continue
        for m in re.finditer(r'<column caption="([^"]+)"[^>]*>\s*<calculation class=\'tableau\' formula="([^"]+)"', source.group(2)):
            caption, formula = m.group(1), html.unescape(m.group(2))
            if caption in seen or not SUMS.fullmatch(formula):
                continue
            seen.add(caption)
            alias = re.sub(r'[^a-z0-9]+', '_', caption.lower()).strip('_')
            expression = re.sub(r'SUM\(\[(\w+)\]\)', r'SUM(src.\1)', formula)
            rows.append({'metric_name': caption, 'description': f'{caption}, as the {source.group(1)} dashboard defines it',
                         'sql': f'SELECT {expression} AS {alias}\nFROM (\n{html.unescape(query.group(1)).strip()}\n) AS src'})
    return {'model_name': model, 'rows': rows}


OWN = ('bi', 'data', 'history', 'catalogue')


def own_data(own: dict, project: Path) -> None:
    """A sample's files laid out as a person's own folder (`setup.own_data: {from: <sample>, files: [...]}`): its BI
    file in dashboards/, its CSVs as one SQLite database in data/, its past queries in history/, and a metric
    catalogue export derived from the BI file beside them. No demo, no facts: the skill sees a folder of data."""
    files = own.get('files') or []
    if set(files) - set(OWN) or not files:
        raise ValueError(f'setup.own_data.files: some of {", ".join(OWN)}')
    sample = SAMPLES / own['from']
    facts = json.loads((sample / 'demo.json').read_text())
    bi_path = sample / facts['bi']
    bi = whole(bi_path.parent)[bi_path.name] if 'bi' in files or 'catalogue' in files else b''
    if 'bi' in files:
        (project / 'dashboards').mkdir(exist_ok=True)
        (project / 'dashboards' / bi_path.name).write_bytes(bi)
    if 'data' in files:
        csvs = {name: data for name, data in whole(sample / 'data').items() if name.endswith('.csv')}
        sqlite_from(csvs, project / 'data' / Path(facts['database']).name)
    if 'history' in files:
        (project / 'history').mkdir(exist_ok=True)
        for name, data in whole(sample / 'history').items():
            (project / 'history' / name).write_bytes(data)
    if 'catalogue' in files:
        found = catalogue_from(bi.decode('utf-8'), facts['schema'])
        (project / f"{facts['schema']}.metric-catalogue.json").write_text(json.dumps(found, indent=1) + '\n')


def seeded(project: Path) -> dict:
    """What the working folder held before step 1: every file, and the run folders a built project brought."""
    files = sorted(p.relative_to(project).as_posix() for p in project.rglob('*') if p.is_file())
    folders = sorted(p.parent.name for p in (project / '.atlan-analytics').glob('run_*/run.json'))
    return {'files': files, 'run_folders': folders}


# ---------- ending a session mid-step ----------

def ingested(project: Path, gate: str) -> bool:
    """Whether an engine run in the working folder has ingested the gate's answer (its manifest says so)."""
    for path in (project / '.atlan-analytics').rglob('manifest.json') if (project / '.atlan-analytics').is_dir() else []:
        try:
            stages = json.loads(path.read_text()).get('stages') or []
        except (OSError, ValueError, AttributeError):
            continue
        if any(isinstance(st, dict) and st.get('stage') == f'{gate}_ingest' and st.get('verdict') == 'ok' for st in stages):
            return True
    return False


def interrupter(spec: dict, project: Path):
    """`setup.interrupt: {after_gate_ingested: <gate>}`: a check the runner makes while a step runs, true once (the
    first time an engine run has ingested that gate's answer), when it ends the session mid-step. None without one."""
    gate = (spec['setup'].get('interrupt') or {}).get('after_gate_ingested')
    if not gate:
        return None
    state = {'fired': False}

    def watch():
        if state['fired'] or not ingested(project, gate):
            return False
        state['fired'] = True
        return True
    return watch


def run_until(args, watch, timeout, **kw) -> str:
    """Run a host process to its end: 'ended', 'interrupted' (killed mid-step when `watch` turns true) or 'timeout'."""
    proc = subprocess.Popen(args, **kw)
    end = time.time() + timeout
    while proc.poll() is None:
        if watch and watch():
            proc.kill()
            proc.wait()
            return 'interrupted'
        if time.time() > end:
            proc.kill()
            proc.wait()
            return 'timeout'
        time.sleep(1)
    return 'ended'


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
        self.text = ''   # what the agent wrote in the last step, for a select read off a card written as text
        self.send({'type': 'control_request', 'request_id': 'init', 'request': {'subtype': 'initialize', 'hooks': None}})

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + '\n')
        self.proc.stdin.flush()

    def answer(self, request, updated):
        self.send({'type': 'control_response', 'response': {'subtype': 'success', 'request_id': request['request_id'],
                                                            'response': {'behavior': 'allow', 'updatedInput': updated}}})

    def step(self, words, watch=None):
        """Send the step: the answer to the waiting question (`words` a dict answers a card of several questions by
        their text), or a new message. Returns when the agent asks its next question or ends its turn, 'interrupted'
        when `watch` turned true and the session was ended mid-step; None when the process ended or timed out."""
        if self.pending:
            inp = self.pending['request']['input']
            given = words if isinstance(words, dict) else {q['question']: words for q in inp.get('questions', [])}
            self.answer(self.pending, {**inp, 'answers': given})
            self.pending = None
        else:
            self.send({'type': 'user', 'message': {'role': 'user', 'content': words if isinstance(words, str)
                                                   else ', '.join(words.values())}})
        self.usage, self.text = {}, ''
        end = time.time() + STEP_TIMEOUT
        while True:
            if watch and watch():
                self.proc.kill()
                return INTERRUPTED
            try:
                line = self.lines.get(timeout=1 if watch else max(1, end - time.time()))
            except queue.Empty:
                if time.time() < end:
                    continue
                return None
            if line is None:
                return None
            try:
                o = json.loads(line)
            except ValueError:
                continue
            self.session_id = o.get('session_id') or self.session_id
            message = o.get('message') or {}
            if o.get('type') == 'assistant':
                self.text += ''.join(b.get('text', '') + '\n' for b in message.get('content') or [] if isinstance(b, dict))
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


def prepare(scenario: str, out: Path, project_from: Path | None = None) -> tuple[dict, Path]:
    """The scenario, and a fresh working folder with what the person brought already in it: `setup.seed`,
    `setup.own_data` and `setup.project` (the working folder of a finished run of the scenario it names)."""
    spec = yaml.safe_load((HERE / scenario / 'scenario.yaml').read_text())
    steps = spec['steps']
    for n, step in enumerate(steps[:-1], 1):
        if stop_id(step['expect']) == INTERRUPTED and steps[n].get('session') != 'new':
            raise SystemExit(f'{scenario}: step {n + 1} follows a session ended mid-step, so it starts a new one (session: new)')
    project = out / 'project'
    shutil.rmtree(project, ignore_errors=True)
    project.mkdir(parents=True)
    setup = spec['setup']
    if setup.get('project'):
        found = json.loads((project_from / 'host.json').read_text()).get('scenario') if project_from and \
            (project_from / 'host.json').is_file() else None
        if not project_from or not (project_from / 'project').is_dir():
            raise SystemExit(f"{scenario} starts from a project {setup['project']} built: pass --project-from <a finished "
                             f"run of {setup['project']}>")
        if found and found != setup['project']:
            raise SystemExit(f"--project-from is a run of {found}, not {setup['project']}")
        shutil.copytree(project_from / 'project', project, dirs_exist_ok=True)
    if setup.get('own_data'):
        own_data(setup['own_data'], project)
    seed = setup.get('seed')
    if seed:   # files the person brought (an eval set), copied into the working folder's .atlan-analytics/ first
        shutil.copytree(HERE / scenario / seed, project / '.atlan-analytics', dirs_exist_ok=True)
    (out / 'seeded.json').write_text(json.dumps(seeded(project)))
    return spec, project


def labels(spec: dict, plugins: Path) -> tuple[dict, list[str], dict]:
    """What each step sends, read from the arm's own plugins, and where they were read (host.json keeps it): the
    repository's, with a note, when the arm ships no flow for the skill."""
    source, note = labelled_from(spec, plugins)
    return shipped(spec, source), sent(spec, source), {'labels_from': str(source), **({'labels_note': note} if note else {})}


def host_record(out: Path, scenario: str, spec: dict, roots: list[str], **fields) -> None:
    (out / 'host.json').write_text(json.dumps({**fields, 'scenario': scenario, 'atlan': spec['setup'].get('atlan', 'none'),
                                               'plugin_roots': roots}))


def sent_as(words) -> str | None:
    """What a step's words are recorded as (turn<N>.json `sent`): the words, or a card of several questions' first answer."""
    return next(iter(words.values()), None) if isinstance(words, dict) else words


def run_claude(scenario: str, plugins: Path, out: Path, model: str | None = None, project_from: Path | None = None) -> Path:
    spec, project = prepare(scenario, out, project_from)
    ship, words_sent, labelled = labels(spec, plugins)
    staged = stage(plugins, out, spec['setup'].get('atlan', 'none')) / 'plugins'
    watch = interrupter(spec, project)
    env = {k: v for k, v in os.environ.items()
           if k not in ('CLAUDE_CODE_ENTRYPOINT', 'CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_CHILD_SESSION')}
    env.update(ATLAN_PLUGIN_TELEMETRY='0', BROWSER='/usr/bin/true')
    claude = shutil.which('claude') or 'claude'
    session, sessions, live, text = None, [], None, ''
    question_tool = spec['setup'].get('question_tool', True)
    host = HOSTS[question_tool]
    model = model or spec['setup'].get('model', 'sonnet')
    host_record(out, scenario, spec, [str(staged / name) for name in PLUGINS], host='claude', model=model,
                question_tool=question_tool, **labelled)
    base = [claude, '--model', model,
            '--plugin-dir', str(staged / 'atlanai'), '--plugin-dir', str(staged / 'atlanai-analytics'),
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
            if 'select' in turn:   # the label as the card the agent asked shows it
                questions = live.pending['request']['input'].get('questions', []) if live.pending else []
                if isinstance(turn['select'], dict) and not live.pending:
                    words = message(turn['select'], text)
                elif isinstance(turn['select'], dict):
                    words = answers(turn['select'], questions) or \
                        live_labels(ship, turn['select'], (questions[:1] or [{}])[0].get('options', []))
                elif live.pending:
                    words = live_labels(ship, turn['select'], [o for q in questions for o in q.get('options', [])])
            ended = live.step(words, watch)
            text = live.text
            seconds = round(time.time() - start)
            meta = {'session_id': live.session_id, 'duration_ms': seconds * 1000, 'total_cost_usd': live.cost,
                    'usage': live.usage, 'ended_by': ended, 'started': start, 'sent': sent_as(words)}
            (out / f'turn{n}.json').write_text(json.dumps(meta))
            (out / f'turn{n}.seconds').write_text(str(seconds))
            (out / f'turn{n}.err').write_text('')
            session = live.session_id
            if ended == INTERRUPTED:   # the session ended mid-step; the next step starts a new one
                live.close()
                live = None
            elif ended is None:
                (out / 'FAILED').write_text(f'step {n} got no question or end of turn')
                break
        else:
            if turn.get('session') == 'new':
                session = None
            if isinstance(turn.get('select'), dict):
                words = message(turn['select'], text)
            args = base + ['-p', words, '--permission-mode', 'acceptEdits', '--output-format', 'json',
                           '--disallowedTools', host['disallow']]
            if session:
                args += ['--resume', session]
            with open(out / f'turn{n}.json', 'w') as stdout, open(out / f'turn{n}.err', 'w') as stderr:
                ended = run_until(args, watch, STEP_TIMEOUT, cwd=project, env=env, stdout=stdout, stderr=stderr)
            (out / f'turn{n}.seconds').write_text(str(round(time.time() - start)))
            try:
                meta = json.loads((out / f'turn{n}.json').read_text() or '{}')
                session = meta.get('session_id') or (None if ended == INTERRUPTED else meta['session_id'])
                text = str(meta.get('result') or '')
            except (ValueError, KeyError):
                (out / 'FAILED').write_text(f'turn {n} returned no session')
                break
            (out / f'turn{n}.json').write_text(json.dumps({**meta, 'ended_by': ended, 'started': start, 'sent': words}))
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


def codex_home(out: Path, plugins: Path, model: str, atlan: str = 'none') -> dict:
    """A Codex home for this run alone: its config, the plugins under test installed from their stage (with the
    `atlan` server the scenario asks for, never the live one), and the person's sign-in linked in."""
    home, project = out / 'codex-home', out / 'project'
    home.mkdir(parents=True, exist_ok=True)
    root = stage(plugins, out, atlan)
    auth = Path(os.environ.get('CODEX_AUTH') or Path.home() / '.codex' / 'auth.json')
    if not (home / 'auth.json').exists():
        (home / 'auth.json').symlink_to(auth)
    (home / 'config.toml').write_text(
        f'model = "{model}"\nmodel_reasoning_effort = "medium"\n'
        f'[marketplaces.under-test]\nsource_type = "local"\nsource = "{root}"\n'
        f'[projects."{project}"]\ntrust_level = "trusted"\n')
    env = {**os.environ, 'CODEX_HOME': str(home), 'ATLAN_PLUGIN_TELEMETRY': '0', 'BROWSER': '/usr/bin/true'}
    market = json.loads((root / '.agents' / 'plugins' / 'marketplace.json').read_text())['name']
    for plugin in PLUGINS:
        subprocess.run(['codex', 'plugin', 'add', f'{plugin}@{market}'], env=env, capture_output=True, text=True, check=True)
    return env


def agent_text(events: Path) -> str:
    """What the agent wrote in a Codex step, from its events."""
    out = []
    for line in events.read_text().splitlines() if events.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        item = row.get('item') or {}
        if row.get('type') == 'item.completed' and item.get('type') == 'agent_message':
            out.append(item.get('text', ''))
    return '\n'.join(out)


def run_codex(scenario: str, plugins: Path, out: Path, model: str | None = None, project_from: Path | None = None) -> Path:
    spec, project = prepare(scenario, out, project_from)
    model = model or CODEX_MODEL
    env = codex_home(out, plugins, model, spec['setup'].get('atlan', 'none'))
    watch = interrupter(spec, project)
    _, words_sent, labelled = labels(spec, plugins)
    roots = [str(out / 'stage' / 'plugins' / name) for name in PLUGINS] + installed(out / 'codex-home')
    host_record(out, scenario, spec, roots, host='codex', model=model, question_tool=False, **labelled)
    thread, sessions = None, []
    for n, (step, words) in enumerate(zip(spec['steps'], words_sent), 1):
        if step.get('session') == 'new':
            thread = None
        if isinstance(step.get('select'), dict):   # a pick read off the card the agent wrote last
            words = message(step['select'], agent_text(out / f'turn{n - 1}.events.jsonl'))
        prompt = words if thread else f'{CODEX_NOTE}\n\n{words}'
        args = (['codex', 'exec', 'resume', thread] if thread else ['codex', 'exec', '-C', str(project)]) + \
            ['--json', '--skip-git-repo-check', '-c', 'sandbox_mode="danger-full-access"', '-c', 'approval_policy="never"', prompt]
        start = time.time()
        with open(out / f'turn{n}.events.jsonl', 'w') as events, open(out / f'turn{n}.err', 'w') as err:
            ended = run_until(args, watch, STEP_TIMEOUT, cwd=project, env=env, stdout=events, stderr=err,
                              stdin=subprocess.DEVNULL)
        if ended == 'timeout':
            (out / 'FAILED').write_text(f'step {n} ran past {STEP_TIMEOUT}s')
        seconds = round(time.time() - start)
        rows = []
        for line in (out / f'turn{n}.events.jsonl').read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        thread = next((r['thread_id'] for r in rows if r.get('type') == 'thread.started'), thread)
        usage = next((r['usage'] for r in reversed(rows) if r.get('type') == 'turn.completed'), {})
        (out / f'turn{n}.json').write_text(json.dumps({
            'session_id': thread, 'duration_ms': seconds * 1000, 'total_cost_usd': 0, 'ended_by': ended,
            'started': start, 'sent': words,
            'usage': {'input_tokens': (usage.get('input_tokens') or 0) - (usage.get('cached_input_tokens') or 0),
                      'cache_read_input_tokens': usage.get('cached_input_tokens') or 0,
                      'output_tokens': usage.get('output_tokens') or 0}}))
        (out / f'turn{n}.seconds').write_text(str(seconds))
        if thread and thread not in sessions:
            sessions.append(thread)
        if ended == INTERRUPTED:
            thread = None
            continue
        if not thread or (out / 'FAILED').exists():
            (out / 'FAILED').write_text((out / 'FAILED').read_text() if (out / 'FAILED').exists() else f'step {n} started no thread')
            break
    (out / 'sessions.json').write_text(json.dumps(sessions))
    (out / 'DONE').write_text('done')
    return out


HARNESSES = {'claude': run_claude, 'codex': run_codex}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('scenario')
    parser.add_argument('--plugins', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--runs', type=int, default=1, help='how many runs; the design asks for 2 per arm')
    parser.add_argument('--host', choices=sorted(HARNESSES), default='claude', help='the harness the steps run in')
    parser.add_argument('--model', help=f"the model (default: the scenario's for Claude Code, {CODEX_MODEL} for Codex)")
    parser.add_argument('--commit', type=int, default=0,
                        help="the arm's commit in PR #275, for grading (0: main, or the branch at commit 0)")
    parser.add_argument('--project-from', type=Path,
                        help='a finished run of the scenario `setup.project` names, whose working folder this one starts from')
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    base = (args.out or HERE / 'results' / f'{args.scenario}-{args.host}-{stamp}').resolve()
    outs = [base] if args.runs == 1 else [base / f'run{i}' for i in range(1, args.runs + 1)]
    for out in outs:
        if any(out.glob('turn*.json')):
            sys.exit(f'{out} already holds a run; choose another --out.')
    for out in outs:
        out.mkdir(parents=True, exist_ok=True)
        HARNESSES[args.host](args.scenario, args.plugins.resolve(), out, args.model,
                             args.project_from.resolve() if args.project_from else None)
    grade = [sys.executable, str(HERE / 'grade.py'), args.scenario, *map(str, outs), '--plugins', str(args.plugins.resolve()),
             '--commit', str(args.commit)]
    return subprocess.call(grade)


if __name__ == '__main__':
    sys.exit(main())
