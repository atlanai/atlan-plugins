#!/usr/bin/env python3
"""Analytics Toolkit: the commands the Atlan Analytics skills run, as <noun> <verb>.

    toolkit.py [--folder F] job start --flow <flow.json> [--samples <dir>]   # a skill's stages, questions, chips
    toolkit.py [--folder F] job state                       # stage, open, next question, due chips, tracker
    toolkit.py [--folder F] job tasks --kept yes|no         # whether this session keeps a task list
    toolkit.py [--folder F] question get <id> [--free-text T] [--options <file>|-]   # --options: a composed card's options
    toolkit.py [--folder F] question choose <option-id> [--evidence E]
    toolkit.py [--folder F] source samples                  # the sample sources on offer
    toolkit.py [--folder F] source add --sample <id>        # open, runtime, survey, load and bind, intent
    toolkit.py [--folder F] metrics configure --sources dashboard|dashboard+history
    toolkit.py [--folder F] metrics step --model <id>       # prepare, then one engine gate per call; export at the end
    toolkit.py [--folder F] milestone show [kind]           # the due chip or card
    toolkit.py [--folder F] answer record --question T
    toolkit.py source open <id> <folder> --samples <dir>    # low level: lay out a sample's working folder
    toolkit.py source requests <id> --run-dir R --samples <dir>
    toolkit.py metrics edit --run-dir R <request.json>       # change one metric or saved query, by definition field

A skill keeps its own data (flow.json, sample folders) and passes their paths in; the toolkit
knows no skill. Their formats: ../schemas/toolkit.schema.json (a flow, and $defs/sample). Every flow command's result ends with `state`. A call the flow does not allow is
refused with the reason, never guessed around. Standard library only; nothing is downloaded.

"""
# Until analytics-build's own refactor, the run's files are still read and written through its
# helpers (project.py, side_view.py) and the metrics engine of metrics-generation; this file is the
# only place that path is written.
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from kit.flow import FlowError, fill, holds, options_of  # noqa: E402
from kit.source import DemoError, add_sample, manifest, on_offer, open_demo, requests, welcome  # noqa: E402
from kit.metrics import configure_metrics, edit, step_metrics  # noqa: E402
from kit.milestone import show_milestone  # noqa: E402
from kit.job import (current_stage, facts_file, load_job, project,  # noqa: E402
                     record_tasks, reply, save_job, start, steps)
from project import ProjectError  # noqa: E402

# ---------- questions: one card shape ----------

def card(qid, header, text, question, options, default=None, native=None, tail=None, multiple=False):
    """The card: `ask_native` for a question tool, `print` for plain chat. Options' ids are the pick to record."""
    shown = options if native is None else native
    body = '\n\n'.join(x for x in (text, question) if x)
    def line(o):  # a suggested question reads "Question? (what answers it)", any other option "Label: description"
        if not o.get('description'):
            return o['label']
        return f"{o['label']} ({o['description']})" if o['label'].endswith('?') else f"{o['label']}: {o['description']}"
    printed = '\n'.join([body] + [line(o) for o in options])
    out = {'id': qid,
           'ask_native': {'header': header, 'question': body + (f'\n\n{tail}' if tail and native is not None else ''),
                          'options': [{'label': o['label'], 'description': o.get('description', '')} for o in shown],
                          **({'multiSelect': True} if multiple else {})},
           'print': printed.replace(' in Other', ''),
           'options': [{'id': o['id'], 'label': o['label']} for o in options]}
    if default:
        out['default'] = default
    return out


def last_answer_card(job):
    """The answer card of the question just answered, drawn again from the run, so the question after an answer
    carries it: with the answer and the next question in one message, the card was dropped (scenario runs ab6, ab7)."""
    run_dir = job.get('run_dir')
    answered = (job.get('answers') or [''])[-1].strip().lower()
    try:
        last = json.loads((Path(run_dir) / 'answer.json').read_text(encoding='utf-8')) if run_dir else {}
    except (OSError, ValueError):
        return None
    if not answered or str(last.get('question') or '').strip().lower() != answered:
        return None
    try:
        drawn = project(run_dir, 'visual', 'answer')
    except FlowError:
        return None
    return (drawn.get('text') or '').split('side view: ')[0].strip() or None


