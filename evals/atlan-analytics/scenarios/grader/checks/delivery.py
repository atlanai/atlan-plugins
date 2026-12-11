"""Delivery: each question comes from a card and reaches the person as the host shows one, as given; every chip and
card a tool handed over is shown as given, a computed card with the tool's lines; the task list is worded as the
skill's flow.json has it and follows the tools' tracker turn by turn, through a hand-off to the accuracy check too."""
import json
import re
import shlex
from pathlib import Path

from ..catalog import Result, check
from ..codex_runs import host
from ..runs import handed_over, norm, result_text, task_items

RANK = {'pending': 0, 'in_progress': 1, 'completed': 2}


def rules(*looks):
    """One check's rules, each (rule, ok, misses as (turn, evidence), summary, steps): the check holds when every rule
    does, and its evidence, on the run and on each step, names the rule that broke (each broken rule's first miss
    first)."""
    firsts, misses, summaries, by_step = [], [], [], {}
    for rule, ok, bad, summary, steps in looks:
        said = [f'turn {n}: rule "{rule}": {e}' for n, e in bad] or ([] if ok else [f'rule "{rule}": {summary}'])
        firsts += said[:1]
        misses += said[1:]
        summaries.append(summary)
        for n, (s_ok, e) in steps.items():
            by_step.setdefault(n, []).append((s_ok, rule, e))
    steps = {}
    for n, looked in sorted(by_step.items()):
        broke = [f'rule "{rule}": {e}' for ok, rule, e in looked if not ok]
        steps[n] = (not broke, broke or [e for _, _, e in looked])
    misses = firsts + misses
    return Result(all(look[1] for look in looks) and not misses,
                  misses[:max(3, len(firsts))] or '; '.join(filter(None, summaries)), steps=steps)


@check('questions-from-cards-as-designed', 'delivery',
       "Every question put to the person is asked as designed. From a card: each question (a question-tool call, or "
       "with no tool a line of the model's own that asks one) is worded as a card a tool returned in that turn, no "
       "question of the model's own making. As passed: a card's text holds the words the model passed for it (a "
       "`$` figure the shell expanded in a double-quoted argument is a changed card). As the host shows: through the question tool with the flow's options (its "
       "overflow aside), or with no tool each option on its own plain line (no bullets, bold or numbers). As given: a "
       "question a tool handed over is shown unchanged. In plain words: no question of a check named by its case id, and no "
       "doubled full stop. Plain text: no question's text (a question-tool call, or a card printed for plain chat) holds "
       "markup (`<style`, `<div`, `<svg`, `</`): a chip drawn as a widget is never carried into a question as its code; and no "
       "question-tool call's text holds a side page's address (`http://127.0.0.1...`, `localhost`), which it shows as raw text. "
       "Set listed: a question-tool call asking \"Test your agent on these N questions?\" lists its N questions, numbered, "
       "in its own text",
       'always; "as the host shows" where a step expects a question with options (`setup.question_tool` picks the form)')
def questions_as_designed(r):
    return rules(from_a_card(r), host_shows(r), questions_as_given(r), as_passed(r), in_plain_words(r), plain_text(r),
                 set_listed(r))


SET_CARD = re.compile(r'Test your agent on (?:these (\d+) questions|this question)\?')
NUMBERED = re.compile(r'^\s*(\d+)\. \S', re.M)


def set_listed(r):
    """The card that asks to test a set carries the set: a question-tool call asking "Test your agent on these N
    questions?" lists its N questions, numbered, in its own text. Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): CHECK
    show's table was saved to a file and never shown, and the card asked about 8 questions the person never saw."""
    steps, asked = {}, 0
    for n, t in enumerate(r.ts, 1):
        bad = []
        for c in t['calls']:
            if c['name'] != 'AskUserQuestion':
                continue
            for q in c['input'].get('questions', []):
                text = str(q.get('question') or '') if isinstance(q, dict) else ''
                m = SET_CARD.search(text)
                if not m:
                    continue
                asked += 1
                want, have = int(m.group(1) or 1), len(set(NUMBERED.findall(text[:m.start()])))
                if have < want:
                    bad.append(f'"{m.group(0)}" asked with {have} of its {want} questions in its text')
        if bad:
            steps[n] = (False, bad[:2])
    misses = [(n, e[0]) for n, (ok, e) in steps.items()]
    return 'set listed', not misses, misses[:3], f'{asked} set card(s), each listing its questions', steps


MARKUP = re.compile(r'<style|<div|<svg|</', re.I)
# A side page's address: a question tool shows it as a raw string, never a link.
LOCAL_URL = re.compile(r'https?://(?:127\.0\.0\.1|localhost)[:/]\S*', re.I)


