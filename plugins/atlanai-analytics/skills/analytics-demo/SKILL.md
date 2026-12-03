---
name: analytics-demo
description: "Guided Atlan Analytics demo on made-up data: build an agent for a sample firm, save its metrics, ask it, then build a dashboard. Use when someone wants to try, see or learn Atlan Analytics. Not for their own data (analytics-build)."
---

# Atlan Analytics demo

## Goal

An agent for a made-up firm, built from its dashboard and past queries, kept where the person
chooses, that has answered their question, with the next step theirs to pick. The demo fixes
the intent: never ask what to build.

## Principles

- Read state, then act. Each result's `state` says where the job stands; never rely on memory.
- Follow `next`. Where a card takes your own words or a step asks for judgment, reason it through, then come back
  to the flow through the toolkit.
- The blocks are the product. Questions and UI elements (chips, cards and the task list) come from
  the tools, the toolkit's and the metrics engine's alike, and are shown as they come. Keep no task
  list of your own. Everything else is yours.
- Speak in the firm's terms. Numbers come from the tools, never from you.
- One question at a time. A typed request comes before asking again; never start what they did not pick.
- Ask the next question; never announce it ("Next I'm asking what to build your agent from").
- Never name a person at the firm in your own words; use the firm's name. A name from the data appears in an
  answer only when the question asks who, and never a customer's personal details (the facts' `privacy`).
- Say "metrics and saved queries", counted the same way every time ("Your agent answers from 7 metrics and 12
  saved queries"), "your agent" for the whole, "your context" for what it answers from, and "what this answer is
  based on".

## How to work

Load `analytics-toolkit` once and run its commands as it says.

1. `job start --flow "<skill-dir>/flow.json" --samples "<skill-dir>/assets"`, where `<skill-dir>`
   is this skill's directory. It starts the job, or resumes it where it stands.
2. Do what the result's `next` says. A question: `question get <id>`, ask it, and on their reply
   `question choose <option-id>`.
3. Carry on with each result's `next` until it is `stop`.
