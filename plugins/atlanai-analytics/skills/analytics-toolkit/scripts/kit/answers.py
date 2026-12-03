"""The `answer` noun: an answered question, recorded, and the question the flow asks after it."""
from kit.job import load_job, project, reply, save_job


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
