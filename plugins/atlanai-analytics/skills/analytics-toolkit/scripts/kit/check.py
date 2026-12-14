"""The applied issues' fixed scenarios, delegated to accuracy-check with released context."""
import json
import re
import sqlite3
from pathlib import Path
from kit.flow import FlowError
from kit.job import BUILD, skill_command, jobs_dir, project, reply, run, save_job, load_job, guard
from kit.agent import fixture
from kit.account import request
from kit.improvement import issues, metadata, metric_path, facts


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1))


def local_context(folder, job):
    from kit.source import open_demo, requests
    state = job['improve']
    if job.get('improve_run_dir'):
        return
    workspace = str(jobs_dir(folder) / 'improve-work')
    Path(workspace).mkdir(parents=True, exist_ok=True)
    opened = open_demo(job['samples'], job['improve_sample'], workspace)
    root = project(None, 'location', '--workspace', workspace)['run_dir']
    project(root, 'survey', opened['working_folder'])
    req = requests(job['samples'], job['improve_sample'], root)
    if req.get('prepare'):
        project(root, 'prepare', req['prepare'])
    project(root, 'bind', req['database'], '--schema', req['schema'])
    project(root, 'journey', 'demo')
    job['improve_run_dir'] = root
    for kind, name in [('metric','metrics.json'),('sql_query','queries.json')]:
        dump(Path(root)/'context'/name, [{k:v for k,v in row.items() if k!='kind'} for row in fixture(job,'context.json') if row['kind']==kind])
    save_job(folder, job)


def validate_sql(folder, job, definition):
    local_context(folder, job)
    for example in definition.get('examples', []):
        sql = example.get('sql')
        if not sql:
            continue
        # PROJECT enforces read-only SQL and the bound source; never execute arbitrary SQL in this process.
        path = jobs_dir(folder) / 'definition-query.json'
        dump(path, {'sql':sql})
        result = project(job['improve_run_dir'], 'execute', path)
        if result.get('status') in ('error','refused','blocked') or result.get('error'):
            raise FlowError('The changed calculation did not run. Correct it before saving the change.')


def figure(value, unit=''):
    """A figure as a person reads it: £46,467 and -£6,360, a share as 57%, else the number with separators."""
    if not isinstance(value, (int, float)):
        return str(value)
    if unit == '%':
        return f'{value * 100:.0f}%' if abs(value) <= 1 else f'{value:.0f}%'
    text = f'{abs(value):,.0f}' if float(value).is_integer() or abs(value) >= 100 else f'{abs(value):,.2f}'
    return ('-' if value < 0 else '') + (unit or '') + text


def names_of(folder, job):
    """Each row's ID and name, from the sample's own lookup (`improve.names`, read-only on the demo data): an answer that
    names a job by its ID and a trusted answer that names it by its name show the same job the same way."""
    from kit.agent import sample_config
    state = job.setdefault('improve', {})
    if 'names' not in state:
        lookup = (sample_config(job) or {}).get('names') or {}
        found = {}
        if lookup.get('sql'):
            local_context(folder, job)
            path = jobs_dir(folder) / 'names-query.json'
            dump(path, {'sql': lookup['sql']})
            result = project(job['improve_run_dir'], 'execute', path)
            found = {str(r[0]): str(r[1]) for r in result.get('rows') or [] if len(r) > 1}
        state['names'] = found
    return state['names']


def named(key, names):
    """A row as a person reads it: its name and its ID ("Mr Bramley's Office Refit (P01)"), whichever the answer used."""
    key = str(key)
    if key in names:
        return f'{names[key]} ({key})'
    found = next((i for i, n in names.items() if n == key), None)
    return f'{key} ({found})' if found else key


def id_of(key, names):
    key = str(key)
    return key if key in names else next((i for i, n in names.items() if n == key), key)


FIGURE = r'(-?£?\$?-?[\d,]+(?:\.\d+)?%?)'


def figures_of(answer, names):
    """The figure an answer gives each row it names, by ID or by name: {id: figure}."""
    text, found = str(answer or ''), {}
    for i, n in names.items():
        for key in (i, n):
            m = re.search(r'(?<![\w])' + re.escape(key) + r'(?![\w])\W{0,4}' + FIGURE, text)
            if m and re.search(r'\d', m[1]):
                found.setdefault(i, m[1])
    return found


