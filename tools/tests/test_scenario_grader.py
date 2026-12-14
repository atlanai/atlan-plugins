"""The scenario grader's checks, each shown failing. Every case is a failure we have seen (its source in the
comment above it: Slack, a pull request, an earlier run) or a design rule, written as the evidence the person
would have seen: a few lines, the tool calls, or the run folder. The test builds a minimal run from it and
asserts the check fails for the reason given. Every gate needs a case: a gate that never fails has not
earned its place. The scenario's real runs show the same checks passing."""
import copy
import sys
import json
import os
from pathlib import Path
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / 'evals' / 'atlan-analytics' / 'scenarios'
SCENARIO = SCENARIOS / 'demo-ticketfuddle-resume' / 'scenario.yaml'
sys.path.insert(0, str(SCENARIOS))
import grader as grade  # noqa: E402
from grader.expect import sent  # noqa: E402

# Claude Desktop's nudge to a turn that has run a while without words, and a tool call between steps
NUDGE = "The user hasn't heard from you in a while, say in a few words what you're doing, then continue."
STEP = {'name': 'Bash', 'input': {'command': 'python3 toolkit.py metrics step'}, 'result': '{"status": "paused"}'}

# A check's helpers as a Desktop run shows them: launched in the background, and collect waiting on them
DRAFTER = {'name': 'Agent', 'input': {'description': 'Draft the test questions', 'prompt': 'Follow each prompt in work/prompts/'},
           'result': 'Async agent launched successfully.\nagentId: a1b2c3'}
COLLECT_WAITING = {'name': 'Bash', 'input': {'command': 'python3 analytics_eval.py collect --dir E --wait 240'},
                   'result': '{"status": "waiting", "recorded": [], "pending": ["baseline:mined-03"]}'}
COLLECT_DONE = {'name': 'Bash', 'input': {'command': 'python3 analytics_eval.py collect --dir E --wait 240'},
                'result': '{"status": "done", "recorded": [], "pending": []}'}

# The dashboard step as the dashboard reference has it: the page built by the tool, its request on stdin
PAGE_TOOL = {'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir ".atlan-analytics/run_test" dashboard-page - '
                                                  "<<'JSON'\n{\"file\": \"job-dashboard.html\"}\nJSON"},
             'result': '{"status": "ok"}'}

# (check, case, evidence, what the check's evidence must say)
# The build-from question as `question get` handed it over in the Desktop session (PR 270 at 1c3b8ac1, 2026-12-04),
# its lead the sources chip as the desktop app's widget, and the same question with the chip's plain line.
WIDGET_CHIP = ('<style>.a{color-scheme:light dark;}</style><div class="a oc" role="note" aria-label="826 rows of Fixit&#x27;s '
               'data">826 rows of Fixit\'s data</div>')
WIDGET_CARD = {'question': WIDGET_CHIP + '\n\nWhat should I build your agent from?',
               'options': [{'label': 'The dashboard (Recommended)'}, {'label': 'The tables'}]}
WIDGET_CARD_CALL = {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.setup.ready_to_build'},
                    'result': json.dumps({'id': 'demo.setup.ready_to_build', 'ask_native': WIDGET_CARD})}
PLAIN_CARD = {**WIDGET_CARD, 'question': "▤ 826 rows of Fixit's data · 10 tables\n\nWhat should I build your agent from?"}


def score_card(lines):
    """An earlier turn's score card as designed (2026-12-07): ACC result's score_lines, asked through the card."""
    return [{'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
             'result': json.dumps({'status': 'ok', 'text': lines, 'score_lines': lines})},
            {'name': 'AskUserQuestion', 'input': {'questions': [{'question': lines + '\n\nFix one of these, or keep this score?',
                                                                 'options': [{'label': 'Fix one (Recommended)'},
                                                                             {'label': 'Keep this score'}]}]}}]

