# LANE-RECEIPT AGENT-51

Router D2. Each Scoreboard row can show its last event and event count. A separate timer check writes one stale note and one recovered note. A daily digest page under Duet lists the Regina day.

D1 is In review on the Scoreboard (AGENT-50). This checkout already contains that projection at 90343de. D2 builds on main at 74e7c19.

## Files

- Modified `project.py`.
- Modified `tests/test_project.py`.
- Created `ops/densityrouter-project-watch.service`.
- Created `ops/densityrouter-project-watch.timer`.
- Created `LANE-RECEIPT-AGENT-51.md`.

`project.py` still reads `NOTION_TOKEN` from the process environment only. The watch unit uses the same `EnvironmentFile` line as the intake unit. The script does not open that file.

## Scoreboard fields

Last event and Event count are written by `project.py` from the ledger it already read.

A Notion rollup would be cheaper only if it could show the last event. The Agent Events relation is one-way, so the Scoreboard has no relation property to roll up. Rollup functions can count related rows, take the latest date, or list every title. They cannot return the latest related page. One patch per changed row carries both fields. A pass whose pairs are unchanged makes no Scoreboard call. The first changed pass reads the Scoreboard schema once, adds the two properties when they are missing, and patches each changed row. Later passes skip the schema read.

Last event text is the kind, the ledger id, and the time. Event count is the number of milestone events linked to that row. Usage and heartbeat stay out of the count.

## Heartbeat

`project.py --heartbeat` is separate from the projection. The watch unit runs `project.py --watch`, which is the heartbeat and then the digest. Intake still runs `project.py` with no flag, after `intake.py --live`.

When the last successful pass is 30 minutes old, or none has been recorded, one Notes for Duet row is created. The title is `Scoreboard view is stale since` plus the last success time, or `no projection has run`. A second check does not add another note while that outage is open. When a later pass is fresh, one note is created: `Scoreboard view recovered from` plus that same since-text. A repeat finds the existing title and does not add another row.

## Daily digest

`project.py --digest` writes one page under the Duet page for each completed America/Regina day in the ledger. The title is `Digest YYYY-MM-DD`. The page lists handoffs, done, blocked (ledger kind `block`), reverted (ledger kind `revert`), and usage by harness (event count, tokens, cost). The Regina day still in progress is left unwritten. A second pass adds nothing. If the local day list is lost, a title search on the Duet page avoids a second copy.

The watch timer is every 15 minutes with `Persistent=true`, so a missed midnight still writes the closed day on the next tick. The unit is staged in the repo only.

## Tests

`python3 -m pytest tests/test_project.py tests/test_no_hardcode.py -q`

27 passed in 0.26s.

`python3 -m pytest tests -q`

593 passed, 2 warnings, 9 subtests passed in 55.20s. The warnings are the existing forkpty deprecation in `tests/test_usage_metering.py`.

`python3 tools/check.py` from the density-labs tree: exit 0. 309 leaves, 0 errors, 16 warnings (word-count aim on leaves this lane did not edit).

Read-only ledger count at receipt time: 490 JSON rows. Completed Regina days a first live digest pass would write: 2026-12-12 through 2026-12-17. The first title is `Digest 2026-12-12`. Regina today in this run was 2026-12-18, which stays unwritten until that day ends.

## Git

Branch `main`. No push. No feature branch.

- `90343de` Router D1 projection, already on this main.
- `74e7c19` main before this lane.
- `e32fba82ff895bfc7a0d496ef82d07e2964f42c0` this lane's code, tests, and watch unit.

This receipt is committed on top of that hash. Neither commit is pushed.

## Gates for Jonathan

- Live Notion was not called. The token was not loaded. Scoreboard columns were not added. No digest page was created. No Notes for Duet row was posted. The report row would say commit `e32fba82ff895bfc7a0d496ef82d07e2964f42c0` and first digest title `Digest 2026-12-12`.
- The watch unit was not copied into systemd, and `daemon-reload` was not run. The intake unit on disk is unchanged apart from what D1 already staged.
- No push to `main`, no feature branch, no deploy, no DNS, tunnel, or remote KV write, no router, switch, or disk write.
- `ops/lab-mcp/server.py` in the labs tree was not edited or moved. AntForm, Authentik, Parser Postgres, and the ghost-knight tmux session were not touched.
