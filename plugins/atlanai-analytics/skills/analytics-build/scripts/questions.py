"""The flow's big questions and its last message, composed from the run's own files: where the context lives, after the checks,
what to ask, once it is ready, and what was built and how to use it, once the flow ends.

The agent asks exactly what this prints. Every count comes from the run; a demo's words come from its facts file,
and only on a run the journey records as a demo, so they never reach the person's own data. Without widgets the
text says, in sentences, what a card would: no bars, since a question's text is set in a proportional font.
"""
import os
from pathlib import Path
import re

import visuals
from run_facts import RunFacts, agent_name, count, read_json, report_name, sentence, short_name, their

# `{folder}` is the working folder a chat opens in to find the run.
SAVE_OPTIONS = (
    ('Save to Atlan Trident (Recommended)', 'Connect to Atlan and choose a workspace. Review and approve the definitions and SQL '
     'before sharing. Everyone with access can use the same metrics from any connected chat.'),
    ('Keep it on this machine', 'Ask from a chat opened in {folder}. No Atlan sign-in or upload. You can share later.'),
)


def _folder(f):
    """The working folder as the person finds it: its path, or by name when the path would not fit the ready block."""
    path = f.folder
    if not path:
        return 'this folder'
    return path if len(path) <= 40 else 'the %s folder' % Path(path).name


def _save_options(f):
    return [{'label': a, 'description': b.replace('{folder}', _folder(f))} for a, b in SAVE_OPTIONS]


def _demo(run, data):
    """A demo's facts, merged, or nothing when the journey does not record this run as a demo."""
    if read_json(Path(run) / 'interaction.json', dict, {}).get('flow') != 'demo':
        return {}
    if not data:
        from run_facts import demo_facts
        data = [demo_facts(run)]
    out = {}
    for item in data or []:
        if isinstance(item, dict):
            out.update({k: v for k, v in item.items() if k in ('firm',)})
            out.update(item.get('ready') or {})
    return out


def _review(n):
    return '%d %s your review' % (n, 'needs' if n == 1 else 'need')


def _where(f, demo):
    return '%s data' % their(demo.get('firm')) if demo.get('firm') else 'your %s data' % f.warehouse if f.warehouse else 'your data'


def _row(name, value):
    """One ready-block line, "- Label: value", readable in any font: a host shows the question in a proportional one, so
    no column is padded."""
    return ['- %s: %s' % (name, value)]


def _sources(f, demo):
    """What the build read, in words: "your Power BI dashboard and 110 past queries", else its tables."""
    chosen = f.inputs or {'bi': bool(f.dashboard), 'history': bool(f.history)}
    whose = their(demo.get('firm'))
    parts = (['%s %s dashboard' % (whose, f.dashboard['tool']) if f.dashboard.get('tool') else '%s dashboard' % whose]
             if chosen['bi'] and (f.dashboard or f.funnel.get('tiles')) else []) + (
        [count((f.history or {}).get('statements') or f.query_log, 'past query', 'past queries')]
        if chosen['history'] and ((f.history or {}).get('statements') or f.query_log) else [])
    # A warehouse build reads its tables in place, so no table was prepared here: count the ones it was scoped to. The
    # closing message said "from 0 tables" for a build that read one.
    tables = len(f.tables) or (f.scoped_tables if f.warehouse else 0)
    return ' and '.join(parts) or (count(tables, 'table') if tables else '%s data' % whose)


def _tested(f, c, demo):
    """The tests' result as one or two sentences: all passed, some need your review, or skipped; then how many match the
    dashboard's own formulas, when any were compared."""
    if f.checks_skipped:
        return "They aren't tested yet: you skipped the tests."
    where = _where(f, demo)
    if not f.checks_over:
        return 'They were tested on %s.' % where
    passed, look = c['passed'], c['need_look']
    if not look:
        said = 'It passed its test on %s.' % where if passed == 1 else 'Both passed their tests on %s.' % where \
            if passed == 2 else 'All %d passed their tests on %s.' % (passed, where)
    else:
        said = ('None passed yet on %s.' % where if not passed else '1 passed its test on %s.' % where if passed == 1
                else '%d passed their tests on %s.' % (passed, where)) + ' %s.' % _review(look)
    same, differ = _compared(c)
    if same or differ:
        said += ' %d of %d %s the dashboard\'s own formulas.' % (same, same + differ, 'matches' if same == 1 else 'match')
    return said


