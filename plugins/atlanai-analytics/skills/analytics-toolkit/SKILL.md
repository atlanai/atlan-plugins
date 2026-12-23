---
name: analytics-toolkit
description: "Analytics Agent: the Analytics Toolkit, the shared commands for a job's state, questions, sources, metrics and chips. Use when an Analytics Agent skill says to run one. Not for a request on its own (analytics-demo)."
user-invocable: false
---

# Analytics Toolkit

`TOOLKIT` means `python3 "<skill-dir>/scripts/toolkit.py"`, where `<skill-dir>` is this skill's
directory. Commands are `<noun> <verb>` on the job in the working folder (`--folder`, default the
current one). `TOOLKIT --help` lists them; `TOOLKIT <noun> <verb> --help` gives their arguments. Every result names `toolkit`, the exact command to run the next one with: use it as written. Run each command as written, the whole command in the call itself, never kept in a shell variable.

- On Windows or when `python3` cannot run the helper, replace `python3` with
  `uv run --no-project --no-config --offline --no-python-downloads --python ">=3.11,<3.14"`.
- If `uv` is missing, tell the person to make it available on `PATH` and stop.
- For missing Python or packages, say what task needs the tools. Ask the person to type
  `/analytics-agent:setup` without arguments or select setup in their host. Stop.
  Never start setup for them.
  Normal commands use cached packages offline. Resume the saved step after preparation.
- Run each helper command on its own and read all it returns: a script or filter of yours drops its chip.
- A result with a block (`show_first`, a card's `print`) says how to relay it in `relay`: do
  exactly that. `needs_free_text` wants one sentence of yours, like its example, passed back with
  `--free-text`.
- Pass every text you write or copy (`--free-text`, `--typed`, `--question`) as `-` with the text on stdin, in a
  quoted heredoc (`--typed - <<'EOF'`, the text, `EOF`): in double quotes the shell drops a `$` figure.
  PowerShell has no heredoc: there run `$OutputEncoding = [Text.UTF8Encoding]::new()` and pipe a literal
  here-string (`@'`, the text, `'@ | <command> --typed -`, each on its own line) in the same call.
- `next` is the move to make: a `command` to run, a `question` to get, a `skill` to load, a
  `reference` to read and follow, `wait` for their reply, or `stop`. Its `say` adds what to do there, and its `then`
  where the flow goes after it.
- A reply off the open card (a question it does not take, a request, a change) is a detour: `question aside <card> --typed -` with their words on stdin,
  handle it, then go back to the card its `next` names.
- Never count the task list's steps aloud.
- A `refused` result names the reason and the way forward: follow it, never work around it.

How every Analytics Agent skill speaks to the person:

- Ask the next question; never announce it ("Next I'm asking what to build your agent from").
- Speak at cards, not between steps. Your own words appear only in a card's one declared sentence and, when the host asks what you're doing, one line: what's done and what's next, in the firm's terms. Between steps say nothing about the work: no file, folder, repair, re-check, route, engine, gate, helper, batch, compiler, subagent, prompt, card, judge or verdict, no note to yourself about a command's output, and never that you'll carry on. Exceptions are an aside's answer, the one line that says helper agents are starting where no card said so, and the consent questions below.
- Before new connections, sign-in or sharing, follow the relevant skill's consent rules even
  between cards. Show the destination, audience and data in the approval question itself.
  If the card omits required details, ask directly. Wait for an explicit reply before continuing.
- Speak in the firm's terms: the business whose data it is, a demo's made-up firm or their own.
- Never name a person at the firm in your own words; use the firm's name. A name from the data appears in an
  answer only when the question asks who, and never a customer's personal details (the facts' `privacy`).
- Say "metrics and saved queries", counted the same way every time ("Your agent answers from 7 metrics and 12
  saved queries"), "your agent" for the whole, "your context" for what it answers from, and "what this answer is
  based on".
