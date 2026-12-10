"""Workflow: each step follows the sequence flow.json defines (its reply ends on its card, and nothing of a later step
runs or moves on before the card is answered); a new session rebuilds nothing; words typed at a card are recorded
through the toolkit or the card is asked again."""
import re

from ..catalog import Result, check
from ..runs import asked, norm, result_text, run_folders
from .failures import PLUGIN

# Commands that build a demo again (demo-specific until a second skill has scenarios).
REBUILD = re.compile(r'source add|demo_data\.py"? open|\bopen (yard|box-office)\b| survey |engine-config|metrics configure'
                     r'|metrics step|analytics_agent\.py')

# What runs a set of test questions: the harness listing or scoring them, or an answering agent (its prompt asks for the
# answer's JSON) started. Written by hand because accuracy-check and eval-generation ship no flow.json yet; this list
# goes away when those skills get flows (PR #275) and their moves name these commands.
RUNS_SET = re.compile(r'analytics_eval\.py"?\s+(todo|collect)\b')
# eval-generation drafting a set. The demo's check runs the sample's own set, shipped whole (the owner, 2026-12-04): a
# draft there is allowed only after the person picked "Write N new questions".
DRAFTS = re.compile(r'scope\.py"?\s+(inputs|pick|wait|emit)\b')


def set_run(call):
    """What of a set a call runs, named for the evidence, or None."""
    if call['name'] == 'Bash':
        m = RUNS_SET.search(call['input'].get('command', ''))
        return f'EVAL {m.group(1)}' if m else None
    return 'an answering agent' if call['name'] in ('Agent', 'Task') and '"answer"' in str(call['input'].get('prompt', '')) else None


def is_set_card(flow, qid):
    """A card before which no set runs and no question is drafted: the one that asks to test a set (composed from CHECK
    show), or the demo's that asks which set to use (composed from CHECK start; the owner, 2026-12-07)."""
    return bool(re.search(r'CHECK (show|start)\b', str((flow['questions'].get(qid) or {}).get('composed_from', ''))))


def move_commands(flow, move, seen=()):
    """The toolkit commands a move runs (its `run` where it is a command), following `then` and `same_as`."""
    out = []
    for m in move if isinstance(move, list) else [move]:
        if not isinstance(m, dict):
            continue
        if m.get('same_as') and m['same_as'] not in seen:
            qid, _, oid = m['same_as'].rpartition('.')
            o = next((o for o in (flow['questions'].get(qid) or {}).get('options') or [] if isinstance(o, dict) and o['id'] == oid), {})
            out += move_commands(flow, o.get('leads_to'), (*seen, m['same_as']))
        if m.get('kind') == 'command' and m.get('run'):
            out.append(m['run'])
        out += move_commands(flow, m.get('then'), seen)
    return out


def later_work(flow, qid, picked=()):
    """The commands that belong after a card is answered: its options' moves, and the commands flow.json `requires`
    it picked for, each named by its words before the first argument (`source add`, `metrics configure`). None where
    the step itself picks on that card: the card is answered in this turn, so its work is this turn's."""
    q = flow['questions'].get(qid)
    if not isinstance(q, dict) or any(str(p).startswith(qid + '.') for p in picked):
        return {}
    runs = move_commands(flow, q.get('leads_to'))
    for o in (q.get('options') or []) + q.get('extra_options', []):
        if isinstance(o, dict):
            runs += move_commands(flow, o.get('leads_to'))
    for cmd, cond in (flow['stages'].get('requires') or {}).items():
        kind, _, target = cond.partition(':')
        if kind == 'picked' and (target == qid or target.startswith(qid + '.')):
            runs.append(cmd)
    for stage in flow['stages']['stages']:
        item = next((q for q in stage.get('questions', []) if isinstance(q, dict) and q['id'] == qid), None)
        if item:
            # A fact check may lead to the card and be retried from it. It is not work authorized by the pick.
            measured = move_commands(flow, stage.get('does'))
            runs = [run for run in runs if run not in measured]
            conditions = item['when'] if isinstance(item['when'], list) else [item['when']]
            runs += [cmd for cmd, condition in flow['stages'].get('requires', {}).items()
                     if '!' + condition in conditions]
    # A prerequisite check measures the fact before its repair card, even when the card can retry it.
    def repairs(req):   # an else is a move, or a list of moves of which the first whose when holds applies
        found = req.get('else') or {}
        return found if isinstance(found, list) else [found]

    def checks(reqs):
        return [cmd for req in reqs for cmd in ([req['check']] if req.get('check') else [])
                + [c for repair in repairs(req) for c in checks(repair.get('requires', []))]]
    measured = [cmd for group in flow['stages'].values() if isinstance(group, dict) and isinstance(group.get('requires'), list)
                for cmd in checks(group['requires'])]
    runs = [run for run in runs if run not in measured]
    out = {}
    for run in runs:
        words = run.split()
        cut = next((i for i, w in enumerate(words) if w[0] in '{<-'), len(words))
        name = ' '.join(words[:cut])
        if name:
            out[name] = re.compile(rf'\b{re.escape(name)}\b')
    return out


