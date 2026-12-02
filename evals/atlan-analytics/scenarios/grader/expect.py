"""What a scenario's steps expect, read from what the plugin ships, never copied into the scenario: each question's
wording and options from the skill's flow.json, the firm, welcome, counts and time promise from the sample, the
end state from the selections.

A step is `say` (the person's own words) or `select` (an option, by its id in flow.json: the runner sends the
option's label, as a question tool would), with `expect`, the question its reply must end on.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# What every scenario is graded on, whatever it selects.
DEFAULTS = {
    'internal_words': ['PROJECT', 'toolkit', 'helper', 'subagent', 'flow.json', 'job state', 'gate', 'refused',
                       'demo_data', 'checklist.py', 'TaskCreate'],
    # Names a sample once had (Slack, pre-launch issues, 2026-11-10: Ticketfuddle still called TicketMonster).
    'retired_names': ['TicketMonster'],
    'judge': ("The message after the person's question answers it with a number. Does it name the metric or saved "
              "query behind the number and how it is worked out (its rule and any filter), so a reader could retrace "
              "the number? Answer PASS or FAIL, then one sentence why."),
}


def fill(text, ctx):
    return re.sub(r'\{(\w+)\}', lambda m: str(ctx.get(m.group(1), m.group(0))), text)


def section_block(md: str, section: str) -> list[str]:
    """The fenced welcome block of a sample's facts: the whole file, or its section named `(`<sample>`)`."""
    if section and f'(`{section}`)' in md:
        md = md.split(f'(`{section}`)', 1)[1].split('\n## ', 1)[0]
    block = re.search(r'```\n(.*?)\n```', re.split(r'#+ The welcome', md, maxsplit=1)[1], re.S).group(1)
    return [line.strip() for line in block.splitlines() if line.strip()]


def shipped(spec: dict, plugins: Path) -> dict:
    """The skill's flow, its samples in picker order, and the scenario's sample."""
    skill = plugins / 'atlanai-analytics' / 'skills' / spec['skill']
    flow = json.loads((skill / 'flow.json').read_text())
    samples = sorted((json.loads(p.read_text()) | {'_id': p.parent.name} for p in (skill / 'assets').glob('*/demo.json')),
                     key=lambda m: (m.get('picker') or {}).get('order', 99))
    sample = next(m for m in samples if m['_id'] == spec['setup']['sample'])
    return {'skill': skill, 'flow': flow, 'samples': samples, 'sample': sample,
            'ctx': {'firm': (sample.get('facts') or {}).get('firm'), 'dashboard_metrics': sample.get('dashboard_metrics')}}


def option(ship: dict, select: str) -> dict:
    """The option a `select` names: `<question id>.<option id>`, from the flow or, for a picker, the samples."""
    qid, _, oid = select.rpartition('.')
    q = ship['flow']['questions'].get(qid)
    if q is None:
        raise ValueError(f'select {select}: no question {qid} in flow.json')
    if q.get('options_from') == 'samples':
        m = next((m for m in ship['samples'] if m['_id'] == oid and m.get('picker')), None)
        if m:
            return {'id': oid, 'label': m['picker']['label'], 'question': qid}
    o = next((o for o in (q.get('options') or []) + q.get('extra_options', []) if isinstance(o, dict) and o['id'] == oid), None)
    if o is None:
        raise ValueError(f'select {select}: {qid} has no option {oid}')
    return {**o, 'label': fill(o.get('label') or o.get('match') or o['id'], ship['ctx']), 'question': qid}


def sent(spec: dict, plugins: Path) -> list[str]:
    """What each step sends: its words, or the label of the option it selects."""
    ship = shipped(spec, plugins)
    return [step['say'] if 'say' in step else option(ship, step['select'])['label'] for step in spec['steps']]


def first_value_at(flow: dict) -> str | None:
    """The first question after the build: the stage after the one whose move runs the metrics engine."""
    stages = flow['stages']['stages']
    for i, st in enumerate(stages):
        if str((st.get('next') or {}).get('run', '')).startswith('metrics step'):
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
    path, _, section = sample['welcome'].partition('#')
    welcome = section_block((ship['skill'] / 'assets' / sample['_id'] / path).resolve().read_text(), section)
    stops, plan = {}, []
    for step, words in zip(spec['steps'], sent(spec, plugins)):
        qid = step['expect']
        q = questions[qid]
        plan.append({**step, 'say': words, 'stop': qid})
        if 'composed_by' in q:
            stops[qid] = {'composed': q['composed_by'].get('kind') or True}
            continue
        options = []
        if q.get('options_from') == 'samples':
            options += [f"{m['picker']['label']}: {m['picker']['description']}" for m in samples if m.get('picker')]
        for o in (q.get('options') or []) + q.get('extra_options', []):
            if o.get('hidden') or o.get('show_when', '').startswith('job:'):   # job flags start unset
                continue
            label = fill(o['label'], ctx)
            if q.get('mark_default', True) and not q.get('options_from') and o['id'] == q.get('default'):
                label += ' (Recommended)'
            options.append(f"{label}: {fill(o['description'], ctx)}")
        text = q.get('text', [])
        text = [fill(line, ctx) for line in (text if isinstance(text, list) else [text]) if line and '{free_text}' not in line]
        if q.get('text_from') == 'sample.welcome':
            text = welcome[:1]
        stops[qid] = {'question': q.get('question') or None, 'options': options, 'text': text}
    picked = [option(ship, step['select']) for step in spec['steps'] if 'select' in step]
    keeps = [o for o in picked if o.get('effect') == 'storage.keep_local'] or [o for o in picked if o['id'] == 'atlan']
    count = re.search(r'(\d[\d,]*) past queries', ' '.join(welcome))
    return {
        'turns': plan, 'stops': stops, 'welcome': welcome, 'flow': flow,
        'first_value_at': first_value_at(flow), 'promise_minutes': promise_minutes(sample),
        'tasks': [v.get('match') or v['text'].split(':')[0] for k, v in (flow.get('tasks') or {}).items() if not k.startswith('_')],
        'outcome': {'kept': ('local' if keeps[0].get('effect') else 'atlan') if keeps else None,
                    'metrics': sample.get('dashboard_metrics') or 1},
        'copy': {'firm': ctx['firm'], 'not_firm': DEFAULTS['retired_names'],
                 'counts_agree': {'past_queries': int(count.group(1).replace(',', ''))} if count else {},
                 'internal_words': DEFAULTS['internal_words']},
        'judge': DEFAULTS['judge'],
    }
