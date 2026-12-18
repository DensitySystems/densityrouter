#!/usr/bin/env python3
"""LIVE-WIRING r1 (packet PACKET-BUILD-DISPATCHER-LIVE-WIRING-20261025-r1, d870b3168397; GATE-LOG l237/l239/l240).
Live caller: dry_run checks -> route() -> walk harness_call, behind env DISPATCH_LIVE.
LIVE iff env DISPATCH_LIVE is exactly "1" OR file state/LIVE exists (FLAG r1, l243); otherwise OFFLINE: identical to `dispatch --dry-run`, zero calls.
Keeps check_kill (first, and again before each attempt) and redaction (all output passes D.redact). route() has no cap gate: a missing, null, or 0 cap is no ceiling. stdlib only.
Candidates are ranked harnesses whose score is set, starting at would_send_to. A pin is that harness only.
Walk to the next candidate on failed_retryable, timed_out, failed_hold:usage, or failed_hold:not_installed. When not pinned, NOT_DISPATCHED (no invoke path) also walks on and cannot end the walk. Stop on done, PENDING, and every other status. A pinned uncallable harness tries only the pin. Each call gets cwd under the state dir (same DISPATCH_STATE default as live_file), jobs/<job>, so --trust applies to that scratch dir.
A lease is held only for a real async PENDING (expiry is the pending deadline, else now + ASYNC_DEADLINE_MIN minutes) until that deadline or until the receipt file is on disk. Every other result releases the lease before the next harness.
Exit: 0 only for done or a real PENDING (offline WOULD DISPATCH is still 0); 2 HOLD; 3 KILLED; 5 lease refused; 6 not success, including a final NOT_DISPATCHED or other failure (a pinned uncallable harness exits 6); 7 pinned harness refused; 8 packet redaction hits."""
import argparse, json, os, re, sys, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import dispatcher as D
import perms

# C1: an uncallable harness walks on. NOT_DISPATCHED stays out of D.WALK_STATUSES so a pin does not walk it.
LIVE_WALK = D.WALK_STATUSES | {"NOT_DISPATCHED"}

FLAG = "DISPATCH_LIVE"

def live_file(env=None):
    """FLAG r1 (l243): state/LIVE under $DISPATCH_STATE (default <dispatcher>/state). Present = ON; rm = rollback."""
    e = os.environ if env is None else env
    return os.path.join(e.get("DISPATCH_STATE") or D.C.path("state_dir"), "LIVE")

def live_enabled(env=None):
    """ON iff env DISPATCH_LIVE is exactly "1" OR state/LIVE exists. Default OFF. KILL still wins (checked first)."""
    return (os.environ if env is None else env).get(FLAG) == "1" or os.path.exists(live_file(env))

def rollback_off(env=None):
    """Remove state/LIVE if it is present. Returns a one-line message.

    When env DISPATCH_LIVE is exactly "1", the message says that flag must be unset.
    """
    e = os.environ if env is None else env
    path = live_file(env)
    if os.path.lexists(path):
        os.remove(path)
        msg = "removed %s" % path
    else:
        msg = "LIVE not present at %s" % path
    if e.get(FLAG) == "1":
        msg += "; DISPATCH_LIVE=1 must be unset"
    return msg

def check_pin(out, pin):
    """Pure. (ok, reason). Accept only a ranked harness whose score is set and whose breaker input H > 0.
    A harness in ROUTE_EXCLUDED is refused before rank checks (own usage pool, logging only).
    A route.skipped reason wins; otherwise not ranked, unknown score, or breaker open (H=0)."""
    if pin in D.ROUTE_EXCLUDED:
        return False, "excluded from routing (config route=false)"
    route = (out or {}).get("route") or {}
    for item in route.get("skipped") or []:
        if item[0] == pin:
            return False, item[1]
    row = next((r for r in (route.get("ranked") or []) if r.get("harness") == pin), None)
    if row is None:
        return False, "not ranked"
    if row.get("score") is None:
        return False, "unknown score"
    H = row.get("H")
    if isinstance(H, bool) or not isinstance(H, (int, float)) or not H > 0:
        return False, "breaker open (H=0)"
    return True, None

