"""What a scenario's steps expect, read from what the plugin ships, never copied into the scenario: each question's
wording and options from the skill's flow.json, the firm, welcome, counts and time promise from the sample, the
end state from the selections.

A step is `say` (the person's own words) or `select` (an option, by its id in flow.json: the runner sends the
option's label, as a question tool would; a list picks several on a multiple-choice card; `every: true` picks every option of
its kind the card offers, each fix), with `expect`, the
question its reply must end on, or `end`: the reply ends the turn with no question (a score that waits for a typed
reply). On a card a command composes (`options_from: given`), the label is read from the card the agent asked: the
option whose label starts with the flow option's `match`, or for the option with none (one per fix), the first
other option; here, before the run, it is that `match` or the flow option's `label`, a prefix of the live one.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

END = 'end'   # an `expect` that is no question: the reply ends the turn without asking one
# A select of a suggested question on a card its helper composes (`demo.ask.ready.1`: the first question the card
# suggests, built from a dashboard tile or a saved query). Its words are known only once the card is asked: before the
# run a step sends this stand-in, and the runner sends the card's own words.
SUGGESTED = 'suggested question '
# This repository's plugins: an arm's labels fall back to them only when the arm ships no flow for the skill.
REPO_PLUGINS = Path(__file__).resolve().parents[4] / 'plugins'


def labelled_from(spec: dict, plugins: Path) -> tuple[Path, str | None]:
    """Where an arm's labels and expectations are read: its own plugins, or, when they ship no flow.json for the skill
    (a before arm from a commit that predates the flow), this repository's, with a note saying so."""
    if (Path(plugins) / 'atlanai-analytics' / 'skills' / spec['skill'] / 'flow.json').is_file():
        return Path(plugins), None
    return REPO_PLUGINS, (f"the plugins under test ship no {spec['skill']}/flow.json: steps are labelled and graded from "
                          "this repository's plugins")


# A question's text that holds the sample's welcome, as the skill's flow.json writes it.
WELCOME = '{sample.welcome}'


def fill(text, ctx):
    """{name} from ctx, and {sample.<field>} (dotted) from the scenario's sample, a list as its lines, as the toolkit
    fills them."""
    def value(m):
        key = m.group(1)
        if not key.startswith('sample.'):
            return str(ctx.get(key, m.group(0)))
        found = ctx.get('_sample')
        for part in key.split('.')[1:]:
            found = found.get(part) if isinstance(found, dict) else None
        if found is None:
            return m.group(0)
        return '\n'.join(str(x) for x in found) if isinstance(found, list) else str(found)
    return re.sub(r'\{(\w+(?:\.\w+)*)\}', value, text)


def shipped(spec: dict, plugins: Path) -> dict:
    """The skill's flow, its samples in picker order, and the scenario's sample."""
    skill = plugins / 'atlanai-analytics' / 'skills' / spec['skill']
    flow = json.loads((skill / 'flow.json').read_text())
    samples = sorted((json.loads(p.read_text()) | {'_id': p.parent.name} for p in (skill / 'assets').glob('*/demo.json')),
                     key=lambda m: (m.get('picker') or {}).get('order', 99))
    sample = next(m for m in samples if m['_id'] == spec['setup']['sample'])
    return {'skill': skill, 'flow': flow, 'samples': samples, 'sample': sample,
            'ctx': {'_sample': sample}}


def option(ship: dict, select) -> dict:
    """The option a `select` names: `<question id>.<option id>`, from the flow or, for a picker, the samples. A list
    (several picks on one card) is its first."""
    select = select[0] if isinstance(select, list) else select
    qid, _, oid = select.rpartition('.')
    q = ship['flow']['questions'].get(qid)
    if q is None:
        raise ValueError(f'select {select}: no question {qid} in flow.json')
    if q.get('options_from') == 'samples':
        m = next((m for m in ship['samples'] if m['_id'] == oid and m.get('picker')), None)
        if m:
            return {'id': oid, 'label': m['picker']['label'], 'question': qid}
    if 'composed_by' in q and oid.isdigit() and int(oid) > 0:   # the card's n-th suggested question
        return {'id': oid, 'label': SUGGESTED + oid, 'question': qid, 'suggested': int(oid)}
    o = next((o for o in (q.get('options') or []) + q.get('extra_options', []) if isinstance(o, dict) and o['id'] == oid), None)
    if o is None:
        raise ValueError(f'select {select}: {qid} has no option {oid}')
    return {**o, 'label': fill(o.get('label') or o.get('match') or o['id'], ship['ctx']), 'question': qid}


