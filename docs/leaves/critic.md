# Critic

Review snapshot from before the docs were corrected. Read `README.md` and `USAGE.md` for the current rules.

Judged the four opened docs against the named code that was open at the end of this pass. Docs were not edited.

Snapshots: `dispatcher.py` mtime 2026-12-03 01:59:33, 1383 lines, parses. `harness_call.py` mtime 2026-12-03 01:56:30, parses. `drconfig.py`, `usage_layer.py`, and `densityrouter.defaults.json` did not change during the read. `build_argv` is not mid-edit in that snapshot: the function is complete, and the docstring matches the loop. An earlier read of the same file (mtime 2026-12-03 01:52:44) inserted `--effort` before the first `{prompt}` slot. The judged function inserts the pair immediately before a `-p` token, and inserts nothing when the template has no `-p`. `call` in that snapshot still does `build_argv(harness, f.read())` and does not pass `effort`.

`dispatcher.py` also changed during the read. The first search showed `apply_effort` at line 686 and no `packet_select`. The judged snapshot has a finished `packet_select`, `_fallback_name`, `_promote_ranked`, and the `route()` use of them. That block is not a half-written function.

A fact that is not in those named files stays not on file. `live.py`, the tests, the other leaves, the body of `usage_writer.py`, ability numbers, and the machine config were not used as evidence. `check_pin` is not in the named files.

`docs/leaves/INDEX.md` has no sentence the opened code disagrees with.

## Sentences the opened code disagrees with

### Effort flag (`harness_call.py` `build_argv`)

Opened `build_argv` adds `('--effort', word)` immediately before `-p` when `effort` is a non-empty string: any word for `grok-build`; only `low`, `medium`, `high`, `xhigh`, or `max` for `agy-gemini`; never for `cursor`. `effort_sent` in `drconfig.py` and `densityrouter.defaults.json` is still forced false. The opened `call` does not pass `effort`, so that path does not add the flag.

- `README.md`: "The word does not change `task_type`, `decided_by`, rank order, or score, and `build_argv` is unchanged." The `build_argv` clause disagrees. The word still does not change `task_type`, rank, score, or `decided_by` in `apply_effort` and the score.
- `README.md`: "`effort_sent` stays false, so no effort flag is added to an argv." The flag stays false. The "no effort flag" clause disagrees with `build_argv`.
- `README.md`: "The argv for these packets also does not contain the words `medium`, `high`, `max`, `low`, or `xhigh`." Disagrees when `build_argv` is called with that word and the template contains `-p`.
- `README.md`: "Real CLI flags, including any `--effort` an installed CLI accepts, are not on file." `--effort` is in the opened `harness_call.py`.
- `README.md`: "This router does not send one." Disagrees with `build_argv`. It does not disagree with the opened `call`, which does not pass `effort`.
- `USAGE.md`: "It does not change the score or the argv." The score clause still matches. The argv clause disagrees with `build_argv`.
- `USAGE.md`: "No effort flag is sent." Disagrees with `build_argv`. Same `call` caveat.
- `docs/TERMINOLOGY.md` effort row: "It does not change `task_type`, rank, score, or argv." The argv clause disagrees with `build_argv`. The other clauses still match.
- `docs/TERMINOLOGY.md` effort row: "No effort flag is sent." Disagrees with `build_argv`. Same `call` caveat.
- `docs/TERMINOLOGY.md` effort_sent row: "No effort flag is added to an argv." Disagrees with `build_argv`. "It stays false. It cannot be set true." does not disagree.

### Packet `Harness` / `Model` / `Effort` / `Difficulty` (`dispatcher.py` `route`)

After scores are sorted, if the job is not held and a packet `Harness:` or `Model:` line names a ranked `"route": true` harness, `_promote_ranked` moves that row first and sets `decided_by` to `packet harness -> <name>`. A packet `Effort:` or `Difficulty:` word is stored on every ranked harness that has no `effort=` dict word, with `effort_why` `stored`.

