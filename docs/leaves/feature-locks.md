# Feature locks

Review snapshot from before the effort flag was sent. Read `README.md` and `USAGE.md` for the current rules.

Scan this leaf for behavior locked by the opened tests. Prose checked: `README.md`, `USAGE.md`, and `docs/TERMINOLOGY.md`. A lock those three do not state is under [Not in the prose docs](#not-in-the-prose-docs). A claim the opened tests do not establish, including a fact in neither place, is under [Not on file](#not-on-file).

Opened tests, and the command each file names (the classifier file names none):

| file | what it locks |
|---|---|
| `tests/test_effort_select.py` | which facts become an effort word, and what `route` stores |
| `tests/test_effort_axis.py` | the word sits beside the harness and is not sent |
| `tests/test_circuit_breaker.py` | when a breaker opens, how long it waits, and the one probe |
| `tests/test_budget_zones.py` | green, yellow, orange, and red from remaining percent |
| `tests/test_reserve_floor.py` | the reserve skip, including which meter it reads |
| `tests/test_route_explanation.py` | the per-harness explanation object |
| `tests/test_routing_profiles.py` | density, clutch, nidhi-shared, and nourhelmi |
| `tests/test_classifier_negation.py` | a negated clause is removed, not the whole line |

The route pool in these tests is `grok-build`, `cursor`, `agy-gemini`, in that fallback-list order. `caps.json` is not a routing gate. The P1–P5 tests lock its sha256 prefix at `02a81b2eb0a8` and lock that they do not change the file.

Where the prose and a test disagree, this leaf follows the test.

## Effort word

`tests/test_effort_select.py` and `tests/test_effort_axis.py`.

The word does not change `task_type`, `decided_by`, rank order, or score, and `build_argv` is unchanged. No `--effort` flag is sent. The argv for these packets also does not contain the words `medium`, `high`, `max`, `low`, or `xhigh`. Policy `effort_sent` is false. Harness names have no `@`, and the fallback list is not `model@effort`. `build_argv` for each of the three is a non-empty list and is not `NOT_DISPATCHED`.

Facts come from `effort_facts`. The word comes from `effort_word`:

| facts | word | `effort_why` when the row keeps it |
|---|---|---|
| none | none | the four keys below are absent |
| `multi-site` only | `medium` | `multi-site` |
| `constrained` only | `medium` | `constrained` |
| both | `high` | `multi-site+constrained` |

`multi-site` means two distinct path keys.

- `Objective: fix a.py and b.py.` is two keys. One path, the same path twice, or `A.py` and `a.py` are one key. A tilde path is one key. `` `src/a.py` `` and `` `src/b.py` `` are two keys. `` `a.py and b.py` `` inside one pair of backticks is one key. `v0.2` and `A^0.6` are not paths.
- `Fix a.py. Do not edit b.py.` keeps only `a.py`.
- Paths named only under `Boundaries:` are not sites. `Objective: fix the code.` plus `Boundaries: keep a.py and b.py.` is `{constrained}` only.
- A positive section is `constrained`. `Gates: keep the public API.` is constrained with no Objective. `Boundaries: keep the citations.` on the research objective is constrained and the task type stays `research`. Two positive sections are still one fact, so the word stays `medium`. The prose "still says something" is wider than these locks.
- These are not constrained: `Boundaries:` with an empty body, `Boundaries: a.py`, a negative body (`4. Boundaries: no router, switch, or firewall writes. No LAN changes.`), and `Boundaries:` inline on the Objective line (`Objective: fix a.py. Boundaries: keep the API.`). The prose sentence "a section that still says something" is broader than this lock.
- `Objective: Refactor the repo-wide helpers.` has no facts. The prose already says a refactor line is task type `refactor`. This test also locks that the first ranked harness for that packet, at 80% remaining on all three, is `cursor`.

Stored keys, and only these four: `effort`, `effort_why`, `effort_requested`, `effort_from`. Ranked rows and explanations carry the same values.

- Kept: `effort` is the word, `effort_why` is the source, and the other two keys are absent.
- A caller word is source `stored`. It replaces the automatic word on that harness only, including when the caller word is lower (`low` on `grok-build` while the others stay `medium` / `multi-site`).
- Yellow and orange clip. The `effort` key is absent. `effort_why` is `clipped-yellow` or `clipped-orange`. `effort_requested` is the word that was removed. `effort_from` is `stored` or the automatic source (`multi-site`). The row's `ceiling` is `yellow` or `orange`. Green has no `ceiling` key and keeps `max`.
- Red with the waste term active stays ranked, keeps `medium` / `multi-site`, and has no `ceiling` key. In that test the order is `grok-build`, `agy-gemini`, `cursor` (`cursor` at 15% remaining, `burn_pct_per_h` 0, `reset_at` equal to now).
- Red without that term is not ranked, stored word or not. The skip why contains `zone red`.
- A held lease ranks nobody. `decided_by` is `hard: lease held -> no reroute`. Explanations have no `effort_why`.
- `Placement: on the LAN` plus the two-path objective ranks only `grok-build`, and only that row carries the word. The other two explanations are not ranked and have none of the four keys.
- At 80% remaining, `Objective: fix the code.` is `code_edit` and the first harness is `grok-build`. `Objective: Research the eval notes.` plus `Boundaries: keep the citations.` stays `research`, and the first harness is `agy-gemini`.

`route-choose` prints the same explanations as `route`, including `effort` and `effort_why`. The route JSON for a both-facts packet has no `difficulty`, `bpb`, `kolmogorov`, or `jev`. A stored-effort route has no `gas`, `token_multiplier`, `prompt_strategy`, `GasStellung`, or `costWeight`.

The prose already says: a caller word is kept; two distinct paths store `medium`; a Boundaries or Gates section stores `medium`; both facts store `high`; yellow and orange remove the word; the score and the argv do not change; no effort flag is sent. It does not name the keys, the path-key rules, or the clip and lease cases above. `README.md`'s route-object sentence also omits the effort word. `USAGE.md` includes it.

## Circuit breaker

`tests/test_circuit_breaker.py`. Recorded in `<state-dir>/health.json`. `HEALTH_COOLDOWN_S` is unset. Counts are per harness: three failures on `grok-build` do not create a `cursor` or `agy-gemini` row.

- One `failed_retryable` stays `closed`, `failure_count` 1, still ranked, `H` 1.0, score set, `health_gap` null, not skipped.
- Three consecutive failures open that harness only. For failures at t, t+1 s, and t+2 s, `until` is t+2+300 s. The skip why contains `breaker open`. The others stay ranked.
- A `done` while closed sets the consecutive count back to one on the next failure and keeps the hourly stamps. Five `failed_retryable` stamps open the breaker even when `failure_count` is 1. `until` is the opening stamp plus 300 s. A stamp 4000 s older is not kept, and two failures after that stay `closed` with two stamps.
- Another `cancelled` while open does not change `opened_at` or `until`.
- `failed_hold:usage` waits 5, then 10, then 20, then 40, then 60 s. None of those is 900 s. `until` is `opened_at` plus that wait. After `until`, three more `failed_hold:usage` failures open again on the next step. The test comment calls the first of those a new open. After five opens, `usage_opens` is 5. A single post-`until` usage failure is not asserted to open by itself.
- `timed_out` waits 30 s.
- `cancelled`, `STALE`, and `failed_hold:not_installed` wait 300 s. The first `failed_hold:not_installed` does not skip the harness.
- At `until` the harness is ranked again. `acquire_probe` lets one caller through. The next route skips with why exactly `breaker half-open probe busy`. A second `acquire_probe` is false until `release_probe`. The other harnesses stay ranked.
- `done` at `until` closes the breaker, sets `failure_count` to 0, and the next route has `H` 1.0.
- `failed_retryable` at `until` opens a new window: a new `opened_at`, and `until` equal to the previous `until` plus 300 s.
- `done` while `until` is still in the future stays open. Same `opened_at` and `until`.
- `record_health` of `PENDING` returns null and writes nothing.
- `check_pin` on an open breaker is refused. The why contains `breaker open`.
- A `health` dict passed into `route` does not read the file. An open harness passed as `0.5` stays ranked with `H` 0.5 and no `health_gap`.

The prose already says: one or two failures stay ranked; three consecutive, or five stamps in the last hour (USAGE and terminology say 3600 s), open it; the 5/10/20/40/60 s, 30 s, and 300 s waits; one probe, then other callers skip until it returns; a `done` while open does not close it (USAGE only); the health file and the probe lock; `HEALTH_COOLDOWN_S` stays unset. The opened breaker test does not assert the number 3600.

## Budget zones

`tests/test_budget_zones.py`. The zone is `budget_zone` of remaining percent, not of `U`.

| remaining percent | zone |
|---|---|
| 70 or more | green |
| 40 up to 70 | yellow |
| 20 up to 40 | orange |
| below 20 | red |

Locked points: 70 green, 69.9 yellow, 40 yellow, 39.9 orange, 20 orange, 19.9 red.

- Green does nothing. No zone line. A green `zone_alert_line` returns null.
- Yellow and orange stay ranked. Each writes one line in `usage-alerts.log` with `pool=<that harness>` and `zone=yellow` or `zone=orange`. The line does not name the other route harnesses.
- Red skips when the waste term is not active. The why contains `zone red` and that harness name, and not the other harness names. Locked inputs: 15% with no burn and reset in 100 h; 19% with `burn_pct_per_h` 0 and reset in 200 h (`_usage_math` then has `eu` greater than 0 and `prox` equal to 0).
- Red stays ranked when the waste term is active. Locked input: 19% with `burn_pct_per_h` 0 and reset in 1 h. The row's zone is `red`, it is not skipped, and `U` is greater than 0.19.
- Unknown remaining (`route` with no usage dir) has zone null, usage text starting `unknown`, `U` equal to `U_DEFAULT`, and no zone line. All three stay ranked.
- A snapshot 7 h old is usage state `stale` and `U` is under 0.5, but remaining 80 is still green and writes no zone line.
- `THROTTLE_PCT` is null. `usage_layer` has no `should_throttle`. Routing these zones does not call `time.sleep`. `enabled` false and `test_call_cap` 0 on a harness do not change its zone.
- A zone line may name a pool that is not in the fallback list (`logged-only`). That name is not ranked and not skipped.
- Overlap: remaining 15% with `reserve_floor` 0.25 skips for `reserve` and the why does not contain `zone red`. The same remaining with `reserve_floor` 0.05 skips for `zone red` and the why does not contain `reserve`.
- Used-percent alerts still fire. `alert_level(75)` is 75 and `alert_level(90)` is 90. A used percent of 75 writes `level=75%`. A used percent of 91 writes `level=90%`. The line names the pool.

The prose already says the four bands, that green does nothing, that yellow and orange stay ranked and write one alert, that red skips unless the waste term is active, that unknown remaining has no zone, that a config-gap and a snapshot older than 24 h have no zone (README only), that there is no sleep, and that 75% and 90% used still log. README's waste phrase is "expected unused and nearness to reset are both positive." The opened tests do not define `_usage_math`'s `eu` and `prox`.

## Reserve floor

`tests/test_reserve_floor.py`. Injected `reserve_floor` in this file is 0.25 unless a test says otherwise. That number is not the density floor. The density policy locked here is floor `0.10`, compare `le`, so remaining equal to 0.10 is a reserve skip. The `0.4` in the score is the usage exponent, not a floor.

- Above the floor, all three stay ranked and `skipped` is empty. The row's `U` is `usage_for` rounded to 3 decimals. The row's score is `round((A ** 0.6) * (U ** 0.4) * H, 4)`.
- Under the floor, only that pool is skipped. The why contains `reserve` and the harness name.
- The floor removes a score winner. Cursor's ledger meter `included` is 22% while the snapshot is 90% (`auto` and `api` are 90%). With the floor argument omitted, the density floor stays 0.10, 22% stays ranked, and cursor wins. With injected floor 0.25, cursor is reserve-skipped and that winning score is higher than the new winner. 22% is still orange, so this skip is the floor. The test comment says red is a later gate.
- The fraction is the tightest ledger meter when a ledger row exists, not the snapshot percent. `agy-gemini` meters in this test: `gemini_4_argon.weekly` at 80 and `gemini_4_argon.five_hour` at 10, so the fraction is 0.10 and the floor skips it. `grok-build` uses the `weekly` meter only: weekly at 80 keeps the fraction at 0.80 even when the snapshot is 1% and a meter named `other` is 1%. `cursor` `on_demand` dollars are not the floor; `included` at 80 with `on_demand` at 1% stays 0.80.
- Unknown remaining (`route` with no usage dir) is not a reserve skip. The fraction is null. It is not 0, 1, or 100. Usage text starts with `unknown` and `U` is `U_DEFAULT`.
- An empty usage directory is `config-gap`, not a reserve skip. `U` is 0. The fraction is null. It is not a fabricated 0 remaining.
- Passing `reserve_floor=None` turns the reserve check off and does not turn the red zone off. At 1% remaining the why contains `zone red` and does not contain `reserve`.
- The waste term does not keep a pool under the floor. Cursor at 10%, burn 0, reset in 1 h, is usage state `fresh` and `U` is above 0.10, and it is still reserve-skipped.
- `enabled` false does not reserve-skip a pool that is above the floor. The floor is not a key on `caps.json`.

The prose already says the density floor is 0.10, equality skips, unknown remaining is not a reserve skip, cursor on-demand dollars are not the floor, and the machine config does not carry the number. Terminology says "tightest remaining fraction." The meter names, config-gap, `reserve_floor=None`, and the waste interaction are not in the prose.

## Explanation

`tests/test_route_explanation.py`. `route` and `route-choose` each explain all three harnesses, ranked or not. `route-choose` prints the same `explanations`, the same `decided_by`, and the same first ranked harness as `route`. The packet text is not inside the explanations JSON.

The all-ranked case locks `harness`, `pool` (the config pool for that harness), `ranked`, and `remaining_pct` from that harness's snapshot on each of the three. The grok-build item, with its `harness` field removed, does not contain the string `cursor`. Skipped items are not asserted to carry `remaining_pct`.

Skip codes locked on the explanation, one list each:

| situation | `codes` |
|---|---|
| breaker open | `["breaker open"]` |
| probe already taken | `["half-open busy"]` |
| under the floor | `["reserve"]` |
| red, waste not active | `["zone red"]` |
| LAN, not the LAN harness | the skipped why, which contains `hard: LAN` |
| lease held | `["hard: lease held -> no reroute"]` on every item |

Those four gate codes are distinct. `half-open busy` is the explanation code. The skipped why locked in the breaker test is the different string `breaker half-open probe busy`.

A ranked item copies `A`, `U`, `usage`, `H`, and `score` from its ranked row. `usage` is the `usage_for` state. `U` is rounded to 3 decimals. The score uses the same round-to-4 formula as the reserve tests. `decided_by` starts with `score`. A skipped item has none of those five keys and does not copy the winner's score.

Yellow at 50% is ranked, `zone` `yellow`, `ceiling` `yellow`, `codes` empty. A stored `max` on that yellow row is the clip triple from the effort section (`clipped-yellow`, requested `max`, from `stored`) and has no `effort` key. Harnesses with no word have no `effort` and no `effort_why`. Green has no `ceiling` key. Orange at 30% has `ceiling` `orange`.

A held lease: `ranked` is empty, `decided_by` is `hard: lease held -> no reroute`, every item is unranked, and none of the five score keys is present.

The route JSON has no `jev`, `posterior`, `costWeight`, or `outcomeWeight`.

The prose lists pool, ranked or not, the skip code, the score terms only when the harness was scored, and (USAGE only) the effort word when one is stored. It does not list `remaining_pct`, `zone`, `ceiling`, the clip keys, the code strings, or `decided_by`.

## Routing profiles

`tests/test_routing_profiles.py`. Numbers live in `densityrouter.defaults.json`. The machine config names one profile and does not carry the floor. Stuffing `reserve_floor` 0.99 and `breaker.flat_s` 1 into the machine config is ignored.

Under the test fixture config, `routing_profile()` is `density`. Density policy locked by this test:

| key | value |
|---|---|
| `reserve_floor` | 0.10 |
| `reserve_compare` | `le` |
| `unknown_remaining` | `keep` |
| `breaker.usage_ladder_s` | 5, 10, 20, 40, 60 |
| `breaker.timed_out_s` | 30 |
| `breaker.other_s` | 300 |
| `effort_sent` | false |

`HEALTH_COOLDOWN_S` is unset. `policy("litellm")` raises `ValueError`.

- `clutch`: `breaker.flat_s` is 300 and `usage_ladder_s` is absent. Floor 0.10. Zones equal density's zones. Three failures of `failed_hold:usage`, `timed_out`, or `failed_retryable` each wait 300 s.
- `nidhi-shared`: floor 0.40, compare `lt`, `unknown_remaining` `exclude`. Remaining 40% stays ranked. Remaining 39% reserve-skips all three. Unknown remaining reserve-skips all three and the why contains `unknown`. After the ignored machine-config breaker, this policy has no `flat_s` and `other_s` is 300.
- `nourhelmi`: floor 0.10, compare `le`, `unknown_remaining` `keep`, `unknown_by_harness` is `cursor` → `exclude`. Unknown remaining skips `cursor` only; `grok-build` and `agy-gemini` stay ranked; the why contains `unknown`. At 10% remaining, none of the three stay ranked. 10% is also red, so that empty ranking does not by itself prove the equality skip. The compare key does.
- At 80% remaining, `density` and `clutch` pick the same first harness and the same score. `effort_sent` is false on all four profiles. `build_argv` for each fallback harness is a list.

The prose already says the profile names, where the numbers live, the density floor and equality skip, clutch's single 300 s cooldown, nidhi-shared's 0.40 floor with equality left ranked and unknown remaining skipped, nourhelmi's 0.10 floor and the cursor-only unknown skip, and that the levers do not change the score. It names `custom` as written by the control page. These tests do not load `custom`.

## Classifier negation

`tests/test_classifier_negation.py`. The test reads `classify` as a task-type string, or as a tuple whose first item is that string. It does not assert which of the two `classify` returns. `classify_text` is the text after negation stripping.

- A negated clause is removed. The rest of the line stays. `Read-only: do not edit, create or delete any file.` keeps `Read-only` and does not keep `edit`. `Don't modify files` does not keep `modify`.
- `Summarize the CI logs; do not fix the build script.` keeps no `fix`, `build`, or `script`, and classifies as `research`.
- `Fix the build script. Do not touch the docs.` is `code_edit`.
- A whole line that says the work stays off, or that a task is barred, is dropped: `Browser work stays off for this job.` and `refactor is barred` both become empty.
- This packet is `research`, both as two lines and as one Objective line: read `~/scratch/router-build/e2e/dispatcher/README.md`, reply with a 3-line summary, and `Read-only: do not edit, create or delete any file.`

`README.md` already says the clause is removed (`do not`, `don't`, `never`, `without`, up to `.` or `;`), that a line that is barred, forbidden, untouched, or stays off is dropped, and the keyword order that makes the cases above `research` or `code_edit`. `USAGE.md` and terminology do not restate that. The residue words `Read-only` and `modify` are not in the prose.

## Not in the prose docs

These are locked by the opened tests and are not stated in `README.md`, `USAGE.md`, or `docs/TERMINOLOGY.md`.

Effort:

- Path keys are case-folded. Two backtick spans are two keys. One span that names two files is one key. `v0.2` and `A^0.6` are not paths. `Do not edit b.py` drops that path.
- `Boundaries:` with an empty body, or with only a path, is not constrained. `Boundaries:` inline on the Objective line is not constrained. The prose "still says something" does not state these exceptions.
- Two positive sections are one `constrained` fact. The word stays `medium`.
- Kept keys are `effort` and `effort_why` only. Why values: `multi-site`, `constrained`, `multi-site+constrained`, `stored`.
- A clip omits `effort` and sets `effort_why` to `clipped-yellow` or `clipped-orange`, plus `effort_requested` and `effort_from`.
- A caller word is stored on that harness only and beats a higher automatic word. The why token is `stored`.
- Green has no `ceiling` key. Red with waste active keeps the word and has no `ceiling` key.
- A held lease writes no `effort_why`. `decided_by` is `hard: lease held -> no reroute`.
- `Placement: on the LAN` ranks only `grok-build` in this test, and only that explanation carries the word.
- With all three at 80% remaining, the first harness is `grok-build` for the code-edit packet, `cursor` for the refactor packet, and `agy-gemini` for the research packet.
- `route-choose` prints `effort_why`, and the ranked row matches the explanation on the four effort keys.
- Absent words in the route JSON: `difficulty`, `bpb`, `kolmogorov`, `jev`, `gas`, `token_multiplier`, `prompt_strategy`, `GasStellung`, `costWeight`, `posterior`, `outcomeWeight`.
- Policy key `effort_sent` is false. Fallback names contain no `@`.
- `build_argv` for the three fallback harnesses is a non-empty list and is not `NOT_DISPATCHED`.
- `caps.json` sha256 prefix `02a81b2eb0a8`. The fallback list has no `grok-bot` and no `local`. The control page's refusal to delete `grok-bot` is a different sentence and does not state this list.

Breaker:

- `done` while closed zeroes the consecutive count and keeps the hourly stamps.
- A stamp 4000 s older is dropped.
- An open window does not slide.
- The usage wait is not 900 s. `usage_opens` counts opens. After `until`, three more `failed_hold:usage` failures open on the next ladder step. One usage failure at `until` is not asserted.
- `cancelled`, `STALE`, and `failed_hold:not_installed` are the 300 s class. The first `failed_hold:not_installed` does not skip.
- At `until` the harness is ranked until `acquire_probe`. The skip why is exactly `breaker half-open probe busy`.
- `done` at `until` closes the breaker and sets `failure_count` to 0.
- A failed probe opens a new window: new `opened_at`, `until` moved by the class wait (300 s for `failed_retryable`).
- `PENDING` writes nothing and returns null.
- `check_pin` refuses an open breaker.
- A `health` dict passed to `route` bypasses the file and can keep an open harness ranked at the injected `H`. One ordinary failure leaves `health_gap` null.
- The explanation code `half-open busy` is not the skip why string.

Zones:

- A snapshot 7 h old is `stale`, `U` is under 0.5, and the zone still follows remaining percent.
- The waste inputs above (19% and 1 h stays; 19% and 200 h with `prox` 0 skips; 15% with no burn skips).
- Zone line tokens `pool=` and `zone=`, and that the line names no other route pool.
- No `should_throttle` attribute.
- Reserve and red do not share a why. Under an injected floor the why is reserve only. Under a floor that does not catch that remaining, the why is zone red only.
- Used percent 91 writes `level=90%`.
- `zone_alert_line` can name a non-route pool, and that name is not routed.

Reserve:

- Ledger meter names used for the fraction: `gemini_4_argon.weekly`, `gemini_4_argon.five_hour`, `weekly`, `other` (ignored for grok), `included`, `on_demand` (ignored). The prose says on-demand dollars are not the floor and says "tightest", and does not name these meters.
- The fraction is null for unknown and for config-gap. It is not 0, 1, or 100. Config-gap `U` is 0, usage text is `config-gap`, and config-gap is not a reserve skip. README says a config-gap has no zone, not this.
- Waste does not save a pool that is under the floor.
- `route(..., reserve_floor=None)` turns off only the reserve skip.
- Row `U` is rounded to 3 decimals. Score is rounded to 4 decimals.
- Policy key `reserve_compare` is `le` on density. An injected floor of 0.25 is not the product floor.

Profiles:

- `policy("litellm")` raises `ValueError`.
- `nourhelmi` `reserve_compare` is `le`. The prose does not say nourhelmi skips at equality. The 10% route leaving nobody ranked is also red, so it is not that proof.
- `clutch` zones equal density's zones. The clutch key is `flat_s`, and `usage_ladder_s` is absent there.
- Key names `unknown_remaining`, `unknown_by_harness`, `usage_ladder_s`, `timed_out_s`, `other_s`, and `effort_sent` are not in the prose. The behaviors those keys encode for density, clutch, nidhi-shared, and nourhelmi are in USAGE, except nourhelmi's equality skip.

Explanation:

- `remaining_pct` on a ranked explanation, plus `zone` and `ceiling`.
- The exact `codes` lists above, including `hard: LAN` and the lease string.
- `decided_by` starts with `score` on an ordinary route.
- The packet text is not copied into explanations.
- A ranked yellow row has empty `codes`.

Classifier:

- After stripping, the read-only line still contains `Read-only` and does not contain `edit`. `Don't modify files` does not contain `modify`.

## Not on file

The opened tests do not establish these. This leaf does not treat them as locked.

In the prose, but not shown by the opened tests:

- Unknown headroom is 0.3. The tests assert `U == D.U_DEFAULT` and never assert that value, so `U_DEFAULT == 0.3` is not on file.
- The five-stamp window is 3600 s. The breaker test only shows that a stamp 4000 s older is dropped.
- Negation starters `never` and `without`, and whole-line markers `forbidden` and `untouched`. README names them. The negation tests do not run them.
- With no Objective, classification drops `Basis`, `Input`, `Boundaries`, `NOT covered`, `Out of scope`, `Scars`, and `Sources`. README says so. The negation tests do not run it.
- The control page writes `custom`. These tests never load that profile. The prose lists the levers. It does not show a saved `custom` object.

In neither the tests nor the three prose files:

- What `_usage_math` names `eu` and `prox`. The zone test only locks `eu > 0` and `prox == 0` for the 200 h case.
- Ability values in `capability-map.json`. The tests lock who ranks first for three packets. They do not lock `A`.
- The test fixture's `lan.harness` and `routing.profile` strings. The tests lock the results only: LAN placement ranks only `grok-build`, and `routing_profile()` is `density`.
- Whether `classify` returns a bare string or a tuple. The negation test accepts either.
- Real CLI flags, including any `--effort` the installed CLIs accept. The tests lock that this router's argv does not send one.
- The machine `densityrouter.config`, as opposed to the test fixture these files load.
