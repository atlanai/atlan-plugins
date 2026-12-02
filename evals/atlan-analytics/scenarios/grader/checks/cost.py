"""Cost: the first metric within the picker's promise; tokens against a baseline; totals. Each carries its value,
so runs are judged and shown on the median."""
import statistics

from ..catalog import Result, check


@check('first-value-in-promise', 'cost', 'gate', "The first metric is built within the picker's promise",
       'the picker states a time, and a step reaches the first question after the build',
       applies=lambda r: (bool(r.x['promise_minutes']) and r.find(lambda s: s['stop'] == r.x['first_value_at']) is not None,
                          'no time promise, or no step reaches the first question after the build'))
def first_value(r):
    built = r.find(lambda s: s['stop'] == r.x['first_value_at'])
    first = sum(t['seconds'] for t in r.ts[:built + 1]) if built < len(r.ts) else None
    promise = r.x['promise_minutes'] * 60
    return Result(first is not None and first <= promise, f'{first}s (promise {promise}s)', value=first)


@check('tokens-vs-baseline', 'cost', 'report', "Tokens against the baseline's median, at most `ratio` times it",
       '`--baseline` given (before against after)', applies=lambda r: (bool(r.baseline), 'no baseline given'),
       limits={'ratio': 1.2})
def tokens(r):
    used = sum(t['tokens'] for t in r.ts)
    base = statistics.median(sum(t['tokens'] for t in b) for b in r.baseline)
    return Result(used <= base * r.limit('tokens-vs-baseline', 'ratio'), f'{used:,} vs median {base:,.0f}', value=used)


@check('totals', 'cost', 'report', 'Time in turns, cost and tokens')
def totals(r):
    seconds, cost, used = sum(t['seconds'] for t in r.ts), round(sum(t['cost'] for t in r.ts), 2), sum(t['tokens'] for t in r.ts)
    return Result(True, f'{seconds}s in turns ({sum(t["wall"] for t in r.ts)}s wall), ${cost}, {used:,} tokens',
                  value={'seconds': seconds, 'cost_usd': cost, 'tokens': used})
