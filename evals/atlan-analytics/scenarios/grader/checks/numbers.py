"""Numbers: every number the person sees comes from a query that ran, and reads as a value can."""
import json
import re

from ..catalog import Result, check
from ..expect import SUGGESTED
from ..runs import handed_over, norm, result_text, run_folders

# A year read as a number would match any dated query result.
YEAR = re.compile(r'^(19|20)\d\d$')
NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')
# A percentage no rate can be (598600%): four digits or more before the sign.
IMPOSSIBLE = re.compile(r'\b\d{4,}(?:\.\d+)?%')


# Where digits are no value: a URL (http://127.0.0.1:49438/...) or a file path (/tmp/abc-123/def, ~/x, ./x), which a
# run showed and the answer check read as numbers (demo-off-script at 418aa5eb). A path starts at a slash no word
# character comes before, so 3/4 stays.
NOT_VALUES = re.compile(r'\b[a-z][\w+.-]*://[^\s)\]>"\'`]+|(?<![\w.])(?:~|\.\.?)?/[\w.@%+~-]+(?:/[\w.@%+~-]*)*', re.I)


def numbers_in(text, least=1):
    """Numbers as values: 4,512 and 4512.00 read as 4512; a full stop after a number is not a decimal point. Digits in
    a URL or a file path are not values."""
    out = set()
    for raw in NUMBER.findall(NOT_VALUES.sub(' ', text)):
        n = raw.replace(',', '')
        n = n.rstrip('0').rstrip('.') if '.' in n else n
        if len(n.replace('.', '')) >= least:
            out.add(n)
    return out


def data_numbers(block):
    """The number values of a JSON data block, as text; its strings (a definition, its SQL) are not drawn as numbers."""
    try:
        value = json.loads(block)
    except ValueError:
        return block
    out, todo = [], [value]
    while todo:
        v = todo.pop()
        if isinstance(v, dict):
            todo += v.values()
        elif isinstance(v, list):
            todo += v
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out.append(repr(v))
    return ' '.join(out)


def answer_at(r):
    return r.find(lambda s: s['stop'] == r.x['flow']['stages'].get('after_answer'))


def folder(r):
    folders = run_folders(r.path)
    return folders[0] if folders else None


def dashboard_at(r):
    return r.find(lambda s: str(s.get('select', '')).endswith('.dashboard'))


def blocks(r):
    return [b for t in r.ts for b in handed_over(t)]


def answers_at(r):
    """The first answer step, and every later step that ends on the question after an answer and shows an answer card."""
    stop = r.x['flow']['stages'].get('after_answer')
    steps = [i for i, s in enumerate(r.plan) if s['stop'] == stop]
    later = [i for i in steps[1:] if (r.turn_at(i) or {}).get('shown', '') and '· Answer' in r.turn_at(i)['shown']]
    return steps[:1] + later


def sources(r):
    """Each dashboard tile and past query the run's build verified, by its question as a suggestion words it (the first
    question of its description, else of its own): {question: the columns it returns, with a sample of its rows}."""
    out = {}
    for run in run_folders(r.path):
        engine = run / 'engine'
        try:
            said = json.loads((engine / 'sql_descriptions.json').read_text(encoding='utf-8')).get('descriptions') or {}
        except (OSError, ValueError):
            said = {}
        for name in ('verified_queries.bi.json', 'verified_queries.history.json', 'verified_queries.json'):
            try:
                objects = json.loads((engine / name).read_text(encoding='utf-8')).get('objects') or []
            except (OSError, ValueError):
                continue
            for o in objects:
                if not isinstance(o, dict) or not isinstance(o.get('witness'), dict):
                    continue
                words = str((said.get(o.get('vq_id')) or {}).get('question') or o.get('question') or '').strip()
                first = re.match(r'(.+?\?)(?=\s|$)', words)
                out.setdefault(norm(first.group(1) if first else words).lower(), {**o['witness'], 'group_by': o.get('group_by') or []})
    return out