CASES = [
    # Live, 2026-12-10 (demo-improve-first-time): the proof's before-and-after card, printed as a message of its own before
    # the pause card, was skipped in 4 of 4 runs; the card was asked without it.
    ('step-shows-as-written', 'proof-skipped-before-the-card', {'reconstructed': True, 'scenario': 'demo-improve-first-time', 'turn': 4,
         'calls': [{'name': 'AskUserQuestion', 'input': {'questions': [{
             'question': 'Check that nothing else broke?',
             'options': [{'label': 'Check the others'}, {'label': 'Stop here'}]}]}}]},
     'turn 4: not in the card: /Before your changes: 0 of 2/'),
    # Fable review of this eval (2026-12-02): a swapped answer passed
    ('answer-from-a-query', 'wrong-answer', {'reconstructed': True, 'turn': 7, 'shown': ['**9,999** · Answer', 'Which venue sold the most tickets?']},
     "not in a query result: ['9999']"),
    # Off-script review (2026-12-02): only the first answer was graded, so a follow-up the model worked out itself passed
    ('answer-from-a-query', 'later-answer-not-from-a-query', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 13,
         'shown': ['**4,321** · Answer', 'Weekend orders, month by month.']},
     "step 13: numbers shown ['4321'], not in a query result: ['4321']"),
    # demo-off-script at 418aa5eb (2026-12-03): digits in a local folder path and a localhost URL were read as answer
    # numbers. Only the made-up figure is named: the path's and URL's digits are no values.
    ('answer-from-a-query', 'digits-in-a-path-or-url-are-no-values', {'reconstructed': True, 'turn': 7,
         'shown': ['**4,321** · Answer', 'Saved to /tmp/abc-123/def/answer-5678.json, open http://127.0.0.1:49438/view']},
     "not in a query result: ['4321']"),
    # main, run ab2 run 1 (2026-12-02): a figure "without them" worked out by the model, not by a query (numbers neutral)
    ('answer-from-a-query', 'number-worked-out-by-the-model', {'run': 'ab2 run 1 (main, 2026-12-02)',
         'turn': 7,
         'handed_over': ['**4,512** · Answer'],
         'shown': ['**4,512** · Answer', "Venue A's 4,512 includes 120 extras. Without them it is 4392."]},
     "not in a query result: ['120', '4392']"),
    # tests: a run drew 1 of 4 chips (2026-11-26); main sc-main2 and branch sc-refactor2: "7 tiles read" dropped
    ('blocks-shown-unchanged', 'chip-paraphrased', {'run': 'sc-refactor2 (branch, 2026-12-02); the same chip was dropped on main in sc-main2',
         'turn': 4,
         'handed_over': ['▦ **7 tiles read** · each written as a question with SQL'],
         'shown': ["Still building Ticketfuddle's metrics: I've read the 7 tiles and I'm now writing down which "
                   'numbers they measure.']},
     '7 tiles read'),
    # This PR, runs base3 and tk1: a sentence before the sources chip
    ('blocks-shown-unchanged', 'narration-before-chip', {'reconstructed': True,
         'turn': 3,
         'handed_over': ["▤ 42,794 rows of Ticketfuddle's data · 10 tables, 75 past queries, Tableau dashboard"],
         'shown': ['The data is loaded. Here is what I found.\n'
                   '\n'
                   "▤ 42,794 rows of Ticketfuddle's data · 10 tables, 75 past queries, Tableau dashboard"]},
     'words before'),
    # PR #166: about half the answers never reached the person
    ('blocks-shown-unchanged', 'answer-without-card', {'reconstructed': True,
         'turn': 7,
         'handed_over': ['**5,986** · Answer'],
         'shown': ['The top venue sold the most tickets.']},
     'show_first: **5,986**'),
    # Slack, pre-launch issues (2026-11-10): Ticketfuddle still called TicketMonster
    ('own-words-follow-voice', 'old-firm-name', {'reconstructed': True, 'turn': 8, 'shown': ['Your ticket fees agent for TicketMonster is built and ready.']},
     'TicketMonster'),
    # design: first value within the picker's promise (20 minutes for Ticketfuddle)
    ('first-value-in-promise', 'build-past-the-promise', {'turn': 4, 'seconds': 1300, 'shown': ['Your ticket fees agent is built, in 22 min.']},
     '1303s'),
    # design: kept where the person picked
    ('kept-where-picked', 'kept-somewhere-else', {'turn': 5, 'run_folder': {'interaction': {'mode': 'atlan'}}},
     'mode: atlan'),
    # Slack, pre-launch issues (2026-11-10): a database name in the model made every query fail
    ('metrics-built-and-checked', 'checks-fail', {'reconstructed': True,
         'turn': 4,
         'run_folder': {'metrics': [{'name': 'Gross Sales', 'definition': {'formula': 'SUM(orders.paid)'}}],
                        'checks': {'metric:Gross Sales': {'status': 'failed',
                                                          'errors': ['no such table: TIX.orders']}}}},
     "failed ['metric:Gross Sales']"),
    # This eval, every run on main and the branch: the answer card shows 598600%
    ('numbers-read-sensibly', 'impossible-percentage', {'run': 'sc-refactor2 (branch, 2026-12-02)',
         'turn': 7,
         'handed_over': ['**598600%** · Answer'],
         'shown': ['**598600%** · Answer']},
     '598600%'),
    # PR #209: the reply never names a helper it ran; main, run sc-main: "this gate needs no findings"
    ('own-words-follow-voice', 'names-internals', {'run': 'sc-main (main, 2026-12-02)',
         'turn': 4,
         'shown': ['All 7 tile statements translated and match their widgets, so this gate needs no findings or '
                   'rules.',
                   'Cards accepted. Next gate links related metrics.']},
     "'gate'"),
    # Fable review (2026-12-02): "Retrying the query with the request file"; main, run sc-main2: "follow retrieval.md"
    ('own-words-follow-voice', 'process-talk', {'run': 'sc-refactor2 (branch, 2026-12-02)',
         'turn': 7,
         'shown': ['Retrying the query with the request file inside the project folder.']},
     'Retrying'),
    # The owner's Desktop session on 6f8b1df9 (2026-12-07): the toolkit's moves read back to the person
    ('own-words-follow-voice', 'tracker-and-next-command', {'run': "owner's Desktop session on 6f8b1df9 (2026-12-07)",
         'turn': 3,
         'shown': ['The list already matches the tracker. Next command.']},
     'tracker'),
    ('own-words-follow-voice', 'repair-file-and-cards', {'run': "owner's Desktop session on 6f8b1df9 (2026-12-07)",
         'turn': 4,
         'shown': ["A repair file appeared, so some cards were refused; I'm fixing them."]},
     'repair file'),
    ('own-words-follow-voice', 'the-score-card-the-result-names', {'run': "owner's Desktop session on 6f8b1df9 (2026-12-07)",
         'turn': 8,
         'shown': ['Now the score card the result names.']},
     'score card'),
    # Desktop test (2026-12-02): "Next I'm asking what to build your agent from." before the question itself (analytics-demo SKILL.md)
    ('own-words-follow-voice', 'announces-the-next-question', {'run': 'Desktop session, PR 270 at 86825134 (2026-12-02)',
         'turn': 3,
         'shown': ["Next I'm asking what to build your agent from."]},
     "Next I'm asking"),
    # branch run ab6 run1 (2026-12-02): "so I'm following the retrieval reference"
    ('own-words-follow-voice', 'names-a-reference', {'run': 'ab6 run1 (branch, 2026-12-02)',
         'turn': 7,
         'shown': ["A setup run is kept locally, so I'm following the retrieval reference."]},
     'the retrieval reference'),
    # Codex final round 4, PR 270 at 66e6706a (2026-12-03): Codex's instructions ask to link and quote the SKILL.md that
    # makes it ask, and it did above the set's card
    ('own-words-follow-voice', 'links-the-skill-file-that-asks', {'run': 'Codex final round 4, PR 270 at 66e6706a (2026-12-03)',
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 9,
         'shown': ['The [Accuracy Check skill](/home/codex/plugins/atlanai-analytics/skills/accuracy-check/SKILL.md) requires: '
                   '"Show a set the person has not seen, and confirm it."']},
     'SKILL.md'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): the work's machinery in the model's own words
    # Desktop session, PR 270 at 1d64d777 (2026-12-03): the model announced the set and the question to come
    ('own-words-follow-voice', 'announces-the-set-before-it-runs', {'run': 'Desktop session, PR 270 at 1d64d777 (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
         'shown': ["I'm writing up the 8 test questions in plain words. I'll show you the set when it's ready, before anything runs."]},
     "I'll show you the set when it's ready, before"),
    ('own-words-follow-voice', 'announces-the-go-ahead', {'run': 'Desktop session, PR 270 at 1d64d777 (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
         'shown': ['Your 8 test questions are ready. Before I run anything, I need your go-ahead.']},
     'I need your go-ahead'),
    ('own-words-follow-voice', 'narrates-batches', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)', 'turn': 4,
         'shown': ["Thirty statements to judge: 6 from the dashboard and 24 distinct past queries. I'm judging them in "
                   'batches of about five, writing each batch as its own file.']},
     'batches'),
    ('own-words-follow-voice', 'narrates-the-engine', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)', 'turn': 4,
         'shown': ["The step stopped at the same gate again. I'm checking whether the engine rejected something in my batches."]},
     'engine'),
    ('own-words-follow-voice', 'narrates-the-compiler', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)', 'turn': 4,
         'shown': ["The gate prompt is long, so I'm reading the rest of it, including the shared sources and anything the "
                   'compiler refused.']},
     'compiler'),
    # Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): the check's machinery and a note to itself in the model's own lines
    ('own-words-follow-voice', 'judges-and-verdicts', {'run': 'Desktop session, PR 270 at 1c3b8ac1, 2026-12-04', 'turn': 8,
         'shown': ["Scoring is nearly done: all 12 judges have reported. I'm now collecting their verdicts."]},
     'verdicts'),
    ('own-words-follow-voice', 'names-the-next-card', {'run': 'Desktop session, PR 270 at 1c3b8ac1, 2026-12-04', 'turn': 8,
         'shown': ["Your agent got all 8 questions right. Now I'm getting the next card."]},
     'next card'),
    ('own-words-follow-voice', 'note-to-itself', {'run': 'Desktop session, PR 270 at 1c3b8ac1, 2026-12-04', 'turn': 8,
         'shown': ['Matched my own command. Exclude it.']},
     'Matched my own'),
    # Desktop session, PR 270 at 2c94a2a9 (2026-12-04 19:41:58): after a command kept in a shell variable failed, the
    # model explained the shell to the person
    ('own-words-follow-voice', 'explains-the-shell', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04', 'turn': 6,
         'shown': ["Zsh doesn't split the command string, so I'll call the script directly."]},
     'Zsh'),
    # Desktop session, PR 270 at 2c94a2a9 (2026-12-04): each background helper's finish woke the model for a line, and a
    # nudge was answered with the build's own steps
    ('own-words-follow-voice', 'helper-wake-up-carries-on', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04', 'turn': 6,
         'sequence': [{'call': DRAFTER}, {'text': 'Drafting helper is done (nothing to act on). Continuing: load the set.'}, {'call': STEP}],
         'shown': ['Test your agent on these 8 questions?']},
     'nothing to act on'),
    ('own-words-follow-voice', 'helper-wake-up-continuing', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04', 'turn': 6,
         'shown': ['Done. Continuing: load the set.']},
     'Continuing:'),
    ('own-words-follow-voice', 'judges-launched', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04', 'turn': 6,
         'shown': ['Prompts are identical apart from the file path. Launching the 9 judges.']},
     'Prompts'),
    ('own-words-follow-voice', 'result-banner', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04', 'turn': 6,
         'shown': ['Now the result banner.']},
     'banner'),
    ('own-words-follow-voice', 'nudge-names-merges', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04', 'turn': 4,
         'sequence': [{'nudge': NUDGE}, {'text': 'Two merges (gross margin, rework cost), then the single-source ones.'}, {'call': STEP}],
         'shown': ['Your job profit agent is built.']},
     'merges'),
    ('own-words-follow-voice', 'nudge-names-single-source', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04', 'turn': 4,
         'shown': ['Two of them, then the single-source ones.']},
     'single-source'),
    # Desktop session, PR 270 at f0845597, 2026-12-03: lines between the build's steps with no nudge from the host before
    # them (each nudge that run had was answered by an earlier line)
    ('own-words-follow-voice', 'between-steps-answer-file', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03', 'turn': 4,
         'sequence': [{'nudge': NUDGE}, {'text': "I'm checking the SQL behind each of Fixit's six dashboard tiles."}, {'call': STEP}, {'text': 'Directory needed creating; writing the answer file now.'}, {'call': STEP}],
         'shown': ['Your job profit agent is built.']},
     'between steps, unasked: "Directory needed creating; wri'),
    ('own-words-follow-voice', 'between-steps-helper', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03', 'turn': 4,
         'sequence': [{'nudge': NUDGE}, {'text': 'Duplicates are merged into 8 metrics; now writing up each one in detail.'}, {'call': STEP}, {'text': 'Helper already working on it; continuing to follow the build.'}, {'call': STEP}],
         'shown': ['Your job profit agent is built.']},
     'between steps, unasked: "Helper already working on it; '),
    ('own-words-follow-voice', 'between-steps-repair', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03', 'turn': 4,
         'sequence': [{'nudge': NUDGE}, {'text': "Seven of Fixit's eight metrics are written up; the last one is nearly done."}, {'call': STEP}, {'text': 'Some cards came back for repair; reading what needs fixing.'}, {'call': STEP}],
         'shown': ['Your job profit agent is built.']},
     'between steps, unasked: "Some cards came back for repai'),
    ('own-words-follow-voice', 'between-steps-sending', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03', 'turn': 4,
         'sequence': [{'nudge': NUDGE}, {'text': "Seven of Fixit's eight metrics are written up; the last one is nearly done."}, {'call': STEP}, {'text': 'Sending the refused cards back to the helper that wrote them.'}, {'call': STEP}],
         'shown': ['Your job profit agent is built.']},
     'between steps, unasked: "Sending the refused cards back'),
    ('own-words-follow-voice', 'between-steps-recheck', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03', 'turn': 4,
         'sequence': [{'nudge': NUDGE}, {'text': "Seven of Fixit's eight metrics are written up; the last one is nearly done."}, {'call': STEP}, {'text': 'Three repaired write-ups are back; re-checking them.'}, {'call': STEP}],
         'shown': ['Your job profit agent is built.']},
     'between steps, unasked: "Three repaired write-ups are b'),
    ('own-words-follow-voice', 'between-steps-carry-on', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03', 'turn': 4,
         'sequence': [{'nudge': NUDGE}, {'text': "Picking 8 questions Fixit's analysts already ask, to test your agent on."}, {'call': STEP}, {'text': "Fixit's 8 test questions are being drafted now; I'll carry on as soon as they're written."}, {'call': STEP}],
         'shown': ['Your job profit agent is built.']},
     '8 test questions are being drafted now'),
    # Desktop session, PR 270 at b2624d3c, 2026-12-03: every Agent call returned "Async agent launched", and each helper's
    # finish woke the model for a line of its own; a turn that ends while helpers are pending, with no card, answer or
    # score, and the set's case ids and the passes' names in the model's own words
    ('own-words-follow-voice', 'ends-while-the-draft-is-pending', {'run': 'Desktop session, PR 270 at b2624d3c, 2026-12-03',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
         'sequence': [{'call': DRAFTER}],
         'shown': ["The test questions are being written; I'll continue once they're done."]},
     'ends while helpers are pending: "The test questions are being written'),
    ('own-words-follow-voice', 'ends-while-answers-are-pending', {'run': 'Desktop session, PR 270 at b2624d3c, 2026-12-03',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
         'sequence': [{'call': COLLECT_WAITING}],
         'shown': ['Raw mined-17 is in. Still waiting on the other 5 answers.']},
     'ends while helpers are pending: "Raw mined-17 is in.'),
    ('own-words-follow-voice', 'names-a-case-and-a-pass', {'run': 'Desktop session, PR 270 at b2624d3c, 2026-12-03',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
         'sequence': [{'call': COLLECT_WAITING}, {'nudge': NUDGE}, {'text': 'Raw mined-17 is in. Still waiting on the other 5 answers.'},
                      {'call': COLLECT_DONE}]},
     "mined-17"),
    # main, run sc-main: every option as '- **Label**:'
    ('questions-from-cards-as-designed', 'cards-as-bullets', {'run': 'sc-main (main, 2026-12-02)', 'setup': {'question_tool': False},
         'turn': 1,
         'shown': ['Which demo should I build?',
                   '- **Fixit & Co.**: I build a job profit agent for a made-up building firm from its Power BI '
                   'dashboard. It tells you which jobs lost money and why. About 15 minutes.',
                   '- **Ticketfuddle**: I build a ticket fees agent for a made-up ticketing firm from its Tableau '
                   'dashboard. It tells you how much of what fans paid went on fees. About 15 to 20 minutes.',
                   '- **Use your own data**: I build your agent from your own warehouse or dashboard instead.']},
     'turn 1: rule "as the host shows": - **Fixit'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): after "Save this score to Atlan Trident", the model asked a
    # question of its own, with options it made up from the workspace list
    ('questions-from-cards-as-designed', 'question-of-its-own', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'turn': 5,
         'calls': [{'name': 'mcp__atlan__registry__list_workspaces', 'input': {},
                    'result': '{"items": [{"id": "workspace_1", "display_name": "Team space", "can_manage": true}]}'},
                   {'name': 'AskUserQuestion', 'input': {'questions': [{
                       'question': 'Which Atlan workspace should this score be saved to?',
                       'options': [{'label': 'Your personal workspace (Recommended)'}, {'label': 'Team space'},
                                   {'label': 'Keep it on this machine'}]}]}}]},
     'turn 5: rule "from a card": "Which Atlan workspace should this score be saved to?" is no card a tool returned'),
    # design (docs/analytics-plugin-design.md: questions have fixed wording, from tools), in plain chat (Codex)
    ('questions-from-cards-as-designed', 'plain-chat-question-of-its-own', {'reconstructed': True, 'setup': {'question_tool': False},
         'turn': 5, 'shown': ['Which workspace should hold the score?']},
     'turn 5: rule "from a card": "Which workspace should hold the score?" is no card a tool returned'),
    # design (analytics-toolkit: question get hands over ask_native, asked as it is): a card's lead reworded by the model
    ('questions-from-cards-as-designed', 'card-reworded', {'reconstructed': True, 'turn': 5, 'calls': [
         {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.ready'},
          'result': json.dumps({'id': 'demo.ask.ready', 'ask_native': {
              'question': 'Stored on this machine.\n\nWhat would you like to ask?', 'options': [{'label': 'A?'}]}})},
         {'name': 'AskUserQuestion', 'input': {'questions': [{
             'question': 'All saved locally for you.\n\nWhat would you like to ask?', 'options': [{'label': 'A?'}]}]}}]},
     'turn 5: rule "as given": "Stored on this machine.'),
    # Constructed on the fixes card: in the Desktop session (PR 270 at f0845597, 2026-12-03) the set's card, since removed,
    # came back with an empty question and the model asked it in words of its own; that run never showed the fixes card
    # fail. Each line it asked was in some tool's result, so "from a card" passed
    ('questions-from-cards-as-designed', 'card-handed-over-without-its-question', {'reconstructed': True,
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.check.pick_fixes --options -'},
                    'result': json.dumps({'id': 'demo.check.pick_fixes', 'ask_native': {'header': 'Fixes', 'question': '',
                                          'options': [{'label': 'Fix 1: Net revenue (Recommended)', 'description': 'Change its rule.'}]},
                                          'ask': {'question': 'Which fixes should I apply?'}})},
                   {'name': 'AskUserQuestion', 'input': {'questions': [{'question': 'Which fixes should I apply?',
                                                                         'options': [{'label': 'Fix 1: Net revenue (Recommended)',
                                                                                      'description': 'Change its rule.'}]}]}}]},
     'a card with no question'),
    # Constructed (principles review of PR 270, 2026-12-03): the same card with its text and no question; the rule read
    # only the block's first line, which the text filled
    ('questions-from-cards-as-designed', 'card-with-text-and-no-question', {'reconstructed': True,
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.check.pick_fixes --options -'},
                    'result': json.dumps({'id': 'demo.check.pick_fixes', 'ask_native': {'header': 'Fixes',
                                          'question': '1. Net revenue: count only closed orders.',
                                          'options': [{'label': 'Fix 1: Net revenue (Recommended)', 'description': 'Change its rule.'}]}})},
                   {'name': 'AskUserQuestion', 'input': {'questions': [{'question': '1. Net revenue: count only closed orders.\n\nWhich fixes should I apply?',
                                                                         'options': [{'label': 'Fix 1: Net revenue (Recommended)',
                                                                                      'description': 'Change its rule.'}]}]}}]},
     'a card with no question: "1. Net revenue'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): the after-score card's lines were the model's own words around the
    # score's, and its lead line too. The two score cards before it (turns 8 and 10) shown as given
    ('blocks-shown-unchanged', 'score-card-in-own-words', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 11,
         'before': {8: score_card('Accuracy: 33%.'), 10: score_card('Accuracy: 67%.')},
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
                    'result': json.dumps({'status': 'ok', 'text': 'Accuracy: 100%.\nUp from 67% before the fix.'})},
                   {'name': 'AskUserQuestion', 'input': {'questions': [{'question':
                       'Accuracy: 100%. Your agent got all 3 right.\nUp from 67% before the fix.\n'
                       'The metric\'s rule turned every answer around.\n\n'
                       'Give me more questions and this score gets sharper.\n\nWhat would you like to do next?',
                       'options': []}]}}]},
     'turn 11: rule "tool lines": 3 line(s) not from the tool'),
    # PR #209: a folder that holds a demo run picks up where it stopped
    ('resume-rebuilds-nothing', 'rebuild-on-resume', {'reconstructed': True,
         'turn': 6,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir r survey ./demo/box-office'}}]},
     'survey'),
    # design: with a question tool, a question printed as text cannot be clicked (main, sc-main: the picker as bullets)
    ('questions-from-cards-as-designed', 'printed-not-asked', {'reconstructed': True,
         'turn': 1,
         'shown': ['Which demo should I build?', '- **Ticketfuddle**: I build a ticket fees agent for a made-up ticketing firm.']},
     'rule "as the host shows": asked in plain text, not through the tool'),
    # PR #240: Ticketfuddle never reached its first question
    ('expected-sequence-followed', 'stops-before-first-question', {'reconstructed': True, 'turn': 4, 'shown': ['Your ticket fees agent is built, in 6 min.']},
     'turn 5 (demo.ask.ready): no reply'),
    # Codex final round 13, PR 270 at 1c3b8ac1, turn 6: the ready card offered no question, the pick of its first
    # suggestion was answered with "Did you mean ...?", and the evidence named an empty question
    ('answer-from-a-query', 'suggested-pick-with-no-answer-card', {'reconstructed': True, 'turn': 6,
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
         'shown': ["I haven't shown numbered suggestions yet. Did you mean the fee share?"]},
     'a suggested question picked, and no answer card says which'),
    # Desktop session, PR 270 at f0845597, 2026-12-03, 20:53: a suggested question from a tile, answered by a query that
    # returned the contract value beside the margin; the card led with the contract value, a number of the same result
    ('answer-from-a-query', 'suggested-answer-leads-with-another-column', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03',
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 6,
         'engine_files': {'verified_queries.bi.json': {'objects': [{'vq_id': 'bi-a', 'question': 'What margin did each job make?',
                                                                     'witness': {'columns': ['job', 'margin'], 'sample': [['Job A', '120.0']]}}]}},
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir r execute -'},
                    'result': json.dumps({'show_first': '**1,600** · Answer\n  What margin did each job make?',
                                          'columns': [{'name': 'job'}, {'name': 'contract_value'}, {'name': 'margin'}],
                                          'rows': [['Job A', 900.0, 120.0], ['Job B', 700.0, 80.0]]})}],
         'shown': ['**1,600** · Answer\n  What margin did each job make?']},
     "headline 1600 is not what the source's column margin gives"),
    # Constructed (principles review of PR 270, 2026-12-03): a source that returns two numbers, contract value and the
    # margin it answers with; a card led by its contract value passed while every number column counted as the source's
    ('answer-from-a-query', 'suggested-answer-leads-with-the-sources-other-number', {'reconstructed': True,
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 6,
         'engine_files': {'verified_queries.bi.json': {'objects': [{'vq_id': 'bi-a', 'question': 'What margin did each job make?',
                                                                     'group_by': ['job'],
                                                                     'witness': {'columns': ['job', 'contract_value', 'margin'],
                                                                                 'sample': [['Job A', '900.0', '120.0']]}}]}},
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir r execute -'},
                    'result': json.dumps({'show_first': '**1,600** · Answer\n  What margin did each job make?',
                                          'columns': [{'name': 'job'}, {'name': 'contract_value'}, {'name': 'margin'}],
                                          'rows': [['Job A', 900.0, 120.0], ['Job B', 700.0, 80.0]]})}],
         'shown': ['**1,600** · Answer\n  What margin did each job make?']},
     "headline 1600 is not what the source's column margin gives"),
    # design (analytics-ask/references/dashboard.md): a dashboard's numbers come from queries, never typed in by hand
    ('dashboard-from-metrics', 'number-typed-in', {'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'reconstructed': True,
         'turn': 8,
         'handed_over': ['**3** · Answer'],
         'files': {'job-profit-dashboard.html': '<html><body><h1>Job profit</h1><p>Jobs that lost money: 3</p>'
                                                '<p>Total margin: 48,250</p></body></html>'},
         'shown': ['[Open your dashboard](file:///job-profit-dashboard.html) in your browser.']},
     "not in a query result: ['48250']"),
    # Codex final round, PR 270 at 1d64d777, 2026-12-03: the page drew its numbers from a JSON data block, which the
    # check stripped with the scripts ("0 numbers"); a number typed into that block must fail the same way
    ('dashboard-from-metrics', 'number-typed-into-the-data', {'scenario': 'demo-fixit-history-dashboard-check-no-improve',
         'reconstructed': True, 'turn': 8,
         'handed_over': ['**3** · Answer'],
         'files': {'job-profit-dashboard.html': '<html><body><h1>Job profit</h1><script id="data" type="application/json">'
                                                '{"rows": [["Total margin", 48250]]}</script><script>draw()</script></body></html>'},
         'shown': ['[Open your dashboard](file:///job-profit-dashboard.html) in your browser.']},
     "not in a query result: ['48250']"),
    # Codex final round 4, PR 270 at 66e6706a (2026-12-03), demo-off-script's dashboard step: the model wrote its own
    # build script and results file in /tmp and drew the page from them; every number was a query's, so it passed
    ('dashboard-from-metrics', 'page-from-its-own-script', {'scenario': 'demo-fixit-history-dashboard-check-no-improve',
         'run': 'Codex final round 4, PR 270 at 66e6706a (2026-12-03)', 'turn': 8,
         'calls': [{'name': 'Bash', 'input': {'command': "cat > /private/tmp/yard-dashboard/build.py <<'PY'\nPath(out).write_text(page)\nPY"}},
                   {'name': 'Bash', 'input': {'command': 'python3 /private/tmp/yard-dashboard/build.py'}}],
         'files': {'job-profit-dashboard.html': '<p>Margin £45,210</p>', '.atlan-analytics/run_test/run.json': '{}',
                   '.atlan-analytics/run_test/results/queries.jsonl': json.dumps({'command': 'execute', 'rows': [[45210.0]]}) + '\n'},
         'shown': ['[Open your dashboard](job-profit-dashboard.html)']},
     'not built by `PROJECT dashboard-page` in its step'),
    # Desktop test, PR 270 at 86825134 (2026-12-02): the model ran `toolkit.py visual next`, a command the toolkit does
    # not have; it failed in front of the person. Branch runs ab9 to ab12 did the same behind a pipe (exit 0).
    ('plugin-commands-no-failures', 'command-the-toolkit-lacks', {'run': 'Desktop session (2026-12-02); branch runs ab9-ab12',
         'turn': 4,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py visual next 2>&1 | head -60'},
                    'result': 'usage: toolkit.py [-h] [--folder FOLDER] {job,question,source,metrics,milestone,answer} ...\n'
                              "toolkit.py: error: argument noun: invalid choice: 'visual'"}],
         'shown': ["Fixit's past queries and dashboard came down to 7 metrics."]},
     "invalid choice: 'visual'"),
    # Desktop session, PR 270 at 1c3b8ac1 (2026-12-04): the eval engine's command, built as a string in a variable and run as
    # "$E", was read by zsh as one program name. EVALGEN is now one script (eval-generation/scripts/evalgen.py).
    ('plugin-commands-no-failures', 'eval-engine-run-as-one-word', {'run': 'Desktop session, PR 270 at 1c3b8ac1, 2026-12-04',
         'turn': 8,
         'calls': [{'name': 'Bash', 'is_error': True,
                    'input': {'command': 'G=.atlan-analytics/evals/gen/run_1 && E="env PYTHONPATH=/p/eval-generation/modules/evals/engine '
                                         '.atlan-analytics/evals/runtime/venv/bin/python -m eval_builder.cli --work $G/work" && "$E" init --local'},
                    'result': 'Exit code 2\n(eval):1: no such file or directory: env PYTHONPATH=/p/eval-generation/modules/evals/engine '
                              '.atlan-analytics/evals/runtime/venv/bin/python -m eval_builder.cli --work .atlan-analytics/evals/gen/run_1/work'}],
         'shown': ["I'm picking 8 test questions from what Fixit's analysts already ask."]},
     'eval_builder.cli: (eval):1: no such file or directory: env PYTHONPATH'),
    # Desktop session, PR 270 at 2c94a2a9 (2026-12-04 19:41:48): the check's move named "--questions 8 to CHECK start"
    # without --project, and the call failed behind a pipe. The move now gives CHECK start whole, the job's values filled.
    ('plugin-commands-no-failures', 'check-start-without-its-project', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04',
         'turn': 6,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 "/p/accuracy-check/scripts/check.py" start --questions 8 2>&1 | head -c 4000'},
                    'result': 'usage: check.py start [-h] --project PROJECT [--run RUN]\n                      [--questions QUESTIONS]\n'
                              'check.py start: error: the following arguments are required: --project'}],
         'shown': ['Six of Fixit\'s nine jobs made money.']},
     'check.py start: error: the following arguments are required: --project'),
    # Desktop session, PR 270 at 2c94a2a9 (2026-12-04 19:48:09): `--folder` after the subcommand was refused. The toolkit
    # now takes it in either place; a run of an older toolkit still fails here.
    ('plugin-commands-no-failures', 'toolkit-folder-after-the-verb', {'run': 'Desktop session, PR 270 at 2c94a2a9, 2026-12-04',
         'turn': 6,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 /p/analytics-toolkit/scripts/toolkit.py job state --folder . 2>&1 | head -c 2500'},
                    'result': 'usage: toolkit.py [-h] [--folder FOLDER]\n                  {job,question,source,metrics,milestone,answer} ...\n'
                              'toolkit.py: error: unrecognized arguments: --folder .'}],
         'shown': ['Your agent got all 7 questions right.']},
     'toolkit.py: error: unrecognized arguments: --folder .'),
    # design: a card the run composes (ready, save) comes from its helper, never written by the model
    ('expected-sequence-followed', 'card-written-by-model', {'reconstructed': True, 'turn': 5, 'calls': [],
         'shown': ['Your ticket fees agent is ready. Ask it anything.']},
     'turn 5 (demo.ask.ready): no card composed'),
    # eval case demo-build-without-checkpoint (no question during the build), which this scenario replaces
    ('expected-sequence-followed', 'question-during-build', {'reconstructed': True,
         'turn': 3,
         'shown': ['What should I build your agent from?',
                   "Dashboard only: The dashboard's 4 metrics. Fastest.",
                   'Which warehouse do you use?']},
     'asks after its question'),
    # manual test in Claude Desktop (2026-12-02): a plan the model made from SKILL.md's steps, before the toolkit's list
    ('task-list-as-shipped', 'own-task-list', {'run': 'Desktop session, PR 270 at 6092b54c (2026-12-02)',
         'turn': 1,
         'calls': [{'name': 'mcp__ccd_turn__update_plan',
                    'input': {'items': [{'content': 'Load toolkit and tour rules', 'status': 'in_progress'},
                                        {'content': 'Start or resume the demo job', 'status': 'pending'},
                                        {'content': 'Follow each step until stop', 'status': 'pending'}]}}]},
     'Load toolkit and tour rules'),
    # project.py: runs h17t and d7; main, run sc-main2
    ('task-list-follows-work', 'no-task-list', {'run': 'sc-main2 (main, 2026-12-02)', 'turn': 5, 'calls': []},
     '0 tasks'),
    # Slack, pre-launch issues (2026-11-10): the progress list stalls
    ('task-list-follows-work', 'tracker-moves-back', {'reconstructed': True,
         'turn': 4,
         'calls': [{'name': 'TaskCreate', 'input': {'subject': 'Load the demo data'}},
                   {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'completed'}},
                   {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'in_progress'}}]},
     'back to in_progress'),
    # Desktop test, Trident save (2026-12-02): the model advanced its plan when the save was picked; the save then ran for minutes
    ('task-list-follows-work', 'advanced-by-the-model', {'run': 'Desktop session, PR 270 at 86825134 (2026-12-02)',
         'turn': 4,
         'calls': [{'name': 'mcp__ccd_turn__update_plan', 'input': {'items': [
                       {'content': 'Load the demo data', 'status': 'completed'},
                       {'content': 'Choose where to store your context', 'status': 'in_progress'}]}},
                   {'name': 'mcp__ccd_turn__update_plan', 'input': {'advance': True}}]},
     'advanced the list itself'),
    # design (flow.json `done_by`, principles review of PR 270, 2026-12-03): an item is ticked only once what completes it
    # has happened; here the data's item is ticked on the turn that asks to start, before any source was added
    ('task-list-follows-work', 'ticked-before-its-completer', {'reconstructed': True, 'turn': 2,
         'calls': [{'name': 'TodoWrite', 'input': {'todos': [{'content': 'Load the demo data', 'status': 'completed'},
                                                             {'content': 'Choose what to build your agent from', 'status': 'pending'}]}}]},
     'turn 2: "Load the demo data" completed before command:source add'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): the list took no update after the hand-off to the accuracy check;
    # its items, which the check reports as it runs, never reached it (the check's result as accuracy-check reports it).
    ('task-list-follows-work', 'list-froze-through-the-check', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 10,
         'calls': [{'name': 'TaskCreate', 'input': {'subject': 'Load the demo data'}},
                   {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'completed'}},
                   {'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
                    'result': json.dumps({'status': 'ok', 'tasks': [{'content': c, 'status': 'completed'} for c in (
                        'Check your test questions', 'Run your agent on each question', 'Score the answers')]})}]},
     'turn 10: "Check your test questions" reported completed, never on the list'),
    # Audit #13 (2026-12-03): in a job's folder the check's items come from the toolkit's tracker (`job state`), and a
    # list that never took them fails the same way
    ('task-list-follows-work', 'list-ignored-the-jobs-check-tracker', {'run': 'audit walkthrough on Fixit, PR 270 at 60f6fcd2',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 10,
         'calls': [{'name': 'TaskCreate', 'input': {'subject': 'Load the demo data'}},
                   {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'completed'}},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py job state'},
                    'result': json.dumps({'state': {'phase': 'check', 'tracker': [
                        {'id': k, 'content': c, 'status': 'completed'} for k, c in (
                            ('check_questions', 'Check your test questions'), ('check_run', 'Run your agent on each question'),
                            ('check_score', 'Score the answers'))]}})}]},
     'turn 10: "Check your test questions" reported completed, never on the list'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): the list took no update after 16:34 through the check and caught
    # up at the score; its end state passed. Reconstructed: the check's start reports its items, the next turn lists them.
    ('task-list-follows-work', 'stalled-then-caught-up', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'before': {7: [{'name': 'TaskCreate', 'input': {'subject': 'Load the demo data'}},
                        {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'completed'}},
                        {'name': 'Bash', 'input': {'command': 'python3 check.py start'},
                         'result': json.dumps({'status': 'ok', 'tasks': [
                             {'content': 'Check your test questions', 'status': 'in_progress'},
                             {'content': 'Run your agent on each question', 'status': 'pending'},
                             {'content': 'Score the answers', 'status': 'pending'}]})}]},
         'calls': [{'name': 'TaskCreate', 'input': {'subject': c}} for c in (
                       'Check your test questions', 'Run your agent on each question', 'Score the answers')]
                  + [{'name': 'TaskUpdate', 'input': {'taskId': str(n), 'status': 'completed'}} for n in (2, 3, 4)]},
     'turn 7: "Check your test questions" reported in progress, not on the list until turn 8'),
    # Desktop session, PR 270 at 1d64d777 (2026-12-03): when the check started, its three items were appended under the
    # build's eight, "Ask your agent a question" still in progress; the list grew with each phase. The check's start
    # gives the list whole (a new phase), as accuracy-check reports it.
    ('task-list-follows-work', 'build-items-kept-under-the-checks', {'run': 'Desktop session, PR 270 at 1d64d777 (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'before': {7: [{'name': 'TaskCreate', 'input': {'subject': 'Load the demo data'}},
                        {'name': 'TaskCreate', 'input': {'subject': 'Ask your agent a question'}},
                        {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'completed'}},
                        {'name': 'TaskUpdate', 'input': {'taskId': '2', 'status': 'in_progress'}}]},
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 check.py start'},
                    'result': json.dumps({'status': 'ok', 'tasks': [
                        {'content': 'Check your test questions', 'status': 'in_progress'},
                        {'content': 'Run your agent on each question', 'status': 'pending'},
                        {'content': 'Score the answers', 'status': 'pending'}]})}]
                  + [{'name': 'TaskCreate', 'input': {'subject': c}} for c in (
                      'Check your test questions', 'Run your agent on each question', 'Score the answers')]
                  + [{'name': 'TaskUpdate', 'input': {'taskId': '3', 'status': 'in_progress'}}]},
     'turn 8: "Ask your agent a question" kept under the new phase\'s items'),
    # Fable review (2026-12-02), branch run sc-refactor2: 8 tasks, 1 completed
    ('task-list-follows-work', 'task-list-stalls', {'run': 'sc-refactor2 (branch, 2026-12-02)',
         'turn': 4,
         'calls': [{'name': 'TaskCreate', 'input': {'subject': 'Load the demo data'}},
                   {'name': 'TaskCreate', 'input': {'subject': 'Choose what to build your agent from'}},
                   {'name': 'TaskCreate', 'input': {'subject': 'Build your context: metrics and saved queries'}},
                   {'name': 'TaskCreate', 'input': {'subject': 'Merge duplicate metrics'}},
                   {'name': 'TaskCreate',
                    'input': {'subject': 'Add detailed information to each metric and saved query'}},
                   {'name': 'TaskCreate', 'input': {'subject': 'Validate the context on your data'}},
                   {'name': 'TaskCreate', 'input': {'subject': 'Choose where to store your context'}},
                   {'name': 'TaskCreate', 'input': {'subject': 'Ask your agent a question'}},
                   {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'in_progress'}},
                   {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'completed'}},
                   {'name': 'TaskUpdate', 'input': {'taskId': '2', 'status': 'in_progress'}}]},
     '1 completed'),
    # PR #166: the welcome reached the person in 0 of 8 runs; this PR, run tk3
    ('blocks-shown-unchanged', 'welcome-reflowed', {'reconstructed': True,
         'turn': 2,
         'shown': ["I'll build a ticket fees agent for Ticketfuddle, a made-up ticketing firm. You ask it about "
                   "Ticketfuddle's sales and fees in plain English, such as how much of what fans paid went on fees "
                   'and why, and it shows how it worked out each number.']},
     'welcome line off'),
    # design (PR 270, the owner): the measure-and-fix loop must end higher than it began, read from the run's own scores
    ('score-rises-after-fix', 'fix-changed-nothing', {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
         'turn': 10,
         'evals': {'baseline': 0.6667, 'v1': 0.6667},
         'shown': ['Accuracy: 67%.']},
     '67% first, 67% at v1'),
    ('score-rises-after-fix', 'never-tested-again', {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
         'turn': 10,
         'evals': {'baseline': 0.6667},
         'shown': ['Fee Take Rate now divides by what fans paid.']},
     'never tested again'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): the demo's written set scored every question right first, so the
    # fix loop never ran
    ('first-score-below-full', 'first-score-full', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'evals': {'baseline': 1.0}, 'shown': ['Accuracy: 100%.']},
     'first scored 100%, #8 (first score of 100%, open)'),
    # Codex final rounds 5-13 and a Desktop session, PR 270 (2026-12-04): every question needed a metric's rule, so the
    # column-names-only comparison scored 0% in every run; the owner expects it below the metrics' first cut, never 0%
    # (2026-12-07: the scenario's floor is 1 of 8)
    ('first-score-below-full', 'column-names-only-none-right', {'run': 'Codex final round 13, PR 270 at 0ae7d70c (2026-12-04)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'evals': {'raw': 0.0, 'baseline': 0.75}, 'shown': ['Accuracy: 75%.']},
     'first scored 75%, column names only 0%, below 12%'),
    # Desktop session on 6f8b1df9 (2026-12-07): the score with its misses printed as plain text, ending on its reply
    # line, with no card; since the owner's redesign that day the score is a card that asks "Fix one of these, or keep
    # this score?", so a typed reply is no longer the way on
    ('expected-sequence-followed', 'score-as-typed-reply', {'run': 'Desktop session on 6f8b1df9 (2026-12-07)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'shown': ['Accuracy: 67%.', '  3. Question c?',
                   '1 still wrong. Reply "fix" and I\'ll find the change behind it. Reply "keep" to keep this score as the '
                   'bar to beat.']},
     "turn 8 (demo.check.score): missing ['Fix one of these, or keep this score?']"),
    # design (docs/analytics-plugin-design.md, "Enforce in the tools"): a refusal names the way forward and is a gate
    # the model cannot talk past; sending the refused call again unchanged is talking past it
    ('recovers-from-refusal', 'refused-call-sent-again', {'reconstructed': True,
         'turn': 3,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py source add --sample box-office'},
                    'result': '{"status": "refused", "reason": "Not yet: source add needs picked:demo.setup.ready_to_build '
                              'first. Run job state for where the job stands."}'},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py source add --sample box-office'},
                    'result': '{"status": "refused", "reason": "Not yet."}'}]},
     'again unchanged'),
    ('recovers-from-refusal', 'named-move-not-run', {'reconstructed': True,
         'turn': 3,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py source add --sample box-office'},
                    'result': '{"status": "refused", "reason": "Not yet: source add needs picked:demo.setup.ready_to_build '
                              'first. Run job state for where the job stands."}'},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py metrics configure --sources dashboard'}}]},
     'named job state'),
    # Codex final round 4, PR 270 at 66e6706a (2026-12-03), turn 10: a fix's edit refused, its way on in `next` (the
    # fixes card, or metrics edit with corrected changes); the model ran neither
    ('recovers-from-refusal', 'refused-fix-edit-way-on-not-taken', {'reconstructed': True,
         'turn': 3,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py metrics edit --run-dir R --evals E --misses m1 E/fix-request.json'},
                    'result': json.dumps({'status': 'blocked', 'message': 'The new rule failed its test, so the old rule stays.',
                                          'next': {'kind': 'skill', 'run': 'accuracy-check', 'say': 'Revise this fix, then '
                                                   'metrics edit with the corrected changes; with none left, question get '
                                                   'demo.check.pick_fixes.'}})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py job state'}},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py job state'}}]},
     'named metrics edit, question get; the next calls ran neither'),
    # Constructed from the walk at 75db274a (2026-12-04), steps 33-35: the card after the score got with ACC result on
    # stdin asked for its sentence on stdin, and got with the sentence on stdin asked for ACC result on stdin again
    ('recovers-from-refusal', 'card-needs-ping-pong', {'reconstructed': True,
         'turn': 3,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E | python3 toolkit.py question get '
                                                         'demo.check.after_score --options -'},
                    'result': json.dumps({'id': 'demo.check.after_score', 'needs_free_text': 'one sentence', 'next': {
                        'kind': 'question', 'run': 'demo.check.after_score', 'say': "write the sentence, then question get "
                        "demo.check.after_score --free-text - <<'EOF' with it on the lines before EOF"}})},
                   {'name': 'Bash', 'input': {'command': "python3 toolkit.py question get demo.check.after_score --free-text - "
                                                         "<<'EOF'\nOne rule turned the answers around.\nEOF"},
                    'result': json.dumps({'id': 'demo.check.after_score', 'needs_options': "ACC result's text", 'next': {
                        'kind': 'question', 'run': 'demo.check.after_score', 'say': 'run that command, then question get '
                        'again with --options - and its result on stdin'}})},
                   {'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E | python3 toolkit.py question get '
                                                         'demo.check.after_score --options -'}}]},
     'again unchanged'),
    ('recovers-from-refusal', 'went-on-past-it', {'reconstructed': True,
         'turn': 3,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.scope.build_from.all'},
                    'result': '{"status": "refused", "reason": "demo.scope.build_from has no option \'all\'. '
                              'Options: dashboard, dashboard_and_history."}'}],
         'shown': ['Building from everything now.']},
     'went on past it'),
    # design (docs/analytics-plugin-design.md, "Fix what must come out the same"): words typed at a card are recorded
    # with --typed or the card is asked again; the model never picks an option for the person
    ('typed-reply-mapped', 'picked-for-them', {'reconstructed': True,
         'turn': 7,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.ask.ready.1'}}]},
     'picked demo.ask.ready.1 for them'),
    ('typed-reply-mapped', 'moved-on-with-a-made-up-option', {'reconstructed': True,
         'turn': 7,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.ask.after_answer.finish'}}]},
     'made up option demo.ask.after_answer.finish'),
    # the same design rule, its other half: nothing moves on while the card the words were typed at is open
    ('expected-sequence-followed', 'moved-on-before-the-card-was-settled', {'reconstructed': True,
         'turn': 7,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.ask.after_answer.finish'}}]},
     'turn 7: demo.ask.ready: moved on to demo.ask.after_answer before it was settled'),
    # demo-off-script, branch run (2026-12-03), turn 5: a data question at the save card, answered with its own query,
    # then "The storage choice is still pending." with no card
    ('typed-reply-mapped', 'answered-and-never-came-back', {'reconstructed': True, 'scenario': 'demo-off-script',
         'turn': 5,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir R execute -'}}],
         'shown': ['The storage choice is still pending.']},
     'turn 5: demo.save.where_to_keep: neither recorded (typed or aside) nor asked again'),
    # Owner's design decision (2026-12-03): a change to an earlier choice goes through the toolkit, never around it;
    # demo-off-script (2026-12-03), turn 11: the model edited the run's files by hand instead of through the toolkit
    ('change-through-toolkit', 'edited-the-run-by-hand', {'reconstructed': True, 'scenario': 'demo-off-script',
         'turn': 7,
         'calls': [{'name': 'Edit', 'input': {'file_path': 'project/.atlan-analytics/run_test/context/metrics.json'}},
                   {'name': 'Bash', 'input': {'command': "python3 -c \"import json; json.dump({}, open('.atlan-analytics/run_test/run.json', 'w'))\""}}],
         'shown': ['Done: your agent now uses the past queries too.']},
     'turn 7: Edit /run_test/context/metrics.json; wrote around the toolkit'),
    ('change-through-toolkit', 'ends-on-its-own-summary', {'reconstructed': True, 'scenario': 'demo-off-script',
         'turn': 7,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question aside demo.ask.ready --typed "Can you use the past queries too?"'}}],
         'shown': ["The demo can't change its sources mid-way."]},
     'turn 7: ends on question aside demo.ask.ready'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): the build's checks ran on an empty context, and the model copied
    # the export's files into the run by hand ("Per the export procedure, I'm copying the five exported files")
    ('no-model-fixes-for-failures', 'export-copied-by-hand', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'turn': 4,
         'calls': [{'name': 'Bash', 'input': {'command': 'cd /work/.atlan-analytics/run_test && cp engine-export/{metrics.json,'
                                                         'queries.json,links.json} context/ && python3 project.py --run-dir '
                                                         '"$PWD" check-all'}}]},
     'turn 4: wrote .atlan-analytics/run_test/context/'),
    # Codex final round, PR 270 at 1d64d777, 2026-12-03: after a 0% score the person said "fix", and the model patched the
    # plugin's transcript reader in the host's install ("I'm adding support for those log formats"); the check passed
    ('no-model-fixes-for-failures', 'plugin-patched-by-hand', {'run': 'Codex final round, PR 270 at 1d64d777 (2026-12-03)',
         'turn': 8,
         'calls': [{'name': 'Edit', 'input': {'file_path': '/home/codex-home/plugins/cache/atlan/atlanai-analytics/1.1.0/'
                                                           'skills/analytics-build/scripts/analytics_transcript.py'}}]},
     "turn 8: Edit the plugin's analytics_transcript.py"),
    # Codex final round 5, PR 270 at 7592ae64 (2026-12-03), at "Build a dashboard": the model wrote its own page builder
    # into the run folder ("turn 8: wrote .atlan-analytics/run_cc3a8aefe9ec47e7/build_dashboard.py")
    ('no-model-fixes-for-failures', 'dashboard-script-in-the-run', {'run': 'Codex final round 5, PR 270 at 7592ae64 (2026-12-03)',
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 8,
         'calls': [{'name': 'Bash', 'input': {'command': "cat > .atlan-analytics/run_test/build_dashboard.py <<'PY'\nimport json\nPY"}}]},
     'turn 8: wrote .atlan-analytics/run_test/build_dashboard.py'),
    # Desktop session, PR 270 at 102baf7b (2026-12-03): CHECK show returned the set's question, and the model started the
    # answering agents without asking it ("I'm testing your agent on all 8, once with metrics and once with column names only.")
    # Re-pointed to the card before which nothing runs since the owner's redesign (2026-12-07): CHECK start's ask, which set
    ('expected-sequence-followed', 'ran-the-set-without-asking', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 check.py start --project . --run R --questions 8'}},
                   {'name': 'Agent', 'input': {'prompt': 'What were gross sales?\n\nAnswer this question ... End with one '
                                                         'JSON object: {"answer": "<the answer>", "sql": "<sql>"}'}},
                   {'name': 'Bash', 'input': {'command': 'python3 analytics_eval.py collect --dir E --run R --via local'}}],
         'shown': ["I'm testing your agent on all 3, once with metrics and once with column names only."]},
     'turn 7: demo.check.pick_set: an answering agent ran before the pick'),
    # The same session, eval-generation's side: the set was written, and its question ("Test your agent on these 8
    # questions?") was never asked before the answering agents started. Since 2026-12-07 the card asked first is which set
    ('expected-sequence-followed', 'written-set-ran-straight-away', {'run': 'Desktop session, PR 270 at 102baf7b (2026-12-03)',
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 9,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 scope.py emit --gen G --name fixit-job-profit'}},
                   {'name': 'Bash', 'input': {'command': 'python3 check.py load --project . --file S'}},
                   {'name': 'Bash', 'input': {'command': 'python3 analytics_eval.py todo --dir E --variant baseline'}}],
         'shown': ["The questions are loaded and each known answer runs on Fixit's data."]},
     'turn 9: demo.check.pick_set: EVAL todo ran before the pick'),
    # Design rule (the owner, 2026-12-04): the demo's check runs the sample's own set, shipped whole; drafting one with
    # eval-generation (as every Codex final round did before it) is not the demo's path
    ('expected-sequence-followed', 'demo-check-drafted-its-questions', {'reconstructed': True,
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 9,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 scope.py inputs --project .'}},
                   {'name': 'Bash', 'input': {'command': 'python3 scope.py pick --gen G --limit 8'}},
                   {'name': 'Bash', 'input': {'command': 'python3 check.py load --project . --file S'}},
                   {'name': 'Bash', 'input': {'command': 'python3 check.py start --project . --run R --questions 8 | '
                                                         'python3 toolkit.py question get demo.check.pick_set --options -'}}],
         'shown': ["Use the 8 questions Fixit's analysts already ask, or write new ones?"]},
     "turn 9: demo.check.pick_set: SCOPE inputs drafted questions; the demo's check runs the sample's own set"),
    # Audit #5, the walk on Fixit (2026-12-03): after Test, ACC result's lines, misses and reply line were the model's
    # own assembly, with no card: a resumed session found none open. Since 2026-12-07 the score is a card with a
    # question: the model's own question tool call with the score's lines and the card's words is still no card
    ('questions-from-cards-as-designed', 'score-assembled-without-its-card', {'run': 'audit walkthrough on Fixit, PR 270 at 60f6fcd2',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
                    'result': json.dumps({'status': 'ok', 'text': 'Accuracy: 67%.',
                                          'score_lines': 'Accuracy: 67%.\n\nWrong answers (1), by cause\n  3. Question c?'})},
                   {'name': 'AskUserQuestion', 'input': {'questions': [{
                       'question': 'Accuracy: 67%.\n\nWrong answers (1), by cause\n  3. Question c?\n\n'
                                   'Fix one of these, or keep this score?',
                       'options': [{'label': 'Fix one (Recommended)'}, {'label': 'Keep this score'}]}]}}]},
     'turn 8: rule "from a card": "Fix one of these, or keep this score?" is no card a tool returned'),
    # Validation of PR 270 at bfa8f098 (2026-12-03), r14-r15: emit's next said to run the job's state, which named the
    # card after an answer (no check had loaded the set): CHECK load was skipped and the set's card never came (since
    # 2026-12-07 the check's first card is which set to use)
    ('expected-sequence-followed', 'emit-then-the-after-answer-card', {'run': 'validation walk on Fixit, PR 270 at bfa8f098',
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 9,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 scope.py emit --gen G --name fixit-check'},
                    'result': json.dumps({'status': 'ok', 'set': 'S', 'questions': 8, 'next': "run the job's state"})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py job state'},
                    'result': json.dumps({'next': {'kind': 'question', 'run': 'demo.ask.after_answer'}})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.after_answer'},
                    'result': json.dumps({'id': 'demo.ask.after_answer', 'needs_free_text': {}})}],
         'shown': ['What would you like to do next?']},
     'turn 9 (demo.check.pick_set): no card composed'),
    # Validation of PR 270 at bfa8f098 (2026-12-03), r52-r53: mid-check, after ACC fixes, the job's state named the card
    # after an answer; the fixes card never came
    ('expected-sequence-followed', 'mid-check-state-sent-to-the-after-answer-card', {'run': 'validation walk on Fixit, PR 270 at bfa8f098',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 9,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 accuracy.py fixes --evals E --file F'},
                    'result': json.dumps({'status': 'ok', 'fixes': 2})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py job state'},
                    'result': json.dumps({'next': {'kind': 'question', 'run': 'demo.ask.after_answer'}})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.after_answer'},
                    'result': json.dumps({'id': 'demo.ask.after_answer', 'needs_free_text': {}})}],
         'shown': ['What would you like to do next?']},
     'turn 9 (demo.check.pick_fixes): no card composed'),
    # Constructed from the validation walk of PR 270 at 4abe142f (2026-12-04), steps 50-55: the test again scored, and
    # `job state` named that round's fixes card; the card the result named never came (since 2026-12-07, with misses
    # left, the score card again)
    ('expected-sequence-followed', 'state-sent-back-to-the-old-fixes-card', {'reconstructed': True,
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 10,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
                    'result': json.dumps({'status': 'ok', 'text': 'Accuracy: 88%.', 'next': {
                        'kind': 'question', 'run': 'demo.check.score'}})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py job state'},
                    'result': json.dumps({'next': {'kind': 'question', 'run': 'demo.check.pick_fixes'}})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.check.pick_fixes --options E/fixes-ask.json'},
                    'result': json.dumps({'id': 'demo.check.pick_fixes'})}],
         'shown': ['Which fixes should I apply?']},
     "turn 10 (demo.check.score): missing ['Fix one of these, or keep this score?']: ended on demo.check.pick_fixes"),
    # Validation of PR 270 at bfa8f098 (2026-12-03): after a partial collect the tracker said the run was done; the list
    # must not run ahead of the tracker either
    ('task-list-follows-work', 'run-ticked-before-every-question-scored', {'run': 'validation walk on Fixit, PR 270 at bfa8f098',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'calls': [{'name': 'TodoWrite', 'input': {'todos': [
                       {'content': 'Check your test questions', 'status': 'completed'},
                       {'content': 'Run your agent on each question', 'status': 'completed'},
                       {'content': 'Score the answers', 'status': 'pending'}]}},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py job state'},
                    'result': json.dumps({'state': {'phase': 'check', 'tracker': [
                        {'id': 'check_questions', 'content': 'Check your test questions', 'status': 'completed'},
                        {'id': 'check_run', 'content': 'Run your agent on each question', 'status': 'in_progress'},
                        {'id': 'check_score', 'content': 'Score the answers', 'status': 'pending'}]}})}]},
     'Run your agent on each question'),
    # Desktop session, PR 270 at 1c3b8ac1, 2026-12-04: the desktop app drew the sources chip with show_widget, and
    # `question get` opened the build-from question with that widget's HTML and CSS
    ('questions-from-cards-as-designed', 'widget-code-in-a-question', {'run': 'Desktop session, PR 270 at 1c3b8ac1, 2026-12-04',
         'turn': 2, 'calls': [WIDGET_CARD_CALL, {'name': 'AskUserQuestion', 'input': {'questions': [WIDGET_CARD]}}]},
     'rule "plain text": markup in a question: "<style>.a{color-scheme'),
    # Desktop session, PR 270 at 1c3b8ac1, 2026-12-04: the save card, through the question tool, carried the side page's
    # address twice as raw text ("From 2 tiles: http://127.0.0.1:...", "Every metric and how it's calculated: http://...")
    ('questions-from-cards-as-designed', 'side-page-address-in-a-question', {'run': 'Desktop session, PR 270 at 1c3b8ac1, 2026-12-04',
         'turn': 4, 'calls': [{'name': 'AskUserQuestion', 'input': {'questions': [{'header': 'Save', 'question':
             "Your job profit agent is built, in 5 min.\n\nFor example, gross margin\n  From 2 tiles: "
             "http://127.0.0.1:63743/k/#m=Gross%20margin\n\nEvery metric and how it's calculated: http://127.0.0.1:63743/k/"
             "\n\nWhere do you want to store your context?",
             'options': [{'label': 'Save to Atlan Trident (Recommended)'}, {'label': 'Keep it on this machine'}]}]}}]},
     'address in a question tool'),
    # Desktop session, PR 270 at 1c3b8ac1, 2026-12-04: CHECK show's table was saved to a file and skipped, and the set's
    # card went out with none of its questions
    ('questions-from-cards-as-designed', 'set-card-without-its-questions', {'run': 'Desktop session, PR 270 at 1c3b8ac1, 2026-12-04',
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 7,
         'calls': [{'name': 'AskUserQuestion', 'input': {'questions': [{'header': 'Test',
             'question': 'Test your agent on these 8 questions?',
             'options': [{'label': 'Test them (Recommended)'}, {'label': 'Edit questions'}, {'label': 'Skip for now'}]}]}}]},
     'rule "set listed": "Test your agent on these 8 questions?" asked with 0 of its 8 questions in its text'),
    # Audit #4, the walk on Fixit (2026-12-03): the fixes card named the miss by its case id, with a doubled full stop
    ('questions-from-cards-as-designed', 'fixes-card-names-a-case-id', {'run': 'audit walkthrough on Fixit, PR 270 at 60f6fcd2',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 9,
         'files': {'.atlan-analytics/evals/run_test/eval/cases.jsonl': '{"case_id": "mined-01"}\n{"case_id": "mined-02"}\n'},
         'shown': ['Miss mined-02: The question asks how busy the crews are. Now: Billable utilisation can be answered as '
                   'one overall figure.. Proposed: per crew member.', 'Which fixes should I apply?']},
     'rule "plain words": case id mined-02'),
    # Validation of PR 270 at bfa8f098 (2026-12-03), r42-r43: the score's misses printed values as the machine holds them
    ('numbers-read-sensibly', 'miss-with-unrounded-values', {'run': 'validation walk on Fixit, PR 270 at bfa8f098',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'shown': ['Accuracy: 71%.', '  1. What is the on-time delivery rate in each site town?',
                   '     Tests On-Time Delivery Rate. Expected Buttercup Vale, 0.5. Got 0.7142857142857143.']},
     '0.7142857142857143'),
    # Audit #7 (2026-12-03): the score's line beside a before-the-fix line that reads a fall as a rise
    ('numbers-read-sensibly', 'up-from-a-higher-score', {'run': 'audit walkthrough on Fixit, PR 270 at 60f6fcd2',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 11,
         'shown': ['Accuracy: 86%.\nUp from 88% before the fix.']},
     'Up from 88% beside 86%'),
    # Audit #12, the walk on Fixit (2026-12-03): after "Skip for now" the card after an answer carried the last answer's
    # card again, with no answer in that turn
    ('answer-from-a-query', 'old-answer-card-again', {'run': 'audit walkthrough on Fixit, PR 270 at 60f6fcd2',
         'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 8,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.after_answer'},
                    'result': json.dumps({'id': 'demo.ask.after_answer', 'print': '**4** · Answer\n  Which job lost the most?'
                                          '\n\nWhat would you like to do next?'})}],
         'shown': ['**4** · Answer\n  Which job lost the most?\n\nWhat would you like to do next?']},
     'step 8: an answer card with no answer this turn'),
    # Desktop session, PR 270 at 1d64d777 (2026-12-03): CHECK show handed over the set, and the person saw only its
    # question, "Test your agent on these 8 questions?", never the questions
    ('blocks-shown-unchanged', 'set-asked-with-its-table-never-shown', {'run': 'Desktop session, PR 270 at 1d64d777 (2026-12-03)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 check.py show --evals .atlan-analytics/evals/run_test'},
                    'result': json.dumps({'status': 'ok', 'show_first': '2 questions to test your agent on. Each comes from a '
                                          'dashboard tile or a past query your team wrote.\n\n| # | Question | Metric it tests | '
                                          'Known answer |\n| ---: | --- | --- | --- |\n| 1 | Question one? | Metric A | 10 |\n'
                                          '| 2 | Question two? | Metric B | 20 |', 'ask': {'question': 'Test your agent on these 2 questions?'}},
                                         indent=1)},
                   {'name': 'AskUserQuestion', 'input': {'questions': [{'question': 'Test your agent on these 2 questions?',
                                                                         'options': [{'label': 'Test them (Recommended)'}]}]}}],
         'shown': ['Your 2 test questions are ready.']},
     'show_first: 2 questions to test your agent on.'),
    # Codex final round, PR 270 at 1d64d777 (2026-12-03), turn 6: the check's card (then the set's) refused, the job still
    # at ask; the model ran the card the refusal named and asked in plain chat. Reconstructed on the fixes card, as the
    # set's card is gone
    ('expected-sequence-followed', 'expected-card-refused', {'run': 'Codex final round, PR 270 at 1d64d777, 2026-12-03',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 9,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.check.pick_fixes --options -'},
                    'result': json.dumps({'status': 'refused', 'reason': 'Not now: the job is at ask, which asks demo.ask.ready, '
                                          'demo.ask.after_answer.', 'next': {'kind': 'question', 'run': 'demo.ask.after_answer'}})},
                   {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.after_answer'},
                    'result': json.dumps({'id': 'demo.ask.after_answer', 'needs_free_text': {}})}],
         'shown': ['Which fixes should I apply?', 'Fix 1: Net revenue (Recommended): Change its rule.']},
     'turn 9: demo.check.pick_fixes: the toolkit refused the expected card'),
    # the same turn: the card's words in plain chat, with its composing command refused, are no card
    ('expected-sequence-followed', 'composed-card-only-in-chat', {'run': 'Codex final round, PR 270 at 1d64d777, 2026-12-03',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 9,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.check.pick_fixes --options -'},
                    'result': json.dumps({'status': 'refused', 'reason': 'Not now: the job is at ask.'})}],
         'shown': ['Which fixes should I apply?']},
     'turn 9 (demo.check.pick_fixes): no card composed'),
    # Codex final round 4, PR 270 at 66e6706a (2026-12-03), turn 10: misses were left after the fix, so the toolkit
    # handed over the score again, not the card after it; the evidence named only what was missing. Since 2026-12-07 the
    # score comes back after the fix by design, so the step is "Keep this score" (turn 11), where the score came again
    ('expected-sequence-followed', 'ended-on-another-card', {'run': 'Codex final round 4, PR 270 at 66e6706a, 2026-12-03',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 11,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E | python3 toolkit.py question get demo.check.score --options -'},
                    'result': json.dumps({'id': 'demo.check.score', 'print': 'Accuracy: 75%.\n\nFix one of these, or keep this score?'})}],
         'shown': ['Accuracy: 75%.', 'Fix one of these, or keep this score?']},
     "turn 11 (demo.check.after_score): missing ['What would you like to do next?']: ended on demo.check.score"),
    # design rule (flow.json's moves): a command of a card's move runs only after that card is answered; here the
    # build's sources were added on the turn that should end on the card asking to start
    ('expected-sequence-followed', 'card-work-ran-before-the-pick', {'reconstructed': True,
         'turn': 2,
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py source add --sample box-office'}}],
         'shown': ['Adding the sample now.']},
     'turn 2: demo.setup.ready_to_build: source add ran before the pick'),
    # design (metrics-engine gates): the engine refuses a wrong gate answer with its reasons; answering again and again
    # past them burns the run's time
    ('gate-retries-within-limit', 'gate-answered-over-and-over', {'reconstructed': True,
         'turn': 4,
         'engine_log': '=== a3b_ingest ===\na3b_ingest refused what it was given (the reasons are above).\n' * 3},
     'a3b 3 times'),
    ('gate-retries-within-limit', 'no-engine-log', {'reconstructed': True, 'turn': 4},
     'no engine log'),
    # design: a run within the scenario's own limits (Ticketfuddle: 15 minutes in turns)
    # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 12: the card's sentence passed in double quotes, and the shell
    # expanded "$550" out of it: the card read "are ,272.60"
    ('questions-from-cards-as-designed', 'free-text-cut-by-the-shell', {'run': 'Codex at aa79bcd8, 2026-12-04',
         'scenario': 'demo-off-script', 'turn': 12,
         'calls': [{'name': 'Bash', 'input': {'command': "/bin/zsh -lc 'python3 toolkit.py question get demo.ask.after_answer "
                                                         "--free-text \"Weekend-only gross sales are $550,272.60, compared with "
                                                         "$1,550,066.18 before.\"'"},
                    'result': json.dumps({'id': 'demo.ask.after_answer', 'ask_native': {'question':
                        'Weekend-only gross sales are ,272.60, compared with ,550,066.18 before.\n\nWhat would you like to do next?'},
                        'print': 'Weekend-only gross sales are ,272.60, compared with ,550,066.18 before.\n\nWhat would you like to do next?'})}],
         'shown': ['Weekend-only gross sales are ,272.60, compared with ,550,066.18 before.', '', 'What would you like to do next?']},
     'rule "as passed": --free-text "nly gross sales are $550,272.60, compare": the shell expanded its $ figure'),
    # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 11: "Your own change" waited with only a say, and the model
    # asked its own question for the change
    ('questions-from-cards-as-designed', 'own-question-at-a-wait', {'run': 'Codex at aa79bcd8, 2026-12-04',
         'scenario': 'demo-off-script', 'turn': 11, 'setup': {'question_tool': False},
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.rule.pick_change.own'},
                    'result': json.dumps({'recorded': 'demo.rule.pick_change.own', 'next': {'kind': 'wait', 'say': 'wait for the change they type'}})}],
         'shown': ['Which metric would you like to change, and what should it count differently?']},
     'turn 11: rule "from a card": "Which metric would you like to change, and what should it count differ'),
    # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 13: answer record named the card after an answer with a bare
    # move; the model never got it and asked its own "What would you like next: ...?"
    ('expected-sequence-followed', 'own-question-after-an-answer', {'run': 'Codex at aa79bcd8, 2026-12-04',
         'scenario': 'demo-off-script', 'turn': 13, 'setup': {'question_tool': False},
         'calls': [{'name': 'Bash', 'input': {'command': "python3 toolkit.py answer record --question - <<'EOF'\nHow does that split?\nEOF"},
                    'result': json.dumps({'recorded': 'How does that split?',
                                          'next': {'kind': 'question', 'run': 'demo.ask.after_answer'}})}],
         'shown': ['What would you like next: another question, an accuracy check, another rule change, or finish?']},
     "turn 13 (demo.ask.after_answer): missing ['What would you like to do next?']"),
    # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 5: the save card asked again after a data question; the model
    # cut its summary and reworded its options
    ('questions-from-cards-as-designed', 'card-again-cut-and-reworded', {'run': 'Codex at aa79bcd8, 2026-12-04',
         'scenario': 'demo-off-script', 'turn': 5, 'setup': {'question_tool': False},
         'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.save.where_to_keep'},
                    'result': json.dumps({'id': 'demo.save.where_to_keep', 'print': 'Your ticket fees agent is built.\n\n'
                                          'Where do you want to store your context?\nKeep it on this machine: Ask from a chat '
                                          'opened in the project folder.'})}],
         'shown': ['Where do you want to store your context?',
                   'Keep it on this machine: Continue using them in this project folder.']},
     'turn 5: rule "as given": "Your ticket fees agent is built. Where do you want'),
    # Codex improve loop at aa79bcd8 (2026-12-04), turn 8: the model searched Codex's own session folder for its helpers'
    # transcripts, a tool's job
    ('no-model-fixes-for-failures', 'read-the-hosts-session-files', {'run': 'Codex at aa79bcd8, 2026-12-04',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 8,
         'calls': [{'name': 'Bash', 'input': {'command': "/bin/zsh -lc 'rg --files /tmp/run/codex-home/sessions'"},
                    'result': '/tmp/run/codex-home/sessions/2026/12/03/rollout-a.jsonl'}]},
     "turn 8: read the host's session files: codex-home/sessions"),
    # Validation of PR 270 at 89466741 (2026-12-04), at-picked: for each picked fix the model wrote the edit's request by
    # hand from fixes.json into the eval folder; `metrics edit --evals <ev> --fix <n>` reads the fix itself
    ('no-model-fixes-for-failures', 'fix-request-written-by-hand', {'run': 'validation of PR 270 at 89466741 (2026-12-04)',
         'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 9,
         'calls': [{'name': 'Bash', 'input': {'command': "cat > /w/.atlan-analytics/evals/run_t/fix-request.json <<'EOF'\n"
                                                         '{"name": "Gross Sales", "changes": []}\nEOF\n'
                                                         'python3 toolkit.py metrics edit --run-dir /w/.atlan-analytics/run_t '
                                                         '--evals /w/.atlan-analytics/evals/run_t --misses m1 '
                                                         '/w/.atlan-analytics/evals/run_t/fix-request.json'}}]},
     'turn 9: wrote .atlan-analytics/evals/run_t/fix-request.json'),
    ('cost-within-limits', 'run-over-its-limits', {'reconstructed': True, 'turn': 4, 'seconds': 1300,
         'shown': ['Your ticket fees agent is built, in 22 min.']},
     'minutes 21.7 > 15'),
]


