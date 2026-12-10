"""Find the saved metrics and queries of a run that a question's words name, by reading every one of them whole.

An answering agent that read metrics.json itself skimmed it: a cut-off print and a narrow grep missed the description
sentence "Your team calls this offcut", and it answered with Material Waste, the word's everyday meaning (Desktop,
2026-12-10). This reads every definition, so a word written in a description or an example question is found.
"""
import json
import re
from pathlib import Path

STOP = set('a an and any are as at be by can did do does each for from had has have how i in is it its many me much my '
           'of on or our per show tell than that the their them there these this those to us was we were what when where '
           'which who why with would you your'.split())


def words(text):
    return re.findall(r"[a-z0-9][a-z0-9'-]*", str(text or '').lower())


def terms(question):
    """The question's words worth matching, and each pair of neighbouring ones ("yard tax")."""
    ws = [w for w in words(question) if w not in STOP and len(w) > 2]
    pairs = [f'{a} {b}' for a, b in zip(ws, ws[1:])]
    return pairs + ws


def text_of(item):
    """What an item says about itself: its name, description and example questions, as one text."""
    definition = item.get('definition') if isinstance(item.get('definition'), dict) else \
        (item.get('metadata') or {}).get('definition') or {}
    examples = [e.get('question', '') if isinstance(e, dict) else str(e) for e in definition.get('examples') or []]
    synonyms = definition.get('synonyms') or []
    return ' '.join([str(item.get('display_name') or item.get('name') or ''), str(item.get('description') or ''),
                     ' '.join(map(str, synonyms)), ' '.join(examples)]).lower()


def has(text, term):
    return re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', text) is not None


def find(run_dir, question):
    context = Path(run_dir) / 'context'
    items = []
    for name in ('metrics.json', 'queries.json'):
        path = context / name
        if path.is_file():
            data = json.loads(path.read_text(encoding='utf-8'))
            items += data if isinstance(data, list) else list(data.values()) if isinstance(data, dict) else []
    if not items:
        return {'status': 'none', 'message': 'This run has no saved metrics or queries in its context folder.'}
    texts = [text_of(i) for i in items]
    wanted = terms(question)
    # A word most items share ("job") says little; one only one or two items carry ("offcut") says which one.
    rare = [t for t in wanted if 0 < sum(has(x, t) for x in texts) <= 2]
    named = []
    for item, text in zip(items, texts):
        hit = [t for t in rare if has(text, t)]
        if hit:
            named.append({'id': item.get('id'), 'kind': item.get('kind'), 'name': item.get('display_name') or item.get('name'),
                          'names': hit, 'description': item.get('description')})
    named.sort(key=lambda x: -len(x['names']))
    out = {'status': 'ok', 'question': question, 'named': named,
           'all': [{'id': i.get('id'), 'kind': i.get('kind'), 'name': i.get('display_name') or i.get('name'),
                    'description': i.get('description')} for i in items]}
    out['say'] = (f"{named[0]['name']} names {', '.join(repr(t) for t in named[0]['names'])} in its own words: that is what "
                  'the word means here, even if it usually means something else. Use it.' if named else
                  'No saved definition names a word of this question that others do not. Choose from all by what each measures.')
    return out