def _canon_harness(token):
    """Route harness for a packet token. None when that name is not routed."""
    if token in D.FALLBACK:
        return token
    folded = (token or "").lower()
    for h in D.FALLBACK:
        if h.lower() == folded:
            return h
    return None

def _manual_harness(route, text):
    """Ranked harness named by a packet Harness or Model line, else None.

    A move is decided_by 'packet harness -> <name>'. A line that already names
    the first ranked harness is the same pin. An unranked name is not a pin.
    """
    route = route or {}
    why = route.get("decided_by")
    prefix = "packet harness -> "
    if isinstance(why, str) and why.startswith(prefix):
        name = why[len(prefix):].strip().split()
        if name:
            return name[0]
    _word, token = D.packet_select(text or "")
    name = _canon_harness(token)
    if not name:
        return None
    row = next((r for r in (route.get("ranked") or []) if r.get("harness") == name), None)
    if not isinstance(row, dict) or row.get("score") is None:
        return None
    return name

def _terminal_kind(status, called):
    """done for done or PENDING. error only after a call. block for HOLD or no call."""
    if status in ("done", "PENDING"):
        return "done"
    if status in ("HOLD", "KILL"):
        return "block"
    if called:
        return "error"
    return "block"

def _emit_bits(ctx, kind, status, state_dir, tail=False, actor=""):
    summary = D.format_event_summary(ctx.pinned, status if tail else "")
    D.append_router_event(
        ctx.run_id, kind, status, summary, state_dir=state_dir,
        harness=ctx.harness, effort=ctx.effort, packet_sha12=ctx.sha12,
        actor=actor or "",
    )

def _sent_effort(route, harness):
    """Effort word on this harness's ranked row when the active profile sends it."""
    if D.C.policy().get("effort_sent") is not True:
        return None
    row = next((r for r in ((route or {}).get("ranked") or []) if r.get("harness") == harness), None)
    if not isinstance(row, dict):
        return None
    word = row.get("effort")
    if isinstance(word, str) and word != "":
        return word
    return None

def _mk_read(reader, h):
    """Async read with a kill handle when the reader is the default CLI reader (accepts cancel=)."""
    import inspect
    try: ok = "cancel" in inspect.signature(reader).parameters
    except (TypeError, ValueError): ok = False
    if not ok: return _async_read(reader, h)
    import usage_layer as UL
    c = UL.ReaderCancel()
    return _async_read(lambda _h: reader(_h, cancel=c), h, cancel=c)

class _async_read:
    """l300: a usage read in a thread. get() waits at most READ_WAIT_S, then logs read_failed (never 0, never blocks the call)."""
    READ_WAIT_S = 45.0
    def __init__(self, reader, h, cancel=None):
        import threading
        self.h, self.res, self.t0, self.secs, self.timed_out = h, None, time.time(), None, False
        self.cancel, self.killed = cancel, []
        def go():
            try: self.res = reader(h)
            except Exception as e:  # l298: a reader that throws still lets the result be written, parse_ok false
                self.res = {"harness": h, "parse_ok": False, "state": "read_failed", "error": type(e).__name__, "pools": {}, "primary": None}
            self.secs = round(time.time() - self.t0, 3)
        self.th = threading.Thread(target=go, daemon=True); self.th.start()
    def get(self):
        self.th.join(self.READ_WAIT_S)
        if self.res is None:
            self.secs = round(time.time() - self.t0, 3); self.timed_out = True
            if self.cancel is not None: self.killed = self.cancel.kill()  # (r3 follow-up 3) the late reader is killed, not left running
            return {"harness": self.h, "parse_ok": False, "state": "read_failed", "error": "timeout (log-only, l300)", "pools": {}, "primary": None}
        return self.res

