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

- Read state, then act. `job state` says where the job stands; never rely on memory of earlier turns.
- The blocks are the product. Every question and chip comes from a tool: a result's `show_first`
  is printed first in the message, unchanged, before any words of yours.
- Speak in the firm's terms; numbers come from the tools, never from you.
- Recommend, then let them decide, one question at a time.

## How to work

The work runs through the Foundation Analytics Toolkit (`analytics-foundation-toolkit`): load
it once, before its first command, and run its commands as it says. `PROJECT` is the
`analytics-build` helper the setup procedure names. Run each helper command on its own and read all it returns: a script or filter of yours drops its chip.

1. Start or resume the job: `job start --flow "<skill-dir>/flow.json" --samples
   "<skill-dir>/assets"`, where `<skill-dir>` is this skill's directory. Its `state` gives the
   stage, what is still open, the next question and the chips that are due; every later result
   ends with the same `state`.
2. Due chips first: `milestone show` (or the kind named), and print its `show_first` unchanged
   at the top of the message: never reworded into a sentence.
3. A next question: `question get <id>` returns the card. Ask it with the native question tool
   (its `options`, the default first; `native_options` when there are more than four), or with
   no question tool, print its `plain` text exactly as it comes (same words and line breaks; no
   numbers, bold or line of your own after it) as the last thing in the message, and stop. A card
   that returns `needs_free_text` wants one sentence of yours first; write it in the firm's
   terms, like its example, and call again with `--free-text`. A `composed` card comes from a
   helper: ask exactly what it prints.
4. On their reply, `question choose <option-id>`. Its `next` is the move to make: a command to
   run, a question to ask, or a reference to follow.
5. Keep the host's task list (TaskCreate, then TaskUpdate as steps finish) as `state.tracker`
   says, as [the checklist](../analytics-build/references/setup/checklist.md) does with `--flow demo`.
   Never count the steps aloud.

The order below is the usual one, not a rule; [the tour rules](references/tour.md) say what to
say at each moment, the words for what gets built, and never to name a person. A failure at
any step follows [when something does not go to plan](../analytics-build/references/setup/save.md):
what happened, that nothing is lost, and the one way forward.

## Gates

- An accuracy check comes after an answer, or on questions the person brought.
- A metric changes only after the person picks that change.
- Nothing goes to Atlan Trident unless they chose it.

## Stages (flow.json; `job state` decides which applies)

**Setup.** Ask `demo.setup.pick_demo`; own data hands over to `analytics-build`. Then
`demo.setup.ready_to_build`, whose text is the demo's welcome. On "Start building", create the
host's task list from `state.tracker` first, then `source add --sample <demo>`: it opens the
demo, sets up the engine runtime, reads the sources, loads and binds the data and records the
intent, in one call. An open job for the demo is resumed, never rebuilt. Its chip is `sources`.

**Scope.** Ask `demo.scope.build_from`, with one sentence on what the sources revealed.

**Build.** `metrics configure --sources <their pick>` prepares the engine's configuration. Then run
the engine as [the metrics module](../metrics-generation/references/metrics-engine.md) says,
up to its card gate, advancing the same run through all its gates, and every check on the loaded data through
[build and check](../analytics-build/references/setup/build-check.md), drawing each chip with
`milestone show`. The source choice authorizes the whole local build: no other confirmation.

**Save.** Ask `demo.save.where_to_keep` (composed from the run). Saving to Atlan Trident follows
[publication](../metrics-generation/references/metrics/publish.md).

**Ask.** Ask `demo.ask.ready` (composed from the run). Answer what they pick or type through
`analytics-ask`, its answer card first as it prints it, then `answer record --question "<it>"`
and ask `demo.ask.after_answer` in the
same turn, its text as [the tour](references/tour.md#after-the-first-answer) says. Its picks
lead to more questions, [the accuracy check](references/accuracy.md), [a dashboard](../analytics-ask/references/dashboard.md),
[a rule change](references/edit-metric.md), `analytics-build`, or the close
(`demo.wrap.close`). A typed request comes before asking again; never start a flow they did
not pick.

## Reference run

```
"Show me how it works on sample data"
→ load the toolkit · job start: setup, next demo.setup.pick_demo → ask → "Fixit & Co." → question choose
→ ask demo.setup.ready_to_build (the welcome) → "Start building" → question choose → next: source add
→ tracker · source add --sample yard → state: scope · milestone show sources
→ ask demo.scope.build_from (sources chip lines, one sentence, the question)
→ "Dashboard and past queries" → metrics configure → engine steps, each chip shown → checks
→ ask demo.save.where_to_keep → "Keep it on this machine" → question choose
→ ask demo.ask.ready → they pick a question → analytics-ask → answer record
→ ask demo.ask.after_answer → "I'm done" → demo.wrap.close
Next day, "continue": job start resumes the job and names the stage; carry on there.
```
