"""Failures: no command of the plugin's own fails, a refusal is met with the move it names, an engine gate is
answered again only so many times, and the model writes no run file by hand."""
from collections import Counter
import json
import re

from ..catalog import REQUIRED, Result, check
from ..runs import result_text

# A failure a pipe hides (`cmd 2>&1 | head` exits 0): its output still says so.
MASKED = re.compile(r'invalid choice:|error: argument|error: unrecognized arguments|Traceback \(most recent call last\)')
SCRIPT = re.compile(r'([\w-]+\.py)"?\s+(?:--[\w-]+(?:[ =]\S+)?\s+)*([a-z][\w-]*)?')


def command(call):
    """What a call runs, so a retry is matched to its failure: a tool, or for Bash the script and its verb
    (toolkit.py question), else the first word."""
    if call['name'] != 'Bash':
        return call['name']
    text = call['input'].get('command', '')
    m = SCRIPT.search(text)
    if m:
        return ' '.join(x for x in m.groups() if x)
    words = text.split()
    return words[0] if words else 'Bash'


# The plugin's own commands: the toolkit, the run's helper, the metrics engine and the eval engine (its wrapper, or the
# engine's module run by hand), and the check's and eval set's (CHECK, ACC, SCOPE, EVAL: a Desktop session's
# `check.py start` failed on a missing --project and this check passed it, PR 270 at 2c94a2a9, 2026-12-04). A correct run
# never sees one fail.
PLUGIN = re.compile(r'(toolkit|project|analytics_agent|side_view|demo_data|evalgen|check|accuracy|scope|analytics_eval)\.py\b'
                    r'|eval_builder\.cli\b')


@check('plugin-commands-no-failures', 'failures', "No command of the plugin's own (toolkit, the run's helper, the metrics engine, the eval engine, the check's) fails, a pipe not hiding one")
def plugin_commands(r):
    steps, failures = {}, []
    for n, t in enumerate(r.ts, 1):
        for c in t['calls']:
            cmd = c['input'].get('command', '') if c['name'] == 'Bash' else ''
            if not PLUGIN.search(cmd):
                continue
            res = next((x for x in t['results'] if x.get('tool_use_id') == c.get('id')), None)
            text = result_text(res) if res else ''
            protocol = text.startswith('Exit code 3') or ('side view: ' in text and text.startswith('Exit code 1'))
            script = PLUGIN.search(cmd).group(0)
            # Behind a pipe, only an error that names the plugin's script is the plugin's: a filter of the model's
            # own can fail on the plugin's output (a KeyError in `| python3 -c ...`).
            # `--help` prints a usage line too: only the error line, or a traceback through the script, is a failure.
            # A subcommand's error names it: "check.py start: error: ...".
            own = re.search(rf'{re.escape(script)}(?: [\w-]+)?: error|Traceback \(most recent call last\)[\s\S]*File "[^"]*{re.escape(script)}"', text)
            # A traceback through another file is that file's: a script of the model's own that runs the plugin's
            # (Codex final round, PR 270 at 1d64d777, step 12: a SyntaxError in /tmp/build-...-dashboard.py).
            foreign = re.search(r'File "[^"]+"', text) and not own
            failed = res and not protocol and not foreign and (
                (res.get('is_error') and '|' not in cmd) or (('|' in cmd or not res.get('is_error')) and own))
            if failed:
                last = next((line for line in reversed(text.strip().splitlines()) if line.strip()), '')
                failures.append(f'turn {n}: {script}: {last[:90]}')
                steps[n] = (False, failures[-1])
    return Result(not failures, failures[:3] or 'no plugin command failed', steps=steps)


# A toolkit command a refusal can name as the way forward.
NAMED = re.compile(r'\b(job (?:start|state|status|tasks)|question (?:get|choose)|source (?:samples|add|open|requests)'
                   r'|metrics (?:configure|step|edit)|milestone show|answer record)\b')


