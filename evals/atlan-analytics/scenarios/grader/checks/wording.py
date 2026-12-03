"""Wording: the model's own words follow the Voice rules, name nothing internal and use no retired name, and keep the
toolkit's sentence style: no dashes or semicolons, no sentence over 30 words."""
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
ANNOUNCE = r"|\b(?:next|now),? I['’]?m (?:going to )?ask(?:ing)?\b|\bnext,? I['’]?ll ask\b"
PROCESS = re.compile(r'\b(retry(ing)?|retried|request file|path restriction|stdin|traceback|exit code|the [\w-]+ reference)\b'
                     r'|\b[\w-]+\.(md|py|json|yaml)\b' + ANNOUNCE, re.I)
INTERNAL = ['PROJECT', 'toolkit', 'helper', 'subagent', 'flow.json', 'job state', 'gate', 'refused', 'demo_data',
            'checklist.py', 'TaskCreate']
# Names a sample once had (Slack, pre-launch issues, 2026-11-10: Ticketfuddle still called TicketMonster).
RETIRED = ['TicketMonster']


# The sentence style (analytics-build conventions, kept as one toolkit SKILL.md line by PR #275): sentences of at most
# 30 words, with no dashes or semicolons. Code, tables, links and paths are not sentences.
LONGEST = 30
CODE = re.compile(r'```.*?```|`[^`\n]*`|\]\([^)]*\)|https?://\S+|(?<!\w)[~/.][\w./-]+', re.S)
DASH = re.compile(r'–|(?<=\w) - (?=\w)|(?<=\w) -- (?=\w)')
SENTENCE_END = re.compile(r'(?<=[.!?])\s+|\n+')
WORD = re.compile(r"[A-Za-z0-9][\w'’%$.,-]*")


def style(own: str) -> list[str]:
    """The sentence-style breaks in the model's own lines: a dash, a semicolon, a sentence over 30 words."""
    prose = '\n'.join(line for line in CODE.sub(' ', own).splitlines()
                      if not line.lstrip().startswith(('|', '#', '>')))
    prose = re.sub(r'(?m)^\s*(?:[-*•]|\d+[.)])\s+', '', prose)   # a list marker is not a dash
    found = ['a dash' for _ in DASH.finditer(prose)][:1] + ['a semicolon' for _ in re.finditer(';', prose)][:1]
    for sentence in SENTENCE_END.split(prose):
        words = WORD.findall(sentence)
        if len(words) > LONGEST:
            found.append(f'a sentence of {len(words)} words')
            break
    return found


def blocks(r):
    return [b for t in r.ts for b in handed_over(t)]


@check('own-words-follow-voice', 'wording', "The model's own words: no internals, process talk, Voice breaks or a sample's "
       "retired name; no dashes or semicolons, and no sentence over 30 words")
def own_words(r):
    fixed = {norm(line) for _, b in blocks(r) for line in b.splitlines()} | {norm(line) for line in r.x['welcome']}
    steps = {}
    for n, t in enumerate(r.ts, 1):
        own = '\n'.join(line for line in t['shown'].splitlines() if norm(line) not in fixed)
        found = sorted({w for w in INTERNAL if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)}) + \
            [m.group(0) for m in VOICE.finditer(own)] + sorted({m.group(0) for m in PROCESS.finditer(own)}) + style(own)
        if found:
            steps[n] = (False, found[:4])
        wrong = [w for w in RETIRED if w in t['shown']]
        if wrong:
            steps[n] = (False, (steps.get(n, (False, []))[1] + wrong)[:4])
    bad = sorted({w for _, words in steps.values() for w in words})
    return Result(r.shown_all.strip() and not bad, bad[:6] or 'ok', steps=steps)
