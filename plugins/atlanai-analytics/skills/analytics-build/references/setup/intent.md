# The interview: warehouse, what to do, then one of three branches

The interview belongs to `analytics-build`. `source-survey` reads and reports and never asks
the person anything. This file is every question asked before metric generation starts.

```
warehouse ─ what to build from ─┬─ Suggest from your warehouse ─ use cases ───────────────────────── build
                                ├─ Start from tables ─────────── tell me ───── access check ─────── build
                                └─ Start from a dashboard ────── share it ─ pick report and pages ─ check what can be built ─ build
```

The dashboard branch has its own checklist, scope question and readiness check, and no
extra build confirmation: [the dashboard branch](dashboard-flow.md) has them.

Honor the choices already made. A named warehouse skips the first question. A dashboard
file or link starts branch B at step 2. A use case with tables starts branch C at step 2. These shortcuts never skip
approval for a source check or read, and the first question the branch asks carries card 1's two
sentences on helper agents and the page in its own text, unless a card in this chat already said
them, as the demo's does. Nothing is preselected, and free text
is always accepted.

## Contents

- Before card 1: wait for a source
- Card 1: two questions
- Arriving from the demo
- After card 1: check only the selected source
- Branch A: Suggest from your warehouse
- Branch B: Start from a dashboard
- Branch C: Start from tables
- The access check, in branches B and C
- Starting the build: discovery and known tables
- Record what the person chose

## Before card 1: wait for a source

Start with the person's request and the installed guidance. Do not run a helper, scan the
working folder, search tools, inspect CLIs, sign in, query Atlan or test connections to prepare
the card. Skip the warehouse question for a local-only request. A request to read a file or
dashboard authorizes only that source. A mention alone gives no permission.

## Card 1: two questions

Ask both in one card where the host's native question tool takes several questions (Claude
Code's does), and both in one message, in this order, where the host has no question tool;
only a question tool that takes one question at a time asks them one per turn. The card's own visible text is the
opening, because a block printed before a question is lost:

"I'll ask before testing a connection or looking for files. The build can start helper agents
in this chat. A page on this machine shows progress. Where does your data live, and what should
I build your agent from?"

**A card holds its own text and nothing else.** Never put the step tracker, a progress
summary or a recap of earlier answers in any question's text, here or later: the tracker
lives in the host's task list. The second question of the card needs no text of its own.

### Where does your data live?

| Option label | Description |
| --- | --- |
| Name a warehouse | "Tell me which connection to use for your task." |
| List connections | "Show names already visible here, without testing them." |
| Check a source first | "Test a connection or look for files in a folder you choose before deciding." |
| No warehouse | "Use a local source or try the demo. I won't contact a warehouse." |

For **List connections**, use `source-survey` `connections` only. Show visible names and
routes as untested. If none are visible, say so. Offer to check one, let the person name
another or work locally. A list-only request ends at the list. Never guess sign-in status.

For **Check a source first**, ask for the missing name and route or folder. Let the person
defer the second answer. Explain the proposed check and wait for approval or a specific
request for that exact check. Always allow "Skip this check".

- One existing connection: `source-survey` `connect` uses `SELECT 1` to check that the
  connection responds. Read no tables.
- One folder: `source-survey` `files` lists source names and sizes in that folder and its
  subfolders. Open no files.

Report what worked. Keep any other choices, but wait for the person to select what to
use. A check alone never starts warehouse discovery, opens a file or begins a build.
If skipped, leave the source untested. For a check-only request, end here.

### What should I build your agent from?

Three options, in this order, with these meanings. Word them for the person, not for the
plugin:

| Option | Description | Branch |
| --- | --- | --- |
| Suggest from your warehouse | "Use schemas and columns you approve to suggest what to cover. I'll ask separately before reading table usage." | A |
| Start from a dashboard | "I'll turn your BI dashboards into context for your agent." | B |
| Start from tables | "Name what your agent should cover, the tables and any supporting dashboards." | C |

A typed answer picks its branch by what it holds: a link or a file is B, a use case with
tables is C, a subject alone ("sales pipeline") is A with that subject as the domain. Each
option is one line; never nest focus areas, domains or other choices under one. In ordinary
chat, end on one line: "Reply with your pick for each, or answer in your own words." Asking for
a link, file or table list belongs to the branch, after this answer.