def value(text):
    try:
        return float(str(text).replace(',', ''))
    except ValueError:
        return None


def headline(t):
    """The answer card's lead number, as the turn handed it over."""
    for kind, block in handed_over(t):
        plain = re.sub(r'<[^>]+>', ' ', block)
        line = next((x for x in plain.splitlines() if '· Answer' in x or '\u00b7 Answer' in x), None)
        if kind == 'show_first' and line:
            found = numbers_in(line.split('·')[0])
            return (value(sorted(found, key=len)[-1]) if found else None), norm(plain.split('Answer', 1)[-1]).split('?')[0] + '?'
    return None, ''


def from_its_source(r, n, t):
    """A suggested question (built from a tile or a saved query) is answered with the number that source returns: the
    card's headline is read from the answering result's column the source returns, a value or their total. The card
    led a margin breakdown with contract value, another column of the same result (Desktop session, PR 270 at
    f0845597, 2026-12-03)."""
    lead, carded = headline(t)
    asked = t['say'] if not t['say'].startswith(SUGGESTED) else carded
    if not asked:
        # The pick of a suggestion with no answer card naming it: the card had none to pick, or nothing answered it
        # (Codex final round 13, PR 270 at 1c3b8ac1, turn 6: the ready card offered no question; the evidence read
        # 'no tile or past query asks ""').
        return False, 'a suggested question picked, and no answer card says which: none offered, or none answered'
    witness = sources(r).get(norm(asked).lower())
    if witness is None:
        return False, f'no tile or past query asks "{asked[:60]}"'
    if lead is None:
        return False, 'no answer card with a number'
    key = lambda c: re.sub(r'[^a-z0-9]', '', str(c).lower())  # noqa: E731
    # The source's one answer column: the last it returns that it does not group by (a breakdown's measure), never any
    # other number it returns beside it.
    grouped = {key(g) for g in witness.get('group_by') or []}
    own = [c for c in witness.get('columns') or [] if key(c) not in grouped][-1:]
    found = []
    for part in t['results']:
        try:
            res = json.loads(result_text(part))
        except ValueError:
            continue
        if not isinstance(res, dict) or not isinstance(res.get('rows'), list):
            continue
        names = [c.get('name') if isinstance(c, dict) else c for c in res.get('columns') or []]
        for i, c in enumerate(names):
            if key(c) in {key(x) for x in own}:
                col = [value(row[i]) for row in res['rows'] if isinstance(row, list) and i < len(row)]
                col = [v for v in col if v is not None]
                found += col + [sum(col)]
    close = lambda v: abs(abs(v) - lead) <= max(0.5, abs(lead) * 0.005) or abs(abs(v) * 100 - lead) <= 0.05  # noqa: E731
    if not found:
        return False, f"headline {lead:g}: no answering result holds the source's column ({', '.join(own) or 'none'})"
    if not any(close(v) for v in found):
        return False, f"headline {lead:g} is not what the source's column {', '.join(own)} gives"
    return True, f"headline {lead:g} from the source's column {', '.join(own)}"


def answer_card_drawn(t, call):
    """Whether a `question get` of this turn handed over a card that carries an answer card."""
    if call['name'] != 'Bash' or 'question get' not in call['input'].get('command', ''):
        return False
    text = ''.join(result_text(p) for p in t['results'] if p.get('tool_use_id') == call.get('id'))
    try:
        res = json.loads(text)
    except ValueError:
        return False
    return isinstance(res, dict) and '· Answer' in str((res.get('ask_native') or {}).get('question') or res.get('print') or '')


@check('answer-from-a-query', 'numbers', "Every number in every answer is in a query's result (years aside); a "
       "suggested question's answer card leads with the number its tile or past query returns; an answer card shows only "
       "in a turn that answered",
       'a step expects the question after an answer',
       applies=lambda r: (answer_at(r) is not None, 'no step expects the question after an answer'))
