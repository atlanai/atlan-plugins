#!/usr/bin/env python3
"""Analytics Toolkit: the commands the Analytics Agent skills run, as <noun> <verb>.

    toolkit.py [--folder F] job start --flow <flow.json> [--samples <dir>]   # a skill's stages, questions, chips
                                                            # (--folder before the noun or after the verb)
    toolkit.py [--folder F] job state                       # stage, open, next question, due chips, tracker
    toolkit.py [--folder F] job tasks --kept yes|no         # whether this session keeps a task list
    toolkit.py [--folder F] account access                  # may this account create a workspace and change the one picked
    toolkit.py [--folder F] workspace check                 # the demo workspace to use, before its agent
    toolkit.py [--folder F] job tasks --synced              # the task list matches the tracker: the waiting card
    toolkit.py [--folder F] question get <id> [--free-text T|-] [--options <file>|-]   # --options: a composed card's options, or a text_from card's result
    toolkit.py [--folder F] question choose <option-id> [--evidence E|-] [--typed T|-] [--answers A|-]
    toolkit.py [--folder F] question aside <id> --typed T|-  # an off-script reply at the open card: handled, then that card again
    toolkit.py [--folder F] source samples                  # the sample sources on offer
    toolkit.py [--folder F] source add --sample <id>        # open, runtime, survey, load and bind, intent
    toolkit.py [--folder F] metrics configure --sources dashboard|dashboard+history
    toolkit.py [--folder F] metrics step --model <id>       # prepare, then one engine gate per call; export at the end
    toolkit.py [--folder F] milestone show [kind]           # the due chip or card
    toolkit.py [--folder F] answer record --question T|-
    toolkit.py source open <id> <folder> --samples <dir>    # low level: lay out a sample's working folder
    toolkit.py source requests <id> --run-dir R --samples <dir>
    toolkit.py [--folder F] metrics edit --run-dir R <request.json>   # change one metric or saved query; in a job, then the open card
    toolkit.py [--folder F] metrics edit [--run-dir R] --evals <ev> --fix <n>   # apply fix n of <ev>/fixes.json as it is written

A skill keeps its own data (flow.json, sample folders) and passes their paths in; the toolkit
knows no skill. A text the model writes or copies (--free-text, --typed, --evidence, --question) is `-` for stdin, in a
quoted heredoc (<<'EOF'): in double quotes the shell expands a $ figure ("$1,272.60" reached a card as ",272.60").
Their formats: ../schemas/toolkit.schema.json (a flow, and $defs/sample). Every flow command's result ends with `state`. A call the flow does not allow is
refused with the reason, never guessed around. Standard library only; nothing is downloaded.

This file is the command line only: each noun's commands live in kit/<noun>.py (questions.py, answers.py for
`question`, `answer`), and the flow format they share in kit/flow.py.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True   # before kit is imported: an installed plugin keeps no __pycache__
from kit.account import check_account, login_account, check_access
from kit.agent import prepare, check as agent_check, workspace_check
from kit import improvement, issue, check
from kit.flow import FlowError  # noqa: E402
from kit.job import load_job, record_tasks, reply, start  # noqa: E402
from kit.questions import aside, choose, get_question  # noqa: E402
from kit.source import DemoError, add_sample, on_offer, open_demo, requests  # noqa: E402
from kit.metrics import configure_metrics, edit, step_metrics  # noqa: E402
from kit.milestone import show_milestone  # noqa: E402
from kit.answers import record_answer  # noqa: E402
from project import ProjectError  # noqa: E402  (analytics-build's error, raised through the kit modules)


# ---------- the command line: <noun> <verb> ----------

# A text the model writes or copies reaches the toolkit on stdin: in a double-quoted argument the shell expanded "$1,272.60"
# and the card read ",272.60" (demo-off-script, Codex at aa79bcd8, turn 12).
STDIN = "- reads it from stdin: pass it in a quoted heredoc (<<'EOF'), never in double quotes, where the shell drops a $ figure"
TEXT_FLAGS = ('free_text', 'typed', 'evidence', 'question', 'answers')
# What a shell leaves of a $ figure it expanded in double quotes: "$1,272.60" read ",272.60", "$5.00" read ".00".
CUT_FIGURE = re.compile(r'(?:^|(?<=[\s(]))[,.]\d')


def texts_given(args, stdin=None):
    """Each text flag's value, `-` read from stdin; one cut by the shell is refused with the way to pass it."""
    for flag in TEXT_FLAGS:
        value = getattr(args, flag, None)
        if value is None:
            continue
        if value == '-':
            if getattr(args, 'options', None) == '-':
                # Both cannot read stdin: the options come as the file their command keeps (ACC result's result.json),
                # the sentence on stdin (walk at 75db274a, 2026-12-04: single quotes went against every other relay).
                raise FlowError('stdin holds --options: pass --options the file its command keeps (ACC result writes '
                                '<eval folder>/result.json), and the sentence on stdin.')
            value = (stdin or sys.stdin).read().strip()
            if not value:
                raise FlowError(f'--{flag.replace("_", "-")} - read nothing from stdin.')
        elif CUT_FIGURE.search(value):
            cut = CUT_FIGURE.search(value)
            raise FlowError(f'--{flag.replace("_", "-")} holds "{value[max(0, cut.start() - 20):cut.end() + 8]}": the shell '
                            "dropped a $ figure. Pass the text on stdin: --" + flag.replace('_', '-')
                            + " - <<'EOF', the text, then EOF on its own line.")
        setattr(args, flag, value)
    return args

