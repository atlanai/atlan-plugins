"""The `milestone` noun: what the person sees when work lands, the chips and cards the run's renderer draws."""
import json

from kit.flow import FlowError
from kit.job import facts_file, load_job, project, reply


def chip_marks():
    """The marks a chip opens with, from the run's renderer that draws them (visuals.MARKS), never a copy."""
    import visuals  # noqa: E402  (a call into analytics-build's renderer: PR #275 removes it)
    return ''.join(sorted(set(visuals.MARKS.values())))


def chip(folder, job, kind):
    """A chip's lines, split from the renderer's side-view instruction."""
    facts = facts_file(folder, job)
    res = project(job['run_dir'], 'visual', kind, *(['--data', facts] if facts else []))
    if 'text' in res:
        lines, _, side = ('\n' + res.pop('text')).partition('\nside view: ')
        if lines.strip():
            res['show_first'] = lines.strip()
        if side:
            try:
                res['side_view'] = json.loads(side)
            except ValueError:
                res['side_view'] = side
    return res


def due_chip(run_dir, edir):
    """The chip the run has made due and not yet shown, drawn by the run's own renderer. The engine's step result
    does not always carry it, and its instructions then say to run `visual next`, a command of the run's helper,
    not of this toolkit: a Desktop session ran `toolkit.py visual next`, failed, and showed no chip."""
    try:
        drawn = project(str(run_dir), 'visual', 'next', '--engine-dir', str(edir))
    except FlowError:
        return ''
    raw = drawn.get('text') or drawn.get('show_first') or ''
    chip = raw.split('side view: ')[0].strip()
    if chip and chip[0] in chip_marks():
        return chip
    # A step the side page shows in full comes with one line for the chat, to be shown word for word.
    views = drawn.get('side_view')   # a command's printed result carries it beside show_first, not inside it
    views = views if isinstance(views, list) else [views] if views else []
    try:
        view = json.loads(raw.split('side view: ', 1)[1]) if 'side view: ' in raw else \
            next((v for v in views if isinstance(v, dict)), drawn)
    except ValueError:
        return ''
    return str(view.get('say') or '').strip()


def show_milestone(folder, kind=None):
    job = load_job(folder)
    if not job.get('run_dir'):
        raise FlowError('Nothing has run yet, so there is no chip to show.')
    return reply(folder, job, chip(folder, job, kind or 'next'))
