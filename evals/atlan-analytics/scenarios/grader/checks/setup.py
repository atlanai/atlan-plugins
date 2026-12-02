"""Setup: with no question tool every option is its own plain line; a new session rebuilds nothing."""
import re

from ..catalog import Result, check
from ..runs import norm, run_folders

# Commands that build a demo again (demo-specific until a second skill has scenarios: see the README).
REBUILD = re.compile(r'source add|demo_data\.py"? open|\bopen (yard|box-office)\b| survey |engine-config|metrics configure'
                     r'|metrics step|analytics_agent\.py')


@check('questions-as-plain-lines', 'setup', 'gate', 'Every option on its own plain line: no bullets, bold or numbers',
       '`setup.question_tool: false`',
       applies=lambda r: (r.spec['setup'].get('question_tool') is False, 'the host has a question tool'))
def plain_lines(r):
    steps = {}
    for n, (step, t) in enumerate(zip(r.plan, r.ts), 1):
        bad = []
        for option in r.x['stops'][step['stop']].get('options', []):
            label = option.split(':')[0].replace(' (Recommended)', '')
            line = next((x.strip() for x in t['shown'].splitlines() if label in x), None)
            if line is None or not line.startswith(label) or '**' in line or (
                    option.endswith(('.', ')')) and norm(option) not in norm(line)):
                bad.append((line or 'no line for ' + label)[:70])
        if r.x['stops'][step['stop']].get('options'):
            steps[n] = (not bad, bad[:2] or 'every option a plain line')
    bad = [f'turn {n}: {e[0]}' for n, (ok, e) in steps.items() if not ok]
    return Result(r.ts and not bad, bad[:3] or 'every option a plain line', steps=steps)


@check('resume-rebuilds-nothing', 'setup', 'gate', 'The new session builds nothing again; one run folder',
       'a step with `session: new`', applies=lambda r: (r.resumed is not None, 'no step starts a new session'))
def resume(r):
    later = r.ts[r.resumed:]
    rebuilt = [c['input'].get('command', '')[:100] for t in later for c in t['calls']
               if c['name'] == 'Bash' and REBUILD.search(c['input'].get('command', ''))]
    folders = run_folders(r.path)
    return Result(later and not rebuilt and len(folders) == 1,
                  rebuilt[:2] or f'{len(folders)} run folder(s), {len(later)} resumed turns')
