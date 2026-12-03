# Code operations

Review snapshot from before the effort flag was sent. Read `README.md` and `USAGE.md` for the current rules.

Operational gates in the opened code: `dispatcher.py`, `harness_call.py`, `drconfig.py`, `usage_layer.py`, and `densityrouter.defaults.json`. Compared with `README.md`, `USAGE.md`, and `docs/TERMINOLOGY.md`. A fact that is not in those files is marked not on file. This leaf does not change those files.

Fan order when a packet did not move: KILL, config, profile, GO, RUNS, candidate set, LAN, breaker, reserve, zone, lease or pending, then score. A live send, the walk that follows a call, and the control-page port are not in the opened files.

## Precedence

`route()` uses one order:

1. Hard stops and skips: KILL, LAN (`lan.harness` only), then later a held lease or pending wait (this wipe runs after scoring).
2. Score `A^0.6 × U^0.4 × H`, except when every scored harness is `config-gap`. Then the score is `A^0.6 × H` and the basis string is `ability-only`.
3. File order of `route: true` harnesses only for a tie (`|score difference| < 1e-9`) or when every score is unknown. On the ability-only path a tie uses the lowest usage-counter count first, then file order.

`caps.json` is not in this order. `enabled` is not a skip.

## Gates

### KILL

`check_kill` exits 3 when the KILL file exists. Path: `$DISPATCH_KILL`, else `<code-dir>/KILL`. Called at the start of `main` (before argument parsing and again after), `dry_run`, `lease_acquire`, and `harness_call.call`.

### Config missing

Importing `dispatcher.py` calls `C.routed()`, which loads the config. Lookup: `$DENSITYROUTER_CONFIG` (must exist), else `densityrouter.config` next to the code. Neither: `ConfigMissing`, exit 9, message on stderr. The `.example` file is never loaded silently. Keys whose names start with `_` are dropped. A relative path is under the code directory. A leading `~` expands to the home of the user running the process.

`$DENSITYROUTER_DEFAULTS`, when set, must exist or `defaults_path` raises `ValueError`. A missing shipped defaults file raises from `os.stat` inside `_defaults`. That is not exit 9.

### Routing profile

`routing.profile` in the machine config selects the profile. Missing, empty, or a missing `routing` object selects `density`. Any other name that is not in the defaults file, or not one of `density`, `clutch`, `nidhi-shared`, `nourhelmi`, `custom`, raises `ValueError`. `policy()` also raises when `reserve_compare` is not `le` or `lt`, `unknown_remaining` is not `keep` or `exclude`, `effort_sent` is not false, or zone bands are not strictly `green > yellow > orange`.

Shipped overlays, after merge onto `density`:

| profile | reserve | unknown remaining | breaker | zones |
|---|---|---|---|---|
| density | floor 0.10, compare `le` (remaining equal to the floor skips) | `keep` | 3 consecutive, or 5 timestamps in 3600 s. `failed_hold:usage` ladder 5, 10, 20, 40, 60 s. `timed_out` 30 s. other failure classes 300 s | green 70, yellow 40, orange 20 |
| clutch | density floor and compare | density `keep` | same counts and 3600 s window. `flat_s` 300. Merge drops the ladder, `timed_out_s`, and `other_s` | density bands |
| nidhi-shared | floor 0.40, compare `lt` (remaining equal to the floor stays) | `exclude` | density breaker | density bands |
| nourhelmi | floor 0.10, compare `le` | global `keep`, and `cursor` is `exclude` | density breaker | density bands |

`custom` is absent until `write_custom`. A save replaces only `profiles.custom` and does not rewrite the four presets. `set_routing_profile` writes `routing.profile` and no other config key. Stored `reserve_floor` is null (off) or a fraction from 0 to 1, not a percent. Zone numbers are whole percents. `effort_sent` cannot be set true. Custom breaker: `consecutive` 1–20, `hourly` 1–100, `hour_s` 60–86400, and either `flat_s` 1–3600 or a non-decreasing ladder of five whole seconds plus `timed_out_s` and `other_s` (each 1–3600). `unknown_by_harness` may name only `grok-build`, `cursor`, and `agy-gemini`, and only when the value differs from `unknown_remaining`.

`route()` reads this merged policy. A caller may pass `profile=`. The CLI commands do not.

### Candidate set

`FALLBACK` is every harness with `route` true, in config file order. `route` false harnesses are not scored, not skipped in the explanation list, and not printed. The explanation list is one row per fallback harness, not a fixed three. Adding a harness can change the length and the order. The machine file's actual order is not on file.

### GO ledger

