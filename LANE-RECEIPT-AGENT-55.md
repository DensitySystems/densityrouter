# LANE-RECEIPT AGENT-55

Router F2. A report-only check of one UTC day across the ws0 ledger, the git copy the nightly mirror writes, and Agent Events. Local only. The timer is not installed. No Notes for Duet row was posted.

## Gate

Router F1 (AGENT-54) is Done. Router D1 (AGENT-50) is In review. This checkout is local main at `4a8e2cf4fb0a3d1ab80585d941abbe3d99a4c11f`, which already contains the F3 publisher and D1 `project.py`. After F3 the mirror writes `workflow-records/events`. The reconcile reads that directory. `densityrouter` `records/events` is not a mirror target and is not read.

## Files created

- `ops/reconcile_ledger.py`
- `ops/densityrouter-events-reconcile.service`
- `ops/densityrouter-events-reconcile.timer`
- `tests/test_reconcile_ledger.py`
- `LANE-RECEIPT-AGENT-55.md`

## Files modified

None.

Nothing was deleted or moved. `densitylabs/ops/lab-mcp/server.py` was not opened. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`, the same hash recorded for AGENT-99.

## What changed

`ops/reconcile_ledger.py` compares one UTC day. The default day is yesterday UTC. The unit timer is 00:50, after the mirror timer at 00:20.

- ws0 ledger: `DENSITYROUTER_EVENTS_SOURCE`, otherwise `DISPATCH_STATE/events`, otherwise the ws0 state events directory.
- Git copy: `DENSITYROUTER_EVENTS_COPY`, otherwise `DENSITYROUTER_EVENTS_REPO/events`, otherwise `workflow-records/events`.
- Agent Events: milestone kinds only, the same list as `project.py`. `usage`, `heartbeat`, `note`, `status`, and `start` are not gaps. It queries by the At date, then by Event title for any id the date filter missed. The data source id comes from `project-state.json` when that file has one, otherwise the existing search. The database is not created.

The report lists ledger events missing from the git copy, git-copy events missing from the ledger, milestone events missing from Agent Events, and hash-order faults. A fault is a stored hash that does not match, a `prev` that is not the previous line, a broken link from the prior day file, or a shared id whose hash or order differs.

Report only. The ledger, the git copy, and Agent Events are not edited. When the day is off, the script writes one Notes for Duet row (From `Grok Build`, Status `New`, related to AGENT-55). A rejected relation is retried once without the relation. A clean day writes no note. `--dry-run` and `--files-only` do not post.

The Notion key is `NOTION_TOKEN` from the environment, or the Account Centre env file intake already loads, read only when a query or a note is needed. The unit's `EnvironmentFile` is that same file. The value is not written into the repo, the note, or stdout. Commit hashes stay in the report. Bearer values and `ntn_` tokens are stripped.

## First night, files only

2026-12-17 is the latest closed UTC day.

```
day 2026-12-17
ledger 4a8e2cf4fb0a3d1ab80585d941abbe3d99a4c11f
git copy workflow-records/events 4b36c83b3b542ed00449d812f916872d1e3cf2f4
report only
files in sync
Agent Events not checked
```

Exit 0. Closed days 2026-12-12 through 2026-12-16 are also files in sync, exit 0. 2026-12-18 is still the open UTC day, so the mirror has not copied it: 126 ledger events are absent from the git copy. That matches the mirror's closed-day rule.

Agent Events was not queried. `NOTION_TOKEN` was not loaded in this lane.

## Tests

`python3 -m unittest tests.test_reconcile_ledger -q`

21 passed.

`python3 -m unittest discover -s tests -q`

Ran 614 tests in 53.296s. OK.

The run printed an existing `JSONDecodeError` from a lease thread in `tests/test_dispatcher.py` and still reported OK.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings. The warnings are existing word-count notes.

## Notes for Duet (not posted)

Commit hashes for this night: densityrouter `4a8e2cf4fb0a3d1ab80585d941abbe3d99a4c11f`, workflow-records `4b36c83b3b542ed00449d812f916872d1e3cf2f4`. The file compare for 2026-12-17 was in sync. A full run that also found Agent Events in sync would post no note. No row was created.

## Left for Jonathan

- No commit and no push. These files are staged on local main. No feature branch.
- The reconcile timer is not installed and not enabled. After it is installed, an off night creates one Notes for Duet row and loads the Account Centre env file.
- The Scoreboard row was not claimed or edited. AGENT-55 stays Backlog.
- No tunnel, DNS, router, switch, or disk write.
- AntForm stayed halted. Authentik and Parser Postgres were not touched. `ghost-knight-20261215` was not touched.
- The checkout env file and `permissions.json` were not edited.

## Git

Local main only. Not pushed. No feature branch. Staged, not committed.

HEAD is `4a8e2cf4fb0a3d1ab80585d941abbe3d99a4c11f`.

`git status -sb`:

```
## main...origin/main [ahead 16]
A  LANE-RECEIPT-AGENT-55.md
A  ops/densityrouter-events-reconcile.service
A  ops/densityrouter-events-reconcile.timer
A  ops/reconcile_ledger.py
A  tests/test_reconcile_ledger.py
```