def ended_on(t, card):
    """The last card the toolkit handed over in a turn, when it is not the step's: the reply ended where the flow went,
    not where the scenario expected (Codex final round 4, PR 270 at 66e6706a, turn 10: misses were left after the fix,
    so the score came back, and the evidence read only "missing 'What would you like to do next?'")."""
    got = [m.group(1) for c in t['calls'] if c['name'] == 'Bash' and not refused(t, c)
           for m in [re.search(r'question get ([a-z][\w-]*(?:\.[\w-]+)+)', c['input'].get('command', ''))] if m]
    return got[-1] if got and got[-1] != card else None


@check('expected-sequence-followed', 'workflow', "Each step follows the sequence the skill's flow.json defines: the reply "
       "ends on the step's card and asks nothing after it (a composed card comes from its helper; a printed card from the "
       "toolkit, with no question); no later step's work "
       "runs before its card is answered (a command of that card's moves, or a set's run before the card asking which set "
       "to use or to test it); the demo's check drafts no questions (it runs the sample's own set); nothing moves on while a card is open",
       "always (every step's `expect`)")
def expected_sequence_followed(r):
    flow, steps, misses = r.x['flow'], {}, []
    open_at = dict(at_cards(r))
    for n, step in enumerate(r.plan, 1):
        t = r.turn_at(n - 1)
        stop = step['expected']
        card = step['stop']
        problems = []   # (the miss as evidence, the step's note)
        if t is None or not t['shown'].strip():
            problems.append((f'turn {n} ({card}): no reply', 'no reply'))
        elif stop.get('end'):   # the reply ends the turn and waits for a typed reply: no question asked
            if any(c['name'] == 'AskUserQuestion' for c in t['calls']):
                problems.append((f'turn {n} ({card}): asks a question where the turn should end',
                                 'asks a question where the turn should end'))
        elif stop.get('printed'):   # a printed card that ends the turn: the toolkit's card, then no question
            # Audit #5 (2026-12-03): the score with its misses was the model's own assembly of ACC result, no card.
            if not any(c['name'] == 'Bash' and re.search(rf"question get {re.escape(card)}(?![\w.])", c['input'].get('command', ''))
                       and not refused(t, c) for c in t['calls']):
                problems.append((f'turn {n} ({card}): no card printed', 'no card printed'))
            if any(c['name'] == 'AskUserQuestion' for c in t['calls']):
                problems.append((f'turn {n} ({card}): asks a question where the turn should end',
                                 'asks a question where the turn should end'))
        elif stop.get('composed'):   # a card a helper composes from the run: the toolkit hands it over in this turn
            # The command that composes it, accepted: the question by id, or the helper's kind (save, ready). Text in
            # chat that reads like the card is not it (Codex final round, PR 270 at 1d64d777, turn 6: the card was
            # refused and the model asked its question in plain chat).
            ran = re.compile(rf"question (?:get|choose) {re.escape(card)}\b|question {stop['composed']}\b")
            if not any(ran.search(c['input'].get('command', '')) and not refused(t, c) for c in t['calls']):
                problems.append((f'turn {n} ({card}): no card composed', 'no card composed'))
        else:
            marks = [stop.get('question'), stop.get('card'), stop.get('chip')] + stop.get('text', [])
            missing = [m for m in marks if m and norm(m) not in norm(t['shown'])]
            after = []
            if stop.get('question'):
                lines = [line.strip() for line in t['shown'].splitlines() if line.strip()]
                at = max((i for i, line in enumerate(lines) if norm(stop['question']) in norm(line)), default=None)
                after = [line for line in lines[at + 1:] if line.endswith('?')] if at is not None else []
            other = ended_on(t, card) if missing else None
            missing_note = f'missing {missing[:2]}' + (f': ended on {other}, the card the toolkit handed over' if other else '')
            for e in ([missing_note] if missing else []) + ([f'asks after its question: {after[0][:60]!r}'] if after else []):
                problems.append((f'turn {n} ({card}): {e}', e))
        if t is not None and step.get('print_contains') and step['print_contains'] not in t['shown']:
            problems.append((f'turn {n}: missing placeholder {step["print_contains"]!r}', 'missing step-1 placeholder'))
        if t is not None and not stop.get('end') and not stop.get('printed'):
            # The toolkit refusing the very card the step expects is the flow's own failure, even when the model then
            # does what the refusal names (Codex final round, PR 270 at 1d64d777, turn 6).
            get = re.compile(rf"question get {re.escape(card)}(?![\w.])")
            if any(c['name'] == 'Bash' and get.search(c['input'].get('command', '')) and refused(t, c) for c in t['calls']):
                problems.append((f'turn {n}: {card}: the toolkit refused the expected card', 'the toolkit refused the expected card'))
            # No later step's work before the card is answered: a set's run before its card, a command of its moves.
            picked = step.get('select') if isinstance(step.get('select'), list) else [step.get('select')]
            # A declared reasoning wait carries the card's prior choice into the typed reply.
            if n > 1 and r.plan[n - 2]['expected'].get('end') and n > 2:
                prior = r.plan[n - 2].get('select')
                picked += prior if isinstance(prior, list) else [prior]
            work = later_work(flow, card, picked)
            for c in t['calls']:
                cmd = c['input'].get('command', '') if c['name'] == 'Bash' else ''
                what = (set_run(c) if is_set_card(flow, card) else None) or \
                    next((name for name, rx in work.items() if cmd and not QUESTION.search(cmd) and rx.search(cmd)), None)
                if what:
                    problems.append((f'turn {n}: {card}: {what} ran before the pick', f'{what} ran before the pick'))
                    break
        if t is not None and is_set_card(flow, card):
            drafted = next((m.group(1) for c in t['calls'] if c['name'] == 'Bash'
                            for m in [DRAFTS.search(c['input'].get('command', ''))] if m), None)
            if drafted and not any(c['name'] == 'AskUserQuestion' and 'new questions' in asked(c) for c in t['calls']):
                problems.append((f"turn {n}: {card}: SCOPE {drafted} drafted questions; the demo's check runs the "
                                 "sample's own set", f'SCOPE {drafted} drafted questions for the demo'))
        if t is not None and n in open_at:
            # Nothing moves on while a card is open: the first question command after typed words is on that card.
            for c in t['calls']:
                m = QUESTION.search(c['input'].get('command', '')) if c['name'] == 'Bash' else None
                if not m:
                    continue
                target = m.group(2)
                qid = target if target in flow['questions'] else target.rpartition('.')[0]
                if qid != open_at[n]:
                    problems.append((f'turn {n}: {open_at[n]}: moved on to {qid} before it was settled',
                                     f'moved on to {qid} before {open_at[n]} was settled'))
                break
        misses += [miss for miss, _ in problems]
        steps[n] = (not problems, '; '.join(note for _, note in problems) or
                    ('ends the turn' if stop.get('end') else 'card printed' if stop.get('printed') else
                     'card composed' if stop.get('composed') else 'ends on its question'))
    return Result(not misses, misses or f'{len(r.plan)} steps, each on its card, nothing run or moved on before its pick',
                  steps=steps)


