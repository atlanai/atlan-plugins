---
name: analytics-foundation-toolkit
description: "Atlan Analytics: the Foundation Analytics Toolkit, the shared commands for a job's state, questions, sources, metrics and chips. Use when an Atlan Analytics skill says to run one. Not for a request on its own (analytics-demo)."
---

# Foundation Analytics Toolkit

`TOOLKIT` means `python3 "<skill-dir>/scripts/toolkit.py"`, where `<skill-dir>` is this skill's
directory. Commands are `<noun> <verb>`, each acting on the job in the working folder
(`--folder`, default the current one). `TOOLKIT <noun> <verb> --help` gives a command's arguments.

| Command | Does |
| --- | --- |
| `job start --flow <file> [--samples <dir>]` | Starts or resumes the job a skill's `flow.json` describes |
| `job state` | Stage, what is still open, the next question, due chips, the task list |
| `job tasks --kept yes\|no` | Records whether this session keeps the task list `state.tasks` asks for |
| `question get <id> [--free-text <sentence>]` | The question's card: options with the default first, `plain` lines |
| `question choose <option-id>` | Records the pick; returns where it leads as `next` |
| `source samples` / `source add --sample <id>` | The samples on offer; loads one and reads it |
| `metrics configure --sources <choice>` | The metrics engine's configuration for the chosen sources |
| `milestone show [kind]` | The chip or card that is due |
| `answer record --question <text>` | Records an answered question |

- Run each command on its own and read all it returns; every result ends with `state`.
- Print a result's `show_first`, and a card's `plain` where there is no question tool, exactly as
  it comes. Write nothing before a chip, and nothing between it and the question that follows.
- When `state.tasks` is present, do what it says before anything else.
- A `refused` result names the reason and the way forward: follow it, never work around it.