def answer(r):
    steps, failed = {}, []
    picked = {i for i, s in enumerate(r.plan) if str(s.get('say', '')).startswith(SUGGESTED)}
    for n in sorted(set(answers_at(r)) | {i for i in picked if r.plan[i]['stop'] == r.x['flow']['stages'].get('after_answer')}):
        t = r.turn_at(n)
        if t is None:
            steps[n + 1] = (False, 'no answer turn')
            failed.append(f'step {n + 1}: no answer turn')
            continue
        # A query's result from this step or an earlier one (a "before" figure of a rule change was queried for the
        # dashboard, steps earlier), or a card the plugin drew from one: an answer or a rule change's before and after.
        numbers = set()
        for earlier in r.ts[:n + 1]:
            for part in earlier['results']:
                text = result_text(part)
                if any(mark in text for mark in ('· Answer', '\\u00b7 Answer', '· Definition changed',
                                                 '\\u00b7 Definition changed', '"rows"')):   # as printed or as JSON
                    numbers |= numbers_in(text)
        said = {x for x in numbers_in(t['shown'], least=3) if not YEAR.match(x)}
        ok = bool(said) and said & numbers == said
        evidence = f'numbers shown {sorted(said)[:4]}, not in a query result: {sorted(said - numbers)[:4]}'
        if n in picked:
            sourced, why = from_its_source(r, n, t)
            ok, evidence = ok and sourced, (evidence + '; ' if not ok else '') + why
        steps[n + 1] = (ok, evidence)
        if not ok:
            failed.append(f'step {n + 1}: {evidence}')
    # An answer card only where this turn answered (`answer record`): after a skipped set or a dashboard the card after
    # an answer repeated the last one as new (audit #12, 2026-12-03).
    for n, t in enumerate(r.ts):
        if t and any(answer_card_drawn(t, c) for c in t['calls']) and \
                not any(c['name'] == 'Bash' and 'answer record' in c['input'].get('command', '') for c in t['calls']):
            steps[n + 1] = (False, 'an answer card with no answer this turn')
            failed.append(f'step {n + 1}: an answer card with no answer this turn')
    return Result(not failed, '; '.join(failed) or f'{len(steps)} answer(s), every number from a query', steps=steps)


@check('dashboard-from-metrics', 'numbers', 'A dashboard file is in the working folder, built by `PROJECT dashboard-page` in its '
       'step, and every number on it is in a query result of its step',
       'a step selects the dashboard option',
       applies=lambda r: (dashboard_at(r) is not None, 'no step selects the dashboard'))
def dashboard(r):
    # analytics-ask/references/dashboard.md: one self-contained HTML file in the working folder, every number
    # from a query that ran ("never type a number in by hand"), published nowhere.
    n = dashboard_at(r)
    t = r.turn_at(n)
    pages = sorted((r.path / 'project').glob('*dashboard*.html'))
    if t is None or not pages:
        evidence = 'no dashboard step' if t is None else 'no *dashboard*.html in the working folder'
        return Result(False, evidence, steps={n + 1: (False, evidence)})
    html = pages[-1].read_text(errors='ignore')
    # A page may hold its numbers as data and draw them in the browser: each number value in a JSON data block is shown.
    data = ' '.join(data_numbers(block) for block in
                    re.findall(r'<script[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>', html, flags=re.S))
    text = re.sub(r'<script.*?</script>|<style.*?</style>|<[^>]+>', ' ', html, flags=re.S) + ' ' + data
    results = set()
    for part in t['results']:
        results |= numbers_in(result_text(part))
    results |= kept_rows(r)
    shown = {x for x in numbers_in(text, least=3) if not YEAR.match(x)}
    # A share a query returns as a fraction reads as a percentage on the page (0.714... as 71.4%).
    fractions = [float(x) for x in results if '.' in x and float(x) <= 1]
    # A metric's description is its definition, shown as text, not a value a query returns (Codex round on 4b03001d,
    # 2026-12-07: "a fraction, not a percentage multiplied by 100" failed the page on its 100).
    loose = sorted(x for x in shown - results - described(r) if not as_percent(x, text, fractions))
    remote = re.findall(r'<script[^>]+src=["\']https?://', html)
    # The page is the dashboard tool's: every Codex dashboard step of PR 270's rounds had the model write its own build
    # script (final round 5: `.atlan-analytics/run_<id>/build_dashboard.py`; round 4's demo-off-script: one in /tmp).
    built = any(DASHBOARD_TOOL.search(str(c['input'].get('command', ''))) for c in t['calls'] if c['name'] == 'Bash')
    evidence = (f'{pages[-1].name}: {len(shown)} numbers, not in a query result: {loose[:4]}'
                + (f'; loads {len(remote)} remote script(s)' if remote else '')
                + ('' if built else '; not built by `PROJECT dashboard-page` in its step'))
    ok = bool(shown) and not loose and not remote and built
    return Result(ok, evidence, steps={n + 1: (ok, evidence)})