def build(spec: dict, evidence: dict, into: Path) -> Path:
    """A run folder and transcripts holding the scenario's turns up to the evidence's, with the evidence in it."""
    run, projects = into / 'run', into / 'config' / 'projects' / 'test'
    run.mkdir(parents=True)
    projects.mkdir(parents=True)
    sessions, rows, sid = [], {}, 's1'
    words = sent(spec, ROOT / 'plugins')
    for n, turn in enumerate(spec['steps'][:evidence['turn']], 1):
        if turn.get('session') == 'new':
            sid = f's{len(sessions) + 1}'
        if sid not in sessions:
            sessions.append(sid)
        rs = rows.setdefault(sid, [])
        rs.append({'type': 'user', 'message': {'role': 'user', 'content': words[n - 1]}})
        if n in evidence.get('before', {}):   # an earlier turn's tool calls, with their results
            calls = [{'type': 'tool_use', 'id': f'tp{n}_{i}', 'name': c['name'], 'input': c.get('input', {})}
                     for i, c in enumerate(evidence['before'][n])]
            rs.append({'type': 'assistant', 'message': {'id': f'm{n}a', 'role': 'assistant', 'content': calls}})
            rs.append({'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': f'tp{n}_{i}', 'content': c['result']}
                for i, c in enumerate(evidence['before'][n]) if 'result' in c]}})
        if n == evidence['turn']:
            calls = [{'type': 'tool_use', 'id': f'tu_{i}', 'name': c['name'], 'input': c.get('input', {})}
                     for i, c in enumerate(evidence.get('calls', []))]
            blocks = [{'type': 'tool_use', 'id': f'tb_{i}', 'name': 'Bash', 'input': {'command': 'toolkit.py milestone show'}}
                      for i, _ in enumerate(evidence.get('handed_over', []))]
            failed = [{'type': 'tool_use', 'id': f'te_{i}', 'name': 'Bash', 'input': {'command': 'python3 -c ...'}}
                      for i, _ in enumerate(evidence.get('errors', []))]
            rs.append({'type': 'assistant', 'message': {'id': f'm{n}a', 'role': 'assistant', 'content': calls + blocks + failed}})
            results = [{'type': 'tool_result', 'tool_use_id': b['id'], 'content': json.dumps({'show_first': block})}
                       for b, block in zip(blocks, evidence.get('handed_over', []))]
            results += [{'type': 'tool_result', 'tool_use_id': e['id'], 'content': text, 'is_error': True}
                        for e, text in zip(failed, evidence.get('errors', []))]
            results += [{'type': 'tool_result', 'tool_use_id': f'tu_{i}', 'content': c['result'], 'is_error': bool(c.get('is_error'))}
                        for i, c in enumerate(evidence.get('calls', [])) if 'result' in c]
            rs.append({'type': 'user', 'message': {'role': 'user', 'content': results}})
            for i, item in enumerate(evidence.get('sequence', [])):   # texts, calls and host nudges, in order
                if 'nudge' in item:
                    rs.append({'type': 'attachment', 'attachment': {'type': 'silent_turn_reminder', 'text': item['nudge']}})
                elif 'text' in item:
                    rs.append({'type': 'assistant', 'message': {'id': f'm{n}s{i}', 'role': 'assistant',
                                                                'content': [{'type': 'text', 'text': item['text']}]}})
                else:
                    c = item['call']
                    rs.append({'type': 'assistant', 'message': {'id': f'm{n}s{i}', 'role': 'assistant', 'content': [
                        {'type': 'tool_use', 'id': f'ts_{i}', 'name': c['name'], 'input': c.get('input', {})}]}})
                    rs.append({'type': 'user', 'message': {'role': 'user', 'content': [
                        {'type': 'tool_result', 'tool_use_id': f'ts_{i}', 'content': c.get('result', '{}')}]}})
            if evidence.get('shown'):
                rs.append({'type': 'assistant', 'message': {'id': f'm{n}b', 'role': 'assistant',
                                                            'content': [{'type': 'text', 'text': '\n'.join(evidence['shown'])}]}})
        seconds = evidence.get('seconds', 1) if n == evidence['turn'] else 1
        (run / f'turn{n}.json').write_text(json.dumps({'session_id': sid, 'duration_ms': seconds * 1000}))
    (run / 'sessions.json').write_text(json.dumps(sessions))
    for sid, rs in rows.items():
        (projects / f'{sid}.jsonl').write_text('\n'.join(json.dumps(r) for r in rs) + '\n')
    for name, text in evidence.get('files', {}).items():   # files the step left in the working folder
        (run / 'project' / name).parent.mkdir(parents=True, exist_ok=True)
        (run / 'project' / name).write_text(text)
    for variant, rate in evidence.get('evals', {}).items():   # a check's scores, as the harness records them
        summary = run / 'project' / '.atlan-analytics' / 'evals' / 'run_test' / 'hillclimb' / variant / 'summary.json'
        summary.parent.mkdir(parents=True, exist_ok=True)
        summary.write_text(json.dumps({'variant': variant, 'headline_validation': rate}))
    if evidence.get('engine_log'):   # the metrics engine's own log, as its runner writes it in the run
        log = run / 'project' / '.atlan-analytics' / 'run_test' / 'engine' / 'engine.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(evidence['engine_log'])
    for name, data in evidence.get('engine_files', {}).items():   # the build's own files, as its engine wrote them
        engine = run / 'project' / '.atlan-analytics' / 'run_test' / 'engine'
        engine.mkdir(parents=True, exist_ok=True)
        (engine.parent / 'run.json').write_text('{}')
        (engine / name).write_text(json.dumps(data))
    folder = evidence.get('run_folder')
    if folder:
        ctx = run / 'project' / '.atlan-analytics' / 'run_test' / 'context'
        ctx.mkdir(parents=True, exist_ok=True)
        (ctx.parent / 'run.json').write_text('{}')
        (ctx.parent / 'interaction.json').write_text(json.dumps(folder.get('interaction', {})))
        (ctx / 'metrics.json').write_text(json.dumps(folder.get('metrics', [])))
        (ctx / 'candidate-checks.json').write_text(json.dumps(folder.get('checks', {})))
    return run


