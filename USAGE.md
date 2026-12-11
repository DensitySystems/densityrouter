# densityrouter usage

densityrouter by Density Systems (densitylabs.tech) - grok@densitylabs.tech - @densitylabsHQ

Open one leaf and stop. Code: `docs/leaves/code-ops.md`. Tests: `docs/leaves/feature-locks.md`. Index: `docs/leaves/INDEX.md`. Where this page and a leaf disagree, this page follows the opened code in `dispatcher.py`, `harness_call.py`, `drconfig.py`, `usage_layer.py`, and `densityrouter.defaults.json`. It does not add a fact that code does not show. The leaves were not rewritten.

Commands run from `<dispatcher-dir>` with `python3`. Placeholders: `<dispatcher-dir>` (where the code lives), `<state-dir>` (`$DISPATCH_STATE`, else `paths.state_dir`; there is no hardcoded `<dispatcher-dir>/state` default), `<ledger>` (GO ledger markdown), `<runs>` (RUNS TSV).

## Config
Paths, hosts, harnesses, and `routing.profile` come from `densityrouter.config`. The profile numbers come from `densityrouter.defaults.json` (or `$DENSITYROUTER_DEFAULTS`). See README "The config". Quick start:
```
cp densityrouter.config.example densityrouter.config   # then replace every <...>
python3 -c "import drconfig as C; print(C.config_path(), C.routed(), {h: C.run_host(h)['mode'] for h in C.routed()})"
```
Importing `dispatcher.py` calls `C.routed()`, which loads the config. Neither `$DENSITYROUTER_CONFIG` nor `densityrouter.config` next to the code: `ConfigMissing`, exit 9, message on stderr. The `.example` file is never loaded silently. Keys whose names start with `_` are dropped.

Each variable below overrides the matching config value for that one process only; the config file is never changed. The `live` help string says the caller is offline unless env `DISPATCH_LIVE` is exactly `1`. No opened function reads that variable.

## Environment
| variable | effect |
|---|---|
| `DENSITYROUTER_CONFIG` | path of the config file (must exist); else `densityrouter.config` next to the code; neither = exit 9 `CONFIG MISSING` |
| `DENSITYROUTER_DEFAULTS` | path of the routing defaults file; must exist when set, or `defaults_path` raises `ValueError`. A missing shipped defaults file raises from `os.stat` inside `_defaults`. That is not exit 9. Default file name: `densityrouter.defaults.json` next to the code |
| `DISPATCH_STATE` | state dir for health, probes, leases, pending, calls, and `dispatch.log`. Else `paths.state_dir` |
| `DISPATCH_KILL` | path of the KILL file; else `<code-dir>/KILL`. `check_kill` exits 3 |
| `DISPATCH_IP_SCHEMA` | IP schema markdown; else `paths.ip_schema`. Roles are the first DNS label of each FQDN cell in the `Static assignments` table whose header contains `fqdn` |
| `DISPATCH_USAGE_DIR` | named here as the usage dir for `usage_writer.py`. That module's body is not on file |
| `USAGE_LEDGER` | usage ledger path; else `<state-dir>/usage-ledger.jsonl`. Alert log is `usage-alerts.log` beside that ledger |
| `GROK_BUILD_BIN`, `CURSOR_AGENT_BIN` | bin overrides. A `bin_env` value is kept only when it is absolute and `realpath` equals an allowlisted path (`bin` plus `allow_bins`). Every harness with `bin_env` uses that pin, not only these two names |
| `DISPATCH_LIVE` | named in the `live` help string: offline unless the value is exactly `1`. No opened function reads it |

`<state-dir>/jobs/` and who creates `<state-dir>/LIVE` are not on file.

## A packet
```
# PACKET: example

## Objective
Fix the parser script in the scratch dir.
```
If any `Objective:` line exists, only those lines set the task type, after negated clauses are removed. With no Objective, the whole packet is used except headings `Basis`, `Input`, `Inputs`, `Boundaries`, `Gates`, `NEVER`, `NOT covered`, `Out of scope`, `Anti-jobs`, `Scars`, `Reviewer notes`, `Source`, and `Sources`. A later heading resumes classification.

Negated clauses drop from `no`, `not`, `never`, `nor`, `without`, `don't`, `do not`, `does not`, `must not`, `cannot`, or `can't` through the next `.`, `;`, `!`, `?`, or end of line. The rest of the line stays. A whole line matching `barred`, `forbid…`, `untouched`, or `stays off` / `stays flagged` is dropped. The negation tests do not run `never`, `without`, `forbidden`, or `untouched`. They do lock that `Read-only: do not edit, create or delete any file.` keeps `Read-only` and does not keep `edit`, and that `Don't modify files` does not keep `modify`.

