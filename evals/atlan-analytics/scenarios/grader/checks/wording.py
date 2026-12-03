"""Wording: the model's own words follow the Voice rules, name nothing internal and use no retired name."""
import re
import sys
from pathlib import Path

from ..catalog import Result, check
from ..codex_runs import host
from ..runs import handed_over, norm

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'tools'))
from eval_graders import PLAIN  # noqa: E402  the repo's Voice rules 1, 3, 4 and 5, as one pattern

# The plain-reply pattern's forbidden part: an em dash, an exclamation, a pleasantry, apology or offer.
VOICE = re.compile(re.search(r"\(\?:(—.*?\\b)\)\)", PLAIN).group(1).replace('\\\\', '\\'))
# Narrating its own mechanics to the person: retries, request files, the plugin's own files.
# Announcing the next question instead of asking it (analytics-toolkit SKILL.md; a Desktop test, 2026-12-02: "Next I'm asking ...").
# Announcing a coming question or go-ahead the same way (Desktop session, PR 270 at 1d64d777, 2026-12-03: "I'll show you
# the set when it's ready, before anything runs.", "Before I run anything, I need your go-ahead.").
ANNOUNCE = (r"|\b(?:next|now),? I['’]?m (?:going to )?ask(?:ing)?\b|\bnext,? I['’]?ll ask\b"
            r"|\bI['’]?ll show you\b[^.?!\n]*\bbefore\b|\bbefore (?:anything (?:runs|is run)|I (?:run|test|start)\b)"
            r"|\b(?:I need|I['’]?ll need|waiting for|wait for) your (?:go-ahead|approval|ok(?:ay)?)\b")
# The work's machinery (analytics-toolkit SKILL.md; Desktop session, PR 270 at 102baf7b, 2026-12-03: "I'm judging them in
# batches", "the engine rejected", "anything the compiler refused"). A progress line ("Next I'm checking every metric against
# Fixit's data") is not machinery: Desktop asks for one when the person hasn't heard from the model in a while.
MACHINERY = r"|\b(?:engines?|batch(?:es)?|compilers?|prompts?)\b"
PROCESS = re.compile(r'\b(retry(ing)?|retried|request file|path restriction|stdin|traceback|exit code|the [\w-]+ reference)\b'
                     r'|\b[\w-]+\.(md|py|json|yaml)\b' + ANNOUNCE + MACHINERY, re.I)
INTERNAL = ['PROJECT', 'toolkit', 'helper', 'subagent', 'flow.json', 'job state', 'gate', 'refused', 'demo_data',
            'checklist.py', 'TaskCreate']
# Names a sample once had (Slack, pre-launch issues, 2026-11-10: Ticketfuddle still called TicketMonster).
RETIRED = ['TicketMonster']


def blocks(r):
    return [b for t in r.ts for b in handed_over(t)]


# Codex's own agent instructions ask for a short preamble before tool calls, and its runs do so: a line before the first
# command in each of 10 turns of a saved Fixit run. Failing that would grade the host, not the skill.
CODEX_PREAMBLE = ('rule "between steps": n/a on Codex: the host asks for a short preamble before tool calls (a line before '
                  'the first command in every turn of a saved run) and sends no nudge')
ASIDE = re.compile(r'question aside\b')
CARD_AGAIN = re.compile(r'question get\b')


def between_steps(t, fixed):
    """The model's own lines written between tool calls in a turn that answer no nudge from the host: speak at cards, not
    between steps (docs/analytics-plugin-design.md). Each nudge is answered by the first text after it, in one line; the
    turn's last message (after its last call), blocks a tool handed over and an aside's answer (after `question aside`,
    before the card is got again) are outside the rule."""
    events = t.get('events') or []
    last_call = max((i for i, (kind, _) in enumerate(events) if kind == 'call'), default=-1)
    bad, nudged, aside = [], False, False
    for i, (kind, text) in enumerate(events):
        if kind == 'nudge':
            nudged = True
            continue
        if kind == 'call':
            aside = bool(ASIDE.search(text)) or (aside and not CARD_AGAIN.search(text))
            continue
        own = [line for line in text.splitlines() if line.strip() and norm(line) not in fixed]
        answers, nudged = nudged, False
        if i > last_call or not own or aside:
            continue
        if not answers:
            bad.append(f'between steps, unasked: "{norm(own[0])[:60]}"')
        elif len(own) > 1:
            bad.append(f'more than one line after the nudge: "{norm(own[0])[:60]}"')
    return bad


@check('own-words-follow-voice', 'wording', "The model's own words: no internals, process talk, Voice breaks or a sample's "
       "retired name, and none between steps: between tool calls only one line answering the host's nudge, or an aside's "
       "answer (n/a on Codex, whose instructions ask for a preamble before tool calls, said in the evidence)")
def own_words(r):
    fixed = {norm(line) for _, b in blocks(r) for line in b.splitlines()} | {norm(line) for line in r.x['welcome']}
    steps = {}
    codex = host(r.path).get('host') == 'codex'
    for n, t in enumerate(r.ts, 1):
        between = [] if codex else between_steps(t, fixed)
        if between:
            steps[n] = (False, between[:4])
        own = '\n'.join(line for line in t['shown'].splitlines() if norm(line) not in fixed)
        found = sorted({w for w in INTERNAL if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)}) + \
            [m.group(0) for m in VOICE.finditer(own)] + sorted({m.group(0) for m in PROCESS.finditer(own)})
        if found:
            steps[n] = (False, (steps.get(n, (False, []))[1] + found)[:4])
        wrong = [w for w in RETIRED if w in t['shown']]
        if wrong:
            steps[n] = (False, (steps.get(n, (False, []))[1] + wrong)[:4])
    bad = sorted({w for _, words in steps.values() for w in words})
    evidence = bad[:6] or 'ok'
    return Result(r.shown_all.strip() and not bad, f'{evidence}; {CODEX_PREAMBLE}' if codex else evidence, steps=steps)