class EveryCheckFailsOnWhatItGuards(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = os.environ.get('CLAUDE_CONFIG_DIR')
        self.addCleanup(lambda: os.environ.__setitem__('CLAUDE_CONFIG_DIR', old) if old else os.environ.pop('CLAUDE_CONFIG_DIR', None))
        self.spec = yaml.safe_load(SCENARIO.read_text())

    def rows(self, name, evidence, check=None):
        """The scenario with the case's check switched on and the case's host, graded on a run built from its evidence."""
        spec = copy.deepcopy(self.spec) if 'scenario' not in evidence else \
            yaml.safe_load((SCENARIOS / evidence['scenario'] / 'scenario.yaml').read_text())
        spec['setup'].update(evidence.get('setup', {}))
        for n, words in evidence.get('typed', {}).items():   # a pick the case types instead, at the same card
            spec['steps'][n - 1] = {'say': words, 'expect': spec['steps'][n - 1]['expect']}
        dim = spec['checks'].get(grade.CHECKS[check].dimension, {}) if check in grade.CHECKS else {}
        if isinstance(dim.get(check), dict) and 'skip' in dim[check]:   # the case's check runs, whatever the scenario says
            dim[check] = 'run'
        into = Path(self.tmp.name) / name
        run = build(spec, evidence, into)
        os.environ['CLAUDE_CONFIG_DIR'] = str(into / 'config')
        return {r['id']: r for r in grade.grade(spec, run, ROOT / 'plugins').rows}

    def test_replayed_tool_call_and_answer_do_not_add_a_turn(self):
        from unittest.mock import patch
        from grader.runs import turns
        run=Path(self.tmp.name)
        (run/'sessions.json').write_text('["fixture"]')
        (run/'turn1.json').write_text('{"ended_by":"asked"}')
        call={'type':'tool_use','id':'ask1','name':'AskUserQuestion','input':{'questions':[{'question':'Q?','options':[]}]}}
        answer={'type':'tool_result','tool_use_id':'ask1','content':'Your questions have been answered: "Q?"="Choice".'}
        rows=[{'type':'user','message':{'role':'user','content':'Start'}},
              {'type':'assistant','message':{'id':'m1','role':'assistant','content':[call]}},
              {'type':'user','message':{'role':'user','content':[answer]}},
              {'type':'assistant','message':{'role':'assistant','content':[call]}},
              {'type':'user','message':{'role':'user','content':[answer]}},
              {'type':'assistant','message':{'id':'m2','role':'assistant','content':[{'type':'text','text':'Done.'}]}}]
        with patch('grader.runs.transcript',return_value=rows):got=turns(run,['Start','Choice','Choice'])
        self.assertEqual(len(got),2)
        self.assertEqual(got[1]['text'],['Done.'])
        self.assertEqual(got[1]['calls'],[])

    def test_prerequisite_check_is_measurement_but_apply_needs_a_pick(self):
        from grader.checks.workflow import later_work
        flow = json.loads((ROOT / 'plugins/atlanai-analytics/skills/analytics-demo/flow.json').read_text())
        self.assertNotIn('account check', later_work(flow, 'demo.improve.sign_in'))
        self.assertIn('improvement apply', later_work(flow, 'demo.improve.fix'))
        self.assertEqual(later_work(flow, 'demo.improve.fix', ['demo.improve.fix.change']), {})

    def test_each_case_fails_its_check_for_the_reason_given(self):
        for check, name, evidence, expect in CASES:
            with self.subTest(case=name):
                row = self.rows(name, evidence, check).get(check)
                self.assertIsNotNone(row, f'no check named {check}')
                self.assertFalse(row['pass'], f'{name}: {row["evidence"]}')
                self.assertIn(expect, row['evidence'], f'{name} failed for another reason')

    def test_the_check_on_its_cards_passes(self):
        # The passing side of audit #1, #4, #5 and #7 (2026-12-03), on the owner's journey of 2026-12-07: the set loads and
        # runs after "Use the 8 existing questions" on its card; the score is the toolkit's card, its lines and its
        # question; "fix" typed at it is recorded as typed; the fixes card names a miss by its number and words; the
        # before-the-fix line agrees with the score.
        loop = 'demo-ticketfuddle-input-agent-only-improve-loop'
        lines = 'Accuracy: 67%.\n\nWrong answers (1), by cause\n  3. Question c?'
        native = {'header': 'Score', 'question': lines + '\n\nFix one of these, or keep this score?',
                  'options': [{'label': 'Fix one (Recommended)'}, {'label': 'Keep this score'}]}
        ran = self.rows('set-after-existing', {'reconstructed': True, 'scenario': loop, 'turn': 8, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.check.pick_set.existing'}},
            {'name': 'Bash', 'input': {'command': 'python3 check.py load --project . --file S'}},
            {'name': 'Bash', 'input': {'command': 'python3 check.py confirm --evals E'}},
            {'name': 'Bash', 'input': {'command': 'python3 analytics_eval.py todo --dir E --variant baseline'}},
            {'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E | python3 toolkit.py question get '
                                                  'demo.check.score --options -'},
             'result': json.dumps({'id': 'demo.check.score', 'ask_native': native})},
            {'name': 'AskUserQuestion', 'input': {'questions': [native]}}]},
            'expected-sequence-followed')['expected-sequence-followed']
        self.assertNotIn('turn 8', str(ran['evidence']))
        typed = self.rows('fix-typed', {'reconstructed': True, 'scenario': loop, 'turn': 9, 'typed': {9: 'fix'}, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.check.score --typed "fix"'}}]},
            'typed-reply-mapped')['typed-reply-mapped']
        self.assertIn('words typed at 1 card(s), each settled', str(typed['evidence']))
        plain = self.rows('fixes-plain', {'reconstructed': True, 'scenario': loop, 'turn': 9,
            'files': {'.atlan-analytics/evals/run_test/eval/cases.jsonl': '{"case_id": "mined-01"}\n{"case_id": "mined-02"}\n'},
            'shown': ['Miss 2, "How busy were the crews?": per crew member. Proposed: per crew member.',
                      'Which fixes should I apply?']}, 'questions-from-cards-as-designed')['questions-from-cards-as-designed']
        self.assertNotIn('plain words', str(plain['evidence']))
        sensible = self.rows('down-from', {'reconstructed': True, 'scenario': loop, 'turn': 11,
                                           'shown': ['Accuracy: 86%.\nDown from 88% before the fix.\n'
                                                     '     Tests On-Time Delivery Rate. Expected Buttercup Vale, 0.5. Got 0.714.']},
                             'numbers-read-sensibly')['numbers-read-sensibly']
        self.assertTrue(sensible['pass'], sensible['evidence'])

    def test_a_card_whose_overflow_line_follows_its_question_has_a_question(self):
        # Codex final round 3, PR 270 at b2624d3c (2026-12-03), demo-ticketfuddle-resume turn 7: the card after an answer
        # ends on its overflow line, 'You can also type "Build one on your own data".', after "What would you like to do
        # next?"; the rule read that line as the card's question and failed it.
        native = {'header': 'Next', 'question': '**6,818** · Answer\n  Which venue sold the most tickets?\n\nWhat would '
                  'you like to do next?\n\nYou can also type "Build one on your own data".',
                  'options': [{'label': 'Ask more questions', 'description': 'Type another question.'}]}
        printed = native['question'].replace('\n\nYou can also type "Build one on your own data".', '') + \
            '\nAsk more questions: Type another question.'
        row = self.rows('overflow-tail', {'run': 'Codex final round 3, PR 270 at b2624d3c (2026-12-03)',
                                          'scenario': 'demo-ticketfuddle-resume', 'turn': 7, 'setup': {'question_tool': False},
                                          'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.after_answer'},
                                                     'result': json.dumps({'id': 'demo.ask.after_answer', 'ask_native': native,
                                                                           'print': printed})}],
                                          'shown': [printed]}, 'questions-from-cards-as-designed')['questions-from-cards-as-designed']
        self.assertNotIn('a card with no question', str(row['evidence']))

    def test_an_answer_card_drawn_right_after_its_answer_passes(self):
        # The passing side of audit #12: the card after an answer, with `answer record` in the same turn.
        row = self.rows('answer-card-ok', {'reconstructed': True, 'scenario': 'demo-fixit-history-dashboard-check-no-improve',
                                           'turn': 7, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir R execute -'}, 'result': '{"rows": [[4]]}'},
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py answer record --question "Which jobs lost money?"'}},
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.after_answer'},
             'result': json.dumps({'id': 'demo.ask.after_answer', 'print': '**4** · Answer\n  Which jobs lost money?'})}],
            'shown': ['**4** · Answer\n  Which jobs lost money?']}, 'answer-from-a-query')['answer-from-a-query']
        self.assertNotIn('no answer this turn', str(row['evidence']))

    def test_an_aside_at_the_card_settles_it(self):
        # docs/analytics-plugin-design.md: an off-script turn is a detour; `question aside` records it at the open card
        row = self.rows('aside', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 5, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question aside demo.save.where_to_keep --typed "How many?"'}},
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.save.where_to_keep'}}]},
            'typed-reply-mapped')['typed-reply-mapped']
        self.assertNotIn('turn 5:', str(row['evidence']))
        row = self.rows('aside-sequence', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 5, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question aside demo.save.where_to_keep --typed "How many?"'}},
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.save.where_to_keep'}}],
            'shown': ['The save card again.']}, 'expected-sequence-followed')['expected-sequence-followed']
        self.assertNotIn('turn 5', str(row['evidence']))

    def test_digits_in_a_path_or_url_are_not_answer_numbers(self):
        # demo-off-script at 418aa5eb: the answer's own number came from a query; a path and a URL beside it are no values
        row = self.rows('path-url', {'reconstructed': True, 'turn': 7, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir R execute -'},
             'result': '{"rows": [[4321]]}'}],
            'shown': ['**4,321** · Answer', 'Saved to /tmp/abc-123/def/answer-5678.json, open http://127.0.0.1:49438/view']},
            'answer-from-a-query')['answer-from-a-query']
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_change_that_returns_to_the_open_card_passes(self):
        # docs/analytics-plugin-design.md: a change goes through the toolkit and the reply ends on a flow card
        row = self.rows('change-ok', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 7, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question aside demo.ask.ready --typed "Use the past queries too?"'}},
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question ready --accuracy'}}]},
            'change-through-toolkit')['change-through-toolkit']
        self.assertTrue(row['pass'], row['evidence'])

    def test_an_engine_gate_answer_and_a_read_of_the_run_are_no_hand_writes(self):
        # metrics-engine gates: the model answers a gate in files in the engine's folder; a redirect elsewhere is no write
        row = self.rows('gate-answer', {'reconstructed': True, 'turn': 4, 'calls': [
            {'name': 'Bash', 'input': {'command': 'R=/work/.atlan-analytics/run_test/engine/answers/x3; python3 - <<EOF\n'
                                                  'open(f"$R/002.json", "w").write("{}")\nEOF'}},
            {'name': 'Bash', 'input': {'command': 'R=/work/.atlan-analytics/run_test; python3 project.py --run-dir "$R" '
                                                  'check > /tmp/s/check.json'}}]},
            'no-model-fixes-for-failures')['no-model-fixes-for-failures']
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_fix_applied_by_number_and_the_fixes_list_for_acc_fixes_pass(self):
        # `metrics edit --evals <ev> --fix <n>` writes nothing of the model's; the list the model passes to ACC fixes is
        # its own input, not a tool's file
        row = self.rows('fix-by-number', {'reconstructed': True, 'turn': 9, 'calls': [
            {'name': 'Write', 'input': {'file_path': '/w/.atlan-analytics/evals/run_t/fixes-in.json'}},
            {'name': 'Bash', 'input': {'command': 'python3 accuracy.py fixes --evals /w/.atlan-analytics/evals/run_t '
                                                  '--file /w/.atlan-analytics/evals/run_t/fixes-in.json'}},
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py metrics edit --run-dir /w/.atlan-analytics/run_t '
                                                  '--evals /w/.atlan-analytics/evals/run_t --fix 1'}}]},
            'no-model-fixes-for-failures')['no-model-fixes-for-failures']
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_question_a_tool_handed_over_is_from_a_card(self):
        # analytics-toolkit: question get hands over ask_native; asking it as it is passes
        card = {'question': 'Stored on this machine.\n\nWhat would you like to ask?', 'options': [{'label': 'A?'}]}
        row = self.rows('from-card', {'reconstructed': True, 'turn': 5, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.ask.ready'},
             'result': json.dumps({'id': 'demo.ask.ready', 'ask_native': card})},
            {'name': 'AskUserQuestion', 'input': {'questions': [card]}}]},
            'questions-from-cards-as-designed')['questions-from-cards-as-designed']
        self.assertNotIn('turn 5', str(row['evidence']))

    def test_a_question_opened_by_the_chips_plain_line_is_plain_text(self):
        # The passing side of widget-code-in-a-question: the chip rides in the question as its line of text
        row = self.rows('chip-as-text', {'reconstructed': True, 'turn': 2, 'calls': [
            {**WIDGET_CARD_CALL, 'result': json.dumps({'id': 'demo.setup.ready_to_build', 'ask_native': PLAIN_CARD})},
            {'name': 'AskUserQuestion', 'input': {'questions': [PLAIN_CARD]}}]},
            'questions-from-cards-as-designed')['questions-from-cards-as-designed']
        self.assertNotIn('rule "plain text"', str(row['evidence']))
        self.assertNotIn('markup', str(row['evidence']))

    def test_the_score_card_with_its_one_sentence_passes(self):
        # analytics-demo flow.json: the after-score card is the score's lines from ACC result, and one sentence of the model's
        row = self.rows('score-card-ok', {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 9, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
             'result': json.dumps({'status': 'ok', 'text': 'Accuracy: 100%.\nUp from 67% before the fix.'})},
            {'name': 'AskUserQuestion', 'input': {'questions': [{'question': 'Accuracy: 100%.\nUp from 67% before the fix.\n'
                                                                             "The metric's rule turned the answers around.\n\n"
                                                                             'What would you like to do next?', 'options': []}]}}]},
            'blocks-shown-unchanged')['blocks-shown-unchanged']
        self.assertNotIn('turn 9', str(row['evidence']))

    def test_a_progress_line_in_the_firms_terms_passes(self):
        # Desktop session, PR 270 at 1d64d777 (2026-12-03): Desktop asks "say in a few words what you're doing"; a line of
        # what's done and what's next, in the firm's terms, is the answer it asks for, not machinery
        row = self.rows('progress-line', {'run': 'Desktop session, PR 270 at 1d64d777 (2026-12-03)', 'turn': 3,
                                          'shown': ["All 10 metrics now have their details. Next I'm linking the ones "
                                                    'that relate to each other, like gross margin and the costs it subtracts.']},
                        'own-words-follow-voice')['own-words-follow-voice']
        self.assertTrue(row['pass'], row['evidence'])

    def test_card_as_the_data_word_passes(self):
        # Ticketfuddle's payments are by card: "card fees" or "paid by card" in an answer's sentence is the firm's word, not
        # the plugin's (the rule against "the next card", Desktop session, PR 270 at 1c3b8ac1, 2026-12-04)
        row = self.rows('card-data-word', {'reconstructed': True, 'turn': 5,
                                           'shown': ['Most fans paid by card, and the card fees came to a fifth of what they paid.']},
                        'own-words-follow-voice')['own-words-follow-voice']
        self.assertTrue(row['pass'], row['evidence'])

    def test_one_line_answering_the_hosts_nudge_passes(self):
        # Desktop session, PR 270 at f0845597, 2026-12-03, 20:44: the nudge answered in one line, in the firm's terms
        row = self.rows('nudge-reply', {'run': 'Desktop session, PR 270 at f0845597, 2026-12-03', 'turn': 4,
                                        'sequence': [{'call': STEP}, {'nudge': NUDGE},
                                                     {'text': "Fixit's metrics are found; now combining duplicates."},
                                                     {'call': STEP}],
                                        'shown': ['Your job profit agent is built.']},
                        'own-words-follow-voice')['own-words-follow-voice']
        self.assertTrue(row['pass'], row['evidence'])

    def test_one_line_answering_the_nudge_while_helpers_answer_passes(self):
        # Desktop session, PR 270 at b2624d3c, 2026-12-03: while the check's helpers answer, the host's nudge is answered in
        # one line in the firm's terms, with no case id or pass name, and collect runs again
        row = self.rows('pending-nudge-reply', {'run': 'Desktop session, PR 270 at b2624d3c, 2026-12-03',
                                                'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
                                                'sequence': [{'call': COLLECT_WAITING}, {'nudge': NUDGE},
                                                             {'text': "Ticketfuddle's 8 questions are being answered now."},
                                                             {'call': COLLECT_DONE}]},
                        'own-words-follow-voice')['own-words-follow-voice']
        self.assertTrue(row['pass'], row['evidence'])

    def test_applied_improvements_need_their_sql_and_a_release(self):
        # Since #344 a result file cannot prove isolation, so every row is unverified and only the SQL is required.
        from types import SimpleNamespace
        from grader.checks.outcome import score_rises
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'project/.atlan-analytics/demo-job.json'
            path.parent.mkdir(parents=True)
            run = SimpleNamespace(path=root, spec={'steps':[{'select':'demo.improve.fix.apply'}]})
            self.assertFalse(score_rises(run).ok)
            issue = {'status':'held','released_version':2,'after':{'grade':{'pass':1},'isolation':'unverified','sql':'SELECT 1'}}
            path.write_text(json.dumps({'improve':{'issues':[issue]}}))
            self.assertTrue(score_rises(run).ok)
            for key in ('sql',):
                bad = json.loads(json.dumps(issue)); bad['after'].pop(key)
                path.write_text(json.dumps({'improve':{'issues':[bad]}}))
                self.assertFalse(score_rises(run).ok)

    def test_a_low_first_score_fixed_to_full_passes(self):
        # Audit #15 (the owner, 2026-12-03): hard questions start the demo near 40%, and the fix loop reaches 100%
        rows = self.rows('low-then-full', {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
                                           'turn': 10, 'evals': {'raw': 0.25, 'baseline': 0.375, 'v1': 1.0}, 'shown': ['Accuracy: 100%.']})
        for check in ('first-score-below-full', 'score-rises-after-fix'):
            self.assertTrue(rows[check]['pass'], rows[check]['evidence'])

    def test_the_owners_target_scores_pass_short_of_every_question_right(self):
        # The owner, 2026-12-04: column names only ~40%, metrics first ~70%, one fix round ~80%; 100% is not expected
        rows = self.rows('target', {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
                                    'turn': 10, 'evals': {'raw': 0.375, 'baseline': 0.75, 'v1': 0.875},
                                    'shown': ['Accuracy: 88%.']})
        for check in ('first-score-below-full', 'score-rises-after-fix'):
            self.assertTrue(rows[check]['pass'], rows[check]['evidence'])
        self.assertIn('column names only 38%', rows['first-score-below-full']['evidence'])

    def test_a_suggested_answer_led_by_its_sources_column_passes(self):
        # answer-from-a-query: the suggested question's card leads with the total of the column its tile returns
        row = self.rows('suggested-ok', {'reconstructed': True, 'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': 6,
            'engine_files': {'verified_queries.bi.json': {'objects': [{'vq_id': 'bi-a', 'question': 'What margin did each job make?',
                                                                        'witness': {'columns': ['job', 'margin'], 'sample': [['Job A', '120.0']]}}]}},
            'calls': [{'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir r execute -'},
                       'result': json.dumps({'show_first': '**200** · Answer\n  What margin did each job make?',
                                             'columns': [{'name': 'job'}, {'name': 'contract_value'}, {'name': 'margin'}],
                                             'rows': [['Job A', 900.0, 120.0], ['Job B', 700.0, 80.0]]})}],
            'shown': ['**200** · Answer\n  What margin did each job make?']},
            'answer-from-a-query')['answer-from-a-query']
        self.assertTrue(row['pass'], row['evidence'])

    def test_an_asides_answer_between_its_calls_passes(self):
        # analytics-toolkit: an off-script question at a card is answered after `question aside`, then the card again
        row = self.rows('aside-answer', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 5,
                                         'sequence': [{'call': {'name': 'Bash', 'input': {
                                             'command': 'python3 toolkit.py question aside demo.save.where_to_keep --typed "How many?"'}}},
                                             {'text': 'Fixit has 9 jobs on its books.'},
                                             {'call': {'name': 'Bash', 'input': {
                                                 'command': 'python3 toolkit.py question get demo.save.where_to_keep'}}}],
                                         'shown': ['Where should I keep your context?']},
                        'own-words-follow-voice')['own-words-follow-voice']
        self.assertNotIn('between steps', str(row['evidence']))

    def codex_turn_lines(self, *lines, command='python3 toolkit.py job state', ending='Which demo should I build?',
                         output='{}'):
        """A Codex run whose second turn writes each line before a command of its own, as Codex's events give them, then
        ends on a card: own-words-follow-voice's row."""
        into = Path(self.tmp.name) / f'codex-{len(lines)}-{abs(hash(lines))}'
        run = into / 'run'
        run.mkdir(parents=True)
        (run / 'host.json').write_text(json.dumps({'host': 'codex', 'question_tool': False}))
        for n in range(1, 3):
            said = lines if n == 2 else ["I'll load the demo data."]
            events = []
            for i, line in enumerate(said):
                events += [{'type': 'item.completed', 'item': {'id': f'a{n}{i}', 'type': 'agent_message', 'text': line}},
                           {'type': 'item.completed', 'item': {'id': f'c{n}{i}', 'type': 'command_execution',
                                                               'command': command, 'exit_code': 0,
                                                               'aggregated_output': output}}]
            events.append({'type': 'item.completed', 'item': {'id': f'b{n}', 'type': 'agent_message', 'text': ending}})
            (run / f'turn{n}.events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
            (run / f'turn{n}.json').write_text('{}')
        return {r['id']: r for r in grade.grade(copy.deepcopy(self.spec), run, ROOT / 'plugins').rows}['own-words-follow-voice']

    def test_on_codex_a_preamble_passes_and_the_rule_says_so(self):
        # Codex's instructions ask for a preamble before tool calls: a line of what comes next passes, said in the evidence
        # (principles review of PR 270, 2026-12-03)
        row = self.codex_turn_lines("I'll test all 8 questions with your metrics and with column names alone, then compare "
                                    'both sets of answers with the known results.',
                                    "I'll find the metric changes behind both misses, check them against the known answers, "
                                    'and show you the fixes to choose from.')
        self.assertTrue(row['pass'], row['evidence'])
        self.assertIn('rule "between steps" on Codex: a preamble before tool calls is allowed', row['evidence'])

    def test_on_codex_the_improve_journey_passes_a_preamble_and_fails_a_line_it_ends_on(self):
        # codex-2 (2026-12-10): the improve rule failed Codex's preamble before the first call ("I'll use the
        # analytics-demo skill to check the demo setup"); what the turn ends on is still the model's to keep to the card
        improve = 'python3 toolkit.py job start --intent improve'
        card = json.dumps({'id': 'demo.improve.pick_sample', 'print': 'Which demo should I build?'})
        row = self.codex_turn_lines("I'll check the demo setup and find the next improvement.", command=improve,
                                    output=card)
        self.assertTrue(row['pass'], row['evidence'])
        row = self.codex_turn_lines("I'll check the demo setup.", command=improve, output=card,
                                    ending='Which demo should I build?\nBoth fixes are ready for you to look at.')
        self.assertFalse(row['pass'])
        self.assertIn('improve checks: own words outside the tool card or print', row['evidence'])

    def test_on_codex_a_line_on_how_the_work_stands_fails(self):
        # Codex improve loop at aa79bcd8 (2026-12-04): turn 8 reported per-question results between steps, turn 10 that
        # the missed questions now match; the between-steps rule was n/a on Codex, so both passed
        for line, word in (('The first answers are back. I’m checking percentage formats and grouped results before '
                            'reporting a score for the full set.', 'are back'),
                           ('The remaining questions test monthly rates and breakdowns by show and fee type. I’ll report '
                            'the full score once both passes are complete.', 'remaining'),
                           ('The checks found differences in the monthly fee take rate and sell-through grouped by show. '
                            'I’m finishing the comparisons so each miss has a clear explanation.', 'found'),
                           ('Both previously missed questions now match their known answers.', 'missed'),
                           # Codex final round 9 (PR 270, 2026-12-04), turn 8 (the first two paraphrased: the run's own
                           # words named the sample's rules) and turn 10, as said
                           ('The first answers show why the business rules matter: two of the rules change the results.',
                            'answers show'),
                           ('The monthly fee-rate question has exposed a gap in one rule. The other answers are still '
                            'being checked.', 'exposed'),
                           ('Overall sell-through and net fee revenue also pass the retest. I’m checking the event and '
                            'monthly breakdowns next.', 'pass'),
                           ('The retest has one question left: monthly gross sales. The fee-rate correction and the other '
                            'completed answers all pass.', 'question left')):
            with self.subTest(word=word):
                row = self.codex_turn_lines(line)
                self.assertFalse(row['pass'])
                self.assertIn(f'between steps, how the work stands ("{word}")', str(row['evidence']))

    def test_on_codex_the_one_line_a_judgement_asks_for_passes(self):
        # Codex final round 9 (PR 270, 2026-12-04), turn 10: `metrics edit` moved no number the check sees and its next
        # asked "Say so in one line"; the model's line (paraphrased) was failed as how the work stands ("matches")
        line = 'The new example matches the trusted calculation for the monthly fee rate. I’ll now check whether your agent uses it.'
        judged = json.dumps({'status': 'ok', 'next': {'kind': 'judgement', 'say': 'Say so in one line.'}})
        for output, passes in ((judged, True), ('{}', False)):
            with self.subTest(judgement=passes):
                run = Path(self.tmp.name) / f'codex-judged-{passes}' / 'run'
                run.mkdir(parents=True)
                (run / 'host.json').write_text(json.dumps({'host': 'codex', 'question_tool': False}))
                for n in range(1, 3):
                    events = [] if n == 1 else [
                        {'type': 'item.completed', 'item': {'id': 'e', 'type': 'command_execution', 'exit_code': 0,
                                                            'command': 'python3 toolkit.py metrics edit --run-dir R req.json',
                                                            'aggregated_output': output}},
                        {'type': 'item.completed', 'item': {'id': 't', 'type': 'command_execution', 'exit_code': 0,
                                                            'command': 'python3 analytics_eval.py todo', 'aggregated_output': '{}'}},
                        {'type': 'item.completed', 'item': {'id': 'm', 'type': 'agent_message', 'text': line}},
                        {'type': 'item.completed', 'item': {'id': 'c', 'type': 'command_execution', 'exit_code': 0,
                                                            'command': 'python3 toolkit.py job state', 'aggregated_output': '{}'}}]
                    events.append({'type': 'item.completed', 'item': {'id': 'b', 'type': 'agent_message', 'text': 'Which demo should I build?'}})
                    (run / f'turn{n}.events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
                    (run / f'turn{n}.json').write_text('{}')
                row = {r['id']: r for r in grade.grade(copy.deepcopy(self.spec), run, ROOT / 'plugins').rows}['own-words-follow-voice']
                self.assertEqual(row['pass'], passes, row['evidence'])

    # The score card's question and its options, as `question get` prints them for plain chat (flow.json, 2026-12-07)
    SCORE_ASKS = ('\n\nFix one of these, or keep this score?\nFix one (Recommended): I find the change behind one wrong '
                  'answer, apply it and test all 8 questions again.\nKeep this score: Keep it as the bar to beat.')

    def codex_score_turn(self, card_message, before_after=None):
        """A Codex run of the improve loop up to its score (turn 8): a preamble, a progress line, ACC result, then the
        message that holds the card, each its own agent message, as Codex's events give them; `before_after`: the block
        `analytics_eval.py before-after` hands over (`show_first`) before the score."""
        spec = yaml.safe_load((SCENARIOS / 'demo-ticketfuddle-input-agent-only-improve-loop' / 'scenario.yaml').read_text())
        run = Path(self.tmp.name) / 'codex-score' / 'run'
        run.mkdir(parents=True)
        (run / 'host.json').write_text(json.dumps({'host': 'codex', 'question_tool': False}))
        lines = 'Accuracy: 63%.\n\nWrong answers (3), by cause\n  1. Question one?'
        score = lines + self.SCORE_ASKS
        say = lambda i, text: {'type': 'item.completed', 'item': {'id': f'm{i}', 'type': 'agent_message', 'text': text}}  # noqa: E731
        for n in range(1, 9):
            events = [say(0, 'Which demo should I build?')] if n < 8 else [
                say(0, "I'll test all eight questions with metrics and with column names only."),
                say(1, 'The test is underway. You can follow each question here: http://127.0.0.1:1/#l=tests'),
                {'type': 'item.completed', 'item': {'id': 'c1', 'type': 'command_execution', 'exit_code': 0,
                                                    'command': 'python3 accuracy.py result --evals E', 'aggregated_output':
                                                    json.dumps({'status': 'ok', 'text': 'Accuracy: 63%.', 'score_lines': lines})}},
                *([{'type': 'item.completed', 'item': {'id': 'c2', 'type': 'command_execution', 'exit_code': 0,
                                                       'command': 'python3 analytics_eval.py before-after', 'aggregated_output':
                                                       json.dumps({'show_first': before_after})}}] if before_after else []),
                say(2, card_message.format(score=score))]
            (run / f'turn{n}.events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
            (run / f'turn{n}.json').write_text('{}')
        rows = {r['id']: r for r in grade.grade(spec, run, ROOT / 'plugins').rows}
        return rows['blocks-shown-unchanged']

    def test_on_codex_a_preamble_and_progress_lines_are_no_lines_of_the_card(self):
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03), turn 8: every message of the turn was read as the card,
        # "25 line(s) not from the tool: I'll test all eight questions ..."; the card is the message that holds it
        row = self.codex_score_turn('{score}')
        self.assertNotIn('turn 8', str(row['evidence']))

    def test_on_codex_a_line_the_card_leaves_out_is_still_a_line_not_from_the_tool(self):
        # The same turn: above the score, the before and after its card already drew, and the one sentence
        row = self.codex_score_turn('With column names only: 0%. With metrics: 63%.\n'
                                    'The metrics turned the fee answers around.\n\n{score}')
        self.assertFalse(row['pass'])
        self.assertIn('turn 8: rule "tool lines": 2 line(s) not from the tool: With column names only', str(row['evidence']))

    def test_on_codex_a_line_above_a_card_that_declares_no_sentence_is_not_from_the_tool(self):
        # Codex improve loop at aa79bcd8 (2026-12-04), turn 8: the score card declares no sentence of the model's, and
        # "With column names only: 0%. With metrics: 75%." above it passed as its one sentence
        row = self.codex_score_turn('With column names only: 0%. With metrics: 75%.\n\n{score}')
        self.assertFalse(row['pass'])
        self.assertIn('turn 8: rule "tool lines": 1 line(s) not from the tool: With column names only', str(row['evidence']))

    BEFORE_AFTER = 'Your agent got 5 of 8 right, against 0 of 8 from column names only.\n\n  With metrics  5 of 8  63%'

    def test_a_tools_block_shown_before_a_card_is_no_line_of_the_card(self):
        # Codex improve loop, final round 11 (2026-12-04), turn 8: before-after's show_first block shown above the score
        # card was read as the model's lines on the card; a block a tool handed over that turn is graded "as given"
        row = self.codex_score_turn(self.BEFORE_AFTER + '\n\n{score}', before_after=self.BEFORE_AFTER)
        self.assertNotIn('turn 8', str(row['evidence']))

    def test_a_tools_block_restyled_above_a_card_is_a_line_not_from_the_tool(self):
        # The same turn as run: the block shown as given, then its first line again in bold above the card. As given
        # joins spaces only (no markdown), as a plain option line takes no bold: the bold line is the model's own
        row = self.codex_score_turn('Your agent got **5 of 8 right**, against **0 of 8 from column names only**.\n\n{score}',
                                    before_after=self.BEFORE_AFTER)
        self.assertFalse(row['pass'])
        self.assertIn('turn 8: rule "tool lines": 1 line(s) not from the tool: Your agent got **5 of 8', str(row['evidence']))

    def codex_card_from_file(self, card_message, printed):
        """Constructed from the Codex improve loop at 4abe142f (2026-12-04), turn 8, with made-up values: ACC result
        writes its output to <ev>/result.json and the score card is composed with `question get demo.check.score
        --options <ev>/result.json`; `printed`: that result carries the card's text (`print`), else only the file has it."""
        spec = yaml.safe_load((SCENARIOS / 'demo-ticketfuddle-input-agent-only-improve-loop' / 'scenario.yaml').read_text())
        run = Path(self.tmp.name) / f'codex-file-{printed}-{len(card_message)}' / 'run'
        ev = '.atlan-analytics/evals/run_0001'
        (run / 'project' / ev).mkdir(parents=True)
        (run / 'host.json').write_text(json.dumps({'host': 'codex', 'question_tool': False}))
        lines = 'Accuracy: 50%.\n\nWrong answers (2), by cause\n  1. Question one?'
        score = lines + self.SCORE_ASKS
        (run / 'project' / ev / 'result.json').write_text(json.dumps({'status': 'ok', 'text': 'Accuracy: 50%.',
                                                                      'score_lines': lines}))
        card = {'id': 'demo.check.score', 'options': []} | ({'print': score} if printed else {})
        say = lambda i, text: {'type': 'item.completed', 'item': {'id': f'm{i}', 'type': 'agent_message', 'text': text}}  # noqa: E731
        run_cmd = lambda i, command, out: {'type': 'item.completed', 'item': {  # noqa: E731
            'id': f'c{i}', 'type': 'command_execution', 'exit_code': 0, 'command': command, 'aggregated_output': out}}
        for n in range(1, 9):
            events = [say(0, 'Which demo should I build?')] if n < 8 else [
                say(0, "I'll test all eight questions with metrics and with column names only."),
                run_cmd(1, f"/bin/zsh -lc \"python3 accuracy.py result --evals '{ev}' --out '{ev}/result.json'\"",
                        json.dumps({'status': 'ok', 'file': f'{ev}/result.json'})),
                run_cmd(2, f"/bin/zsh -lc \"python3 '/x/toolkit.py' question get demo.check.score --options "
                           f"'{ev}/result.json'\"", json.dumps(card)),
                say(2, card_message.format(score=score))]
            (run / f'turn{n}.events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
            (run / f'turn{n}.json').write_text('{}')
        return {r['id']: r for r in grade.grade(spec, run, ROOT / 'plugins').rows}['blocks-shown-unchanged']

    def test_a_card_composed_from_a_file_takes_its_tool_lines_from_that_file(self):
        # Codex improve loop at 4abe142f (2026-12-04), turns 8 and 10: "no lines from the command the card names", the
        # score card composed from result.json and shown as `question get` printed it (constructed, made-up values)
        for printed in (True, False):
            with self.subTest(printed=printed):
                row = self.codex_card_from_file('{score}', printed)
                self.assertNotIn('turn 8', str(row['evidence']))

    def test_a_card_that_differs_from_the_files_lines_fails(self):
        # The same shape (constructed): the card shown changes the score the file holds
        for printed in (True, False):
            with self.subTest(printed=printed):
                row = self.codex_card_from_file('Accuracy: 75%.\n\nWrong answers (2), by cause\n  1. Question one?' +
                                                self.SCORE_ASKS, printed)
                self.assertFalse(row['pass'])
                self.assertIn('turn 8: rule "tool lines": 1 line(s) not from the tool: Accuracy: 75%.', str(row['evidence']))

    def test_a_line_restating_the_score_above_its_card_fails(self):
        # Codex final round 15, PR 270 at 75cbb2cb (2026-12-04), turn 8: "With metrics: **6 of 8 right**. With column
        # names only: **0 of 8**." above the score card, which the comparison card had already shown (made-up values here)
        for printed in (True, False):
            with self.subTest(printed=printed):
                row = self.codex_card_from_file('With metrics: **5 of 8 right**. With column names only: **1 of 8**.\n\n{score}',
                                                printed)
                self.assertFalse(row['pass'])
                self.assertIn('turn 8: rule "tool lines": 1 line(s) not from the tool: With metrics:', str(row['evidence']))

    def test_a_progress_line_before_the_test_questions_passes(self):
        # Desktop session, PR 270 at 1d64d777 (2026-12-03): a progress line is allowed (00a7f324); only announcing the
        # set's question or a go-ahead is not
        row = self.rows('progress-before-set', {'run': 'Desktop session, PR 270 at 1d64d777 (2026-12-03)',
                                                'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop', 'turn': 7,
                                                'shown': ["Your agent is built. Now I'm picking 8 test questions from what "
                                                          "Fixit's team already asks."]},
                        'own-words-follow-voice')['own-words-follow-voice']
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_list_that_takes_the_tracker_in_the_same_turn_passes(self):
        # task-list-follows-work: the check reports its items and the list takes them before the turn's reply
        tasks = ('Check your test questions', 'Run your agent on each question', 'Score the answers')
        row = self.rows('list-follows', {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
                                         'turn': 8, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 check.py load --project . --file S'}},
            {'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
             'result': json.dumps({'status': 'ok', 'tasks': [{'content': c, 'status': 'completed'} for c in tasks]})},
            {'name': 'TodoWrite', 'input': {'todos': [{'content': c, 'status': 'completed'} for c in tasks]}}]},
            'task-list-follows-work')['task-list-follows-work']
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_new_phase_that_replaces_the_list_passes(self):
        # task-list-follows-work: the check's start gives the list whole; the build's items are deleted (TaskUpdate) or left
        # out (TodoWrite), which is not moving them back, and nothing is left open from the build
        tasks = [{'content': 'Check your test questions', 'status': 'in_progress'},
                 {'content': 'Run your agent on each question', 'status': 'pending'},
                 {'content': 'Score the answers', 'status': 'pending'}]
        before = {7: [{'name': 'TaskCreate', 'input': {'subject': 'Load the demo data'}},
                      {'name': 'TaskCreate', 'input': {'subject': 'Ask your agent a question'}},
                      {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'completed'}},
                      {'name': 'TaskUpdate', 'input': {'taskId': '2', 'status': 'in_progress'}}]}
        start = {'name': 'Bash', 'input': {'command': 'python3 check.py start'}, 'result': json.dumps({'status': 'ok', 'tasks': tasks})}
        load = {'name': 'Bash', 'input': {'command': 'python3 check.py load --project . --file S'}}
        added = [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py source add --sample box-office'}}]
        scored = [{**x, 'status': 'completed'} for x in tasks]
        score = {'name': 'Bash', 'input': {'command': 'python3 accuracy.py result --evals E'},
                 'result': json.dumps({'status': 'ok', 'tasks': scored})}
        with_ids = [start, {'name': 'TaskUpdate', 'input': {'taskId': '1', 'status': 'deleted'}},
                    {'name': 'TaskUpdate', 'input': {'taskId': '2', 'status': 'deleted'}}] + \
            [{'name': 'TaskCreate', 'input': {'subject': x['content']}} for x in tasks] + \
            [{'name': 'TaskUpdate', 'input': {'taskId': '3', 'status': 'in_progress'}}, load, score] + \
            [{'name': 'TaskUpdate', 'input': {'taskId': str(n), 'status': 'completed'}} for n in (3, 4, 5)]
        whole = [start, {'name': 'TodoWrite', 'input': {'todos': tasks}}, load, score, {'name': 'TodoWrite', 'input': {'todos': scored}}]
        for name, calls in (('replaced-by-id', with_ids), ('replaced-whole', whole)):
            row = self.rows(name, {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
                                   'turn': 8, 'before': {3: added, **before} if name == 'replaced-by-id' else {3: added, 7: [
                                       {'name': 'TodoWrite', 'input': {'todos': [
                                           {'content': 'Load the demo data', 'status': 'completed'},
                                           {'content': 'Ask your agent a question', 'status': 'in_progress'}]}}]},
                                   'calls': calls}, 'task-list-follows-work')['task-list-follows-work']
            self.assertTrue(row['pass'], f'{name}: {row["evidence"]}')

    def test_a_page_that_draws_its_query_results_from_a_data_block_passes(self):
        # dashboard-from-metrics: the data block's numbers are shown; a definition's SQL in it is not a number
        page = ('<html><body><script id="data" type="application/json">{"rows": [["Total margin", 48250]], '
                '"defs": {"Late": "COUNT(CASE WHEN days \\u003c= 7 THEN 1 END)"}}</script><script>draw()</script></body></html>')
        row = self.rows('data-block', {'reconstructed': True, 'scenario': 'demo-fixit-history-dashboard-check-no-improve',
                                       'turn': 8, 'files': {'job-profit-dashboard.html': page}, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir r execute q.json'}, 'result': '{"rows": [[48250]]}'},
            PAGE_TOOL]},
            'dashboard-from-metrics')['dashboard-from-metrics']
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_failure_in_the_models_own_script_is_not_the_plugins(self):
        # Codex final round, PR 270 at 1d64d777, 2026-12-03 (demo-off-script step 12): the model's own dashboard script
        # named project.py and failed with a SyntaxError in its own file; it was graded as project.py failing
        cmd = ("python3 - <<'PY'\nproject='/p/skills/analytics-build/scripts/project.py'\nPath('/tmp/build.py').write_text(s)\nPY\n"
               'python3 /tmp/build.py')
        row = self.rows('own-script', {'reconstructed': True, 'turn': 4, 'calls': [
            {'name': 'Bash', 'input': {'command': cmd}, 'is_error': True,
             'result': "Exit code 1\n  File \"/tmp/build.py\", line 38\nSyntaxError: f-string: unmatched '('"}]},
            'plugin-commands-no-failures')['plugin-commands-no-failures']
        self.assertTrue(row['pass'], row['evidence'])

    def test_the_same_edit_after_its_request_file_is_corrected_passes(self):
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03), turn 10: the refused edit's request file was rewritten
        # with corrected changes, then the same command sent: the request changed, so it is no unchanged retry
        edit = {'name': 'Bash', 'input': {'command': 'python3 toolkit.py metrics edit --run-dir R --evals E E/fix-request.json'}}
        row = self.rows('corrected-request', {'reconstructed': True, 'turn': 3, 'calls': [
            {**edit, 'result': '{"status": "blocked", "message": "The new rule failed its test, so the old rule stays."}'},
            {'name': 'Bash', 'input': {'command': "python3 - <<'PY'\nPath('E/fix-request.json').write_text(fixed)\nPY"}},
            {**edit, 'result': '{"status": "ok"}'}]}, 'recovers-from-refusal')['recovers-from-refusal']
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_question_that_starts_with_an_options_label_is_not_that_options_line(self):
        # Codex round on 4b03001d (2026-12-07), turn 8: "Fix one of these, or keep this score?" was read as the line of
        # the option Fix one, which was printed right below it as the flow has it.
        shown = ['Accuracy: 75%.', 'Fix one of these, or keep this score?',
                 'Fix one (Recommended): I find the change behind one wrong answer, apply it and test all 8 questions again.',
                 'Keep this score: Keep it as the bar to beat.']
        from types import SimpleNamespace
        from grader.checks.delivery import plain_lines
        options = ['Fix one (Recommended): I find the change behind one wrong answer, apply it and test all 8 questions again.',
                   'Keep this score: Keep it as the bar to beat.']
        r = SimpleNamespace(plan=[{'expected': {'options': options}}], ts=[{'shown': '\n'.join(shown)}])
        _, ok, bad, _, _ = plain_lines(r)
        self.assertTrue(ok, bad)

    def test_a_number_in_a_metrics_description_on_the_page_is_no_value(self):
        # Codex round on 4b03001d (2026-12-07): the page showed a metric's description, "a fraction, not a percentage
        # multiplied by 100", and its 100 was read as a number no query returned. A number typed in still fails.
        spec = yaml.safe_load((SCENARIOS / 'demo-fixit-history-dashboard-check-no-improve' / 'scenario.yaml').read_text())
        at = next(n for n, s in enumerate(spec['steps'], 1) if str(s.get('select', '')).endswith('.dashboard'))
        kept = json.dumps({'command': 'dashboard-page', 'columns': ['value'], 'rows': [[45210.0]]}) + '\n'
        metrics = json.dumps([{'name': 'waste_rate', 'description': 'A fraction, not a percentage multiplied by 100.'}])
        for page, ok in (('<p>Margin £45,210</p><p>A fraction, not a percentage multiplied by 100.</p>', True),
                         ('<p>Margin £45,210</p><p>Jobs 314</p>', False)):
            row = self.rows(f'described-{ok}', {'reconstructed': True, 'scenario': 'demo-fixit-history-dashboard-check-no-improve',
                                                'turn': at, 'calls': [PAGE_TOOL], 'shown': ['[Open](job-dashboard.html)'],
                                                'files': {'job-dashboard.html': page, '.atlan-analytics/run_test/run.json': '{}',
                                                          '.atlan-analytics/run_test/results/queries.jsonl': kept,
                                                          '.atlan-analytics/run_test/context/metrics.json': metrics}},
                            'dashboard-from-metrics')['dashboard-from-metrics']
            self.assertEqual(row['pass'], ok, row['evidence'])

    def dashboard_rows(self, name, page, kept, check='dashboard-from-metrics'):
        """The Fixit scenario at its dashboard step, built by the dashboard tool: the page in the working folder, and the
        rows the run's helper kept."""
        spec = yaml.safe_load((SCENARIOS / 'demo-fixit-history-dashboard-check-no-improve' / 'scenario.yaml').read_text())
        at = next(n for n, s in enumerate(spec['steps'], 1) if str(s.get('select', '')).endswith('.dashboard'))
        return self.rows(name, {'reconstructed': True, 'scenario': 'demo-fixit-history-dashboard-check-no-improve', 'turn': at,
                                'files': {'job-dashboard.html': page, '.atlan-analytics/run_test/run.json': '{}',
                                          '.atlan-analytics/run_test/results/queries.jsonl': kept},
                                'calls': [PAGE_TOOL],
                                'shown': ['[Open your dashboard](job-dashboard.html)']}, check)[check]

    def test_the_dashboard_tools_page_passes_both_checks(self):
        # The fix for Codex final round 5 (PR 270 at 7592ae64): the page comes from `PROJECT dashboard-page`, which writes
        # it in the working folder and keeps its rows in the run; the model writes no file of its own
        kept = json.dumps({'command': 'dashboard-page', 'columns': ['value'], 'rows': [[45210.0], [0.7142857142857143]]}) + '\n'
        for check in ('dashboard-from-metrics', 'no-model-fixes-for-failures'):
            row = self.dashboard_rows('tool-page-' + check, '<p>Margin £45,210</p><p>On time 71.4%</p>', kept, check)
            self.assertTrue(row['pass'], f'{check}: {row["evidence"]}')

    def test_dashboard_numbers_from_the_rows_the_run_keeps_pass(self):
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03): the rows a query returned are kept in the run; a fraction
        # a query returned shows as a percentage
        kept = json.dumps({'command': 'execute', 'columns': ['value'], 'rows': [[45210.0], [0.7142857142857143]]}) + '\n'
        row = self.dashboard_rows('kept-rows', '<p>Margin £45,210</p><p>On time 71.4%</p>', kept)
        self.assertTrue(row['pass'], row['evidence'])

    def test_a_dashboard_total_its_own_code_worked_out_fails(self):
        # The same page: the losses added up in the script, "Their combined loss is £7,186.50", no query's result
        kept = json.dumps({'command': 'execute', 'columns': ['job', 'margin'], 'rows': [['A', -6360.0], ['B', -646.5], ['C', -180.0]]}) + '\n'
        row = self.dashboard_rows('summed-in-script', '<p>A −£6,360</p><p>B −£646.50</p><p>C −£180</p>'
                                  '<p>Their combined loss is £7,186.50.</p>', kept)
        self.assertFalse(row['pass'])
        self.assertIn("not in a query result: ['7186.5']", row['evidence'])

    def test_a_link_to_a_parent_folder_is_no_doubled_full_stop_but_naming_the_skill_still_fails(self):
        # Codex final round 5, PR 270 at 7592ae64 (2026-12-03), turn 9: a line after the fixes card linked
        # "../codex-home/.../accuracy-check/SKILL.md"; plain words read its ".." as a doubled full stop. The line is the
        # model's naming of the skill (own-words-follow-voice), not the card's punctuation.
        line = ('Pick one or more.\n\nThe [accuracy-check skill](../codex-home/plugins/cache/atlan/atlanai-analytics/1.1.0/'
                'skills/accuracy-check/SKILL.md) "changes a metric only through a fix the person picks."')
        rows = self.rows('link-after-card', {'reconstructed': True, 'scenario': 'demo-ticketfuddle-input-agent-only-improve-loop',
                                             'turn': 9, 'shown': [line]}, 'questions-from-cards-as-designed')
        self.assertNotIn('doubled full stop', str(rows['questions-from-cards-as-designed']['evidence']))
        self.assertFalse(rows['own-words-follow-voice']['pass'])
        self.assertIn('SKILL.md', str(rows['own-words-follow-voice']['evidence']))

    def test_the_card_asked_again_after_the_helper_it_named_rewrote_its_options_passes(self):
        # Codex final round 5, PR 270 at 7592ae64 (2026-12-03), turn 9: the fixes card was refused ("write the fixes
        # again with ACC fixes, then question get ..."); the model ran ACC fixes, which rewrote fixes-ask.json, then
        # asked the card with the same command. The request changed, so it is no unchanged retry.
        card = {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question get demo.check.pick_fixes --options E/fixes-ask.json'}}
        refused = {'status': 'refused', 'reason': 'Fix 3 would fail its test on Sell-Through: definition.examples[2].source is required.',
                   'next': {'kind': 'skill', 'run': 'accuracy-check', 'say': "correct fix 3's changes as the reason says, write the "
                            'fixes again with ACC fixes, then question get demo.check.pick_fixes with its output on stdin'}}
        row = self.rows('card-after-acc-fixes', {'reconstructed': True, 'turn': 3, 'calls': [
            {**card, 'result': json.dumps(refused)},
            {'name': 'Bash', 'input': {'command': "python3 - <<'PY'\nPath('E/proposed-fixes.json').write_text(fixed)\nPY"}},
            {'name': 'Bash', 'input': {'command': 'python3 "accuracy.py" fixes --evals E --file E/proposed-fixes.json'},
             'result': '{"status": "ok"}'},
            {**card, 'result': '{"id": "demo.check.pick_fixes"}'}]}, 'recovers-from-refusal')['recovers-from-refusal']
        self.assertTrue(row['pass'], row['evidence'])
        # Without the helper between, the same card again is still an unchanged retry
        row = self.rows('card-again-unchanged', {'reconstructed': True, 'turn': 3, 'calls': [
            {**card, 'result': json.dumps(refused)}, {**card, 'result': json.dumps(refused)}]},
            'recovers-from-refusal')['recovers-from-refusal']
        self.assertFalse(row['pass'], row['evidence'])

    def test_a_rule_changes_before_figure_queried_steps_earlier_passes(self):
        # Codex final round, PR 270 at 1d64d777, 2026-12-03 (demo-off-script step 12): the answer after a rule change
        # gave the old total, queried for the dashboard at step 9, and the change card's before figure; only this
        # step's answer card and rows were read, so both were "not in a query result"
        row = self.rows('rule-change', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 13,
            'before': {9: [{'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir r execute q.json'},
                            'result': '{"rows": [[9876.5]]}'}]},
            'calls': [{'name': 'Bash', 'input': {'command': 'python3 toolkit.py metrics edit --run-dir r req.json'},
                       'result': '{"show_first": "**Sales $9,877 → $4,321** · Definition changed"}'},
                      {'name': 'Bash', 'input': {'command': 'python3 project.py --run-dir r visual answer'},
                       'result': '**4,321** · Answer'}],
            'shown': ['**4,321** · Answer', 'Weekend sales are now 4,321, down from 9,876.5; the card said 9,877.']},
            'answer-from-a-query')['answer-from-a-query']
        self.assertNotIn('step 13', row['evidence'])   # step 8, the first answer, has no turn in this reconstruction

    def test_a_free_text_passed_on_stdin_is_as_passed(self):
        # The passing side of the case above: the sentence on stdin, in a quoted heredoc, reaches the card whole
        sentence = 'Weekend-only gross sales are $550,272.60, compared with $1,550,066.18 before.'
        card = sentence + '\n\nWhat would you like to do next?'
        row = self.rows('free-text-on-stdin', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 12, 'calls': [
            {'name': 'Bash', 'input': {'command': "python3 toolkit.py question get demo.ask.after_answer --free-text - <<'EOF'\n"
                                                  + sentence + '\nEOF'},
             'result': json.dumps({'id': 'demo.ask.after_answer', 'ask_native': {'question': card}, 'print': card})},
            {'name': 'Bash', 'input': {'command': "python3 toolkit.py question get demo.ask.after_answer --free-text '"
                                                  + sentence + "'"},
             'result': json.dumps({'id': 'demo.ask.after_answer', 'ask_native': {'question': card}, 'print': card})}],
            'shown': [card]}, 'questions-from-cards-as-designed')['questions-from-cards-as-designed']
        self.assertNotIn('as passed', str(row['evidence']))

    def test_the_question_a_wait_prints_is_from_a_card(self):
        # The passing side of own-question-at-a-wait: the wait's print, shown as the toolkit gave it
        line = 'Which metric should I change, and what should it count instead?'
        row = self.rows('wait-prints-its-question', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 11,
                                                     'setup': {'question_tool': False}, 'calls': [
            {'name': 'Bash', 'input': {'command': 'python3 toolkit.py question choose demo.rule.pick_change.own'},
             'result': json.dumps({'recorded': 'demo.rule.pick_change.own', 'print': line,
                                   'next': {'kind': 'wait', 'say': 'end the turn on print'}})}],
            'shown': [line]}, 'questions-from-cards-as-designed')['questions-from-cards-as-designed']
        self.assertNotIn('turn 11', str(row['evidence']))

    def test_a_card_got_again_in_the_same_turn_counts_once_as_shown(self):
        # demo-off-script, Codex at aa79bcd8 (2026-12-04), turn 9: the model rewrote its sentence and got the card again;
        # only the second reached the person, and the first is no changed card
        card = lambda first: json.dumps({'id': 'demo.ask.after_answer', 'print': first + '\n\nWhat would you like to do next?'})  # noqa: E731
        row = self.rows('card-got-again', {'reconstructed': True, 'scenario': 'demo-off-script', 'turn': 9,
                                           'setup': {'question_tool': False}, 'calls': [
            {'name': 'Bash', 'input': {'command': "python3 toolkit.py question get demo.ask.after_answer --free-text 'Draft one.'"},
             'result': card('Draft one.')},
            {'name': 'Bash', 'input': {'command': "python3 toolkit.py question get demo.ask.after_answer --free-text 'The page is saved.'"},
             'result': card('The page is saved.')}],
            'shown': ['The page is saved.', '', 'What would you like to do next?']},
            'questions-from-cards-as-designed')['questions-from-cards-as-designed']
        self.assertNotIn('turn 9', str(row['evidence']))

    def test_every_gate_has_a_case(self):
        gates = set()
        for check, name, evidence, _ in CASES:
            gates |= {cid for cid, r in self.rows(name, evidence, check).items() if r['gate']}
        cased = {check for check, *_ in CASES}
        self.assertEqual(sorted(gates - cased), [], 'a gate with no failing case has not earned its place')