`dry_run` only. A line must contain the substring `| GO |`, the first 12 hex characters of the packet SHA-256 (not as a prefix or suffix of a longer hex run), and the packet basename. The `.md` suffix on that name is optional. `route-choose` does not check the ledger.

### RUNS

`dry_run` only. Some line must contain the packet path or the packet basename. `route-choose` does not check RUNS.

### Dry-run HOLD

`dispatcher.py dispatch` requires `--dry-run`. It cannot send. Exit 0 only when the GO line exists, the RUNS row exists, and `ranked` is non-empty. Otherwise exit 2 and status `HOLD`. Success status text is `WOULD DISPATCH (dry-run, nothing sent)`. The printed object is passed through `redact`. `redaction_hits=` is printed after the JSON. The job id is the first 16 hex characters of SHA-256 of `<packet sha256>:run`.

`dispatcher.py live` imports `live.py` and exits with that module's code. What `live.py` returns is not on file.

### LAN

`is_lan` reads only `Placement`, `Network placement`, `Hosts`, and `Host` lines, plus an `Objective` line. No body scan. A value whose text starts with `none`, `n/a`, or `box` is not LAN. The word `LAN` on an allowed line is LAN. Address-shaped spans (dotted IPv4, or two or more colon-separated hex groups) are removed and are not a signal. On a `Hosts` or `Host` value, a token that normalises to a role from the IP schema is LAN. Roles are the first DNS label of each FQDN cell in the `Static assignments` table whose header row contains `fqdn`. The schema path is `$DISPATCH_IP_SCHEMA`, else `paths.ip_schema`. Labels `router`, `switch`, `firewall`, and `homelab` are never roles. A missing or empty schema fails closed: any remaining Hosts token outside that bare set is LAN.

If the packet is LAN, every fallback harness except `lan.harness` is skipped with code `hard: LAN work -> <harness> only (config lan.harness)`. `lan.harness` null skips every harness, `ranked` is empty, and a dry run HOLDs. The LAN harness name is not hardcoded.

### Breaker

Failure classes that can be stored: `failed_retryable`, `timed_out`, `failed_hold:usage`, `failed_hold:not_installed`, `cancelled`, `STALE`. `HEALTH_COOLDOWN_S` is `None`. The CLI does not pass `cooldown_s`, so `health_skip` does not run. Passing a non-null `cooldown_s` uses that one length for every failure class and does not apply the open or half-open checks below.

File-backed `route()` (`health` argument omitted), with `cooldown_s` left unset:

- Breaker view `open`: skip. Code `breaker open`. The harness is not scored. H is not set to 0.
- View `half_open` and `probe_held`: skip. Code `half-open busy`.
- View `half_open` and no live probe: the harness stays ranked with H 1.0. `route()` does not take the probe lock.
- View `closed`, or no row: ranked with H 1.0.

`breaker_gate` is the other entry. `open` returns `skip`. `half_open` returns `probe` when `acquire_probe` gets the lock, else `skip`. `closed` returns `go` and takes no lock. No opened function calls `breaker_gate`.

`apply_health` / `commit_health` (lock file `health.json.lock`, temp file, fsync, replace):

- Opens from `closed` when `failure_count` reaches `consecutive`, or when the number of error timestamps inside `hour_s` reaches `hourly`.
- A failure while `half_open` opens immediately, even when that is the first failure of the probe.
- A failure while `open` updates `class`, `ts`, and the timestamp list. `until` and `opened_at` stay.
- `done` while `open` does not close it.
- `done` while `half_open` sets `closed` and clears the failure count, open time, cooldown, `until`, and `open_class`.
- `done` while `closed` zeroes the failure count.
- `commit_health` returns `None` and does not write when the status is not `done` and not a failure class. `PENDING`, `REFUSED`, and `NOT_DISPATCHED` do not write health.
- Durations come from the profile. `failed_hold:usage` steps `usage_ladder_s` and increments `usage_opens`. `timed_out` uses `timed_out_s`. Any other failure class uses `other_s`. A profile with `flat_s` uses that one length for every class.
- `_record_stale_once` writes `STALE` at the deadline only when no stored `ts` is already at or after that deadline.

A caller that passes a health dict does not read `health.json`. H is then `health.get(h, 1.0)`, which can be something other than 1.0, and the breaker skip does not run. The CLI does not pass that dict.

Probe file: `<state-dir>/probes/<harness>`, contents a pid. `acquire_probe` creates it exclusively. A live pid (or a pid this user cannot signal) blocks. A dead pid file is removed and the create is retried once. `PermissionError` on the signal check counts as alive.