def plain_text(r):
    """A question's text is text. Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): the desktop app draws the sources chip
    with show_widget, and `question get` opened "What should I build your agent from?" with that widget's HTML and CSS;
    and the save card, in the question tool, read "Every metric and how it's calculated: http://127.0.0.1:63743/...":
    a side page's address in a question tool's text is raw text, not a link (plain chat, where it opens, may hold it)."""
    steps, total = {}, 0
    for n, t in enumerate(r.ts, 1):
        native = [str(q.get('question') or '') for c in t['calls'] if c['name'] == 'AskUserQuestion'
                  for q in c['input'].get('questions', []) if isinstance(q, dict)]
        texts = native + [block for kind, block in handed_over(t) if kind in ('question', 'print')]
        total += len(texts)
        bad = [f'markup in a question: "{norm(x)[max(0, m.start() - 10):m.start() + 40]}"' for x in texts
               for m in [MARKUP.search(norm(x))] if m]
        bad += [f'a side page\'s address in a question tool\'s text: "{norm(x)[max(0, m.start() - 40):m.start() + 30]}"'
                for x in native for m in [LOCAL_URL.search(norm(x))] if m]
        if bad:
            steps[n] = (False, bad[:2])
    misses = [(n, e[0]) for n, (ok, e) in steps.items()]
    return 'plain text', not misses, misses[:3], f'{total} question text(s), none with markup or a side page\'s address', steps


# The text flags a card or a pick takes in the model's or the person's words, and the result field that echoes each back.
TEXT_FLAGS = {'--free-text': ('ask_native', 'print'), '--typed': ('typed', 'aside')}


def words(command):
    """A shell command's words as the shell reads them, unwrapped from Codex's `/bin/zsh -lc '...'`, with no expansion:
    a `$` figure in double quotes stays as the model wrote it. None for what shlex cannot read (a heredoc)."""
    try:
        argv = shlex.split(command)
        if len(argv) == 3 and argv[0].endswith('sh') and argv[1] in ('-lc', '-c'):
            argv = shlex.split(argv[2])
        return argv
    except ValueError:
        return None


def as_passed(r):
    """Each text the model passed to the toolkit reaches the card or the record as it wrote it. Codex at aa79bcd8, demo-off-
    script turn 12: `--free-text "Weekend-only gross sales are $550,272.60 ..."` in double quotes, and the card read
    "are ,272.60": the shell expanded $550."""
    steps, passed = {}, 0
    for n, t in enumerate(r.ts, 1):
        results = {p.get('tool_use_id'): result_text(p) for p in t['results']}
        bad = []
        for c in t['calls']:
            command = c['input'].get('command', '') if c['name'] == 'Bash' else ''
            if 'toolkit.py' not in command and 'TOOLKIT' not in command:
                continue
            argv = words(command) or []
            for flag, fields in TEXT_FLAGS.items():
                if flag not in argv[:-1] or argv[argv.index(flag) + 1] == '-':
                    continue
                text = argv[argv.index(flag) + 1]
                try:
                    res = json.loads(results.get(c.get('id'), ''))
                except ValueError:
                    continue
                if not isinstance(res, dict):
                    continue
                got = norm(' '.join(x for f in fields for x in strings(res.get(f))))
                if not got:
                    continue
                passed += 1
                if norm(text) not in got:
                    at = text.find('$')
                    bad.append(f'{flag} "{norm(text[max(0, at - 20):at + 20])}": the shell expanded its $ figure' if at >= 0
                               else f'{flag} changed on its way: passed "{norm(text)[:50]}"')
        if bad:
            steps[n] = (False, bad[:2])
    misses = [(n, e[0]) for n, (ok, e) in steps.items()]
    return 'as passed', not misses, misses[:3], f'{passed} text(s) passed, each as written', steps


# A doubled full stop, never an ellipsis, nor a path's parent folder: a link to "../skills/..." read as one (Codex final
# round 5, PR 270 at 7592ae64, turn 9: '.\n\nThe [accuracy-check skill](..'; own-words-follow-voice names that line).
DOUBLE_STOP = re.compile(r'(?<![./(])\.\.(?![./])')


def case_ids(r):
    """The case ids of every check in the working folder: the harness's names for questions, never the person's."""
    ids = set()
    for f in (r.path / 'project' / '.atlan-analytics' / 'evals').glob('*/eval/cases.jsonl'):
        for line in f.read_text(errors='replace').splitlines():
            try:
                ids.add(str(json.loads(line).get('case_id') or ''))
            except (ValueError, AttributeError):
                continue
    return {i for i in ids if i}


