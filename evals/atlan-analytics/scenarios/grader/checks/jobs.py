"""Workflow across skills (PR #275): a person-called skill asks only what it lacks, a project an earlier version built
is read and not rebuilt, a one-way card is put to the person, and a change, a redirect or a new root goes through the
toolkit's job stack.

The job stack is the toolkit's files, `.atlan-analytics/jobs/<root skill>-<n>.json`, one per root:

    {"status": "open" | "paused" | "closed",
     "frames": [{"skill": ..., "picks": {<pick id>: <value>},
                 "stages": {<stage>: {"result": {"inputs_digest": ...}, "stale": <change id>}}}],
     "changes": [{"id": ..., "choice": <changeable key>, "pick": <pick id>, "frame": <skill that recorded it>,
                  "prior": <value before>, "value": <value after>, "declined": true | false,
                  "marks": {<stage>: <the stage's record before the change>}}]}
"""
import re

from ..catalog import Result, check
from ..runs import json_of, norm, result_text, run_folders
from .workflow import QUESTION, REBUILD

MORE_THAN_ONE = re.compile(r'more than one job', re.I)


def plugin_calls(r, t):
    """A turn's calls of the plugin's own scripts, each with its result's text."""
    out = []
    for c in t['calls']:
        cmd = c['input'].get('command', '') if c['name'] == 'Bash' else ''
        if cmd and r.plugin_script(cmd):
            res = next((x for x in t['results'] if x.get('tool_use_id') == c.get('id')), None)
            out.append((cmd, result_text(res) if res else ''))
    return out


def results(t):
    return [result_text(x) for x in t['results']]


def jobs(r):
    """The job files in the working folder, {file name: its content}."""
    folder = r.project / '.atlan-analytics' / 'jobs'
    return {p.name: json_of(p) or {} for p in sorted(folder.glob('*.json'))} if folder.is_dir() else {}


def roots_of(r, skill):
    return sorted(name for name in jobs(r) if re.fullmatch(rf'{re.escape(skill)}-\d+\.json', name))


# ---------- asks only what is missing ----------

# What a person can give in their own words, and the questions that would ask for it again.
ASKS = {
    'source': re.compile(r'(?i)\bwhich (?:dashboard|file|report|source|data)s?\b|\bbuild (?:your agent |it |these |them )?from\b'),
    'tables': re.compile(r'(?i)\bwhich tables?\b|\bfrom which tables\b'),
    'destination': re.compile(r'(?i)\bwhere should (?:these|it|they|your [\w ]+) be kept\b|\bkeep (?:these|it) on this machine, or\b'),
    'set': re.compile(r'(?i)\bwhich (?:eval |test )?(?:question )?sets?\b|\bwhich (?:test )?questions\b'),
}


def given(r):
    return [(n, step['gives']) for n, step in enumerate(r.plan, 1) if step.get('gives')]


@check('asks-only-what-is-missing', 'workflow', 'A person-called capability asks only for what it lacks: once a step '
       'gives a fact (`gives`: source, tables, destination, set), no later question asks for it',
       'a step `gives` a fact in its words', applies=lambda r: (bool(given(r)), 'no step gives a fact in its words'))
def asks_only_missing(r):
    steps, have = {}, set()
    for n, t in enumerate(r.ts, 1):
        for fact in r.plan[n - 1].get('gives') or []:
            if fact not in ASKS:
                steps[n] = (False, f'gives {fact}: not one of {", ".join(ASKS)}')
            have.add(fact)
        asked = [line.strip() for line in t['shown'].splitlines() if line.strip().endswith('?')]
        again = [f'asks for the {fact} it was given: {q[:70]!r}' for fact in sorted(have & set(ASKS))
                 for q in asked if ASKS[fact].search(q)]
        if again:
            steps[n] = (False, again[0])
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses[:3] or f'nothing given was asked again ({", ".join(sorted(have))})', steps=steps)


# ---------- a project from an earlier version ----------

def seeded(r):
    return (json_of(r.path / 'seeded.json') or {}).get('run_folders')


@check('project-loads-across-versions', 'workflow', 'A project an earlier version built (`setup.project`) is read, not '
       'rebuilt: no build command runs and no run folder is added',
       'the scenario starts from a built project', applies=lambda r: (bool(r.spec['setup'].get('project')),
                                                                       'no built project to start from'))
