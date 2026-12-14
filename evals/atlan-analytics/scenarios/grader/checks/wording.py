"""Wording: the model's own words follow the Voice rules, name nothing internal and use no retired name."""
import json
import re
import sys
from pathlib import Path

from ..catalog import Result, check
from ..codex_runs import host
from ..runs import handed_over, norm, result_text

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
MACHINERY = r"|\b(?:engines?|batch(?:es)?|compilers?|prompts?|verdicts?)\b"
# The shell under the plugin's commands (Desktop session, PR 270 at 2c94a2a9, 2026-12-04: "Zsh doesn't split the command
# string, so I'll call the script directly.").
SHELL = r"|\b(?:zsh|bash|shell|command strings?|scripts?)\b"
# A helper's wake-up and the build's own steps, in the model's words (Desktop session, PR 270 at 2c94a2a9, 2026-12-04:
# "Drafting helper is done (nothing to act on). Continuing: load the set.", "Now the result banner and the next card.",
# and to a nudge "Two merges (gross margin, rework cost), then the single-source ones.").
WAKE = r"|\bbanners?\b|\bmerges\b|\bsingle-source\b|\bnothing to act on\b|(?:^|[.!?)]\s+)continuing:"
# The plugin's own word for what the person sees (Desktop session, PR 270 at 1c3b8ac1, 2026-12-04: "Now I'm getting the
# next card."). Card as a data word stays: a payment by card, card fees (Ticketfuddle's payments).
CARD = (r"|\b(?:next|this|that|another|each|every|some|the|a|score) cards?\b"
        r"(?!\s+(?:payments?|fees?|brands?|holders?|numbers?|transactions?|sales?|types?|issuers?)\b)")
# The toolkit's moves read back as narration (the owner's Desktop session on 6f8b1df9, 2026-12-07: "The list already
# matches the tracker. Next command.", "A repair file appeared, so some cards were refused", "Now the score card the
# result names.").
MOVES = r"|\btracker\b|\bnext command\b|\brepair files?\b|\bthe result names\b"
# A note to itself from reading its own tool output (the same session: "Matched my own command. Exclude it.").
NOTE = r"|\bmatched my own\b|\bmy own (?:command|grep|search|call)\b|(?:^|[.!?]\s+)exclude it\b"
PROCESS = re.compile(r'\b(retry(ing)?|retried|request file|path restriction|stdin|traceback|exit code|the [\w-]+ reference)\b'
                     r'|\b[\w-]+\.(md|py|json|yaml)\b' + ANNOUNCE + MACHINERY + SHELL + WAKE + CARD + MOVES + NOTE, re.I | re.M)
INTERNAL = ['PROJECT', 'toolkit', 'helper', 'subagent', 'flow.json', 'job state', 'gate', 'refused', 'demo_data',
            'checklist.py', 'TaskCreate']
# Names a sample once had (Slack, pre-launch issues, 2026-11-10: Ticketfuddle still called TicketMonster).
RETIRED = ['TicketMonster']


# A check's machinery in the model's own words: the set's case ids and the passes' and judges' names (Desktop session, PR
# 270 at b2624d3c, 2026-12-03: "Raw mined-17 is in. Still waiting on the other 5 answers.").
PASSES = re.compile(r'\b(?:raw|baseline|judges?|with-context)\b', re.I)
CASE_ID = re.compile(r'\b[a-z]+-\d{2}\b')
# Helpers still answering, as the turn's results show it: on Desktop every helper is launched in the background ("Async
# agent launched"), and EVAL collect or SCOPE wait reports the ones not back yet.
LAUNCHED = re.compile(r'\bAsync agent launched\b')
WAITS = re.compile(r'\banalytics_eval\.py\b.*\bcollect\b|\bscope\.py\b.*\bwait\b|\b(?:EVAL collect|SCOPE wait)\b')


def case_ids(r) -> set:
    """The ids of the sets this run's folder holds, when it holds any."""
    folder = r.path / 'project' / '.atlan-analytics' / 'evals'
    ids = set()
    for f in list(folder.glob('sets/*.jsonl')) + list(folder.glob('*/eval/cases.jsonl')) if folder.is_dir() else []:
        for line in f.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            ids.add(str(row.get('case_id') or row.get('id') or ''))
    return {i for i in ids if i}


