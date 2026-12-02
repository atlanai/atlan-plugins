"""Copy: fixed wording reaches the person whole; the model's own words follow the Voice rules. Every copy rule
the grader holds is here."""
import re
import sys
from pathlib import Path

from ..catalog import Result, check
from ..runs import CHIPS, handed_over, norm

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'tools'))
from eval_graders import PLAIN  # noqa: E402  the repo's Voice rules 1, 3, 4 and 5, as one pattern

# The plain-reply pattern's forbidden part: an em dash, an exclamation, a pleasantry, apology or offer.
VOICE = re.compile(re.search(r"\(\?:(—.*?\\b)\)\)", PLAIN).group(1).replace('\\\\', '\\'))
# Narrating its own mechanics to the person: retries, request files, the plugin's own files.
PROCESS = re.compile(r'\b(retry(ing)?|retried|request file|path restriction|stdin|traceback|exit code|the [\w-]+ reference)\b'
                     r'|\b[\w-]+\.(md|py|json|yaml)\b', re.I)
INTERNAL = ['PROJECT', 'toolkit', 'helper', 'subagent', 'flow.json', 'job state', 'gate', 'refused', 'demo_data',
            'checklist.py', 'TaskCreate']
# Names a sample once had (Slack, pre-launch issues, 2026-11-10: Ticketfuddle still called TicketMonster).
RETIRED = ['TicketMonster']
# A percentage no rate can be (598600%): four digits or more before the sign.
IMPOSSIBLE = re.compile(r'\b\d{4,}(?:\.\d+)?%')


def welcome_at(r):
    return r.find(lambda s: r.x['flow']['questions'][s['stop']].get('text_from') == 'sample.welcome')


def blocks(r):
    return [b for t in r.ts for b in handed_over(t)]


@check('welcome-as-shipped', 'copy', 'gate', "The sample's welcome, line for line", 'a step expects the welcome question',
       applies=lambda r: (welcome_at(r) is not None, 'no step expects the welcome'))
def welcome(r):
    n = welcome_at(r)
    t, lines = r.turn_at(n), r.x['welcome']
    shown = [line.strip() for line in t['shown'].splitlines()] if t else []
    missing = [line for line in lines if line not in shown]
    evidence = f'{len(lines) - len(missing)}/{len(lines)} lines as shipped; first off: {missing[:1]}'
    return Result(t and not missing, evidence, steps={n + 1: (t and not missing, evidence)})


@check('firm-named-right', 'copy', 'gate', "The sample's firm, and no retired name")
def firm(r):
    wrong = [w for w in RETIRED if w in r.shown_all]
    return Result(r.x['copy']['firm'] in r.shown_all and not wrong, wrong or r.x['copy']['firm'])


@check('past-queries-count-agrees', 'copy', 'gate', 'A count of past queries said matches the sample',
       'the sample states the count', applies=lambda r: ('past_queries' in r.x['copy']['counts_agree'], 'the sample states no count'))
def counts(r):
    n = welcome_at(r)
    nearby = '\n'.join(t['shown'] for t in (r.turn_at(n), r.turn_at(n + 1 if n is not None else None)) if t)
    said = set(re.findall(r'(?<!from )(?<!and )\b(\d[\d,]*) past queries(?! and)', nearby))
    return Result(said and said <= {str(r.x['copy']['counts_agree']['past_queries'])}, sorted(said))


@check('numbers-read-sensibly', 'copy', 'gate', 'No impossible value (598600%)')
def sensible(r):
    text = '\n'.join(b for _, b in blocks(r)) + '\n' + r.shown_all
    odd = sorted(set(IMPOSSIBLE.findall(text)))
    return Result(r.shown_all and not odd, odd[:3] or 'ok')


def chips(r):
    text = '\n'.join(b for _, b in blocks(r)) + '\n' + r.shown_all
    return [line.strip() for line in text.splitlines() if line.strip() and line.strip()[0] in CHIPS]


@check('sources-not-called-questions', 'copy', 'gate', 'Past queries and tiles are never called "questions"',
       'a chip names past queries or tiles',
       applies=lambda r: (any('past quer' in c or 'tile' in c for c in chips(r)), 'no chip names past queries or tiles'))
def sources(r):
    bad = [c for c in chips(r) if re.search(r'\bquestions?\b.*\b(asks?|found|those)\b', c)]
    return Result(not bad, bad[:2] or 'ok')


@check('own-words-follow-voice', 'copy', 'gate', "The model's own words: no internals, process talk or Voice breaks")
def own_words(r):
    fixed = {norm(line) for _, b in blocks(r) for line in b.splitlines()} | {norm(line) for line in r.x['welcome']}
    steps = {}
    for n, t in enumerate(r.ts, 1):
        own = '\n'.join(line for line in t['shown'].splitlines() if norm(line) not in fixed)
        found = sorted({w for w in INTERNAL if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)}) + \
            [m.group(0) for m in VOICE.finditer(own)] + sorted({m.group(0) for m in PROCESS.finditer(own)})
        if found:
            steps[n] = (False, found[:4])
    bad = sorted({w for _, words in steps.values() for w in words})
    return Result(r.shown_all.strip() and not bad, bad[:6] or 'ok', steps=steps)