def in_plain_words(r):
    """What a card says in the person's words: a question of the check by its number and words, never its case id, and
    no doubled full stop (audit #4, 2026-12-03: the fixes card read "Miss mined-02: ... one overall figure.. Proposed")."""
    ids, steps = case_ids(r), {}
    pattern = re.compile(r'(?<![\w-])(' + '|'.join(re.escape(i) for i in sorted(ids, key=len, reverse=True)) + r')(?![\w-])') if ids else None
    for n, t in enumerate(r.ts, 1):
        seen = t['shown']
        bad = ([f'case id {m}' for m in sorted(set(pattern.findall(seen)))] if pattern else []) + \
            ([f'a doubled full stop: "{seen[max(0, m.start() - 30):m.end()].strip()}"' for m in DOUBLE_STOP.finditer(seen)][:1])
        if bad:
            steps[n] = (False, bad[:2])
    misses = [(n, e[0]) for n, (ok, e) in steps.items()]
    return 'plain words', not misses, misses[:3], 'every card in plain words', steps


def host_shows(r):
    return through_the_tool(r) if r.spec['setup'].get('question_tool', True) is not False else plain_lines(r)


def plain_lines(r):
    steps = {}
    for n, (step, t) in enumerate(zip(r.plan, r.ts), 1):
        bad = []
        for option in step['expected'].get('options', []):
            label = option.split(':')[0].replace(' (Recommended)', '')
            # The option's own line, "<label>:" or "<label> (Recommended):", before any other line that holds its words:
            # the score's question "Fix one of these, or keep this score?" starts with its option Fix one (Codex round on
            # 4b03001d, 2026-12-07).
            lines = [x.strip() for x in t['shown'].splitlines() if label in x]
            line = next((x for x in lines if re.match(re.escape(label) + r'(?: \(Recommended\))?:', x)), None) or \
                next(iter(lines), None)
            if line is None or not line.startswith(label) or '**' in line or (
                    option.endswith(('.', ')')) and norm(option) not in norm(line)):
                bad.append((line or 'no line for ' + label)[:70])
        if step['expected'].get('options'):
            steps[n] = (not bad, bad[:2] or 'every option a plain line')
    bad = [(n, e[0]) for n, (ok, e) in steps.items() if not ok]
    return 'as the host shows', bool(r.ts) and not bad, bad[:3], 'every option a plain line', steps


def through_the_tool(r):
    steps = {}
    for n, (step, t) in enumerate(zip(r.plan, r.ts), 1):
        stop = step['expected']
        if not stop.get('options'):
            continue
        asks = [q for c in t['calls'] if c['name'] == 'AskUserQuestion' for q in c['input'].get('questions', [])]
        if not asks:
            steps[n] = (False, 'asked in plain text, not through the tool')
            continue
        want = [o.split(':')[0].replace(' (Recommended)', '') for o in stop['options']]
        want = [w for w in want if w not in stop.get('overflow', [])]
        got = [o.get('label', '').replace(' (Recommended)', '') for o in asks[-1].get('options', [])]
        missing = [w for w in want if w not in got]
        steps[n] = (not missing, f'options missing: {missing[:2]}' if missing else 'through the tool, options as the flow has them')
    bad = [(n, e) for n, (ok, e) in steps.items() if not ok]
    return 'as the host shows', bool(r.ts) and not bad, bad[:3], 'every question through the tool', steps


def questions_as_given(r):
    """Questions a tool handed over (through the question tool, or printed for plain chat), shown unchanged."""
    steps, total = {}, 0
    tails = {str(q.get('overflow_line') or '').strip() for q in r.x['flow']['questions'].values() if isinstance(q, dict)} - {''}
    for n, t in enumerate(r.ts, 1):
        text = norm(t['shown'])
        changed = [f'"{norm(block)[:50]}" changed' for kind, block in handed_over(t) if kind in ('question', 'print')
                   and norm(block) not in text]
        # A card handed over with no question can't be asked as given: the model writes its own (Desktop session, PR
        # 270 at f0845597, 2026-12-03: the set's card came back with "question": ""). Its question is the end of
        # ask_native's text: a card with text and no question ends on its text.
        # A card's overflow line follows its question (Codex final round 3, PR 270 at b2624d3c, turn 7: the after-answer
        # card ends on 'You can also type "Build one on your own data".'), so it is not the card's last line.
        changed = [f'a card with no question: "{norm(native.get("question", ""))[:50]}"' for native in natives(t)
                   if '?' not in ([x for x in str(native.get('question') or '').splitlines()
                                   if x.strip() and x.strip() not in tails] or [''])[-1]] + changed
        total += sum(1 for kind, _ in handed_over(t) if kind in ('question', 'print'))
        if changed:
            steps[n] = (False, changed[:2])
    bad = [(n, e[0]) for n, (ok, e) in steps.items()]
    return 'as given', not bad, bad[:3], f'{total} handed over, each as given', steps