def parser():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--folder', default='.', help='The working folder the job lives in')
    nouns = p.add_subparsers(dest='noun', required=True)
    # --folder after the verb too: `toolkit.py job state --folder .` was refused "unrecognized arguments" (Desktop
    # session, PR 270 at 2c94a2a9, 2026-12-04 19:48:09). SUPPRESS keeps the one given before the noun when none follows.
    folder = argparse.ArgumentParser(add_help=False)
    folder.add_argument('--folder', default=argparse.SUPPRESS, help='The working folder the job lives in')

    def verbs(noun, help_):
        sub = nouns.add_parser(noun, help=help_).add_subparsers(dest='verb', required=True)
        add = sub.add_parser
        sub.add_parser = lambda *a, **k: add(*a, parents=[folder], **k)
        return sub

    job = verbs('job', "A skill's job: its flow, picks and run")
    s = job.add_parser('start', help="Start or resume the job from a skill's flow.json")
    s.add_argument('--flow', required=True); s.add_argument('--samples')
    s.add_argument('--intent', choices=['improve'])
    s.add_argument('--sample'); s.add_argument('--fresh', action='store_true')
    acc = verbs('account', 'The person\'s Atlan account')
    acc.add_parser('check', help='Measure sign-in')
    acc.add_parser('access', help='Measure whether this account may create a workspace and change the one picked')
    acc.add_parser('login', help='Sign in through the Atlan CLI (opens the browser, waits up to 180 seconds), then measure sign-in')
    wsp = verbs('workspace', 'The demo workspace to use, found before its agent')
    wsp.add_parser('check', help='Measure job:demo_workspace: the person\'s demo workspace in Atlan')
    ag = verbs('agent', 'An agent with context and traces')
    ag.add_parser('check', help="Look for the person's demo agent in Atlan")
    a = ag.add_parser('prepare')
    a.add_argument('--sample', required=True)
    imp = verbs('improvement', 'Metric Studio proposals')
    imp.add_parser('check')
    pub = imp.add_parser('publish', help='Release each tested change in Atlan')
    pub.add_argument('--evals', action='store_true', help='also add the fixed questions to the agent\'s evals')
    imp.add_parser('unpublished', help='Keep the tested changes here; nothing goes to Atlan')
    for verb in ('apply', 'revise', 'undo'):
        v = imp.add_parser(verb); v.add_argument('--issue', required=True)
        if verb == 'revise': v.add_argument('--input', required=True)
    iss = verbs('issue', 'Decisions about an issue')
    for verb in ('skip', 'reopen', 'keep'):
        iss.add_parser(verb).add_argument('--issue', required=True)
    reg = verbs('regress', "The agent's other scenarios, compared with their previous run")
    reg.add_parser('start'); reg.add_parser('collect'); reg.add_parser('skip')
    e = reg.add_parser('explain'); e.add_argument('--scenario', required=True); e.add_argument('--issue', required=True)
    e.add_argument('--text', required=True)
    chk = verbs('check', 'The applied fixes and their evidence')
    chk.add_parser('start'); chk.add_parser('collect')
    e = chk.add_parser('explain'); e.add_argument('--scenario', required=True); e.add_argument('--text', required=True)

    # `status` too: a Codex run asked for `job status` and was refused (final round 3, PR 270 at b2624d3c).
    job.add_parser('state', aliases=['status'], help='Stage, what is open, the next question, due chips, the tracker')
    t = job.add_parser('tasks', help='Record whether this session keeps a task list')
    t.add_argument('--kept', choices=('yes', 'no'))
    t.add_argument('--synced', action='store_true', help='your task list now matches the tracker: gives the card that waited')
    question = verbs('question', 'Questions as cards, and the picks')
    g = question.add_parser('get', help='The card for a question id, default first, with plain lines')
    g.add_argument('id'); g.add_argument('--free-text', help=f'the card\'s one sentence; {STDIN}')
    g.add_argument('--options', help="a composed card's options, or the result of the command a text_from card names: "
                                     "a JSON file, or - for stdin")
    c = question.add_parser('choose', help='Record a pick; refuses an unknown option; returns where it leads')
    c.add_argument('option', help='<question id>.<option id>, or the question id with --typed')
    c.add_argument('--evidence', help=STDIN); c.add_argument('--typed', help=f'their own words, where the question takes them; {STDIN}')
    c.add_argument('--answers', help=f'a card set\'s answers, JSON {{header: option or their words}}; {STDIN}')
    d = question.add_parser('aside', help='Record an off-script reply at the open card, picking nothing; returns that card as next')
    d.add_argument('id'); d.add_argument('--typed', required=True, help=f'their words; {STDIN}')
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
    ed.add_argument('--run-dir', help="the run to change; with --fix, the job's run when left out")
    ed.add_argument('--evals', help="a fix of an accuracy check: its eval folder, so the card shows the missed question")
    ed.add_argument('--misses', help='with --evals: the missed questions the fix is for, by case id, comma separated')
    ed.add_argument('--fix', type=int, help='with --evals: apply fix n of <evals>/fixes.json, its changes, rules and '
                                            'misses as written there; no request file')
    ed.add_argument('request', nargs='?', help='a JSON file outside the run (none with --fix)')
    milestone = verbs('milestone', 'What the person sees when work lands')
    v = milestone.add_parser('show', help='Draw the due chip or card')
    v.add_argument('kind', nargs='?')
    answer = verbs('answer', 'Answered questions')
    w = answer.add_parser('record', help='Record an answered question')
    w.add_argument('--question', required=True, help=STDIN)
    return p


