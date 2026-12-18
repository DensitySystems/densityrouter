# densityrouter-mcp

Staged successor of lab-mcp. This process serves the same tools on `127.0.0.1:8770`. The only MCP path is `/k/<key>/mcp`. The MCP server name stays `lab-mcp`.

The unit file is `ops/densityrouter-mcp.service`. It is not installed. `lab-mcp.service` remains the process on port 8770 until Jonathan cuts over. The env file path is unchanged: `~/.config/lab-mcp/env`. `DISPATCH_STATE` in the unit is this checkout's `state` directory, which is where router events are appended.

## Tools

`tools/list` names these eleven:

`lab_status`, `scoreboard`, `router_status`, `ledger`, `reconcile`, `wake_grok`, `router_kill`, `router_dispatch`, `relay_to_grok`, `relay_status`, `notes_inbox`.

No argument is a command, a path, or an instruction. Arguments are checked against a fixed pattern or enum and refused otherwise. The server caps itself at 30 calls a minute. `relay_to_grok` is also capped at 6 calls an hour.

An accepted call appends one router event. The actor is the admitted key id. When the call is in-process and no key id is set, the actor is `duet` for the lab tools and `grokbot` for `relay_to_grok`, `relay_status`, and `notes_inbox`. The summary is the tool name, or the fixed line those three tools already used. Refusals write no router event. `wake_grok` inside its 60 second window writes no second event. `wake_grok`, `router_dispatch`, and `relay_to_grok` keep their own single event and do not write a second one. Nothing is appended unless `DISPATCH_STATE` is set.

`relay_to_grok` still accepts only `dry_run` true, and only for a sha that is already on the GO ledger. `notes_inbox` still marks its body untrusted and does not execute page text.

The host inventory is not copied into this tree. `LAB_MCP_INVENTORY` points at the densitylabs inventory. The reconcile script stays in densitylabs and is selected with `RECONCILE_SCRIPT` when set.

## Tests

From this repo, with the lab-mcp virtualenv (mcp 2.3.0):

```sh
~/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests
```

The suite does not call the live verify route and does not bind port 8770.