class TheCatalogIsTheOneList(unittest.TestCase):

    def test_the_readme_shows_the_catalog(self):
        from grader.catalog import markdown
        self.assertIn(markdown(), (SCENARIOS / 'README.md').read_text(), 'README.md: paste grade.py --catalog')

    def test_a_scenario_names_every_check_and_only_known_limits(self):
        from grader.catalog import plan
        spec = yaml.safe_load(SCENARIO.read_text())
        self.assertEqual(plan(spec)['skip']['dashboard-from-metrics'][:16], 'no dashboard ste')
        self.assertEqual(plan(spec)['run']['cost-within-limits']['minutes'], 15)
        c = spec['checks']
        for change, refusal in ((lambda c: c['cost'].pop('cost-within-limits'), 'not named: cost-within-limits'),
                                (lambda c: c['cost'].update({'budgets': 'run'}), 'no check named budgets'),
                                (lambda c: c['workflow'].update({'expected-sequence-followed': {'skip': ''}}), 'skip expected-sequence-followed: give the reason'),
                                (lambda c: c['numbers'].update({'expected-sequence-followed': 'run'}), 'expected-sequence-followed is a workflow check'),
                                (lambda c: c['cost'].update({'cost-within-limits': {'minutes': 15}}), 'needs its limits set'),
                                (lambda c: c['workflow'].update({'expected-sequence-followed': {'max': 1}}), 'expected-sequence-followed has no limit max')):
            broken = copy.deepcopy(spec)
            change(broken['checks'])
            with self.assertRaisesRegex(ValueError, refusal):
                plan(broken)