def sent(spec: dict, plugins: Path) -> list[str]:
    """What each step sends: its words, or the label of the option it selects."""
    ship = shipped(spec, plugins)
    return [step['say'] if 'say' in step else option(ship, step['select'])['label'] for step in spec['steps']]


def flags_set(ship: dict, select: str) -> set:
    """The job flags a selection sets: its option's effect, and the effect of a hidden option its move says to
    choose once the work is done (the dashboard option, then `question choose <q>.dashboard_built`). A `job.flag`
    effect sets the job flag its option names in `flag`."""
    o = option(ship, select)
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


def first_value_at(flow: dict) -> str | None:
    """The first question after the build: the stage after the one whose move runs the metrics engine."""
    stages = flow['stages']['stages']
    for i, st in enumerate(stages):
        if str((st.get('does') or {}).get('run', '')).startswith('metrics step'):
            return next((q for later in stages[i + 1:] for q in later.get('questions', [])), None)
    return None


def promise_minutes(sample: dict) -> int | None:
    """The picker's promise, "About 15 to 20 minutes": its upper end."""
    m = re.search(r'About (\d+)(?: to (\d+))? minutes', (sample.get('picker') or {}).get('description', ''))
    return int(m.group(2) or m.group(1)) if m else None


def expand(spec: dict, plugins: Path) -> dict:
    ship = shipped(spec, plugins)
    flow, sample, ctx, samples = ship['flow'], ship['sample'], ship['ctx'], ship['samples']
    questions = flow['questions']
    welcome = [line.strip() for line in sample['welcome'] if line.strip()]
    stops, plan, flags = {}, [], set()
    for step, words in zip(spec['steps'], sent(spec, plugins)):
        if 'select' in step:
            for each in step['select'] if isinstance(step['select'], list) else [step['select']]:
                flags |= flags_set(ship, each)
        qid = step['expect']
        plan.append({**step, 'say': words, 'stop': qid, 'flags': sorted(flags)})
        if qid == END:
            stops[qid] = plan[-1]['expected'] = {'end': True}
            continue
        q = questions[qid]
        if q.get('typed') and q.get('text_from') and not any(not o.get('hidden') for o in q.get('options') or []):
            # A printed card that takes their words (the score with its misses): the toolkit hands it over, no question
            stops[qid] = plan[-1]['expected'] = {'printed': True}
            continue
        if 'composed_by' in q or q.get('options_from') == 'given':   # its options come from a command, not the flow
            stops[qid] = plan[-1]['expected'] = {'composed': (q.get('composed_by') or {}).get('kind') or 'given'}
            continue
        options = []
        if q.get('options_from') == 'samples':
            # As the toolkit offers them (source.on_offer): a card that describes samples by a block (the improve card,
            # `describe_with: improve`) leaves out a sample whose block says it is not available, and reads its
            # description from that block (live-8, 2026-12-10: Ticketfuddle was expected on the improve card).
            by = q.get('describe_with')
            options += [f"{m['picker']['label']}: {(m.get(by) or {}).get('description') if by else m['picker']['description']}"
                        for m in samples if m.get('picker') and not (by and (m.get(by) or {}).get('available') is False)]
        for o in (q.get('options') or []) + q.get('extra_options', []):
            if not shown(o, flags):
                continue
            label = fill(o['label'], ctx)
            if q.get('mark_default', True) and not q.get('options_from') and o['id'] == q.get('default'):
                label += ' (Recommended)'
            options.append(f"{label}: {fill(o['description'], ctx)}")
        text = q.get('text', [])
        text = text if isinstance(text, list) else [text]
        if any(WELCOME in line for line in text):
            text = welcome[:1]
        else:
            text = [fill(line, ctx) for line in text if line and '{free_text}' not in line and '{given}' not in line]
        # Options a question tool leaves out when there are more than it shows (the flow's overflow).
        left_out = [fill(o['label'], ctx) for o in (q.get('options') or []) if isinstance(o, dict) and o['id'] in q.get('overflow', [])] \
            if q.get('max_native_options') and len(options) > q['max_native_options'] else []
        # On the step itself: one question can offer different options at different steps (job flags).
        stops[qid] = plan[-1]['expected'] = {'question': q.get('question') or None, 'options': options, 'text': text,
                                             'overflow': left_out}
    picked = [option(ship, step['select']) for step in spec['steps'] if 'select' in step]
    # A pick of a fix: an option with no `match` on the card ACC fixes composes (one option per fix; one pick in the
    # demo since 2026-12-07, several before).
    fixes = [n for n, step in enumerate(spec['steps']) if 'select' in step and not option(ship, step['select']).get('match')
             and 'ACC fixes' in str(questions[option(ship, step['select'])['question']].get('composed_from') or '')]
    keeps = [o for o in picked if o.get('effect') == 'storage.keep_local'] or [o for o in picked if o['id'] == 'atlan']
    # A pick that says yes to testing a set (`check.yes`: Test on the set's card, or the demo's existing questions): the
    # check runs.
    tested = any(o.get('effect') == 'check.yes' for o in picked)
    count = re.search(r'(\d[\d,]*) past queries', ' '.join(welcome))
    return {
        'turns': plan, 'stops': stops, 'welcome': welcome, 'flow': flow,
        'first_value_at': first_value_at(flow), 'promise_minutes': promise_minutes(sample),
        'tasks': [v.get('match') or v['text'].split(':')[0] for k, v in (flow.get('tasks') or {}).items() if not k.startswith('_')],
        'outcome': {'kept': ('local' if keeps[0].get('effect') else 'atlan') if keeps else None,
                    'metrics': sample.get('dashboard_metrics') or 1, 'fix_at': fixes[0] if fixes else None,
                 'tested': tested},
        'copy': {'firm': (sample.get('facts') or {}).get('firm'),
                 'counts_agree': {'past_queries': int(count.group(1).replace(',', ''))} if count else {}},
    }


