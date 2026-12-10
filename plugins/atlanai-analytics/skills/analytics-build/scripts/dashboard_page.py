"""The dashboard page: a tile for each of the run's metrics, one breakdown and its chart, every number a query's result.

Every Codex dashboard step of PR 270's scenario rounds had the model write its own build script and its own SQL from
the metric cards (in /tmp, in `.atlan-analytics/`, or in the run folder: final round 5, `build_dashboard.py`): the page
is the same work every time, so a tool does it. The model's judgement is the breakdown: which metric, by which of its
declared dimensions, in which order. Each tile is the metric's own statement (its formula over its source and
mandatory filters, as its check runs it); the breakdown groups that statement by the dimension the request names.
"""
import html
import json
import re
from pathlib import Path

PLACEHOLDER = re.compile(r'\{\{\s*([A-Za-z_][A-Za-z_0-9]*)\s*\}\}')
CURRENCY = {'GBP': '£', 'USD': '$', 'EUR': '€', 'JPY': '¥', 'INR': '₹'}
BREAKDOWN_ROWS = 30


class PageError(ValueError):
    pass


def _from(definition):
    """The FROM clause the metric's statement uses (the card's source, aliased as it names itself)."""
    source = definition.get('source') or {}
    frm = str(source.get('sql') or '').strip() or str(source.get('table') or source.get('entity') or '').strip()
    if frm.startswith('(') and frm.endswith(')') and source.get('alias'):
        frm += ' AS "%s"' % str(source['alias']).replace('"', '""')
    return frm


def tile_sql(definition):
    formula = str(definition.get('formula') or '').strip()
    frm = _from(definition)
    if not formula or not frm:
        return ''
    filters = [str(f).strip() for f in definition.get('mandatory_filters') or [] if str(f).strip()]
    return 'SELECT %s AS "value"\nFROM %s' % (formula, frm) + ('\nWHERE ' + '\n  AND '.join(filters) if filters else '')


def breakdown_sql(definition, dimension, order):
    """The metric's statement grouped by one of its declared dimensions, with the join that dimension declares."""
    formula, frm = str(definition.get('formula') or '').strip(), _from(definition)
    join = ''
    if dimension.get('required_join'):
        found = next((j for j in definition.get('joins') or [] if j.get('name') == dimension['required_join']), None)
        if not found or not found.get('to') or not found.get('sql'):
            raise PageError('The dimension "%s" needs the join "%s", which its metric does not declare. Choose another '
                            'dimension.' % (dimension['name'], dimension['required_join']))
        join = '\nJOIN %s ON %s' % (found['to'], found['sql'])
    filters = [str(f).strip() for f in definition.get('mandatory_filters') or [] if str(f).strip()]
    return ('SELECT %s AS "label", %s AS "value"\nFROM %s%s' % (dimension['sql'], formula, frm, join)
            + ('\nWHERE ' + '\n  AND '.join(filters) if filters else '')
            + '\nGROUP BY 1\nORDER BY 2 %s' % ('ASC' if order == 'asc' else 'DESC'))


def bind(sql, definition, kind):
    """Trident placeholders as the local engine's own bindings, each with the default the source declares."""
    needed = set(PLACEHOLDER.findall(sql))
    defaults = {p['name']: p['default'] for p in (definition.get('source') or {}).get('parameters', []) if 'default' in p}
    missing = sorted(needed - defaults.keys())
    if missing:
        raise PageError('needs a value for ' + ', '.join(missing))
    marker = '$' if kind == 'duckdb' else ':'
    return PLACEHOLDER.sub(lambda m: marker + m.group(1), sql), {k: defaults[k] for k in needed}


def fmt(value, unit):
    """A value as the page shows it. Geometry aside, the page shows nothing a query did not return: a fraction reads as
    its percentage, money to the penny it came back with."""
    if value is None:
        return 'No value'
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    unit = str(unit or '')
    if unit.lower() in ('fraction', 'ratio', 'share'):
        return '%.1f%%' % (value * 100)
    sign = '-' if value < 0 else ''
    number = abs(value)
    text = '{:,.0f}'.format(number) if float(number).is_integer() else '{:,.2f}'.format(number)
    if re.fullmatch(r'[A-Z]{3}', unit):
        return sign + (CURRENCY.get(unit) or unit + ' ') + text
    return sign + text + (' ' + unit if unit and unit.lower() not in ('number', 'count', 'decimal', 'integer') else '')


def _link(name, links):
    url = (links or {}).get(name)
    return url if isinstance(url, str) and re.fullmatch(r'https://[^\s"<>]+', url) else None


