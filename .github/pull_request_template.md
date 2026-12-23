## What changed

<!-- What this pull request changes, and why. Link an issue if there is one. -->

## What changes for users

<!-- The behavior a user of the plugin will notice. Write "None" for
     a change to tests, tools or docs only. -->

## How it was tested

<!-- The checks you ran, and the hosts you tried it in (Claude Code, Codex, Cursor, VS Code). -->

- [ ] `make check` passes
- [ ] `make validate` passes, or the change touches no manifest, skill or command
- [ ] Generated files come from `make build`, not hand edits
- [ ] No version edited, or a major one (AGENTS.md, "Choosing patch, minor or major"); `release: minor` added if it needs a minor release (`release: patch` spells out the default)
- [ ] Analytics plugin changes work with the engine pinned on main until the release pull request merges
- [ ] User-facing text follows the Voice section of AGENTS.md
- [ ] No tokens, tenant names, internal hosts or customer data in the diff, the description or
      any screenshot
