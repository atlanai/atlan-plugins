"""What a scenario's steps expect, read from what the plugin ships, never copied into the scenario: each question's
wording and options from the skills' flow.json files, the firm, welcome, counts and time promise from the sample (or
`setup.expect` for a journey on the person's own data), the end state from the selections.

A step is `say` (the person's own words) or `select`, which takes one of these forms:

- `<question id>.<option id>` (or a list of them, several picks on one card): an option in a flow.json; the runner
  sends its label, as a question tool would;
- `{label: <words>}`: the option whose label starts with those words on the card asked, else the words as typed (a
  card a skill composes, on an arm with no flow for it);
- `{nth: <n>}`: the n-th option on the card asked (a dashboard or use case the person's data decides);
- `{<question text>: <label>, ...}`: a card of several questions, each answered by its text.

`expect` is the stop the reply must end on, in one of these forms (the card-grading table of PR #275):

- `<question id>`: a question in a flow.json, graded on its wording and options;
- `end`: the reply ends the turn with no question; `interrupted`: the runner ended the session mid-step
  (`setup.interrupt`);
- **T** `{id, text}`: a question the arm words this way, matched on its text (one line or a list; the last is the
  question);
- **C** `{card, main}`: a card a command composes, shown when the run calls `question get|choose <card>...` or the
  older helper command `main` (a regex);
- **F** `{card, from}`: a card only the flow has, from commit `from` on: `n/a` before it, graded as a flow question
  at and after it.

A dict form may add `answer: true`: the reply answers a data question (the numbers checks read it).

On a card a command composes (`options_from: given`), the label is read from the card the agent asked: the option
whose label starts with the flow option's `match`, or for the option with none (one per fix), the first other option;
here, before the run, it is that `match` or the flow option's `label`, a prefix of the live one.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

END = 'end'                  # the reply ends the turn without asking a question
INTERRUPTED = 'interrupted'  # the runner ended the session mid-step (setup.interrupt)
# This repository's plugins: an arm's labels fall back to them only when the arm ships no flow for the skill.
REPO_PLUGINS = Path(__file__).resolve().parents[4] / 'plugins'
SKILLS = Path('atlanai-analytics') / 'skills'
# Cards that belong to no skill's flow (the toolkit's own: change confirm, pause, which root to resume).
TOOLKIT_CARDS = SKILLS / 'analytics-toolkit' / 'assets' / 'cards.json'
NO_FLOW = {'questions': {}, 'stages': {'stages': []}, 'tasks': {}}


def labelled_from(spec: dict, plugins: Path) -> tuple[Path, str | None]:
    """Where an arm's labels and expectations are read: its own plugins, or, when they ship no flow.json for the skill
    (a before arm from a commit that predates the flow), this repository's, with a note saying so. A skill that has no
    flow in either is read from the arm: its steps use the T and C forms, which need none."""
    if (Path(plugins) / SKILLS / spec['skill'] / 'flow.json').is_file():
        return Path(plugins), None
    if not (REPO_PLUGINS / SKILLS / spec['skill'] / 'flow.json').is_file():
        return Path(plugins), None
    return REPO_PLUGINS, (f"the plugins under test ship no {spec['skill']}/flow.json: steps are labelled and graded from "
                          "this repository's plugins")


# A question's text that holds the sample's welcome, as the skill's flow.json writes it.
WELCOME = re.compile(r'\{(?:sample|facts)\.welcome\}')


def fill(text, ctx):
    """{name} from ctx, and {sample.<field>} or {facts.<field>} (dotted) from the scenario's sample, a list as its
    lines, as the toolkit fills them."""
    def value(m):
        key = m.group(1)
        if not key.startswith(('sample.', 'facts.')):
            return str(ctx.get(key, m.group(0)))
        found = ctx.get('_sample')
        for part in key.split('.')[1:]:
            found = found.get(part) if isinstance(found, dict) else None
        if found is None:
            return m.group(0)
        return '\n'.join(str(x) for x in found) if isinstance(found, list) else str(found)
    return re.sub(r'\{(\w+(?:\.\w+)*)\}', value, text)


def flows(plugins: Path) -> dict:
    """Every skill's flow.json, by skill, and the toolkit's own cards: a step can stop on a card of a skill the one
    under test calls."""
    out = {}
    for path in sorted((Path(plugins) / SKILLS).glob('*/flow.json')):
        try:
            out[path.parent.name] = json.loads(path.read_text())
        except ValueError:
            continue
    cards = Path(plugins) / TOOLKIT_CARDS
    if cards.is_file():
        try:
            out['analytics-toolkit'] = {'questions': json.loads(cards.read_text()).get('questions') or {}}
        except ValueError:
            pass
    return out


def picker(q: dict) -> bool:
    """A question whose options are the samples: `options_from: samples`, or `given` composed by `sample list`."""
    return q.get('options_from') == 'samples' or (q.get('options_from') == 'given'
                                                  and str(q.get('composed_from', '')).startswith('sample list'))


def shipped(spec: dict, plugins: Path) -> dict:
    """The skill's flow (or none), every flow's questions, its samples in picker order, and the scenario's sample."""
    plugins = Path(plugins)
    skill = plugins / SKILLS / spec['skill']
    every = flows(plugins)
    flow = every.get(spec['skill']) or NO_FLOW
    demo = plugins / SKILLS / 'analytics-demo' / 'assets'
    samples = sorted((json.loads(p.read_text()) | {'_id': p.parent.name}
                      for p in list((skill / 'assets').glob('*/demo.json')) or list(demo.glob('*/demo.json'))),
                     key=lambda m: (m.get('picker') or {}).get('order', 99))
    sid = spec['setup'].get('sample')
    sample = next((m for m in samples if m['_id'] == sid), None) if sid else None
    if sid and sample is None:
        raise ValueError(f'setup.sample {sid}: no such sample')
    questions = {qid: q for f in every.values() for qid, q in (f.get('questions') or {}).items() if isinstance(q, dict)}
    questions.update(flow['questions'])
    return {'skill': skill, 'flow': flow, 'flows': every, 'questions': questions, 'samples': samples, 'sample': sample,
            'ctx': {'_sample': sample or {}}}