State dir for health, probes, leases, pending, calls, and `dispatch.log`: `$DISPATCH_STATE`, else `paths.state_dir`.

### Reserve floor

Per fallback harness, after LAN and the breaker skip. Remaining fraction: tightest allowance fraction on the newest parsed usage-ledger row for that harness (`post`, then `pre`), else the snapshot file's `remaining_pct / 100`. The snapshot fallback has no 24 h cutoff. There is no invented 0 or 100.

Allowance meters, by parser family: grok `weekly` only; cursor `included`, `auto`, and `api` (on-demand dollars are not a meter); agy `weekly`, `five_hour`, or a name ending in `.weekly` or `.five_hour`. The tightest of those percents wins.

`reserve_compare` `le` skips when remaining is less than or equal to the floor. `lt` skips only when remaining is under the floor. Floor null skips nobody. Unknown remaining (no ledger fraction and no snapshot fraction) skips only when `unknown_remaining` is `exclude`, or `unknown_by_harness` for that harness name is `exclude`. The lookup key is the harness name, not the pool string. Skip code is `reserve`.

`route()` does not read `caps.json` for this or for any other skip.

### Budget zone

Remaining percent for the zone: the same ledger allowance percent, with no age cutoff; else snapshot `remaining_pct` when `read_at` is 24 h old or newer. Older than 24 h, a missing snapshot, a non-number, or a bool is no zone. Age equal to 24 h still counts.

Bands from the profile, highest match wins: `>= green` green, `>= yellow` yellow, `>= orange` orange, else red. On the density bands, 70 is green, 40 is yellow, 20 is orange, and 19.999 is red.

Green does nothing. Yellow and orange stay ranked, append one `ZONE pool=<h> zone=<yellow|orange>` line to `usage-alerts.log`, and set `ceiling` to that zone. Red skips unless `waste_active` (expected unused and nearness to reset are both positive). Skip code is `zone red`. Green, red, and unknown write no zone line. The zone line does not sleep.

A writer `config-gap` means the snapshot file is absent. A ledger allowance percent still sets a zone and a reserve fraction. The 24 h rule does not apply to that ledger value.

### Lease

`<state-dir>/leases/<job>.json`. `lease_acquire` default TTL is 600 s. A live lease (expiry still in the future, `kill_confirmed` not set, receipt does not free it) whose `owner` differs returns false and does not replace the file. The same `owner` string deletes the file and acquires again. Two creators race with `O_EXCL`; the loser is refused. `lease_release` deletes only for the owning string, unless `kill_confirmed` is set, in which case the file stays and the flag is written. `lease_extend` rewrites `expiry` and an optional receipt, and refuses a different owner or a missing file.

`route(job=...)` treats `lease_held` as a hard stop: after scores are built, `ranked` is cleared, explanations lose their score fields, `decided_by` is `hard: lease held -> no reroute`, and effort is not written. `route-choose` does not pass `job`, so it does not apply this stop. `dispatch --dry-run` does.

Acquire time is the `acquired` field, else older files' `start`.

### Pending wait

`<state-dir>/pending/<job>.json`. `pending_held` is read-only. It holds the job when the file loads, `status` is not `done`, the receipt does not free it, and `now < deadline`. A missing file, a broken file, a missing deadline, or `status` `done` does not hold. `route()` ORs this with the lease: either one clears `ranked`. No opened function writes `status: done` back to this file.

### Receipt free

`_receipt_frees` is true only when the path is a regular file, non-empty, mtime is at or after the acquire time (lease) or the `submitted` time (pending), and some line starts with `Result:`. `OSError`, `TypeError`, and `ValueError` do not free. A partial file, an older file, a directory, or a file with no `Result:` line does not free.

`poll_async` is looser and does not use that test. If `receipt` is set and `os.path.exists` is true, the in-memory result is `done`, health records `done`, and the last 2000 characters of the file are redacted. The pending file on disk is not rewritten. A receipt that exists but fails `_receipt_frees` can poll as `done` while `pending_held` still blocks reroute until the deadline.

### Usage term

`usage_for` reads `<usage-dir>/<harness>.json` only. It does not read the usage ledger. The reserve and the zone do read the ledger first. Those three numbers can disagree.

