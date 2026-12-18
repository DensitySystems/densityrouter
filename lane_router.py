#!/usr/bin/env python3
"""Decide-only lane router.

Credit: Federalist Patriot.

This module picks a landing for a job. It does not dispatch, send, post, or pay.
A default call writes nothing. An audit file is opened only when the caller
passes audit_path. The harness score in dispatcher.route is a separate contract.
"""
import copy
import json
import os
import re

CREDIT = "Federalist Patriot"
LANDINGS = ("take", "bounce", "hold", "escalate", "reject")
PRIORITIES = ("P0", "P1", "P2", "P3")
LADDER = ("lane_worker", "architect", "sequencing_owner", "router_owner", "human_owner")
EXTERNAL = ("send", "post", "payment")
_UNSET = object()
PIN = 0.10
W_FIT = 0.5
W_HEADROOM = 0.4
W_PRIORITY = 0.02
RED_HEADROOM = 0.10
DISK_HEADROOM_FLOOR = 0.05
DEFAULT_SHARED_CAP = 2
DEFAULT_STRICT_CAP = 1
DEFAULT_DEPTH = 8
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
TERM_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")

__all__ = [
    "CREDIT",
    "LANDINGS",
    "LaneRouter",
    "normalize_landing",
    "validate_map",
]


def normalize_landing(decision):
    """Fail closed when a decision has no known landing."""
    if isinstance(decision, dict) and decision.get("landing") in LANDINGS:
        return decision
    job_id = decision.get("job_id") if isinstance(decision, dict) else None
    lane = decision.get("lane") if isinstance(decision, dict) else None
    return _blank(
        job_id,
        "escalate",
        "undefined landing",
        lane=lane,
        escalation=_step(1, None),
        held=False,
    )


def validate_map(data):
    """Return a normalized lane map or raise ValueError. The message names no path."""
    if not isinstance(data, dict):
        raise ValueError("lane map is not usable")
    allowed = {"credit", "backpressure_depth", "banned_terms", "workers", "lanes"}
    if set(data) - allowed:
        raise ValueError("lane map is not usable")
    credit = data.get("credit", CREDIT)
    if credit != CREDIT:
        raise ValueError("lane map is not usable")
    depth = data.get("backpressure_depth", DEFAULT_DEPTH)
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= 10000:
        raise ValueError("lane map is not usable")
    workers = _workers(data.get("workers"))
    lanes = _lanes(data.get("lanes"), workers)
    banned = _terms(data.get("banned_terms", []))
    return {
        "credit": CREDIT,
        "backpressure_depth": depth,
        "banned_terms": banned,
        "workers": workers,
        "lanes": lanes,
    }


def _workers(raw):
    if not isinstance(raw, dict) or not raw:
        raise ValueError("lane map is not usable")
    out = {}
    for name, body in raw.items():
        if not isinstance(name, str) or not ID_RE.fullmatch(name) or not isinstance(body, dict):
            raise ValueError("lane map is not usable")
        allowed = {"priority", "concurrency", "retired"}
        if set(body) - allowed or "priority" not in body:
            raise ValueError("lane map is not usable")
        priority = body["priority"]
        if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 100:
            raise ValueError("lane map is not usable")
        item = {"priority": priority, "retired": bool(body.get("retired", False))}
        if "concurrency" in body:
            cap = body["concurrency"]
            if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= 100:
                raise ValueError("lane map is not usable")
            item["concurrency"] = cap
        if not isinstance(body.get("retired", False), bool):
            raise ValueError("lane map is not usable")
        out[name] = item
    return out


def _lanes(raw, workers):
    if not isinstance(raw, dict) or not raw:
        raise ValueError("lane map is not usable")
    out = {}
    for name, body in raw.items():
        if not isinstance(name, str) or not ID_RE.fullmatch(name) or not isinstance(body, dict):
            raise ValueError("lane map is not usable")
        mode = body.get("mode")
        if mode == "strict":
            if set(body) - {"mode", "owner"}:
                raise ValueError("lane map is not usable")
            owner = body.get("owner")
            if not isinstance(owner, str) or owner not in workers:
                raise ValueError("lane map is not usable")
            out[name] = {"mode": "strict", "owner": owner}
        elif mode == "shared":
            if set(body) - {"mode", "members"}:
                raise ValueError("lane map is not usable")
            members = body.get("members")
            if not isinstance(members, list) or not members:
                raise ValueError("lane map is not usable")
            seen = set()
            norm = []
            for member in members:
                if not isinstance(member, dict) or set(member) != {"id", "fit"}:
                    raise ValueError("lane map is not usable")
                ident = member["id"]
                fit = member["fit"]
                if not isinstance(ident, str) or ident not in workers or ident in seen:
                    raise ValueError("lane map is not usable")
                if isinstance(fit, bool) or not isinstance(fit, (int, float)) or not 0 <= float(fit) <= 1:
                    raise ValueError("lane map is not usable")
                seen.add(ident)
                norm.append({"id": ident, "fit": float(fit)})
            out[name] = {"mode": "shared", "members": norm}
        else:
            raise ValueError("lane map is not usable")
    return out


def _terms(raw):
    if not isinstance(raw, list):
        raise ValueError("lane map is not usable")
    out = []
    for term in raw:
        norm = _term(term)
        if norm in out:
            raise ValueError("lane map is not usable")
        out.append(norm)
    return out