First match wins, else `code_edit`: browser (`browser`, `web page`, `web pages`, `webpage`, `webpages`, `website`, `site playbook`); research (`research`, `eval`, `read-only`, `summary` / `summaries` / `summarize` / `summarise`); refactor (`refactor`, `repo-wide`); code_edit (`code`, `build`, `script`, `fix`). `Summarize the CI logs; do not fix the build script.` is `research`. `Fix the build script. Do not touch the docs.` is `code_edit`. `classify` returns a bare string (the matched type, or `"code_edit"`). It does not return a tuple.

The GO ledger, checked by `dry_run` only, needs a line containing the substring `| GO |`, the packet basename, and the first 12 hex of the packet's SHA-256, not as a prefix or suffix of a longer hex run. The `.md` suffix on the basename is optional. Example shape: `| 12 | GO | PACKET-example.md <sha12> |`. The RUNS file, also `dry_run` only, needs a line containing the packet path or the packet basename. `route-choose` checks neither.

## dispatcher.py
```
python3 dispatcher.py adapters                         # prints without redact
python3 dispatcher.py capmap cursor                    # prints without redact
python3 dispatcher.py usage-snapshot [--usage-dir D]  # prints without redact
python3 dispatcher.py route-choose <packet> [--usage-dir D]       # ranking, stdout only; no redact; no GO; no RUNS; does not pass job
python3 dispatcher.py dispatch --dry-run <packet> --ledger <ledger> --runs <runs> [--usage-dir D]
python3 dispatcher.py live <packet> ...                # imports live.py and exits with that module's code
```
`dispatch` requires `--dry-run`. It cannot send. Exit 0 only when the GO line exists, the RUNS row exists, and `ranked` is non-empty. Otherwise exit 2 and status `HOLD`. KILL is exit 3. Success status text is `WOULD DISPATCH (dry-run, nothing sent)`. The printed object passes through `redact`. `redaction_hits=` is printed after the JSON. The job id is the first 16 hex characters of SHA-256 of `<packet sha256>:run`.

`usage-snapshot`, `route-choose`, and `dispatch` print `PHASE 1: no usage snapshots -> routing by ability alone (U=0.3 neutral default, CA L2)` when their check says so. That path still multiplies by U = 0.3. It is not the `ability-only` basis. The tests compare U to `U_DEFAULT` and do not assert 0.3. The opened code uses 0.3.

What `live.py` returns is not on file. The `live` help string says offline unless env `DISPATCH_LIVE` is exactly `1`. The `--harness` help string says a refusal exits 7. `main` exits with whatever `live.run` returns. No opened function reads `DISPATCH_LIVE` or calls `sys.exit(7)`. Exits 5, 6, and 8, and a `LIVE` file, are not in the opened files.

## Routing gates
Fan order when a packet did not move: KILL, config, profile, GO, RUNS, candidate set, LAN, breaker, reserve, zone, lease or pending, then score. Inside `route()` the lease or pending wipe runs after scores are built.

The score is `A^0.6 × U^0.4 × H`, rounded to 4 decimal places, except when `ranked` is non-empty and every scored row is `config-gap`. Then the score is `A^0.6 × H` and `basis` is `ability-only`. Otherwise `basis` is `usage`. A single config-gap harness keeps U = 0, so its score is 0 when A is not null. The printed U is rounded to 3 decimal places. U is not clamped to 1. U's remaining percent is read from the snapshot file. The waste-term reset can come from the newest parsed ledger row (`usage_layer.latest_reset`). Reserve and zone remaining are read from the newest usage-ledger allowance first. Those values can still disagree with snapshot `rem`.

The candidate set is every `"route": true` harness, in config file order. It is not a fixed three, and it is not hardcoded as Grok, then Cursor, then AGY. The opened tests use `grok-build`, `cursor`, `agy-gemini` in that order. The machine file's order is not on file. `"route": false` is omitted from the explanation list. `caps.json` is not a gate. `enabled` is not a skip.

A tie is `|score difference| < 1e-9` on scores already rounded to 4 decimal places, then file order. On the ability-only path a tie uses the lowest usage-counter count, then file order. All scores unknown uses file order.