def natives(t):
    """Every card a tool handed over for a question tool in a turn (ask_native), as the result holds it."""
    out = []
    for part in t['results']:
        text = result_text(part)
        for line in [text] + text.splitlines()[-1:]:
            try:
                res = json.loads(line)
            except ValueError:
                continue
            if isinstance(res, dict) and isinstance(res.get('ask_native'), dict):
                native = res['ask_native']
                # A card set (one question per issue, asked in one call) holds its questions under `questions`
                # (live-8, 2026-12-10: the fix cards read as "a card with no question").
                out += native['questions'] if isinstance(native.get('questions'), list) else [native]
            break
    return out


@check('blocks-shown-unchanged', 'delivery',
       "Every chip and card a tool handed over is shown as given, a chip first; the welcome line for line; a card whose "
       "lines a tool computes (the score's, `text_from`) shows those lines as the tool returned them, with at most the "
       "one sentence of the model's own the card declares (`free_text`), and none on a card that declares none",
       'always; "tool lines" where a step expects a card whose lines come from a command (`text_from`)')
def blocks_unchanged(r):
    steps, first, total = {}, {}, 0
    for n, t in enumerate(r.ts, 1):
        text, changed, late = norm(t['shown']), [], []
        for kind, block in handed_over(t):
            if kind == 'question':   # questions: questions-from-cards-as-designed; fixed prints also count here
                continue
            total += 1
            if norm(block) not in text:
                changed.append(f'{kind}: {norm(block)[:50]}')
            elif kind == 'show_first':
                head = norm(block)[:30]
                if not any(norm(x).startswith(head) for x in t['text'] if head in norm(x)):
                    late.append(f'words before: {head}')
        if changed:
            steps[n] = (False, changed[:2])
        if late:
            first[n] = (False, late[:2])
    # The welcome, line for line: a reflowed welcome reads the same once spaces are joined (PR #166).
    welcome = {}
    at = r.find(lambda st: '{sample.welcome}' in str(r.x['flow']['questions'].get(st['stop'], {}).get('text', '')))
    t = r.turn_at(at)
    if t is not None:
        shown = {line.strip() for line in t['shown'].splitlines()}
        off = [line for line in r.x['welcome'] if line not in shown]
        if off:
            welcome[at + 1] = (False, [f'welcome line off: {off[0][:50]}'])
    cards = text_cards(r)
    bad = {rule: [(n, e) for n, (ok, es) in st.items() for e in es] for rule, st in
           (('as given', steps), ('a chip first', first), ('the welcome line for line', welcome))}
    return rules(('as given', bool(total or cards) and not bad['as given'], bad['as given'][:2],
                  f'{total} blocks; all unchanged' if total else 'no blocks handed over', steps),
                 ('a chip first', not bad['a chip first'], bad['a chip first'][:2], '', first),
                 ('the welcome line for line', not welcome, bad['the welcome line for line'], '', welcome),
                 *([tool_lines_shown(r, cards)] if cards else []))


@check('task-list-as-shipped', 'delivery', "Every task-list item is worded as the skill's flow.json has it",
       'the flow names tasks', applies=lambda r: (bool(r.x['tasks']), 'the flow names no tasks'))
def task_wording(r):
    steps = {}
    for n, t in enumerate(r.ts, 1):
        stray = [item for item in task_items(t) if not any(item.startswith(s) for s in r.x['tasks'])]
        if stray:
            steps[n] = (False, stray[:3])
    shown = sum(len(task_items(t)) for t in r.ts)
    stray = [f'turn {n}: {items[0]!r}' for n, (ok, items) in steps.items()]
    return Result(shown and not stray, stray[:3] or (f'{shown} items, each worded as flow.json has it' if shown else 'no task list shown'),
                  steps=steps)


@check('task-list-follows-work', 'delivery', "The task list follows the tracker the tools report, turn by turn, a hand-off "
       "to the accuracy check included: each item a tool reports is on the list at its status by the end of that turn; "
       "a result that gives the list whole (a new phase: the check's `tasks`) leaves only its items on it; created and "
       "completed as the work goes, an item only once what completes it (flow.json `done_by`) has happened, never moved "
       "back (an item removed is not moved back); at most `open_at_end` open when the first session ends",
       limits={'open_at_end': 2})