def option(ship: dict, select) -> dict:
    """The option a `select` names: `<question id>.<option id>`, from the flows or, for a picker, the samples. A list
    (several picks on one card) is its first. A dict form has no option in a flow: its label is what is known before
    the run (the words for `label`, nothing for `nth` or a card of several questions)."""
    select = select[0] if isinstance(select, list) else select
    if isinstance(select, dict):
        if 'label' in select:
            return {'id': None, 'label': str(select['label']), 'match': str(select['label']), 'question': None}
        if 'nth' in select:
            return {'id': None, 'label': None, 'nth': int(select['nth']), 'question': None}
        return {'id': None, 'label': str(next(iter(select.values()))), 'answers': dict(select), 'question': None}
    qid, _, oid = select.rpartition('.')
    q = ship['questions'].get(qid)
    if q is None:
        raise ValueError(f'select {select}: no question {qid} in any flow.json')
    if picker(q):
        m = next((m for m in ship['samples'] if m['_id'] == oid and m.get('picker')), None)
        if m:
            return {'id': oid, 'label': m['picker']['label'], 'match': m['picker']['label'], 'question': qid}
    o = next((o for o in (q.get('options') or []) + q.get('extra_options', []) if isinstance(o, dict) and o['id'] == oid), None)
    if o is None:
        raise ValueError(f'select {select}: {qid} has no option {oid}')
    return {**o, 'label': fill(o.get('label') or o.get('match') or o['id'], ship['ctx']), 'question': qid}


def sent(spec: dict, plugins: Path) -> list:
    """What each step sends, as the transcript shows it: its words, or the label of the option it selects (the first
    answer of a card of several questions). None where only the card asked decides it (`nth`): the run records what
    it sent (turn<N>.json `sent`)."""
    ship = shipped(spec, plugins)
    return [step['say'] if 'say' in step else option(ship, step['select'])['label'] for step in spec['steps']]