# The request `metrics edit` takes (kit/metrics.py runs it), as its help says.
EDIT_REQUEST = ('The request file is {"name", "changes": [{"path", "value"}], "before", "after"}: path is a field of the '
                "metric's or saved query's definition (formula, source.sql, mandatory_filters, a query's sql, description), "
                'before and after the rule in plain words. A passing check keeps the change and hands over the edit card in '
                'show_first; a failing check restores the old rule. On a warehouse it returns run_on_warehouse with sql: run '
                'it, then edit again with {"name", "result"} (the rows, or {"error": ...}).')


# Every result names the exact command that runs this toolkit: a model starting a new turn rebuilt the path from a
# variable it did not have and ran "undefined/analytics-toolkit/scripts/toolkit.py" (Codex, PR 270 at 1ba33428, turn 9).
TOOLKIT = f'python3 "{Path(__file__).resolve()}"'


def failure_reply(error, status, folder=".", argv=None):
    """A failure either hands control back to the flow or prints a fixed stopping point."""
    move = getattr(error, 'next', None)
    if not move and status == 'refused' and not getattr(error, 'status', None) and argv:
        import shlex
        move = {'kind': 'command', 'run': shlex.join(argv),
                'say': 'Correct the input using reason and retry this command silently; supply corrected stdin where requested.'}
    text = str(error)
    result = {'status': status, 'reason' if status == 'refused' else 'message': text,
              'next': move or ({'kind': 'command', 'run': 'job state'} if status == 'refused' and not getattr(error, 'status', None) else {'kind': 'stop'}), 'toolkit': TOOLKIT + ' --folder ' + __import__('shlex').quote(str(Path(folder).resolve()))}
    if move:
        result['relay'] = 'Follow next silently. Get its card from the toolkit; never compose options.'
    elif status == 'refused' and not getattr(error, 'status', None):
        result['relay'] = 'Correct the command using reason and retry silently. If input from the person is needed, run job state and show its card. Never print this usage error.'
    else:
        result.update(print=text, relay='Show print exactly, then stop. Never compose options or work around this failure.')
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser().parse_args(argv)
    f = args.folder
    try:
        texts_given(args)
        cmd = (args.noun, args.verb)
        if cmd == ('metrics', 'edit'):   # prints its own result: the edit card, or blocked with the reason
            if args.fix is None and not (args.run_dir and args.request):
                raise FlowError('metrics edit takes --run-dir and a request file, or --evals <eval folder> --fix <n>.')
            return edit(args.run_dir, args.request, f, args.evals, args.misses, args.fix, TOOLKIT)
        if cmd == ('job', 'start'): result = start(f, args.flow, args.samples, args.intent, args.sample, args.fresh)
        elif cmd == ('account', 'check'): result = check_account(f)
        elif cmd == ('account', 'access'): result = check_access(f)
        elif cmd == ('account', 'login'): result = login_account(f)
        elif cmd == ('workspace', 'check'): result = workspace_check(f)
        elif cmd == ('agent', 'check'): result = agent_check(f)
        elif cmd == ('agent', 'prepare'): result = prepare(f, args.sample)
        elif cmd == ('improvement', 'check'): result = improvement.check_improvements(f)
        elif cmd == ('improvement', 'publish'): result = improvement.publish(f, args.evals)
        elif cmd == ('improvement', 'unpublished'):
            result = reply(f, improvement.keep_unpublished(f), {'kept': 'unpublished'},
                           {'kind': 'stop', 'print': 'Nothing was published. The tested changes stay here; say "publish the changes" when you are ready.'})
        elif args.noun == 'improvement':
            data = json.loads(sys.stdin.read() if args.input == '-' else Path(args.input).read_text()) if args.verb == 'revise' else None
            result = improvement.execute(f, args.verb, args.issue, data)
        elif args.noun == 'issue': result = issue.execute(f, args.verb, args.issue)
        elif args.noun == 'regress':
            from kit import regress
            result = regress.execute(f, args.verb, getattr(args, 'scenario', None), getattr(args, 'issue', None),
                                     (sys.stdin.read() if args.text == '-' else args.text) if args.verb == 'explain' else None)
        elif args.noun == 'check':
            result = check.execute(f, args.verb, getattr(args, 'scenario', None),
                                   (sys.stdin.read() if args.text == '-' else args.text) if args.verb == 'explain' else None)
        elif cmd in (('job', 'state'), ('job', 'status')):
            job = load_job(f)
            result = reply(f, job, {})
        elif cmd == ('job', 'tasks'): result = record_tasks(f, args.kept, args.synced)
        elif cmd == ('question', 'get'): result = get_question(f, args.id, args.free_text, args.options)
        elif cmd == ('question', 'choose'): result = choose(f, args.option, args.evidence, args.typed, args.answers)
        elif cmd == ('question', 'aside'): result = aside(f, args.id, args.typed)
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
        print(json.dumps({**result, 'toolkit': TOOLKIT + ' --folder ' + __import__('shlex').quote(str(Path(f).resolve()))}, ensure_ascii=False))
    except FlowError as error:
        if getattr(error, 'status', None) in (401, 403, 404):
            from kit.flow import invalidate
            from kit.job import save_job
            job = load_job(f); invalidate(job); save_job(f, job)
        print(json.dumps(failure_reply(error, 'refused', f, argv)))
        return 0
    except (DemoError, ProjectError, OSError, ValueError) as error:
        print(json.dumps(failure_reply(error, 'error', f)))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
