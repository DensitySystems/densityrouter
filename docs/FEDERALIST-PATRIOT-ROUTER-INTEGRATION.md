# Federalist Patriot lane router

Credit: **Federalist Patriot**.

This page maps the Federalist Patriot multi-agent router onto densityrouter. The lane router decides a landing. It does not dispatch, send, post, or pay. A default call writes nothing.

The harness score in `dispatcher.route` stays `A^0.6 × U^0.4 × H`. That contract is covered by the existing route tests. Lane decisions live in `lane_router.py`.

## Where the code lives

| Piece | Location |
|---|---|
| Lane map | `lane-map.example.json` |
| Pure router | `lane_router.py`: `validate_map`, `LaneRouter.evaluate`, `LaneRouter.preview` |
| Sequencer | `LaneRouter.enqueue`, `LaneRouter.pump`, `LaneRouter.complete` |
| Overrides and audit | `LaneRouter.override`, `LaneRouter.append_banned`, `LaneRouter._audit` |
| Escalation | `LaneRouter.advance_escalation` |
| Stop-review | `LaneRouter.halt`, `handoff`, `clear`, `resume`, `rewrite_spec` |
| Canary and views | `LaneRouter.canary`, `LaneRouter.observability`, `LaneRouter.metrics` |
| CLI dry-run | `dispatcher.py` subcommand `lane-decide` |
| Panel hooks | `GET /lanes`, `GET /api/lanes`, `POST /api/lanes/preview` in `panel.py` and `panel.html` |
| Tests | `tests/test_lane_router.py` |

`lane-decide` prints one JSON decision and exits. `POST /api/lanes/preview` returns that decision for one request and stores nothing.

## Decision table

