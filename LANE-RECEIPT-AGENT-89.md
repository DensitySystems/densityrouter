# LANE-RECEIPT AGENT-89

Router MCP 4, file ledger behind one read interface, staged in densityrouter-ws0. Local only.

## Files created

- `ledger_io.py`
- `tests/test_ledger_io.py`
- `LANE-RECEIPT-AGENT-89.md`

## Files modified

- `mcp/server.py`

`events.py` was not edited. Kinds are unchanged. No database client was added.

## What the interface does

`ledger_io.read_events` reads the hot day jsonl files through the day-name helper. Blank and bad lines are skipped. `run_id` and `packet_sha12` filter when they are passed. A missing directory returns an empty list.

`ledger_io.append` calls `events.append_event` with the same fields. An unknown kind raises and writes nothing.

MCP reads and appends go through that module: the ledger tool, router status, relay status, run events, accepted-call status lines, wake handoff, relay handoff, and relay hop events. `calls.jsonl` is still the call log. The operator ledger file is unchanged. Dispatch still reports only the rows appended after the call started, by event id rather than by file size.

## Tests

`python3 -m unittest tests.test_ledger_io -v`

Ran 5 tests in 0.002s. OK.

`test_append_then_read_returns_the_same_actor_and_kind`, `test_bad_line_is_skipped`, `test_filters_keep_the_matching_actor_and_kind`, `test_module_has_no_database_client`, `test_unknown_kind_does_not_write`.

Append then read on a temp dir returned actor `ada` and kind `note`, then a second row actor `beau` and kind `status`.

`python3 -m unittest discover -s tests -q`

Ran 566 tests in 52.543s. OK.

`pytest mcp/tests -q`

40 passed in 1.05s.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings.

## Left for Jonathan

- This lane is uncommitted on local `main`. It was not pushed. No feature branch.
- `origin/main` was already eight commits behind before this lane. HEAD is `a772bd6d5544bea7a3ff3edf69daf6077f7e2e77`.
- No Cloudflare, Vercel, remote KV, DNS, tunnel, router, switch, OPNsense, or disk write. No Notes for Duet row was posted.
- `densitylabs/ops/lab-mcp/server.py` is unchanged. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`. It was not moved or deleted.
- AntForm stayed halted. Authentik and Parser Postgres were not touched. `ghost-knight-20261215` was not touched.
- The row note said Router MCP 1 is held for a newer router version. This checkout already has that staged server. This lane only wraps its file ledger. A merge and any live cut-over stay behind an explicit yes.

## Git

Local `main` only. Not pushed. No feature branch.

`git status -sb` after the receipt file is present:

```
## main...origin/main [ahead 8]
 M mcp/server.py
?? LANE-RECEIPT-AGENT-89.md
?? ledger_io.py
?? tests/test_ledger_io.py
```
