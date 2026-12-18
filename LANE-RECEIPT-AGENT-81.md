# LANE-RECEIPT AGENT-81

Router MCP 1, staged in densityrouter-ws0. The live lab-mcp process was left in place.

## Router

This lane used `/var/home/densify/agentic/projects/densityrouter-ws0` on local `main`. Before this lane that checkout was `90343de` (AGENT-50, 2026-12-18), one commit ahead of `origin/main`. lab-mcp already reads and writes this checkout. Older densityrouter checkouts were not used.

## Files created

- `mcp/server.py`
- `mcp/requirements.txt` (`mcp==2.3.0`)
- `mcp/README.md`
- `mcp/tests/conftest.py`
- `mcp/tests/test_lab_mcp.py`
- `ops/densityrouter-mcp.service`
- `LANE-RECEIPT-AGENT-81.md`

No existing densityrouter file was modified.

## What the staged server does

`tools/list` names these eleven, in order: `lab_status`, `ledger`, `notes_inbox`, `reconcile`, `relay_status`, `relay_to_grok`, `router_dispatch`, `router_kill`, `router_status`, `scoreboard`, `wake_grok`.

The MCP server name stays `lab-mcp`. The only path is `/k/<key>/mcp`. Argument checks, the key gate, the 30-per-minute cap, and the `relay_to_grok` cap of 6 per hour are the lab-mcp checks.

An accepted call appends one router event when `DISPATCH_STATE` is set. The actor is the admitted key id. With no key id, the actor is `duet` for the lab tools and `grokbot` for `relay_to_grok`, `relay_status`, and `notes_inbox`. The summary is the tool name. `wake_grok`, `router_dispatch`, and `relay_to_grok` keep the single event they already wrote and do not write a second one. A refusal writes no router event. A `wake_grok` call inside 60 seconds writes no second event. A call with `DISPATCH_STATE` unset does not append to the real ledger.

The unit file matches `lab-mcp.service` hardening (`NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`). `EnvironmentFile` is `%h/.config/lab-mcp/env`. `DISPATCH_STATE` is this checkout's `state` directory. `ReadWritePaths` is `%h/.local/state/lab-mcp` and `%h/agentic/projects/densityrouter-ws0/state`. The unit is not installed and was not started.

Host addresses were not copied. `LAB_MCP_INVENTORY` in the unit points at the existing densitylabs inventory. The reconcile script stays in densitylabs.

## Tests

`/var/home/densify/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests -v`

28 passed in 0.85s (pytest 9.2.0, mcp 2.3.0). All 28 names passed, including `test_allowed_key_initialize_returns_jsonrpc`, `test_tools_list_is_the_read_set`, `test_accepted_call_writes_one_event_as_the_caller`, and `test_refused_call_writes_no_router_event`.

`python3 -m unittest discover -s tests -q`

Ran 552 tests in 50.726s. OK.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings.

## Left for Jonathan

- `lab-mcp.service` is still active and enabled. It is the process listening on `127.0.0.1:8770`. It was not stopped or disabled.
- `ops/densityrouter-mcp.service` has not been installed, and nothing in this lane bound port 8770.
- `densitylabs/ops/lab-mcp/server.py` is unchanged. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`. It was not moved or deleted. The densitylabs README was not edited, so it still describes the live unit.
- No push, no feature branch, no tunnel, DNS, router, switch, or disk write. No Notes for Duet row was posted. The cut-over check (stop lab-mcp, then initialize and tools/list on 8770) has not been run.

## Git

Local `main` only. Not pushed. No feature branch.

- `90343de` was already on this checkout (AGENT-50) before this lane. `origin/main` is still there.
- `e413a4adb4394824425363e063db487751683cb9` is `AGENT-81: stage the lab MCP tools in densityrouter` (7 files).

`git status -sb` after `e413a4a` was `## main...origin/main [ahead 2]`.