def given_options(qid, q, raw):
    """A composed question's options, from the command that composed them: each {label, description}, given an id from
    the flow's `match` (an option whose label starts with it) or its place. The flow fixes the ids and what each leads
    to; the command, the wording it computed (one option per fix, the set's size)."""
    try:
        given = json.loads(sys.stdin.read() if raw == '-' else Path(raw).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise FlowError(f'{qid}: the options are not readable JSON: {error}') from None
    text = given.get('text', '') if isinstance(given, dict) else ''
    given = given.get('options') if isinstance(given, dict) else given
    if not isinstance(given, list) or not given or not all(isinstance(o, dict) and o.get('label') for o in given):
        raise FlowError(f'{qid}: --options is a list of {{label, description}}, as its composing command returns it.')
    known = [o for o in options_of(q) if o.get('match')]
    out = []
    for i, o in enumerate(given, 1):
        oid = next((k['id'] for k in known if o['label'].startswith(k['match'])), str(i))
        out.append({'id': f'{qid}.{oid}', 'label': o['label'], 'description': o.get('description', '')})
    return out, str(text or '')


def get_question(folder, qid, free_text=None, options=None):
    job = load_job(folder)
    questions = job['_flow']['questions']
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}. Questions: {", ".join(k for k in questions if not k.startswith("_"))}.')
    done = steps(job, [])[0]
    stage = current_stage(job, done)
    if qid not in stage.get('questions', []) and qid != job.get('expect'):
        raise FlowError(f'Not now: the job is at {stage["id"]}, which asks {", ".join(stage.get("questions", [])) or "nothing"}.')
    demo = job.get('dataset')
    ctx = {}
    if demo:
        m = manifest(job.get('samples'), demo)
        ctx.update(firm=(m.get('facts') or {}).get('firm'), dashboard_metrics=m.get('dashboard_metrics'))
    if q.get('free_text'):
        if not free_text:
            return reply(folder, job, {'id': qid, 'needs_free_text': q['free_text']},
                         {'kind': 'question', 'run': qid, 'say': 'write the sentence, then question get again with --free-text'})
        ctx['free_text'] = free_text
    if 'composed_by' in q:  # a helper composes it from the run's files
        c = q['composed_by']
        args = [c['helper'], c['kind']]
        if c.get('facts') and demo:
            args += ['--data', facts_file(folder, job)]
        args += c.get('flags', [])
        made = project(job.get('run_dir'), *args)
        if 'options' not in made:  # a message, not a question
            return reply(folder, job, {'id': qid, 'print': made.get('text') or made.get('question', '')},
                         q.get('leads_to') or {'kind': 'stop'})
        known = {o.get('match'): o['id'] for o in options_of(q) if o.get('match')}
        opts = [{'id': f"{qid}.{next((v for k, v in known.items() if o['label'].startswith(k)), i + 1)}",
                 'label': o['label'], 'description': o.get('description', '')} for i, o in enumerate(made['options'])]
        text = fill('\n'.join(q['text']) if isinstance(q.get('text'), list) else q.get('text', ''), ctx).strip()
        result = card(qid, made.get('header', ''), text, made['question'], opts)
        return reply(folder, job, result, wait_for(qid, q))
    if q.get('options_from') == 'given':
        if not options:
            return reply(folder, job, {'id': qid, 'needs_options': q.get('composed_from', 'its composing command')},
                         {'kind': 'question', 'run': qid, 'say': 'run its composing command, then question get again '
                                                                 'with --options - and that command\'s options on stdin'})
        opts, given_text = given_options(qid, q, options)
        job.setdefault('given', {})[qid] = [o['id'].rpartition('.')[2] for o in opts]
        save_job(folder, job)
        # The composing command's own text (the fixes, one block per miss) comes first; the flow's text follows.
        text = '\n\n'.join(x for x in (given_text, fill('\n'.join(q['text']) if isinstance(q.get('text'), list)
                                                           else q.get('text', ''), ctx).strip()) if x)
        result = card(qid, q.get('header', ''), text, q.get('question', ''), opts, multiple=bool(q.get('multiple')))
        return reply(folder, job, result, wait_for(qid, q))
    opts = []
    if q.get('options_from') == 'samples':
        opts += [{'id': f'{qid}.{d["id"]}', 'label': d['label'], 'description': d['description']} for d in on_offer(job.get('samples'))]
    text = q.get('text', '')
    if q.get('text_from') == 'sample.welcome':
        if not demo:
            raise FlowError('Pick a sample first, then ask this.')
        text = welcome(job.get('samples'), demo)
    if isinstance(text, list):
        text = '\n'.join(text)
    for o in options_of(q):
        if o.get('hidden') or (o.get('show_when') and not holds(o['show_when'], job, done)):
            continue
        opts.append({'id': f"{qid}.{o['id']}", 'label': fill(o['label'], ctx), 'description': fill(o['description'], ctx)})
    default = opts[0]['id'] if q.get('default') in (None, 'first') else f"{qid}.{q['default']}"
    opts.sort(key=lambda o: o['id'] != default)
    if q.get('mark_default', True) and not q.get('options_from'):
        opts = [{**o, 'label': o['label'] + (' (Recommended)' if o['id'] == default else '')} for o in opts]
    limit = q.get('max_native_options')
    native = None
    if limit and len(opts) > limit:
        left_out = set(q.get('overflow', []))
        native = [o for o in opts if o['id'].rpartition('.')[2] not in left_out][:limit]
    result = card(qid, q.get('header', ''), fill(text, ctx).strip(), q.get('question', ''), opts, default, native,
                  q.get('overflow_line'))
    answer = last_answer_card(job) if qid == job['_flow']['stages'].get('after_answer') else None
    if answer:
        # The card rides in the question itself: a question tool shows only ask_native, and runs on main and this
        # branch showed the question without the card (scenario run ab10). Plain chat opens with it, as print does.
        result['ask_native']['question'] = answer + '\n\n' + result['ask_native']['question']
        result['print'] = answer + '\n\n' + result['print']
    return reply(folder, job, result, wait_for(qid, q))