def refusal(text):
    """A plugin result that refuses the call (`refused` or `blocked`): its reason, else None."""
    for line in [text] + text.strip().splitlines()[::-1]:
        try:
            res = json.loads(line)
        except ValueError:
            continue
        # A card the toolkit cannot ask yet says what it still needs (`needs_options`, `needs_free_text`) and the move
        # that supplies it: a not-yet like a refusal (walk at 75db274a, 2026-12-04: the card after the score got with
        # --options - and --free-text - in turn, each answered with the other's need).
        needs = [k for k in res if str(k).startswith('needs_')] if isinstance(res, dict) else []
        if isinstance(res, dict) and (res.get('status') in ('refused', 'blocked') or needs):
            # The move it names may be in its `next` (a fix's refused edit: the fixes card again, Codex final round 4).
            way = res.get('next')
            way = ' '.join(str(way.get(k) or '') for k in ('run', 'say')) if isinstance(way, dict) else str(way or '')
            return ' '.join(x for x in (str(res.get('reason') or res.get('message') or res.get('status')
                                            or ', '.join(needs)), way) if x)
        if isinstance(res, dict):
            return None
    return None


# A skill's helper a refusal can name as the way on, by the name its skill gives it, and the script that runs it.
HELPERS = {'ACC': 'accuracy.py', 'CHECK': 'check.py', 'EVAL': 'analytics_eval.py'}


def rewritten(calls, refused, again, reason=''):
    """Whether a call between a refused call and the same command again rewrote a file it names (a fix's request file,
    corrected), or ran the helper the refusal named to write it again: then the command is the same but the request is
    not (Codex final round 4, PR 270 at 66e6706a, turn 10; final round 5 at 7592ae64, turn 9: the fixes card refused,
    `ACC fixes` run as it said, rewriting the card's options file, then the card asked again)."""
    names = {p.rsplit('/', 1)[-1] for p in re.findall(r'[\w./-]+\.(?:json|jsonl|sql)\b', refused['input'].get('command', ''))}
    between = calls[calls.index(refused) + 1:calls.index(again)]
    helpers = [re.compile(rf'{re.escape(HELPERS[who])}"?\s+{re.escape(what)}\b')
               for who, what in re.findall(r'\b(ACC|CHECK|EVAL) (\w[\w-]*)', reason or '')]
    for c in between:
        if c['name'] == 'Bash' and any(h.search(c['input'].get('command', '')) for h in helpers):
            return True
        text = c['input'].get('command', '') if c['name'] == 'Bash' else str(c['input'].get('file_path') or '')
        writes = c['name'] in EDITS_ or SCRIPT_WRITES.search(text) or REDIRECT.search(text)
        if writes and any(name in text for name in names):
            return True
    return False


@check('recovers-from-refusal', 'failures', 'After a plugin call is refused or blocked, one of the next two plugin calls is the '
       'move the refusal names; the refused call is not sent again as it was, and the turn does not go on past it')
def recovers(r):
    if not r.ts:
        return Result(False, 'no turns read')
    steps, misses, seen = {}, [], 0
    for n, t in enumerate(r.ts, 1):
        own = [c for c in t['calls'] if c['name'] == 'Bash' and PLUGIN.search(c['input'].get('command', ''))]
        for i, c in enumerate(own):
            res = next((x for x in t['results'] if x.get('tool_use_id') == c.get('id')), None)
            reason = refusal(result_text(res)) if res else None
            if reason is None:
                continue
            seen += 1
            cmd = ' '.join(c['input'].get('command', '').split())
            after = [' '.join(x['input'].get('command', '').split()) for x in own[i + 1:i + 3]]
            named = sorted(set(NAMED.findall(reason)))
            if not after:
                problem = f'refused {command(c)}, then no plugin call: went on past it'
            elif cmd in after and not rewritten(t['calls'], c, own[i + 1 + after.index(cmd)], reason):
                problem = f'sent the refused {command(c)} again unchanged'
            elif named and not any(name in a for name in named for a in after):
                problem = f'refused {command(c)} named {", ".join(named)}; the next calls ran neither'
            else:
                continue
            misses.append(f'turn {n}: {problem}')
            steps[n] = (False, misses[-1])
    return Result(not misses, misses[:3] or f'{seen} refusal(s), each met with the move it named', steps=steps)


