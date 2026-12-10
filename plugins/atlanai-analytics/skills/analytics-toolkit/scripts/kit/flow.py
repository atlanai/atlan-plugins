"""The flow format: a skill's stages and questions, checked when loaded, and the conditions they name.

Shared by every noun; it imports nothing of the toolkit and no other skill."""
import json
from pathlib import Path
import re


class FlowError(Exception):
    """A refusal: the reason goes back to the model, which follows it, with the move to make instead (`next`) when
    there is one."""

    def __init__(self, reason, next=None):
        super().__init__(reason)
        self.next = next


CONDITIONS = ('step', 'picked', 'job')
EFFECTS = ('storage.keep_local', 'job.flag', 'check.yes', 'check.skip', 'improvement.pick')   # job.flag: sets the job flag the option names in `flag`;
# check.yes: the person's yes to the set a check shows, kept as the job's `check_picked` until the next pick;
# check.skip: the set is left for now, marked in its folder so a resumed job does not ask it again
OPTION_SOURCES = ('samples', 'given')   # given: composed by a skill's own command, passed in with --options
# Where a move leads: a toolkit command, a question to ask, a skill to load by name, a reference to read
# (a path the toolkit resolves, so no skill writes one), waiting for the person's reply, or the end of the job. A `wait`
# names in `then` where the flow goes once the reply comes: the way back is the flow's, never the model's memory
# (demo-off-script, 2026-12-03: a wait whose way back lived in another option's say was not followed back).
NEXT_KINDS = ('command', 'question', 'skill', 'reference', 'wait', 'stop')
COMMANDS = ('account check', 'account login', 'account access', 'improvement check', 'workspace check', 'agent check', 'agent prepare', 'improvement apply', 'improvement revise', 'improvement undo', 'improvement publish', 'improvement unpublished', 'issue skip', 'issue reopen', 'issue keep', 'check start', 'check collect', 'check explain', 'regress start', 'regress collect', 'regress explain', 'regress skip', 'job start', 'job state', 'job tasks', 'question get', 'question choose', 'question aside', 'source samples', 'source add',
            'metrics configure', 'metrics step', 'metrics edit', 'milestone show', 'answer record')
# Other skills' commands whose results move a flow's task list (each result carries `tasks`), by skill: what a task's
# `done_by: skill:<skill> <COMMAND>` may name.
SKILL_COMMANDS = {'accuracy-check': ('CHECK start', 'CHECK load', 'CHECK confirm', 'ACC fixes', 'ACC result')}


def load_flow(path):
    path = Path(path).expanduser().resolve()
    try:
        flow = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise FlowError(f'Cannot read the flow {path}: {error}') from None
    problems = check_flow(flow, path.parent / 'assets')
    if problems:
        raise FlowError(f'{path.name} is not a valid flow: ' + '; '.join(problems))
    flow['_dir'] = str(path.parent)
    return flow


def same_as(flow):
    """An option's move, or its move's `then`, written {"same_as": "<question>.<option>"} takes that option's move, so
    one move is written once."""
    problems = []

    def target(ref):
        tq, _, to = ref.rpartition('.')
        found = next((x.get('leads_to') for x in (flow['questions'].get(tq) or {}).get('options') or []
                      if isinstance(x, dict) and x.get('id') == to), None)
        return None if not found or 'same_as' in found else dict(found)

    options = [(f'{qid}.{o.get("id")}', o) for qid, q in (flow.get('questions') or {}).items() if isinstance(q, dict)
               for o in q.get('options') or [] if isinstance(o, dict)]
    for key in ('leads_to', 'then'):   # options' moves first, so a then may name an option whose move was same_as
        for where, o in options:
            holder = o if key == 'leads_to' else o.get('leads_to')
            ref = isinstance(holder, dict) and isinstance(holder.get(key), dict) and holder[key].get('same_as')
            if not ref:
                continue
            found = target(ref)
            if found is None:
                problems.append(f'{where}{" then" if key == "then" else ""}: same_as {ref} names no option with its own move')
            else:
                holder[key] = found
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


def offered_samples(samples):
    """How many samples a card with options_from samples offers: those with a picker. None when the flow has no
    sample folder beside it."""
    if samples is None or not Path(samples).is_dir():
        return None
    count = 0
    for path in Path(samples).glob('*/demo.json'):
        try:
            d = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if 'picker' in d:
            count += 1
    return count


