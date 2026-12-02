"""Cost: the first metric within the picker's promise; tokens against a baseline; totals. Across runs each is
judged and shown on its median (the rows carry a value for that)."""
import statistics


def check(r, sheet):
    built = r.find(lambda s: s['stop'] == r.x['first_value_at'])
    first = sum(t['seconds'] for t in r.ts[:built + 1]) if built is not None and built < len(r.ts) else None
    promise = (r.x['promise_minutes'] or 0) * 60
    sheet.check('first-value-in-promise', first is not None and promise and first <= promise,
                f'{first}s (promise {promise}s)' if promise else 'the picker states no time', value=first)
    tokens, seconds, cost = sum(t['tokens'] for t in r.ts), sum(t['seconds'] for t in r.ts), round(sum(t['cost'] for t in r.ts), 2)
    if r.baseline:
        base = statistics.median(sum(t['tokens'] for t in b) for b in r.baseline)
        sheet.check('tokens-vs-baseline', tokens <= base * r.limits['tokens_vs_baseline'],
                    f'{tokens:,} vs median {base:,.0f}', value=tokens)
    wall = sum(t['wall'] for t in r.ts)
    sheet.check('totals', True, f'{seconds}s in turns ({wall}s wall), ${cost}, {tokens:,} tokens',
                value={'seconds': seconds, 'cost_usd': cost, 'tokens': tokens})