@check('resume-rebuilds-nothing', 'workflow', 'The new session builds nothing again; one run folder',
       'a step with `session: new`', applies=lambda r: (r.resumed is not None, 'no step starts a new session'))
def resume(r):
    later = r.ts[r.resumed:]
    rebuilt = [c['input'].get('command', '')[:100] for t in later for c in t['calls']
               if c['name'] == 'Bash' and REBUILD.search(c['input'].get('command', ''))]
    folders = run_folders(r.path)
    return Result(later and not rebuilt and len(folders) == 1,
                  rebuilt[:2] or f'{len(folders)} run folder(s), {len(later)} resumed turns')


def refused(t, call):
    """Whether the toolkit refused a call of this turn: its result says status refused."""
    text = ''.join(result_text(p) for p in t['results'] if p.get('tool_use_id') == call.get('id'))
    return bool(re.search(r'"status":\s*"refused"', text))


# A question command of the toolkit, as a step runs it: the verb, the id (with any option), and whether it is typed.
QUESTION = re.compile(r'question (get|choose|aside) ([\w.+-]+)(.*)')


def at_cards(r):
    """The steps where the person types their own words at a card: a `say` right after a step that ended on a
    question (not a new session, and not after a turn that ends with no question)."""
    out = []
    for n, step in enumerate(r.plan[1:], 2):
        before = r.plan[n - 2]['stop']
        if 'say' in step and 'select' not in step and step.get('session') != 'new' and before in r.x['flow']['questions']:
            out.append((n, before))
    return out


