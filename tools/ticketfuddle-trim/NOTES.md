# Ticketfuddle at quarter size

This branch is `backup/ticketfuddle-demo` (main at cd88add, Analytics Agent 1.2.10) with the
Ticketfuddle demo data cut to about a quarter of its orders, so it fits the Claude plugin
directory limits (every file under 256 KiB). It is a starting point for adding the demo back,
not a finished change.

- Made with `trim_box_office.py WHOLE_DIR OUT_DIR 0.25 6`, run on the full data joined from
  `backup/ticketfuddle-demo`. It keeps every event, every story the data tells (the bot ring,
  closed accounts, refunds, resale) and every reference whole.
- Rows: 1,605 orders, 3,834 tickets, 126 refunds, 2,409 gate scans; 163 past query runs of the
  same 75 queries. The welcome text in `demo.json` carries these counts.
- `tickets.csv` is split into two byte pieces (`.part1`, `.part2`), as the demo loader expects.
- Checked on Dec 15, 2026 in a sandbox: the demo set up and built from this data, and the
  8 check questions in `evals/demo-check.jsonl` still answer.

Not done here: the repo tests that pin the full data's counts, the version bump, and a live
demo run. Run `make check` and fix what it reports before opening a pull request.