def check_flow(flow, samples=None):
    """Every condition, question, move, effect and source a flow names must be one the toolkit knows. A same_as move
    is resolved here first, in place. `samples`, the flow's sample folder, counts the options a samples card offers."""
    problems = []
    for key in ('job', 'stages', 'questions'):
        if key not in flow:
            problems.append(f'no {key}')
    problems += [] if problems else same_as(flow)
    if problems:
        return problems
    questions = {k: q for k, q in flow['questions'].items() if not k.startswith('_')}

    def cond(c, where):
        if isinstance(c, list):
            if not c:
                problems.append(f'{where}: a condition list cannot be empty')
            for part in c:
                if isinstance(part, list):
                    problems.append(f'{where}: conditions cannot contain nested lists')
                else:
                    cond(part, where)
            return
        if not isinstance(c, str) or not re.fullmatch(r'!?[a-z]+:[^:]+', c):
            problems.append(f'{where}: invalid condition {c!r}')
            return
        kind = c.lstrip('!').partition(':')[0]
        if kind not in CONDITIONS:
            problems.append(f'{where}: unknown condition {c!r} (kinds: {", ".join(CONDITIONS)})')

    def move(m, where):
        if m is None:
            return
        if isinstance(m, list):
            if not m:
                problems.append(f'{where}: a move list cannot be empty')
            for item in m:
                if not isinstance(item, dict):
                    problems.append(f'{where}: a move list contains only moves')
                else:
                    move(item, where)
            return
        if isinstance(m, dict) and 'when' in m:
            cond(m['when'], where)
        if not isinstance(m, dict) or m.get('kind') not in NEXT_KINDS:
            problems.append(f'{where}: a move is {{"kind": {"|".join(NEXT_KINDS)}, "run", "say"}}')
        elif m['kind'] == 'question' and m.get('run') not in questions:
            problems.append(f'{where}: no question {m.get("run")}')
        elif m['kind'] == 'command' and not any(m.get('run', '').startswith(c) for c in COMMANDS):
            problems.append(f'{where}: no toolkit command {m.get("run")!r}')
        elif m['kind'] == 'reference' and outside_skill(m.get('run', '')):
            problems.append(f'{where}: a reference move reads only its own skill\'s files, not {m.get("run")!r}; '
                            'hand off to another skill by name with a skill move')
        if isinstance(m, dict) and m.get('kind') == 'wait' and not m.get('then'):
            problems.append(f'{where}: a wait move names where the flow goes after the reply, in then')
        # A wait asks for their words: its question is fixed copy, the move's print. With only a say, the model wrote its
        # own ("Which metric would you like to change, and what should it count differently?", demo-off-script, Codex
        # at aa79bcd8, turn 11).
        if isinstance(m, dict) and m.get('kind') == 'wait' and not m.get('print'):
            problems.append(f'{where}: a wait move asks its question in print, the words to show')
        if isinstance(m, dict) and 'requires' in m:
            requirements(m['requires'], where)
        if isinstance(m, dict) and 'then' in m:
            for t in m['then'] if isinstance(m['then'], list) else [m['then']]:
                if isinstance(t, dict) and t.get('when'):
                    cond(t['when'], f'{where} then')
                move(t, f'{where} then')

    picked_facts = {'job:dataset' for q in questions.values() if q.get('sets') == 'sample'}
    picked_facts.update('job:' + o['flag'] for q in questions.values() for o in options_of(q)
                        if o.get('effect') == 'job.flag' and isinstance(o.get('flag'), str))

    def requirements(reqs, where):
        if not isinstance(reqs, list):
            problems.append(f'{where}: prerequisites must be an ordered list')
            return
        for req in reqs:
            if not isinstance(req, dict) or not isinstance(req.get('fact'), str):
                problems.append(f'{where}: prerequisite needs a fact')
                continue
            fact = req.get('fact', '')
            cond(fact, where)
            if not fact.startswith('job:') or (any(x in fact for x in (' ', '_checked', '_completed')) or bool(set(fact.removeprefix('job:').split('_')) & {'check','prepare','apply','register','find','create','save'})):
                problems.append(f'{where}: prerequisite must name a fact, not an action')
            if not req.get('else') or (not req.get('check') and fact not in picked_facts):
                problems.append(f'{where}: prerequisite needs check and else (only a pick-held fact omits check)')
            if isinstance(req.get('else'), list) and req['else'] and (not isinstance(req['else'][-1], dict) or 'when' in req['else'][-1]):
                problems.append(f'{where}: an else list ends on a move without when, so a repair always applies')
            if req.get('check'):
                move({'kind': 'command', 'run': req['check']}, where)
            move(req.get('else'), where)

    groups = [v for k, v in flow['stages'].items() if isinstance(v, dict) and 'stages' in v]
    for group in groups:
        cond(group.get('enters_when'), 'stage group')
        requirements(group.get('requires', []), 'stage group')
    all_stages = flow['stages'].get('stages', []) + [s for g in groups for s in g['stages']]
    for stage in all_stages:
        where = f'stage {stage.get("id")}'
        for c in stage.get('done_when', []) + entry(stage):
            cond(c, where)
        for item in stage.get('questions', []):
            qid = item.get('id') if isinstance(item, dict) else item
            if isinstance(item, dict):
                if set(item) != {'id', 'when'}:
                    problems.append(f'{where}: a conditional question has id and when')
                cond(item.get('when'), where)
                when = item.get('when')
                conditions = when if isinstance(when, list) else [when]
                if conditions and all(isinstance(c, str) and (c.lstrip('!').startswith('step:') or c.endswith(('_checked', '_completed')) or any(c.lstrip('!') in other.get('done_when', []) for other in all_stages if other is not stage)) for c in conditions):
                    problems.append(f'{where}: question order belongs in structure, not another step completion flag')
            if not isinstance(qid, str) or qid not in questions:
                problems.append(f'{where}: no question {qid}')
        if 'next' in stage:
            problems.append(f'{where}: stage work is does, not next')
        move(stage.get('does'), where)
        reason = stage.get('reason')
        if reason:
            if not isinstance(reason, dict) or set(reason) != {'record', 'ask'} or not all(isinstance(v, str) and v for v in reason.values()):
                problems.append(f'{where}: reason needs record and ask')
            else:
                move({'kind': 'command', 'run': reason['record']}, where)
        move(stage.get('after'), f'{where} after')
    for command, c in flow['stages'].get('requires', {}).items():
        cond(c, f'requires {command}')
    phases = flow['stages'].get('phases') or {}
    for name, c in phases.items():
        cond(c, f'phase {name}')
    for tid, t in (flow.get('tasks') or {}).items():
        if tid.startswith('_'):
            continue
        if not re.fullmatch(r'[a-z][a-z0-9-]*\.task\.[a-z0-9_]+', tid) or not isinstance(t, dict) or not t.get('text'):
            problems.append(f'{tid}: a task is <skill>.task.<id> with its "text"')
            continue
        if t.get('match') and not t['text'].startswith(t['match']):
            problems.append(f'{tid}: match must be the start of its text')
        if t.get('phase') not in phases:
            problems.append(f'{tid}: phase {t.get("phase")!r} is not one of stages.phases ({", ".join(phases) or "none"})')
        problem = completer(t.get('done_by'), questions)
        if problem:
            problems.append(f'{tid}: {problem}')
    if flow['stages'].get('after_answer') and flow['stages']['after_answer'] not in questions:
        problems.append(f'after_answer: no question {flow["stages"]["after_answer"]}')
    for qid, q in questions.items():
        if q.get('options_from') and q['options_from'] not in OPTION_SOURCES:
            problems.append(f'{qid}: unknown options_from {q["options_from"]!r}')
        if 'retry_text' in q and (not isinstance(q['retry_text'], str) or not q['retry_text'] or 'composed_by' in q
                                  or q.get('options_from') == 'given'
                                  or not any((o.get('leads_to') or {}).get('kind') == 'command' for o in options_of(q))):
            problems.append(f'{qid}: retry_text is a fixed line for a card with an option that runs a command')
        if 'composed_by' in q and not isinstance(q['composed_by'], dict):
            problems.append(f'{qid}: composed_by names a helper as {{"helper", "kind"}}')
        # A card asked of the person offers at least two options, counting only those always shown: with one, the
        # question tool is dropped and the card is only printed (demo.improve.pick_agent, manual test 2026-12-09).
        # Composed options are counted when the card is asked; a card with none is printed (a score, a closing).
        if 'composed_by' not in q and q.get('options_from') != 'given':
            fixed = sum(1 for o in options_of(q) if not o.get('hidden') and not o.get('show_when'))
            offered = offered_samples(samples) if q.get('options_from') == 'samples' else 0
            if (fixed or q.get('options_from')) and offered is not None and fixed + offered < 2:
                problems.append(f'{qid}: a card asked of the person needs at least 2 options; it offers {fixed + offered}')
        move(q.get('leads_to'), qid)
        move(q.get('typed'), f'{qid} typed')
        for o in options_of(q):
            if o.get('effect') and o['effect'] not in EFFECTS:
                problems.append(f'{qid}.{o["id"]}: unknown effect {o["effect"]!r}')
            elif o.get('effect') == 'improvement.pick' and o['id'] not in ('apply','change','skip','retry','undo','keep'):
                problems.append(f'{qid}.{o["id"]}: an improvement.pick option is named for its action (apply, skip, retry, undo, keep)')
            elif o.get('effect') == 'job.flag' and not o.get('flag'):
                problems.append(f'{qid}.{o["id"]}: a job.flag effect names its flag')
            if o.get('show_when'):
                cond(o['show_when'], f'{qid}.{o["id"]}')
            move(o.get('leads_to'), f'{qid}.{o["id"]}')
    return problems


