# Cowork Skill Sync

Preview. Keeps the skills you create in claude.ai and Cowork synced to your personal Atlan Trident
workspace. A daily Cowork scheduled task sends new and changed skills through the `atlanai`
plugin's connection, signed in as you. It works only in Claude: it reads the skills Claude keeps
for your account, and runs from a Cowork scheduled task.

## You need

- A Claude Team or Enterprise plan with Cowork, and Cowork in the cloud turned on, so the daily
  task runs while your computer is off.
- An Atlan Trident account, signed in through the `atlanai` plugin's connection or the Atlan
  Trident connector.

## Set it up

**An organization owner, once:**

1. Add this marketplace, `atlanai/atlan-plugins`, to the organization's plugins.
2. Install `atlanai` and `atlanai-cowork-skill-sync`, as **Installed by default** or **Required**.
3. Keep scheduled tasks on: turning off remote sessions stops them.

**Each person, once:**

1. Connect Atlan Trident in Settings, Connectors.
2. Set its tools to **Always allow**, so the daily run does not wait for an approval.
3. Run `/atlanai-cowork-skill-sync:setup` in Cowork. It shows your skills, asks which belong to
   someone else, creates the daily task `Sync skills to Atlan`, and offers a first sync.

In Claude Code, `claude plugin install atlanai-cowork-skill-sync --marketplace atlanai/atlan-plugins`
installs it with `atlanai`.

## Commands

| Command | What it does |
|---|---|
| `/atlanai-cowork-skill-sync:setup` | Creates or changes the daily task and the list of skills to leave out |
| `/atlanai-cowork-skill-sync:sync [skip=a,b] [only=a,b] [include-org-shared]` | Sends new and changed skills now; the daily task runs this. `include-org-shared` also sends skills Claude Desktop marks as shared with your organization |

## How a sync works

1. It finds your personal workspace and reads which Claude skills it already holds, with each
   one's content digest.
2. `scripts/plan.mjs` in `cowork-skill-sync-run` reads the skills Claude keeps for your account
   (`~/.claude/skills/synced/` in Cowork, Claude Desktop's skills cache when that has none),
   computes the digest Atlan Trident computes, and marks each skill to send, unchanged, left
   out, too big or invalid. A skill holding a credential file or value is invalid and never
   sent. It prints names, sizes and hashes, never a skill's text.
3. Claude sends each new or changed skill, one call each, with `extension__skill__create`:
   - the files, with each one's SHA-256, so Atlan Trident refuses a copy that differs;
   - the Claude skill id as `source_id`, so an edited skill becomes a new version of the same
     Atlan Trident skill;
   - an idempotency key, so a retry cannot save a second version.

Skills land in your personal workspace and go through its security scan and release policy.

## Limits

| Limit | Why |
|---|---|
| Text files only, up to 128 files and 256 KiB per skill | Skills with images, slides or other binaries are reported as too big |
| A colleague's shared skill syncs until you skip it | In Cowork, Claude cannot tell your skills from ones shared with you |
| A failed run shows only in the task's history | Cowork does not notify anyone |
| Each run uses some of your Claude usage | Unchanged skills are skipped before Claude reads them |

## When it goes wrong

| What you see | What to do |
|---|---|
| "Atlan Trident is not connected" | Connect it in Settings, Connectors. If it is not listed, ask your Claude admin to add it |
| The daily run did nothing | Open the task's history. A run waiting for approval means the Atlan Trident tools are not set to Always allow |
| A skill is reported as too big | Publish it from Claude Code with the `atlanai` plugin's `atlan-author-skills` skill, which takes a ZIP |
| A colleague's skill was sent | Run `/atlanai-cowork-skill-sync:setup` and add it to the skip list |

## Privacy

This plugin has no hooks and ships no executable binaries.

- **Runs:** `scripts/plan.mjs` with Node, as a command in the conversation, when a sync or setup
  starts. Nothing runs when the plugin installs.
- **Reads:** the skills Claude keeps for your account, and the names, ids and digests of the
  skills already in your personal Atlan Trident workspace.
- **Sends:** the new and changed skills' files, to your personal Atlan Trident workspace only,
  through the `atlanai` connection, signed in as you.
- **Writes:** nothing on disk. The ids and digests read from Atlan Trident reach the script on
  standard input.
- **To stop it:** delete the `Sync skills to Atlan` task in Cowork.

See Atlan's [privacy notice](https://atlan.com/privacy-policy/).

## Help

Report a problem in [Issues](https://github.com/atlanai/atlan-plugins/issues). For a
vulnerability, see [SECURITY.md](../../SECURITY.md). Licensed under [Apache-2.0](LICENSE).

## Source

The skills, commands and script in this folder are the only source. `tools/build.py` writes the
manifest from `[[addons]]` in `plugin.toml`; this README is written by hand.
