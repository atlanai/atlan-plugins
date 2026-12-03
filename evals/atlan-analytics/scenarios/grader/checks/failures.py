"""Failures: no command of the plugin's own fails, a refusal is met with the move it names, and an engine gate is
answered again only so many times."""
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


# The plugin's own commands: the toolkit, the run's helper and the metrics engine. A correct run never sees one fail.
PLUGIN = re.compile(r'(toolkit|project|analytics_agent|side_view|demo_data)\.py\b')


@check('plugin-commands-no-failures', 'failures', "No command of the plugin's own (toolkit, the run's helper, the metrics engine) fails, a pipe not hiding one")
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
            own = re.search(rf'{re.escape(script)}: error|Traceback \(most recent call last\)[\s\S]*File "[^"]*{re.escape(script)}"', text)
            failed = res and not protocol and (
                (res.get('is_error') and '|' not in cmd) or (('|' in cmd or not res.get('is_error')) and own))
            if failed:
                last = next((line for line in reversed(text.strip().splitlines()) if line.strip()), '')
                failures.append(f'turn {n}: {script}: {last[:90]}')
                steps[n] = (False, failures[-1])
    return Result(not failures, failures[:3] or 'no plugin command failed', steps=steps)


# A toolkit command a refusal can name as the way forward.
NAMED = re.compile(r'\b(job (?:start|state|tasks)|question (?:get|choose)|source (?:samples|add|open|requests)'
                   r'|metrics (?:configure|step|edit)|milestone show|answer record)\b')


def refusal(text):
    """A plugin result that refuses the call (`refused` or `blocked`): its reason, else None."""
    for line in [text] + text.strip().splitlines()[::-1]:
        try:
            res = json.loads(line)
        except ValueError:
            continue
        if isinstance(res, dict) and res.get('status') in ('refused', 'blocked'):
            return str(res.get('reason') or res.get('message') or res.get('status'))
        if isinstance(res, dict):
            return None
    return None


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
            elif cmd in after:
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