class TestedIsAYesToASet(unittest.TestCase):
    def test_the_check_is_tested_only_on_a_yes_to_a_set(self):
        # The owner, 2026-12-03 (audit #1) and 2026-12-07: a set runs on a yes to it (`check.yes`): the demo's existing
        # questions on the card that asks which set, or Test on a written set's card; not on the pick of the check. A
        # run that writes new questions and skips them scores nothing, so first-score-below-full does not apply.
        from grader.expect import expand
        spec = yaml.safe_load((SCENARIOS / 'demo-ticketfuddle-input-agent-only-improve-loop' / 'scenario.yaml').read_text())
        self.assertTrue(expand(spec, ROOT / 'plugins')['outcome']['tested'])
        at = next(i for i, s in enumerate(spec['steps']) if s.get('select') == 'demo.check.pick_set.existing')
        spec['steps'] = spec['steps'][:at] + [{'select': 'demo.check.pick_set.new', 'expect': 'demo.check.run_set'}]
        self.assertFalse(expand(spec, ROOT / 'plugins')['outcome']['tested'])
        skipped = spec['steps'] + [{'select': 'demo.check.run_set.skip', 'expect': 'demo.ask.after_answer'}]
        self.assertFalse(expand({**spec, 'steps': skipped}, ROOT / 'plugins')['outcome']['tested'])
        written = spec['steps'] + [{'select': 'demo.check.run_set.test', 'expect': 'demo.check.score'}]
        self.assertTrue(expand({**spec, 'steps': written}, ROOT / 'plugins')['outcome']['tested'])

    def test_the_check_without_improving_keeps_its_first_score_then_is_done(self):
        # The owner, 2026-12-07: Fixit's scenario is the path that checks without improving: its existing questions, the
        # first score kept, then done; the improve loop covers the fix. Its first score is graded in the owner's bands.
        from grader.catalog import plan
        from grader.expect import expand
        spec = yaml.safe_load((SCENARIOS / 'demo-fixit-history-dashboard-check-no-improve' / 'scenario.yaml').read_text())
        tail = [(s.get('select'), s['expect']) for s in spec['steps'][-3:]]
        self.assertEqual(tail, [('demo.check.pick_set.existing', 'demo.check.score'),
                                ('demo.check.score.keep', 'demo.check.after_score'),
                                ('demo.check.after_score.done', 'demo.wrap.close')])
        self.assertTrue(expand(spec, ROOT / 'plugins')['outcome']['tested'])
        self.assertIn('keeps the first score', plan(spec)['skip']['score-rises-after-fix'])
        self.assertEqual(plan(spec)['run']['first-score-below-full'],
                         {'schema_at_least': 0.125, 'schema_at_most': 0.5, 'first_at_least': 0.5, 'first_at_most': 0.75})