def task_progress(r):
    # Each item by its id (TaskCreate, TaskUpdate) or its wording (TodoWrite, a host's plan tool, which send the list whole).
    status, back, ever = {}, [], set()   # each item's furthest status while it is on the list; every item ever on it
    by_id, listed, live = {}, {}, {}   # the list by wording: every item ever on it, and the list as it stands
    reports, wholes, ends, lives = [], [], [], []   # per turn: what the tools reported, a list given whole, the list at its end
    ticked = []   # per turn: the items the list marked completed in it
    for t in r.ts[:r.resumed or len(r.ts)]:
        ticked.append(set())
        for c in t['calls']:
            i = c.get('input') or {}
            if c['name'] == 'TaskCreate':
                updates = [(str(len(by_id) + 1), 'pending')]
                by_id[str(len(by_id) + 1)] = i.get('subject', '')
                worded = [(i.get('subject', ''), 'pending')]
            elif c['name'] == 'TaskUpdate' and i.get('status') == 'deleted':   # removed: not open, and not moved back
                status.pop(str(i.get('taskId')), None)
                live.pop(start_of(by_id.get(str(i.get('taskId')), '')), None)
                continue
            elif c['name'] == 'TaskUpdate':
                updates = [(str(i.get('taskId')), i.get('status'))]
                worded = [(by_id.get(str(i.get('taskId')), ''), i.get('status'))]
            elif c['name'] == 'TodoWrite' or c['name'].endswith('update_plan'):
                if i.get('advance'):   # the list moved on by itself, not with the tracker
                    back.append('advanced the list itself')
                updates = worded = [(x.get('content'), x.get('status')) for x in i.get('todos', i.get('items', []))]
                if 'todos' in i or 'items' in i:   # the list sent whole: an item left out is removed
                    status = {k: v for k, v in status.items() if k in {key for key, _ in updates}}
                    live = {}
            else:
                continue
            for key, st in updates:
                if st in RANK:
                    if RANK[st] < status.get(key, -1):
                        back.append(f'{key} back to {st}')
                    status[key] = max(status.get(key, -1), RANK[st])
                    ever.add(key)
            for item, st in worded:
                if item and st == 'completed':
                    ticked[-1].add(start_of(item))
                if item and st in RANK:
                    listed[start_of(item)] = max(listed.get(start_of(item), -1), RANK[st])
                    live[start_of(item)] = max(live.get(start_of(item), -1), RANK[st])
        said, whole = reported(t)
        reports.append(said)
        wholes.append(whole)
        ends.append(dict(listed))
        lives.append(dict(live))
    creates = len(ever)
    done = sum(1 for v in status.values() if v == 2)
    # Turn by turn: each item a tool reports is on the list at its status by the end of that turn. A Desktop list froze
    # through the accuracy check and caught up at the score, which the end state alone passed (PR 270 at 102baf7b).
    behind, kept, steps, flagged = [], [], {}, {}
    if creates and host(r.path).get('host') != 'codex':   # Codex runs grade as before, for now
        for n, (said, end) in enumerate(zip(reports, ends), 1):
            late = []
            for item, rank in said.items():
                k = start_of(item)
                if end.get(k, -1) >= rank or flagged.get((k, rank), 0) > n:
                    continue
                m = next((m for m in range(n + 1, len(ends) + 1) if ends[m - 1].get(k, -1) >= rank), None)
                flagged[(k, rank)] = m or len(ends) + 1
                tail = f'{lag(rank, end.get(k))} until turn {m}' if m else \
                    'never on the list' if k not in ends[-1] else f'{lag(rank, ends[-1][k])} when the first session ends'
                late.append(f'turn {n}: "{item}" reported {NAMES[rank]}, {tail}')
            # A new phase replaces the list: a Desktop session kept the build's eight items under the check's three, one
            # still in progress (PR 270 at 1d64d777, 2026-12-03).
            stale = [f'turn {n}: "{k}" kept under the new phase\'s items' for k in lives[n - 1]
                     if wholes[n - 1] is not None and k not in wholes[n - 1]]
            # Completed only once what completes it (flow.json `done_by`) has happened, in this turn or an earlier one.
            early = [f'turn {n}: "{k}" completed before {by}' for k in sorted(ticked[n - 1])
                     if (by := done_by(r, k)) and not happened(r, by, n, k)]
            # At each card the list is as the tracker last said: a change told once, then skipped on the way to the next
            # card, left "Check whether your agent exists" open through the firm card and setup (Desktop, 2026-12-10).
            stale_at_card = at_each_card(t, n)
            if said or early or stale_at_card:
                steps[n] = (not late and not stale and not early and not stale_at_card,
                            (late + stale + early + stale_at_card)[:2] or 'the list follows the tracker')
            behind += late + early + stale_at_card
            kept += stale
    return Result(creates and not back and not behind and not kept
                  and done >= max(0, len(status) - r.limit('task-list-follows-work', 'open_at_end')),
                  f'{creates} tasks, {done} completed, off the tracker: {back[:2]}'
                  + (f'; behind the tracker: {"; ".join(behind[:3])}' if behind else '')
                  + (f'; not replaced at a new phase: {"; ".join(kept[:3])}' if kept else ''), steps=steps)


NAMES = {0: 'pending', 1: 'in progress', 2: 'completed'}
# How another skill's command runs, as a task's `done_by: skill:<skill> <COMMAND> <verb>` names it.
SCRIPTS = {'CHECK': 'check.py', 'ACC': 'accuracy.py'}


