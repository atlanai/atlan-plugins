"""The `answer` noun: an answered question, recorded, and the question the flow asks after it."""
from kit.job import back_to_open, load_job, project, reply, save_job


def record_answer(folder, text):
    job = load_job(folder)
    job['answers'].append(text)
    after = job['_flow']['stages'].get('after_answer')
    open_q = job['_flow']['questions'].get(job.get('expect')) or {}
    if job.get('expect') and job['expect'] != after and not open_q.get('typed'):
        # A detour at a card that takes no question of theirs: the answer is kept, and the card is asked again; the
        # step it answers is not done (an answer before the save would tick "Ask your agent" early).
        save_job(folder, job)
        return reply(folder, job, {'recorded': text, 'detour': True},
                     back_to_open(job, f"the card is still open: question get {job['expect']} and ask it again"))
    if job.get('run_dir'):
        project(job['run_dir'], 'journey', 'asked')
    job['answered_last'] = True   # the card after this answer carries it, and only that card
    if after:
        job['expect'] = after
    save_job(folder, job)
    # The card is named with how to get it: with a bare move, a Codex run wrote its own "What would you like next: another
    # question, an accuracy check, ...?" and never got the card (demo-off-script at aa79bcd8, turn 13).
    return reply(folder, job, {'recorded': text}, {'kind': 'question', 'run': after, 'say': AFTER.format(card=after)}
                 if after else None)


AFTER = ("question get {card} now, with the card's one sentence as --free-text - on stdin (<<'EOF'): its card carries "
         "the answer card and asks what next. Show it as its relay says, with no question or words of your own around it.")