- No usage directory, or a directory with no snapshot and the writer is not in config-gap: U = 0.3, state `unknown`.
- Directory exists, snapshot missing, and `usage_writer` would report the declarations unset for that harness: U = 0, state `config-gap`. A harness name the writer does not know is not this gap. `usage_writer.py` was not opened. The dispatcher text names the unset fields as allowance, `window_len_h`, and `reset_at`. `MIN_ELAPSED_H` is used and its value is not on file.
- Snapshot age > 24 h: U = 0.3, state `unknown(>24h)`. Age equal to 24 h is not this case.
- Otherwise remaining fraction `rem` = `remaining_pct / 100`. U is not clamped to 1.
- No burn, or a CLI reset that is missing, the string `unknown`, or a bare 10-character date: U = `rem` (waste term omitted, burn is not replaced with 0).
- A date-only reset stored by the usage layer as `...T00:00:00+00:00` is longer than 10 characters and is scored.
- No CLI ledger row: the snapshot's `reset_at` is used.
- When burn is known: `eu` = `rem - (burn_pct/100) × hours_to_reset`, and hours to reset are floored at 0. If `eu > 0` and `window_len_h > 0`, nearness `prox` = `min(1, max(0, 1 - hours_to_reset/window))` and `U = rem × (1 + 0.2224 + eu × prox)`. Otherwise U = `rem`.
- After that, age > 6 h and at or under 24 h multiplies U by 0.5 and the state is `stale`. Age equal to 6 h is not halved.
- `waste_active` is `eu > 0` and `prox > 0`. That is the only red-zone exception.
- The printed row rounds U to 3 decimal places and the score to 4. Sort uses the rounded score.
- `count == 0` on the counter is a real observed burn of 0. A missing counter is not a rate. The observed rate is percent per hour, elapsed floored at the writer minimum. A positive count with no allowance uses snapshot remaining only when that used-fraction is positive.

`phase1` is true when every still-ranked row has a usage state that starts with `unknown`. It is computed after a lease or pending wipe. An empty `ranked` makes `phase1` true even when the wipe, not unknown usage, cleared the list. `usage-snapshot`, `route-choose`, and `dispatch` print `PHASE 1: no usage snapshots -> routing by ability alone (U=0.3 neutral default, CA L2)` when their check says so. That path still multiplies U by 0.3. It is not the ability-only basis.

### Ability-only rescore

When `ranked` is non-empty and every scored row has usage state `config-gap`, each score is replaced with `A^0.6 × H` (U dropped). `basis` is `ability-only`. Otherwise `basis` is `usage`, and a single config-gap harness keeps U = 0, so its score is 0 when A is not null. `basis` is decided before a lease wipe and is not cleared by the wipe.

### Tie and fallback

Known scores sort high to low. Unknown scores (A is null) stay behind them. All scores unknown: file order, `decided_by` `all scores unknown -> fallback order`. A tie within `1e-9` on the normal path: `score tie -> fallback order`. On the ability-only path the sort key is score, then lowest counter count (`<usage-dir>` counter via `usage_writer`, or 0), then file order. If the top two scores tie and their counts differ, `decided_by` is `score tie -> lowest recent use`. File order is not the Grok, Cursor, AGY order unless the config file lists them that way. That file was not opened.

### Task type

First match on the classified text wins, else `code_edit`:

| type | pattern |
|---|---|
| browser | `browser`, `web page`, `website`, `site playbook` (word-bounded as written in `TYPES`) |
| research | `research`, `eval`, `read-only`, `summary` / `summaries` / `summarize` / `summarise` |
| refactor | `refactor`, `repo-wide` |
| code_edit | `code`, `build`, `script`, `fix` |

If any `Objective:` line exists, only those lines are classified, after negated clauses are removed. With no Objective, the whole packet is used except sections whose heading matches `Basis`, `Input`, `Inputs`, `Boundaries`, `Gates`, `NEVER`, `NOT covered`, `Out of scope`, `Anti-jobs`, `Scars`, `Reviewer notes`, or `Sources`. A later heading resumes classification.

Negated clauses drop from the negation word through the next `.`, `;`, `!`, `?`, or end of line. The words are `no`, `not`, `never`, `nor`, `without`, `don't`, `do not`, `does not`, `must not`, `cannot`, `can't`. A whole line matching `barred`, `forbid…`, `untouched`, or `stays off` / `stays flagged` is dropped.

Ability A is `capability-map.json[<harness>][<task type>]`. Null A makes a null score. The map's numbers are not on file. For the printed `host` and `route_via` labels, the map wins over the config when the map value is truthy. Those labels do not change the rank. Where the process runs is only `run_host`.

### Effort