def render(title, tiles, breakdown):
    e = html.escape
    cards = []
    for t in tiles:
        name = '<a href="%s">%s</a>' % (e(t['link']), e(t['metric'])) if t.get('link') else e(t['metric'])
        cards.append('<article class="tile"><h3>%s</h3><div class="value">%s</div>%s</article>' % (
            name, e(t['shown']), '<p>%s</p>' % e(t['description']) if t.get('description') else ''))
    section = ''
    if breakdown:
        rows = breakdown['rows']
        values = [r['value'] for r in rows if isinstance(r['value'], (int, float)) and not isinstance(r['value'], bool)]
        top = max([abs(v) for v in values] or [1]) or 1
        neg = any(v < 0 for v in values)
        bars, y = [], 0
        for r in rows:
            v = r['value'] if isinstance(r['value'], (int, float)) and not isinstance(r['value'], bool) else 0
            # Coordinates are geometry only: the bar's length, never a number shown.
            width = abs(v) / top * (230 if neg else 460)
            x = (240 + (0 if v >= 0 else -width)) if neg else 0
            bars.append('<g transform="translate(0 %d)"><text class="lab" x="0" y="14">%s</text>'
                        '<rect class="%s" x="%.1f" y="2" width="%.1f" height="16" rx="3"/>'
                        '<text class="num" x="%.1f" y="14">%s</text></g>' % (
                            y, e(str(r['label'])), 'bar neg' if v < 0 else 'bar', 200 + x, width,
                            200 + x + width + 6 if v >= 0 else 200 + x - 6, e(r['shown'])))
            y += 24
        table = ''.join('<tr><td>%s</td><td class="r">%s</td></tr>' % (e(str(r['label'])), e(r['shown'])) for r in rows)
        section = ('<section><h2>%s</h2><svg viewBox="0 0 760 %d" role="img" aria-label="%s">%s</svg>'
                   '<table><thead><tr><th>%s</th><th class="r">%s</th></tr></thead><tbody>%s</tbody></table></section>') % (
            e(breakdown['title']), max(y, 24), e(breakdown['title']), ''.join(bars), e(breakdown['by']), e(breakdown['metric']), table)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
            'initial-scale=1"><meta name="generator" content="atlan-analytics dashboard-page"><title>%s</title><style>'
            ':root{--bg:#fff;--fg:#1f2328;--muted:#5b616b;--card:#f6f7f9;--line:#e3e6ea;--bar:#2a5bd7;--neg:#c2410c}'
            '@media (prefers-color-scheme:dark){:root{--bg:#18191b;--fg:#e8e9eb;--muted:#a1a6ad;--card:#222326;'
            '--line:#33353a;--bar:#7aa2ff;--neg:#fb923c}}'
            'body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,-apple-system,sans-serif}'
            'main{max-width:1080px;margin:0 auto;padding:24px 16px}h1{font-size:24px;margin:0 0 20px}'
            'h2{font-size:17px;margin:28px 0 12px}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}'
            '.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}'
            '.tile h3{font-size:13px;font-weight:600;color:var(--muted);margin:0 0 6px}.tile a{color:inherit}'
            '.value{font-size:24px;font-weight:650}.tile p{font-size:13px;color:var(--muted);margin:8px 0 0}'
            'svg{width:100%%;height:auto}.lab,.num{font-size:12px;fill:var(--fg)}.num{fill:var(--muted)}'
            '.bar{fill:var(--bar)}.bar.neg{fill:var(--neg)}table{border-collapse:collapse;width:100%%;margin-top:12px}'
            'td,th{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left}.r{text-align:right}'
            '</style></head><body><main><h1>%s</h1><div class="grid">%s</div>%s</main></body></html>') % (
        html.escape(title), html.escape(title), ''.join(cards), section)


