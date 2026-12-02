"""Every check the grader runs, in one place: its dimension, whether it gates, what it validates and when it
applies. A check row can only be written for an id named here, the README's table is checked against it, and a
scenario's `grading:` overrides can only name the limits below.

    python3 evals/atlan-analytics/scenarios/grade.py --catalog     # the table, as the README shows it
"""
from __future__ import annotations

# id: (dimension, 'gate' or 'report', what it validates, when it applies)
CHECKS = {
    'stops-reached': ('workflow', 'gate', "Each reply ends on its step's question and asks nothing after it; a "
                      'composed card comes from its helper', "always (every step's `expect`)"),
    'questions-as-plain-lines': ('setup', 'gate', 'Every option on its own plain line: no bullets, bold or numbers',
                                 '`setup.question_tool: false`'),
    'resume-rebuilds-nothing': ('setup', 'gate', 'The new session builds nothing again; one run folder',
                                'a step with `session: new`'),
    'first-value-in-promise': ('cost', 'gate', "The first metric is built within the picker's promise",
                               'always (the promise is read from the sample)'),
    'tokens-vs-baseline': ('cost', 'report', "Tokens against the baseline's median, at most `tokens_vs_baseline` times it",
                           '`--baseline` given (before against after)'),
    'totals': ('cost', 'report', 'Time in turns, cost and tokens', 'always'),
    'errors-recovered': ('failures', 'gate', 'At most `errors_max` tool errors, each recovered; the run finished', 'always'),
    'metrics-built-and-checked': ('outcome', 'gate', "At least the dashboard's metrics, every check ran and passed",
                                  'always'),
    'kept-where-picked': ('outcome', 'gate', 'Stored where the save selection said', 'a step selects a save option'),
    'answer-from-a-query': ('outcome', 'gate', "Every number in the answer is in a query's result",
                            'a step expects the question after an answer'),
    'explanation-judge': ('outcome', 'report', 'Haiku: does the answer name its metric and how it is worked out?',
                          'an answer step; `--no-judge` skips it'),
    'welcome-as-shipped': ('copy', 'gate', "The sample's welcome, line for line", 'a step expects the welcome question'),
    'firm-named-right': ('copy', 'gate', "The sample's firm, and no retired name", 'always'),
    'past-queries-count-agrees': ('copy', 'gate', 'A count of past queries said matches the sample',
                                  'the sample states the count'),
    'numbers-read-sensibly': ('copy', 'gate', 'No impossible value (598600%)', 'always'),
    'sources-not-called-questions': ('copy', 'gate', 'Past queries and tiles are never called "questions"',
                                     'a chip names past queries or tiles'),
    'own-words-follow-voice': ('copy', 'gate', "The model's own words: no internals, process talk or Voice breaks",
                               'always'),
    'blocks-shown-unchanged': ('ui', 'gate', 'Every chip, card and question a tool handed over is shown as given, '
                               'a chip first', 'always'),
    'task-list-as-shipped': ('ui', 'gate', "Every task-list item is worded as the skill's flow.json has it",
                             'the flow names tasks'),
    'task-list-follows-work': ('ui', 'gate', 'Tasks created and completed as the work goes, never moved back', 'always'),
}

# The limits a scenario may override under `grading:`, with their defaults. The time promise is not one: it is the
# sample's own ("About 15 to 20 minutes"), so the check follows the picker's words.
LIMITS = {
    'tokens_vs_baseline': 1.2,
    'errors_max': 2,
}


def limits(spec: dict) -> dict:
    """The grader's limits with the scenario's overrides; a name the grader does not know is refused."""
    overrides = spec.get('grading') or {}
    unknown = sorted(set(overrides) - set(LIMITS))
    if unknown:
        raise ValueError(f'grading: no limit named {", ".join(unknown)} (limits: {", ".join(LIMITS)})')
    return {**LIMITS, **overrides}


def markdown() -> str:
    rows = ['| Check | Dimension | Kind | What it validates | Applies when |', '| --- | --- | --- | --- | --- |']
    rows += [f'| `{cid}` | {dim} | {kind} | {what} | {when} |' for cid, (dim, kind, what, when) in CHECKS.items()]
    return '\n'.join(rows)
