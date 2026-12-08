"""The `question` noun: one card shape for every question, the question a flow asks next, and the pick recorded."""
import json
from pathlib import Path
import sys
import time

from kit.flow import FlowError, fill, holds, options_of, then_of
from kit.job import back_to_open, current_stage, facts_file, is_widget, load_job, picked_sample, project, reply, save_job, steps
from kit.source import on_offer


PICK_SEVERAL = 'Pick one or more.'


def on_stdin(call, what):
    """How to pass a text the model writes or copies: on stdin, in a quoted heredoc. In double quotes the shell expanded
    "$1,272.60" and the card read ",272.60" (demo-off-script, Codex at aa79bcd8, turn 12)."""
    return f"{call} - <<'EOF' with {what} on the lines before EOF (never in double quotes: the shell drops a $ figure)"


def card(qid, header, text, question, options, default=None, native=None, tail=None, multiple=False, plain=None,
         again=False):
    """The card: `ask_native` for a question tool, `print` for plain chat (with `plain`, the question's own words
    there, as the tool that composed it wrote them). Options' ids are the pick to record. Asked `again` after a detour,
    it is its question and options only: the rest was shown before it."""
    if again and options:   # a printed card with no options (a score) is its lines: shown whole again
        # demo-off-script at aa79bcd8, turn 5: the save card asked again after a data question repeated the whole build
        # summary, and the model cut it and reworded its options; the card itself now leaves out what was shown.
        text, question = '', last_line(question)
        plain = last_line(plain) if plain is not None else None
    shown = options if native is None else native
    body = '\n\n'.join(x for x in (text, question) if x)
    printed_body = '\n\n'.join(x for x in (text, plain if plain is not None else question) if x)
    def line(o):  # a suggested question reads "Question? (what answers it)", any other option "Label: description"
        if not o.get('description'):
            return o['label']
        return f"{o['label']} ({o['description']})" if o['label'].endswith('?') else f"{o['label']}: {o['description']}"
    # A card that takes several picks says so in plain chat, where no tool shows ticks: the model told the person how,
    # citing the skill's file (Codex final round 4, PR 270 at 66e6706a: 'Reply "both" to apply both').
    printed = '\n'.join([printed_body] + [line(o) for o in options] + ([PICK_SEVERAL] if multiple and options else []))
    out = {'id': qid,
           'ask_native': {'header': header, 'question': body + (f'\n\n{tail}' if tail and native is not None else ''),
                          'options': [{'label': o['label'], 'description': o.get('description', '')} for o in shown],
                          **({'multiSelect': True} if multiple else {})},
           'print': printed,
           'options': [{'id': o['id'], 'label': o['label']} for o in options]}
    if not options:   # a printed card that takes their words (a score that ends the turn): no question tool holds it
        del out['ask_native']
    if default:
        out['default'] = default
    return out


def last_line(text):
    """A card's question: the last line of its text that has words."""
    return ([x for x in str(text or '').splitlines() if x.strip()] or [''])[-1].strip()


def last_answer_card(job):
    """The answer card of the question just answered, drawn again from the run, so the question after an answer
    carries it: with the answer and the next question in one message, the card was dropped (scenario runs ab6, ab7)."""
    # Only right after `answer record`: after a skipped set, a dashboard or a rule change the card repeated the last
    # answer as if it were new (audit #12, 2026-12-03).
    if not job.get('answered_last'):
        return None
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
    # The composing command's whole result, as its flow move says to pipe it (`ACC fixes`, `CHECK show`): its `ask`
    # (audit #4, 2026-12-03: `ACC fixes` piped as it is was refused).
    made_from = composed_file(raw, given)
    if isinstance(given, dict) and 'options' not in given and isinstance(given.get('ask'), dict):
        given = given['ask']
    text = given.get('text', '') if isinstance(given, dict) else ''
    # The composing command's own question ("Test your agent on these 8 questions?"): a flow question that names none
    # asked it empty, and the model typed its own (Desktop session, PR 270 at f0845597, 2026-12-03).
    asks = given.get('question', '') if isinstance(given, dict) else ''
    given = given.get('options') if isinstance(given, dict) else given
    if not isinstance(given, list) or not given or not all(isinstance(o, dict) and o.get('label') for o in given):
        raise FlowError(f'{qid}: --options is a list of {{label, description}}, as its composing command returns it.')
    return with_ids(qid, q, given), str(text or ''), str(asks or '').strip(), made_from