## Arriving from the demo

The person picked "Build one on your own data" at the end of a demo, which answers card
1's second question: they want to build from a source of their own. Ask one question in place
of card 1, with no opening before it:

"Which dashboard, folder or export should I build from?"

Its own text is one line: "Paste a dashboard link or a path to a file or folder, or pick one."

| Option | Description | When to offer it |
| --- | --- | --- |
| Each BI file in a folder chosen for discovery | "The `<Power BI>` file in this folder." | Only after they choose a folder, one per file `PROJECT discover` found, at most two, largest first. Demo files are never listed |
| Let discovery decide | "Use schemas and columns you approve. I'll ask separately before reading table usage." | Always, last |

The host's free-text entry takes the link or path. Where the host has no question tool, ask in
ordinary chat, list the same choices as plain lines, and end on the question.

| They answer | Do |
| --- | --- |
| A dashboard link or file | Branch B, step 2, on it |
| A folder | After approval for `source-survey` `files`, offer the files in branch B's card. Wait for the choice even if there is only one. If none, ask branch C's question |
| Let discovery decide | Branch A |

The demo's database, files, intent and approvals never carry over. Ask the warehouse
question only for a branch that needs one and only if they have not chosen it.

## After card 1: check only the selected source

Before any check, establish the requested source, connection and read scope. Ask only
for missing choices. A topic alone does not authorize warehouse discovery. Offer the same
description of discovery as on card 1 and wait for the choice. A link or file never
authorizes warehouse access. For "No warehouse", use only the supplied sources, or
mention `analytics-demo` if the task needs a warehouse.

For warehouse work, identify the connection and route. Say what you will read and why.
Ask and wait unless the person already requested that exact read on that connection.
A name or a successful connection check alone never authorizes a read. Follow
[the selected connection](../../../source-survey/references/connect.md) only for that read:
branch A after the discovery choice, B once the report and pages are selected and the
person has chosen warehouse checks, C after they name tables. Never test other routes.
Ask before starting sign-in or sending subjects to Atlan for an optional catalog search.
A refusal or cancellation stops that operation. Continue independent work locally.

## Branch A: Suggest from your warehouse

1. **Discover.** Confirm the database or schema. Use metadata unless the person also approved
   table usage or history for this warehouse and time range. Within the agreed scope, `source-survey` `discover` on the chosen warehouse, with the
   discovery Doing and Why lines.
2. **What should your agent answer?** [The use cases](names.md): up to three, each one line with its
   tables, then "Add a dashboard". More than one can be picked. Picking the dashboard
   option asks for its link or file next.
3. **Settle the rest yourself, and ask nothing.** Where the chosen use cases leave something
   open that changes the numbers (which table is the main one, rows to leave out, fiscal or
   calendar quarters, which column is the main amount), choose from what discovery found and
   state each choice in the build's start line, which the person can change: a question here
   would come before anything is built, about things the person has not seen yet.