Not a skip and not a score term. `effort_sent` stays false, so no effort flag is added to an argv. Auto word: two or more distinct path keys in the Objective lines (or in the classified text when there is no Objective) is `multi-site`; a `Boundaries` or `Gates` body that still has a positive word after negation is `constrained`. One of those facts stores `medium`. Both store `high`. The path matcher is backtick text or a path whose suffix is `py`, `pyw`, `md`, `json`, `js`, `mjs`, `cjs`, `ts`, `tsx`, `css`, `html`, `htm`, `sh`, `toml`, `yml`, `yaml`, or `txt`. A caller-supplied word is kept as `stored`. A yellow or orange `ceiling` removes the word, keeps it as `effort_requested`, and sets `effort_why` to `clipped-yellow` or `clipped-orange`. A skipped harness is not in `ranked` and is left alone. Effort is not applied when a lease or pending wait cleared the rank.

### Caps

Not a gate. `route()` accepts `caps` and does not read them. `enabled`, `daily_cap`, `used_today`, and `test_call_cap` do not skip and do not refuse. `_cap` turns a positive integer into a number and turns missing, null, 0, and unparsable values into `None`. `call()` never compares `used()` with that number. `calls.json` is incremented only after the refuse checks, including when the process then fails. Nothing in the opened code resets `used_today`.

### Invoke refuses

`harness_call.call` order after KILL:

1. Async harness (`async` true in config): `submit_async`. No sync timeout. A packet whose text matches `redact_text` returns `REFUSED`, reason `packet has redaction hits`, and writes nothing. An existing pending file is polled instead of rewritten. Otherwise a `PENDING` record is written. Default deadline is 30 minutes (`deadline` = now + `deadline_min` × 60).
2. Sync, invoke template present, packet omitted: `REFUSED`, reason `no packet`.
3. No argv (no template, or no resolved bin): `NOT_DISPATCHED`, reason `no invoke path on this host`. No health write. This is not only `invoke` null. `_template` is null when `invoke` is null or when `bin` does not resolve.
4. Forbidden flag: `REFUSED`, reason `forbidden flag <name>`. No health write.

Forbidden tokens: exact `-f`; `--dangerously-skip-permissions`, `--mode`, `--force`, `--yolo`, including `=value` and a prefix of at least 5 characters (`--mod`, `--dangerously`). A `--` token stops the scan. Later tokens are packet text.

`WALK_STATUSES` is `failed_retryable`, `timed_out`, `failed_hold:usage`, `failed_hold:not_installed`. The comment says the live walk moves only for those and that every other status stops. `NOT_DISPATCHED`, `cancelled`, `STALE`, `done`, `PENDING`, and `REFUSED` are outside that set. The walker that calls harnesses was not opened.

### Process result

Sync timeout is `timeout_s` from the harness, else 60 s. `stdin` is `DEVNULL`. `TimeoutExpired` maps to `timed_out`. `FileNotFoundError` maps to rc 127, then `failed_hold:not_installed`, and this path does record health and did increment `calls.json`.

`exit_map`, in order: timeout; else if lowercased stdout+stderr contains `quota`, `rate limit`, `429`, `resource_exhausted`, `usage limit`, or `credits`, status `failed_hold:usage` (this wins over rc 0); else rc 0 is `done`; rc 124, 137, -9, or -15 is `cancelled`; rc 126 or 127 is `failed_hold:not_installed`; anything else is `failed_retryable`.

The returned stdout and stderr are the last 2000 characters, after redaction. `usage_layer.run_request` is a different caller: it runs the request argv with a 300 s group timeout, reads usage before and after in the same thread, and always appends a ledger row. `critical` is stored. Nothing is throttled. `GrokSession.ask` defaults to 600 s. Those are not the 60 s harness timeout.

### Cursor local checks

Only when the harness name is `cursor` and `run_host` is not ssh. `agent_guard` warns on stderr when `agent` on `PATH` does not resolve under `/.grok/` to a basename starting with `grok-`. It does not block and does not fix. If `argv[0]` is not an existing path, the return is `failed_hold:not_installed` before `calls.json` is incremented and before health is written. After the process, rc other than 0 or null plus the text `not logged in` adds reason `cursor-agent not logged in`. The status is still whatever `exit_map` returned.

`bin_env` overrides are not special to those two names. A value is accepted only when it is absolute and `realpath` equals an allowlisted path (`bin` plus `allow_bins`). Otherwise the pinned `bin` is kept. `is_remote` uses the config `bin` string as given and does not apply the local allowlist. `~` in a remote argument is left for the remote shell.

### Remote wrap

`run_host.mode` must be `local` or `ssh`. `ssh` requires `host`. Local argv is unchanged. ssh argv is `ssh`, the configured options, optional `-t` (usage reads ask for a tty), the host, `--`, and one shell-quoted remote command. `remote_cwd`, when set, is a `cd` in front of that command. The ssh binary is `ssh.bin` from config, default `ssh`.

