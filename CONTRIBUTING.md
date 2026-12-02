# Contributing

Thanks for helping improve the Atlan plugins. This repository holds plugin content (Markdown
skills, commands and agents, and the manifests that describe them) plus the standard library
Python tools that build and check it. There is no service code here.

[AGENTS.md](AGENTS.md) is the full rulebook: the layout, what is generated,
environments and releases. Coding agents read it too. This page covers what you need to send a
first pull request.

## Ways to help

- **Report a bug.** Open an [issue](https://github.com/atlanai/atlan-plugins/issues/new/choose)
  with the host you use (Claude Code, Codex, Cursor, VS Code), the plugin version, the prompt
  you gave and what happened. Leave out tokens, session ids from private workspaces and any
  customer data.
- **Suggest a skill or an improvement.** Open a feature request and describe the task you
  wanted your agent to do.
- **Send a fix.** Small, focused pull requests are easiest to review. For a new skill or a new
  plugin, open an issue first so we can agree on the shape.

Security problems go through [SECURITY.md](SECURITY.md), not public issues.

## Set up

You need Python 3.11 or newer and `make`. Nothing else is needed for the main checks.

```
git clone https://github.com/atlanai/atlan-plugins
cd atlan-plugins
make check
```

`make check` verifies that the generated files match `plugin.toml`, lints every skill and
command, and runs the unit tests in `tools/tests/`.

`make validate` runs `claude plugin validate --strict` on the marketplace and every plugin. It
needs the [Claude Code CLI](https://code.claude.com) (`npm install --global
@anthropic-ai/claude-code`). CI runs both on every pull request.

To try your change in a host, add your checkout as a local marketplace. In Claude Code:

```
/plugin marketplace add ./path/to/atlan-plugins
/plugin install atlanai@atlan
```

## Making a change

| To change | Edit | Then run |
|---|---|---|
| A plugin's name, version, description, prompts or a skill's card | `plugin.toml` | `make build` |
| A skill this repository owns | `plugins/<plugin>/skills/<name>/` | `make check` |
| The core plugin's README | `plugins/atlanai/README.md` | `make check` |
| An add-on's README or manifests | `[[addons]]` in `plugin.toml` | `make build` |

The rules that catch people out:

- **Never hand-edit a generated file.** The marketplace JSON, every plugin manifest, each
  skill's `agents/openai.yaml`, the add-on READMEs and the copies of `LICENSE` and the logo in
  each plugin folder come from `plugin.toml` and the root files. CI fails on drift.
- **Keep plugins portable.** No hooks, no `bin/`, no symlinks, no submodules, no paths outside
  a plugin's folder, and no secrets.
- **Plugin names (`atlanai`, `atlanai-analytics`) and the `atlan` server key do not change.**
  People have them installed.
- **A new skill** is named `atlan-<task>`, does one task, and has a description that says when
  to use it. Keep `SKILL.md` under 500 lines and move detail into `references/`. Add its
  `[skills.<name>]` entry to `plugin.toml`.

## Designing a skill

The analytics plugin's demo (`plugins/atlanai-analytics/skills/analytics-demo/`) and the toolkit it
runs on (`skills/analytics-foundation-toolkit/`) are the worked example for these.

| Principle | Example | Why |
|---|---|---|
| A skill orchestrates; tools do the work. Its `SKILL.md` holds the goal, a few principles and how to read state and act. | The demo's `SKILL.md` is 32 lines: start the job, then do what each result's `next` says until it says `stop`. | Procedure written as prose gets followed loosely; procedure in a tool runs the same way every time. |
| Stages are data, not prose. | `flow.json` holds stages, conditions (`step:`, `picked:`, `job:`), questions and where each option leads, checked against `schemas/flow.schema.json`. | An order fixed in prose can't be checked; data can be validated and tested. |
| Extend with data and tools, not paragraphs. | A question that takes the person's own words declares `typed` in `flow.json`; `question choose --typed` records them. | A new paragraph is one more rule to forget; a new field is enforced by code. |
| Say a rule when it applies. Results carry `next` (the move to make) and `relay` (how to show a block). | With the print rule only in `SKILL.md`, 0 of 6 cards reached the person unchanged in a test run; with `relay` on each result, 5 of 6. | A rule read once at the start doesn't hold across a long session. |
| Questions and UI elements (chips, cards) have fixed wording, from tools. Everything else is the model's own words. | The picker, the welcome and each chip come from the toolkit; the Doing/Why lines in `tour.md` are examples, not copy. | People see the same choices the tool accepts; the rest can adapt to the moment. |
| Enforce in the tools: refuse with the reason and the way forward. | `source add` before "Start building" returns `refused` naming the pick it needs; an option the question doesn't offer is refused. | Add-ons run no hooks, and a refusal is a gate the model can't talk past. |
| Skills depend on each other by name and command, never by file path. Shared code lives in one skill. | The demo names `analytics-foundation-toolkit` and its commands; only the toolkit's own `SKILL.md` names its script. | A path into another skill's folder breaks when either moves, and when a skill is copied on its own. |
| Fail loudly. | An unknown condition in `flow.json` is named when the flow loads; a state read that fails comes back as a warning. | A silent default hides the bug until a person hits it. |

## Writing an eval

Single-prompt cases live in `evals/<plugin>/cases/` and run with `claude plugin eval`. A journey
across several turns or sessions is a scenario in `evals/atlan-analytics/scenarios/`, with its own
runner and grader, and the failures it guards against in `failures.yaml`.

| Principle | Example | Why |
|---|---|---|
| Start from the job. A scenario is an intent and the person's picks, run to an outcome. | `demo-ticketfuddle-resume`: a demo built from its dashboard, kept on this machine, resumed in a new session, then a typed question. | Grading the path the person takes catches what a single-step case can't, like a rebuild on resume. |
| Use the cheapest check that decides. Code first; an AI judge only for what code can't decide, reported only until it agrees with people. | Every gate in `grade.py` is code; the explanation judge never gates. | A judge's verdict varies run to run; code doesn't. |
| Each gate earns its place: it names the failure or design rule it guards. | Every check in `grade.py` lists `guards`, resolved in `failures.yaml`; a unit test fails on a gate that guards nothing. | Gates added for their own sake cost review time and hide the ones that matter. One check per failure, not one per option. |
| A check must be able to fail. With nothing to look at, it fails. | A run with no answer turn fails `answer-from-a-query`; `tools/tests/test_scenario_grader.py` builds each known failure from its evidence and asserts its check fails, for the expected reason. | A check that passes on an empty run proves nothing. |
| Past failures are part of the eval, with their source and evidence. | `failures.yaml` lists 19 failures from Slack, pull requests and earlier runs: the lines the person saw, quoted from the run where we kept it, rebuilt from the report otherwise and marked so. | A failure that happened once comes back; the eval should know it by name. |
| Grade what the person saw. | Every message in a turn, and every question put through a question tool, not only the last message. | The last message alone missed a chip printed earlier in the turn. |
| Compare before and after the same way: one runner, one scenario, several runs per arm. Explain each difference to its cause. | Two runs per arm; the refactor's shorter build traced to an idle 181-second wait it no longer makes. | One run per arm is inside the noise, and a faster run can mean skipped work. |

Evidence is a few quoted lines, never a whole transcript: no tokens, private paths, customer data
or the answers a sample is built to test.

## Pull requests

1. Fork the repository and branch from `main`.
2. Make the change and run `make check` (and `make validate` if you changed a manifest, a
   skill or a command).
3. If the change reaches users, bump the plugin's `version` in `plugin.toml`, run
   `make build`, and say what changes for users in the pull request's description.
4. Open the pull request and fill in the template. Say which hosts you tried it in.

A maintainer reviews every pull request. By contributing, you agree that your contribution is
licensed under the [Apache-2.0 license](LICENSE).

## Code of conduct

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).