- `README.md`: "`decided_by` starts with `score` on an ordinary route." Disagrees when that promotion runs. The string does not start with `score`.
- `README.md`: "Who ranks first is the score, not a hardcoded name." The first ranked harness is then the packet name, not the score winner, when that row was not already first. It is still not a hardcoded Grok, Cursor, AGY order.
- `USAGE.md`: "`decided_by` starts with `score` on an ordinary route." Same disagreement.
- `README.md`: "A caller word is source `stored`. It replaces the automatic word on that harness only, including when the caller word is lower (`low` on `grok-build` while the others stay `medium` / `multi-site`)." The dict example still matches. A packet `Effort:` or `Difficulty:` word is not limited to one harness.
- `USAGE.md`: "A caller word is `stored` on that harness only and replaces a higher automatic word." Same disagreement for a packet `Effort:` or `Difficulty:` word.

### `usage_for` and the ledger

`_usage_math` takes `remaining_pct` from `<usage-dir>/<harness>.json`. It also calls `_cli_reset`, which calls `usage_layer.latest_reset`, which reads the usage ledger. The waste-term reset can come from that row.

- `docs/TERMINOLOGY.md` usage headroom row: "the usage term of the score, from `<usage-dir>/<harness>.json` only."
- `docs/TERMINOLOGY.md` usage headroom row: "It does not read the usage ledger."
- `docs/TERMINOLOGY.md` usage snapshot row: "`usage_for` reads only that file."
- `README.md`: "`usage_for` reads `<usage-dir>/<harness>.json` only."
- `README.md`: "It does not read the usage ledger."
- `USAGE.md`: "U is read from the snapshot file only."

The following nearby sentences were not named: reserve and zone still read the newest ledger allowance first, and those values can still disagree with snapshot `rem`.

### `classify` return

Opened `classify` returns a bare string (`return t` or `return "code_edit"`). It does not return a tuple.

- `docs/TERMINOLOGY.md`: "Whether `classify` returns a bare string or a tuple is not on file."
- `USAGE.md`: "Whether `classify` returns a string or a tuple is not on file."
- `README.md`: "Whether `classify` returns a bare string or a tuple is not on file."

"The test accepts either." was not named. The tests were not opened.

### `/proc`

- `README.md`: "`/proc` is not in the opened files." `usage_layer.py` `_proc_start` and `reap_cwd` read `/proc`.

### Reserve floor null

`_reserve_reason` returns `reserve <h> remaining unknown` when remaining is null and `exclude_unknown` is true, before it looks at the floor. A null floor skips nobody only on the numeric comparison. `nidhi-shared` has `unknown_remaining` `exclude`. `nourhelmi` sets `cursor` to `exclude`.

- `README.md`: "Floor null skips nobody for reserve."
- `USAGE.md`: "`reserve_floor=None` turns off only this skip." It does not turn off that unknown-remaining reserve skip.

### Explanation `remaining_pct`, and which ledger row

`_facts` sets `remaining_pct` from `pool_remaining_fraction`, which is `latest_allowance_percent` else the snapshot. `latest_allowance_percent` keeps a row when `harness` equals the name or when `pool` equals the name.

- `README.md`: "A ranked item has `harness`, `pool` (the config pool for that harness), `ranked`, and `remaining_pct` from that harness's snapshot." The source is the ledger allowance percent first, not the snapshot only.
- `README.md`: "Remaining fraction: the tightest allowance fraction on the newest parsed usage-ledger row for that harness (`post`, then `pre`), else the snapshot file's `remaining_pct / 100`." A row whose `pool` equals the harness name is used even when `harness` does not.

### `harness_call.py` line numbers

Judged file: lines 69–70 are `GROK_BUILD_BIN` and `CURSOR_BIN`. The cursor guard is lines 237–238. The missing-binary return is lines 239–240. The not-logged-in reason is line 252.

- `README.md`: "The guard and the missing-binary return are at `harness_call.py` lines 215–218. The not-logged-in reason is at line 230."
- `README.md`: "`harness_call.py` lines ~69–70 are name aliases." They are not name aliases. The same bullet's claim that every `bin_env` harness goes through `_pinned_bin` was not named.
- `README.md`: "`harness_call.py` lines 215–218: the cursor guard and the missing-binary return. Line 230: the not-logged-in reason."

### `DISPATCH_LIVE` and pin exit 7