def build(project, request, execute, keep):
    """The page's tiles and breakdown from the run's metrics. `execute(sql, parameters, limit)` runs one statement on
    the run's local data; `keep(result)` keeps its rows in the run. On a warehouse the host's read-only tool runs the
    statements this returns, and the same request comes back with their rows as `results`. Writes the page into the
    working folder when the request names a file, and returns what it shows."""
    if not isinstance(request, dict):
        raise PageError('Send a JSON object: {"title", "breakdown": {"metric", "by", "order"}, "file", "links"}.')
    metrics = project.read(project.context / 'metrics.json') if (project.context / 'metrics.json').exists() else []
    if not metrics:
        raise PageError('This run has no metrics yet: build them before the dashboard.')
    by_name = {m.get('name'): m for m in metrics}
    binding = project.execution_binding() or {}
    kind = binding.get('kind')
    if kind not in ('duckdb', 'sqlite', 'warehouse'):
        raise PageError('This run has no data to query yet: bind its database or record its warehouse first.')
    statements = []   # (key, sql, parameters, limit), or the reason a tile's statement cannot be made
    for m in metrics:
        definition = m.get('definition') or {}
        try:
            sql = tile_sql(definition)
            if not sql:
                raise PageError('has no formula or source')
            statements.append(('metric:' + str(m.get('name')),) + _bound(sql, definition, kind) + (2,))
        except PageError as exc:
            statements.append(('metric:' + str(m.get('name')), None, str(exc), 0))
    asked = request.get('breakdown')
    if asked:
        if not isinstance(asked, dict) or asked.get('metric') not in by_name:
            raise PageError('Name the breakdown\'s metric as the run names it: ' + ', '.join(sorted(map(str, by_name))) + '.')
        definition = by_name[asked['metric']].get('definition') or {}
        dims = {d.get('name'): d for d in definition.get('dimensions') or [] if d.get('sql')}
        if asked.get('by') not in dims:
            raise PageError('Break "%s" down by one of its dimensions: %s.' % (asked['metric'], ', '.join(sorted(dims)) or 'it declares none'))
        if asked.get('order', 'desc') not in ('asc', 'desc'):
            raise PageError('Give "order" as "asc" (smallest first, such as the jobs that lost most) or "desc".')
        statements.append(('breakdown',) + _bound(breakdown_sql(definition, dims[asked['by']], asked.get('order', 'desc')),
                                                  definition, kind) + (BREAKDOWN_ROWS,))
    results = {}
    if kind == 'warehouse':
        given = request.get('results') if isinstance(request.get('results'), dict) else {}
        due = [s for s in statements if s[1] is not None and s[0] not in given]
        if due:
            return {'status': 'run_on_warehouse',
                    'statements': [{'key': k, 'sql': q, 'parameters': p, 'limit': n} for k, q, p, n in due],
                    'next': 'Run each statement once with the recorded read-only tool (%s), binding each {{parameter}} '
                            'natively, then send this same request again with "results": {"<key>": {"rows": [[...]]}} '
                            'for every key, the rows as the tool returned them, or {"error": "<why>"}.'
                            % binding.get('tool', 'the warehouse query tool')}
        for key, _sql, _p, _n in statements:
            got = given.get(key)
            if isinstance(got, dict) and isinstance(got.get('rows'), list):
                results[key] = {'rows': got['rows']}
                keep(results[key])
            elif key in given:
                results[key] = {'error': str((got or {}).get('error') if isinstance(got, dict) else got)[:200]}
    else:
        for key, sql, parameters, limit in statements:
            if sql is None:
                continue
            try:
                results[key] = execute(sql, parameters, limit)
                keep(results[key])
            except Exception as exc:   # noqa: BLE001 - one metric that will not run is named, the rest are drawn
                if key == 'breakdown':
                    raise PageError('The breakdown did not run: ' + str(exc)[:200]) from exc
                results[key] = {'error': str(exc)[:200]}
    tiles, failed = [], []
    for (key, sql, why, _n), m in zip(statements, metrics):
        definition = m.get('definition') or {}
        unit = (definition.get('output') or {}).get('unit')
        got = results.get(key, {'error': why if sql is None else 'no result'})
        rows = got.get('rows') or []
        tile = {'metric': m.get('name'), 'description': m.get('description') or '', 'unit': unit,
                'link': _link(m.get('name'), request.get('links')),
                'value': rows[0][0] if rows and rows[0] else None}
        if 'error' in got:
            failed.append({'metric': m.get('name'), 'reason': got['error']})
        tile['shown'] = 'Not available' if 'error' in got else fmt(tile['value'], unit)
        tiles.append(tile)
    breakdown = None
    if asked:
        got = results.get('breakdown') or {}
        if 'error' in got:
            raise PageError('The breakdown did not run: ' + got['error'])
        unit = ((by_name[asked['metric']].get('definition') or {}).get('output') or {}).get('unit')
        breakdown = {'metric': asked['metric'], 'by': asked['by'], 'order': asked.get('order', 'desc'),
                     'title': str(asked.get('title') or '%s by %s' % (asked['metric'], asked['by'])),
                     'rows': [{'label': r[0], 'value': r[1], 'shown': fmt(r[1], unit)} for r in got.get('rows') or []]}
    title = str(request.get('title') or 'Dashboard')
    out = {'status': 'ok', 'title': title, 'tiles': [{k: t[k] for k in ('metric', 'value', 'shown', 'unit')} for t in tiles],
           'breakdown': breakdown, 'failed': failed}
    name = request.get('file')
    if name:
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*\.html', name):
            raise PageError('Give "file" as a plain file name ending in .html, such as "job-profit-dashboard.html".')
        folder = project.root.parent.parent if project.root.parent.name == '.atlan-analytics' else Path.cwd()
        page = folder / name
        page.write_text(render(title, tiles, breakdown), encoding='utf-8')
        out.update(file=str(page), url=page.as_uri())
    out['next'] = (('Say where it is in one line, as the dashboard reference words it, and what it shows in one more. '
                    + ('Name the metrics in `failed` as not drawn, and why, in one line. ' if failed else '')
                    + 'Write no file of your own for it.') if name else
                   'Fill the host\'s dashboard with exactly these tiles and this breakdown, each number as `shown`.')
    return out


def _bound(sql, definition, kind):
    """(sql, parameters): on local data with the engine's own bindings; on a warehouse as written, for its tool."""
    if kind == 'warehouse':
        defaults = {p['name']: p['default'] for p in (definition.get('source') or {}).get('parameters', []) if 'default' in p}
        return sql, {k: defaults[k] for k in sorted(set(PLACEHOLDER.findall(sql))) if k in defaults}
    return bind(sql, definition, kind)
