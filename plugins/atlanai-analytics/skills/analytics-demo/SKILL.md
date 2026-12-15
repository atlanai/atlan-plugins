---
name: analytics-demo
description: "Guide an Analytics Agent demo with sample data, metrics and dashboards. Use when someone wants to try or learn Analytics Agent, resume a demo or recover a paused sample after a setup error. Not for their own data (analytics-build)."
---

# Analytics Agent demo

## Goal

An agent for a made-up firm, built from its dashboard and past queries, kept where the person
chooses, that has answered their question, with the next step theirs to pick. The demo fixes
the intent: never ask what to build.

## Principles

- Keep the sample local. Skip remote checks unless the person chooses a hosted step.
  Choosing Atlan Trident allows workspace selection only. Follow the sharing skill's preview
  and approval rules, even between cards. Wait for approval before writing.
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
- Numbers come from the tools, never from you.
- The accuracy check asks first whether to use the sample's own 8 questions (`assets/<sample>/evals/`, each with its
  trusted SQL) or write new ones; on the existing ones it drafts nothing and runs them, and a fix changes one
  question's answer. A person's own data gets questions written by eval-generation.

## How to work

Load `analytics-toolkit` once and run its commands as it says.
If a command reports missing `uv` or Python, pause the demo and name the missing prerequisite.
Do not search for binaries, change `PATH`, install anything or try another executable.
Resume the same job once the prerequisite is available.
For missing packages, including a reported refusal, stop before any further calls.
In Claude Code, reply only "The demo needs a few local tools. Type `/analytics-agent:setup`
and reply 'Just the demo' to the plan. Then come back here and say 'resume' to continue
the same demo."
In another host, ask them to select setup. Never add arguments or start setup for them.
Keep the same job. Do not promise saved progress unless the job confirmed it.

1. `job start --flow "<skill-dir>/flow.json" --samples "<skill-dir>/assets"`, where `<skill-dir>`
   is this skill's directory. It starts the job, or resumes it where it stands.
2. Do what the result's `next` says. A question: `question get <id>`, ask it, and on their reply
   `question choose <option-id>`.
3. Carry on with each result's `next` until it is `stop`.