def run(packet, ledger, runs, capmap, caps, udir=None, env=None, call_fn=None, pin=None, reader_fn=None, session_fn=None, reap_fn=None, actor=""):
    """Returns (rc, out). call_fn is injectable for tests only (fake harness); defaults are real.
    Usage (router build 8b, l289-l292): reader_fn(h) defaults to usage_layer.read_usage (the CLI's own /usage) when
    call_fn is the real harness_call.call; an injected call_fn with no reader_fn records "not_read" (never a number).
    Each live call reads just before and just after, appends one usage_layer ledger row
    (<DISPATCH_STATE>/usage-ledger.jsonl) and a dispatch.log line; readings are out["usage"]. Offline reads and writes nothing.
    pin is tests/operator only. None leaves routing unchanged. A refused pin returns 7 and sends nothing.
    A packet Harness or Model line that names a ranked harness is that pin when the caller did not pass one.
    The walk is then that harness only. A stored effort word is passed to build_argv when effort_sent is true.
    An unattended grok-build call uses build_argv (grok -p). The persistent session runs only when
    session_fn is injected. A non-empty effort word, when effort_sent is true, is placed on that argv.
    When a test injects the session and no word is sent, the session prompt is the packet text.
    It does not receive the word.
    A pin in ROUTE_EXCLUDED (config route=false) is that refusal: nothing is leased or called. The walk is that harness only.
    A live packet with redaction hits returns 8 and sends nothing.
    Walks scored candidates on failed_retryable, timed_out, failed_hold:usage, and failed_hold:not_installed.
    When not pinned, NOT_DISPATCHED walks on to the next candidate (LIVE_WALK) and cannot end the walk.
    call_fn is passed cwd=<state>/jobs/<job> (created). State dir matches live_file: $DISPATCH_STATE or <dispatcher>/state.
    A pin tries only that harness, so a pinned NOT_DISPATCHED or other failure exits 6 after that one attempt.
    A real PENDING keeps the lease until its deadline or until the receipt file is on disk; every other result releases it before the next harness.
    Exit 0 only for done or PENDING. NOT_DISPATCHED is not success.
    r3 (l298/l300): an unattended grok-build call uses harness_call. The persistent session is test-only,
    via session_fn, and only when no effort word is sent. Usage reads are async and log-only; a reader that
    throws or times out logs parse_ok false / read_failed and the result is still written.
    Caps are not a route gate (missing, null, or 0 is no ceiling)."""
    e = os.environ if env is None else env
    state_dir = e.get("DISPATCH_STATE") or D.C.path("state_dir")
    if os.path.exists(D.KILL):
        D.emit_kill_peek(packet, pin=pin, state_dir=state_dir, actor=actor or "")
    D.check_kill()
    # Live records its own events. The inner check must not write a dry-run line.
    ok, out, hits = D.dry_run(packet, ledger, runs, capmap, caps, udir, emit=False, actor=actor or "")
    out["mode"] = "live" if live_enabled(env) else "offline"
    with open(packet) as f:
        text = f.read()
    # One check before a pin refusal or any send. The key is resolved once.
    picked = pin.strip() if isinstance(pin, str) and pin.strip() else ""
    if not picked:
        picked = _manual_harness((out or {}).get("route"), text) or ""
    if not picked:
        picked = out["handoff"].get("would_send_to") or ""
    task_type = (out.get("route") or {}).get("task_type") or D.classify(text)
    repo = D.packet_repo(text)
    principal = D.resolve_command(env)
    if isinstance(principal, perms.Principal):
        decision = perms.check(
            principal, "dispatch.live",
            harness=picked or None,
            repo=repo,
            task_type=task_type or None,
            actor=D.claimed_actor(actor, env),
        )
    else:
        decision = principal
    bound = D.bound_actor(principal, actor, env)
    if D.denial_applies(principal, decision, "dispatch.live"):
        status = D.perm_status(decision)
        out["handoff"]["status"] = status
        denied = D.run_bits(
            text, out.get("route"), picked, bool(pin),
            (out["handoff"].get("packet_sha") or "")[:12],
        )
        _emit_bits(denied, "block", status, state_dir, tail=True, actor=bound)
        return 2, out
    actor = bound
    if pin is not None:
        pok, why = check_pin(out, pin)
        if not pok:
            out["handoff"]["status"] = f"HOLD (live: pinned harness {pin} refused: {why})"
            refused = D.run_bits(text, out.get("route"), pin, True, (out["handoff"].get("packet_sha") or "")[:12])
            _emit_bits(refused, "block", out["handoff"]["status"], state_dir, tail=True, actor=actor)
            return 7, out
        out["handoff"]["balancer_choice"] = out["route"]["ranked"][0]["harness"]
        out["handoff"]["would_send_to"] = pin
        out["handoff"]["pinned"] = True
    else:
        named = _manual_harness((out or {}).get("route"), text)
        if named:
            pok, why = check_pin(out, named)
            if not pok:
                out["handoff"]["status"] = f"HOLD (live: pinned harness {named} refused: {why})"
                refused = D.run_bits(text, out.get("route"), named, True, (out["handoff"].get("packet_sha") or "")[:12])
                _emit_bits(refused, "block", out["handoff"]["status"], state_dir, tail=True, actor=actor)
                return 7, out
            out["handoff"]["balancer_choice"] = out["route"]["ranked"][0]["harness"]
            out["handoff"]["would_send_to"] = named
            out["handoff"]["pinned"] = True
            pin = named
    harness = out["handoff"].get("would_send_to") or ""
    ctx = D.run_bits(text, out.get("route"), harness, bool(out["handoff"].get("pinned")), (out["handoff"].get("packet_sha") or "")[:12])
    if not live_enabled(env):
        if ok:
            _emit_bits(ctx, "dispatch", "dry-run", state_dir, tail=False, actor=actor)
        else:
            _emit_bits(ctx, "block", out["handoff"].get("status") or "HOLD", state_dir, tail=True, actor=actor)
        return (0 if ok else 2), out                       # today's behaviour, unchanged: nothing sent
    if not ok:
        out["handoff"]["status"] = "HOLD (live: dry-run checks failed, nothing sent)"
        _emit_bits(ctx, "block", out["handoff"]["status"], state_dir, tail=True, actor=actor)
        return 2, out
    import harness_call as H
    import usage_layer as UL
    real_call = call_fn is None
    call_fn = call_fn or H.call
    if reader_fn is not None:
        reader = reader_fn
    elif real_call:
        reader = UL.read_usage
    else:
        reader = lambda h: {"harness": h, "parse_ok": False, "state": "not_read", "pools": {}, "primary": None}
    job = out["handoff"]["job"]
    nhits = D.redact_text(text)[1]
    if nhits > 0:
        out["handoff"]["status"] = f"HOLD (live: packet has {nhits} redaction hits, refused, nothing queued)"
        out["packet_redaction_hits"] = nhits
        _emit_bits(ctx, "block", out["handoff"]["status"], state_dir, tail=True, actor=actor)
        return 8, out
    if os.path.exists(D.KILL):
        _emit_bits(ctx, "block", D.kill_reason(), state_dir, tail=True, actor=actor)
    D.check_kill()
    if pin is not None:
        candidates = [pin]
    else:
        start = out["handoff"].get("would_send_to")
        ranked = (out.get("route") or {}).get("ranked") or []
        scored = [row["harness"] for row in ranked if row.get("score") is not None and row.get("harness")]
        candidates = scored[scored.index(start):] if start in scored else scored
    # Pinned: only the pin is tried, including when that harness is NOT_DISPATCHED.
    walk_on = LIVE_WALK if pin is None else D.WALK_STATUSES
    out["attempts"] = []
    out["usage"] = []
    walked, hit_sum = [], 0
    last, last_h, st = None, None, None
    dispatched = False

    def _note_dispatch():
        nonlocal dispatched
        if dispatched:
            return
        _emit_bits(ctx, "dispatch", "live", state_dir, tail=False, actor=actor)
        dispatched = True

    for h in candidates:
        if os.path.exists(D.KILL):
            _emit_bits(ctx, "block", D.kill_reason(), state_dir, tail=True, actor=actor)
        D.check_kill()
        got, msg = D.lease_acquire(job, h)
        out["lease"] = msg
        if not got:
            out["handoff"]["status"] = "HOLD (live: lease refused, nothing sent)"
            out["handoff"]["walked"] = walked
            _emit_bits(ctx, "block", out["handoff"]["status"], state_dir, tail=True, actor=actor)
            return 5, out
        keep = False
        held_probe = False
        try:
            e = os.environ if env is None else env
            state_dir = e.get("DISPATCH_STATE") or D.C.path("state_dir")  # same default as live_file
            cwd = os.path.join(state_dir, "jobs", job)
            os.makedirs(cwd, exist_ok=True)
            gate, why = D.breaker_gate(h)
            if gate == "skip":
                st = "failed_retryable"
                clean = {"harness": h, "status": st, "reason": why}
                out["attempts"].append(clean)
                last, last_h = clean, h
                walked.append(h)
                continue
            if gate == "probe":
                held_probe = True
            word = _sent_effort(out.get("route"), h)
            # Production uses grok -p. The session is only the injected test double, and only with no sent word.
            use_session = real_call and h == "grok-build" and word is None and session_fn is not None
            sess = (session_fn or UL.grok_router_session)(cwd) if use_session else None
            # l300: usage reads are LOG-ONLY and never hold the request. Pre runs async beside the call (grok: the
            # session's newest reading, since one pty cannot read and answer at once); post runs async after it.
            if sess is not None:
                pre_t = None
                lr = sess.last_reading if sess.alive() else None
                before0 = lr if lr else {"harness": h, "parse_ok": False, "state": "read_failed", "reason": "no session reading yet (non-blocking, l300)", "pools": {}, "primary": None}
                rs0 = sess.restarts
            else:
                pre_t = _mk_read(reader, h)
            t_start = time.time()
            if sess is not None:
                with open(packet) as f: prompt = f.read()  # packet text only; effort is not pasted here
                H.bump(h)
                _note_dispatch()
                try:
                    crc, ctext, restarted = UL.grok_session_call(sess, prompt)
                except Exception as ex:  # flagged, never 0
                    crc, ctext, restarted = 1, "", True
                    ctext = "session error: %s" % type(ex).__name__
                t_end = time.time()
                st0 = H.exit_map(crc if crc != "timeout" else None, crc == "timeout", ctext); H.record_health(h, st0)
                clean_txt = UL.clean_tui_reply(ctext, prompt)          # (f) l301: reply text without TUI noise
                cl, _ = D.redact({"stdout": clean_txt[-4000:]})
                res = {"harness": h, "argv0": "grok (persistent session)", "rc": crc if crc != "timeout" else None, "status": st0,
                       "secs": round(t_end - t_start, 2), "session_restarted": bool(restarted or sess.restarts != rs0),
                       "raw_screen": UL.reply_digest(ctext), **cl}
                post_t = _async_read(lambda _h: UL.read_session_usage(sess), h)
            else:
                argv = H.build_argv(h, text, word)
                _note_dispatch()
                if argv:
                    res = call_fn(h, argv=argv, job=job, packet=packet, cwd=cwd)
                else:
                    res = call_fn(h, job=job, packet=packet, cwd=cwd)
                t_end = time.time()
                reap = reap_fn or (UL.reap_cwd if real_call else None)  # reap_fn injectable for tests only
                if reap is not None:  # (r3 follow-up 2) reap the call's stray workers BEFORE the post read boots its own CLI
                    out.setdefault("reaped", []).append({"harness": h, "pids": reap(cwd, since=t_start - 1), "when": "before_post_read"})
                post_t = _mk_read(reader, h)
            before = before0 if sess is not None else pre_t.get()
            after = post_t.get()
            if sess is not None and post_t.timed_out:
                sess.fence()   # (b) a late grok reader must not type into the shared session during the next job
            if real_call and sess is not None:  # grok: after the session read (session pid protected)
                out.setdefault("reaped", []).append({"harness": h, "pids": UL.reap_cwd(cwd, since=t_start - 1, keep=[sess.pid] if sess.pid else None), "when": "after_post_read"})
            if post_t.killed or (pre_t is not None and pre_t.killed):
                out.setdefault("reader_killed", []).append({"harness": h, "pre": pre_t.killed if pre_t else [], "post": post_t.killed})
            rd = res if isinstance(res, dict) else {}
            extra = rd.get("token_extra")
            if sess is not None:  # (e) grok usage for the verified session id, this request's turns only
                extra = UL.grok_session_usage(after_ts=t_start, cwd=sess.cwd)
                out.setdefault("grok_usage_session", []).append((extra or {}).get("verified_session_id"))
                gr = UL.grok_session_reply((extra or {}).get("verified_session_id"), sess.cwd)
                if gr:  # (f) clean reply from the verified session's own chat history; else the TUI-cleaned screen
                    cl2, _ = D.redact({"stdout": gr[-4000:]}); res.update(cl2); res["reply_source"] = "grok chat_history (verified session)"
                else:
                    res["reply_source"] = "clean_tui_reply(screen)"
                rd = res
            tokens, model = UL.scrape_tokens(h, rd.get("stdout", ""), extra)
            row = UL.make_row(job, "router", h, model, rd.get("rc"), t_start, t_end, tokens, before, after, True, rd.get("stdout", ""))
            row["usage_read_overhead_s"] = {"pre": (pre_t.secs if pre_t else 0.0), "post": post_t.secs, "blocking": False}  # l298 own field; l300 non-blocking
            if rd.get("session_restarted"):  # l298: restarted session -> not-exact, never 0
                row["request_usage"] = dict(row["request_usage"], exact=False, flagged="grok session restarted during request (l298): not exact")
            UL.append_row(row, os.path.join(state_dir, "usage-ledger.jsonl"))
            D.dispatch_log_line(job, h, t_start, t_end, UL.primary_slot(before), UL.primary_slot(after), state_dir=state_dir)
            out["usage"].append({"harness": h, "before": before, "after": after, "t_start": t_start, "t_end": t_end,
                                 "request_usage": row["request_usage"]})
            clean, n = D.redact(res)  # call() writes health before returning; this redact does not drop that write
            if not isinstance(clean, dict):
                clean = {"value": clean}
            clean.setdefault("harness", h)
            st = clean.get("status")
            out["attempts"].append(clean)
            hit_sum += n
            last, last_h = clean, h
            walked.append(h)
            if st == "PENDING":  # real async submission: hold the lease until the pending deadline
                keep = True
                if isinstance(res, dict) and res.get("deadline") is not None:
                    expiry = res["deadline"]
                else:
                    expiry = time.time() + H.ASYNC_DEADLINE_MIN * 60
                receipt = res.get("receipt") if isinstance(res, dict) else None
                D.lease_extend(job, h, expiry, receipt=receipt)
        finally:
            if held_probe:
                D.release_probe(h)
            rel = None
            if not keep:
                rel = D.lease_release(job, h)  # released before the next harness; an exception releases too
            ld = D.lease_dir()
            out.setdefault("lease_evidence", []).append({"harness": h, "job": job, "kept": keep, "release": rel, "lease_dir": ld,  # (h) l301 evidence
                "lease_files_after": sorted(os.listdir(ld)) if os.path.isdir(ld) else [],
                "kill_file": D.KILL, "kill_present": os.path.exists(D.KILL)})
        if st not in walk_on:
            break
    out["call"] = last
    out["redaction_hits"] = hits + hit_sum
    out["handoff"]["status"] = f"ROUTED LIVE -> {last_h} ({st})"
    out["handoff"]["walked"] = walked
    _emit_bits(ctx, _terminal_kind(st, dispatched), out["handoff"]["status"], state_dir, tail=True, actor=actor)
    return (0 if st in ("done", "PENDING") else 6), out

def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if "--off" in args:  # before argparse: packet is not required
        print(rollback_off())
        sys.exit(0)
    D.check_kill()
    ap = argparse.ArgumentParser(description="dispatcher live caller (DISPATCH_LIVE=1 to enable; default OFF)")
    ap.add_argument("packet"); ap.add_argument("--ledger", default=D.C.path("go_ledger"))
    ap.add_argument("--runs", default=D.C.path("runs")); ap.add_argument("--usage-dir")
    ap.add_argument("--harness", help="tests and operator use only: pin this harness after full checks; refusal exits 7; unset leaves routing unchanged")
    ap.add_argument("--actor", default=None, help="event actor; a non-empty value wins over DENSITYROUTER_ACTOR")
    x = ap.parse_args(argv); D.check_kill()
    capmap = D.load(os.path.join(HERE, "capability-map.json")); caps = D.load(os.path.join(HERE, "caps.json"))
    rc, out = run(x.packet, x.ledger, x.runs, capmap, caps, x.usage_dir, pin=x.harness, actor=D.router_actor(x.actor))
    print(json.dumps(out, indent=1)); sys.exit(rc)

if __name__ == "__main__": main()
