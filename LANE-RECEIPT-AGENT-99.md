# LANE-RECEIPT AGENT-99

Router perms 5, staged in densityrouter-ws0. After the key gate, each `tools/call` resolves the key with `perms.resolve` and checks one action with `perms.check`. Local only. No unit was reloaded, stopped, or started. Port 8770 was not bound.

## Files created

- `mcp/tests/test_mcp_perms.py`
- `LANE-RECEIPT-AGENT-99.md`

## Files modified

- `mcp/server.py`
- `mcp/README.md`
- `mcp/tests/test_lab_mcp.py`

Nothing was deleted or moved. `densitylabs/ops/lab-mcp/server.py` was not opened for edit. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`.

## What changed

The key gate still admits `/k/<key>/mcp` before any set check. `initialize` and `tools/list` stop there. A `tools/call` then resolves the presented key. `auth.mode` `account-centre` uses `perms.resolve` and that file's `account_centre` map. `env` mode reads the mode-0600 `.env` beside the config.

The action map is: `lab_status` and `router_status`, `status.read`. `scoreboard`, `ledger`, `reconcile`, `relay_status`, `notes_inbox`, and `job_status`, `ledger.read`. `wake_grok`, `wake`. `router_kill`, `kill`. `relay_to_grok`, `relay`. `router_dispatch` and `dispatch_row`, `dispatch.dry`, or `dispatch.live` when `dry_run` is false. An omitted `dry_run` is dry.

A failed resolve or a failed check returns that HTTP status (401, 403, or 503; any other denial is 403) with an empty body. One audit line is written when `DISPATCH_STATE` is set. The tool function does not run, and `calls.jsonl` is not written. The audit kind is `status`. The summary is the tool name, `refused`, and the sha256 of the scrubbed arguments in eight-hex groups. When the key resolved to a set with an actor, that actor is the audit actor. A resolve denial uses actor `unknown`. A call that does not resolve a set keeps the previous actor: the key label, else the key id, else `duet` or `grokbot`.

Tool names, port 8770, `/k/<key>/mcp`, the 30-calls-a-minute cap, and the `relay_to_grok` cap of 6 an hour are unchanged. `caps.json` was not edited.

## Tests

`~/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests -q`

53 passed in 1.70s.

`python3 -m unittest discover -s tests -q`

Ran 577 tests in 52.568s. OK.

Covered in `mcp/tests/test_mcp_perms.py`: the thirteen tool names each have one action; port, path, and both caps are unchanged; `initialize` and `tools/list` do not call `perms.resolve`; a duet key calls all thirteen tools in dry mode (HTTP 200, each inner ran once, thirteen audits, actor `duet`); `router_dispatch` with `dry_run` false and a duet key is HTTP 403, actor `duet`, inner not run; `dispatch_row` with `dry_run` false and a duet key is HTTP 403, actor `duet`, inner not run; a `grok-build` key (the builder set, no `wake`) on `wake_grok` is HTTP 403, actor `grok-build`, inner not run; an admitted key that matches no set is HTTP 401, actor `unknown`, inner not run; account-centre mode maps the key id to `duet` and allows `wake_grok` with actor `duet` while the temp `.env` would have bound that same key to `grok-build`. Denial bodies are empty. The key is not in the audit line or `calls.jsonl`. Real router `GO`, `LIVE`, and `KILL` were unchanged.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings. The warnings are existing word-count notes.

The unittest run printed a `JSONDecodeError` from a lease thread in `tests/test_dispatcher.py` and still reported OK.

## Notes for Duet (not posted)

Commit: none. HEAD stays `1fd12b6deeed33313584c52c3e47dc05eadfd99b`. These edits are staged on local `main` and are not pushed.

Three refusal checks, from the pytest run above:

1. Duet key, `router_dispatch` `dry_run` false: HTTP 403, one `status` audit, actor `duet`, summary starts `router_dispatch refused`, tool not run.
2. Duet key, `dispatch_row` `dry_run` false: HTTP 403, one `status` audit, actor `duet`, summary starts `dispatch_row refused`, tool not run.
3. Builder set `grok-build`, `wake_grok`: HTTP 403, one `status` audit, actor `grok-build`, summary starts `wake_grok refused`, tool not run.

## Left for Jonathan

- No commit and no push. A commit on `main` stays behind an explicit yes. No feature branch.
- No Notes for Duet row was posted. The Scoreboard row was not claimed or edited.
- No tunnel, DNS, router, switch, or disk write. `ops/densityrouter-mcp.service` was not installed. The live lab-mcp unit was not stopped or started. This lane did not bind port 8770.
- AntForm stayed halted. Authentik and Parser Postgres were not touched. `ghost-knight-20261215` was not touched.
- The checkout `.env` and `permissions.json` were not edited. Tests used temp files.

## Git

Local `main` only. Not pushed. No feature branch. Staged, not committed.

HEAD is `1fd12b6deeed33313584c52c3e47dc05eadfd99b`.

`git status -sb`:

```
## main...origin/main [ahead 13]
A  LANE-RECEIPT-AGENT-99.md
M  mcp/README.md
M  mcp/server.py
M  mcp/tests/test_lab_mcp.py
A  mcp/tests/test_mcp_perms.py
```