| Mechanism | Decision | Where it lives, or why it is adapted or deferred |
|---|---|---|
| One JSON lane map. Each job type is strict owned or a shared pool with fit weights. | Integrated | `validate_map` and `lane-map.example.json`. Strict lanes are `lan` (owner `grok-build`) and `refactor` (owner `cursor`). Shared lanes are `code_edit`, `research`, and `browser`. |
| The published roster of 28 workers and 19 lanes. | Deferred | That roster is a different stack. This repo routes the harnesses already in `capability-map.json`: `grok-build`, `cursor`, `agy-gemini`, `claude-code`, and `grokbot`. Inventing the other workers would not match densityrouter. |
| Candidate skips before scoring: unavailable, circuit breaker open, usage red zone (90%), out of usage. | Integrated | `LaneRouter._rank` and `_skip_usage`. Headroom `0` is out of usage. Headroom above `0` and at or under `0.10` is the red zone. A skipped worker has no score row. |
| Score `0.5 × fit + 0.4 × headroom + 0.02 × priority + 0.10` pin. Ties break by priority, then fit, then worker id. | Integrated | `LaneRouter._rank`. The pin is added only when the named target is an eligible member of that pool. Worker priority is an integer from 0 through 100 so the `0.02` term stays bounded. Scores are rounded to 6 decimal places before the tie break. Worker id order is ascending. |
| The same numbers inside `dispatcher.route`. | Adapted | `route` keeps `A^0.6 × U^0.4 × H`. The Federalist Patriot weights apply to lane jobs only. |
| Explicit-target rule on a shared lane. | Integrated | An eligible named member that wins the ranking is a Take (`reason` `explicit target`). `LaneRouter.preview`. |
| Named worker that is known and outside the shared pool. | Adapted | This is not G4. G4 is an unknown worker, or a non-owner on a strict lane. The outside name gets no pin, and the pool ranks as usual. |
| Fail-closed: unknown job type, no eligible worker, strict owner unavailable, undefined landing. Bad input is rejected. | Integrated | `LaneRouter.evaluate` and `normalize_landing`. Bad input landing is `reject`. The other four landings are `escalate`, with reason `unknown job type`, `no eligible worker`, `strict owner unavailable`, or `undefined landing`. |
| G1 external send, public post, or payment without human approval. | Integrated | `external_action` of `send`, `post`, or `payment` with `human_approval` false. Landing `escalate`, gate `G1`, ladder step 5 `human_owner`. |
| G2 banned terms, append-only and owner-managed. | Integrated | `banned_terms` in the map and `LaneRouter.append_banned`. There is no remove method. A hit is gate `G2` and step 5. |
| G2 retired workers. | Adapted | A retired explicit target, or a retired strict owner, is gate `G2` and does not fall through. A retired member of a shared pool is skipped. Live members of that pool still rank. A retired worker is never assigned. |
| G3 unknown job type. | Integrated | Well-formed type string absent from the map. Gate `G3`, ladder step 1 `lane_worker`. A malformed type is `reject`, not G3. |
| G4 unknown worker, or a non-owner targeted on a strict lane. | Integrated | `LaneRouter.evaluate`. Fallback does not replace a gate hit. |
| Fallback cannot override a gate. | Integrated | G1, G2, G3, and G4 return before candidate ranking. An emergency redirect does not run for G1 or G2. |
| Human override: pause, redirect, clear, with an append-only audit log. | Integrated | `LaneRouter.override`. The log is in memory. A file is appended only when the caller passes `audit_path`. Preview, canary, and observability do not append it. |
| Emergency redirect may override a G4 strict-lane lock. G1 and G2 stay closed. | Integrated | `override(..., emergency=True)` on a strict lane. A non-emergency redirect to a non-owner is refused and audited as `override_refused`. A shared redirect must name a current pool member. |
| Priority sequencer P0, P1, P2, P3. P2 is the default. Order is tier, then enqueue time, then sequence number. | Integrated | `LaneRouter.enqueue` and `LaneRouter._pump`. |
| Per-worker concurrency. Default 2. Strict-lane specialists default 1. | Integrated | `LaneRouter.cap_for`. An explicit `concurrency` on the worker wins. The cap is per worker across every lane that names that worker. |
| Strict lane at cap, red zone, or open breaker stays queued. | Integrated | Landing `hold`, reasons `at cap`, `usage red zone`, or `breaker open`. These are not escalations. |
| Strict owner out of usage. | Adapted | Out of usage holds the strict job, the same way the red zone does. `available: false` still escalates as `strict owner unavailable`. |
| Shared worker at cap bounces to the next member with room. A full pool stays queued. | Integrated | Landings `bounce` and `hold` (`pool full`) in `LaneRouter._shared_landing`. |
| A later same-tier job does not pass an earlier job that is waiting on that worker. A held job does not block other workers. | Integrated | `_pump` sorts by tier, time, and sequence, and reserves the workers an earlier same-tier hold is waiting on. |
| Sequencing owner versus a read-only load owner. | Adapted | One process does both jobs. `metrics` reports queue depth, held reasons, inflight counts, and disk headroom. It does not delete files. |
| Backpressure. | Adapted | `backpressure_depth` defaults to 8. P3 stays held with reason `backpressure` while the disk meter is under `0.05` or the non-backpressure hold count has reached that depth. P0, P1, and P2 still take free workers. The disk meter is caller-supplied. The router does not scan or clean a disk. |
| Five-step escalation ladder. | Integrated | `lane_worker`, `architect`, `sequencing_owner`, `router_owner`, `human_owner`. `advance_escalation`. |
| G1 and G2 skip the ladder and go to the human owner. | Integrated | `_step`. `skipped_ladder` is true and the step is 5. Further advances stay on step 5. |
| The router owner resolves inside its authority, or brings the job to the human owner. | Integrated | `advance_escalation(job_id, resolved=True)` closes a step-4 record. `resolved=False` moves it to step 5. Earlier steps ignore `resolved` and walk forward one step. |
| Three stop-review invariants, only for a halted job. | Integrated | `halt` then `handoff` then `clear` then `resume`. Specs stay locked for every caller while a halt is open (`rewrite_spec`). Clearance before handoff is refused. The stopping worker cannot clear the job. Resume before clearance is refused. |
| A halt holds only itself. Healthy jobs get no extra review hop. | Integrated | `halt` releases that job's concurrency slot. Another job on the same lane can Take. `zero_bottleneck` is true while no halt is open. |
| Canary: a fixed 8-case battery, `HEALTHY` or `DEGRADED`, no side effects. | Integrated | `LaneRouter.canary` on a copy of the map, banned list, and overrides. The eight cases are external-action gate, banned-term gate, strict-lane lock, shared-pool bounce, explicit-target take, unknown job type, strict-owner hold, and healthy shared take. The shipped map reports `HEALTHY` 8/8. |
| Metrics from an opt-in trace. Default runs write nothing. | Integrated | Decisions carry their scores in the return value. The only file write is `audit_path`, and only for override, ban, escalation, and stop-review records. `preview`, `canary`, and `observability` do not write. |
| Append-only audit for overrides and stop-review. | Integrated | `LaneRouter.audit` and the optional JSONL file. Records are appended. Nothing in the module deletes them. |
| Python standard library only, no network. | Integrated | `lane_router.py` uses `json`, `os`, `re`, and `copy`. |
| The upstream unit counts 177, 74, and 80. | Deferred | Those suites belong to the other stack. This repo adds `tests/test_lane_router.py` and keeps the existing densityrouter suite. |
| Milestone zips, two off-box copies, and a 5-minute cold-restore runbook. | Deferred | Off-box copies and a restore write are host actions and stay behind an explicit owner yes. This pass does not create archives or touch another machine. |
| Run trace-only until the human owner says live. | Integrated | The lane router has no send path. `lane-decide` and the panel preview are dry runs. Live harness dispatch stays on the existing `dispatcher.py live` switch. |
| App shell: status strip, search, four view tabs, action queue. | Adapted | The existing panel gains a Lanes page. The status strip reads `observability.status`. Search and strict, shared, and override filters are on Control Map. The action queue is the `queue` list on that page. Keys 1 through 4 switch the four views. |
| Dry-run, then a two-step confirm token, batch staging, and one-step undo. | Adapted | Dry-run preview is `POST /api/lanes/preview` and the copyable `command` string. Confirm tokens, batch staging, and undo would change lane state from the page. The page does not apply overrides. |
| Control Map inspector: blast radius, fit bars, pause and emergency redirect. | Adapted | `observability` view `control_map` includes membership, blast radius (`lanes + inflight`), the ranked chain, and any override. The page draws the chain. Pause and redirect run through `LaneRouter.override` in process. The page does not call that method. |
| Route Simulator presets, priority, red-zone stress, gate strip, score bars, copyable command. | Integrated | View `simulator`, plus the preview form. Red-zone stress sends headroom `0.10` on that preview only. |
| Escalation ladder and the four-step stop-review stepper. | Adapted | View `escalation` shows the five roles, open records, and the halt phase. The invariants are enforced by the methods above. The page displays them and does not drive a halt. |
| Health and audit: canary strip, policy lock, audit timeline. | Integrated | View `health`. Unbypassable gates are G1 and G2. Emergency may override G4 only. |

## Landings

`take`, `bounce`, `hold`, `escalate`, and `reject`.

A Take names the worker who won with room under the cap. A Bounce names the next member after a higher-ranked member was at cap or reserved, and records `bounce_from`. A Hold keeps the job queued. An Escalate is fail-closed. A Reject is bad input and is not queued.

## Example command

```bash
python3 dispatcher.py lane-decide --map lane-map.example.json --type research --id preview
```

The command decides only. It does not send the job.