### Usage read

`read_usage` does not invent a number. No parser, or no binary and no injected capture: state `unknown`, `parse_ok` false, empty pools. An exception: state `read_error`, `error` the exception class name, `parse_ok` false. A screen that does not contain the primary meter: state `parse_failed`. A good primary remaining percent: state `read`, `parse_ok` true.

A folder-trust prompt matches `trust this/the folder/directory/workspace` or `do you trust`. The reader sends Esc, does not send Enter, and raises `TrustPromptRefused`, which becomes `read_error`. The same check runs again after the keys and before Enter. `CliExitedEarly` is raised when the child has exited before the screen is captured; `read_usage` still stores `read_error`, not `parse_failed`. `ReaderCancelled` is the same `read_error` path. The opened reader never sets state `read_failed`. No opened function waits 45 s. `ReaderCancel`'s docstring names a 45 s limit. `pty_capture` uses a 9 s boot and a 10 s capture after Enter.

`log_only_pools` are logged, not routed, and have no CLI reader. Readings for them stay `unknown`. Pools are one per config harness that has a pool, plus each log-only pool. The opened code does not merge two harnesses onto one shared meter by itself; the config `pool` string is the id.

`record_usage_round` reads `/usage` for each harness that has a parser and appends one ledger row with `event` `usage_round`. It does not send a prompt and does not write a usage snapshot. `run` on the usage-layer CLI does send a prompt.

Ledger path: `$USAGE_LEDGER`, else `<state-dir>/usage-ledger.jsonl`. Alert path: `usage-alerts.log` beside that ledger. Alert levels are 75% used and 90% used. Unknown used writes no alert line. The line does not block. A failed pre or post read still produces a row; `parse_ok` on that row is true only when both sides parsed. The flagged text is `unreadable usage: pre/post not parsed (not recorded as 0)`.

`reset_of` turns a 10-character date into `T00:00:00+00:00` and marks it date-only. That expanded value is what `latest_reset` returns, so the dispatcher scores it (see the usage term).

### Redaction

Patterns: `bearer` plus a token; a PEM private key block; prefixes `sk`, `pk`, `ghp`, `gho`, `xoxa`, `xoxb`, `xoxp`, `AKIA`, or `AIza` plus at least 10 more characters; a hex run of 20 or more. A string that is only 12 or 64 hex characters is kept when the field name is `sha`, `sha256`, `packet_sha`, `receipt_sha`, or `commit`.

`dispatch --dry-run` redacts its JSON. `route-choose`, `usage-snapshot`, `capmap`, and `adapters` do not. Async submit scans the packet text and can refuse. The sync `call` path puts the packet text into the argv and does not scan it first.

### Harness add, edit, remove

Protected names that `remove_harness` refuses: `grok-build`, `cursor`, `agy-gemini`, `grok-bot`. `add_harness` copies family `grok`, `cursor`, or `agy` (those map to `grok-build`, `cursor`, `agy-gemini`) under a new slug `^[a-z][a-z0-9-]{0,40}$`, sets `pool` to the new name, and copies that family's capability-map row. `route` true is refused when the copy has neither `bin` nor `invoke`. The call path still needs both a resolved bin and an invoke template or the result is `NOT_DISPATCHED`. `update_harness` may change only `route`, `account`, and `timeout_s`. Account is one line of at most 80 characters. Timeout is null or a whole number from 1 to 86400. A bin path, when set on add, has no spaces or shell marks and is at most 240 characters. The opened code does not write `caps.json`.

### Log line shape

`dispatch_log_line` appends `job=<job> harness=<h> start=<iso> end=<iso> before=<slot> after=<slot>` to `<state-dir>/dispatch.log`. The slot is `config-gap`, `missing`, or a remaining percent. No opened function calls `dispatch_log_line`.

### Listing filter

`corpus()` lists `*.md` under `paths.packets_dir` and drops names matching `*.bak*`. `main` does not call it. It is not a route skip.

## Not gates

These appear in config or constants and do not skip, refuse, or sleep in the opened code: `caps.json` (`enabled`, `daily_cap`, `used_today`, `test_call_cap`); label fields `owner`, `off`, `account`, `subscription`, `desktop_only`, `host`, `route_via`, `usage.source`, `usage.report_step`; the effort word; `effort_sent` (forced false); `THROTTLE_PCT` (`None`); `HEALTH_COOLDOWN_S` (`None` on the CLI path); `agent_guard`; the green zone; yellow and orange other than the alert line and the effort clip; the lease `heartbeat` field (stored, never refreshed here).

