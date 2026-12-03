"""Wording: the model's own words follow the Voice rules, name nothing internal and use no retired name."""
import re
import sys
from pathlib import Path

from ..catalog import Result, check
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


@check('own-words-follow-voice', 'wording', "The model's own words: no internals, process talk, Voice breaks or a sample's retired name")
def own_words(r):
    fixed = {norm(line) for _, b in blocks(r) for line in b.splitlines()} | {norm(line) for line in r.x['welcome']}
    steps = {}
    for n, t in enumerate(r.ts, 1):
        own = '\n'.join(line for line in t['shown'].splitlines() if norm(line) not in fixed)
        found = sorted({w for w in INTERNAL if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)}) + \
            [m.group(0) for m in VOICE.finditer(own)] + sorted({m.group(0) for m in PROCESS.finditer(own)})
        if found:
            steps[n] = (False, found[:4])
        wrong = [w for w in RETIRED if w in t['shown']]
        if wrong:
            steps[n] = (False, (steps.get(n, (False, []))[1] + wrong)[:4])
    bad = sorted({w for _, words in steps.values() for w in words})
    return Result(r.shown_all.strip() and not bad, bad[:6] or 'ok', steps=steps)