def live_labels(ship: dict, select, asked: list[dict], every: bool = False) -> str:
    """What a select answers on the card the agent asked: each picked option's label as shown, joined as a question
    tool joins several picks. An option of a composed card is read from the card itself (see the module's note). With
    `every` (a step's `every: true`), an option with no `match` picks every such option the card offers: each fix."""
    picked = []
    for each in select if isinstance(select, list) else [select]:
        o = option(ship, each)
        q = ship['flow']['questions'][o['question']]
        if every and not o.get('match') and (q.get('options_from') == 'given' or 'composed_by' in q):
            others = [x['match'] for x in q.get('options') or [] if isinstance(x, dict) and x.get('match')]
            picked += [x.get('label', '') for x in asked if x.get('label') and not any(x['label'].startswith(m) for m in others)
                       and x['label'] not in picked]
            continue
        o = option(ship, each)
        q = ship['flow']['questions'][o['question']]
        label = o['label']
        if q.get('options_from') == 'given' or 'composed_by' in q:
            shown = [a.get('label', '') for a in asked]
            others = [x['match'] for x in q.get('options') or [] if isinstance(x, dict) and x.get('match')]
            if o.get('suggested'):
                offered = [x for x in shown if not any(x.startswith(m) for m in others)]
                label = offered[o['suggested'] - 1] if len(offered) >= o['suggested'] else label
            elif o.get('match'):
                label = next((x for x in shown if x.startswith(o['match'])), label)
            else:
                label = next((x for x in shown if x not in picked and not any(x.startswith(m) for m in others)), label)
        picked.append(label)
    return ', '.join(picked)


def printed_picks(printed: str, label: str) -> list[str]:
    """Each option of a card printed for plain chat that a flow label starts ("Fix" for "Fix 1: Net revenue: I change
    ..."), as the person types it: the label up to its number ("Fix 1")."""
    return re.findall(rf'^\s*({re.escape(label)} \d+)\b', printed or '', re.M)


def suggested_in(printed: str, place: int) -> str | None:
    """The n-th suggested question of a card printed for plain chat: each reads "Question? (what answers it)"."""
    found = [m.group(1) for m in re.finditer(r'^\s*(.+?\?) \(', printed or '', re.M)]
    return found[place - 1] if len(found) >= place else None

