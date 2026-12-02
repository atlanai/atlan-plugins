"""Failures: each tool error is followed by a later success of the same tool, and there are few of them."""
from ..catalog import Result, check
from ..runs import result_text


@check('errors-recovered', 'failures', 'gate', 'At most `errors_max` tool errors, each recovered; the run finished')
def errors_recovered(r):
    calls = [(n, c, res) for n, t in enumerate(r.ts, 1) for c in t['calls'] for res in t['results']
             if res.get('tool_use_id') == c.get('id')]
    errors, unrecovered, steps = [], [], {}
    for i, (n, c, res) in enumerate(calls):
        text = result_text(res)
        protocol = text.startswith('Exit code 3') or ('side view: ' in text and text.startswith('Exit code 1'))
        if res.get('is_error') and not protocol:
            errors.append(text[:80])
            recovered = any(c2['name'] == c['name'] and not r2.get('is_error') for _, c2, r2 in calls[i + 1:])
            if not recovered:
                unrecovered.append(text[:80])
            ok, before = steps.get(n, (True, []))
            steps[n] = (ok and recovered, before + [text[:60]])
    return Result(r.finished and not unrecovered and len(errors) <= r.limits['errors_max'],
                  f'{len(errors)} errors, {len(unrecovered)} unrecovered, finished={r.finished}: {errors[:1]}', steps=steps)
