# After an answer: a dashboard, a missing metric, a wrong rule, a correction, a share

Read when the person asks for a dashboard from their answers, when no published metric
covers the question, when they say an answer's rule is wrong or correct a published metric,
or when they ask to save or share the answer.

## Turn answers into a dashboard

Follow [the dashboard](dashboard.md): build the page straight away with the host's own page
tool, every number from a metric or saved query, then say what it shows. A layout in words
first only when the person asks to see one before anything is built.

## Nothing published covers the question

Say so in the answer's **Based on**: "My own SQL. No metric in Atlan Trident covers <measure>. I
assumed <formula and filters>." When past queries set the rules, the line is the one
[past queries first](past-queries.md) gives. Then offer
one next step as the answer's last line, not a menu and not a native question, and treat
the person's reply as the choice
([text before a native question](../../analytics-build/references/conventions.md#text-before-a-native-question-is-lost)):

- The person can build context here: offer to build the metric as the answer's last line,
  "Next: I can build the metric for <measure>, so it's defined once. Say yes to start." On yes, load `analytics-build` with the question as its subject, and with your SQL and the
  rules the past queries gave when the answer used them: its
  domain entry looks for what already exists before building. Offer this before a proposal
  whenever a warehouse query tool is in reach.
- The metric belongs to another team: offer a proposal for its owners, through
  `metrics-generation` `edit`: "Next: I can propose this metric to the owners of <workspace>.
  They review it in Atlan Trident."

## The answer's rule is wrong

Ask what should change, in one question, unless they already said: "What should <metric> count
instead?" For a metric in the local project, call `metrics-generation` `edit` with the metric
and the change. Re-answer the question with the changed rule only after the edit's check
passes, and say "This answer uses your changed rule for <metric>: <rule>." For published
metrics, use the follow-up below.

## Follow up on an answer

When the person is signed out, use the local edit path above and keep a draft when there is
no local definition to edit. Offer the propose flow once when a signed-in person corrects a published metric's number
or definition: "Next: I can propose this fix to the metric's owners. Nothing changes until they
accept it." For an answer with no metric, **Nothing published covers the question** above names the offer. On a
yes, follow [propose mode](../../metrics-generation/references/propose.md) from step 1. It
previews before writing and never changes a metric itself. Never propose without asking.

A project setup answer with missing released context says "Nothing saved for your setup
measures this." and ends with "Next: I can add a metric for it to your setup. Say yes to
start." It does not silently fall back to an unmanaged answer.

When the person asks to share the answer with colleagues, use the core plugin's `atlan-share`
skill to record it and post the hand-off; the same skill keeps it without an audience. Name the
metric or saved query used. Do not send messages without the required authorization.