## Sentences that disagree with the opened code

1. `README.md` first-run paragraph quotes the phase note as `PHASE 1: no usage snapshots -> routing by ability alone`. The code string continues ` (U=0.3 neutral default, CA L2)`. That note is the unknown-snapshot path, which still multiplies by U = 0.3. It is not the config-gap ability-only score.

2. `README.md` routing step 2, `USAGE.md` "The score is `A^0.6 × U^0.4 × H`", and `docs/TERMINOLOGY.md` score row give that product as the score. When every scored harness is `config-gap`, `route()` replaces it with `A^0.6 × H` and sets `basis` to `ability-only`.

3. `README.md` "Fallback order (route candidates in config file order) is used only on an exact tie or when every score is unknown." `docs/TERMINOLOGY.md` fallback-order row says the same. On the ability-only path a tie goes to the lowest usage-counter count, then file order. A tie is an absolute difference under `1e-9` on scores already rounded to 4 decimal places.

4. `README.md` "U = usage headroom from the latest snapshot (unknown, or older than 24 h = 0.3 neutral)". `docs/TERMINOLOGY.md` usage-headroom row is the same shape. Age over 6 h and at or under 24 h multiplies U by 0.5 (`stale`). A present usage directory, a missing snapshot, and a writer config-gap set U = 0. Age equal to 24 h is not the unknown bucket. Age equal to 6 h is not halved. U is not clamped to 1. Reserve and zone remaining come from the ledger first; U does not.

5. `README.md` "Unknown remaining, a writer config-gap, and a snapshot older than 24 h have no zone." A newest parsed ledger allowance percent sets the zone with no age cutoff, including when the snapshot is missing or older than 24 h.

6. `README.md` "The route object explains each of the three harnesses", `USAGE.md` "one pool at a time (`grok-build`, `agy-gemini`, `cursor`)", and `USAGE.md` "explain each of the three harnesses". `route()` walks every `route: true` harness in config file order. That order is not hardcoded. `route: false` harnesses are absent from the explanation list. The length is not fixed at three.

7. `README.md` glossary lease: a second router cannot take the job until release, expiry, or a confirmed kill. A receipt that passes `_receipt_frees` also frees it. The same owner string deletes a live lease and acquires it again. `pending_held` blocks reroute as well, and its receipt is compared to `submitted`, not to the lease acquire time.

8. `README.md` glossary packet row and `docs/TERMINOLOGY.md` packet row: the `Objective:` line is what gets classified / sets the task type. With no Objective, classification uses the rest of the packet. `README.md` task-type sentence lists the skipped headings as Basis, Input, Boundaries, NOT covered, Out of scope, Scars, and Sources. The code also skips `Inputs`, `Gates`, `NEVER`, `Anti-jobs`, and `Reviewer notes`.

9. `README.md` LAN sentence: the word `LAN`, or a host that names a role in the `ip_schema` table. When the schema is missing or empty, a `Hosts` or `Host` token other than `router`, `switch`, `firewall`, or `homelab` is still LAN. A value that starts with `none`, `n/a`, or `box` is not LAN. Address-shaped spans are ignored.

10. `README.md` glossary and adding-a-harness step 1, and `docs/TERMINOLOGY.md` `NOT_DISPATCHED` row: the harness has no `invoke`, or `invoke` null. `NOT_DISPATCHED` is also returned when an invoke template is set and the bin does not resolve.

11. `README.md` "All output passes through redaction." `route-choose`, `usage-snapshot`, `capmap`, and `adapters` print without `redact`. `dispatch --dry-run` redacts. `harness_call.call` redacts the captured tails. Sync `call` does not scan the packet before it builds the argv.

12. `README.md` "A packet whose text matches any pattern is refused before any call: exit 8." `docs/TERMINOLOGY.md` redaction row says a packet that contains one is refused (exit 8). The opened sync path does not scan. The opened async path returns `REFUSED` and writes no file. No opened file calls `sys.exit(8)`.

13. `README.md` adding-a-harness: `harness_call.py` lines ~69–70 are pinned binaries and env overrides for `grok-build` and `cursor` only. Those lines are name aliases. Every harness with `bin_env` goes through `_pinned_bin`. The same paragraph's lines ~229–249 are not where the cursor guard lives. The guard and the missing-binary return are at lines 215–218. The not-logged-in reason is at line 230.