def completer(done_by, questions):
    """Why a task's `done_by` names nothing that completes it, or None: a question of the flow, a toolkit command, or a
    command of another skill the toolkit knows."""
    kind, _, what = str(done_by or '').partition(':')
    if kind == 'job' and re.fullmatch(r'[a-z][a-z0-9_]*', what):
        return None
    if kind == 'question' and what in questions:
        return None
    if kind == 'command' and what in COMMANDS:
        return None
    skill, _, command = what.partition(' ')
    if kind == 'skill' and command in SKILL_COMMANDS.get(skill, ()):
        return None
    return (f'done_by {done_by!r} names nothing that completes it: question:<a question of this flow>, '
            f'command:<a toolkit command> or skill:<skill> <one of its commands the toolkit knows>')


def entry(stage):
    """A repeat stage's enters_when, as a list: one condition, or several, any of which enters it."""
    when = stage.get('enters_when')
    return [] if when is None else when if isinstance(when, list) else [when]


def then_of(move, job, done):
    """A move's `then`, the first of a list whose `when` holds, with its own `then` picked the same way; or None."""
    then = (move or {}).get('then')
    for t in then if isinstance(then, list) else [then] if then else []:
        if not t.get('when') or holds(t['when'], job, done):
            t = {k: v for k, v in t.items() if k != 'when'}
            if t.get('then'):
                t['then'] = then_of(t, job, done)
            return t
    return None


