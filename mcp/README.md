# densityrouter-mcp

Staged successor of lab-mcp. This process serves the same tools on `127.0.0.1:8770`. The only MCP path is `/k/<key>/mcp`. The MCP server name stays `lab-mcp`.

The unit file is `ops/densityrouter-mcp.service`. It is not installed. `lab-mcp.service` remains the process on port 8770 until Jonathan cuts over. The env file path is unchanged: `~/.config/lab-mcp/env`. `DISPATCH_STATE` in the unit is this checkout's `state` directory, which is where router events are appended.

## Tools

`tools/list` names these thirteen:

`lab_status`, `scoreboard`, `router_status`, `ledger`, `reconcile`, `wake_grok`, `router_kill`, `router_dispatch`, `relay_to_grok`, `relay_status`, `notes_inbox`, `dispatch_row`, `job_status`.

No argument is a command, a path, or an instruction. Arguments are checked against a fixed pattern or enum and refused otherwise. The server caps itself at 30 calls a minute. `relay_to_grok` is also capped at 6 calls an hour.

After the key gate admits the key, each `tools/call` resolves it with `perms.resolve` and checks one action with `perms.check`. `auth.mode` `account-centre` uses that resolver, including its set map. `initialize` and `tools/list` stay on the key gate only. The map is: `lab_status` and `router_status`, `status.read`; `scoreboard`, `ledger`, `reconcile`, `relay_status`, `notes_inbox`, and `job_status`, `ledger.read`; `wake_grok`, `wake`; `router_kill`, `kill`; `relay_to_grok`, `relay`; `router_dispatch` and `dispatch_row`, `dispatch.dry`, or `dispatch.live` when `dry_run` is false. A denial is HTTP 403 with an empty body, one audit line, and the tool does not run. Tool names, port 8770, `/k/<key>/mcp`, and the call caps stay as they are.

Every guarded call appends one audit event when `DISPATCH_STATE` is set. The kind is `status`. When the key resolved to a set with an actor, that actor is the audit actor. A resolve denial uses actor `unknown`. With no resolved set, the actor is the key label when verify returned one, otherwise the key id. With no key, the actor is `duet`, or `grokbot` for `relay_to_grok`, `relay_status`, and `notes_inbox`. The summary is the tool name, the result code (`ok`, `refused`, `error`, or `rate_limited`), and the sha256 of the scrubbed arguments. The digest is written in eight-hex groups so the ledger redaction pass keeps it. The line has no argument values and no key material. `calls.jsonl` is still written for a call that runs, with secrets scrubbed. A 403 does not write `calls.jsonl`. `wake_grok`, `router_dispatch`, `relay_to_grok`, `dispatch_row`, and `job_status` still write their own domain event as well. A second `wake_grok` inside 60 seconds writes no second domain event. A call with `DISPATCH_STATE` unset appends no ledger line.

`relay_to_grok` still accepts only `dry_run` true, and only for a sha that is already on the GO ledger. `scoreboard`, `ledger`, `relay_status`, and `notes_inbox` mark their bodies `untrusted: true`. Page text and harness text come back as data. They are not executed, and they are not copied into the audit summary.

`dispatch_row(run_id, dry_run)` takes `run-[a-z0-9-]{8,64}` and then only `run-` plus 16 hex. `dry_run` true is the only mode. The row task must start with `[Grok]` and Status must be `Ready`. The packet is built with `packet.build_packet` (no interpreter line; a missing run id is minted as `run-` plus 16 hex). KILL writes one `block` and does not spawn. A packet that is not already on the GO ledger is refused before the claim. The claim sets Claimed by to `grokbot` and appends one `claim` event, actor `grokbot`, with that run id. The dispatch argv is the `router_dispatch` dry-run argv with `--actor grokbot`. A harness that does not answer is one `error` event, summary `harness did not answer`, and is not retried. Nothing is written unless `DISPATCH_STATE` is set.

`job_status(run_id)` returns that row's Status and Last update plus the run's ledger events. On `done` or `block`, or a row Status of Done or Blocked, it writes one Notes for Duet page, From `grokbot`, with the run id and the commit or the reason. A second call does not write a second page.

The host inventory is not copied into this tree. `LAB_MCP_INVENTORY` points at the densitylabs inventory. The reconcile script stays in densitylabs and is selected with `RECONCILE_SCRIPT` when set.

## Tests

From this repo, with the lab-mcp virtualenv (mcp 2.3.0):

```sh
~/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests
```

The suite does not call the live verify route and does not bind port 8770.
