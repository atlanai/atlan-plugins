"""Failures: each tool error is followed by a later success of the same command, and there are few of them."""
import re

from ..catalog import Result, check
from ..runs import result_text

# A failure a pipe hides (`cmd 2>&1 | head` exits 0): its output still says so.
MASKED = re.compile(r'invalid choice:|error: argument|error: unrecognized arguments|Traceback \(most recent call last\)')
SCRIPT = re.compile(r'([\w-]+\.py)"?\s+(?:--[\w-]+(?:[ =]\S+)?\s+)*([a-z][\w-]*)?')


def command(call):
    """What a call runs, so a retry is matched to its failure: a tool, or for Bash the script and its verb
    (toolkit.py question), else the first word."""
    if call['name'] != 'Bash':
        return call['name']
    text = call['input'].get('command', '')
    m = SCRIPT.search(text)
    if m:
        return ' '.join(x for x in m.groups() if x)
    words = text.split()
    return words[0] if words else 'Bash'


@check('errors-recovered', 'failures', 'gate', 'At most `errors_max` tool errors (a pipe does not hide one), each recovered by a later run of the same command; the run finished',
       limits={'errors_max': 2})
def errors_recovered(r):
    calls = [(n, c, res) for n, t in enumerate(r.ts, 1) for c in t['calls'] for res in t['results']
             if res.get('tool_use_id') == c.get('id')]
    errors, unrecovered, steps = [], [], {}
    for i, (n, c, res) in enumerate(calls):
        text = result_text(res)
        # Not failures: a helper's protocol exits, and a question the person left unanswered (the session ended).
        protocol = text.startswith('Exit code 3') or ('side view: ' in text and text.startswith('Exit code 1')) \
            or c['name'] == 'AskUserQuestion'
        failed = res.get('is_error') or (c['name'] == 'Bash' and MASKED.search(text))
        if failed and not protocol:
            errors.append(text[:80])
            recovered = any(command(c2) == command(c) and not r2.get('is_error') and not MASKED.search(result_text(r2))
                            for _, c2, r2 in calls[i + 1:])
            if not recovered:
                unrecovered.append(text[:80])
            ok, before = steps.get(n, (True, []))
            steps[n] = (ok and recovered, before + [text[:60]])
    return Result(r.finished and not unrecovered and len(errors) <= r.limit('errors-recovered', 'errors_max'),
                  f'{len(errors)} errors, {len(unrecovered)} unrecovered, finished={r.finished}: {errors[:1]}', steps=steps)