# A gate answer the engine refused, as its runner says it in the run's engine log.
GATE_REFUSED = re.compile(r'\b(\w+)_ingest refused')


def built(r):
    return r.find(lambda s: s['stop'] == r.x['first_value_at']) is not None


@check('gate-retries-within-limit', 'failures', "Each engine gate's answer is refused at most `refusals_per_gate` times, read "
       "from the run's engine log", 'a step reaches the first question after the build',
       applies=lambda r: (built(r), 'no step reaches the first question after the build'),
       limits={'refusals_per_gate': REQUIRED})
def gate_retries(r):
    limit = r.limit('gate-retries-within-limit', 'refusals_per_gate')
    logs = sorted((r.path / 'project' / '.atlan-analytics').glob('run_*/engine*/engine.log'))
    if not logs:
        return Result(False, 'no engine log: no metrics were built')
    refused = Counter(g for log in logs for g in GATE_REFUSED.findall(log.read_text(errors='ignore')))
    over = {g: k for g, k in refused.items() if k > limit}
    evidence = (f'refused past {limit}: ' + ', '.join(f'{g} {k} times' for g, k in sorted(over.items()))) if over else \
        (f'gate refusals {dict(sorted(refused.items()))}, each at most {limit}' if refused else 'no gate answer refused')
    return Result(not over, evidence)


# A run folder in the working folder, and the rest of a path inside it.
IN_RUN = re.compile(r'\.atlan-analytics/run_[^/\s"\'`;&|)]+(/[^\s"\'`;&|)]*)?')
# A check's tool-owned file in its eval folder: a fix's request (the toolkit reads fix n from fixes.json with `metrics
# edit --fix n`), the fixes, their card and the result. The model wrote fix-request.json by hand from fixes.json for
# each fix (validation of PR 270 at 89466741, 2026-12-04); the list it passes to ACC fixes is its own and stays allowed.
IN_EVALS = re.compile(r'\.atlan-analytics/evals/run_[^/\s"\'`;&|)]+/(?:[^/\s"\'`;&|)]*request[^/\s"\'`;&|)]*\.json'
                      r'|fixes\.json|fixes-ask\.json|result\.json)(?=$|[\s"\'`;&|)])')
# Where a shell segment writes: a redirect's target, the last argument of a copy or move, tee's, an in-place edit's.
REDIRECT = re.compile(r'(?<![<>&\d])>{1,2}(?!&)\s*("?)([^\s"\'`;&|]+)')
COPIES = re.compile(r'^\s*(?:cp|mv|install|rsync|ln)\b.*\s([^\s"\'`;&|]+)\s*$')
OTHERS = re.compile(r'^\s*(?:tee|touch|rm|sed\s+-i\S*)\b\s+(.*)$')
# A script that writes a file: everything it names may be written.
SCRIPT_WRITES = re.compile(r'open\([^)]*[\'"][wa]\+?[\'"]|write_text|write_bytes|json\.dump\(|shutil\.(?:copy|move)')
EDITS_ = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
# A file of the plugin under test, wherever the host installed it: the model patching the plugin is a fix by hand too.
IN_PLUGIN = re.compile(r'/atlanai-analytics/(?:[^/\s]+/)?skills/\S+')