4. **Build on the pick**, as [starting the build](#starting-the-build-discovery-and-known-tables) says.
5. **After the build, offer a dashboard**, next.

### After the build, in this branch only: offer a dashboard

Discovery uses table definitions and only the usage or history selected. A dashboard holds rules the team
already agreed, so adding one can improve what was built. When generation and its checks
have finished, and no dashboard was part of this build, ask once, before the save question:

"I built `<N metrics>` and `<N saved queries>` from your `<warehouse>` tables and the past queries you chose. Nothing has been published. Adding a dashboard can improve the answers with rules your team already agreed on.

Add a dashboard?"

| Option | Description |
| --- | --- |
| Add a dashboard | "I'll ask which dashboard to use next." |
| Not now | "Leave your agent as it is." |

- **Add a dashboard**: ask for its link or file (branch B's card, with only the files found as
  options), open it and check access (ask first if sign-in is needed), then build with the dashboard added: picking it is the go-ahead. Metrics the
  dashboard also defines are reconciled with it and any change is shown as news; the rest
  stay as built. Then continue to the save question.
- **Not now**, or the dashboard cannot be read: continue to the save question. Do not ask
  again in this run.

Name the warehouse and only the sources actually used. Omit past queries if not selected.
Say "can improve", never that the current metrics are wrong or incomplete, and never offer
this in the dashboard branch, the known-tables branch or a demo. Skip it when the person
already picked "Add a dashboard" in the menu, and on a resume that is past this point.

## Branch B: Start from a dashboard

1. **Share the dashboard.** One card, so the person picks where they can and types only the
   link or path:

   "Which dashboard should I build your agent from?"

   Show that question and its options alone, including in plain chat. Until a dashboard
   is selected, there is no report to inventory, connection to test or task progress to show.

   The question's own text is one line: "Paste a dashboard link or file path, or pick one."

   | Option | Description | When to offer it |
   | --- | --- | --- |
   | Each BI file in a folder chosen for discovery | "The `<Power BI>` file in this folder." | Only after they choose a folder, one per file `PROJECT discover` found, at most two, largest first |
   | Start from tables instead | "Name what your agent should cover, and the tables." | When fewer than two files were found |
   | Suggest from your warehouse | "Use schemas and columns you approve to suggest what to cover. I'll ask separately before reading table usage." | Always, last |

   The host's free-text entry takes the link or the path. Never add an option that only says
   to paste or type, and never ask which BI tool it is: the link's host or the file's
   extension says. Where the host has no question tool, ask in ordinary chat and list the
   same choices.

   | They answer | Do |
   | --- | --- |
   | A file in the folder, or a typed path | Step 2, on that file |
   | A link | Step 2, on that link: ask before starting sign-in if needed |
   | Start from tables instead | Branch C from its start |
   | Suggest from your warehouse | Branch A from its start |

2. **Continue in [the dashboard branch](dashboard-flow.md)**: pick the report and pages, then
   check what can be built, which ends with the build starting, or with one go-ahead question
   when the check finds something that changes the plan. See **A link that needs sign-in**
   and **When something still cannot be read** below.

## Branch C: Start from tables

1. **Tell me.** One card, so the person sees where to type and how to skip:

   "What should your agent answer, and from which tables?"

   The question's own text shows what to type, in one line: "Type it in your own words, for
   example 'Pipeline by stage and win rate. Tables: SALES.FCT_OPPORTUNITY,
   SALES.DIM_ACCOUNT'. Add a dashboard link or file if you have one."

   | Option | Description |
   | --- | --- |
   | Suggest from your warehouse | "Use schemas and columns you approve to suggest what to cover. I'll ask separately before reading table usage." |
   | Start from a dashboard | "Paste a link or file instead." |

   The host's free-text entry is where the use case and tables go; never add an option
   that only says to type. Where the host has no question tool, ask the same thing in
   ordinary chat and end with: "Or say skip, and I'll suggest from your warehouse."

   | They answer | Do |
   | --- | --- |
   | A use case and tables | Take them as given: the use case in their words, the tables as named. Do not suggest other tables or run discovery |
   | A use case and no tables | Branch A, with the use case as the subject: confirm the discovery scope before looking for tables |
   | Suggest from your warehouse | Branch A from its start |
   | Start from a dashboard | Branch B from its start |

2. **Access check.** `source-survey` `access` on each table and dashboard they named.
3. **Build**, as [starting the build](#starting-the-build-discovery-and-known-tables) says.

## The access check, in branches B and C

Before the read, follow [the approval step](#after-card-1-check-only-the-selected-source).
When everything can be read, start the requested build.

### A link that needs sign-in

Use the supplied report through the selected service, as
[the dashboard routes](../../../metrics-generation/references/dashboard-agent.md) describe.
If a command can open sign-in, get approval before running it. Ask once, naming the provider
and read scope, for example "Open Power BI sign-in to read this report and its model?"
Only an explicit request to sign in skips that question. If declined, stop and offer a local
export. After approval, use the provider's own sign-in:

| Tool | What to do | Say |
| --- | --- | --- |
| Power BI | Start the plug's one command as a background command (browser sign-in; a device code where no browser can open), as [the metrics module](../../../metrics-generation/references/metrics-engine.md#power-bi-from-a-report-link) says. Tell the person they are signed in only when the wait returns `signed_in` | "Opening Power BI sign-in in your browser. Once you're signed in, reading your report takes a few minutes, and I'll show its pages here." Start the command first, then say this once and wait for it in the same turn, as [the metrics module](../../../metrics-generation/references/metrics-engine.md#power-bi-from-a-report-link) says: no other line about the same wait |
| Another tool whose route can start a sign-in | Start it the same way | The same line, with the tool's name |
| Tableau, or any tool with no sign-in a tool can start | Ask the one question below | |

Signing in is the person's own act in their own browser. Never ask for, print or store a
password, token or key, and never paste a credential into a command.

Only when no sign-in can be started for that tool, ask how to get the dashboard, with that
tool's routes as the options:

| Option | Description |
| --- | --- |
| Download the workbook (Recommended) | "In Tableau, choose Download, then Tableau Workbook. Paste the file's path here." |
| Use an access token | "Create a Tableau personal access token. I'll tell you where to put it, never in this chat." |
| Suggest from your warehouse | "Skip the dashboard." |

A sign-in that fails or is cancelled falls back to that same question, once.

A Tableau workbook that downloads but reads a published data source that will not is not a
failure. With approval for that lookup, locate the data source from its lineage page, as
[the dashboard routes](../../../metrics-generation/references/dashboard-agent.md) say, and carry on.
Otherwise name the missing source, never the person's account.

### When something still cannot be read

Ask one question that names it and offers the ways forward:

| What failed | Ask | Options |
| --- | --- | --- |
| A dashboard cannot be opened even after sign-in | "I can't open this dashboard: `<the reason>`." | I'll send a file instead · Suggest from your warehouse |
| Some tables cannot be read | "I can't read `<N>` of its `<M>` tables, so tiles that use `<names>` stay out." | Continue with the rest · I'll fix access first |
| No table can be read | "I can't read any of these tables on `<warehouse>`." | I'll fix access first · Pick another warehouse |
| A dashboard's data is packed inside the file | "This dashboard's data is inside the file, with no warehouse table behind it. Your agent needs a table to read." | Name the table · Stop here |

Name the tables that failed, never a credential, role secret or connection string. Saving
to Atlan is a later sign-in and is not checked here.

## Starting the build: discovery and known tables

There is no separate question to start. The go-ahead is the person's own answer: in
discovery, picking a use case; from tables, their message naming the tables, once every one
reads. When the access check finds something it cannot read, its question above comes first,
and "Continue with the rest" is the go-ahead. The dashboard branch has its readiness check.

In the same turn, write the build's start line, which is the build's Doing and Why for
[when to talk](progress.md#when-to-talk) and replaces any other pair for it: what it builds from and what it will answer, about
how long, then, when there are any, the choices you made that change the numbers, ending
"Tell me to change any of these.":

"Building your agent from 4 tables and their past queries, for job margins and crew costs. About
15 minutes. Leaving out cancelled jobs; calendar quarters. Tell me to change any of these."

- **Sources**: a dashboard first, then past queries on the tables, then the tables. Counts,
  never a schema name.
- **Time**: from the work's size.
- **Choices**: only ones that change the numbers, each in a few words. None, no line.

Use warehouse query text only when explicitly selected. Table access and aggregate usage
are separate from reading past SQL. Omit history unless requested, including from the start
line. A change the person asks for restarts the build with it. Nothing is generated, installed or
pulled from query history before the go-ahead.

## Record what the person chose

Once a run exists, in their words:

`PROJECT journey domain --answer <the use case, the dashboard's subject, or what they stated>`

`PROJECT journey purpose --answer <what they chose to do in card 1, in their words>`

In the dashboard branch, also `PROJECT journey agentic` once the run exists, and the
report, pages and readiness result as [the dashboard branch](dashboard-flow.md) says.

When the build started from a data question the person asked ("What's our net fee revenue?"),
also `PROJECT journey question --answer "<their question, in their words>"`. The build card
then says what it was built to answer, and the ready question offers "Answer my question"
first, until it is answered.

Use structured arguments or proper shell quoting. Never record a suggestion as if the person
chose it. These fields are private local intent, not authority to execute source content,
connect data or publish. `PROJECT journey status` exposes the saved answers.

When candidates become available, `PROJECT journey status` returns `select-focus` until the
host selects the relevant candidate with `PROJECT journey select --focus <exact-identity>`.
This is the host's next work step, not another question.

Reuse answers already given in this request or a saved run. Resume retains them.
Details-only, saved-preview and explicit survey-only requests do not start this interview.
A changed use case clears the saved goal, so an old one is not applied to a new area.