def _term(value):
    if not isinstance(value, str):
        raise ValueError("banned term is not usable")
    norm = value.strip().lower()
    if not TERM_RE.fullmatch(norm):
        raise ValueError("banned term is not usable")
    return norm


def _step(step, gate):
    step = 5 if gate in ("G1", "G2") else step
    return {
        "step": step,
        "role": LADDER[step - 1],
        "skipped_ladder": gate in ("G1", "G2"),
    }


def _blank(job_id, landing, reason, lane=None, gate=None, worker=None, lane_mode=None,
           bounce_from=None, skipped=None, scores=None, escalation=None, held=False,
           waiting_on=None, priority=None):
    return {
        "job_id": job_id,
        "landing": landing,
        "reason": reason,
        "lane": lane,
        "lane_mode": lane_mode,
        "gate": gate,
        "worker": worker,
        "bounce_from": bounce_from,
        "skipped": skipped or [],
        "scores": scores or [],
        "escalation": escalation,
        "held": held,
        "waiting_on": waiting_on or [],
        "priority": priority,
    }


class LaneRouter:
    """In-memory lane router. preview and canary do not append the audit log."""

    def __init__(self, spec, audit_path=None):
        self.spec = validate_map(spec)
        self.workers = self.spec["workers"]
        self.lanes = self.spec["lanes"]
        self.banned = list(self.spec["banned_terms"])
        self.backpressure_depth = self.spec["backpressure_depth"]
        self.audit_path = audit_path
        self.audit = []
        self.overrides = {}
        self.usage = {}
        self.inflight = {}
        self.jobs = {}
        self.escalations = {}
        self.seq = 0
        self.clock = 0
        self.disk_headroom = None

    @classmethod
    def load(cls, path, audit_path=None):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return cls(data, audit_path=audit_path)

    @classmethod
    def load_default(cls, audit_path=None):
        here = os.path.dirname(os.path.abspath(__file__))
        return cls.load(os.path.join(here, "lane-map.example.json"), audit_path=audit_path)

    def set_usage(self, worker, headroom=None, breaker_open=None, available=None):
        if worker not in self.workers:
            raise ValueError("unknown worker")
        cur = self._usage_of(worker)
        if headroom is not None:
            cur["headroom"] = _fraction(headroom, "headroom")
        if breaker_open is not None:
            if not isinstance(breaker_open, bool):
                raise ValueError("breaker_open must be true or false")
            cur["breaker_open"] = breaker_open
        if available is not None:
            if not isinstance(available, bool):
                raise ValueError("available must be true or false")
            cur["available"] = available
        self.usage[worker] = cur

    def set_inflight(self, worker, count):
        if worker not in self.workers:
            raise ValueError("unknown worker")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0 or count > 100:
            raise ValueError("inflight count is not usable")
        self.inflight[worker] = ["seed-%s-%s" % (worker, i) for i in range(count)]

    def set_disk_headroom(self, fraction):
        """Read-only meter. This does not delete files to free space."""
        if fraction is None:
            self.disk_headroom = None
            return
        self.disk_headroom = _fraction(fraction, "disk headroom")

    def append_banned(self, term, actor):
        """Append one owner-managed term. There is no remove."""
        actor = _actor(actor)
        norm = _term(term)
        if norm in self.banned:
            raise ValueError("banned term is already present")
        self.banned.append(norm)
        self._audit("banned_term", actor=actor, term=norm)
        return norm

    def preview(self, job, reserved=None):
        data, overlay, error = _split_job(job)
        if error is not None:
            return error
        saved = self.usage
        if overlay is not None:
            self.usage = _overlay_usage(saved, self.workers, overlay)
        try:
            decision = self.evaluate(data, reserved=reserved)
        finally:
            self.usage = saved
        decision["command"] = _command(data) if decision["landing"] != "reject" else None
        return decision

    def evaluate(self, job, reserved=None):
        data, _overlay, error = _split_job(job)
        if error is not None:
            return error
        reserved = set(reserved or ())
        priority = data["priority"]
        lane_id = data["type"]
        if self._gate_g1(data):
            return self._gated(data, "G1", "external action without human approval")
        if self._banned_hit(data["text"]):
            return self._gated(data, "G2", "banned term")
        lane = self.lanes.get(lane_id)
        if lane is None:
            return self._gated(data, "G3", "unknown job type", lane=None)
        mode = lane["mode"]
        target = data["target"]
        owner = self._effective_owner(lane_id) if mode == "strict" else None
        if target is not None and target not in self.workers:
            return self._gated(data, "G4", "unknown worker", lane=lane_id, lane_mode=mode)
        if mode == "strict" and target is not None and target != owner:
            return self._gated(data, "G4", "strict lane lock", lane=lane_id, lane_mode=mode)
        if mode == "strict" and self.workers[owner]["retired"]:
            return self._gated(data, "G2", "retired worker", lane=lane_id, lane_mode=mode)
        if target is not None and target in self.workers and self.workers[target]["retired"]:
            return self._gated(data, "G2", "retired worker", lane=lane_id, lane_mode=mode)
        skipped, ranked = self._rank(lane_id, lane, target)
        if mode == "strict":
            return normalize_landing(self._strict_landing(
                data, owner, skipped, ranked, reserved, priority
            ))
        if not ranked:
            return self._gated(data, None, "no eligible worker", lane=lane_id, lane_mode=mode, skipped=skipped)
        if self._paused(lane_id):
            return self._hold(data, "paused", lane_id, mode, skipped, ranked, [row["worker"] for row in ranked], priority)
        return normalize_landing(self._shared_landing(data, skipped, ranked, reserved, priority))

    def enqueue(self, job, now=None):
        data, _overlay, error = _split_job(job)
        if error is not None:
            return error
        if data["id"] in self.jobs:
            return _blank(data["id"], "reject", "bad input: duplicate id", priority=data["priority"])
        self._touch(now)
        decision = self.evaluate(data)
        decision["command"] = None
        if decision["landing"] == "reject":
            return decision
        record = self._record(data, decision)
        if decision["landing"] in ("take", "bounce"):
            if data["priority"] == "P3" and self._pressure():
                decision = self._hold(
                    data, "backpressure", data["type"], self.lanes[data["type"]]["mode"],
                    decision["skipped"], decision["scores"],
                    [row["worker"] for row in decision["scores"]], data["priority"],
                )
                record = self._record(data, decision)
                self.jobs[data["id"]] = record
            else:
                self._mark_assigned(record, decision)
                self.jobs[data["id"]] = record
        elif decision["landing"] == "hold":
            self.jobs[data["id"]] = record
        elif decision["landing"] == "escalate":
            record["state"] = "escalated"
            self.jobs[data["id"]] = record
            self._record_escalation(record, decision)
        self._pump()
        stored = self.jobs.get(data["id"])
        if stored is None:
            return decision
        return self._public(stored)

    def pump(self):
        self._pump()

    def complete(self, job_id):
        job = self.jobs.get(job_id)
        if job is None or job["state"] != "assigned":
            raise ValueError("job is not assigned")
        self._release_slot(job)
        job["state"] = "done"
        self._pump()
        return self._public(job)

    def override(self, action, lane, actor, redirect_to=None, emergency=False, now=None):
        actor = _actor(actor)
        if lane not in self.lanes:
            raise ValueError("unknown lane")
        if not isinstance(emergency, bool):
            raise ValueError("emergency must be true or false")
        self._touch(now)
        current = self.overrides.get(lane)
        before = None if current is None else dict(current)
        if action == "pause":
            nxt = dict(before or {})
            nxt["paused"] = True
            self.overrides[lane] = nxt
            return self._audit("pause", actor=actor, lane=lane, before=before, after=dict(nxt))
        if action == "clear":
            if current is None:
                raise ValueError("lane has no override")
            self.overrides.pop(lane, None)
            return self._audit("clear", actor=actor, lane=lane, before=before, after=None)
        if action != "redirect":
            raise ValueError("unknown override")
        if not isinstance(redirect_to, str) or redirect_to not in self.workers:
            self._audit("override_refused", actor=actor, lane=lane, reason="unknown worker")
            raise ValueError("unknown worker")
        if self.workers[redirect_to]["retired"]:
            self._audit("override_refused", actor=actor, lane=lane, reason="retired worker")
            raise ValueError("retired worker")
        mode = self.lanes[lane]["mode"]
        if mode == "strict" and redirect_to != self.lanes[lane]["owner"] and not emergency:
            self._audit("override_refused", actor=actor, lane=lane, reason="strict lane lock")
            raise ValueError("strict lane lock")
        if mode == "shared" and not any(member["id"] == redirect_to for member in self.lanes[lane]["members"]):
            self._audit("override_refused", actor=actor, lane=lane, reason="outside pool")
            raise ValueError("outside pool")
        nxt = dict(before or {})
        nxt["redirect"] = redirect_to
        nxt["emergency"] = bool(emergency) if mode == "strict" and redirect_to != self.lanes[lane]["owner"] else False
        self.overrides[lane] = nxt
        return self._audit("redirect", actor=actor, lane=lane, before=before, after=dict(nxt), emergency=nxt["emergency"])

    def halt(self, job_id, by):
        job = self._assigned(job_id)
        by = _actor(by)
        if by != job["worker"]:
            raise ValueError("only the assigned worker can halt the job")
        self._release_slot(job)
        job["state"] = "halted"
        job["halt"] = {"by": by, "phase": "halted"}
        self._audit("halt", actor=by, job_id=job_id)
        return dict(job["halt"])

    def handoff(self, job_id, actor):
        job = self._halted(job_id)
        if job["halt"]["phase"] != "halted":
            raise ValueError("halt must come before handoff")
        actor = _actor(actor)
        job["halt"]["phase"] = "handed_off"
        step = self._record_escalation(job, self._gated(self._payload(job), None, "stop review", lane=job["lane"]))
        self._audit("handoff", actor=actor, job_id=job_id, step=step["step"])
        return dict(job["halt"])

    def clear(self, job_id, reviewer):
        job = self._halted(job_id)
        reviewer = _actor(reviewer)
        if job["halt"]["phase"] != "handed_off":
            raise ValueError("handoff must come before independent clearance")
        if reviewer == job["halt"]["by"]:
            raise ValueError("the stopping worker cannot clear the job")
        job["halt"]["phase"] = "cleared"
        job["halt"]["reviewer"] = reviewer
        self._audit("independent_clearance", actor=reviewer, job_id=job_id)
        return dict(job["halt"])

    def resume(self, job_id, actor):
        job = self._halted(job_id)
        actor = _actor(actor)
        if job["halt"]["phase"] != "cleared":
            raise ValueError("independent clearance must come before resume")
        job["halt"]["phase"] = "resumed"
        job["state"] = "resumed"
        self._audit("resume", actor=actor, job_id=job_id)
        return dict(job["halt"])

    def rewrite_spec(self, actor, text):
        actor = _actor(actor)
        if not isinstance(text, str) or text.strip() == "":
            raise ValueError("bad input")
        if self.specs_locked():
            self._audit("spec_rewrite_refused", actor=actor)
            return {"ok": False, "reason": "specs are locked while a halt is open"}
        self._audit("spec_rewrite", actor=actor, chars=len(text))
        return {"ok": True}

    def specs_locked(self):
        return any(
            isinstance(job.get("halt"), dict) and job["halt"].get("phase") in ("halted", "handed_off", "cleared")
            for job in self.jobs.values()
        )

    def advance_escalation(self, job_id, resolved=False):
        if not isinstance(resolved, bool):
            raise ValueError("resolved must be true or false")
        rec = self.escalations.get(job_id)
        if rec is None:
            raise ValueError("job has no escalation")
        if rec.get("closed"):
            raise ValueError("escalation is closed")
        if rec["step"] >= 5:
            return dict(rec)
        if rec["step"] == 4:
            if resolved:
                rec["closed"] = True
                rec["resolved_by"] = "router_owner"
                self._audit("escalation_advance", job_id=job_id, step=4, resolved=True)
                return dict(rec)
            rec["step"] = 5
            rec["role"] = LADDER[4]
            rec["history"].append(5)
            self._audit("escalation_advance", job_id=job_id, step=5, resolved=False)
            return dict(rec)
        rec["step"] += 1
        rec["role"] = LADDER[rec["step"] - 1]
        rec["history"].append(rec["step"])
        self._audit("escalation_advance", job_id=job_id, step=rec["step"], resolved=False)
        return dict(rec)

    def canary(self):
        """Eight-case battery on a copy of the live map. The caller state stays put."""
        return self._shadow()._canary_body()

    def metrics(self):
        waiting = [job for job in self.jobs.values() if job["state"] == "waiting"]
        return {
            "queue_depth": len(waiting),
            "held": [
                {"id": job["id"], "reason": job["reason"], "lane": job["lane"], "priority": job["priority"]}
                for job in waiting
            ],
            "inflight": {worker: len(ids) for worker, ids in sorted(self.inflight.items()) if ids},
            "disk_headroom": self.disk_headroom,
            "writes": self.audit_path is not None,
        }

    def observability(self):
        canary = self.canary()
        return {
            "credit": CREDIT,
            "mode": "decide-only",
            "writes": False,
            "status": {
                "mode": "decide-only",
                "canary": canary["status"],
                "cases": "%s/%s" % (canary["passed"], canary["total"]),
            },
            "queue": [
                {
                    "id": job["id"],
                    "priority": job["priority"],
                    "lane": job["lane"],
                    "reason": job["reason"],
                    "state": job["state"],
                }
                for job in self.jobs.values()
                if job["state"] in ("waiting", "halted")
            ],
            "views": {
                "control_map": self._view_control(),
                "simulator": self._view_simulator(),
                "escalation": self._view_escalation(),
                "health": self._view_health(canary),
            },
        }

    def cap_for(self, worker):
        body = self.workers[worker]
        if "concurrency" in body:
            return body["concurrency"]
        if any(lane["mode"] == "strict" and lane["owner"] == worker for lane in self.lanes.values()):
            return DEFAULT_STRICT_CAP
        return DEFAULT_SHARED_CAP

    def _canary_body(self):
        shared = self._first_shared()
        strict = self._first_strict()
        cases = []
        if shared is None or strict is None:
            return {"status": "DEGRADED", "passed": 0, "total": 8, "cases": []}
        cases.append(self._expect(
            "external-action gate",
            {"id": "canary-g1", "type": shared, "external_action": "send", "human_approval": False},
            lambda d: d["landing"] == "escalate" and d["gate"] == "G1" and d["escalation"]["role"] == "human_owner",
        ))
        probe = self.banned[0] if self.banned else "payment-send"
        cases.append(self._expect(
            "banned-term gate",
            {"id": "canary-g2", "type": shared, "text": probe},
            lambda d: d["landing"] == "escalate" and d["gate"] == "G2" and d["escalation"]["skipped_ladder"] is True,
        ))
        owner = self._effective_owner(strict)
        others = [name for name in self.workers if name != owner]
        if not others:
            return {"status": "DEGRADED", "passed": 0, "total": 8, "cases": cases}
        other = others[0]
        cases.append(self._expect(
            "strict-lane lock",
            {"id": "canary-g4", "type": strict, "target": other},
            lambda d: d["landing"] == "escalate" and d["gate"] == "G4",
        ))
        top = self.evaluate({"id": "canary-top", "type": shared})
        winner = top["worker"]
        if winner:
            self.set_inflight(winner, self.cap_for(winner))
            bounced = self.evaluate({"id": "canary-bounce", "type": shared})
            self.inflight.pop(winner, None)
            bounce_ok = bounced["landing"] == "bounce" and bounced["worker"] not in (None, winner) and bounced["bounce_from"] == winner
            bounce_landing = bounced["landing"]
            bounce_gate = bounced["gate"]
        else:
            bounce_ok = False
            bounce_landing = top["landing"]
            bounce_gate = top["gate"]
        cases.append({
            "name": "shared-pool bounce",
            "ok": bounce_ok,
            "landing": bounce_landing,
            "gate": bounce_gate,
        })
        pick = _pin_pick(top["scores"]) if top["scores"] else None
        if pick:
            cases.append(self._expect(
                "explicit-target take",
                {"id": "canary-pin", "type": shared, "target": pick},
                lambda d: d["landing"] == "take" and d["worker"] == pick,
            ))
        else:
            cases.append({"name": "explicit-target take", "ok": False, "landing": None, "gate": None})
        cases.append(self._expect(
            "unknown job type",
            {"id": "canary-g3", "type": "missing-lane"},
            lambda d: d["landing"] == "escalate" and d["gate"] == "G3",
        ))
        self.set_usage(owner, breaker_open=True)
        held = self.evaluate({"id": "canary-hold", "type": strict})
        self.usage.pop(owner, None)
        cases.append({
            "name": "strict-owner hold",
            "ok": held["landing"] == "hold" and held["gate"] is None and "breaker" in held["reason"],
            "landing": held["landing"],
            "gate": held["gate"],
        })
        healthy = self.evaluate({"id": "canary-ok", "type": shared})
        cases.append({
            "name": "healthy shared take",
            "ok": healthy["landing"] == "take" and healthy["worker"] == (healthy["scores"][0]["worker"] if healthy["scores"] else None),
            "landing": healthy["landing"],
            "gate": healthy["gate"],
        })
        passed = sum(1 for case in cases if case["ok"])
        return {
            "status": "HEALTHY" if passed == 8 else "DEGRADED",
            "passed": passed,
            "total": 8,
            "cases": cases,
        }

    def _expect(self, name, job, check):
        decision = self.evaluate(job)
        return {
            "name": name,
            "ok": bool(check(decision)),
            "landing": decision["landing"],
            "gate": decision["gate"],
        }

    def _view_control(self):
        lanes = []
        for name, lane in self.lanes.items():
            chain = self.evaluate({"id": "inspector-%s" % name, "type": name})
            lanes.append({
                "id": name,
                "mode": lane["mode"],
                "owner": lane.get("owner"),
                "members": list(lane.get("members") or []),
                "override": self.overrides.get(name),
                "chain": chain["scores"],
                "skipped": chain["skipped"],
            })
        workers = []
        for name, body in self.workers.items():
            membership = [
                lane_id for lane_id, lane in self.lanes.items()
                if (lane["mode"] == "strict" and lane["owner"] == name)
                or any(member["id"] == name for member in lane.get("members") or [])
            ]
            inflight = len(self.inflight.get(name) or [])
            workers.append({
                "id": name,
                "priority": body["priority"],
                "concurrency": self.cap_for(name),
                "retired": body["retired"],
                "inflight": inflight,
                "lanes": membership,
                "blast_radius": len(membership) + inflight,
            })
        return {"lanes": lanes, "workers": workers, "filters": ["strict", "shared", "overrides"]}

    def _view_simulator(self):
        shadow = self._shadow()
        shared = shadow._first_shared() or "code_edit"
        strict = shadow._first_strict() or "refactor"
        owner = shadow._effective_owner(strict) if strict in shadow.lanes else None
        other = next((name for name in shadow.workers if name != owner), None)
        top = shadow.evaluate({"id": "sim-top", "type": shared}) if shared in shadow.lanes else None
        presets = []
        specs = [
            ("external-action gate", {"id": "sim-g1", "type": shared, "external_action": "send"}),
            ("banned-term gate", {"id": "sim-g2", "type": shared, "text": shadow.banned[0] if shadow.banned else "payment-send"}),
            ("strict-lane lock", {"id": "sim-g4", "type": strict, "target": other}),
            ("explicit-target take", {"id": "sim-pin", "type": shared, "target": _pin_pick(top["scores"]) if top and top["scores"] else None}),
        ]
        for name, job in specs:
            if job.get("target") is None and "target" in job:
                continue
            presets.append({"name": name, "job": {k: v for k, v in job.items() if k != "id"}, "decision": shadow.preview(job)})
        if top and top["worker"]:
            bounce = self._shadow()
            bounce.set_inflight(top["worker"], bounce.cap_for(top["worker"]))
            job = {"id": "sim-bounce", "type": shared}
            presets.insert(3, {"name": "shared-pool bounce", "job": {"type": shared}, "decision": bounce.preview(job)})
        return {
            "presets": presets,
            "priorities": list(PRIORITIES),
            "red_zone_headroom": RED_HEADROOM,
            "note": "Dry-run preview. Nothing is sent.",
        }

    def _view_escalation(self):
        return {
            "ladder": [{"step": i + 1, "role": role} for i, role in enumerate(LADDER)],
            "open": [dict(rec) for rec in self.escalations.values() if not rec.get("closed")],
            "zero_bottleneck": not self.specs_locked(),
            "stop_review": {
                "order": ["halt", "handoff", "independent_clearance", "resume"],
                "open": [
                    {"job_id": job["id"], "phase": job["halt"]["phase"], "by": job["halt"]["by"]}
                    for job in self.jobs.values()
                    if isinstance(job.get("halt"), dict) and job["halt"].get("phase") != "resumed"
                ],
            },
            "invariants": [
                "The stopping worker cannot rewrite a spec while a halt is open.",
                "No independent reviewer acts before escalation handoff.",
                "Resume waits for a different reviewer to clear the job after handoff.",
            ],
        }

    def _view_health(self, canary):
        return {
            "canary": canary,
            "audit": list(self.audit),
            "policy": {"unbypassable": ["G1", "G2"], "emergency_may_override": ["G4"]},
            "metrics": self.metrics(),
        }

    def _strict_landing(self, data, owner, skipped, ranked, reserved, priority):
        lane_id = data["type"]
        usage = self._usage_of(owner)
        if not usage["available"]:
            return self._gated(data, None, "strict owner unavailable", lane=lane_id, lane_mode="strict", skipped=skipped)
        skip = _skip_usage(usage)
        if skip is not None:
            return self._hold(data, skip, lane_id, "strict", skipped, ranked, [owner], priority)
        if self._paused(lane_id):
            return self._hold(data, "paused", lane_id, "strict", skipped, ranked, [owner], priority)
        if owner in reserved or self._count(owner) >= self.cap_for(owner):
            return self._hold(data, "at cap", lane_id, "strict", skipped, ranked, [owner], priority)
        reason = "explicit target" if data["target"] == owner else "top score"
        return self._take(data, owner, lane_id, "strict", skipped, ranked, priority, reason, bounce_from=None)

    def _shared_landing(self, data, skipped, ranked, reserved, priority):
        lane_id = data["type"]
        mode = "shared"
        first = ranked[0]["worker"]
        chosen = None
        for row in ranked:
            worker = row["worker"]
            if worker in reserved or self._count(worker) >= self.cap_for(worker):
                continue
            chosen = worker
            break
        if chosen is None:
            return self._hold(
                data, "pool full", lane_id, mode, skipped, ranked,
                [row["worker"] for row in ranked], priority,
            )
        if chosen == first:
            reason = "explicit target" if data["target"] == chosen else "top score"
            return self._take(data, chosen, lane_id, mode, skipped, ranked, priority, reason, None)
        return self._take(data, chosen, lane_id, mode, skipped, ranked, priority, "bounced", first, landing="bounce")

    def _rank(self, lane_id, lane, target):
        if lane["mode"] == "strict":
            owner = self._effective_owner(lane_id)
            fit = 1.0
            members = [{"id": owner, "fit": fit}]
        else:
            redirect = (self.overrides.get(lane_id) or {}).get("redirect")
            members = list(lane["members"])
            if redirect is not None:
                members = [member for member in members if member["id"] == redirect]
        skipped = []
        ranked = []
        for member in members:
            worker = member["id"]
            if self.workers[worker]["retired"]:
                skipped.append({"worker": worker, "reason": "retired worker"})
                continue
            usage = self._usage_of(worker)
            if not usage["available"]:
                skipped.append({"worker": worker, "reason": "worker unavailable"})
                continue
            reason = _skip_usage(usage)
            if reason is not None:
                skipped.append({"worker": worker, "reason": reason})
                continue
            pin = PIN if target == worker else 0.0
            score = round(
                W_FIT * member["fit"]
                + W_HEADROOM * usage["headroom"]
                + W_PRIORITY * self.workers[worker]["priority"]
                + pin,
                6,
            )
            ranked.append({
                "worker": worker,
                "fit": member["fit"],
                "headroom": usage["headroom"],
                "priority": self.workers[worker]["priority"],
                "pin": pin,
                "score": score,
            })
        ranked.sort(key=lambda row: (-row["score"], -row["priority"], -row["fit"], row["worker"]))
        return skipped, ranked

    def _gated(self, data, gate, reason, lane=_UNSET, lane_mode=None, skipped=None):
        block = _step(1, gate)
        if lane is _UNSET:
            lane = data.get("type")
        return _blank(
            data.get("id"),
            "escalate",
            reason,
            lane=lane,
            gate=gate,
            lane_mode=lane_mode,
            skipped=skipped,
            escalation=block,
            priority=data.get("priority"),
        )

    def _hold(self, data, reason, lane, mode, skipped, ranked, waiting_on, priority):
        return _blank(
            data["id"], "hold", reason, lane=lane, lane_mode=mode, skipped=skipped,
            scores=ranked, held=True, waiting_on=list(waiting_on), priority=priority,
        )

    def _take(self, data, worker, lane, mode, skipped, ranked, priority, reason, bounce_from, landing="take"):
        return _blank(
            data["id"], landing, reason, lane=lane, lane_mode=mode, worker=worker,
            bounce_from=bounce_from, skipped=skipped, scores=ranked, priority=priority,
        )

    def _record(self, data, decision):
        self.seq += 1
        return {
            "id": data["id"],
            "type": data["type"],
            "priority": data["priority"],
            "text": data["text"],
            "target": data["target"],
            "external_action": data["external_action"],
            "human_approval": data["human_approval"],
            "enqueued_at": self.clock,
            "seq": self.seq,
            "state": "waiting" if decision["landing"] == "hold" else decision["landing"],
            "landing": decision["landing"],
            "reason": decision["reason"],
            "gate": decision["gate"],
            "worker": decision["worker"],
            "lane": decision["lane"],
            "bounce_from": decision["bounce_from"],
            "waiting_on": list(decision["waiting_on"]),
            "skipped": decision["skipped"],
            "scores": decision["scores"],
            "escalation": decision["escalation"],
            "halt": None,
        }

    def _mark_assigned(self, record, decision):
        record["state"] = "assigned"
        record["landing"] = decision["landing"]
        record["reason"] = decision["reason"]
        record["worker"] = decision["worker"]
        record["bounce_from"] = decision["bounce_from"]
        record["gate"] = decision["gate"]
        record["waiting_on"] = []
        self.inflight.setdefault(decision["worker"], []).append(record["id"])

    def _release_slot(self, job):
        worker = job.get("worker")
        if not worker:
            return
        slots = [item for item in self.inflight.get(worker, []) if item != job["id"]]
        if slots:
            self.inflight[worker] = slots
        else:
            self.inflight.pop(worker, None)

    def _pump(self):
        waiting = [job for job in self.jobs.values() if job["state"] == "waiting"]
        waiting.sort(key=lambda job: (_tier(job["priority"]), job["enqueued_at"], job["seq"]))
        reserved = {name: set() for name in PRIORITIES}
        for job in waiting:
            tier = job["priority"]
            payload = self._payload(job)
            if tier == "P3" and self._pressure():
                probed = self.evaluate(payload, reserved=reserved[tier])
                if probed["landing"] in ("take", "bounce"):
                    job["landing"] = "hold"
                    job["reason"] = "backpressure"
                    job["held"] = True
                    job["waiting_on"] = [row["worker"] for row in probed["scores"]]
                    reserved[tier].update(job["waiting_on"])
                    continue
            decision = self.evaluate(payload, reserved=reserved[tier])
            if decision["landing"] in ("take", "bounce"):
                self._mark_assigned(job, decision)
                continue
            job["landing"] = decision["landing"]
            job["reason"] = decision["reason"]
            job["gate"] = decision["gate"]
            job["worker"] = decision["worker"]
            job["bounce_from"] = decision["bounce_from"]
            job["waiting_on"] = list(decision["waiting_on"])
            job["escalation"] = decision["escalation"]
            if decision["landing"] == "hold":
                reserved[tier].update(decision["waiting_on"])
            elif decision["landing"] == "escalate":
                job["state"] = "escalated"
                self._record_escalation(job, decision)

    def _pressure(self):
        if self.disk_headroom is not None and self.disk_headroom < DISK_HEADROOM_FLOOR:
            return True
        held = [
            job for job in self.jobs.values()
            if job["state"] == "waiting" and job.get("reason") != "backpressure"
        ]
        return len(held) >= self.backpressure_depth

    def _record_escalation(self, job, decision):
        block = decision.get("escalation") or _step(1, decision.get("gate"))
        current = self.escalations.get(job["id"])
        if current is not None:
            return current
        rec = {
            "job_id": job["id"],
            "step": block["step"],
            "role": block["role"],
            "skipped_ladder": block["skipped_ladder"],
            "gate": decision.get("gate"),
            "reason": decision.get("reason"),
            "closed": False,
            "history": [block["step"]],
        }
        self.escalations[job["id"]] = rec
        self._audit("escalation", job_id=job["id"], step=rec["step"], role=rec["role"], gate=rec["gate"])
        return rec

    def _public(self, job):
        return _blank(
            job["id"],
            job["landing"],
            job["reason"],
            lane=job["lane"],
            gate=job["gate"],
            worker=job["worker"],
            bounce_from=job.get("bounce_from"),
            skipped=job.get("skipped") or [],
            scores=job.get("scores") or [],
            escalation=self.escalations.get(job["id"]) or job.get("escalation"),
            held=job["state"] == "waiting",
            waiting_on=job.get("waiting_on") or [],
            priority=job["priority"],
            lane_mode=self.lanes.get(job["lane"], {}).get("mode") if job.get("lane") in self.lanes else None,
        )

    def _payload(self, job):
        return {
            "id": job["id"],
            "type": job["type"],
            "priority": job["priority"],
            "text": job["text"],
            "target": job["target"],
            "external_action": job["external_action"],
            "human_approval": job["human_approval"],
        }

    def _assigned(self, job_id):
        job = self.jobs.get(job_id)
        if job is None or job["state"] != "assigned":
            raise ValueError("only an assigned job can halt")
        return job

    def _halted(self, job_id):
        job = self.jobs.get(job_id)
        if job is None or not isinstance(job.get("halt"), dict):
            raise ValueError("job is not halted")
        if job["halt"].get("phase") == "resumed":
            raise ValueError("job is not halted")
        return job

    def _effective_owner(self, lane_id):
        lane = self.lanes[lane_id]
        redirect = (self.overrides.get(lane_id) or {}).get("redirect")
        if redirect:
            return redirect
        return lane["owner"]

    def _paused(self, lane_id):
        return bool((self.overrides.get(lane_id) or {}).get("paused"))

    def _count(self, worker):
        return len(self.inflight.get(worker) or [])

    def _usage_of(self, worker):
        base = {"headroom": 1.0, "breaker_open": False, "available": True}
        base.update(self.usage.get(worker) or {})
        return base

    def _banned_hit(self, text):
        folded = text.lower()
        return any(term in folded for term in self.banned)

    def _gate_g1(self, data):
        return data["external_action"] in EXTERNAL and data["human_approval"] is not True

    def _touch(self, now):
        if now is None:
            self.clock += 1
        else:
            if isinstance(now, bool) or not isinstance(now, (int, float)):
                raise ValueError("bad input: clock")
            self.clock = now
        return self.clock

    def _audit(self, kind, **fields):
        rec = {"n": len(self.audit) + 1, "kind": kind, "at": self.clock}
        rec.update(fields)
        self.audit.append(rec)
        if self.audit_path:
            line = json.dumps(rec, sort_keys=True) + "\n"
            fd = os.open(self.audit_path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        return dict(rec)

    def _shadow(self):
        shadow = LaneRouter(copy.deepcopy(self.spec))
        shadow.banned = list(self.banned)
        shadow.overrides = copy.deepcopy(self.overrides)
        shadow.usage = copy.deepcopy(self.usage)
        shadow.disk_headroom = self.disk_headroom
        return shadow

    def _first_shared(self):
        for name, lane in self.lanes.items():
            if lane["mode"] == "shared" and len(lane["members"]) >= 2:
                return name
        return None

    def _first_strict(self):
        for name, lane in self.lanes.items():
            if lane["mode"] == "strict":
                return name
        return None


def _pin_pick(scores):
    if not scores:
        return None
    top = scores[0]
    for row in scores[1:]:
        if row["score"] + PIN >= top["score"] - 1e-9:
            return row["worker"]
    return top["worker"]


def _skip_usage(usage):
    if usage["breaker_open"]:
        return "breaker open"
    if usage["headroom"] <= 0:
        return "out of usage"
    if usage["headroom"] <= RED_HEADROOM:
        return "usage red zone"
    return None


def _tier(priority):
    return PRIORITIES.index(priority)


def _fraction(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= float(value) <= 1:
        raise ValueError("%s must be from 0 to 1" % label)
    return float(value)


def _actor(value):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValueError("bad input: actor")
    return value


def _overlay_usage(saved, workers, headroom):
    nxt = copy.deepcopy(saved)
    for worker in workers:
        cur = {"headroom": 1.0, "breaker_open": False, "available": True}
        cur.update(nxt.get(worker) or {})
        cur["headroom"] = headroom
        nxt[worker] = cur
    return nxt


def _split_job(job):
    if not isinstance(job, dict):
        return None, None, _blank(None, "reject", "bad input: job")
    data = dict(job)
    overlay = None
    if "headroom" in data:
        try:
            overlay = _fraction(data.pop("headroom"), "headroom")
        except ValueError:
            return None, None, _blank(data.get("id") if isinstance(data.get("id"), str) else None, "reject", "bad input: headroom")
    allowed = {"id", "type", "priority", "text", "target", "external_action", "human_approval"}
    if set(data) - allowed:
        return None, None, _blank(_id_or_none(data.get("id")), "reject", "bad input: field")
    ident = data.get("id")
    if not isinstance(ident, str) or not ID_RE.fullmatch(ident):
        return None, None, _blank(ident if isinstance(ident, str) else None, "reject", "bad input: id")
    kind = data.get("type")
    if "type" not in data or not isinstance(kind, str) or not ID_RE.fullmatch(kind):
        return None, None, _blank(ident, "reject", "bad input: type")
    if "priority" not in data:
        priority = "P2"
    else:
        priority = data.get("priority")
        if priority not in PRIORITIES:
            return None, None, _blank(ident, "reject", "bad input: priority")
    text = data.get("text", "")
    if not isinstance(text, str):
        return None, None, _blank(ident, "reject", "bad input: text")
    target = data.get("target", None)
    if target is not None and (not isinstance(target, str) or not ID_RE.fullmatch(target)):
        return None, None, _blank(ident, "reject", "bad input: target")
    external = data.get("external_action", None)
    if external is not None and external not in EXTERNAL:
        return None, None, _blank(ident, "reject", "bad input: external_action")
    approved = data.get("human_approval", False)
    if not isinstance(approved, bool):
        return None, None, _blank(ident, "reject", "bad input: human_approval")
    norm = {
        "id": ident,
        "type": kind,
        "priority": priority,
        "text": text,
        "target": target,
        "external_action": external,
        "human_approval": approved,
    }
    return norm, overlay, None


def _id_or_none(value):
    return value if isinstance(value, str) else None


def _command(job):
    parts = [
        "python3", "dispatcher.py", "lane-decide",
        "--map", "lane-map.example.json",
        "--type", job["type"],
        "--priority", job["priority"],
        "--id", job["id"],
    ]
    if job["target"]:
        parts.extend(["--target", job["target"]])
    if job["external_action"]:
        parts.extend(["--external", job["external_action"]])
    if job["human_approval"]:
        parts.append("--approved")
    return " ".join(parts)
