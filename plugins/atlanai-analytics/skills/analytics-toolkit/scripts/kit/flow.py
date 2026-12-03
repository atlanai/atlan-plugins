"""The flow format: a skill's stages and questions, checked when loaded, and the conditions they name.

Shared by every noun; it imports nothing of the toolkit and no other skill."""
import json
from pathlib import Path
import re


class FlowError(Exception):
    """A refusal: the reason goes back to the model, which follows it."""


CONDITIONS = ('step', 'picked', 'job')
EFFECTS = ('storage.keep_local', 'job.flag')   # job.flag: sets the job flag the option names in `flag`
OPTION_SOURCES = ('samples', 'given')   # given: composed by a skill's own command, passed in with --options
# Where a move leads: a toolkit command, a question to ask, a skill to load by name, a reference to read
# (a path the toolkit resolves, so no skill writes one), waiting for the person's reply, or the end of the job.
NEXT_KINDS = ('command', 'question', 'skill', 'reference', 'wait', 'stop')
COMMANDS = ('job start', 'job state', 'job tasks', 'question get', 'question choose', 'source samples', 'source add',
            'metrics configure', 'metrics step', 'metrics edit', 'milestone show', 'answer record')


def load_flow(path):
    path = Path(path).expanduser().resolve()
    try:
        flow = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise FlowError(f'Cannot read the flow {path}: {error}') from None
    problems = check_flow(flow)
    if problems:
        raise FlowError(f'{path.name} is not a valid flow: ' + '; '.join(problems))
    flow['_dir'] = str(path.parent)
    return flow


def same_as(flow):
    """An option whose move is {"same_as": "<question>.<option>"} takes that option's move, so one move is written once."""
    problems = []
    for qid, q in (flow.get('questions') or {}).items():
        for o in (q.get('options') or []) if isinstance(q, dict) else []:
            ref = isinstance(o, dict) and (o.get('leads_to') or {}).get('same_as')
            if not ref:
                continue
            tq, _, to = ref.rpartition('.')
            target = next((x.get('leads_to') for x in (flow['questions'].get(tq) or {}).get('options') or []
                           if isinstance(x, dict) and x.get('id') == to), None)
            if not target or 'same_as' in target:
                problems.append(f'{qid}.{o.get("id")}: same_as {ref} names no option with its own move')
            else:
                o['leads_to'] = dict(target)
    return problems


def outside_skill(path):
    """Whether a reference path leaves the flow's own skill folder: another skill's files are reached through that
    skill by name, so a change inside it cannot break this flow."""
    parts = Path(path.partition('#')[0]).parts
    depth = 0
    for part in parts:
        depth += -1 if part == '..' else 0 if part == '.' else 1
        if depth < 0:
            return True
    return path.startswith('skills/') or Path(path).is_absolute()