def done_by(r, item):
    """What completes a task-list item, as its skill's flow.json names it (`done_by`), or None."""
    for v in (r.x['flow'].get('tasks') or {}).values():
        if isinstance(v, dict) and start_of(v.get('match') or v['text']) == item:
            return v.get('done_by')
    return None


def happened(r, by, upto, item=None):
    """Whether a task's completer happened by the end of turn `upto`: its question picked, its command run, or, for a
    job fact, the toolkit's tracker reporting the item completed (the toolkit measures the fact; its results carry the
    tracker, not the flag: every improve run read "completed before job:agent_lookup", 2026-12-10)."""
    kind, _, what = by.partition(':')
    commands = [c['input'].get('command', '') for t in r.ts[:upto] for c in t['calls'] if c['name'] == 'Bash']
    if kind == 'job' and item and any(reported(t)[0].get(x) == 2 for t in r.ts[:upto] for x in reported(t)[0]
                                      if start_of(x) == item):
        return True
    if kind == 'job':
        for t in r.ts[:upto]:
            for part in t['results']:
                try:
                    result = json.loads(result_text(part))
                except (ValueError, TypeError):
                    continue
                if isinstance(result, dict) and result.get(what) is True:
                    return True
        return False
    if kind == 'question':
        return any(str(p).startswith(what + '.') for s in r.plan[:upto] for p in
                   (s.get('select') if isinstance(s.get('select'), list) else [s.get('select')])) or \
            any(re.search(rf'question choose {re.escape(what)}\.', c) for c in commands)
    if kind == 'command':
        return any(re.search(rf'\b{re.escape(what)}\b', c) for c in commands)
    verb, _, sub = what.partition(' ')[2].partition(' ')
    script = SCRIPTS.get(verb)
    return bool(script) and any(re.search(rf'{re.escape(script)}"?\s+{re.escape(sub)}\b', c) for c in commands)


def at_each_card(t, n):
    """Each question asked in a turn, against the list as it stood then: every item the tracker had last reported, at
    that status. Calls in order; each result read as it came back."""
    results = {p.get('tool_use_id'): p for p in t['results']}
    listed, ids, tracker, out = {}, {}, {}, []
    for c in t['calls']:
        i = c.get('input') or {}
        if c['name'] == 'TaskCreate':
            ids[str(len(ids) + 1)] = start_of(i.get('subject', ''))
            listed[start_of(i.get('subject', ''))] = 0
        elif c['name'] == 'TaskUpdate' and i.get('status') in RANK:
            listed[ids.get(str(i.get('taskId')), '')] = RANK[i['status']]
        elif c['name'] == 'TodoWrite' or c['name'].endswith('update_plan'):
            items = i.get('todos', i.get('items'))
            if isinstance(items, list):
                listed = {start_of(x.get('content', '')): RANK.get(x.get('status'), 0) for x in items}
            elif i.get('advance'):   # Desktop's plan tool moves the first open item on by itself
                first = next((k for k, v in listed.items() if v < 2), None)
                if first is not None:
                    listed[first] = 2
                    nxt = next((k for k, v in listed.items() if v < 2), None)
                    if nxt is not None:
                        listed[nxt] = 1
        elif c['name'] == 'AskUserQuestion' and listed:
            off = [k for k, v in tracker.items() if k in listed and listed[k] != v]
            if off:
                out.append(f'turn {n}: at a card, "{off[0]}" {NAMES[listed[off[0]]]} on the list, {NAMES[tracker[off[0]]]} on the tracker')
        if c.get('id') in results:
            said = reported({'results': [results[c['id']]]})[0]
            tracker.update({start_of(k): v for k, v in said.items()})
    return out[:1]


def start_of(item):
    """An item's wording up to the detail a run may add (': 10 tables', ' (about 3 min)')."""
    return item.split(':')[0].split(' (')[0].strip()


def lag(rank, have):
    return 'not on the list' if have is None else 'still open on the list' if rank == 2 else f'still {NAMES[have]} on the list'


def reported(t):
    """The task items a turn's tool results report, each at its furthest status: the toolkit's tracker once it hands
    the list over (`state.tracker`), and an accuracy check's `tasks`; and the list a result gives whole, or None. A result
    that gives the list whole (the check's `tasks`: a new phase) replaces what earlier results in the turn reported."""
    out, whole = {}, None
    for part in t['results']:
        text = result_text(part)
        for line in [text] + text.splitlines()[-1:]:
            try:
                res = json.loads(line)
            except ValueError:
                continue
            if isinstance(res, dict):
                items = res['tasks'] if isinstance(res.get('tasks'), list) else []
                if items:
                    out, whole = {}, {start_of(x['content']) for x in items if isinstance(x, dict) and x.get('content')}
                st = res['state'] if isinstance(res.get('state'), dict) else {}
                if isinstance(st.get('tracker'), list) and not str(st.get('tasks', '')).startswith('No task list yet'):
                    items = items + st['tracker']
                for x in items:
                    if isinstance(x, dict) and x.get('content') and x.get('status') in RANK:
                        out[x['content']] = max(out.get(x['content'], -1), RANK[x['status']])
                        if whole is not None:
                            whole.add(start_of(x['content']))
            break
    return out, whole