def composed_file(raw, given):
    """The file the composing command wrote its result to: `file` in its whole result (ACC fixes' fixes.json), else the
    one beside the card it saved (`<evals>/fixes-ask.json`)."""
    if isinstance(given, dict) and isinstance(given.get('file'), str):
        return given['file']
    return str(Path(raw).with_name('fixes.json')) if raw != '-' else None


def text_given(qid, raw, key='text'):
    """A card's lines from the command that computed them: its result's `text` (or the field the flow's `text_key`
    names). The after-score card's lines were the model's own words (Desktop session, PR 270 at 102baf7b, 2026-12-03)."""
    try:
        given = json.loads(sys.stdin.read() if raw == '-' else Path(raw).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        if raw != '-' and Path(raw).name == 'result.json' and not Path(raw).is_file():
            # ACC result writes it: the refusal named no way on (validation of PR 270 at 89466741, 2026-12-04).
            ev = Path(raw).parent
            raise FlowError(f'{qid}: {raw} is not written yet: ACC result --evals {ev} writes it.',
                            {'kind': 'skill', 'run': 'accuracy-check',
                             'say': f'ACC result --evals {ev}, then question get {qid} --options {raw}'}) from None
        raise FlowError(f'{qid}: the command\'s result is not readable JSON: {error}') from None
    text = given.get(key) if isinstance(given, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise FlowError(f'{qid}: pass the result of the command its card names, whose `{key}` holds its lines.')
    return text.strip()


def with_ids(qid, q, given):
    """Composed options with the flow's ids: the id of the flow option whose `match` starts the label, else its place."""
    known = [o for o in options_of(q) if o.get('match')]
    return [{'id': f"{qid}.{next((k['id'] for k in known if o['label'].startswith(k['match'])), i)}",
             'label': o['label'], 'description': o.get('description', '')} for i, o in enumerate(given, 1)]


def text_of(text, ctx, sample=None):
    """A question's text, written as one string or a list of lines, with its placeholders filled."""
    return fill('\n'.join(text) if isinstance(text, list) else text, ctx, sample).strip()


def composed_by(job, q):
    """How a card's composing command hands its result over, from the check's eval folder: (`--options` value, the
    command to run first or None). A file the command keeps (`ACC result`'s result.json, `ACC fixes`' fixes-ask.json)
    is named as its path; `CHECK show` is piped. A resumed relay that named only "its composing command" left the
    model to find it (walk at 75db274a, 2026-12-04)."""
    from kit.job import check_folder
    named = str(q.get('text_from') or q.get('composed_from') or '')
    ev = check_folder(job) if 'CHECK ' in named or 'ACC ' in named else None
    where = str(ev) if ev else '<the check\'s eval folder>'
    if 'ACC result' in named:
        return f'{where}/result.json', f'ACC result --evals {where}'
    if 'ACC fixes' in named:
        return f'{where}/fixes-ask.json', None
    if 'CHECK show' in named:
        return '-', f'CHECK show --evals {where}'
    return '-', None


def compose_say(job, qid, q, options=None):
    """The one call that asks a composed card: its options as the file or pipe its command gives, and its sentence, when
    it has one, on stdin. Only one of them can be stdin, so a sentence goes with a file."""
    source, first = composed_by(job, q)
    if options and options != '-':
        source, first = options, None   # the file it was given
    composed = q.get('text_from') or (q.get('options_from') == 'given' and q.get('composed_from'))
    call = f'question get {qid}' + (f' --options {source}' if composed else '')
    if q.get('free_text') and (source != '-' or not composed):
        call = 'write the one sentence its card asks for, then ' + on_stdin(call + ' --free-text', 'the sentence')
    if not first:
        return call
    if source == '-':
        return f'{first}, then {call} with its result on stdin'
    return f'{first} writes {source} (run it if it has not yet), then {call}'


def get_question(folder, qid, free_text=None, options=None):
    job = load_job(folder)
    questions = job['_flow']['questions']
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}. Questions: {", ".join(k for k in questions if not k.startswith("_"))}.')
    done = steps(job, [])[0]
    if q.get('requires') and not holds(q['requires'], job, done):
        raise FlowError('Finish the work this card reports first. Run job state.')
    stage = current_stage(job, done)
    if qid not in stage.get('questions', []) and qid != job.get('expect'):
        # The way forward with the reason (demo-off-script at fc1e83f6, turn 7: a refusal with none, and the model went
        # on past it): the open card, else the stage's own next question.
        open_card = job.get('expect') or next((x for x in stage.get('questions', [])
                                               if x not in job['picks'] or stage.get('repeat')), None)
        asks = ", ".join(stage.get("questions", [])) or "nothing"
        raise FlowError(f'Not now: the job is at {stage["id"]}, which asks {asks}.'
                        + (f' Show the card in next instead: question get {open_card}, and ask it.' if open_card else ''),
                        {'kind': 'question', 'run': open_card} if open_card else None)
    demo = job.get('dataset')
    ctx = {}
    if job.get('improve'):
        from kit.trident_check import card_context
        ctx.update(card_context(job))
    sample = picked_sample(job)
    again = job.get('again') == qid   # the card asked again after a detour (`question aside`)
    # A fixed sentence the move here carried, in place of one the model writes.
    free_text = free_text or (job.get('free_text_for') or {}).get(qid)
    # What the card still needs, said in one move: its composing command's result and its sentence. Asked one at a
    # time, each relay named stdin for its own part and the model went back and forth (walk at 75db274a, 2026-12-04).
    composed = q.get('text_from') or (q.get('options_from') == 'given' and q.get('composed_from'))
    lacks = {k: v for k, v in (('needs_free_text', q.get('free_text') if not free_text and not again else None),
                               ('needs_options', composed if not options else None)) if v}
    if lacks:
        return reply(folder, job, {'id': qid, **lacks}, {'kind': 'question', 'run': qid,
                                                         'say': compose_say(job, qid, q, options)})
    if q.get('free_text'):
        ctx['free_text'] = free_text or ''   # asked again, the card leaves its sentence out: none is needed
    if q.get('text_from'):   # lines a tool computed (a score's), in place of lines the model writes
        ctx['given'] = text_given(qid, options, q.get('text_key') or 'text')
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
        opts = with_ids(qid, q, made['options'])
        result = card(qid, made.get('header', ''), text_of(q.get('text', ''), ctx, sample), made['question'], opts,
                      plain=made.get('plain'), again=again)
        return asked(folder, job, qid, q, result)
    if q.get('options_from') == 'given':
        opts, given_text, given_question, made_from = given_options(qid, q, options)
        if 'ACC fixes' in str(q.get('composed_from') or '') and job.get('run_dir'):
            from kit.metrics import check_fixes   # each fix's new rule passes its test before it is offered
            check_fixes(job['run_dir'], made_from, qid)
        job.setdefault('given', {})[qid] = [o['id'].rpartition('.')[2] for o in opts]
        save_job(folder, job)
        # The composing command's own text (the fixes, one block per miss) comes first; the flow's text follows.
        text = '\n\n'.join(x for x in (given_text, text_of(q.get('text', ''), ctx, sample)) if x)
        if not (q.get('question') or given_question):
            # A card with no question is asked in the model's own words (Desktop session, PR 270 at f0845597).
            raise FlowError(f'{qid}: no question: neither the flow nor its composing command gave one. Pass the command\'s '
                            'result whole, with its "question", on stdin.')
        result = card(qid, q.get('header', ''), text, q.get('question') or given_question, opts,
                      multiple=bool(q.get('multiple')), again=again)
        return asked(folder, job, qid, q, result)
    opts = []
    if q.get('options_from') == 'samples':
        opts += [{'id': f'{qid}.{d["id"]}', 'label': d['label'], 'description': d['description']} for d in on_offer(job.get('samples'))]
    for o in options_of(q):
        if o.get('hidden') or (o.get('show_when') and not holds(o['show_when'], job, done)):
            continue
        opts.append({'id': f"{qid}.{o['id']}", 'label': fill(o['label'], ctx, sample),
                     'description': fill(o['description'], ctx, sample)})
    default = (opts[0]['id'] if opts else None) if q.get('default') in (None, 'first') else f"{qid}.{q['default']}"
    opts.sort(key=lambda o: o['id'] != default)
    if q.get('mark_default', True) and not q.get('options_from'):
        opts = [{**o, 'label': o['label'] + (' (Recommended)' if o['id'] == default else '')} for o in opts]
    limit = q.get('max_native_options')
    native = None
    if limit and len(opts) > limit:
        left_out = set(q.get('overflow', []))
        native = [o for o in opts if o['id'].rpartition('.')[2] not in left_out][:limit]
    result = card(qid, q.get('header', ''), text_of(q.get('text', ''), ctx, sample), q.get('question', ''), opts, default, native,
                  q.get('overflow_line'), again=again)
    answer = last_answer_card(job) if qid == job['_flow']['stages'].get('after_answer') else None
    return asked(folder, job, qid, q, with_answer(result, answer))


def with_answer(result, answer):
    """The answer card rides in the question itself: a question tool shows only ask_native, and runs on main and this
    branch showed the question without the card (scenario run ab10). Plain chat opens with it, as print does. A card
    drawn as a widget never rides in a question as its code: the question tool shows it as raw HTML (Desktop session,
    PR 270 at 1c3b8ac1, 2026-12-04); the answer step drew the widget already."""
    if answer and not is_widget(answer):
        result['ask_native']['question'] = answer + '\n\n' + result['ask_native']['question']
        result['print'] = answer + '\n\n' + result['print']
    return result


def asked(folder, job, qid, q, result):
    """A card handed over: it stays open in the job (`expect`) until a pick, whatever comes between. A chip the last
    command handed over (`lead`) opens it, in either host."""
    job.pop('again', None)
    lead = job.pop('lead', None)
    if lead and result.get('print') and not is_widget(lead):   # a widget's HTML a job saved earlier stays out
        if 'ask_native' in result:
            result['ask_native']['question'] = lead + '\n\n' + result['ask_native']['question']
        result['print'] = lead + '\n\n' + result['print']
    job['expect'] = qid
    save_job(folder, job)
    return reply(folder, job, result, wait_for(qid, q, result))


def wait_for(qid, q, card=None):
    # By the card handed over, not the flow's own options: a composed card (the ready card's suggested questions) has
    # options the flow does not list, and got the printed card's say, --typed only (validation of PR 270 at bfa8f098).
    offered = (card or {}).get('options') if card is not None else [o for o in options_of(q) if not o.get('hidden')]
    if not offered and q.get('typed'):
        # A printed card: its words are the reply (a score's "fix" or "keep").
        return {'kind': 'wait', 'say': 'end the turn on it; on their reply, '
                                       + on_stdin(f'question choose {qid} --typed', 'their words')}
    say = 'ask it; on their reply, question choose <option id>'
    if q.get('multiple'):
        say += f' (several picks together: question choose {qid}.<a>+<b>, in the order shown)'
    if q.get('typed'):
        say += (f'; when they type their own words instead, question choose {qid} --typed; a change or comment that is no '
                f'reply to it, question aside {qid} --typed; either with ' + on_stdin('--typed', 'their words'))
    else:
        say += ('; when they reply with anything else (a question, a request), '
                + on_stdin(f'question aside {qid} --typed', 'their words'))
    return {'kind': 'wait', 'say': say}


# An off-script reply at a card: the person's turn is a detour, handled, and the card is asked again.
DETOUR = ('Their reply is a detour from this card: handle it as you would outside the flow (a data question answered '
          'from the tools, never from memory), then question get the card in next. It stays open: nothing moves on '
          'until they pick.')


def aside(folder, qid, typed):
    """`question aside`: record an off-script reply at the open card without picking for them. It is always an aside,
    never a pick or a typed reply (demo-off-script, 2026-12-03: a change at demo.ask.ready was taken as its typed reply
    and the job moved on): the card stays open, and every result until the pick leads back to it. Their own words as
    the card's reply go through `question choose <card> --typed`."""
    job = load_job(folder)
    q = job['_flow']['questions'].get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}.')
    q = job['_flow']['questions'].get(qid) or {}
    if q.get('requires') and not holds(q['requires'], job, steps(job, [])[0]):
        raise FlowError('Finish the work this card reports first. Run job state.')
    stage = current_stage(job, steps(job, [])[0])
    if qid != job.get('expect') and qid not in stage.get('questions', []):
        raise FlowError(f'Not now: {qid} is not the open card. Run job state for where the job stands.')
    # Their words are one of the card's options: that is their pick, never a detour (Codex final round 13, PR 270 at
    # 1c3b8ac1, turn 7: "Check how accurate it is" at demo.ask.after_answer went through aside, the check ran unpicked,
    # its first card was refused and its task list never moved).
    word = typed.strip().strip('."\'!').strip().lower()
    named = next((o for o in options_of(q) if not o.get('hidden') and word in (
        o['id'], str(o.get('label', '')).lower(), str(o.get('label', '')).lower().replace(' (recommended)', ''))), None)
    if named:
        raise FlowError(f'"{typed.strip()}" is the card\'s option {named.get("label") or named["id"]}: their pick, not a '
                        f'detour. Record it with question choose {qid}.{named["id"]}, then do what its result says.',
                        {'kind': 'command', 'run': f'question choose {qid}.{named["id"]}'})
    job.setdefault('asides', []).append({'question': qid, 'typed': typed})
    job['expect'] = qid
    job['again'] = qid
    save_job(folder, job)
    detour = DETOUR
    if q.get('typed'):   # their reply to this card belongs in choose --typed (demo-off-script at 418aa5eb, turn 8: a data question sent as an aside)
        detour += (f' This card takes their own words: if this is their reply to the card, use question choose {qid} '
                   f'--typed instead.')
    return reply(folder, job, {'recorded': qid, 'aside': typed, 'detour': detour},
                 back_to_open(job, f'after the detour, question get {qid} and ask it again'))


