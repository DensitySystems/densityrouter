# LANE-RECEIPT AGENT-92

Router MCP 7, staged in densityrouter-ws0. Both Scoreboard readers return the same id, title, and status. Local only. No unit was stopped or started. Port 8770 was not bound.

## Files created

- `tests/fixtures/scoreboard/database-2022-06-28.json`
- `tests/fixtures/scoreboard/data-source-2025-09-03.json`
- `tests/test_scoreboard_shape.py`
- `LANE-RECEIPT-AGENT-92.md`

## Files modified

- `intake.py`
- `mcp/server.py`

Nothing was deleted or moved. `densitylabs/ops/lab-mcp/server.py` was not opened for edit.

## What changed

The 2022-06-28 database query in `mcp/server.py` and the 2025-09-03 data source query in `intake.py` both stay. `intake.scoreboard_shape` is the shared read for three fields: `id` from the ID property, `title` from Task, and `status` from Status. `_query_scoreboard` still queries `/v1/databases/`, and `_query_pages` still queries `/v1/data_sources/`. Each row from the database client also keeps Claimed by, Last update, and Run ID. Each intake snapshot also keeps Repo, edit time, and page id.

One fixture per client. Both pages use the same page id. The database fixture's title has `text.content` and no `plain_text`. The data source fixture's title has `plain_text`. Both parse to id `AGENT-92`, title `[Grok] Router MCP 7: same Scoreboard shape`, and status `Backlog`. The fixtures contain no token.

## Tests

`python3 -m unittest tests.test_scoreboard_shape`

Ran 4 tests in 0.001s. OK.

`test_fixtures_share_id_title_and_status` reads both fixtures and asserts the shared shape. `test_both_call_sites_return_the_same_shape` lets each client request its own fixture. The database call sends Notion-Version `2022-06-28`. The data source call sends Notion-Version `2025-09-03`. Both return the shape above. The database row still has Claimed by, Last update, and Run ID. The intake snapshot still has page id, Repo, and edit time. `test_both_call_sites_remain_in_source` checks both query functions and both version pins are still in the source. `test_fixtures_hold_no_token` checks both fixture files.

`~/.local/share/lab-mcp/venv/bin/python -m pytest mcp/tests -q`

45 passed in 1.07s.

`python3 -m unittest discover -s tests -q`

Ran 570 tests in 52.538s. OK.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings. The warnings are existing word-count notes.

## Left for Jonathan

- The live lab-mcp unit was not stopped or started. `ops/densityrouter-mcp.service` was not installed. This lane did not bind port 8770.
- `densitylabs/ops/lab-mcp/server.py` is unchanged. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`. It was not moved or deleted.
- No push, no feature branch, no tunnel, DNS, router, switch, or disk write. No Notes for Duet row was posted. The Scoreboard row was not claimed or edited.
- AntForm stayed halted. Authentik and Parser Postgres were not touched. `ghost-knight-20261215` was not touched.
- The row note said Router MCP 1 is held for a newer router version. This checkout already has that staged server. This lane only locks the shared Scoreboard fields. A merge and any live cut-over stay behind an explicit yes.

## Git

Local `main` only. Not pushed. No feature branch. These edits are uncommitted.

HEAD is `75a45dce6506138b65abceec41ece82502ed5039`.

`git status -sb`:

```
## main...origin/main [ahead 11]
 M intake.py
 M mcp/server.py
?? LANE-RECEIPT-AGENT-92.md
?? tests/fixtures/scoreboard/
?? tests/test_scoreboard_shape.py
```