- **KILL.** `$DISPATCH_KILL`, else `<code-dir>/KILL`. Exit 3. Checked at the start of `main` (before argument parsing and again after), `dry_run`, `lease_acquire`, and `harness_call.call`.
- **LAN.** Only `Placement`, `Network placement`, `Hosts`, `Host`, and `Objective` lines. No body scan. A value that starts with `none`, `n/a`, or `box` is not LAN. The word `LAN` on an allowed line is LAN. Address-shaped spans are ignored. A `Hosts` or `Host` token that normalises to a schema role is LAN. `router`, `switch`, `firewall`, and `homelab` are never roles. A missing or empty schema fails closed: any remaining Hosts token outside that bare set is LAN. Every fallback harness except `lan.harness` is skipped with `hard: LAN work -> <harness> only (config lan.harness)`. `lan.harness` null skips every harness and a dry run HOLDs. The name is not hardcoded.
- **Breaker.** Per harness, in `<state-dir>/health.json`. `HEALTH_COOLDOWN_S` is unset. The CLI does not pass `cooldown_s`. One or two failures from `closed` leave the harness ranked, state `closed`, H 1.0. Three consecutive failures, or five failure timestamps inside the profile's `hour_s`, open it. Density `hour_s` is 3600 s. The opened breaker test does not assert 3600; it drops a stamp 4000 s older. A failure while half-open opens on that failure and does not wait for three or five. While the view is `open`, a later failure does not move `until` or `opened_at`. `done` while `until` is still in the future does not close it. `done` at `until` closes it and sets `failure_count` to 0. Density durations: `failed_hold:usage` waits 5, 10, 20, 40, then 60 s (not 900 s); `timed_out` waits 30 s; every other failure class, including `failed_retryable`, `cancelled`, `STALE`, and `failed_hold:not_installed`, waits 300 s. `clutch` uses one 300 s `flat_s` for every class and drops the ladder. nidhi-shared and nourhelmi inherit the density breaker. After `until`, `route()` ranks the harness at H 1.0 and does not take the probe lock. `acquire_probe` lets one caller through. The next route's skip why is exactly `breaker half-open probe busy`. The explanation code is the different string `half-open busy`. The probe file is `<state-dir>/probes/<harness>`. A `health` dict passed into `route` does not read the file and does not apply this skip. The CLI does not pass that dict. `PENDING` writes no health.
- **Reserve floor.** Ledger allowance fraction first (no 24 h cutoff), else snapshot `remaining_pct / 100` (no 24 h cutoff). No invented 0 or 100. Meters: grok `weekly` only; cursor `included`, `auto`, and `api` (on-demand dollars are not a meter); agy `weekly`, `five_hour`, or a name ending in `.weekly` or `.five_hour`. The tightest wins. Density floor is 0.10, compare `le`, so remaining equal to 0.10 skips. Unknown remaining is not a reserve skip on density (`keep`). The machine config names `routing.profile` and does not carry the number. Stuffing a floor into the machine config is ignored. `clutch` keeps this floor and compare, and uses one 300 s cooldown for every failure class. `nidhi-shared` uses 0.40, compare `lt` (40% stays ranked, 39% skips), `unknown_remaining` `exclude`. `nourhelmi` uses 0.10, compare `le`, global unknown `keep`, and `cursor` unknown `exclude`. An injected 0.25 is not the product floor. `reserve_floor=None` turns off the numeric floor comparison only. It does not turn off the unknown-remaining reserve skip (`reserve <h> remaining unknown`) when the profile excludes unknown remaining. Config-gap and unknown leave the fraction null. The waste term does not keep a pool under the floor. The `0.4` in the score is the usage exponent. Skip code `reserve`. Reserve and red do not share a why.
- **Zones.** Same ledger percent, no age cutoff; else a snapshot `remaining_pct` at most 24 h old (age equal to 24 h still counts). A missing or older snapshot has no zone unless the ledger percent is present. A config-gap snapshot can still have a zone from the ledger. Density bands: green at 70% or more, yellow from 40 up to 70, orange from 20 up to 40, red below 20. 70 green, 69.9 yellow, 40 yellow, 39.9 orange, 20 orange, 19.9 red. Green does nothing and has no `ceiling` key. Yellow and orange stay ranked, append one `ZONE pool=<h> zone=<yellow|orange>` line, and set `ceiling`. Red skips unless the waste term is active (`eu > 0` and `prox > 0`). Unknown remaining has no zone. `THROTTLE_PCT` is null. There is no `should_throttle` and no sleep. Used percent 75 writes `level=75%`. Used percent 91 writes `level=90%`.
- **U.** Unknown snapshot, or older than 24 h: 0.3. Age over 6 h and at or under 24 h: multiply by 0.5, state `stale`. Age equal to 6 h is not halved. Age equal to 24 h is not the `unknown(>24h)` bucket. Writer config-gap: U = 0. When burn is known and `eu > 0` and `window_len_h > 0`, `U = rem × (1 + 0.2224 + eu × prox)` with `prox = min(1, max(0, 1 - hours_to_reset/window))`. Otherwise U is the remaining fraction. A bare 10-character reset date omits the waste term. The usage layer's expanded `T00:00:00+00:00` form is scored.
- **Effort.** A ranked harness may carry a word. It does not change the score. `build_argv` inserts `('--effort', word)` immediately before the first `-p` when `effort` is a non-empty string and the template contains `-p`: any word for `grok-build`; only `low`, `medium`, `high`, `xhigh`, or `max` for `agy-gemini`; never for `cursor`. `harness_call.call` rebuilds argv with no effort only when argv is omitted. `live.py`, when the active profile `effort_sent` is true and the ranked row has a non-empty effort word, calls `build_argv(harness, text, word)` and passes that argv. `grok-build` uses the persistent session only when that word is absent. When the word is present, grok uses the argv path. The session prompt does not paste `--effort`. Density `effort_sent` is true. clutch, nidhi-shared, and nourhelmi keep it false. `custom` cannot set it true. Keys, and only these: `effort`, `effort_why`, `effort_requested`, `effort_from`. No facts: all four absent. Two distinct path keys store `medium` / `multi-site`. A Boundaries or Gates body that still has a positive word after negation stores `medium` / `constrained`. Both store `high` / `multi-site+constrained`. Empty Boundaries, a path-only Boundaries, a negative Boundaries body, and Boundaries inline on the Objective line are not constrained. Two positive sections are one fact. A dict word is `stored` on that harness only and replaces a higher automatic word. A packet `Effort:` or `Difficulty:` word is `stored` on every ranked harness that has no dict word. The first such line wins. A dict word wins over the packet line. Yellow and orange omit `effort`, set `effort_why` to `clipped-yellow` or `clipped-orange`, and keep `effort_requested` and `effort_from`. Green has no `ceiling` key. Red with the waste term active keeps the word and has no `ceiling` key. A held lease writes no `effort_why`. Path-key cases and the suffix list are in README "Effort" and in `docs/leaves/feature-locks.md`.
- **Lease and pending.** `route(job=...)` clears `ranked` when the lease is held or the pending file holds. `decided_by` is `hard: lease held -> no reroute`. The same owner can delete and acquire again. A receipt that passes `_receipt_frees` frees the lease (mtime at or after `acquired`) or the pending hold (mtime at or after `submitted`) when a line starts with `Result:`. `route-choose` does not pass `job`. `dispatch --dry-run` does. Default lease TTL is 600 s.
- **Explanation.** One row per `"route": true` harness: `harness`, `pool`, `ranked`, and on a ranked row `remaining_pct`, `zone`, `ceiling` when set, the score terms `A`, `U`, `usage`, `H`, and `score`, and the effort keys when set. A skipped row has none of the five score keys. `decided_by` starts with `score` on an ordinary route, unless the job is not held and a packet `Harness:` or `Model:` line names a ranked harness that is not already first. That row then moves first without a change to the score numbers, and `decided_by` is `packet harness -> <name>` only when the row moves. A held lease or pending wait does not. Codes: `breaker open`, `half-open busy`, `reserve`, `zone red`, a LAN why that contains `hard: LAN`, and on a held lease `hard: lease held -> no reroute` on every item. The packet text is not copied into the JSON.

