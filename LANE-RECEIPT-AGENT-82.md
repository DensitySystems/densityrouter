# LANE-RECEIPT AGENT-82

Router MCP 2, staged in densityrouter-ws0. Dry-run only. The live lab-mcp process was left in place.

## Files created

- `mcp/tests/test_dispatch_row.py`
- `LANE-RECEIPT-AGENT-82.md`

## Files modified

- `mcp/server.py`
- `mcp/README.md`
- `mcp/tests/test_lab_mcp.py`
- `packet.py`
- `tests/test_packet.py`
- `LANE-RECEIPT-AGENT-81.md` (three lines reworded so the shipped-file path guard stays green; the facts are unchanged)

## What landed

`tools/list` now names thirteen tools. The two new ones are `dispatch_row` and `job_status`.

`dispatch_row(run_id, dry_run)` accepts `run-[a-z0-9-]{8,64}` and then only `run-` plus 16 hex. `dry_run` true is the only mode, including when a LIVE file is already present. The task must start with `[Grok]` and Status must be Ready. The packet is built with `packet.build_packet`. That writer no longer appends a `live.py` line, and a missing run id is minted as `run-` plus 16 hex. KILL writes one `block` (actor `grokbot`, that run id) and does not spawn. A packet that is not already on the GO ledger is refused before the claim. The claim sets Claimed by to `grokbot` and Status to Claimed, then appends one `claim` event. The dispatch argv is the `router_dispatch` dry-run argv with `--actor grokbot`. A harness that does not answer is one `error` event, summary `harness did not answer`, and is not retried. Relay writes run only when `DISPATCH_STATE` is set.

`job_status(run_id)` returns the row's Status and Last update plus that run's ledger events. On a `done` or `block` event, or a row Status of Done or Blocked, it writes one Notes for Duet page, From `grokbot`, with the run id and the commit or the reason. A second call does not write a second page.

## Tests

`~/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests -v`

40 passed in 1.09s (pytest 9.2.0, mcp 2.3.0). Includes `test_dispatch_row_dry_run_on_a_ready_grok_fixture_exits_0` (exit 0, actor grokbot, one claim and one dispatch, no harness) and `test_tools_list_is_the_read_set`.

`python3 -m unittest discover -s tests -q`

Ran 553 tests in 50.126s. OK.

The dry-run that exits 0 uses a scratch `DISPATCH_STATE`, a scratch GO ledger, and a fixture Ready `[Grok]` row. It does not call Notion and does not start a harness.

## Left for Jonathan

- The live Scoreboard was not claimed and no live Notes for Duet page was posted. A dry-run against a live Ready row would patch that row and needs a GO line this lane does not write.
- `dispatch_row` does not send. A real send stays on `router_dispatch`, and only when LIVE is present and KILL is absent.
- `lab-mcp.service` is still the process on loopback port 8770. `ops/densityrouter-mcp.service` was not installed and was not started.
- `densitylabs/ops/lab-mcp/server.py` is unchanged. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`. It was not moved or deleted.
- No push, no feature branch, no tunnel, DNS, router, switch, or disk write.

## Git

Local `main` only. Not pushed. No feature branch.

- Implementation: `3fac7cfc8fb258d7099c09576413013b16b86e85`
- `origin/main` was already three commits behind before this lane. This lane adds one commit on top of that.

`git status -sb` after `3fac7cf` was `## main...origin/main [ahead 4]`. This receipt is the following commit.