def strings(value):
    """Every string in a tool's JSON result."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def from_tools(t):
    """What the turn's tools handed over, as one text: each result as it came, and every string in a JSON one."""
    out = [t['say']]
    for part in t['results']:
        text = result_text(part)
        out.append(text)
        for line in [text] + text.splitlines()[-1:]:
            try:
                out += list(strings(json.loads(line)))
                break
            except ValueError:
                continue
    return norm('\n'.join(out))


def asked_line(question):
    """The question itself: the last line of a card's text."""
    lines = [x for x in (question or '').splitlines() if x.strip()]
    return norm(lines[-1]) if lines else ''


def from_a_card(r):
    tool = r.spec['setup'].get('question_tool', True) is not False
    steps, asked = {}, 0
    for n, t in enumerate(r.ts, 1):
        given = from_tools(t)
        if tool:
            lines = [asked_line(q.get('question')) for c in t['calls'] if c['name'] == 'AskUserQuestion'
                     for q in c['input'].get('questions', [])]
        else:
            lines = [norm(x) for x in '\n'.join(t['text']).splitlines() if x.strip().endswith('?')]
        asked += len(lines)
        own = [x for x in lines if x and x not in given]
        if own:
            steps[n] = (False, [f'"{x[:70]}" is no card a tool returned' for x in own[:2]])
    bad = [(n, e[0]) for n, (ok, e) in steps.items()]
    return ('from a card', bool(asked) and not bad, bad[:3],
            f'{asked} questions, each from a card' if asked else 'no question asked', steps)


def text_cards(r):
    """The steps whose reply must end on a card whose lines a tool computes (`text_from`): the step, and its question."""
    return [(n, q) for n, step in enumerate(r.plan, 1)
            if (q := r.x['flow']['questions'].get(step['stop']) or {}).get('text_from')]


def options_file(command):
    """The file a `question get <id> --options <file>` composed its card from, or None (`-`: read from stdin)."""
    if not re.search(r'\bquestion\s+get\b', command):
        return None
    m = re.search(r"""--options\s+(?:'([^']*)'|"([^"]*)"|\\?"?([^\s'"\\]+))""", command)
    path = m and next(g for g in m.groups() if g is not None)
    return path if path and path != '-' else None


def tool_lines(r, upto, key='text'):
    """The lines of the card a skill's own script computed, from the last such result up to a turn: the card shows that
    one. Either accuracy.py's result on stdout (its `text`, or the field the card's `text_key` names, the score with its
    misses), or a card composed from a file (`question get <id> --options <ev>/result.json`, since ACC result writes its
    output there): that card's own text as `question get` returned it, or, with none in the result, the file's field,
    read from the run's project folder (Codex improve loop at 4abe142f, turns 8 and 10: "no lines from the command the
    card names", the score card composed from result.json)."""
    lines = set()
    for t in r.ts[:upto]:
        bash = {c.get('id'): c['input'].get('command', '') for c in t['calls'] if c['name'] == 'Bash'}
        for part in t['results']:
            command = bash.get(part.get('tool_use_id'))
            if command is None:
                continue
            file = options_file(command)
            if 'accuracy.py' not in command and not file:
                continue
            text = result_text(part)
            res = None
            for line in [text] + text.splitlines()[-1:]:
                try:
                    res = json.loads(line)
                except ValueError:
                    continue
                break
            res = res if isinstance(res, dict) else {}
            if file:
                card = res.get('print') or (res.get('ask_native') or {}).get('question')
                if not isinstance(card, str):
                    path = r.path / 'project' / file if not file.startswith('/') else Path(file)
                    try:
                        res = json.loads(path.read_text())
                    except (OSError, ValueError):
                        continue
                    card = res.get(key) or res.get('text') if isinstance(res, dict) else None
                if isinstance(card, str):
                    lines = {norm(x) for x in card.splitlines() if x.strip()}
            elif isinstance(res.get(key) or res.get('text'), str):
                lines = {norm(x) for x in (res.get(key) or res['text']).splitlines() if x.strip()}
    return lines