def wait_for(qid, q):
    say = 'ask it; on their reply, question choose <option id>'
    if q.get('typed'):
        say += f'; when they type their own words instead, question choose {qid} --typed "<their words>"'
    return {'kind': 'wait', 'say': say}


def choose(folder, option_id, evidence=None, typed=None):
    job = load_job(folder)
    questions = job['_flow']['questions']
    if typed is not None:  # their own words instead of an option, where the question takes them
        q = questions.get(option_id)
        if q is None or not q.get('typed'):
            raise FlowError(f'{option_id} takes no typed reply; pick one of its options.')
        job['picks'][option_id] = 'typed'
        job.setdefault('typed', {})[option_id] = typed
        job.pop('expect', None)
        save_job(folder, job)
        move = dict(q['typed'])
        move['say'] = move.get('say', '').replace('{typed}', typed)
        return reply(folder, job, {'recorded': option_id, 'typed': typed}, move)
    qid, _, opt = option_id.rpartition('.')
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}.')
    known = {o['id']: o for o in options_of(q)}
    if q.get('options_from') == 'given':
        # The ids the composed card offered; one not on it is refused. A fix's own option leads where the flow says
        # for its kind (`fix`), and several picks of a multiple-choice card are recorded together.
        offered = (job.get('given') or {}).get(qid, [])
        picks = opt.split('+')
        bad = [p for p in picks if p not in offered]
        if bad:
            raise FlowError(f'{qid} offered no option {bad[0]!r}. Options: {", ".join(offered)}.')
        if len(picks) > 1 and not q.get('multiple'):
            raise FlowError(f'{qid} takes one option.')
        known.update({p: known.get(p) or {'id': p, 'leads_to': (known.get('fix') or {}).get('leads_to') or q.get('leads_to')}
                      for p in picks})
        known[opt] = known[picks[0]]   # several picks lead where the first does: apply the fixes picked, in order
    if q.get('options_from') == 'samples':
        known.update({d['id']: {'id': d['id'], 'leads_to': q.get('leads_to'), 'sets': 'sample'} for d in on_offer(job.get('samples'))})
    if known and opt not in known and not ('composed_by' in q and opt.isdigit()):
        raise FlowError(f'{qid} has no option {opt!r}. Options: {", ".join(sorted(known))}.')
    picked = known.get(opt) or known.get(opt.split('+')[0], {})
    job['picks'][qid] = opt
    job.pop('expect', None)
    if evidence:
        job.setdefault('evidence', {})[qid] = evidence
    if picked.get('sets') == 'sample':
        job['dataset'] = opt
    effect = picked.get('effect')
    if effect == 'storage.keep_local' and job.get('run_dir'):
        project(job['run_dir'], 'journey', 'keep-local')
    if effect == 'dashboard.built' and job.get('run_dir'):
        job['dashboard_built'] = True
        project(job['run_dir'], 'journey', 'dashboard', '--answer', 'built')
    move = picked.get('leads_to') or q.get('leads_to')
    if move and move.get('kind') == 'question':
        job['expect'] = move['run']
    save_job(folder, job)
    return reply(folder, job, {'recorded': option_id}, move)


def record_answer(folder, text):
    job = load_job(folder)
    job['answers'].append(text)
    if job.get('run_dir'):
        project(job['run_dir'], 'journey', 'asked')
    after = job['_flow']['stages'].get('after_answer')
    if after:
        job['expect'] = after
    save_job(folder, job)
    return reply(folder, job, {'recorded': text}, {'kind': 'question', 'run': after} if after else None)


# ---------- the command line: <noun> <verb> ----------

