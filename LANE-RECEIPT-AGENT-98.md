# LANE-RECEIPT AGENT-98

Router perms 2, staged in densityrouter-ws0. `dispatch`, `live`, and `events.py emit` call `perms.check`. Local only. No unit was reloaded, stopped, or started.

## Files created

- `ops/router-key.sh`
- `tests/test_perm_gate.py`
- `permissions.json` (ignored)
- `.env` (ignored, mode 0600)
- `LANE-RECEIPT-AGENT-98.md`

## Files modified

- `dispatcher.py`
- `live.py`
- `events.py`
- `perms.py`
- `README.md`
- `densitylabs` `ops/listeners/scoreboard-listener.service` (on disk only; the loaded unit was not reloaded)

Nothing was deleted or moved. `densitylabs/ops/lab-mcp/server.py` was not opened for edit. sha256 `2f9418714057c580d1185717c7a9b1768c9e17b418420043e52abe1d525b3863`.

## What changed

`DENSITYROUTER_KEY` is resolved once per command. `dispatcher.py dispatch --dry-run` checks `dispatch.dry`. `live.run` checks `dispatch.live` with the picked harness, the packet repo, and the task type before a pin refusal or any send. `events.py emit` checks `events.emit` with the actor. `verify` and `compact` do not check.

A keyed caller's event actor is its set's actor. Set `local`, and any set whose actor is null, keeps `--actor` and `DENSITYROUTER_ACTOR`. A denial exits 2, writes one `block`, and sends nothing. The event status is `perm_denied:<reason>`. A 401 uses actor `unknown`.

No key and no permissions file still use the built-in `local` set. That set allows `dispatch.dry`, so the README hello dry-run exits 0 `WOULD DISPATCH`. It does not name `dispatch.live` or `events.emit`. Those denials start when a key is set or a permissions file is present, so the existing suite keeps today's path.

`permissions.json` is the example, with `local` given the operator actions, harnesses, repos, and `live: true`. Its actor stays null so the shell can still pass `--actor`. A `listener` set was added for the scoreboard listener: actor `listener`, `dispatch.live` and `events.emit`, harnesses `grok-build` and `cursor`, the two DensitySystems repos, any task type. `.env` has one fresh key per set, mode 0600. Both files are gitignored. The key values are not in this receipt.

## Callers

- Scoreboard listener: on-disk unit now has `EnvironmentFile` pointing at the checkout `.env`, and `ExecStart` is `ops/router-key.sh listener` plus the existing python command. The key is not inline. The loaded unit still starts `scoreboard_listener.py` directly. It was not reloaded.
- `grok-listener.service` does not pass `--actor` or `DENSITYROUTER_ACTOR`. No key was attached.
- Panel, intake, compact, and publish units were left as they are.
- Router MCP and `lab-mcp/server.py` use `--actor` and were left as they are. MCP is out of scope for this row.

Until the scoreboard unit is reloaded, that listener is unkeyed, so it uses set `local` and therefore the operator rights on this checkout.

## Tests

`python3 -m unittest discover -s tests -q`

Ran 577 tests in 53.385s. OK.

`python3 -m unittest tests.test_perm_gate`

7 tests. OK. Covered: the three sources call `perms.check`; hello dry-run with no key and a missing permissions path exits 0 `WOULD DISPATCH`; a duet key on live exits 2 with one block, actor `duet`, status `perm_denied:action`; a grokbot key with `--actor jonathan` exits 2 `perm_denied:actor_mismatch` and the block actor is `grokbot`; a grokbot key with `--harness grok-build` exits 0 `WOULD DISPATCH` and does not send (live flag unset); `events.py verify` exits 0; `router-key.sh` exports one key and the value is not on stdout.

`python3 events.py verify` against the checkout state directory: exit 0.

`python3 -m unittest ops.listeners.test_scoreboard_listener.UnitFileTests` in the densitylabs tree: 2 tests. OK.

`python3 tools/check.py` in the lab tree: 309 leaves (58 in catalog), 0 errors, 16 warnings. The warnings are existing word-count notes.

The duet-key live refusal, key redacted, temp state:

```
rc 2
handoff.status perm_denied:action
event_count 1
kind block
actor duet
status perm_denied:action
key_in_event False
key_in_stdio False
key_in_state False
```

## Notes for Duet (not posted)

Commit: none. HEAD stays `924d7b169d89a3a1ede7c7539b475b1cb39124db`. Local `main` is ahead 12. These edits are uncommitted.

Callers given a key: the scoreboard listener, set `listener`, through `EnvironmentFile` and `ops/router-key.sh`. Not active until the unit is reloaded. `grok-listener` takes no actor flag. Panel, intake, compact, and publish were not given a key. MCP was not given a key.

Duet-key live refusal: exit 2, one block, actor `duet`, status `perm_denied:action`. The key was not in the output or under `state/`.

## Left for Jonathan

- No commit, no push, no feature branch. A merge stays behind an explicit yes.
- The scoreboard unit file is edited and not reloaded. `daemon-reload` was not run. The running definition still starts the listener directly.
- No tunnel, DNS, router, switch, or disk write. No Notes for Duet row was posted. The Scoreboard row was not claimed or edited.
- AntForm stayed halted. Authentik and Parser Postgres were not touched. `ghost-knight-20261215` was not touched.
- Account centre mode and MCP were left out of this row.

## Git

Local `main` only. Not pushed. No feature branch. These edits are uncommitted.

HEAD is `924d7b169d89a3a1ede7c7539b475b1cb39124db`.

`git check-ignore` matches `.env` and `permissions.json`. `.env` is mode 600. `git ls-files` does not list either file.

`git status -sb`:

```
## main...origin/main [ahead 12]
 M README.md
 M dispatcher.py
 M events.py
 M live.py
 M perms.py
?? LANE-RECEIPT-AGENT-98.md
?? ops/router-key.sh
?? tests/test_perm_gate.py
```
