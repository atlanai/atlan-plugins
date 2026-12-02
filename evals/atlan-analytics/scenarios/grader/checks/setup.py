"""Setup: with no question tool every option is its own plain line; a new session rebuilds nothing."""
import re

from ..runs import norm, run_folders

REBUILD = re.compile(r'source add|demo_data\.py"? open|\bopen (yard|box-office)\b| survey |engine-config|metrics configure'
                     r'|metrics step|analytics_agent\.py')


def check(r, sheet):
    if r.spec['setup'].get('question_tool') is False:
        bad = []
        for n, (step, t) in enumerate(zip(r.plan, r.ts), 1):
            for option in r.x['stops'][step['stop']].get('options', []):
                label = option.split(':')[0].replace(' (Recommended)', '')
                line = next((x.strip() for x in t['shown'].splitlines() if label in x), None)
                if line is None or not line.startswith(label) or '**' in line or (
                        option.endswith(('.', ')')) and norm(option) not in norm(line)):
                    bad.append(f'turn {n}: {(line or "no line for " + label)[:70]}')
        sheet.check('questions-as-plain-lines', r.ts and not bad, bad[:3] or 'every option a plain line')
    if r.resumed is not None:
        later = r.ts[r.resumed:]
        rebuilt = [c['input'].get('command', '')[:100] for t in later for c in t['calls']
                   if c['name'] == 'Bash' and REBUILD.search(c['input'].get('command', ''))]
        folders = run_folders(r.path)
        sheet.check('resume-rebuilds-nothing', later and not rebuilt and len(folders) == 1,
                    rebuilt[:2] or f'{len(folders)} run folder(s), {len(later)} resumed turns')
