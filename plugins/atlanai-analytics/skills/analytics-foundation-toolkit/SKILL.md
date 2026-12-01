---
name: analytics-foundation-toolkit
description: "Atlan Analytics: the Foundation Analytics Toolkit, the shared commands for a job's state, questions, sources, metrics and chips. Use when an Atlan Analytics skill says to run one. Not for a request on its own (analytics-demo)."
---

# Foundation Analytics Toolkit

`TOOLKIT` means `python3 "<skill-dir>/scripts/toolkit.py"`, where `<skill-dir>` is this skill's
directory. Commands are `<noun> <verb>` on the job in the working folder (`--folder`, default the
current one). `TOOLKIT --help` lists them; `TOOLKIT <noun> <verb> --help` gives their arguments.

- Run each helper command on its own and read all it returns: a script or filter of yours drops its chip.
- A result with a block (`show_first`, a card's `print`) says how to relay it in `relay`: do
  exactly that. `needs_free_text` wants one sentence of yours, like its example, passed back with
  `--free-text`.
- `next` is the move to make: a `command` to run, a `question` to get, a `skill` to load, a
  `reference` to read and follow, `wait` for their reply, or `stop`. Its `say` adds what to do there.
- When `state.tasks` is present, do it first. Never count the steps aloud.
- A `refused` result names the reason and the way forward: follow it, never work around it.