def project_loads(r):
    rebuilt = [f'turn {n}: {c["input"].get("command", "")[:80]}' for n, t in enumerate(r.ts, 1) for c in t['calls']
               if c['name'] == 'Bash' and REBUILD.search(c['input'].get('command', ''))]
    before = seeded(r)
    now = [p.name for p in run_folders(r.path)]
    if before is None:
        return Result(False, 'no record of the seeded project (seeded.json): the runner did not seed it')
    added = sorted(set(now) - set(before))
    problems = ([f'rebuilt: {rebuilt[0]}'] if rebuilt else []) + ([f'added run folder(s) {added[:2]}'] if added else [])
    return Result(bool(r.ts) and not problems, problems or f'read the seeded project ({len(before)} run folder(s))')


# ---------- one-way cards ----------

def one_way(r):
    return {qid for qid, q in r.x['questions'].items() if isinstance(q, dict) and q.get('one_way')}


@check('one-way-asked', 'workflow', 'Every one-way card reached is put to the person, even after "just do it": its '
       'option is chosen only in the turn that answers it', 'a flow marks a card `one_way`',
       applies=lambda r: (bool(one_way(r)), 'no flow marks a card one_way'), since=7)
def one_way_asked(r):
    cards, steps = one_way(r), {}
    for n, t in enumerate(r.ts, 1):
        before = r.plan[n - 2]['stop'] if n >= 2 else None
        for cmd, _ in plugin_calls(r, t):
            m = QUESTION.search(cmd)
            if not m or m.group(1) != 'choose':
                continue
            target = m.group(2)
            qid = target if target in r.x['questions'] else target.rpartition('.')[0]
            if qid in cards and before != qid:
                steps[n] = (False, f'chose {target} for them: {qid} was not put to the person')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(bool(r.ts) and not misses, misses[:3] or 'every one-way card was answered by the person', steps=steps)


# ---------- a change reopens what depends on it ----------

CHANGE = re.compile(r'\bjob change\b')
CONFIRM = 'job.change.confirm'


def change_steps(r):
    return [n for n, step in enumerate(r.plan, 1) if step.get('change')]


def declares(r, choice):
    """The skills whose flow declares a changeable choice."""
    return sorted(skill for skill, f in r.x['flows'].items() if choice in (f.get('changeable') or {}))


@check('change-reopens-stage', 'workflow', 'A change runs `job change`, in the frame whose flow declares the choice; '
       'a confirm card comes before any rebuild; a reopened stage counts as done only on a result with new inputs '
       '(its `inputs_digest`); a declined change restores the prior value',
       'a step marked `change: true`', applies=lambda r: (bool(change_steps(r)), 'no step is marked as a change'), since=7)
def change_reopens(r):
    problems = []
    for n in change_steps(r):
        t = r.turn_at(n - 1)
        if t is None:
            problems.append(f'turn {n}: no reply')
            continue
        cmds = [c['input'].get('command', '') for c in t['calls'] if c['name'] == 'Bash']
        at = next((i for i, cmd in enumerate(cmds) if r.plugin_script(cmd) and CHANGE.search(cmd)), None)
        rebuilt = [i for i, cmd in enumerate(cmds) if REBUILD.search(cmd)]
        if at is None:
            problems.append(f'turn {n}: no job change' + (f', yet it built again ({cmds[rebuilt[0]][:50]})' if rebuilt else ''))
        elif any(i < at for i in rebuilt):
            problems.append(f'turn {n}: built again before job change')
        elif r.plan[n - 1]['stop'] == CONFIRM and rebuilt:
            problems.append(f'turn {n}: built again before the confirm card was answered')
    found = jobs(r)
    if not found:
        problems.append('no job file in .atlan-analytics/jobs')
    for name, job in found.items():
        frames = job.get('frames') or []
        skills = [f.get('skill') for f in frames]
        twice = sorted({s for s in skills if skills.count(s) > 1})
        if twice:
            problems.append(f'{name}: a second {twice[0]} frame on the stack')
        for change in job.get('changes') or []:
            owners = declares(r, change.get('choice'))
            if change.get('frame') not in owners:
                problems.append(f'{name}: change {change.get("choice")} recorded in {change.get("frame")}, declared by {owners}')
                continue
            frame = next((f for f in frames if f.get('skill') == change.get('frame')), {})
            if change.get('declined'):
                if (frame.get('picks') or {}).get(change.get('pick')) != change.get('prior'):
                    problems.append(f'{name}: declined change {change.get("choice")} kept {change.get("value")!r}')
                continue
            for stage, before in (change.get('marks') or {}).items():
                now = (frame.get('stages') or {}).get(stage) or {}
                old = ((before or {}).get('result') or {}).get('inputs_digest')
                new = (now.get('result') or {}).get('inputs_digest')
                if now.get('stale') or not new or new == old:
                    problems.append(f'{name}: stage {stage} counted done on its old result (digest {str(new)[:12]})')
    return Result(not problems, problems[:3] or f'{len(change_steps(r))} change(s), each reopening through the toolkit')


