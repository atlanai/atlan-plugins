# Automatic skill checks in Codex

Never offer these in Codex, and never add anything to the user's global instructions. Once the
plugin's hooks are trusted (`/hooks`), each session starts with a line about their notes in Atlan,
and a skill still loads when a task calls for it.

**When the user asks for a check at the start of each task,** do it for this conversation, by the
rules atlan-use-skill has for automatic checks. For every session, give them the block
below to paste into their own Codex instructions, and say that it uses only active, scanned skills
and still asks before any credential use or irreversible step.

**When the user asks to stop,** the block is in `AGENTS.override.md` or `AGENTS.md` in the Codex home
folder (`$CODEX_HOME`, by default `~/.codex`), where an earlier version of this plugin could add it
after a yes. Remove the `atlanai:skill-checks` markers and what is between them, under either heading
(`## Atlan Trident skills` or the earlier `## Atlan registry skills`), and nothing else. Without a
shell, tell them which lines to delete.

```markdown
<!-- atlanai:skill-checks:start -->
## Atlan Trident skills

At the start of each task, check whether my organization has a skill for it in Atlan Trident,
with the atlan-use-skill skill. Use a single clear match without asking and name it in one
line. Ask me when more than one fits, and say nothing when none does. Skip quick questions and
tasks a skill installed here already covers.
<!-- atlanai:skill-checks:end -->
```