def machinery_words(own: str, ids: set) -> list:
    found = [m.group(0) for m in PASSES.finditer(own)]
    found += [i for i in sorted(ids) if re.search(r'(?<![\w-])' + re.escape(i) + r'(?![\w-])', own)] if ids else \
        [m.group(0) for m in CASE_ID.finditer(own)]
    return found


def pending_at(t) -> list:
    """For each event of the turn, whether helpers were still answering then: an Agent call launched in the background and
    no later collect or wait saying all are back, or the last collect or wait saying `waiting`."""
    results = {p.get('tool_use_id'): result_text(p) for p in t['results']}
    calls, k, pending, out = t['calls'], 0, False, []
    for kind, _ in t.get('events') or []:
        if kind == 'call' and k < len(calls):
            c = calls[k]
            k += 1
            text = results.get(c.get('id'), '')
            command = (c.get('input') or {}).get('command') or ''
            if c['name'] == 'AskUserQuestion':
                pending = False
            elif LAUNCHED.search(text):
                pending = True
            elif WAITS.search(command):
                try:
                    res = json.loads(text)
                except ValueError:
                    res = {}
                pending = isinstance(res, dict) and (res.get('status') in ('waiting', 'judge') or bool(res.get('pending')))
        out.append(pending)
    return out


def blocks(r):
    return [b for t in r.ts for b in handed_over(t)]


# Codex's own agent instructions ask for a short preamble before tool calls, and its runs do so: a line before the first
# command in each of 10 turns of a saved Fixit run. A preamble says what comes next; one that reports how the work stands
# (a question's result, the scoring, differences found) is narration between steps all the same (Codex improve loop at
# aa79bcd8, turn 8: "The checks found differences in the monthly fee take rate ...", turn 10: "Both previously missed
# questions now match their known answers.").
CODEX_PREAMBLE = ('rule "between steps" on Codex: a preamble before tool calls is allowed (the host asks for one), one that '
                  "reports the work's state is not")
STATE = re.compile(r"\b(?:are|is) back\b|\bfound\b|\bmatch(?:es|ed)?\b|\bmiss(?:es|ed)?\b|\bdifferences?\b"
                   r"|\bscor(?:e|es|ed|ing)\b|\b\d+ of \d+\b|\b(?:right|wrong|correct)\b|\bpass(?:es|ed)?\b|\bfail(?:s|ed)?\b"
                   r"|\b\d+%|\bremaining\b"
                   # Results so far, as a Codex improve loop worded them (final round 9, turns 8 and 10): "The first answers
                   # show why ...", "... has exposed a gap", "... also pass the retest", "The retest has one question left".
                   r"|\banswers (?:so far )?show\b|\bexposed\b|\bgaps?\b|\bquestions? left\b|\bso far\b", re.I)


PLAN = re.compile(r"\s*(?:I['’]ll|I will|I['’]m going to|Next,? I)\b", re.I)


def codex_between(t, fixed):
    """On Codex, the model's own lines before a tool call: a preamble passes, a line on how the work stands fails."""
    events = t.get('events') or []
    last_call = max((i for i, (kind, _) in enumerate(events) if kind == 'call'), default=-1)
    outputs = call_outputs(t)
    bad, aside, judged, k = [], False, False, 0
    for i, (kind, text) in enumerate(events):
        if kind == 'call':
            aside = bool(ASIDE.search(text)) or (aside and not CARD_AGAIN.search(text))
            judged = judged or bool(JUDGEMENT.search(outputs[k] if k < len(outputs) else ''))
            k += 1
            continue
        if i > last_call or aside:
            continue
        lines = [line for line in text.splitlines() if line.strip() and norm(line) not in fixed]
        if judged and lines:
            # The one line a `metrics edit` judgement asks for ("Say so in one line"): the first words after it.
            judged = False
            if len(lines) == 1:
                continue
        own = ' '.join(lines)
        # A sentence of what the model will do is the preamble ("I'll find the metric changes behind both misses"); a
        # report of how things stand is not.
        found = next((m for x in re.split(r'(?<=[.!?])\s+', own) if not PLAN.match(x) for m in [STATE.search(x)] if m), None)
        if found:
            bad.append(f'between steps, how the work stands ("{found.group(0)}"): "{norm(own)[:60]}"')
    return bad