def parser():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--folder', default='.', help='The working folder the job lives in')
    nouns = p.add_subparsers(dest='noun', required=True)

    def verbs(noun, help_):
        return nouns.add_parser(noun, help=help_).add_subparsers(dest='verb', required=True)

    job = verbs('job', "A skill's job: its flow, picks and run")
    s = job.add_parser('start', help="Start or resume the job from a skill's flow.json")
    s.add_argument('--flow', required=True); s.add_argument('--samples')
    job.add_parser('state', help='Stage, what is open, the next question, due chips, the tracker')
    t = job.add_parser('tasks', help='Record whether this session keeps a task list')
    t.add_argument('--kept', required=True, choices=('yes', 'no'))
    question = verbs('question', 'Questions as cards, and the picks')
    g = question.add_parser('get', help='The card for a question id, default first, with plain lines')
    g.add_argument('id'); g.add_argument('--free-text')
    g.add_argument('--options', help="a composed card's options: a JSON file, or - for stdin")
    c = question.add_parser('choose', help='Record a pick; refuses an unknown option; returns where it leads')
    c.add_argument('option', help='<question id>.<option id>, or the question id with --typed')
    c.add_argument('--evidence'); c.add_argument('--typed', help='their own words, where the question takes them')
    source = verbs('source', 'Sample sources')
    source.add_parser('samples', help='The sample sources on offer')
    a = source.add_parser('add', help='Open, runtime, survey, load and bind a sample, and record its intent')
    a.add_argument('--sample', required=True)
    o = source.add_parser('open', help="Lay out a sample's working folder")
    o.add_argument('sample'); o.add_argument('target'); o.add_argument('--samples', required=True)
    r = source.add_parser('requests', help="A setup run's prepare and scope requests for a sample")
    r.add_argument('sample'); r.add_argument('--run-dir', required=True); r.add_argument('--samples', required=True)
    metrics = verbs('metrics', 'Metrics')
    m = metrics.add_parser('configure', help="Scope, history and the engine's configuration")
    m.add_argument('--sources', required=True, choices=('dashboard', 'dashboard+history'))
    st = metrics.add_parser('step', help='Prepare the engine run, then advance it one gate; export when it completes')
    st.add_argument('--model', required=True, help='your own model id, as the engine records it')
    ed = metrics.add_parser('edit', help='Change one metric or saved query by definition field; re-check it and hand over the edit card',
                            description=EDIT_REQUEST)
    ed.add_argument('--run-dir', required=True)
    ed.add_argument('request', help='a JSON file outside the run')
    milestone = verbs('milestone', 'What the person sees when work lands')
    v = milestone.add_parser('show', help='Draw the due chip or card')
    v.add_argument('kind', nargs='?')
    answer = verbs('answer', 'Answered questions')
    w = answer.add_parser('record', help='Record an answered question')
    w.add_argument('--question', required=True)
    return p


# The request `metrics edit` takes (kit/metrics.py runs it), as its help says.
EDIT_REQUEST = ('The request file is {"name", "changes": [{"path", "value"}], "before", "after"}: path is a field of the '
                "metric's or saved query's definition (formula, source.sql, mandatory_filters, a query's sql, description), "
                'before and after the rule in plain words. A passing check keeps the change and hands over the edit card in '
                'show_first; a failing check restores the old rule. On a warehouse it returns run_on_warehouse with sql: run '
                'it, then edit again with {"name", "result"} (the rows, or {"error": ...}).')


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser().parse_args(argv)
    f = args.folder
    try:
        cmd = (args.noun, args.verb)
        if cmd == ('metrics', 'edit'):   # prints its own result: the edit card, or blocked with the reason
            return edit(args.run_dir, args.request)
        if cmd == ('job', 'start'): result = start(f, args.flow, args.samples)
        elif cmd == ('job', 'state'):
            job = load_job(f)
            result = reply(f, job, {})
        elif cmd == ('job', 'tasks'): result = record_tasks(f, args.kept)
        elif cmd == ('question', 'get'): result = get_question(f, args.id, args.free_text, args.options)
        elif cmd == ('question', 'choose'): result = choose(f, args.option, args.evidence, args.typed)
        elif cmd == ('source', 'samples'):
            job = load_job(f)
            result = reply(f, job, {'samples': on_offer(job.get('samples'))})
        elif cmd == ('source', 'add'): result = add_sample(f, args.sample)
        elif cmd == ('source', 'open'): result = open_demo(args.samples, args.sample, args.target)
        elif cmd == ('source', 'requests'): result = requests(args.samples, args.sample, args.run_dir)
        elif cmd == ('metrics', 'configure'): result = configure_metrics(f, args.sources)
        elif cmd == ('metrics', 'step'): result = step_metrics(f, args.model)
        elif cmd == ('milestone', 'show'): result = show_milestone(f, args.kind)
        else: result = record_answer(f, args.question)
        print(json.dumps(result, ensure_ascii=False))
    except FlowError as error:
        print(json.dumps({'status': 'refused', 'reason': str(error)}))
        return 0
    except (DemoError, ProjectError, OSError, ValueError) as error:
        print(json.dumps({'status': 'error', 'message': str(error)}))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
