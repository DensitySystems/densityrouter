# LANE-RECEIPT AGENT-91

Router MCP 6, staged in densityrouter-ws0. One audit line per guarded MCP call. Local only. No unit was stopped or started. Port 8770 was not bound.

## Files created

- `LANE-RECEIPT-AGENT-91.md`

## Files modified

- `mcp/server.py`
- `mcp/tests/test_lab_mcp.py`
- `mcp/tests/test_dispatch_row.py`
- `mcp/README.md`

No file was deleted or moved. `densitylabs/ops/lab-mcp/server.py` was not opened for edit.

## What changed

Every `_guard` call appends one ledger row through `ledger_io.append` when `DISPATCH_STATE` is set. The kind is `status`. The actor is the verify key label when that label is present and is not key material. Otherwise the actor is the key id, or `duet` / `grokbot` when the call has no key. The summary is the tool name, the result code (`ok`, `refused`, `error`, or `rate_limited`), and the sha256 of the scrubbed arguments. The digest is stored in eight-hex groups so `events.clean_summary` does not redact it. The ledger line has no argument values and no key material.

`calls.jsonl` is still written, one line per call, with secrets scrubbed. That file still holds the scrubbed argument values. The ledger line does not.

`wake_grok`, `router_dispatch`, `relay_to_grok`, `dispatch_row`, and `job_status` still write their own domain event in addition to this audit line. A call with `DISPATCH_STATE` unset appends no ledger line.

## Tests

`~/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests -q`

45 passed in 1.17s.

`test_each_call_appends_one_audit_line_without_raw_args` uses a temp `DISPATCH_STATE`. The first call adds one ledger line, actor `ring one`, summary starting `router_kill ok`, with neither the key id nor the key in the line. The second call adds one more line, summary starting `ledger refused`, whose digest matches the sha256 of the scrubbed arguments. The raw argument and the key are absent from that line. `calls.jsonl` has two lines and does not contain the key. A third call with `DISPATCH_STATE` unset adds no ledger line.

`python3 -m unittest discover -s tests -q`

Ran 566 tests in 52.579s. OK.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings. The warnings are existing word-count notes.

## Left for Jonathan

- The live lab-mcp unit was not stopped or started. `ops/densityrouter-mcp.service` was not installed. This lane did not bind port 8770.
- `densitylabs/ops/lab-mcp/server.py` is unchanged. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`. It was not moved or deleted.
- No push, no feature branch, no tunnel, DNS, router, switch, or disk write. No Notes for Duet row was posted. The Scoreboard row was not claimed or edited.
- AntForm stayed halted. Authentik and Parser Postgres were not touched. `ghost-knight-20261215` was not touched.
- The live swap stays behind an explicit yes.

## Git

Local `main` only. Not pushed. No feature branch. These edits are uncommitted.

HEAD is `87c1e663a2cfada4b800d41818301c88a174ed56`.

`git status -sb`:

```
## main...origin/main [ahead 10]
 M mcp/README.md
 M mcp/server.py
 M mcp/tests/test_dispatch_row.py
 M mcp/tests/test_lab_mcp.py
?? LANE-RECEIPT-AGENT-91.md
```