# The save question's own question, in the step's words ("Choose where to store your context").
STORE = 'Where do you want to store your context?'


def _validated(f, c, demo, by_tool=False, skipped=False, counted=False):
    """The validation as lines: what was checked and its result (all passed, some need your review), then what each
    check was, one line each and only the checks this run ran. Read-only or skipped stay one sentence. "Validated on
    Fixit's data: all passed." told a tester neither what was validated nor how (2026-11-27). `counted`: the line
    before already says how many metrics and saved queries there are, so this one does not again."""
    where = _where(f, demo)
    if skipped:
        return ['Not validated yet on %s: you skipped the tests.' % where]
    if by_tool:
        return ['Validated on %s, read-only.' % where]
    items = ' and '.join(x for x in (count(len(c['metrics']), 'metric') if c['metrics'] else '',
                                     count(c['queries'], 'saved query', 'saved queries') if c['queries'] else '') if x)
    look = c['need_look']
    result = ('all passed' if c['total'] > 1 else 'it passed') if not look else '%d passed, %s' % (
        c['passed'], _review(look)) if c['passed'] else 'none passed yet, %s' % _review(look)
    head = 'I checked them on %s: %s.' % (where, result) if counted else \
        'I checked your agent on %s: %s, %s.' % (where, items, result)
    return [head, ''] + _checks(f, c, where)


def _checks(f, c, where):
    """What each check was, from the run's own records: every item ran on the data; each metric made from a tile was
    set beside the number the tile's own formula gives on the same data (a dashboard file holds the formula, not the
    number it shows); and the engine's gates on the SQL it translated or mined, when they ran."""
    said = ['What I checked:', 'each one runs on %s and returns an answer' % where]
    tiles = [m for m in c['metrics'] if m.get('tile')]
    if tiles:
        said.append('the dashboard metric gives the same number as its tile\'s formula' if len(tiles) == 1 else
                     'the %d dashboard metrics give the same number as their tiles\' formulas' % len(tiles))
    gates = {}
    for x in f.engine_file('verify_report.json').get('checks') or []:
        if isinstance(x, dict) and x.get('object'):
            gates.setdefault(x.get('gate'), {}).setdefault(str(x['object']), []).append(x.get('status') == 'pass')
    tables = where[:-len(' data')] + ' tables' if where.endswith(' data') else 'the tables'
    bi = {str(o.get('vq_id')) for o in f.engine_file('verified_queries.bi.json').get('objects') or [] if isinstance(o, dict)}

    def which(objects):
        n = len(objects)
        if objects <= bi:
            return "the dashboard's tile" if n == 1 else "the dashboard's %d tiles" % n
        return count(n, 'saved query', 'saved queries')

    def passing(names):
        objects = set.intersection(*(set(gates[g]) for g in names)) if all(g in gates for g in names) else set()
        return objects, sum(all(all(gates[g][o]) for g in names) for o in objects)

    grounded, ok = passing(('column_grounding', 'literal_grounding'))
    if grounded:
        said.append('the SQL behind %s uses only columns and values found in %s%s' % (
            which(grounded), tables, '' if ok == len(grounded) else ' (%d of %d do)' % (ok, len(grounded))))
    faithful, ok = passing(('faithfulness',))
    if faithful:
        said.append(('its description says what that SQL actually counts' if faithful == grounded and len(faithful) == 1 else
                     'the descriptions of those %d say what their SQL actually counts' % len(faithful) if faithful == grounded else
                     'the descriptions of %s say what their SQL actually counts' % which(faithful))
                    + ('' if ok == len(faithful) else ' (%d of %d do)' % (ok, len(faithful))))
    # A question's text is set in a proportional font: each line short, a long one carried on under its bullet.
    out = [said[0]]
    for line in said[1:]:
        out += [('  • ' if i == 0 else '    ') + x for i, x in enumerate(visuals._wrap(line, 72))]
    return out