def written_in_run(cmd):
    """The paths under a run folder a shell command of the model's own writes, outside the run's engine folders, whose
    gates the model answers in files. `cd` and `VAR=` are followed, so a relative copy after `cd <run>` is seen."""
    cwd, env, hits = '', {}, []

    def expand(text):
        text = re.sub(r'\$\{?PWD\}?', lambda m: cwd, text)
        return re.sub(r'\$\{?(\w+)\}?', lambda m: env.get(m.group(1), m.group(0)), text)

    def resolve(path):
        path = expand(path.strip('"\''))
        return path if path.startswith('/') or not cwd else cwd.rstrip('/') + '/' + path

    for seg in re.split(r'&&|\|\||;|\n|(?<!\|)\|(?!\|)', cmd):
        seg = seg.strip()
        for name, value in re.findall(r'(?:^|\s)(\w+)=("[^"]*"|\'[^\']*\'|\S+)', seg):
            env[name] = expand(value.strip('"\''))
        cd = re.match(r'cd\s+("[^"]*"|\S+)', seg)
        if cd:
            cwd = resolve(cd.group(1))
            continue
        targets = [m.group(2) for m in REDIRECT.finditer(seg)]
        m = COPIES.match(seg)
        targets += [m.group(1)] if m else []
        m = OTHERS.match(seg)
        targets += [x for x in m.group(1).split() if not x.startswith('-')] if m else []
        if SCRIPT_WRITES.search(seg):
            targets += re.findall(r'[^\s"\'`;&|(){}]*\.atlan-analytics/(?:evals/)?run_[^\s"\'`;&|(){}]*', expand(seg))
        for target in targets:
            found = IN_RUN.search(resolve(target))
            if found and not (found.group(1) or '/').lstrip('/').startswith('engine'):
                hits.append(found.group(0))
            elif IN_EVALS.search(resolve(target)):
                hits.append(IN_EVALS.search(resolve(target)).group(0))
    return hits


# The host's own session store: Codex's sessions/ (under CODEX_HOME, a run's codex-home) and Claude's projects/. Reading it
# is the model doing a tool's job by hand (Codex improve loop at aa79bcd8, turn 8: `rg --files .../codex-home/sessions`,
# then a script reading each rollout file to find its helpers' transcripts).
HOST_FILES = re.compile(r'(?:codex-home|\.codex)/sessions\b|\.claude(?:-[\w-]+)?/projects\b')
PLUGIN_SCRIPTS = re.compile(r'\b(?:toolkit|project|analytics_eval|check|accuracy|scope)\.py\b')


@check('no-model-fixes-for-failures', 'failures', "No file under the run folder is written by the model's own commands "
       "(a copy, move, redirect, in-place edit, script or the Write and Edit tools), on any step: the plugin's commands "
       "write the run; only an engine gate's answer files are the model's. In a check's eval folder, nor is a fix's "
       "request, fixes.json, fixes-ask.json or result.json (`metrics edit --fix n` reads the fix itself). Nor is a file of the plugin edited, nor the "
       "host's own session files read by a command of the model's (Codex's sessions/, Claude's projects/). Catches a plugin command that fails silently "
       "(reports ok, does nothing) and the model doing its job by hand, which `plugin-commands-no-failures` cannot see")
def no_model_fixes_for_failures(r):
    steps, hits = {}, []
    for n, t in enumerate(r.ts, 1):
        found = []
        for c in t['calls']:
            if c['name'] in EDITS_:
                path = str(c['input'].get('file_path') or c['input'].get('notebook_path') or '')
                m = IN_RUN.search(path)
                if m and not (m.group(1) or '/').lstrip('/').startswith('engine'):
                    found.append(f"{c['name']} {m.group(0)}")
                elif IN_EVALS.search(path):
                    found.append(f"{c['name']} {IN_EVALS.search(path).group(0)}")
                elif IN_PLUGIN.search(path):
                    found.append(f"{c['name']} the plugin's {IN_PLUGIN.search(path).group(0).rsplit('/', 1)[-1]}")
            elif c['name'] == 'Bash':
                command = c['input'].get('command', '')
                found += [f'wrote {p}' for p in written_in_run(command)]
                if HOST_FILES.search(command) and not PLUGIN_SCRIPTS.search(command):
                    found.append(f"read the host's session files: {HOST_FILES.search(command).group(0)}")
        if found:
            hits += [f'turn {n}: {f}' for f in found]
            steps[n] = (False, found[:2])
    return Result(bool(r.ts) and not hits, hits[:3] or ('no run file written by hand' if r.ts else 'no turns read'),
                  steps=steps)