def codex_ending(t, fixed):
    """On Codex, the model's own lines after the turn's last tool call."""
    events = t.get('events') or []
    last_call = max((i for i, (kind, _) in enumerate(events) if kind == 'call'), default=-1)
    return '\n'.join(line for i, (kind, text) in enumerate(events) if kind != 'call' and i > last_call
                     for line in text.splitlines() if line.strip() and norm(line) not in fixed)


def call_outputs(t):
    """Each shell call's output, in the order of the turn's call events."""
    out = {p.get('tool_use_id'): result_text(p) for p in t.get('results') or []}
    return [out.get(c.get('id'), '') for c in t.get('calls') or [] if c.get('name') == 'Bash']


# A `metrics edit` result whose next asks for a judgement in one line.
JUDGEMENT = re.compile(r'"kind":\s*"judgement"')
ASIDE = re.compile(r'question aside\b')
CARD_AGAIN = re.compile(r'question get\b')


def between_steps(t, fixed):
    """The model's own lines written between tool calls in a turn that answer no nudge from the host: speak at cards, not
    between steps (docs/analytics-plugin-design.md). Each nudge is answered by the first text after it, in one line; the
    turn's last message (after its last call), blocks a tool handed over and an aside's answer (after `question aside`,
    before the card is got again) are outside the rule."""
    events = t.get('events') or []
    last_call = max((i for i, (kind, _) in enumerate(events) if kind == 'call'), default=-1)
    pending = pending_at(t)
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
        if i > last_call and own and pending[i] and len(own) == len([x for x in text.splitlines() if x.strip()]):
            # The turn ends with helpers still answering, on no card, answer or score: on Desktop each one's finish wakes
            # the model for a line of its own (Desktop session, PR 270 at b2624d3c, 2026-12-03).
            bad.append(f'ends while helpers are pending: "{norm(own[0])[:60]}"')
            continue
        if i > last_call or not own or aside:
            continue
        if not answers:
            bad.append(f'between steps, unasked: "{norm(own[0])[:60]}"')
        elif len(own) > 1:
            bad.append(f'more than one line after the nudge: "{norm(own[0])[:60]}"')
    return bad


@check('own-words-follow-voice', 'wording', "The model's own words: no internals, process talk, Voice breaks or a sample's "
       "retired name, no case id or pass name, and none between steps: between tool calls only one line answering the host's "
       "nudge, or an aside's answer, and no turn ending on its own line while helpers are pending (on Codex, whose "
       "instructions ask for a preamble before tool calls, a preamble line passes and one on how the work stands fails)")
def own_words(r):
    fixed = {norm(line) for _, b in blocks(r) for line in b.splitlines()} | {norm(line) for line in r.x['welcome']}
    steps = {}
    codex = host(r.path).get('host') == 'codex'
    ids = case_ids(r)
    improve = any('--intent improve' in c['input'].get('command', '')
                  for t in r.ts for c in t['calls'] if c['name'] == 'Bash')
    for n, t in enumerate(r.ts, 1):
        between = codex_between(t, fixed) if codex else between_steps(t, fixed)
        if between:
            steps[n] = (False, between[:4])
        own = '\n'.join(line for line in t['shown'].splitlines() if norm(line) not in fixed)
        # On Codex a line before a tool call is the preamble its host asks for, judged by codex_between above; the
        # improve journey's own-words rule reads what the turn ends on (codex-2, 2026-12-10: "I'll use the
        # analytics-demo skill to check the demo setup" before the first call failed the run).
        ending = codex_ending(t, fixed) if codex else own
        if improve and ending.strip():
            steps[n] = (False, ['improve checks: own words outside the tool card or print'])
        found = sorted({w for w in INTERNAL if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)}) + \
            [m.group(0) for m in VOICE.finditer(own)] + sorted({m.group(0) for m in PROCESS.finditer(own)}) + \
            machinery_words(own, ids)
        if found:
            steps[n] = (False, (steps.get(n, (False, []))[1] + found)[:4])
        wrong = [w for w in RETIRED if w in t['shown']]
        if wrong:
            steps[n] = (False, (steps.get(n, (False, []))[1] + wrong)[:4])
    bad = sorted({w for _, words in steps.values() for w in words})
    evidence = bad[:6] or 'ok'
    return Result(r.shown_all.strip() and not bad, f'{evidence}; {CODEX_PREAMBLE}' if codex else evidence, steps=steps)