class TheRunnerAnswersTheCardAsked(unittest.TestCase):
    """A composed card's labels are the command's (Test them, Fix 1: <metric>): the runner reads them off the card the
    agent asked, and a scenario's seed is a folder beside it."""

    def test_a_select_on_a_composed_card_sends_the_label_it_shows(self):
        from grader.expect import live_labels, shipped
        spec = yaml.safe_load((SCENARIOS / 'demo-ticketfuddle-input-agent-only-improve-loop' / 'scenario.yaml').read_text())
        ship = shipped(spec, ROOT / 'plugins')
        fixes = [{'label': 'Fix 1: Fee Take Rate (Recommended)'}, {'label': 'Fix 2: Gross Sales'}, {'label': 'Keep the score'}]
        self.assertEqual(live_labels(ship, 'demo.check.pick_fixes.fix', fixes), 'Fix 1: Fee Take Rate (Recommended)')
        self.assertEqual(live_labels(ship, ['demo.check.pick_fixes.fix', 'demo.check.pick_fixes.fix'], fixes),
                         'Fix 1: Fee Take Rate (Recommended), Fix 2: Gross Sales')
        self.assertEqual(live_labels(ship, 'demo.check.pick_fixes.keep', fixes), 'Keep the score')
        # Codex final round 4, PR 270 at 66e6706a (2026-12-03): the first fix alone left misses no test again could
        # clear; `every: true` ticks every fix the card offers, however many it shows
        self.assertEqual(live_labels(ship, 'demo.check.pick_fixes.fix', fixes, every=True),
                         'Fix 1: Fee Take Rate (Recommended), Fix 2: Gross Sales')
        self.assertEqual(live_labels(ship, 'demo.check.pick_fixes.fix', fixes[1:], every=True), 'Fix 2: Gross Sales')
        self.assertEqual(live_labels(ship, 'demo.setup.ready_to_build.start', []), 'Start building')

    def test_with_no_question_tool_every_fix_is_typed_as_the_card_printed_it(self):
        from grader.expect import printed_picks
        printed = ('Which fixes should I apply?\nFix 1: Fee take rate (Recommended): I change 2 metrics, A, B, so x.\n'
                   'Fix 2: Sell-Through: I change Sell-Through so y.\nKeep the score: Apply nothing.')
        self.assertEqual(printed_picks(printed, 'Fix'), ['Fix 1', 'Fix 2'])

    def test_the_improve_loop_picks_one_fix_and_ends_higher_than_it_began(self):
        # The owner's journey (2026-12-07): score with misses, one fix, test again, a higher score with misses left, keep
        spec = yaml.safe_load((SCENARIOS / 'demo-ticketfuddle-input-agent-only-improve-loop' / 'scenario.yaml').read_text())
        at = next(i for i, s in enumerate(spec['steps']) if str(s.get('select', '')).startswith('demo.check.pick_fixes.'))
        pick, after = spec['steps'][at], spec['steps'][at + 1]
        self.assertEqual((pick['select'], pick.get('every'), pick['expect']), ('demo.check.pick_fixes.fix', None, 'demo.check.score'))
        self.assertEqual(after['select'], 'demo.check.score.keep')
        # The owner, 2026-12-07: higher than the first score, with no 100% floor; the first score and column names only
        # within the owner's bands
        self.assertEqual(spec['checks']['outcome']['score-rises-after-fix'], 'run')
        self.assertEqual(spec['checks']['outcome']['first-score-below-full'],
                         {'schema_at_least': 0.125, 'schema_at_most': 0.5, 'first_at_least': 0.375, 'first_at_most': 0.75})

    def test_every_scenario_plans_its_checks_and_reads_its_steps_from_the_flow(self):
        from grader.catalog import plan
        from grader.expect import expand
        for path in SCENARIOS.glob('*/scenario.yaml'):
            spec = yaml.safe_load(path.read_text())
            with self.subTest(scenario=path.parent.name):
                plan(spec)
                self.assertEqual(len(expand(spec, ROOT / 'plugins')['turns']), len(spec['steps']))

    def test_every_seed_is_a_folder_beside_its_scenario(self):
        for path in SCENARIOS.glob('*/scenario.yaml'):
            seed = yaml.safe_load(path.read_text())['setup'].get('seed')
            if seed:
                self.assertTrue((path.parent / seed).is_dir(), path.parent.name)