def expected_answer(folder, job, scenario, count=2):
    """The scenario's trusted answer, worked out by running its trusted SQL read-only on the demo's data: its label, then
    its largest figures, each row by its name and ID ("Gross margin by job: Mr Bramley's Office Refit (P01) £46,467…"),
    and the IDs of the rows it shows, so the agent's answer can be read for the same rows."""
    local_context(folder, job)
    path = jobs_dir(folder) / 'expected-query.json'
    dump(path, {'sql': scenario['sql']})
    result = project(job['improve_run_dir'], 'execute', path)
    rows = result.get('rows') or []
    if result.get('status') != 'ok' or not rows:
        raise FlowError('The trusted answer did not run on the demo data. Check the scenario before showing it.')
    unit, names = scenario.get('unit', ''), names_of(folder, job)
    size = lambda r: abs(r[-1]) if isinstance(r[-1], (int, float)) else 0
    rows = sorted(rows, key=size, reverse=True)[:count] + ([None] if len(rows) > count else [])
    shown = [r for r in rows if r is not None]
    said = ', '.join(' '.join([named(r[0], names), figure(r[-1], unit)]) if len(r) > 1 else figure(r[0], unit) for r in shown)
    text = (scenario.get('label') + ': ' if scenario.get('label') else '') + said + ('…' if None in rows else '')
    return text, [id_of(r[0], names) for r in shown if len(r) > 1]


def bars(before, after, n, label='your changed questions'):
    """The before-and-after card, as the accuracy check's: both runs as bars, then what changed. Each bar starts its
    own line, so the two line up in a question tool's proportional font too."""
    width = 10
    bar = lambda k: ('█' * round(k / n * width)).ljust(width, '░')
    pct = lambda k: f'{round(k / n * 100)}%'
    return '\n'.join([f'{label[:1].upper() + label[1:]}, before and after your changes:', '',
                      f'Before your changes: {before} of {n} right ({pct(before)})', bar(before),
                      f'After your changes: {after} of {n} right ({pct(after)})', bar(after)])


def start(folder, job):
    if not job.get('fixes_applied'):
        raise FlowError('Apply or skip every issue before checking.')
    pending = [r for r in issues(job) if r['status']=='applied']
    if not pending:
        return reply(folder, job, {})
    local_context(folder, job)
    # Fetch released versions, not the fixture snapshot or unreleased heads.
    for kind, filename in [('metric','metrics.json'),('sql_query','queries.json')]:
        rows=[]
        for label, ident in job['improve']['artifacts'].items():
            if label.startswith(kind+':'):
                got=request('get', 'registry:/artifacts/'+kind+'/'+ident+'?channel=latest')
                applied = next((r for r in pending if r['metric_id'] == ident), None)
                meta = metadata(got)
                if applied and applied.get('staged'):
                    # The change as staged here, over the metric as Atlan holds it: tested before it is published.
                    if got.get('version_ordinal') != applied['staged']['base_version']:
                        raise FlowError('The metric changed in Atlan after this change was staged. Review the change before testing.')
                    meta = {**meta, 'description': applied['staged']['description'], 'definition': applied['staged']['definition']}
                elif applied and got.get('version_ordinal') != applied.get('released_version'):
                    raise FlowError('The metric changed after this change was applied. Review the change before testing.')
                rows.append(meta)
        dump(Path(job['improve_run_dir'])/'context'/filename, rows)
    path=jobs_dir(folder)/'evals/sets/applied-fixes.jsonl';path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(''.join(json.dumps({**r['scenario'],'generated':False})+'\n' for r in pending))
    loaded=skill_command('accuracy-check','check','load','--project',folder,'--run',job['improve_run_dir'],'--file',path)
    if loaded.get('questions')!=len(pending) or loaded.get('dropped'):
        raise FlowError('Every applied change needs its unchanged trusted answer. Restore the missing answer before testing.')
    ev=loaded['evals'];dump(Path(ev)/'work/confirmed.json', {'source':'applied demo fixes'})
    job['improve']['check']={'evals':ev,'issues':[r['number'] for r in pending], 'attempt':0}
    save_job(folder,job)
    said = 'your changed question' if len(pending) == 1 else f'your {len(pending)} changed questions'
    return reply(folder,job,{'show_first':f'Testing {said} with the new metric versions…',
                 'execution':loaded.get('execution'),'context_saved_to':None,'run':job['improve_run_dir'],'evals':ev},
                 {'kind':'skill','run':'accuracy-check','say':collect_say(job, ev, 'EVAL todo --dir "{ev}" --variant baseline --reps 1', 'toolkit check collect') + ' Before is the issue run; pass the snapshot location verbatim to each answering agent.'})


def collect_say(job, ev, todo, then):
    from kit.regress import collect_say as said   # one wording for both stages' checks
    return said(job, ev, todo, then)


def explanation_move(job):
    row = next((r for r in issues(job) if r['status'] in ('not held', "couldn't test") and r.get('after') and not r.get('reason')), None)
    if not row:
        return None
    reason = next(s['reason'] for s in job['_flow']['stages']['improve']['stages'] if s['id'] == 'check')
    return {'kind':'command','run':f"check explain --scenario {row['scenario']['id']} --text -",
            'say':reason['ask'] + ' Read this after-run: ' + json.dumps(row['after']) + ' Pass one sentence on stdin, writing '
                   'nothing to the person: the result comes with the next card.'}