def message(select, text: str = '') -> str | None:
    """What a person types for a dict `select` in a plain chat: the label, each answer of a card of several questions
    joined, or the n-th option read off the card the agent wrote (`text`)."""
    if not isinstance(select, dict):
        return None
    if 'label' in select:
        return str(select['label'])
    if 'nth' in select:
        found = options_in(text)
        n = int(select['nth'])
        return found[n - 1] if 0 < n <= len(found) else f'The {ORDINAL[n - 1] if 0 < n <= len(ORDINAL) else str(n) + "th"} one'
    return ', '.join(str(v) for v in select.values())


ORDINAL = ('first', 'second', 'third', 'fourth', 'fifth')
# An option a plain chat lists: a line that starts with its label, bare, bulleted, numbered or bold, then a colon.
OPTION_LINE = re.compile(r'^\s*(?:[-*•]\s+|\d+[.)]\s+)?\**([^:*\n?]{2,80}?)\**\s*:\s+\S')


def options_in(text: str) -> list[str]:
    """The options a plain-chat card lists, in order, from its last block of option lines."""
    blocks, current = [], []
    for line in (text or '').splitlines():
        m = OPTION_LINE.match(line)
        if m:
            current.append(m.group(1).strip().replace(' (Recommended)', ''))
        elif line.strip() and current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks[-1] if blocks else []


def flags_set(ship: dict, select) -> set:
    """The job flags a selection sets: its option's effect, and the effect of a hidden option its move says to
    choose once the work is done (the dashboard option, then `question choose <q>.dashboard_built`). A `job.flag`
    effect sets the job flag its option names in `flag`."""
    o = option(ship, select)
    if o.get('question') is None:
        return set()
    picked = [o]
    for named in re.findall(r'question choose ([\w.-]+)', str((o.get('leads_to') or {}).get('say', ''))):
        try:
            picked.append(option(ship, named.rstrip('.')))
        except ValueError:
            pass
    return {p['flag'] for p in picked if p.get('effect') == 'job.flag' and p.get('flag')}


def shown(o: dict, flags: set) -> bool:
    """Whether an option is on offer, given the job flags set so far."""
    if o.get('hidden'):
        return False
    when = o.get('show_when', '')
    if when.lstrip('!').startswith('job:'):
        return (when.lstrip('!')[4:] in flags) != when.startswith('!')
    return True


# A move that builds the metrics: the demo's engine step, metrics-generation's build, or a skill move to it.
BUILDS = re.compile(r'^(metrics step|metric build|metrics build)\b')


def builds(move: dict) -> bool:
    move = move or {}
    return bool(BUILDS.match(str(move.get('run', '')))) or (move.get('kind') == 'skill' and move.get('run') == 'metrics-generation')


def first_value_at(flow: dict, spec: dict | None = None) -> str | None:
    """The first question after the build: `setup.expect.first_value_at` when the scenario names it (a journey whose
    arm may ship no flow), else the stage after the one whose move builds the metrics."""
    named = ((spec or {}).get('setup', {}).get('expect') or {}).get('first_value_at')
    if named:
        return named
    stages = flow['stages']['stages']
    for i, st in enumerate(stages):
        if builds(st.get('next')):
            return next((q for later in stages[i + 1:] for q in later.get('questions', [])), None)
    return None


def promise_minutes(sample: dict | None, spec: dict | None = None) -> int | None:
    """`setup.expect.promise_minutes`, else the picker's promise, "About 15 to 20 minutes": its upper end."""
    named = ((spec or {}).get('setup', {}).get('expect') or {}).get('promise_minutes')
    if named:
        return int(named)
    m = re.search(r'About (\d+)(?: to (\d+))? minutes', ((sample or {}).get('picker') or {}).get('description', ''))
    return int(m.group(2) or m.group(1)) if m else None


def stop_id(expect) -> str:
    """A step's stop by name: the question id, `end`, or a dict form's id, card or text."""
    if isinstance(expect, dict):
        return str(expect.get('card') or expect.get('id') or expect.get('text'))
    return str(expect)