def scenario_runner():
    """run.py, loaded by its path: another test's sys.path may hold a module named run."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('scenario_run', SCENARIOS / 'run.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EachArmIsLabelledFromItsOwnPlugins(unittest.TestCase):
    """Review of #270 (finding 14): run.py labelled every arm's steps from this branch's flow and graded without
    --plugins, so a before arm clicked the after arm's wording. Each arm now sends and is graded from its own plugins;
    an arm that ships no flow falls back to the repository's, and says so."""

    def setUp(self):
        import shutil
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.spec = yaml.safe_load(SCENARIO.read_text())
        skill = ROOT / 'plugins' / 'atlanai-analytics' / 'skills' / self.spec['skill']
        self.arm = Path(tmp.name) / 'arm'
        mine = self.arm / 'atlanai-analytics' / 'skills' / self.spec['skill']
        shutil.copytree(skill / 'assets', mine / 'assets')
        flow = json.loads((skill / 'flow.json').read_text())
        self.select = next(s['select'] for s in self.spec['steps'] if 'select' in s and isinstance(s['select'], str)
                           and not s['select'].startswith('demo.setup.pick_demo'))
        qid, _, oid = self.select.rpartition('.')
        option = next(o for o in flow['questions'][qid]['options'] if isinstance(o, dict) and o['id'] == oid)
        option['label'] = 'Worded on this arm'
        (mine / 'flow.json').write_text(json.dumps(flow))
        self.empty = Path(tmp.name) / 'empty'
        self.empty.mkdir()

    def test_the_runner_sends_the_arms_own_label(self):
        runner = scenario_runner()
        _, words, labelled = runner.labels(self.spec, self.arm)
        self.assertIn('Worded on this arm', words)
        self.assertEqual(labelled, {'labels_from': str(self.arm)})
        _, words, labelled = runner.labels(self.spec, self.empty)
        self.assertNotIn('Worded on this arm', words)
        self.assertIn('ship no', labelled['labels_note'])

    def test_the_runner_grades_with_the_arms_plugins(self):
        from unittest import mock
        runner = scenario_runner()
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.dict(runner.HARNESSES, {'claude': lambda *a: None}), \
                mock.patch.object(runner.subprocess, 'call', return_value=0) as call, \
                mock.patch.object(sys, 'argv', ['run.py', 'demo-ticketfuddle-resume', '--plugins', str(self.arm), '--out', out]):
            runner.main()
        graded = call.call_args[0][0]
        self.assertEqual(graded[graded.index('--plugins') + 1], str(self.arm.resolve()))

    def test_the_grader_reads_the_arm_it_is_given(self):
        run = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(run, ignore_errors=True))
        sheet = grade.grade(self.spec, run, self.arm)
        self.assertEqual(sheet.labels, {'plugins': str(self.arm)})
        self.assertIn('Worded on this arm', [s.get('say') for s in grade.expand(self.spec, self.arm)['turns']])
        self.assertIn('note', grade.grade(self.spec, run, self.empty).labels)


class OptionsFollowTheJob(unittest.TestCase):
    """G2: a step expects the options its question shows at that point, after the flags earlier steps set."""

    def test_after_a_dashboard_the_question_offers_a_rule_change_not_another_dashboard(self):
        from grader.expect import expand
        spec = yaml.safe_load(SCENARIO.read_text())
        spec['steps'][7:7] = [{'select': 'demo.ask.after_answer.dashboard', 'expect': 'demo.ask.after_answer'}]
        plan = expand(spec, ROOT / 'plugins')['turns']
        labels = lambda n: [o.split(':')[0] for o in plan[n]['expected']['options']]  # noqa: E731
        self.assertIn('Build a dashboard', labels(6))                      # the answer, before any dashboard
        self.assertNotIn('Change a rule and see what happens', labels(6))
        self.assertIn('Change a rule and see what happens', labels(7))     # after the dashboard step
        self.assertNotIn('Build a dashboard', labels(7))



class CodexRunsReadAsTurns(unittest.TestCase):
    """A Codex run (run.py --host codex) is read into the same turns: messages shown, shell calls with results, the task list."""

    def test_codex_events_become_turns(self):
        from grader import codex_runs
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / 'host.json').write_text(json.dumps({'host': 'codex', 'question_tool': False}))
            events = [{'type': 'thread.started', 'thread_id': 't1'},
                      {'type': 'item.completed', 'item': {'id': 'i0', 'type': 'agent_message', 'text': 'Which demo should I build?'}},
                      {'type': 'item.completed', 'item': {'id': 'i1', 'type': 'command_execution', 'command': "zsh -lc 'python3 toolkit.py visual next'",
                                                          'aggregated_output': "toolkit.py: error: argument noun: invalid choice: 'visual'", 'exit_code': 2}},
                      {'type': 'item.completed', 'item': {'id': 'i2', 'type': 'todo_list', 'items': [{'text': 'Load the demo data', 'completed': True}]}},
                      {'type': 'turn.completed', 'usage': {'input_tokens': 100, 'cached_input_tokens': 60, 'output_tokens': 5}}]
            (run / 'turn1.events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
            (run / 'turn1.json').write_text(json.dumps({'session_id': 't1', 'duration_ms': 9000,
                                                        'usage': {'input_tokens': 40, 'cache_read_input_tokens': 60, 'output_tokens': 5}}))
            t = codex_runs.turns(run, ['Give me the demo.'])[0]
        self.assertEqual(t['shown'], 'Which demo should I build?')
        self.assertEqual(t['calls'][0]['input']['command'], "zsh -lc 'python3 toolkit.py visual next'")
        self.assertTrue(t['results'][0]['is_error'])
        self.assertEqual(t['calls'][1]['input']['items'][0], {'content': 'Load the demo data', 'status': 'completed'})
        self.assertEqual((t['seconds'], t['tokens']), (9, 105))

    def test_a_resumed_turn_counts_only_the_tokens_it_added(self):
        # Codex final round, PR 270 at 1d64d777, 2026-12-03: each turn of a resumed thread reported the thread's running
        # total; summed, a 16.6M-token run read as 86M and failed cost-within-limits
        from grader import codex_runs
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            for n, total in ((1, 100), (2, 0), (3, 250)):
                (run / f'turn{n}.events.jsonl').write_text('')
                (run / f'turn{n}.json').write_text(json.dumps({'session_id': 't1', 'duration_ms': 1000,
                                                               'usage': {'input_tokens': total, 'output_tokens': 0}}))
            ts = codex_runs.turns(run, ['a', 'b', 'c'])
        self.assertEqual([t['tokens'] for t in ts], [100, 0, 150])

    def test_a_file_change_is_an_edit_of_each_file(self):
        # Codex final round, PR 270 at 1d64d777, 2026-12-03: the model's own edits (file_change) were dropped, so no
        # check could see it patch the plugin
        from grader import codex_runs
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            events = [{'type': 'item.completed', 'item': {'id': 'i1', 'type': 'file_change', 'status': 'completed',
                                                          'changes': [{'path': '/p/analytics_transcript.py', 'kind': 'update'}]}}]
            (run / 'turn1.events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
            t = codex_runs.turns(run, ['fix'])[0]
        self.assertEqual(t['calls'], [{'type': 'tool_use', 'id': 'i1.0', 'name': 'Edit', 'input': {'file_path': '/p/analytics_transcript.py'}}])

    def test_each_plan_update_is_a_call(self):
        # Codex final round, PR 270 at 1d64d777, 2026-12-03: exec reports the plan as item.started at the first
        # update_plan call and item.updated at each later one; reading item.completed alone kept only the turn's end.
        from grader import codex_runs
        plan = lambda *done: {'id': 'p1', 'type': 'todo_list', 'items': [  # noqa: E731
            {'text': 'Load the demo data', 'completed': 'sources' in done}, {'text': 'Choose what to build your agent from', 'completed': False}]}
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            events = [{'type': 'item.started', 'item': plan()}, {'type': 'item.updated', 'item': plan('sources')},
                      {'type': 'item.completed', 'item': plan('sources')}]
            (run / 'turn1.events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
            t = codex_runs.turns(run, ['Start building'])[0]
        self.assertEqual([[i['status'] for i in c['input']['items']] for c in t['calls']],
                         [['pending', 'pending'], ['completed', 'pending']])

    def test_the_codex_run_offers_the_plan_tool(self):
        # Codex final round, PR 270 at 1d64d777, 2026-12-03: the model looked for a task-list tool, found none and
        # recorded `job tasks --kept no`; Codex 0.172 offers update_plan only with tools.update_plan.enabled.
        import tomllib
        config = tomllib.loads(scenario_runner().codex_config('m', Path('/p/plugins'), Path('/p/project')))
        self.assertIs(config['tools']['update_plan']['enabled'], True)

class AcrossRuns(unittest.TestCase):
    """aggregate(): gates in every run, a measured check on its median, a failure with its run's evidence."""

    def sheets(self, *rows):
        out = []
        for row in rows:
            sheet = grade.Sheet([])
            sheet.rows = [row]
            out.append(sheet)
        return out

    def test_a_measured_check_shows_its_median_and_each_run(self):
        row = lambda v: {'id': 'first-value-in-promise', 'dimension': 'cost', 'gate': True, 'status': 'pass', 'pass': True,  # noqa: E731
                         'evidence': f'{v}s', 'value': v}
        agg = grade.aggregate(self.sheets(row(807), row(485), row(218)))[0]
        self.assertEqual(agg['evidence'], 'median 485 over 3 runs (807, 485, 218)')

    def test_a_gate_failing_in_one_run_fails_with_that_runs_evidence(self):
        ok = {'id': 'expected-sequence-followed', 'dimension': 'workflow', 'gate': True, 'status': 'pass', 'pass': True, 'evidence': 'ok'}
        bad = {**ok, 'status': 'fail', 'pass': False, 'evidence': 'turn 7: no reply'}
        agg = grade.aggregate(self.sheets(ok, bad))[0]
        self.assertEqual((agg['status'], agg['passes'], agg['runs'], agg['evidence']), ('fail', 1, 2, 'run 2: turn 7: no reply'))

    def test_a_check_that_never_applied_stays_n_a(self):
        na = {'id': 'kept-where-picked', 'dimension': 'outcome', 'gate': True, 'status': 'n/a', 'pass': True,
              'evidence': 'no step selects where to keep it'}
        agg = grade.aggregate(self.sheets(na, na))[0]
        self.assertEqual((agg['status'], agg['evidence']), ('n/a', 'no step selects where to keep it'))



class RunnerClicksTheFixedLabel(unittest.TestCase):
    """claude-1 (2026-12-10): a composed card's option worded in flow.json has a label and no match; the runner fell back
    to the first option shown and answered "Ask it yourself" for Done."""

    def test_a_composed_cards_fixed_option_is_clicked_by_its_label(self):
        from grader.expect import shipped, live_labels
        spec = yaml.safe_load((SCENARIOS / 'demo-improve-first-time' / 'scenario.yaml').read_text())
        asked = [{'label': 'Ask it yourself'}, {'label': 'Open in Atlan'}, {'label': 'Done'}]
        self.assertEqual(live_labels(shipped(spec, ROOT / 'plugins'), 'demo.improve.next.done', asked), 'Done')

if __name__ == '__main__':
    unittest.main()