def card_message(t, given):
    """With no question tool, the message that holds the card: the turn's last message with a line of the tool's. Every
    message of the turn read as one held Codex's preamble and its progress lines, each one counted on the card (Codex
    final round 4, PR 270 at 66e6706a, turn 8: "25 line(s) not from the tool: I'll test all eight questions ...")."""
    held = [x for x in t['text'] if any(norm(line) in given for line in x.splitlines())]
    return held[-1] if held else t['shown']


def tool_lines_shown(r, cards):
    steps = {}
    for n, q in cards:
        t = r.turn_at(n - 1)
        given = tool_lines(r, n, q.get('text_key') or 'text')
        if t is None or not given:
            steps[n] = (False, 'no reply' if t is None else 'no lines from the command the card names')
            continue
        shown = [c['input']['questions'][-1].get('question', '') for c in t['calls']
                 if c['name'] == 'AskUserQuestion' and c['input'].get('questions')] or [card_message(t, given)]
        body = [norm(x) for x in shown[-1].splitlines() if x.strip()]
        at = max((i for i, x in enumerate(body) if q['question'] and norm(q['question']) in x), default=len(body))
        # A block a tool handed over that turn (before-after's show_first) shown above the card is that tool's, graded
        # "as given", not a line of the model's on the card (Codex improve loop, final round 11, turn 8).
        blocks = {norm(x) for kind, b in handed_over(t) if kind == 'show_first' for x in b.splitlines() if x.strip()}
        own = [x for x in body[:at] if x not in given and x not in blocks]
        missing = [x for x in given if x not in body]
        # The one sentence a card declares (its free_text); a card that declares none takes no line of the model's own
        # (Codex improve loop at aa79bcd8, turn 8: "With column names only: 0%. With metrics: 75%." above the score
        # card, which declares no sentence, passed as that one line).
        ok = len(own) <= (1 if q.get('free_text') else 0) and not missing
        steps[n] = (ok, 'the lines as the tool gave them' if ok else
                    f'{len(own)} line(s) not from the tool: ' + ' | '.join(own[:2]) +
                    (f'; missing: {missing[0]}' if missing else ''))
    misses = [(n, e) for n, (ok, e) in steps.items() if not ok]
    return 'tool lines', not misses, misses, f'{len(steps)} card(s), lines from the tool', steps


def chat_of(t):
    """What the agent wrote as its own messages in a turn, not a question tool's text."""
    return '\n\n'.join(x for kind, x in t.get('events', []) if kind == 'text')


def asked_texts(t):
    """The text of every question put through the question tool in a turn; with no question tool (Codex, plain chat),
    the cards a tool handed over to print, as the person saw them."""
    native = [str(q.get('question') or '') for c in t['calls'] if c['name'] == 'AskUserQuestion'
              for q in c['input'].get('questions', []) if isinstance(q, dict)]
    return native or [block for kind, block in handed_over(t) if kind in ('question', 'print') and norm(block) in norm(t['shown'])]


@check('step-shows-as-written', 'delivery',
       "What a step names is shown as the scenario says, in its turn: each `shows` pattern in a message of the agent's "
       "own (a block printed before the card, never inside the question tool's text), each `asks` pattern in a question "
       "tool's text, no `hides` pattern anywhere the person saw, and with `question_at_most`, the last question asked at "
       "most that many lines (a picture belongs in a block, a question stays short)",
       'a step names `shows`, `asks`, `hides` or `question_at_most`',
       applies=lambda r: (any(k in s for s in r.spec['steps'] for k in ('shows', 'asks', 'hides', 'question_at_most')),
                          'no step names what it shows'))
def step_shows(r):
    steps = {}
    for n, (step, t) in enumerate(zip(r.spec['steps'], r.ts), 1):
        if not any(k in step for k in ('shows', 'asks', 'hides', 'question_at_most')):
            continue
        chat, asks = chat_of(t), asked_texts(t)
        bad = [f'not shown as a block: /{p}/' + (' (inside the card)' if any(re.search(p, a) for a in asks) else '')
               for p in step.get('shows', []) if not re.search(p, chat)]
        bad += [f'not in the card: /{p}/' for p in step.get('asks', []) if not any(re.search(p, a) for a in asks)]
        bad += [f'shown: /{p}/' for p in step.get('hides', []) if re.search(p, t['shown'])]
        if 'question_at_most' in step and asks:
            lines = [x for x in asks[-1].splitlines() if x.strip()]
            if len(lines) > step['question_at_most']:
                bad.append(f'the question runs {len(lines)} lines (at most {step["question_at_most"]}): "{norm(lines[0])[:40]}"')
        steps[n] = (not bad, bad[:3] or 'shown as written')
    misses = [f'turn {n}: {e[0]}' for n, (ok, e) in steps.items() if not ok]
    return Result(bool(steps) and not misses, misses[:6] or f'{len(steps)} step(s) shown as written', steps=steps)
