# LANE-RECEIPT AGENT-93

Router MCP 8, the cut-over check, staged in densityrouter-ws0. No unit was stopped or started. Port 8770 was not bound.

## Files created

- `ops/mcp-cutover-check.py`
- `tests/test_mcp_cutover_check.py`
- `LANE-RECEIPT-AGENT-93.md`

No existing file was modified.

## What the script does

It takes one port and `MCP_CUTOVER_KEY` (service-key shape). The key is not printed. It POSTs `initialize`, then `tools/list`, to the loopback MCP path `/k/<key>/mcp`. It prints these eleven names, in catalog order, and exits 0 only when the answered set is exactly that list:

`lab_status`, `scoreboard`, `router_status`, `ledger`, `reconcile`, `wake_grok`, `router_kill`, `router_dispatch`, `relay_to_grok`, `relay_status`, `notes_inbox`.

A different set exits 1 and prints no names. The process does not listen. The comments at the top of the script are the later swap order and nothing else.

The staged densityrouter MCP server currently lists thirteen tools: those eleven plus `dispatch_row` and `job_status`. This check still requires exactly the eleven, which is what the row asks for. A run against that thirteen-tool process would exit 1. The acceptance server is the unittest double on a spare loopback port, and that double returns the eleven.

## Tests

`python3 -m unittest tests.test_mcp_cutover_check -v`

Ran 5 tests in 2.188s. OK.

`test_script_exits_0_and_prints_the_eleven_names` (stdout is the eleven names, one per line, exit 0; the server port was not 8770), `test_a_different_set_exits_nonzero`, `test_initialize_failure_does_not_list_tools`, `test_missing_key_does_not_connect`, `test_source_has_no_unit_control_and_no_dotted_address`.

`grep -n systemctl ops/mcp-cutover-check.py`

Printed nothing (exit 1).

`python3 -m unittest discover -s tests -q`

Ran 558 tests in 51.757s. OK.

## Left for Jonathan

- The live lab-mcp unit was not stopped or started. `ops/densityrouter-mcp.service` was not installed. This lane did not bind port 8770.
- `densitylabs/ops/lab-mcp/server.py` is unchanged. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`. It was not moved or deleted.
- No push, no feature branch, no tunnel, DNS, router, switch, or disk write. No Notes for Duet row was posted.
- The live swap (stop the old unit, bind port 8770, run this check again) stays behind an explicit yes. The script only comments that order.
- Router MCP 2 added `dispatch_row` and `job_status`. This check still expects the eleven names from the design row. Widening it to thirteen is a separate decision.

## Git

Local `main` only. Not pushed. No feature branch.

- Implementation: `98e2a78cca409ec85beaba85fb984bd0d61c4004`
- `origin/main` was already five commits behind before this lane. This lane adds the implementation commit on top of that.

`git status -sb` after `98e2a78` was `## main...origin/main [ahead 6]`. This receipt is the following commit.