## Routing control
The opened code selects a profile with `routing.profile` and stores a manual profile with `write_custom`. `set_routing_profile` writes only `routing.profile`. `custom` is absent until that save. The save replaces only `profiles.custom`. The four presets stay as shipped. The opened tests do not load `custom`.

The stored reserve floor is null or a fraction from 0 to 1, not a percent. Zone bands are whole percents. Whether a page converts a typed percent first is not on file. Density ships `effort_sent` true. `write_custom` rejects a custom profile unless `effort_sent` is false. Custom breaker bounds and `unknown_by_harness` limits are in README "The config". The levers do not change paths, caps, or the score.

`update_harness` may change only `route`, `account`, and `timeout_s`. Account is one line of at most 80 characters. Timeout is null or a whole number from 1 to 86400. `add_harness` copies family `grok`, `cursor`, or `agy` under a new slug `^[a-z][a-z0-9-]{0,40}$`, sets `pool` to the new name, and copies that family's capability-map row. `"route": true` is refused when the copy has neither `bin` nor `invoke`. `remove_harness` refuses `grok-build`, `cursor`, `agy-gemini`, and `grok-bot`. The opened code does not write `caps.json`.

`record_usage_round` reads `/usage` for each harness that has a parser and appends one ledger row with `event` `usage_round`. It does not send a prompt and it does not write a usage snapshot.