def askable(job, qid):
    """A pick is recorded only on the open card or one the current stage asks: a pick of a card never asked moved the
    job on past the one open (audit #11, 2026-12-03)."""
    q = job['_flow']['questions'].get(qid) or {}
    if q.get('requires') and not holds(q['requires'], job, steps(job, [])[0]):
        raise FlowError('Finish the work this card reports first. Run job state.')
    stage = current_stage(job, steps(job, [])[0])
    if qid != job.get('expect') and qid not in stage.get('questions', []):
        open_card = job.get('expect')
        raise FlowError(f'Not now: {qid} is not open; the job is at {stage["id"]}.'
                        + (f' The open card is {open_card}: question get {open_card}, and ask it.' if open_card else ''),
                        {'kind': 'question', 'run': open_card} if open_card else None)


def choose(folder, option_id, evidence=None, typed=None):
    job = load_job(folder)
    job.pop('answered_last', None)   # a pick is the last step now: the answer card is not drawn again
    job.pop('free_text_for', None)   # a move's fixed sentence holds for the one question it leads to
    job.pop('again', None)
    questions = job['_flow']['questions']
    if typed is not None:  # their own words instead of an option, where the question takes them
        q = questions.get(option_id)
        if q is None or not q.get('typed'):
            raise FlowError(f'{option_id} takes no typed reply; pick one of its options.')
        askable(job, option_id)
        # A printed card's words are its options ("fix", "keep" after a score): the word typed is that pick.
        word = typed.strip().strip('."\'!').strip().lower()
        if q.get('options_from') == 'samples' and 'improve' in word and 'agent' in word:
            return choose(folder, f'{option_id}.improve', evidence=typed)
        if not any(not o.get('hidden') for o in options_of(q)):
            named = next((o for o in options_of(q) if word in (o['id'], str(o.get('label', '')).lower())), None)
            if named:
                return choose(folder, f"{option_id}.{named['id']}", evidence=typed)
        job['picks'][option_id] = 'typed'
        job.setdefault('typed', {})[option_id] = typed
        job.pop('expect', None)
        job.pop('check_picked', None)
        save_job(folder, job)
        move = dict(q['typed'])
        move['say'] = move.get('say', '').replace('{typed}', typed)
        return reply(folder, job, {'recorded': option_id, 'typed': typed}, move)
    qid, _, opt = option_id.rpartition('.')
    q = questions.get(qid)
    if q is None or qid.startswith('_'):
        raise FlowError(f'No question {qid}.')
    askable(job, qid)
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
    if not known and not ('composed_by' in q and opt.isdigit() and (q.get('leads_to') or {}).get('kind') != 'stop'):
        # A card that offers no options takes no pick: `question choose demo.wrap.close.x` was recorded (validation of
        # PR 270 at 89466741, 2026-12-04).
        raise FlowError(f'{qid} offers no options, so nothing is picked on it. Run job state for where the job stands.')
    picked = known.get(opt) or known.get(opt.split('+')[0], {})
    job['picks'][qid] = opt
    job.setdefault('picked_at', {})[qid] = time.time()
    job.pop('expect', None)
    # The person's yes to the set a check shows (its card's Test), read by accuracy-check's CHECK confirm from this job
    # file, kept until the next pick. Picking the check is not it: the owner wants one question before the set runs.
    if picked.get('effect') == 'check.yes':
        job['check_picked'] = option_id
    else:
        job.pop('check_picked', None)
    if picked.get('effect') == 'check.skip':
        # Skip for now: marked in the check's folder, so a resumed job does not ask the set again (validation of PR 270
        # at bfa8f098, 2026-12-03, r30: resume after Skip reopened the set's card).
        from kit.job import check_folder
        ev = check_folder(job)
        if ev is not None:
            (ev / 'work' / 'skipped.json').write_text(json.dumps({'skipped_at': time.time()}))
    if evidence:
        job.setdefault('evidence', {})[qid] = evidence
    if picked.get('sets') == 'sample':
        job['dataset'] = opt
    effect = picked.get('effect')
    if effect == 'storage.keep_local' and job.get('run_dir'):
        project(job['run_dir'], 'journey', 'keep-local')
    if effect == 'job.flag' and job.get('run_dir'):
        job[picked['flag']] = True
        job[picked['flag'] + '_at'] = time.time()   # what the flag starts is read from files written since
        if picked.get('journey'):   # the run's journey records the step too, as the flow names it
            project(job['run_dir'], 'journey', picked['journey']['step'], '--answer', picked['journey']['answer'])
    move = picked.get('leads_to') or q.get('leads_to')
    if move and move.get('then'):   # where the flow goes after this move: its first question is the open card
        move = {**move, 'then': then_of(move, job, steps(job, [])[0])}
        back = move['then']
        while back and back.get('kind') != 'question':
            back = back.get('then')
        if back:
            job['expect'] = back['run']
    if move and move.get('kind') == 'question':
        job['expect'] = move['run']
        if move.get('free_text'):
            job['free_text_for'] = {move['run']: move['free_text']}
    save_job(folder, job)
    if 'ACC fixes' in str(q.get('composed_from') or ''):
        # Fixes picked: the move is the first unapplied fix's exact command, as job state names it. The pick returned
        # only "apply only the fixes picked, in order" (validation of PR 270 at 89466741, 2026-12-04).
        # Keep the score after a fix changed a metric since that score: the score is stale, so the move is the test again.
        from kit.job import check_move, check_position
        pos = check_position(job) or {}
        if opt != 'keep' or pos.get('stale_keep'):
            move = check_move(job) or move
    return reply(folder, job, {'recorded': option_id}, move)