def check_flow(flow):
    """Every condition, question, move, effect and source a flow names must be one the toolkit knows. A same_as move
    is resolved here first, in place."""
    problems = []
    for key in ('job', 'stages', 'questions'):
        if key not in flow:
            problems.append(f'no {key}')
    problems += [] if problems else same_as(flow)
    if problems:
        return problems
    questions = {k: q for k, q in flow['questions'].items() if not k.startswith('_')}

    def cond(c, where):
        kind = c.lstrip('!').partition(':')[0]
        if kind not in CONDITIONS:
            problems.append(f'{where}: unknown condition {c!r} (kinds: {", ".join(CONDITIONS)})')

    def move(m, where):
        if m is None:
            return
        if not isinstance(m, dict) or m.get('kind') not in NEXT_KINDS:
            problems.append(f'{where}: a move is {{"kind": {"|".join(NEXT_KINDS)}, "run", "say"}}')
        elif m['kind'] == 'question' and m.get('run') not in questions:
            problems.append(f'{where}: no question {m.get("run")}')
        elif m['kind'] == 'command' and not any(m.get('run', '').startswith(c) for c in COMMANDS):
            problems.append(f'{where}: no toolkit command {m.get("run")!r}')
        elif m['kind'] == 'reference' and outside_skill(m.get('run', '')):
            problems.append(f'{where}: a reference move reads only its own skill\'s files, not {m.get("run")!r}; '
                            'hand off to another skill by name with a skill move')

    for stage in flow['stages'].get('stages', []):
        where = f'stage {stage.get("id")}'
        for c in stage.get('done_when', []) + ([stage['enters_when']] if 'enters_when' in stage else []):
            cond(c, where)
        for qid in stage.get('questions', []):
            if qid not in questions:
                problems.append(f'{where}: no question {qid}')
        move(stage.get('next'), where)
        move(stage.get('after'), f'{where} after')
    for command, c in flow['stages'].get('requires', {}).items():
        cond(c, f'requires {command}')
    if flow['stages'].get('tasks_when'):
        cond(flow['stages']['tasks_when'], 'tasks_when')
    for tid, t in (flow.get('tasks') or {}).items():
        if tid.startswith('_'):
            continue
        if not re.fullmatch(r'[a-z][a-z0-9-]*\.task\.[a-z0-9_]+', tid) or not isinstance(t, dict) or not t.get('text'):
            problems.append(f'{tid}: a task is <skill>.task.<id> with its "text"')
        elif t.get('match') and not t['text'].startswith(t['match']):
            problems.append(f'{tid}: match must be the start of its text')
    if flow['stages'].get('after_answer') and flow['stages']['after_answer'] not in questions:
        problems.append(f'after_answer: no question {flow["stages"]["after_answer"]}')
    for qid, q in questions.items():
        if q.get('options_from') and q['options_from'] not in OPTION_SOURCES:
            problems.append(f'{qid}: unknown options_from {q["options_from"]!r}')
        if 'composed_by' in q and not isinstance(q['composed_by'], dict):
            problems.append(f'{qid}: composed_by names a helper as {{"helper", "kind"}}')
        move(q.get('leads_to'), qid)
        move(q.get('typed'), f'{qid} typed')
        for o in options_of(q):
            if o.get('effect') and o['effect'] not in EFFECTS:
                problems.append(f'{qid}.{o["id"]}: unknown effect {o["effect"]!r}')
            elif o.get('effect') == 'job.flag' and not o.get('flag'):
                problems.append(f'{qid}.{o["id"]}: a job.flag effect names its flag')
            if o.get('show_when'):
                cond(o['show_when'], f'{qid}.{o["id"]}')
            move(o.get('leads_to'), f'{qid}.{o["id"]}')
    return problems


def options_of(q):
    return [o for o in (q.get('options') or []) if isinstance(o, dict)] + list(q.get('extra_options', []))


def holds(cond, job, done):
    negate = cond.startswith('!')
    kind, _, name = cond.lstrip('!').partition(':')
    if kind == 'step':
        result = done.get(name) == 'completed'
    elif kind == 'job':
        result = bool(job.get(name))
    elif kind == 'picked':
        qid, _, opt = name.rpartition('.') if name.count('.') > 2 else (name, '', '')
        result = job['picks'].get(qid) == opt if opt else name in job['picks']
    else:
        raise FlowError(f'Unknown condition {cond!r}.')
    return result != negate


def fill(text, ctx, sample=None):
    """{name} from ctx, and {sample.<field>} (dotted for a nested one) from the picked sample's demo.json, a list as
    its lines. The sample's own data stays in its demo.json; the toolkit names none of its fields."""
    def value(m):
        key = m.group(1)
        if not key.startswith('sample.'):
            return str(ctx.get(key, m.group(0)))
        if sample is None:
            raise FlowError('Pick a sample first, then ask this.')
        found = sample
        for part in key.split('.')[1:]:
            found = found.get(part) if isinstance(found, dict) else None
        if found in (None, '', []):
            raise FlowError(f"The picked sample's demo.json has no {key[len('sample.'):]}, which {m.group(0)} reads.")
        return '\n'.join(str(x) for x in found) if isinstance(found, list) else str(found)
    return re.sub(r'\{(\w+(?:\.\w+)*)\}', value, text)