def execute(folder, verb, scenario=None, text=None):
    job=load_job(folder);guard(job,'check '+verb)
    if verb=='start':return start(folder,job)
    state=job['improve'];check=state.get('check')
    if not check:raise FlowError('Run check start first.')
    if verb=='explain':
        row=next((r for r in issues(job) if r['scenario']['id']==scenario),None)
        if not row or row['status'] not in ('not held',"couldn't test"):
            raise FlowError('Explain only a question whose answer did not hold.')
        if not text or '\n' in text.strip() or len(text.split())>20 or not text.strip().endswith('.') or len(re.findall(r'[.!?](?:\s|$)', text.strip())) != 1:
            raise FlowError('Give one plain sentence of at most 20 words: the cause and what to change next.',
                            {'kind':'command','run':f'check explain --scenario {scenario} --text -',
                             'say':'Write one sentence of at most 20 words ending in a full stop and pass it on stdin. Retry silently.'})
        row['reason']=text.strip()
    else:
        ev=Path(check['evals'])
        # Scored from each helper's result file, which cannot prove isolation (#344): every row is unverified, so the
        # check waits only for every question's row.
        summary=run([BUILD/'analytics_eval.py','summary','--dir',ev,'--variant','baseline'])
        if summary.get('rows') != len(check['issues']):
            raise FlowError('Finish every answer before collecting this check.')
        paths=list(ev.glob('**/baseline/results.jsonl'))
        if len(paths)!=1:raise FlowError('No unambiguous scored results for this check.')
        records=[json.loads(l) for l in paths[0].read_text().splitlines() if l.strip()]
        for row in issues(job):
            if row['number'] not in check['issues']:continue
            matches=[r for r in records if r.get('prompt_id')==row['scenario']['id']]
            if not matches:raise FlowError('A question has no scored answer.')
            result=matches[-1]; row['after']=result
            row.pop('after_summary', None); row.pop('reason', None)
            row['status']='held' if result.get('grade',{}).get('pass')==1 else 'not held' if result.get('class')=='wrong_result' else "couldn't test"
        untested=[r for r in issues(job) if r['number'] in check['issues'] and r['status']=="couldn't test"]
        if untested and check['attempt']==0:
            check['attempt']=1
            for r in untested:r['status']='applied'
            save_job(folder,job)
            only = ','.join(r['scenario']['id'] for r in untested)
            return reply(folder,job,{'retry':[r['scenario']['id'] for r in untested]}, {'kind':'skill','run':'accuracy-check','say':collect_say(job, ev, f'Retry once: EVAL todo --dir "{{ev}}" --variant baseline --reps 1 --questions {only}', 'toolkit check collect')})
    from kit.improvement import save_proposal
    for row in issues(job):
        if row.get('proposal') and row.get('proposal_id'):
            record = dict(row['proposal'])
            record['test_result'] = {k: row[k] for k in ('status', 'after', 'after_summary', 'reason') if k in row}
            save_proposal(job, row, record)
    facts(job);save_job(folder,job)
    pending = explanation_move(job)
    if pending:
        return reply(folder, job, {}, pending)
    unexplained=next((r for r in issues(job) if r['status'] in ('not held',"couldn't test") and not r.get('reason')),None)
    if unexplained:
        reason=next(s['reason'] for s in job['_flow']['stages']['improve']['stages'] if s['id'] == 'check')
        return reply(folder,job,{'reason':reason,'after':unexplained.get('after')}, {'kind':'command','run':f"check explain --scenario {unexplained['scenario']['id']} --text -",'say':reason['ask']+' Pass the sentence on stdin in a quoted heredoc.'})
    return reply(folder, job, {'lead': proved(job, check['issues'])})


def proved(job, tested):
    """What the check showed: the changed questions before (the issue's run, wrong) and after (the run just made)."""
    rows = [r for r in issues(job) if r['number'] in tested]
    held = [r for r in rows if r['status'] == 'held']
    from kit.improvement import asked_about
    lines = [bars(0, len(held), len(rows)), '']
    for label, kind in (('Now right', 'held'), ('Still wrong', 'not held'), ("Couldn't test", "couldn't test")):
        picked = [asked_about(r) for r in rows if r['status'] == kind]
        if picked:
            lines.append(f'{label}: ' + ', '.join(picked) + '.')
    return '\n'.join(lines)


def key_numbers(answer, count=3):
    """An answer's first few labelled figures, in one short line ("P01 4.29%, P02 4.50%, P03 6.48%..."), else its start."""
    found = re.findall(r'\b([A-Z][\w&\'-]*)\s*:?\s+(-?£?\$?-?[\d,]+(?:\.\d+)?%?)', str(answer or ''))
    found = [(k, v) for k, v in found if re.search(r'\d', v)]
    if found:
        return ', '.join(f'{k} {v}' for k, v in found[:count]) + ('...' if len(found) > count else '')
    words = str(answer or '').split()
    return ' '.join(words[:10]) + ('...' if len(words) > 10 else '')
