"""A person's decisions about one issue, independent of its metric proposal."""
from kit.flow import FlowError
from kit.job import load_job, save_job, reply, guard
from kit.improvement import issue_of, current_issue, facts, proposal_record, save_proposal, metric_path, picked, clear_pick, decided
from kit.account import request


def execute(folder, verb, number):
    job = load_job(folder); guard(job, 'issue ' + verb)
    row = issue_of(job, number)
    if verb == 'skip':
        decided(row, 'skip')
        row['status'] = 'skipped'
        row.pop('decision', None)
    else:
        if current_issue(job) is not row:
            raise FlowError('Use the issue on the current card first.')
        if verb == 'reopen':
            if not picked(job, 'retry'):
                raise FlowError('Choose Try another change on this issue first.')
            if row['status'] not in ('not held', "couldn't test", 'skipped') and not row.get('regression'):
                raise FlowError('Only an open or skipped change can be reopened.')
            # A different change, written from why the last one didn't hold, then its fix card, asked alone. Reopened on
            # the same change, the card offered one already in the metric (an empty preview), and the model's own new
            # change was refused for want of the person's words (Desktop, 2026-12-10).
            row['status'] = 'proposed'; row.pop('kept', None); row.pop('regression', None)
            row.update(decision='change', retry=True); row.pop('typed', None)
            job['improve'].pop('regress', None)   # a new change is compared again from the start
            save_proposal(job, row, proposal_record(job, row, request('get', metric_path(row)), row['changes']))
        elif verb == 'keep':
            if not picked(job, 'keep'):
                raise FlowError('Choose Keep it as is on this issue first.')
            row['kept'] = True
        for action in ('retry', 'undo', 'keep'):
            clear_pick(job, action)
    job.pop('expect', None)
    facts(job); save_job(folder, job)
    return reply(folder, job, {'issue':number,'status':row['status']})