def _plain(text):
    """A card's exclusion in a person's words: a data value's underscores read as spaces, and a long list of values
    in brackets cut to its first three ("build, dig, haul and more"). Nothing is reworded: the side page holds it all."""
    text = re.sub(r'(?<![\w.])([a-z]+(?:_[a-z]+)+)(?![\w.])', lambda m: m.group(1).replace('_', ' '), str(text))

    def short(m):
        items = [x.strip() for x in re.split(r',\s*|\s+and\s+', m.group(1)) if x.strip()]
        rest = items and items[-1].lower().rstrip('.') in ('the rest', 'others', 'more', 'so on', 'etc')
        values = items[:-1] if rest else items
        if len(values) <= 3:
            return m.group(0)
        return '(%s and %s)' % (', '.join(values[:3]), 'more' if rest else '%d more' % (len(values) - 3))
    text = re.sub(r'\(([^()]*,[^()]*)\)', short, text).strip().rstrip('.')
    # After "Leaves out:", a closing "is excluded" says it twice.
    return re.sub(r'\s+(?:is|are) (?:excluded|left out|not counted)$', '', text)


def _built(run, f, demo, widget, data, engine_dir, source):
    """What was built, said once: the build's headline and what it answers from, then the side page's address. With
    widgets the build card above says all of it, so the text adds none. No bars: a question's text is set in a
    proportional font, where block characters break and wrap (0.9.75's save question)."""
    if widget:
        return [], []
    c = f.context
    spec = visuals.build_spec('build', run, data, engine_dir) or {}
    took = spec.get('took')
    head = ['Your %s is built%s.' % (agent_name(f, demo), ', in %d min' % took if took else ''),
            'It answers from %s and %s, built from %s.' % (count(len(c['metrics']), 'metric'),
                                                         count(c['queries'], 'saved query', 'saved queries'), source)]
    page = spec.get('page')
    return head, ([ALL_METRICS + ': %s' % page] if page else [])


ALL_METRICS = "Every metric and how it's calculated"
# A side page's address at the end of a line.
LOCAL_LINK = re.compile(r':\s*https?://(?:127\.0\.0\.1|localhost)[:/]\S*$')


def _asked(lines):
    """A question's text and its plain-chat form: (`question`, `plain`). A question tool shows its text as it is, so a
    side page's address there is a raw 127.0.0.1 string (Desktop session, PR 270 at 1c3b8ac1, 2026-12-04: the save
    card read "From 2 tiles: http://127.0.0.1:63743/..." and "Every metric and how it's calculated: http://..."). The
    side page opens on its own; the question names it, and plain chat, where a link opens, keeps the address."""
    plain = '\n'.join(lines)
    asked = [(ALL_METRICS + ': on the side page.' if x.startswith(ALL_METRICS) else LOCAL_LINK.sub('.', x))
             if LOCAL_LINK.search(x) else x for x in lines]
    return '\n'.join(asked), plain


def save(run, widget=False, data=None, engine_dir=None):
    """The save question, after every check has run: what was built, its validation, then where to store it."""
    f = RunFacts(run, engine_dir)
    if f.interaction.get('flow') == 'dashboard':
        return _dashboard_save(run, f, widget, data, engine_dir)
    demo = _demo(run, data)
    c = f.context
    # A warehouse's checks run with its own tool, each verdict recorded as it returns: until every one is, the agent adds
    # the line of results it holds.
    by_tool = bool(c) and not f.checks_here and not f.checks_over
    if not f.checks_over and not by_tool:
        # Before every item has its verdict, the counts would be false ("0/4 checked, 4 need a look").
        waiting = c['total'] - c['metrics_checked'] - c['queries_checked'] if c else None
        raise ValueError('Ask where the context lives once every check has run%s.' % (
            ': %d of %d still wait for their sample check. Run each; if one cannot run, record `PROJECT progress '
            '--stage preview --status running` and ask again, and it counts as needing a look' % (waiting, c['total'])
            if waiting else ''))
    # The copy budget (the team, 2026-11-22): each fact once, no bars, and no "Next:" line before the question.
    head, link = _built(run, f, demo, widget, data, engine_dir, _sources(f, demo))
    checked = _validated(f, c, demo, by_tool=by_tool, counted=bool(head))
    # A metric whose number differs from its tile's is said beside "all passed", never hidden by it.
    if visuals.mismatch(c['metrics']):
        checked[0] += ' ' + visuals.mismatch(c['metrics']) + '.'
    lines = head + checked + _one_metric(run, f, demo, widget) + ([''] + link if link else []) + ['', STORE]
    question, plain = _asked(lines)
    # The task list numbers the steps, so the header names this one: a second numbering disagreed with the list.
    return {'header': 'Save', 'question': question, 'plain': plain, 'options': _save_options(f),
            # Without widgets the text says what the build and checks cards would: they are not drawn again.
            'shown': [] if widget else ['build', 'context'], 'results': by_tool}


