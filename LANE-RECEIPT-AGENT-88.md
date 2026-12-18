# LANE-RECEIPT AGENT-88

Router MCP 3, keep grokbot off code edits, staged in densityrouter-ws0. Local only.

## Files created

- `tests/test_grokbot_seat.py`
- `LANE-RECEIPT-AGENT-88.md`

## Files modified

- `dispatcher.py`
- `tests/test_ability_route.py`
- `tests/test_budget_zones.py`
- `tests/test_ca_advisories.py`
- `tests/test_dispatcher.py`
- `tests/test_effort_select.py`
- `tests/test_failover_lease.py`
- `tests/test_manual_select.py`
- `tests/test_phase7_carryovers.py`
- `tests/test_pool_membership.py`
- `tests/test_reserve_floor.py`
- `tests/test_scenario_table.py`

`capability-map.json` was not edited. `grokbot` `code_edit` stays `0.9`. `cursor` and `agy-gemini` still score on `code_edit`. `dispatch_row` was not changed.

## What the route does

On task type `code_edit`, `route` skips `grokbot` before it reads ability or usage and before it writes a score. The skip reason is `relay seat is not a builder`. The explanation for that seat is unranked and has no score fields. `research`, `refactor`, and `browser` still rank `grokbot`. A LAN, health, reserve, or zone skip that already removed the seat keeps that earlier reason.

Existing `code_edit` rankings and walks that listed `grokbot` now omit it. Research and refactor expectations are unchanged.

## Tests

`python3 -m unittest tests.test_grokbot_seat -v`

Ran 3 tests in 0.023s. OK.

`test_code_edit_skips_grokbot_before_scoring`, `test_research_may_include_grokbot`, `test_refactor_and_browser_may_include_grokbot`.

`python3 -m unittest discover -s tests -q`

Ran 561 tests in 52.738s. OK.

## Left for Jonathan

- This lane is uncommitted on local `main`. It was not pushed. No feature branch.
- `origin/main` was already seven commits behind before this lane. HEAD is `2ab2b6a69527373a1abd568ae7d8f387e689b80f`.
- No Cloudflare, Vercel, remote KV, DNS, tunnel, router, switch, OPNsense, or disk write. No Notes for Duet row was posted.
- `densitylabs/ops/lab-mcp/server.py` is unchanged. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`. It was not moved or deleted.
- AntForm stayed halted. Authentik and Parser Postgres were not touched. `ghost-knight-20261215` was not touched.
- The row note said Router MCP 1 is held for a newer router version. This packet says the skip depends on none. The skip is in the local `route` function in this tree. A merge and any live cut-over stay behind an explicit yes.

## Git

Local `main` only. Not pushed. No feature branch.

`git status -sb` after the receipt file is present:

```
## main...origin/main [ahead 7]
 M dispatcher.py
 M tests/test_ability_route.py
 M tests/test_budget_zones.py
 M tests/test_ca_advisories.py
 M tests/test_dispatcher.py
 M tests/test_effort_select.py
 M tests/test_failover_lease.py
 M tests/test_manual_select.py
 M tests/test_phase7_carryovers.py
 M tests/test_pool_membership.py
 M tests/test_reserve_floor.py
 M tests/test_scenario_table.py
?? LANE-RECEIPT-AGENT-88.md
?? tests/test_grokbot_seat.py
```