def stop_kind(expect) -> str:
    """The card-grading form of a stop: flow, end, interrupted, T, C or F."""
    if not isinstance(expect, dict):
        return expect if expect in (END, INTERRUPTED) else 'flow'
    if 'from' in expect:
        return 'F'
    if 'card' in expect:
        return 'C'
    return 'T'


def keeps(label: str) -> str | None:
    """Where a save card's label keeps the work, for a label select: this machine or Atlan."""
    if re.search(r'(?i)\bon this machine\b|\blocally\b', label or ''):
        return 'local'
    if re.search(r'(?i)\bAtlan Trident\b|\bsave (it |them )?to Atlan\b', label or ''):
        return 'atlan'
    return None


def flow_stop(ship: dict, qid: str, flags: set, welcome: list) -> dict:
    """What a flow question shows: its wording and options after the flags set so far, or that a command composes it."""
    questions, ctx, samples = ship['questions'], ship['ctx'], ship['samples']
    q = questions.get(qid)
    if q is None:
        return {'missing': f'no card {qid} in the arm\'s flows'}
    if 'composed_by' in q or (q.get('options_from') == 'given' and not picker(q)):
        return {'composed': (q.get('composed_by') or {}).get('kind') or 'given'}
    options = []
    if picker(q):
        options += [f"{m['picker']['label']}: {m['picker']['description']}" for m in samples if m.get('picker')]
    for o in (q.get('options') or []) + q.get('extra_options', []):
        if not isinstance(o, dict) or not shown(o, flags):
            continue
        label = fill(o['label'], ctx)
        if q.get('mark_default', True) and not q.get('options_from') and o['id'] == q.get('default'):
            label += ' (Recommended)'
        options.append(f"{label}: {fill(o.get('description', ''), ctx)}")
    text = q.get('text', [])
    text = text if isinstance(text, list) else [text]
    if any(WELCOME.search(line or '') for line in text):
        text = welcome[:1]
    else:
        text = [fill(line, ctx) for line in text if line and '{free_text}' not in line]
    # Options a question tool leaves out when there are more than it shows (the flow's overflow).
    left_out = [fill(o['label'], ctx) for o in (q.get('options') or []) if isinstance(o, dict) and o['id'] in q.get('overflow', [])] \
        if q.get('max_native_options') and len(options) > q['max_native_options'] else []
    return {'question': fill(q['question'], ctx) if q.get('question') else None, 'options': options, 'text': text,
            'overflow': left_out}