def _dashboard_save(run, f, widget, data, engine_dir):
    """The dashboard branch's save question: what was built, what each check was and its result, what was kept back and why,
    and the tiles that could not be built, one line each. The side page holds every detail."""
    import side_page
    c = f.context
    skipped = f.interaction.get('checks') == 'skip'
    by_tool = bool(c) and not f.checks_here and not f.checks_over
    if not (skipped or by_tool or f.checks_over):
        raise ValueError('Ask where the context lives once the checks have run, or once the person chose to skip them '
                         '(`PROJECT journey checks --answer skip`, their answer, never yours).')
    if not c:
        # d3, 2026-11-19: asked before the structural pass, this said "Built 0 metrics" for a build of 4.
        raise ValueError('Run `PROJECT check` first: the save question counts what the structural pass found, and before it '
                         'there is nothing to count.')
    report = report_name(f.report) or 'your dashboard'
    tiles = (f.funnel or {}).get('tiles')
    head, link = _built(run, f, {}, widget, data, engine_dir, '%s on %s' % (count(tiles, 'tile'), report) if tiles else report)
    checked = _validated(f, c, {}, by_tool=by_tool, skipped=skipped, counted=bool(head))
    # The tiles' formulas are one of the checks listed; a number that differs is said beside the result.
    if not (skipped or by_tool) and visuals.mismatch(c['metrics']):
        checked[0] += ' ' + visuals.mismatch(c['metrics']) + '.'
    after = []
    kept, n_kept = _kept(f)
    if kept:
        after.append('Held back: %s. No answer uses %s.' % (kept, 'it' if n_kept == 1 else 'these'))
        after.append('Fixing %s takes a rebuild.' % ('it' if n_kept == 1 else 'them'))
    cant = side_page.cant_build(f)
    if cant:
        after.append("%s stayed out. The side page says why." % count(len(cant), 'tile'))
    # Below the checks' list, a line of its own: run on under the last bullet, it read as one more check.
    lines = head + checked + ([''] if after and len(checked) > 1 else []) + after
    lines += ([''] + link if link else []) + ['', STORE]
    question, plain = _asked(lines)
    return {'header': 'Save', 'question': question, 'plain': plain, 'options': _save_options(f),
            'shown': [] if widget else ['build'], 'results': by_tool}


def _compared(c):
    """The metrics whose number sits beside a dashboard tile's own formula, as (how many match, how many differ)."""
    tiles = [m for m in (c or {}).get('metrics') or [] if m.get('tile')]
    same = sum(1 for m in tiles if m['tile'].get('same'))
    return same, len(tiles) - same


def _kept(f):
    """What the save held back, each reason with its count: "1 metric and 1 saved query (1 didn't match the
    dashboard's number, 1 left out a filter its tile always applies)", and how many items that is. Empty when nothing
    was held back."""
    import side_page
    h = side_page.held(f)
    if not (h['metrics'] or h['queries']):
        return '', 0
    held = ' and '.join(x for x in (count(h['metrics'], 'metric') if h['metrics'] else '',
                                    count(h['queries'], 'saved query', 'saved queries') if h['queries'] else '') if x)
    # One reason for all of them reads as a sentence: "6 saved queries that didn't match their tiles' formulas", never
    # the 6 twice ("6 saved queries (6 didn't match…)").
    one = re.fullmatch(r'(\d+) (.+)', h['why']) if ', ' not in h['why'] else None
    if one and int(one.group(1)) == h['metrics'] + h['queries']:
        return '%s that %s' % (held, one.group(2)), h['metrics'] + h['queries']
    return '%s (%s)' % (held, h['why']), h['metrics'] + h['queries']