The control page's bind address and port are not on file. `panel.py` was not opened.

## live.py
`dispatcher.py live` imports `live.py` and exits with that module's code. What `live.py` returns is not on file. This page does not state exits 5, 6, or 8, a `LIVE` switch, or a `--off` switch as an opened-code fact. The `--harness` help string says a refusal exits 7. No opened function calls `sys.exit(7)`.

KILL is opened code:
```
touch <code-dir>/KILL
rm <code-dir>/KILL
```
`$DISPATCH_KILL`, when set, is the path instead. Exit 3 while the file exists.

Forbidden tokens in `harness_call.call`: exact `-f`; `--dangerously-skip-permissions`, `--mode`, `--force`, `--yolo`, including `=value` and a prefix of at least 5 characters. A `--` token stops the scan. The return is `REFUSED`, reason `forbidden flag <name>`. No health write.

## usage_layer.py
```
python3 usage_layer.py read grok-build          # one /usage reading (JSON); also cursor, agy-gemini
python3 usage_layer.py rollup --period daily    # or weekly; [--ledger <path>]
python3 usage_layer.py run <harness> --prompt "<text>" --bot-id <id> [--request-id R] [--ledger P] [--non-critical]
```
`read` does not invent a number. States: `unknown` (no parser or no binary), `read_error` (exception class name in `error`, including `TrustPromptRefused`, `CliExitedEarly`, and `ReaderCancelled`), `parse_failed` (screen has no primary meter), `read` (a primary remaining percent). The opened reader does not set `read_failed`. A folder-trust prompt gets Esc, not Enter. No opened function waits 45 s. `pty_capture` uses a 9 s boot and a 10 s capture after Enter.

`run` makes a real model call. It reads usage before and after in the same thread and blocks that call. It always appends a ledger row. `--non-critical` is stored only. Nothing is throttled. The group timeout is 300 s. That is not the 60 s harness timeout. `GrokSession.ask` defaults to 600 s.

`record_usage_round` does not send a prompt and does not write a usage snapshot.

A failed pre or post read still produces a row. `parse_ok` is true only when both sides parsed. The flagged text is `unreadable usage: pre/post not parsed (not recorded as 0)`. Alerts at 75% used and 90% used do not block. Unknown used writes no line.

## usage_writer.py
Not opened, beyond the calls and field names `dispatcher.py` states. The dispatcher uses it for the usage-counter count and for the config-gap check. The unset fields it names are allowance, `window_len_h`, and `reset_at`. `MIN_ELAPSED_H` is used and its value is not on file. A harness name the writer does not know is not config-gap.

## harness_call.py
```
python3 harness_call.py <harness>     # one contract test call; prints the JSON result
```
Sync timeout is the harness `timeout_s`, else 60 s. `stdin` is `DEVNULL`. Async has no sync timeout. Default async deadline is 30 minutes. Sync `call` does not scan the packet for secrets before it builds the argv. Async submit does, and can return `REFUSED` without writing a file. `NOT_DISPATCHED` is `no invoke path on this host` when the template is null or the bin does not resolve. Captured stdout and stderr are the last 2000 characters, after redaction.

`exit_map`: timeout → `timed_out`; quota text (`quota`, `rate limit`, `429`, `resource_exhausted`, `usage limit`, `credits`) → `failed_hold:usage` even on rc 0; rc 0 → `done`; rc 124, 137, -9, or -15 → `cancelled`; rc 126 or 127 → `failed_hold:not_installed`; anything else → `failed_retryable`.

`WALK_STATUSES` is `failed_retryable`, `timed_out`, `failed_hold:usage`, `failed_hold:not_installed`. The comment says every other status stops the walk. `NOT_DISPATCHED` is outside that set. Unpinned `NOT_DISPATCHED` is still described as walking past that harness. The walker was not opened, so that sentence is not confirmed by a caller in the opened files.

Cursor local checks run only when the harness name is `cursor` and `run_host` is not ssh. `agent_guard` warns and does not block. A missing `argv[0]` returns `failed_hold:not_installed` before `calls.json` is incremented and before health is written. The `FileNotFoundError` path does record health and did increment `calls.json`.

## Tests
```
for t in tests/test_*.py; do python3 "$t" || echo "FAIL $t"; done
```
The opened test files and the locks are in `docs/leaves/feature-locks.md`. The P1–P5 tests lock the `caps.json` sha256 prefix at `02a81b2eb0a8` and do not change the file.