Opened `dispatcher.py` help text, not an `os.environ` read and not `sys.exit(7)`: live help is "offline unless env DISPATCH_LIVE is exactly 1"; `--harness` help is "refusal exits 7". `main` exits with whatever `live.run` returns. `live.py` was not opened. No opened function reads `DISPATCH_LIVE`.

- `USAGE.md`: "`DISPATCH_LIVE` is not in the opened code."
- `USAGE.md`: "Its effect is not on file." The help string states that effect. No opened function implements it.
- `USAGE.md` environment row: "`DISPATCH_LIVE` | not in the opened code. Not on file."
- `README.md`: "`DISPATCH_LIVE` is not in the opened code."
- `USAGE.md`: "Do not read an exit 5, 6, 7, or 8, a `LIVE` file, or `DISPATCH_LIVE` as an opened-code fact." Disagrees for exit 7 and `DISPATCH_LIVE` because those help strings are opened code. Exits 5, 6, and 8, and a `LIVE` file, were not in the named files.
- `README.md`: "Exits 5, 6, 7, and 8, the `<state-dir>/LIVE` file, and `DISPATCH_LIVE` are not opened-code facts." Same split.
- `docs/TERMINOLOGY.md`: "The process exit code of a refused pin is not on file." The `--harness` help says refusal exits 7. `check_pin` is not in the named files.
- `README.md` HOLD row: "A pin's process exit code is not on file." Same help string.

### No-Objective heading `Source`

`CLS_SKIP` uses `Sources?`, so a heading `Source` is skipped as well as `Sources`.

- `docs/TERMINOLOGY.md`: "With no Objective, the rest of the packet is classified except headings `Basis`, `Input`, `Inputs`, `Boundaries`, `Gates`, `NEVER`, `NOT covered`, `Out of scope`, `Anti-jobs`, `Scars`, `Reviewer notes`, and `Sources`."
- `USAGE.md`: "With no Objective, the whole packet is used except headings `Basis`, `Input`, `Inputs`, `Boundaries`, `Gates`, `NEVER`, `NOT covered`, `Out of scope`, `Anti-jobs`, `Scars`, `Reviewer notes`, and `Sources`."
- `README.md`: "With no Objective, the whole packet is used except sections whose heading matches `Basis`, `Input`, `Inputs`, `Boundaries`, `Gates`, `NEVER`, `NOT covered`, `Out of scope`, `Anti-jobs`, `Scars`, `Reviewer notes`, or `Sources`."

### Rollup pools

- `README.md`: "Pools are one per config harness that has a pool, plus each log-only pool." Opened `POOLS` is the `log_only_pools` names plus `C.routed()` names. A harness with a pool and `"route": false` is not a `POOLS` key. `HARNESS_POOL` is the closer set. `rollup` iterates `POOLS`.

### Browser pattern list

- `USAGE.md`: "First match wins, else `code_edit`: browser (`browser`, `web page`, `website`, `site playbook`); research (`research`, `eval`, `read-only`, `summary` / `summaries` / `summarize` / `summarise`); refactor (`refactor`, `repo-wide`); code_edit (`code`, `build`, `script`, `fix`)." Opened `TYPES` browser is `\bbrowser\b|\bweb ?pages?\b|\bwebsite\b|\bsite playbook\b`, so `webpage`, `webpages`, and `web pages` also match. The README row that says the browser words are "word-bounded as written in `TYPES`" was not named.

### Redaction keep-rule

- `README.md`: "prefixes `sk`, `pk`, `ghp`, `gho`, `xoxa`, `xoxb`, `xoxp`, `AKIA`, or `AIza` plus at least 10 more characters." The opened pattern requires those 10 characters to be in `[-_A-Za-z0-9]`, not any characters.
- `README.md`: "A string that is only 12 or 64 hex characters is kept when the field name is `sha`, `sha256`, `packet_sha`, `receipt_sha`, or `commit`." The keep is `SHA_RE`, exactly 12 or 64 lowercase hex. A 64-character uppercase hex string in one of those fields is not kept.

## Not named

Score formula, profile floors, breaker durations, zone bands, dry-run exits 0 and 2, KILL exit 3, `effort_sent` staying false, and the phase-note versus `ability-only` split were not named. They match the opened code. `INDEX.md` named nothing.