def _one_metric(run, f, demo, widget=False):
    """The collection's review, in the question's own text: one checked metric in full, from the dashboard when there
    is one, with what it means, what it counts, where it came from and its check."""
    import side_page
    made = side_page.details(f)['metrics']
    m = next((x for x in made if x.get('status') == 'checked' and any(s['kind'] == 'tile' for s in (x.get('sources') or []))), None) or \
        next((x for x in made if x.get('status') == 'checked'), None)
    if not m:
        return []
    came = visuals._from({'tiles': sum(s['kind'] == 'tile' for s in (m.get('sources') or [])), 'queries': sum(s['kind'] == 'query' for s in (m.get('sources') or []))})
    # Named as in a sentence ("rework cost"), an acronym kept ("MRR"); the data it ran on is the line above's.
    name = str(m['name'])
    name = name[:1].lower() + name[1:] if name[1:2].islower() else name
    lines = ['', 'For example, %s%s' % (name, ': %s' % m['value'] if m.get('value') else '')]
    # Its first sentence, what it leaves out, and where it came from, each kept short: the side page holds the rest.
    first = re.split(r'(?<=[.!?])\s', str(m.get('description') or '').strip(), maxsplit=1)[0]
    lines += ['  ' + x for x in visuals._wrap(visuals._fit(first, 150), 74)]
    if m.get('leaves_out'):
        # Whole items only, on two lines at most: an item cut short reads as broken.
        out = 'Leaves out: ' + _plain(m['leaves_out'][0])
        for x in m['leaves_out'][1:2]:
            if len(out) + 2 + len(_plain(x)) <= 140:
                out += '; ' + _plain(x)
        lines += [('    ' if i else '  ') + x for i, x in enumerate(visuals._wrap(visuals._fit(out, 140), 72))]
    # A terminal opens the address; in the desktop app a link opens an outside browser, not the page beside the chat.
    page = None if widget else visuals.page_link(run, 'edit', {'metric': m['name']})
    if came:
        lines.append('  ' + came[:1].upper() + came[1:] + (': ' + page if page else '.'))
    return lines


# The longest question offered as an option.
LONGEST = 120


def _supported(made, limit=3, answered=None, longest=LONGEST):
    """Questions the checked context answers, in the words the build wrote for each: the dashboard's tiles first,
    then the past queries asked most, each only when its metric passed its check. Not the metrics or the question the
    answer just used: after gross sales, the next offer was gross sales again (2026-11-27). When every question runs
    past `longest`, the shortest are offered all the same: a card that drops them all offers nothing to pick (Codex
    final round 13, PR 270 at 1c3b8ac1, turn 5: each question the build wrote ran 125 to 175 characters, the ready card
    went out with no suggestion, and the pick of the first one had nothing to pick)."""
    picked = _offered(made, limit, answered, longest)
    return picked or (_offered(made, limit, answered, None) if longest else picked)


def _offered(made, limit, answered, longest):
    fits = (lambda text: True) if longest is None else (lambda text: len(text) <= longest)
    used, asked = answered or (set(), '')
    passed = [m for m in made['metrics'] if m.get('status') == 'checked' and str(m.get('name') or '').lower() not in used]
    picked, seen = [], {asked} if asked else set()
    for m in passed:
        # Its dashboard tile's wording first, else the shortest a past query has: an option reads at a glance.
        # A question in words only: an engine label such as "sum:amount:ok" is not one.
        # Up to 120 characters: a tile's own question ran 95 (a live run, 2026-11-22) and a 90 cap offered nothing.
        ranked = sorted((s for s in m.get('sources') or [] if str(s.get('question') or '').strip().endswith('?')
                         and fits(str(s.get('question')).strip())),
                        key=lambda s: (s['kind'] != 'tile', len(str(s.get('question')))))
        for s in ranked[:1]:
            q = str(s.get('question') or '').strip()
            if q.lower() not in seen:
                seen.add(q.lower())
                came = visuals._from({'tiles': sum(x['kind'] == 'tile' for x in (m.get('sources') or [])),
                                      'queries': sum(x['kind'] == 'query' for x in (m.get('sources') or []))})
                picked.append({'label': q, 'description': ' · '.join(x for x in (m['name'], came) if x)})
        if len(picked) == limit:
            break
    # Then the saved queries that passed their check, in their own words.
    for q in made['queries']:
        text = str(q.get('question') or '').strip()
        if len(picked) < limit and q.get('status') == 'checked' and text.endswith('?') and fits(text) and text.lower() not in seen:
            seen.add(text.lower())
            picked.append({'label': text, 'description': '%s · a saved query' % q['name']})
    return picked


