# Demo tour rules

**What the demo is for.** The person is here to understand what Atlan Analytics does by
watching it happen on a small example. Success is not that setup finished. Success is
that they can say what they built, why it matters, and that they felt it work. The blocks
printed at each moment (the welcome, the collection review and
celebration, the ready screen, the next-action choice) are the product; the commands between
them are plumbing. A run that builds everything but skips a block has failed, however clean
the build. Read every later instruction with this
in mind: when a step could be done faster by saying less, say what the person needs.

How the person feels at each point decides what to say. They arrive unsure what this is,
get anxious when something runs with no explanation, lose the thread when a result appears
with no reason to care, worry at sign-in about touching their company's data, and at the
end want to know what they made and what to do with it. Each section below answers one of
those. When in doubt, say what just happened, what it means, and what comes next.

Every chat line is written for the person, as [the conventions](../../analytics-build/references/conventions.md#words-the-person-reads)
say, and only when it adds something the screen does not show, as
[when to talk](../../analytics-build/references/setup/progress.md#when-to-talk) says.

Assume the person knows nothing: not the firm, the data, what Atlan does, or why they will
sign in. The demo is about one experience: watching existing sources become context. The
context is made of metrics, each explained in plain words when it first appears. Before anything runs, they know what will happen, why,
and what they will do. The moment files supply the full visible content and its delivery method. Use their
reply text or native question payload exactly as directed; never replace a moment with
a tool description or status line. This is the [presentation flow](../../analytics-build/references/setup/presentation.md) used
throughout setup.

## After an answer

With `show_widget`, the `answer` card is drawn above the "What would you like to do next?"
question, so its text is one line naming what the answer used, such as "Behind this answer:
Rework cost (metric), Rework cost by job (saved query).", not a sentence restating it. While the
context is only on this machine, leave out the Atlan proof lines and any nudge to save; once it
is saved, keep one proof line per metric and query, as
[definition links](../../analytics-ask/references/definition-links.md) says.

## Say what and why at every moment

The person should never wonder what is happening or why. Before each moment below, the Doing
and Why pair [when to talk](../../analytics-build/references/setup/progress.md#when-to-talk)
describes, in this shape:

```
**Doing:** Reading Fixit's dashboard and 110 past queries.
**Why:** They show how Fixit already measures a job, so your agent measures it the same way.
```

These lines are the model's own words, not fixed copy: write the pair in your words, in the
firm's terms, like the examples below, with counts and names from the tools. In order; the first of a
step goes under its tracker. Skip a moment that does not happen in this run. A moment that
opens with a native question (Workspace question) puts its two lines at the top of that
question's text instead of printing them before it, as plain `Doing:` and `Why:` with no `**`:
question text is shown as written, so Markdown markers show as stars. The Ready moment and
the Sources question have no pair: the ready block says it, and the Sources question keeps to
what the person can't already see.

| Moment | Doing (example) | Why (example) |
| --- | --- | --- |
| Open the demo | Setting up `<firm>`'s demo in this folder. | Its dashboard, past queries and data are files. I read them here, on your machine. |
| Read sources | Reading the dashboard's tiles and the past queries. | They show how `<firm>` already measures its work, so your agent measures it the same way. |
| Load data | Loading `<firm>`'s tables into a small database on this machine. | Each metric gets tested on these rows, so you see what it comes to. |
| Metrics found | Listing the metrics found in `<firm>`'s sources. | You see what your agent will answer from before I write notes on each one. |
| Build | Adding detailed information to each metric: what it counts and what it leaves out. | `<why build them>` |
| Check | Testing every metric and saved query on `<firm>`'s data. | A test catches one that returns nothing or looks off, before your agent answers with it. |
| Sign-in | Opening Atlan sign-in in your browser. | Atlan needs to know who you are, and which workspaces you can save to. |
| Workspace question | Asking where to save your agent's metrics. | A workspace decides who sees them. Your personal one is only yours. |
| Save | Saving your agent's metrics and saved queries to `<workspace>`. | Once saved, each metric has a page in Atlan Trident that shows how it's worked out. |

What the sources revealed goes in the sentence the Sources question asks of you. The metric
steps between Build and Check have their chips, so they get no pair.

**No named people.** Never name a person at the firm in the demo's own words: the brief,
the steps, a question or an example. Use the firm's name. A name
from the data may appear in an answer only when the person's question asks who, and never
a customer's personal details.

**Words** are the conventions' [words the person reads](../../analytics-build/references/conventions.md#words-the-person-reads):
metrics and saved queries, counted the same way every time ("Your agent answers from 7 metrics and
12 saved queries"), your agent for the whole and your context for what it answers from. Say "what
this answer is based on".
