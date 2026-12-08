---
name: analytics-demo
description: "Improve an existing agent or try Atlan Analytics on a sample. Use when asked to improve my existing agent, improve a shipped agent or try Analytics. Not for building on own data (analytics-build)."
---

# Atlan Analytics demo

## Goal

An agent for a made-up firm, built from its dashboard and past queries, kept where the person
chooses, that has answered their question, with the next step theirs to pick. The demo fixes
the intent: never ask what to build. The improve option starts with prepared Fixit context and runs,
then uses signed-in Atlan Trident and the local accuracy runner to check a metric fix.

## Principles

- A stated intent is never asked again. Pass an opening request to improve an existing or shipped agent as `job start --intent improve`; the flow records that choice before the first card. Plain demo requests start without an intent.
- Read state, then act. Each result's `state` says where the job stands; never rely on memory.
- The toolkit decides where the flow goes. Do what each result's `next` says, and go back to the flow only
  through it.
- Read every turn the person writes as one of these, and route it through the toolkit, never around it:
  - a pick: `question choose <option>`;
  - their own words at a card that takes them: `question choose <card> --typed`;
  - an aside (a question, a comment): `question aside`, handle it, then show the card its result names;
  - a change to an earlier choice ("use the past queries too", "save it to Atlan Trident instead", "try the
    other firm"): say what it would redo, then take them to the card that records that choice if the flow
    offers it again; otherwise say the demo can't change it mid-way and offer to carry on or start over;
  - a different request: their own data goes to analytics-build, stop ends the job.
- Reason where judgment is the work: answering a question, writing a card's sentence, turning their words into
  a rule change. Everything else is fixed by the flow.
- The blocks are the product. Questions and UI elements come from the tools and are shown as given. Keep no
  task list of your own.
- Speak at cards, not between steps, including before loading the toolkit. Show the blocks as given; only a host request for progress calls for a brief progress line.
- Numbers come from the tools, never from you.
- The accuracy check tests the sample's own 8 questions (`assets/<sample>/evals/`), each with its trusted SQL;
  the demo drafts no questions. A person's own data gets questions written by eval-generation.

## How to work

Start with the command below. Its result supplies the toolkit command, tracker and delivery;
the opening card is the first visible response. For command details only, load `analytics-toolkit`.

1. `python3 "<skill-dir>/../analytics-toolkit/scripts/toolkit.py" job start --flow "<skill-dir>/flow.json" --samples "<skill-dir>/assets"`, where `<skill-dir>`
   is this skill's directory. Add `--intent improve` when they ask to improve an existing or shipped agent. It starts the job, or resumes it where it stands.
2. Do what the result's `next` says. A question: `question get <id>`, ask it, and on their reply
   `question choose <option-id>`.
3. Carry on with each result's `next` until it is `stop`.