def _answered(run):
    """The metrics and question of the answer just given, as the run's answer card recorded them."""
    last = read_json(Path(run) / 'answer.json', dict, {})
    used = {str(p.get('name') or '').lower() for p in last.get('proof') or [] if isinstance(p, dict)}
    used |= {str(n).lower() for n in last.get('metrics') or [] if isinstance(n, str)}
    return used - {''}, str(last.get('question') or '').strip().lower()


def _split(saved_items, f, run, data, engine_dir):
    """A part-way save by kind, "1 metric in Atlan; 1 metric and 2 saved queries on this machine", when the saved card's
    counts add up to what was saved. A bare "1 of 4" read as a count that disagreed with the card's (2026-11-22)."""
    try:
        spec = visuals.build_spec('saved', run, data, engine_dir)
        kept_m, kept_q = len(spec.get('metrics') or []), int(spec.get('queries') or 0)
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return None
    if kept_m + kept_q != saved_items:
        return None
    both = lambda m, q: ' and '.join(x for x in (count(m, 'metric') if m else '',
                                                count(q, 'saved query', 'saved queries') if q else '') if x)
    rest_m, rest_q = len(f.context['metrics']) - kept_m, f.context['queries'] - kept_q
    return both(kept_m, kept_q), both(rest_m, rest_q)


def _stored(f, demo, run=None, data=None, engine_dir=None):
    """Where the context lives and how to reach it later, as (where, how), from the run's own record of the save."""
    saved = f.publication if not f.local else {}
    whole = len(f.context['metrics']) + f.context['queries']
    # A demo's topic in its own words ("Questions about job margin"), not its focus label ("Job margin").
    answers = str(demo.get('answers') or '')
    # A dashboard is named as a person would: "ask about the Job Profit dashboard", never without "the". On the
    # dashboard branch it is the subject: its use case is a page list ("Sales report, Overview page").
    report = report_name(f.report)
    dashboard = f.interaction.get('flow') == 'dashboard'
    topic = (answers[len('Questions about '):] if answers.startswith('Questions about ') else '') or \
        (report if dashboard else '') or short_name(f.use_case) or report or '%s data' % their(demo.get('firm'))
    if saved:
        where = 'Saved to Atlan Trident' + (', in %s' % saved['workspace'] if saved.get('workspace') else '')
        if saved.get('items', whole) < whole:
            # A save that stopped part-way says what is where.
            where = '%d of %d saved to Atlan Trident, the rest stored on this machine' % (saved['items'], whole)
            split = _split(saved['items'], f, run, data, engine_dir) if run is not None else None
            if split:
                where = '%s saved to Atlan Trident%s; %s stored on this machine' % (
                    split[0], ', in %s' % saved['workspace'] if saved.get('workspace') else '', split[1])
        return where, ('open a chat with Analytics Agent, signed in to Atlan, with %s connected,'
                       % (f.warehouse or 'your warehouse')), topic
    return 'Stored on this machine, in %s' % (f.folder or 'this folder'), 'open a chat in that folder', topic


def _after_asking(f, accuracy):
    """What comes after asking, worded once for the ready question and the question after each answer."""
    tiles = f.report or (f.inputs or {}).get('bi') or f.dashboard.get('tool')
    # About a minute a question with both passes: a 20-question check took 15 to 25 minutes in two live runs. A check
    # draws its questions from the saved queries, at most 20: the joint run of 2026-11-25 said 20, found 11, took 12.
    questions = 8 if f.interaction.get('flow') == 'demo' else min(20, max((f.context or {}).get('queries') or 20, 1))
    check = [{'label': 'Check how accurate it is', 'description': 'Test your agent on questions %s, and see how many it '
              'gets right. I run the test with helper agents in this chat. About %d minutes.' % ('your dashboard already answers' if tiles else 'your team already asks',
                                                 questions)}] \
        if accuracy else []
    # Own data offers the dashboard here (the person's words, 2026-11-22); a demo keeps its own order, asking first.
    board = [{'label': 'Build a dashboard', 'description': "A dashboard page built from your agent's answers."}] \
        if f.interaction.get('flow') != 'demo' and not f.interaction.get('dashboard') else []
    done = {'label': 'I\'m done', 'description': 'Your context stays %s.' % (
        'saved in Atlan Trident' if f.publication and not f.local else 'stored on this machine')}
    return check, board, done