def options_of(q):
    return [o for o in (q.get('options') or []) if isinstance(o, dict)] + list(q.get('extra_options', []))


def holds(cond, job, done):
    if isinstance(cond, list):
        return all(holds(c, job, done) for c in cond)
    negate = cond.startswith('!')
    kind, _, name = cond.lstrip('!').partition(':')
    if kind == 'step':
        result = done.get(name) == 'completed'
    elif kind == 'job':
        value = job
        for part in name.split('.'):
            value = value.get(part) if isinstance(value, dict) else None
        result = bool(value)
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
            value = ctx
            for part in key.split('.'):
                value = value.get(part) if isinstance(value, dict) else None
            return str(value) if value is not None else m.group(0)
        if sample is None:
            raise FlowError('Pick a sample first, then ask this.')
        found = sample
        for part in key.split('.')[1:]:
            found = found.get(part) if isinstance(found, dict) else None
        if found in (None, '', []):
            raise FlowError(f"The picked sample's demo.json has no {key[len('sample.'):]}, which {m.group(0)} reads.")
        return '\n'.join(str(x) for x in found) if isinstance(found, list) else str(found)
    return re.sub(r'\{(\w+(?:\.\w+)*)\}', value, text)


def due_questions(stage, job, done):
    """Conditional questions are due only while true and unpicked; legacy repeat cards stay repeatable."""
    due = []
    for item in stage.get('questions', []):
        if isinstance(item, dict):
            if holds(item['when'], job, done):
                due.append(item['id'])
        elif item not in job['picks'] or stage.get('repeat'):
            due.append(item)
    return due


def active_group(job, done):
    return next((g for g in job['_flow']['stages'].values() if isinstance(g, dict) and 'stages' in g
                 and holds(g['enters_when'], job, done)), None)


def prerequisite_move(requirements, job, done):
    """First unmeasured fact, otherwise its repair, recursively resolving that repair's prerequisites."""
    for req in requirements:
        fact = req['fact']
        if req.get('check') and fact not in job.get('measured', {}):
            return {'kind': 'command', 'run': req['check']}
        if not holds(fact, job, done):
            # An else written as a list of moves takes the first whose `when` holds, as a move's `then` does: the agent
            # card, or the sample's card once "Set up a new demo agent" was picked on it.
            repair = then_of({'then': req['else']}, job, done) if isinstance(req['else'], list) else req['else']
            if repair is None:
                raise FlowError(f'No repair of {fact} applies: give its else list a last move without when.')
            return prerequisite_move(repair.get('requires', []), job, done) or {k:v for k,v in repair.items() if k != 'requires'}
    return None


def pending_prerequisite(job, done):
    group = active_group(job, done)
    return prerequisite_move(group.get('requires', []), job, done) if group else None


def measure(job, fact, value):
    job[fact.removeprefix('job:')] = value
    job.setdefault('measured', {})[fact] = True


def invalidate(job):
    job.pop('measured', None)
    job.pop('expect', None)