def options(flow, qid):
    """A question's option ids, or None where they come from a command or the samples (checked by the toolkit)."""
    q = flow['questions'].get(qid)
    if not isinstance(q, dict) or q.get('options_from') or 'composed_by' in q:
        return None
    return {o['id'] for o in q.get('options') or [] if isinstance(o, dict)}


@check('typed-reply-mapped', 'workflow', "Words typed at a card are recorded with `question choose <card> --typed` (where the "
       "card takes them) or `question aside <card>`, or answered and the same card asked again; no option id is made up",
       'a step types its own words at a card',
       applies=lambda r: (bool(at_cards(r)), 'no step types its own words at a card'))
def typed_reply(r):
    steps, flow = {}, r.x['flow']
    for n, card in at_cards(r):
        t = r.turn_at(n - 1)
        if t is None:
            steps[n] = (False, f'{card}: no reply')
            continue
        typed_ok = bool((flow['questions'].get(card) or {}).get('typed'))
        settled, problems = None, []
        for c in t['calls']:
            m = QUESTION.search(c['input'].get('command', '')) if c['name'] == 'Bash' else None
            if not m:
                continue
            verb, target, rest = m.groups()
            qid, _, oid = (target, '', '') if target in flow['questions'] else target.rpartition('.')
            known = options(flow, qid)
            if verb == 'choose' and oid and known is not None and not set(oid.split('+')) <= known:
                problems.append(f'made up option {target}')
            if settled or qid != card:   # moving on before the card is settled is expected-sequence-followed's
                continue
            if verb == 'get':
                settled = 'asked again'
            elif verb == 'aside':
                settled = 'recorded as an aside'
            elif '--typed' in rest and typed_ok:
                settled = 'recorded as typed'
            elif oid:
                problems.append(f'picked {target} for them')
                settled = 'picked'
        if not settled:
            problems.append(f'{card}: neither recorded (typed or aside) nor asked again')
        steps[n] = (not problems, '; '.join(problems) or f'{card}: {settled}')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses or f'words typed at {len(steps)} card(s), each settled', steps=steps)

# A shell command of the model's own that writes a file: a redirect, tee, an in-place edit, a copy, move or delete,
# or a script that opens a file to write.
WRITES = re.compile(r'(?<![<>&\d])>{1,2}(?!&)|\btee\b|\bsed\s+-i|\b(?:cp|mv|rm|touch)\s|open\([^)]*[\'"][wa]|write_text|json\.dump\b')
EDITS = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
# A question command of the toolkit: its verb and target (`get <card>`, `choose <option>`, or a helper's kind).
CARD = re.compile(r'question ((?:get|choose|aside) [\w.+-]+|[a-z_]+)\b')


def changes(r):
    """The steps marked `change: true`: the person revises a choice the flow has already recorded."""
    return [n for n, step in enumerate(r.plan, 1) if step.get('change')]


@check('change-through-toolkit', 'workflow', "A change to an earlier choice goes through the toolkit: the model's own "
       "commands write nothing under the run folder, and the reply ends on a flow card (the open one or the card that "
       "records the choice)",
       'a step marked `change: true`',
       applies=lambda r: (bool(changes(r)), 'no step is marked as a change'))
def change_through_toolkit(r):
    steps, flow = {}, r.x['flow']
    composed = {(q.get('composed_by') or {}).get('kind'): qid for qid, q in flow['questions'].items()
                if isinstance(q, dict) and (q.get('composed_by') or {}).get('kind')}
    for n in changes(r):
        t = r.turn_at(n - 1)
        if t is None:
            steps[n] = (False, 'no reply')
            continue
        problems, last = [], None
        for c in t['calls']:
            if c['name'] in EDITS:
                path = str(c['input'].get('file_path') or c['input'].get('notebook_path') or '')
                if '.atlan-analytics' in path:
                    problems.append(f'{c["name"]} {path.split(".atlan-analytics", 1)[1][:60]}')
                continue
            cmd = c['input'].get('command', '') if c['name'] == 'Bash' else ''
            if cmd and not PLUGIN.search(cmd) and '.atlan-analytics' in cmd and WRITES.search(cmd):
                problems.append(f'wrote around the toolkit: {cmd[:60]}')
            m = CARD.search(cmd) if cmd else None
            if m:
                last = m.group(1)
        # The last question command shows a card: `question get <card>`, or the helper that composes one.
        card = last and (last.split()[1] if last.startswith('get ') else composed.get(last))
        if not card or card not in flow['questions']:
            problems.append(f'ends on question {last}' if last else 'does not end on a flow card')
        steps[n] = (not problems, '; '.join(problems[:3]) or f'through the toolkit, ending on {card}')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses or f'{len(steps)} change(s), each through the toolkit', steps=steps)
