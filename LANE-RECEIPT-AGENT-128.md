# LANE-RECEIPT AGENT-128

P0 standup of densityrouter on the settled host. Local branch `agent-128-standup` only. No push. No live unit was stopped, started, or swapped. `lab-mcp.service` was not retired. Port 8770 was not bound.

Credit for the lane router: **Federalist Patriot**.

## Host decision

Settled by Duet. This lane did not re-pick.

Current host: **ws0, the desk.** Checkout `densityrouter-ws0`, where the ledger and the panel already run. Duet reaches the lab through lab-mcp on that desk. The spare MCP hub box was not chosen. Nothing else was clearly better for today.

Home after Spine r7.6: **the Spine, at step 10**, class R, state in CNPG. Synapse, Densityrouter, and the mail path are restored from ws1's backup and checked at that step. The move off ws0 is part of step 10. No reason to differ from the sheet. The sheet line that still says the service is on ws1 is the known stale line. This lane does not edit the sheet.

## What was stood up

Merged `har-61-federalist-patriot` into `agent-128-standup`. The merge was clean. `dispatcher.py` kept both the Wave-2 `code_edit` skip for `grokbot` and the Federalist Patriot `lane-decide` dry-run.

The lane router decides a landing. It does not dispatch, send, post, or pay. A default call writes nothing.

Brought across from `63eeed7` and `e42a6fd`:

- `lane_router.py`
- `lane-map.example.json`
- `tests/test_lane_router.py`
- `docs/FEDERALIST-PATRIOT-ROUTER-INTEGRATION.md`
- `HAR-61-RECEIPT.md`
- `lane-decide` in `dispatcher.py`
- `GET /lanes`, `GET /api/lanes`, and `POST /api/lanes/preview` in `panel.py` and `panel.html`

Already on this branch, and still present: AGENT-50 Notion projection (`project.py`, `90343de`), AGENT-81 staged lab MCP tools (`mcp/`, `ops/densityrouter-mcp.service`, `e413a4a`, `b4142e8`), AGENT-82 `dispatch_row` and `job_status`, AGENT-93 cut-over check, and Wave-2 receipts through agent-92 (`924d7b1`).

`densitylabs/ops/lab-mcp/server.py` was not opened for edit. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`.

## Files in this commit

- `LANE-RECEIPT-AGENT-128.md`

The merge commit before this receipt already added the lane-router files. Nothing was deleted or moved to an archive. No secret, key, or address is in this receipt.

A gitignored `densityrouter.config` sits in this worktree, mode `0600`, copied from `densityrouter.config.example`. It is not the ws0 config and it is not committed. The MCP tests spawn `dispatcher.py` through a transient user unit that does not receive `DENSITYROUTER_CONFIG`, so the child needs a config file beside the code. Without that local copy the MCP suite exited 9 (`ConfigMissing`).

## Tests

`python3 -m unittest discover -s tests -q`

Ran 587 tests in 52.828s. OK. That includes `tests/test_lane_router.py`. Resource warnings are the pre-existing unclosed-file and `forkpty` notes.

`~/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests -q --tb=line`

45 passed in 1.03s. The suite does not bind port 8770.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings. The warnings are existing word-count notes.

## Dry-run

Temp `DISPATCH_STATE` only. The live ledger was not opened. The panel listen was an ephemeral port, not 8941.

Ledger: one `note` row, run id `agent-128-dry`, actor `dry-run`. `events.verify_chain()` returned true. `ledger_io.read_events()` returned that one row. `GET /api/events` on the ephemeral panel returned the same run id and kind.

Panel: `GET /api/lanes` returned credit `Federalist Patriot` and canary `HEALTHY`. `GET /lanes` included Control Map, Route Simulator, Escalation and Stop-Review, Health and Audit, and Federalist Patriot. `POST /api/lanes/preview` for type `research` and id `agent-128` returned landing `take`, worker `agy-gemini`. A second `GET /api/lanes` still had an empty queue.

`lane-decide` (exit 0):

```bash
python3 dispatcher.py lane-decide --map lane-map.example.json --type research --id agent-128-preview
```

Landing `take`, lane `research`, worker `agy-gemini`, reason `top score`. Canary on the shipped map: `HEALTHY`, 8 passed of 8.

Read-only unit check after the tests: `densityrouter-panel.service`, `densityrouter-panel-core-a.service`, and `lab-mcp.service` were still active. `densityrouter-ws0` `main` was still `924d7b1`. This lane did not run git commands in that checkout.

## Held for Jonathan

These stay behind an explicit yes. This lane did not run them.

1. Notes for Duet. Post the block below to the Notes for Duet collection, From = Grok Build. Do not post from this seat.
2. Merge. Wave-2 is committing on `densityrouter-ws0` `main`. Do not merge `agent-128-standup` into that checkout until Wave-2 is quiet.
3. Push. Do not push `main` or `agent-128-standup`.
4. Live MCP swap. Do not install `ops/densityrouter-mcp.service`. Do not stop `lab-mcp.service`. The cut-over check in `ops/mcp-cutover-check.py` still requires the eleven tool names. The staged server lists thirteen (`dispatch_row` and `job_status` are the extra two). A check against that process would exit 1. Widening the check is a separate decision, already noted on AGENT-93. The later swap order is the comment block at the top of `ops/mcp-cutover-check.py`. This script does not perform it.
5. Host move. The Spine at step 10 is the home after r7.6. This lane does not move the service.

## Git

Local branch `agent-128-standup` only. Not pushed.

- Standup tip before the merge: `924d7b169d89a3a1ede7c7539b475b1cb39124db`
- Federalist Patriot implementation: `63eeed7abf4a9b0fbf9cbee6a379086160eddd53`
- Federalist Patriot receipt: `e42a6fd6e4e1d70ccbf904c2ad57520534dd8c22`
- Merge: `d47963bd5d618e86875b0e454792d8241bde7d4a`
- Receipt: `932b1b64d1320a2c743df08e05a95e9be6f99dae`

`densityrouter-ws0` `main` was not moved.

## Notes for Duet

```
AGENT-128 (Grok Build). Current host is ws0, the desk (densityrouter-ws0): the ledger and panel already run there, and Duet reaches the lab through lab-mcp on that desk. Home after Spine r7.6 is the Spine at step 10, class R, state in CNPG. The move is part of step 10. The sheet was not changed.

Stood up on local branch agent-128-standup. Merged the Federalist Patriot decide-only lane router (63eeed7, e42a6fd) onto the AGENT-50, AGENT-81, and Wave-2 line. Merge d47963bd5d618e86875b0e454792d8241bde7d4a. Receipt 932b1b64d1320a2c743df08e05a95e9be6f99dae. The router picks a landing and does not dispatch, send, post, or pay.

Checked: unittest 587 OK in 52.828s. MCP pytest 45 passed. Ledger verify true on a temp day file. Ephemeral panel answered /api/events, /lanes, /api/lanes (canary HEALTHY), and /api/lanes/preview (take, agy-gemini). lane-decide exit 0, same landing. Canary 8/8. lab-mcp.service still active. Its server file hash is unchanged. No push. No unit swap. No host move.
```