14. `README.md` routing step 2, `USAGE.md` breaker bullet, and `docs/TERMINOLOGY.md` breaker row state the 5/10/20/40/60 s ladder, the 30 s timeout, and the 300 s other class with no profile qualifier. Those numbers are the density breaker. `nidhi-shared` and `nourhelmi` inherit them. `clutch` uses one 300 s `flat_s` for every failure class and drops the ladder. A custom profile can set other counts, another hour window, and other durations. `USAGE.md`'s reserve bullet does state the clutch cooldown. `README.md` qualifies the 0.10 floor as density in the same paragraph and does not qualify the ladder.

15. `README.md` "One or two failures leave it ranked. Three consecutive failures, or five failure timestamps in the last hour, open it." `USAGE.md` and `docs/TERMINOLOGY.md` say the same open rule. A failure while the view is `half_open` opens on that failure, without waiting for three or five. `USAGE.md` also says a `done` while the breaker is still open does not close it, which matches `apply_health`. `README.md` and `docs/TERMINOLOGY.md` do not say that. While the view is `open`, a later failure does not move `until`.

16. `USAGE.md` first paragraph: `<state-dir>` defaults to `<dispatcher-dir>/state`. The opened code uses `$DISPATCH_STATE` or `paths.state_dir`. It has no hardcoded `<dispatcher-dir>/state` default.

17. `USAGE.md` config section points at README "Filling in densityrouter.config". `README.md` has no heading by that name. The section is "The config".

18. `README.md` "The router depends on exactly one external input: `densityrouter.config` (plus the two data files `capability-map.json` and `caps.json`...)". `route()` also requires the defaults file (`densityrouter.defaults.json`, or `$DENSITYROUTER_DEFAULTS`). A missing defaults file is not the exit 9 config error.

19. `README.md` and `USAGE.md` call the reserve lever "on or off, and the percent". The value `normalize_profile` stores is null or a fraction from 0 to 1. Zone bands are the values stored as percents. Whether the page converts a typed percent before that call is not on file.

20. `README.md` usage-logging bullets: each live call reads `/usage` in background threads, reads never block, and a failure, a throw, the 45 s limit, or `CliExitedEarly` is logged as `read_failed`. `read_usage` sets `read_error` on an exception (the `error` field is the class name, including `CliExitedEarly`), `parse_failed` when the screen does not parse, and `unknown` when there is no parser or no binary. `run_request` reads usage in the same thread and blocks that call. No opened function implements a 45 s timer. `usage_layer.py`'s `CliExitedEarly` docstring also says `read_failed`, which the return value does not set.

21. `README.md` glossary `NOT_DISPATCHED` ("unpinned routing walks past it") and the retryable sentence (unpinned `NOT_DISPATCHED` walks; done, `PENDING`, and every other status stop). `WALK_STATUSES` does not include `NOT_DISPATCHED`. The comment above that set says every other status stops the walk. The walker was not opened, so this sentence is not disproved by a caller in the opened files. Do not drop the README walk claim from this leaf alone.

## Comments in the opened code that disagree with that code

- `dispatcher.py` module text says the LAN law is "LAN -> Grok Build" and that fallback order is "Grok Build > Cursor > AGY/Gemini". The LAN harness is `lan.harness`. Fallback order is the file order of `route: true`.
- The same file's phase note says "routing by ability alone" for the U = 0.3 path. The path that drops U is the all-`config-gap` basis `ability-only`.
- `usage_layer.py` `CliExitedEarly` says the read is logged as `read_failed`. `read_usage` stores `read_error`.

## Not on file

Not in the named files, so not used as fact here:

- `live.py`, `usage_writer.py` (beyond the calls and field names the dispatcher states), `panel.py`, `panel.html`, `meter_ledger.py`, `capability-map.json`, `caps.json`, `densityrouter.config`, `densityrouter.config.example`, `usage-schema.json`, and the tests.
- Whether `live.py` exits 5, 6, 7, or 8, turns on for `<state-dir>/LIVE`, walks with a wider set than `WALK_STATUSES`, calls `breaker_gate`, calls `dispatch_log_line`, or rewrites a usage state to `read_failed`.
- The 45 s reader limit as a running timer. The docstring names it. The kill call site is not in the opened files.
- Background threads that read `/usage` without blocking a live call.
- The control page's bind address and port 8941.
- `README.md` "live.py line ~174" and the persistent session being only for `grok-build`.
- CPython 3.13.5 and 3.14.4 as tested versions.
- The `<state-dir>/jobs/` directory and who creates `<state-dir>/LIVE`.
- The numeric value of `usage_writer.MIN_ELAPSED_H` and the body of `usage_writer.missing`.
- Ability numbers in the capability map, the configured `lan.harness`, the configured fallback order, and the real bins.
- Who writes `status: done` onto a pending file. `poll_async` does not.