def after_answer(run, widget=False, data=None, engine_dir=None, accuracy=False):
    """The question after an answer in a setup run: another question, then what comes after asking. The joint run of
    2026-11-25 ended its answer on a line of text, and the person had to ask for the accuracy check."""
    f = RunFacts(run, engine_dir)
    import side_page
    check, board, done = _after_asking(f, accuracy)
    suggested = _supported(side_page.details(f), limit=4 - 1 - len(check) - len(board), answered=_answered(run))
    if os.environ.get('CLAUDE_CODE_ENTRYPOINT') == 'cli':
        # In a terminal, text just before a native question folds, and the answer is that text: what comes next is its
        # last line instead.
        parts = ['ask another question' + (', such as "%s"' % suggested[0]['label'] if suggested else '')]
        parts += ['check how accurate it is'] if check else []
        parts += ["build a dashboard from your agent's answers"] if board else []
        return {'text': 'Next: ' + (', '.join(parts[:-1]) + ', or ' + parts[-1] if len(parts) > 1 else parts[0]) + '.'}
    # Questions together, then what comes after asking: a check between two questions split them (Desktop, 2026-12-03).
    options = suggested + check + board + [done]
    # `plain` is the question for plain chat, which has no Other entry to type in.
    return {'header': 'Next', 'question': 'What next? Pick one, or type another question in Other.',
            'plain': 'What next? Pick one, or type another question.', 'options': options}


def ready(run, widget=False, data=None, engine_dir=None, accuracy=False, recap=False):
    """The ready question, once the context is stored: where it lives, how to reach it, then what to ask. The save
    question just said what was built, so this says it again only with `recap` (a resumed run, where the person has
    not seen the save question in this chat). With `accuracy`, the accuracy check is available and has not run."""
    f = RunFacts(run, engine_dir)
    demo = _demo(run, data)
    c = f.context
    if not c:
        raise ValueError('Ask what to ask once the context is saved or kept.')
    if not f.local and not f.publication:
        # The run must know where the context lives: kept without being recorded, the question loses what was kept.
        raise ValueError('Record where the context lives first: run `PROJECT journey keep-local` when the person kept it on '
                         'this machine, or finish the save to Atlan Trident; then ask again.')
    spec = visuals.build_spec('saved', run, data, engine_dir)
    # The save question already gave the validation's result: the saved card in this text leaves it out.
    spec.pop('total', None)
    shown = '' if widget else visuals.render('saved', spec, plain=True)
    import side_page
    made = side_page.details(f)
    lines = ([shown, ''] if shown else [])
    if recap:
        lines += ['Your %s is ready.' % agent_name(f, demo),
                  'It answers from %s and %s, built from %s.' % (count(len(c['metrics']), 'metric'),
                                                                 count(c['queries'], 'saved query', 'saved queries'),
                                                                 _sources(f, demo)),
                  _tested(f, c, demo), '']
    where, how, topic = _stored(f, demo, run, data, engine_dir)
    lines.append('%s. To use it later, %s and ask about %s.' % (where, how, topic))
    if demo.get('tour'):
        lines.append('To tour the demo data: %s shows the firm and its data.' % demo['tour'])
    # One the save held back is said once, under "Held back", as the side page counts it: the review's run counted a
    # failed, held-back metric in both lines.
    held = [] if f.interaction.get('flow') == 'demo' else [x for x in made['metrics'] + made['queries']
                                                           if x.get('status') == 'look' and x.get('stage') != 'kept']
    if held:
        n_metrics = sum(1 for x in held if x in made['metrics'])
        what = ' and '.join(w for w in (count(n_metrics, 'metric') if n_metrics else '',
                                        count(len(held) - n_metrics, 'saved query', 'saved queries') if len(held) > n_metrics else '') if w)
        lines.append('Needs your review: %s %s. The side page says why.%s'
                     % (what, 'didn\'t pass its test' if len(held) == 1 else 'didn\'t pass their tests',
                        # Kept on this machine, they stay in what your agent answers from.
                        ' %s can still be used here, so check answers that name %s.' % (
                            ('It', 'it') if len(held) == 1 else ('They', 'them')) if f.local else ''))
    kept, n_kept = ('', 0) if f.interaction.get('flow') == 'demo' else _kept(f)
    if kept:
        lines.append('Held back: %s. No answer uses %s.' % (kept, 'it' if n_kept == 1 else 'these'))
    # At most four options: questions first, then what comes after asking. The person's own question goes in the
    # host's free-text entry ("Other"), which the text names: an "Ask your own question" option led nowhere.
    check, board, done = _after_asking(f, accuracy)
    # A demo's ready card offers up to three suggested questions only, as main's demo does: the check, the dashboard and
    # done come on the card after an answer (the owner's Desktop run, PR 270 at b2624d3c: this card offered the check
    # and I'm done).
    questions_only = f.interaction.get('flow') == 'demo'
    if questions_only:
        check = []
    # A build started from the person's own question offers that question first, until it is answered.
    own = [{'label': 'Answer my question', 'description': f.interaction['question']}] \
        if f.interaction.get('question') and not f.interaction.get('asked') else []
    suggested = own + _supported(made, limit=4 - 1 - len(check) - len(board) - len(own))
    options = suggested + check + board   # questions together, then what comes after asking
    if options and not questions_only:
        options.append(done)
    # With nothing to pick, no native question: the text ends on the question and the person types.
    # `plain` is the question for plain chat, which has no Other entry to type in.
    native, plain = (('Pick one, or type your own in Other.', 'Pick one, or type your own.') if suggested else
                     ('Type it in Other, or pick what\'s next.', 'Type it, or pick what\'s next.') if options else ('', ''))
    asked = '\n'.join(lines + ['', 'What would you like to ask?'])
    return {'header': 'Ask', 'question': ' '.join(x for x in (asked, native) if x),
            'plain': ' '.join(x for x in (asked, plain) if x),
            'options': options, 'shown': ['saved'] if shown else []}


