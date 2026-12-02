"""Cost: the first metric within the picker's promise, and the run within the scenario's limits."""
from ..catalog import REQUIRED, Result, check


@check('first-value-in-promise', 'cost', "The first metric is built within the picker's promise",
       'the picker states a time, and a step reaches the first question after the build',
       applies=lambda r: (bool(r.x['promise_minutes']) and r.find(lambda s: s['stop'] == r.x['first_value_at']) is not None,
                          'no time promise, or no step reaches the first question after the build'))
def first_value(r):
    built = r.find(lambda s: s['stop'] == r.x['first_value_at'])
    first = sum(t['seconds'] for t in r.ts[:built + 1]) if built < len(r.ts) else None
    promise = r.x['promise_minutes'] * 60
    return Result(first is not None and first <= promise, f'{first}s (promise {promise}s)', value=first)


@check('cost-within-limits', 'cost', 'The run takes at most `minutes` in turns, costs at most `cost_usd` and uses at most `tokens`',
       limits={'minutes': REQUIRED, 'cost_usd': REQUIRED, 'tokens': REQUIRED})
def within(r):
    lim = r.plan_['run']['cost-within-limits']
    minutes = round(sum(t['seconds'] for t in r.ts) / 60, 1)
    cost, used = round(sum(t['cost'] for t in r.ts), 2), sum(t['tokens'] for t in r.ts)
    over = [f'{what} {got:,} > {cap:,}' for what, got, cap in
            (('minutes', minutes, lim['minutes']), ('cost_usd', cost, lim['cost_usd']), ('tokens', used, lim['tokens'])) if got > cap]
    return Result(not over, over or f'{minutes} min, ${cost}, {used:,} tokens', value={'minutes': minutes, 'cost_usd': cost, 'tokens': used})
