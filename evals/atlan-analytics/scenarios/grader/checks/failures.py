"""Failures: each tool error is followed by a later success of the same tool, and there are few of them."""
from ..runs import result_text


def check(r, sheet):
    calls = [(c, res) for t in r.ts for c in t['calls'] for res in t['results'] if res.get('tool_use_id') == c.get('id')]
    errors, unrecovered = [], []
    for i, (c, res) in enumerate(calls):
        text = result_text(res)
        protocol = text.startswith('Exit code 3') or ('side view: ' in text and text.startswith('Exit code 1'))
        if res.get('is_error') and not protocol:
            errors.append(text[:80])
            if not any(c2['name'] == c['name'] and not r2.get('is_error') for c2, r2 in calls[i + 1:]):
                unrecovered.append(text[:80])
    sheet.check('errors-recovered', r.finished and not unrecovered and len(errors) <= r.limits['errors_max'],
                f'{len(errors)} errors, {len(unrecovered)} unrecovered, finished={r.finished}: {errors[:1]}')