def close(run, widget=False, data=None, engine_dir=None, score=None, scored=None):
    """The last message of a finished flow: what was built, and how to use it from now on. No question and no banner:
    the celebration was at the result. `score` and `scored` are the accuracy check's percentage and question count,
    when it ran."""
    f = RunFacts(run, engine_dir)
    demo = _demo(run, data)
    c = f.context
    if not c or not (f.local or f.publication):
        raise ValueError('Close the flow once the context is stored: on this machine or saved to Atlan Trident.')
    import side_page
    made = side_page.details(f)
    # The save question and the ready recap already said why: the closing line says only where it stands.
    validated = ('not validated yet' if f.checks_skipped else
                 'validated on %s' % _where(f, demo) + (', %s' % _review(c['need_look']) if c.get('need_look') else ''))
    # "Ready" only once it was validated: beside "not validated yet" it contradicted itself (2026-11-23).
    lines = ['Your %s is built%s.' % (agent_name(f, demo), '' if f.checks_skipped else ' and ready'), '', 'What you have',
             '- %s and %s from %s, %s.' % (count(len(c['metrics']), 'metric'),
                                           count(c['queries'], 'saved query', 'saved queries'), _sources(f, demo), validated)]
    if score is not None and scored:
        lines.append('- Accuracy: %d%% on %s.' % (score, 'its test question' if scored == 1 else '%d test questions' % scored))
    # What the flow built after the context is part of what the person has: the closing message left the dashboard out.
    if f.interaction.get('dashboard_result') == 'built':
        lines.append("- A dashboard built from your agent's answers.")
    where, how, topic = _stored(f, demo, run, data, engine_dir)
    example = next(iter(_supported(made, limit=1)), {}).get('label')
    local = f.local or not f.publication
    lines += ['', 'How to use it']
    # A quoted example ends the line on its own question mark, as the person would type it.
    like = ', like "%s"' % example if example else '.'
    if local:
        lines.append("- It's stored on this machine, in %s. Open a chat in that folder and ask anything about "
                     '%s%s' % (f.folder or 'this folder', topic, like))
    else:
        lines.append('- %s. To ask it, %s and ask anything about %s%s' % (where, how, topic, like))
    lines.append('- When a question goes beyond its metrics, it says so, writes its own SQL and names what it assumed.')
    if local:
        lines.append('- To share it with your team, save it to Atlan Trident: in that folder, say "save my agent to Atlan Trident".')
    return {'text': '\n'.join(lines)}
