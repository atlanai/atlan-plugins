"""Trim the Ticketfuddle demo data to a fraction of its orders, keeping every event, every story
the data tells and every reference whole. Usage: trim_box_office.py WHOLE_DIR OUT_DIR FRACTION HISTORY_DIVISOR"""
import collections, csv, hashlib, io, json, sys
from pathlib import Path

src, out, f, div = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])

def read(name):
    with open(src / 'data' / f'{name}.csv', newline='') as fh:
        r = list(csv.reader(fh))
    return r[0], [dict(zip(r[0], row)) for row in r[1:]]

def h(key):  # a stable draw in [0, 1)
    return int(hashlib.sha256(key.encode()).hexdigest()[:12], 16) / 16**12

T = {n: read(n) for n in ('artists', 'customers', 'events', 'fee_schedule', 'orders', 'payments',
                          'refunds', 'scans', 'tickets', 'venues')}
orders = T['orders'][1]; tickets = T['tickets'][1]; payments = T['payments'][1]
refunds = T['refunds'][1]; scans = T['scans'][1]; customers = T['customers'][1]
by_order = collections.defaultdict(list)
for t in tickets: by_order[t['order_id']].append(t)
ticket_order = {t['ticket_id']: t['order_id'] for t in tickets}
cust = {c['customer_id']: c for c in customers}
pay = {p['order_id']: p for p in payments}

keep = set()
# The bot ring and closed accounts are each a story of a handful of people: keep all their orders.
# Internal accounts (comps and guest lists) are sampled like everyone else.
keep |= {o['order_id'] for o in orders
         if cust[o['customer_id']]['account_status'] in ('bot_suspected', 'closed')}
# Cards and devices shared between customers are the fraud story: keep each ring whole.
for field in ('card_fingerprint', 'device_id'):
    ring = collections.defaultdict(set)
    for o in orders:
        v = pay.get(o['order_id'], {}).get(field)
        if v: ring[v].add(o['customer_id'])
    shared = {v for v, cs in ring.items() if len(cs) > 1}
    keep |= {o['order_id'] for o in orders if pay.get(o['order_id'], {}).get(field) in shared}
# Each rare case keeps at least three examples, so a question about it still has an answer.
def floor(label, ids, n=3):
    ids = sorted(set(ids), key=lambda i: h('floor:' + i))
    have = [i for i in ids if i in keep]
    keep.update(ids[:max(0, n - len(have))] if len(have) < n else [])
refund_reason = {r['order_id']: r['reason'] for r in refunds}
for status in {o['status'] for o in orders}:
    floor('status', [o['order_id'] for o in orders if o['status'] == status])
for combo in {(o['channel'], o['delivery_method']) for o in orders}:
    floor('channel', [o['order_id'] for o in orders if (o['channel'], o['delivery_method']) == combo])
for reason in set(refund_reason.values()):
    floor('refund', [o for o, r in refund_reason.items() if r == reason])
for result in {s['result'] for s in scans}:
    floor('scan', [ticket_order[s['ticket_id']] for s in scans if s['result'] == result])
for kind in {(t['ticket_type'], t['tier'], t['is_comp']) for t in tickets}:
    floor('ticket', [t['order_id'] for t in tickets if (t['ticket_type'], t['tier'], t['is_comp']) == kind])
for ev in {o['event_id'] for o in orders}:
    floor('event', [o['order_id'] for o in orders if o['event_id'] == ev])
# Resale orders sell on a share of each event's resold tickets.
resales = [o for o in orders if o['channel'] == 'resale']
target = round(len(resales) * f) - sum(1 for o in resales if o['order_id'] in keep)
for o in sorted((o['order_id'] for o in resales if o['order_id'] not in keep), key=lambda i: h('order:' + i))[:max(0, target)]:
    keep.add(o)
# A resale names the ticket it resold: keep the order that ticket came from, to the end of the chain.
while True:
    more = {ticket_order[t['resale_of_ticket_id']] for o in keep for t in by_order[o]
            if t['resale_of_ticket_id']} - keep
    if not more: break
    keep |= more

# Then each event fills up to its share of the primary tickets it sold, so sell-through, the
# demand nights and the sold-out show read as they did.
primary = collections.Counter(t['event_id'] for t in tickets if t['ticket_type'] == 'primary')
def sold(ev): return sum(1 for o in keep for t in by_order[o] if t['event_id'] == ev and t['ticket_type'] == 'primary')
for ev in sorted(primary):
    target, have = round(primary[ev] * f), sold(ev)
    for o in sorted((o['order_id'] for o in orders if o['event_id'] == ev and o['order_id'] not in keep),
                    key=lambda i: h('order:' + i)):
        if have >= target: break
        n = sum(1 for t in by_order[o] if t['ticket_type'] == 'primary')
        if have + n > target: continue
        keep.add(o); have += n
kept_tickets = {t['ticket_id'] for t in tickets if t['order_id'] in keep}
rows = {
    'orders': [o for o in orders if o['order_id'] in keep],
    'tickets': [t for t in tickets if t['order_id'] in keep],
    'payments': [p for p in payments if p['order_id'] in keep],
    'refunds': [r for r in refunds if r['order_id'] in keep],
    'scans': [s for s in scans if s['ticket_id'] in kept_tickets],
}
buyers = {o['customer_id'] for o in rows['orders']}
rows['customers'] = [c for c in customers if c['customer_id'] in buyers or c['account_status'] != 'active'
                     or h('customer:' + c['customer_id']) < f]
# Capacities shrink with the sales, so sell-through reads as it did.
def cap(v): return str(max(1, round(int(v) * f))) if v else v
rows['events'] = [dict(e, capacity=cap(e['capacity'])) for e in T['events'][1]]
rows['venues'] = [dict(v, capacity=cap(v['capacity'])) for v in T['venues'][1]]
for name in ('artists', 'fee_schedule'):
    rows[name] = T[name][1]

(out / 'data').mkdir(parents=True, exist_ok=True)
for name, (header, _) in T.items():
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(header)
    for r in rows[name]: w.writerow([r[c] for c in header])
    (out / 'data' / f'{name}.csv').write_text(buf.getvalue())

# Past queries: every statement keeps every analyst who ran it, and repeats shrink by `div`.
hist = [json.loads(l) for l in open(src / 'history/query_history.jsonl') if l.strip()]
runs = collections.defaultdict(list)
for r in hist: runs[(r['statement_text'], r['executed_by'])].append(r)
keep_rows = set()
for v in runs.values():
    n = max(1, round(len(v) / div))
    step = len(v) / n
    keep_rows |= {id(v[int(i * step)]) for i in range(n)}
(out / 'history').mkdir(exist_ok=True)
(out / 'history/query_history.jsonl').write_text(
    ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in hist if id(r) in keep_rows))
