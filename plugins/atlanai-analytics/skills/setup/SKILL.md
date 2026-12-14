---
name: setup
description: "Guide Analytics Agent setup for a demo or your data. Use when the person selects setup to prepare local tools, check readiness or repair a missing package. Not for building an agent (analytics-build) or running a demo (analytics-demo)."
disable-model-invocation: true
user-invocable: true
---

# Set up Analytics Agent

Start only when the person types `/analytics-agent:setup` or selects this skill in their
host. Never start from a missing package, a build request or a tool result. The person
chooses a task in plain words. Never ask them to type arguments, approve a package group
or choose from helper codes. Keep codes and commands out of replies.

## 1. Find the goal

If a paused task or the person's request already answers a question, use it. Otherwise
open with one question, before calling any tool. Use a native choice card when available,
or ask in chat. Include the explanation inside the question.

"What would you like to do first? I'll check what this computer needs and ask before
downloading anything or looking at your sources."

- **Try the demo**. Build with sample data. No account needed.
- **Use my data**. Tell me about a file, dashboard or warehouse, or get help finding one.
- **Check my setup**. Check previously prepared tools on this computer without downloading anything.

Wait for the answer. If unsure, recommend the demo and wait. For the person's own data,
ask only what changes the choice of tools. A product name alone may need clarification,
such as a Power BI file or workspace, or an existing warehouse connection or a direct
Python connection. Never ask for credentials. If they need help finding a source, offer
the optional check below first. They can skip it and describe their source instead.

## 2. Check locally

Use `python3 "<skill-dir>/scripts/prepare.py"` in this skill's directory through normal
host permissions. On Windows use `py -3.12`, `py -3.11` or the available `python` of that
version in place of `python3`. Run each command separately. If the launcher, `uv` or
Python 3.11 or 3.12 for uv is missing, name the missing prerequisite and stop. Never search other locations,
change `PATH` or install tools.

For "Check my setup" or a status request, run `python3 "<skill-dir>/scripts/prepare.py" --status`.
Report what was checked offline. Without a saved selection this checks demo tools only.
Stop. If stale or missing, offer to review their task here. Never repair on a status request.

For a task, explain why, for example "I'll check whether the sample can run locally.
I’ll remember which tools work here for future checks. Nothing downloads yet." Run `python3 "<skill-dir>/scripts/prepare.py" --check demo`
replacing `demo` with the matching internal arguments below. Use only these literal names,
never user text. Combine only requested sources. For a preview alone use `--plan` instead
of `--check`, explain the plan and stop.

| Task | Internal arguments |
|---|---|
| Either bundled demo, even with a Power BI dashboard | `demo` |
| Local evaluations on prepared inputs | `local-evals` |
| Build on personal files, Tableau, a Power BI project (.pbip), or an existing warehouse connection through the host, Atlan or a signed-in CLI profile | `duckdb` |
| Power BI file (.pbix) | `pbix` |
| Power BI workspace or link | `powerbi` |
| Direct Python connection to Databricks, Snowflake or PostgreSQL | `databricks`, `snowflake` or `postgres` respectively |
| All supported tools, only if explicitly requested | `all` |

The helper includes shared tools automatically. A plan lists requirements for the entire
task. Do not claim every package is missing or that all system requirements are met.
Never add a direct connector merely because the product is named. For a blocked result,
give the reported recovery step and stop.

## 3. Ask before downloading

- **Ready** means the local imports already work. Skip downloads and go to the finish.
- **Plan** means tools are missing. Explain what the tools enable, any system requirements
  (PostgreSQL needs libpq), and the download. Name the task. For example, "The demo needs
  tools to read the sample and check its calculations. May I use uv to download the missing
  packages from PyPI, verify their pinned versions and hashes, and cache them on this
  computer? This won't download Python or access your data." Offer **Prepare now** and
  **Skip for now**. Wait for an explicit reply to this plan, even if the person named a
  package or asked to install earlier. A source choice never approves a download.
- On decline or cancellation, stop. If the selection changes, check again and get fresh
  approval for that plan. Only after approval run
  `python3 "<skill-dir>/scripts/prepare.py" --apply demo` with exactly the checked arguments.
  Explain that setup verifies the tools offline after download. Respect network restrictions.
  On failure report the recovery step and stop. Never switch sources or expand the selection.

## 4. Finish or check a source

Say what is ready locally and give one next step. For a paused job, say how to resume it.
For a fresh demo, suggest `/analytics-agent:analytics-demo`. Do not start a demo or build.
For own data, distinguish local tools from source access. Offer one relevant check with a skip option
only if useful. Honor refusals without asking again. After a successful check, suggest
`/analytics-agent:analytics-build`. Never start the build for them.

### Optional source check

A setup choice or download approval never grants source access. Name the scope and purpose
and wait for explicit approval for that specific check. Accept a request that already
specifies the same action and scope. Skip on decline. Use the bundled `source-survey` skill
for only the approved operation, returning here with its result.

- **Connections**. Offer to list only names already visible here, marked untested.
- **Folder**. "List supported file names and sizes in <chosen folder> and its subfolders to
  find possible sources? I won't open files." Use `files` only. No default folder.
- **Warehouse**. "Test <connection> through <route> with one read-only SELECT 1 to check
  that it responds? This won't read tables or query history." Use standalone `connect`
  only for the chosen host, Atlan or signed-in CLI connection. A direct Python driver
  alone has no standalone check. Do not substitute another route. A missing route,
  sign-in requirement or failure stops the check.

Never scan other sources, read file contents or profiles, sign in, query tables, publish
or change a connection here. Report only what the result proves. No check is required to
finish package setup. If a check helped identify the source, confirm the task before step 2.

Lead with the result or question. Use plain words, one next step, under 80 words and seven lines.