def expand(spec: dict, plugins: Path, at: int = 0) -> dict:
    """Each step's stop as the arm should show it, and what the journey should leave. `at` is the arm's commit in
    PR #275 (0 for main and commit 0): an F stop before its commit is pending, not graded."""
    ship = shipped(spec, plugins)
    flow, sample, questions = ship['flow'], ship['sample'], ship['questions']
    named = spec['setup'].get('expect') or {}
    welcome = [line.strip() for line in (sample or {}).get('welcome', []) if line.strip()]
    stops, plan, flags = {}, [], set()
    for step, words in zip(spec['steps'], sent(spec, plugins)):
        if 'select' in step:
            for each in step['select'] if isinstance(step['select'], list) else [step['select']]:
                flags |= flags_set(ship, each)
        expect, kind = step['expect'], stop_kind(step['expect'])
        qid = stop_id(expect)
        after = qid == flow['stages'].get('after_answer') or (isinstance(expect, dict) and bool(expect.get('answer')))
        plan.append({**step, 'say': words, 'stop': qid, 'form': kind, 'flags': sorted(flags), 'after_answer': after})
        if kind == END:
            expected = {'end': True}
        elif kind == INTERRUPTED:
            expected = {'interrupted': True}
        elif kind == 'T':
            texts = expect['text'] if isinstance(expect['text'], list) else [expect['text']]
            expected = {'question': texts[-1], 'options': [], 'text': texts[:-1], 'overflow': []}
        elif kind == 'C':
            expected = {'composed': 'card', 'card': expect['card'], 'main': expect.get('main')}
        elif kind == 'F' and at < int(expect['from']):
            expected = {'pending': int(expect['from'])}
        else:
            expected = flow_stop(ship, expect['card'] if kind == 'F' else qid, flags, welcome)
        stops[qid] = plan[-1]['expected'] = expected
    picked = [(n, step, option(ship, step['select'])) for n, step in enumerate(spec['steps']) if 'select' in step]
    # A pick of a fix: an option with no `match` on a multiple-choice card a command composes (one option per fix).
    fixes = [n for n, _, o in picked if o.get('question') and not o.get('match')
             and questions[o['question']].get('multiple')]
    kept = [('local' if o.get('effect') == 'storage.keep_local' else 'atlan') for _, _, o in picked
            if o.get('effect') == 'storage.keep_local' or o.get('id') == 'atlan']
    kept += [keeps(o['label']) for _, step, o in picked if isinstance(step['select'], dict) and 'label' in step['select']
             and keeps(o['label'])]
    count = re.search(r'(\d[\d,]*) past queries', ' '.join(welcome))
    return {
        'turns': plan, 'stops': stops, 'welcome': welcome, 'flow': flow, 'flows': ship['flows'], 'questions': questions,
        'first_value_at': first_value_at(flow, spec), 'promise_minutes': promise_minutes(sample, spec),
        'tasks': [v.get('match') or v['text'].split(':')[0] for k, v in (flow.get('tasks') or {}).items() if not k.startswith('_')],
        'outcome': {'kept': kept[0] if kept else None,
                    'metrics': named.get('metrics_at_least') or (sample or {}).get('dashboard_metrics') or 1,
                    'fix_at': fixes[0] if fixes else None},
        'copy': {'firm': ((sample or {}).get('facts') or {}).get('firm'),
                 'counts_agree': {'past_queries': int(count.group(1).replace(',', ''))} if count else {}},
    }


def strip_recommended(label: str) -> str:
    return (label or '').replace(' (Recommended)', '').strip()


def live_labels(ship: dict, select, asked: list[dict]) -> str:
    """What a select answers on the card the agent asked: each picked option's label as shown, joined as a question
    tool joins several picks. An option of a composed card is read from the card itself (see the module's note); a
    `label` select is the option starting with its words, else its words; an `nth` select is that option."""
    shown_labels = [a.get('label', '') for a in asked]
    if isinstance(select, dict):
        if 'nth' in select:
            n = int(select['nth'])
            return shown_labels[n - 1] if 0 < n <= len(shown_labels) else message(select, '')
        if 'label' in select:
            want = str(select['label']).lower()
            return next((x for x in shown_labels if strip_recommended(x).lower().startswith(want)),
                        next((x for x in shown_labels if want in x.lower()), str(select['label'])))
        return message(select)
    picked = []
    for each in select if isinstance(select, list) else [select]:
        o = option(ship, each)
        q = ship['questions'][o['question']]
        label = o['label']
        if q.get('options_from') == 'given' or 'composed_by' in q or picker(q):
            others = [x['match'] for x in q.get('options') or [] if isinstance(x, dict) and x.get('match')]
            if o.get('match'):
                label = next((x for x in shown_labels if x.startswith(o['match'])), label)
            else:
                label = next((x for x in shown_labels if x not in picked and not any(x.startswith(m) for m in others)), label)
        picked.append(label)
    return ', '.join(picked)


def answers(select, questions: list[dict]) -> dict | None:
    """A card of several questions answered by their text (`{<question text>: <label>}`): each asked question's
    answer, the option whose label starts with the given words, else the words. None for any other select."""
    if not isinstance(select, dict) or 'label' in select or 'nth' in select:
        return None
    out = {}
    for q in questions:
        text = q.get('question', '')
        want = next((v for k, v in select.items() if str(k).lower() in text.lower()), next(iter(select.values())))
        labels = [o.get('label', '') for o in q.get('options', [])]
        out[text] = next((x for x in labels if strip_recommended(x).lower().startswith(str(want).lower())), str(want))
    return out
