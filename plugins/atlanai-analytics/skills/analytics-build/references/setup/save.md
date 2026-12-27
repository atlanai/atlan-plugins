# Context built, then where to keep it

This moment is shared by all setup through [the presentation flow](presentation.md). The
helper composes the question from the run's own files, for a demo or for own data, so no
count is typed by hand and a demo's words never reach own data.

**Why this moment matters.** It is the finish line of the hard part, and the person should
feel they reached it. Skipping the celebration turns an achievement into a status update,
and the choice that follows into a chore.

**The celebration is the question's own text.** On current models, text written before a
tool call reaches the person as a one-line progress note, and a native question is a tool
call. A block printed before the save question is lost, however firmly it is asked for.
What the question tool is handed arrives word for word, so the whole celebration goes in
the question's text. The terminal keeps its line breaks and leading spaces, shows it with
the options' descriptions, and leaves it in the transcript after the answer.

Do not put it in an option `preview`: a preview is cut to a few lines on a short terminal,
hides the descriptions and is gone once the person answers. Write nothing before the
question: its text already says the checks are done.
Use only what the host already shows to determine availability. Never test sign-in or list
workspaces to prepare this question. For known missing tools, follow [preview and
publish](preview-publish.md#5-show-the-metrics-before-asking-where-to-publish).

**The discovery branch asks one thing first.** When the build came from discovery and no
dashboard was part of it, the question before this one is the dashboard offer: read
[it in the interview](intent.md#after-the-build-in-this-branch-only-offer-a-dashboard) and ask
it alone, in its words; this question follows its answer. Every other branch, and a demo, comes straight here.

Ask it only when the collection was exported and holds at least one metric or query. When
the export was refused or the collection is empty, there is nothing to save: say what stopped
it and the one thing that fixes it, and do not offer a destination.

When every check has run, before any save, sign-in or workspace step, run
`PROJECT question save`, adding `--data` with the demo's facts file for a demo
(the `facts` path in the toolkit's `job state`), and nothing for own data.
With `show_widget`, first draw the checks chip, `PROJECT visual context --widget` (the build's card
came at the build's end; when it did not, draw both with one call, `PROJECT visual build context
--widget`, each moment's HTML ending at its own `side view:` line). Then add `--widget` here. Ask
one native question with the `header`, the `question` text and the `options` it prints, exactly
as given. Without widgets the text says in sentences what the build card and the checks chip
would, each fact once and with no bars: what was built and in how long, what it answers from,
its validation (the result, then what each check was, one line each, only the checks that ran;
never a bare "all passed"), one metric as an example, then the side page's address and the question. No "Next:" line goes before it. Every count is true: when some did not pass their check, the text says so, and the
celebration still stands. If it answers that items still wait for their sample check, do what
it says, then run it again; never ask this question without its text.

Where there is no question tool at all, print the same lines as the last thing in the
message, then the two choices in plain words, and call no tool after it: the last message
of a turn is shown in full.

The two reasons to save are retrieval (an agent finds the metric a question needs) and
consistency (one rule, one number, for everyone). Keep both in the copy, in those plain
words. Do not oversell: say nothing about speed, accuracy scores or governance, and never
suggest the local choice is wrong; it is the right one for a quick look.

Only an explicit choice to save to Atlan starts the connection and workspace steps. With
"Keep it on this machine", skip all Atlan calls for this save, run
`PROJECT journey keep-local` and go straight to the question step ([ready](ready.md)), with no
line of your own: the ready question says where it is stored and how to reach it.
Own-data setup goes, after either choice, to [check accuracy](accuracy.md) first, which offers
the check and then opens the question step.

**Sign-in.** If sign-in is needed, ask before opening a browser. "Open Atlan sign-in to
list your workspaces? I'll ask again before sharing anything." After sign-in, name the
organization the result shows, never a guess.

**Workspace: a follow-up to "Save to Atlan Trident" only.** Ask it after the person picks
"Save to Atlan Trident" and signs in, never in the save question's card or before its answer:
until then nobody has chosen Atlan, and after "Keep it on this machine" a workspace means
nothing, so that answer never gets this question. Skip it too when the person already named a
workspace the read returns. Ask one native question, "Which workspace should hold your agent's
metrics?". List the person's own workspace first (the `user_default` one from the workspace read):

| Option | Description |
| --- | --- |
| Your personal workspace (Recommended) | After you approve, only you see the definitions and SQL. |
| `<workspace name>` | After you approve, members with access can see the definitions and SQL. |
| Keep it on this machine | Skip the upload and keep the local drafts. |

Offer at most four choices including the local option, and only workspaces the read returned. Never offer to create a workspace. With many shared workspaces, show the count and let the
person name one; do not list them all.

**Confirm the checked plan.** A workspace choice only selects the destination. Follow
the `metrics-generation` publication preview in [step 6](preview-publish.md#6-choose-the-destination-reconcile-and-publish) to show
what goes to that workspace, who can see it and what changes. Wait for approval of that
exact plan. On decline, keep the drafts here. With no answer, pause before writing.

**Saving.** After approval, saving goes in batches and can take a few minutes. Say so once, then give a
count as it goes: "Saving to your personal workspace: 12 of 19 saved." Finish with the
`saved` visual, which says what was saved and where, then this line, with no number the visual
already gives:

"Your agent's metrics are now in Atlan Trident. Ask here, or from any chat with Analytics Agent and
`<warehouse>` connected."

When the save result says they are not released yet, its second sentence is instead: "They're
saved in Atlan Trident but not yet released, so other chats can't answer from them yet."

**Proof links.** Cite the saved definitions by name. Only if the person requests links
and selects an authenticated CLI or transport for the profile lookup, follow
[definition links](../../../analytics-ask/references/definition-links.md). Otherwise
skip the profile, CLI and connection checks. Never guess an organization slug.

**Already there.** When some of the context already exists in that workspace, say how much,
where, and why that is fine: "4 of the 7 metrics were already in your workspace, so I
reused them. 3 are new."

### 6a. When something does not go to plan

Say what happened, that nothing is lost, and the one way forward. Never leave the person
at an error.

| What happened | What to say |
| --- | --- |
| A metric or query fails its check | "2 of 19 didn't pass their test, so I held them back from the save. That is normal the first time, and the other 17 are fine." Name the two only when asked. |
| Sign-in is cancelled or times out | "Sign-in didn't finish. Your agent is still on this machine. Try again, or ask it a question now." |
| Signed in, but no workspace to save to | "You're signed in, but you have no workspace yet. Your Atlan admin can add you to one. Meanwhile, your agent works here." |
| A save is refused or stops part-way | "12 of 19 saved, and nothing saved is lost. Atlan refused the other 7." Then the one reason the result gave, and whether to retry. |
| Every create is refused with "You do not have permission to perform this action", even in the person's own workspace | "Atlan refused the save, so nothing was written and your context is still here. This usually means the Metric app isn't installed in your Atlan organization yet, even though your plan includes it. An admin in your organization installs Metric from the Store in Atlan, then you can save again." Being an admin does not by itself install it. Do not say an admin must grant write access, and do not retry until it is installed. |
| Counts differ from a colleague's run | "Saved queries built from past queries can differ between builds. Compare the metrics from your dashboard's tiles instead." |
| Git, Python or `uv` is missing | Name the missing prerequisite and stop. Ask the person to resume this job when it is available. |

In every case the run can still end on the question list, answered from the context on this machine.