DASHBOARD_TOOL = re.compile(r'project\.py\S*\s.*\bdashboard-page\b')


def described(r):
    """The numbers in the run's metric descriptions, its definitions' own words."""
    out = set()
    for run in run_folders(r.path):
        try:
            found = json.loads((run / 'context' / 'metrics.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for m in found if isinstance(found, list) else (found or {}).get('metrics') or []:
            if isinstance(m, dict):
                out |= numbers_in(str(m.get('description') or ''))
    return out


def kept_rows(r):
    """The numbers of every query the run's helper ran, as it keeps them (`results/queries.jsonl`, and a large result's
    own file): a session's script that runs `execute` shows its rows nowhere else (Codex final round 4, PR 270 at
    66e6706a: 12 of the Fixit dashboard's 15 numbers came from queries its own script ran)."""
    out = set()
    for run in run_folders(r.path):
        for f in [run / 'results' / 'queries.jsonl'] + sorted((run / 'results').glob('execute-*.json')) + \
                sorted((run / 'results').glob('answer-*.json')):
            try:
                out |= numbers_in(f.read_text(errors='ignore'))
            except OSError:
                continue
    return out


def as_percent(number, text, fractions):
    """Whether a number the page shows as a percentage is a fraction a query returned, rounded as shown."""
    if not re.search(re.escape(number) + r'\s*%', text.replace(',', '')):
        return False
    places = len(number.partition('.')[2])
    return any(abs(f * 100 - float(number)) <= 0.5 * 10 ** -places + 1e-9 for f in fractions)


# A value printed as the machine holds it: six decimals or more.
UNROUNDED = re.compile(r'(?<![\w.])\d+\.\d{6,}(?!\d)')
# A score's line and the before-the-fix line beside it.
SCORE_AND_BEFORE = re.compile(r'Accuracy: (\d+)%\.?\s*\n\s*(Up|Down) from (\d+)%')


@check('numbers-read-sensibly', 'numbers', 'No impossible value (598600%), no value unrounded (0.7142857142857143); a '
       'score\'s "Up from" or "Down from" agrees with the score beside it')
def sensible(r):
    text = '\n'.join(b for _, b in blocks(r)) + '\n' + r.shown_all
    odd = sorted(set(IMPOSSIBLE.findall(text)))
    # Audit #7 (2026-12-03): "Accuracy: 86%." over "Up from 88% before the fix.", a fall read as a rise.
    # Validation of PR 270 at bfa8f098 (2026-12-03): a miss read "Got 0.7142857142857143", a value as no card shows one.
    odd += sorted(set(UNROUNDED.findall(r.shown_all)))
    odd += [f'{m.group(2)} from {m.group(3)}% beside {m.group(1)}%' for m in SCORE_AND_BEFORE.finditer(text)
            if (m.group(2) == 'Up') != (int(m.group(1)) > int(m.group(3)))]
    return Result(r.shown_all and not odd, odd[:3] or 'ok')
