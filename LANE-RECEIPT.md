# LANE-RECEIPT AGENT-50

Router D1. Milestone ledger rows project into a Notion database titled Agent Events.

## Files

- Created `project.py`.
- Created `tests/test_project.py`.
- Modified `ops/densityrouter-intake.service`: added `ExecStartPost` for `project.py` after `intake.py --live`. `EnvironmentFile` and `DISPATCH_STATE` are unchanged.
- Created `LANE-RECEIPT.md`.

`project.py` reads `NOTION_TOKEN` from the process environment only. The intake unit's existing `EnvironmentFile` is what puts that variable in the environment. The script does not open the env file.

## Behavior

- Ledger reads use `DISPATCH_STATE`. When that variable is unset, it defaults to the same state directory the intake unit sets. A path that names `densityrouter-f1` is refused before any read or mkdir.
- Projected kinds: handoff, claim, dispatch, commit, block, done, error, revert, rate.
- Skipped kinds include usage, heartbeat, note, status, and start.
- Columns: Event (ledger id), At, Run ID, Kind, Actor, Harness, Status, Repo, Commit, Summary, and a Scoreboard relation to the scoreboard data source. The database parent is the Duet page.
- Cursor file: `project-state.json` in the state directory (gitignored with the rest of `state/`). A second pass creates 0 rows.
- `python3 project.py --rebuild` creates any missing milestone row and leaves rows that are already there.
- Bearer values and `ntn_` tokens are scrubbed before a row is sent. A 40-hex commit is kept. A Scoreboard relation that Notion rejects with HTTP 400 is retried once without the relation.

## Tests

`python3 -m pytest tests/test_project.py -v`

9 passed in 0.07s (pytest 9.2.0):

- `test_bad_relation_retries_without_it` PASSED
- `test_incremental_then_rebuild_backfills_without_delete` PASSED
- `test_milestone_allow_list_and_second_pass_adds_nothing` PASSED
- `test_missing_column_is_added_and_state_loss_does_not_recreate` PASSED
- `test_parses_archive_and_hot_files` PASSED
- `test_pin_defaults_to_the_unit_state` PASSED
- `test_refuses_f1_without_network_or_mkdir` PASSED
- `test_stdout_is_a_count` PASSED
- `test_token_cannot_appear_in_an_error_string` PASSED

`python3 -m pytest tests/test_project.py tests/test_no_hardcode.py -q`

11 passed in 0.18s.

Read-only ledger count at implementation time: 407 JSON lines, 0 unreadable. Milestone rows a first live pass would send: block 21, claim 114, commit 2, dispatch 17, done 76, error 2, handoff 19 (251). Left unsent: note 103, status 53. The current files have no usage, heartbeat, rate, revert, or start lines.

## Git

Branch `main`, tracking `origin/main`. No local commit. No push. No feature branch.

This lane:

- modified `ops/densityrouter-intake.service`
- untracked `project.py`
- untracked `tests/test_project.py`
- untracked `LANE-RECEIPT.md`

Pre-existing untracked `ledger/` and `packets/` were left as they were. No `project-state.json` was written into the workspace state directory.

## Gates for Jonathan

- Live Notion create and backfill did not run. `NOTION_TOKEN` is unset in this process. Loading it here would mean reading the env file outside systemd. Starting the unit would also run `intake.py --live`, which can write Run IDs on the scoreboard.
- The unit file is staged in the repo only. It was not copied into systemd and `daemon-reload` was not run.
- No push to `main`, no deploy, no DNS, tunnel, or remote KV write, no router or disk write.
- After the unit is installed, the first successful `ExecStartPost` creates Agent Events on the Duet page and sends the milestone rows. The integration must be able to edit that page and the scoreboard data source.
