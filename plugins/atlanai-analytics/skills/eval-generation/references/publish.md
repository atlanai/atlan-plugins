# Publish an eval set to Atlan Trident

Use only after the person approves the specific preview in the calling skill. A workspace
choice before disclosure, a past save or opening a preview grants no write permission.
Match the requested workspace, audience, question count, fields and runs to that approval.
For questions alone use `--dataset-only`. Never add scores or answers. For a check include
only the approved runs. Keep local work local on decline. Stop before sending any changed
scope and ask again with the revised preview. An unchanged retry needs no new approval.

Each `EVAL publish` prints the next `step` and its `calls`, each a `{tool, arguments}` pair.
Send every call in order with that exact name and arguments (in search mode, through
`mcp__call_write_tool` with the session id beside them). Then run `EVAL publish-ack
--variant baseline --step <step> --ids <id,id,...>` with the ids the calls returned, in item
order: do not retype the responses into a file. A step its caller says to acknowledge with the
tool result instead saves that result as one JSON list in `<dir>/hillclimb/<variant>/publish-<step>.json`
with the Write tool and passes it with `--responses`.
Repeat until `publish` prints `"step": "done"`.

- A failed item comes back under `failed` with Atlan Trident's message; the next `publish`
  resends only those. Review any changed field with the person first, and after three failures of one item, stop and report it.
- A `conflict` on the scorer or dataset means one by that name already lives in the workspace:
  list that kind with `registry__list_artifacts`, save the listing, and run
  `publish-ack --reconcile`, so the set reuses it rather than making a second one.
- A lost result blocks `publish`. For `scorer` and `dataset`, run `publish --resend` and send the
  same calls: their idempotency keys return what already landed. For `records`, list
  `dataset_record` in the workspace with `registry__list_artifacts`, save the listing and run
  `publish-ack --reconcile`. Never resend a batch blindly.