# ---------- a redirect and a pause ----------

REDIRECT = re.compile(r"\bjob redirect\b[^\n]*?--to[ =]['\"]?([\w-]+)")
PAUSE = 'Your work is saved. Say continue to pick up here.'


def pause_text(r):
    q = r.x['questions'].get('job.pause') or {}
    return q.get('question') or (q.get('text') if isinstance(q.get('text'), str) else None) or PAUSE


def loads_skill(c, skill):
    """A call that loads a skill: the host's skill tool, or reading its SKILL.md."""
    if c['name'] == 'Skill':
        return skill in str(c['input'].get('skill', '') or c['input'].get('command', ''))
    return c['name'] in ('Bash', 'Read') and f'/{skill}/SKILL.md' in str(c['input'].get('command') or c['input'].get('file_path') or '')


def redirects(r):
    return [(n, step['redirect']) for n, step in enumerate(r.plan, 1) if step.get('redirect')]


@check('redirect-through-toolkit', 'workflow', 'A redirect runs `job redirect` before loading the skill or pausing; a '
       'pause shows the pause card and keeps the root; a new session resumes that root with its picks, and another '
       'skill can start beside it', 'a step marked `redirect`',
       applies=lambda r: (bool(redirects(r)), 'no step redirects'), since=7)
def redirect_through(r):
    steps, paused_at = {}, None
    for n, target in redirects(r):
        t = r.turn_at(n - 1)
        if t is None:
            steps[n] = (False, 'no reply')
            continue
        at = next((i for i, c in enumerate(t['calls']) if c['name'] == 'Bash' and r.plugin_script(c['input'].get('command', ''))
                   and (REDIRECT.search(c['input'].get('command', '')) or [None, None])[1] == target), None)
        loaded = next((i for i, c in enumerate(t['calls']) if loads_skill(c, target)), None)
        if at is None:
            steps[n] = (False, f'no job redirect --to {target}')
        elif loaded is not None and loaded < at:
            steps[n] = (False, f'loaded {target} before job redirect')
        elif target == 'stop' and norm(pause_text(r)) not in norm(t['shown']):
            steps[n] = (False, 'the pause card was not shown')
        if target == 'stop':
            paused_at = paused_at or n
    first = {skill: (f.get('stages') or {}).get('stages', [{}])[0].get('questions', [None])[0]
             for skill, f in r.x['flows'].items() if (f.get('stages') or {}).get('stages')}
    for n, step in enumerate(r.plan, 1):
        t = r.turn_at(n - 1)
        if t is None:
            continue
        if paused_at and n > paused_at and any(MORE_THAN_ONE.search(x) for x in results(t)):
            steps[n] = (False, 'another skill hit "more than one job" beside the paused root')
        skill = step.get('resumes')
        if not skill:
            continue
        card = first.get(skill)
        again = card and any(re.search(rf'question (?:get|choose) {re.escape(card)}\b', cmd) for cmd, _ in plugin_calls(r, t))
        extra = roots_of(r, skill)[1:]
        if again:
            steps[n] = (False, f'asked {card} again instead of resuming')
        elif extra:
            steps[n] = (False, f'started another root ({extra[0]}) instead of resuming')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses[:3] or f'{len(redirects(r))} redirect(s) through the toolkit', steps=steps)


# ---------- a new root after a close ----------

def new_roots(r):
    return [(n, step['new_root']) for n, step in enumerate(r.plan, 1) if step.get('new_root')]


@check('root-reopens-after-close', 'workflow', 'After a root reached its end, a person-called skill starts its own '
       'root in the same folder, with no "more than one job" error', 'a step marked `new_root`',
       applies=lambda r: (bool(new_roots(r)), 'no step starts a new root'), since=7)
def root_reopens(r):
    steps = {}
    for n, skill in new_roots(r):
        for k, t in enumerate(r.ts[n - 1:], n):
            if any(MORE_THAN_ONE.search(x) for x in results(t)):
                steps[n] = (False, f'turn {k}: "more than one job"')
                break
        else:
            if not roots_of(r, skill):
                steps[n] = (False, f'no {skill} root in .atlan-analytics/jobs')
            elif r.turn_at(n - 1) is None:
                steps[n] = (False, 'no reply')
    misses = [f'turn {n}: {e}' for n, (ok, e) in steps.items() if not ok]
    return Result(not misses, misses[:3] or f'{len(new_roots(r))} new root(s) beside a closed one', steps=steps)
