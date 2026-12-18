"""Federalist Patriot lane router.

Credit: Federalist Patriot.
Run: python3 -m pytest tests/test_lane_router.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.environ["DENSITYROUTER_CONFIG"] = os.path.join(HERE, "fixtures", "test.config")
sys.path.insert(0, ROOT)

import dispatcher as D
import lane_router as LR
from http.server import ThreadingHTTPServer
import panel

CAP = D.load(os.path.join(ROOT, "capability-map.json"))
CAPS = D.load(os.path.join(ROOT, "caps.json"))


def job(**kw):
    base = {
        "id": "job-1",
        "type": "code_edit",
        "priority": "P2",
        "text": "",
        "target": None,
        "external_action": None,
        "human_approval": False,
    }
    base.update(kw)
    return base


def caps_map():
    return {
        "backpressure_depth": 8,
        "workers": {
            "solo": {"priority": 2},
            "pool-a": {"priority": 2},
            "pool-b": {"priority": 1},
        },
        "lanes": {
            "owned": {"mode": "strict", "owner": "solo"},
            "wide": {
                "mode": "shared",
                "members": [
                    {"id": "pool-a", "fit": 0.8},
                    {"id": "pool-b", "fit": 0.8},
                ],
            },
            "only": {"mode": "shared", "members": [{"id": "pool-a", "fit": 1.0}]},
        },
    }


class LaneRouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.router = LR.LaneRouter.load_default()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_harness_route_contract_unchanged(self):
        routed = D.route("research the topic", CAP, CAPS)
        metered = [row["harness"] for row in routed["ranked"] if row["harness"] in ("grok-build", "cursor", "agy-gemini")]
        self.assertEqual(metered, ["agy-gemini", "grok-build", "cursor"])
        self.assertTrue(routed["ranked"])

    def test_map_rejects_bad_shapes(self):
        with self.assertRaises(ValueError):
            LR.validate_map([])
        with self.assertRaises(ValueError):
            LR.LaneRouter({"credit": "other-credit", "workers": {"solo": {"priority": 1}}, "lanes": {"owned": {"mode": "strict", "owner": "solo"}}})
        with self.assertRaises(ValueError):
            LR.LaneRouter({"workers": {"solo": {"priority": 1}}, "lanes": {"owned": {"mode": "strict"}}})
        with self.assertRaises(ValueError):
            LR.LaneRouter({
                "workers": {"solo": {"priority": 1}, "other": {"priority": 1}},
                "lanes": {"wide": {"mode": "shared", "members": [
                    {"id": "solo", "fit": 0.5},
                    {"id": "solo", "fit": 0.4},
                ]}},
            })
        with self.assertRaises(ValueError):
            LR.LaneRouter({
                "workers": {"solo": {"priority": 1}},
                "lanes": {"wide": {"mode": "shared", "members": [{"id": "solo", "fit": 1.1}]}},
            })
        with self.assertRaises(ValueError):
            LR.LaneRouter({"workers": {"solo": {"priority": 101}}, "lanes": {"owned": {"mode": "strict", "owner": "solo"}}})
        with self.assertRaises(ValueError):
            LR.LaneRouter({"workers": {"solo": {"priority": 1, "retired": "yes"}}, "lanes": {"owned": {"mode": "strict", "owner": "solo"}}})
        loaded = LR.LaneRouter({"workers": {"solo": {"priority": 1}}, "lanes": {"owned": {"mode": "strict", "owner": "solo"}}})
        self.assertEqual(loaded.spec["credit"], "Federalist Patriot")

    def test_bad_input_is_rejected(self):
        for payload, reason in (
            ([], "job"),
            ({"type": "code_edit"}, "id"),
            ({"id": "Job", "type": "code_edit"}, "id"),
            ({"id": "job-1", "type": "Code"}, "type"),
            ({"id": "job-1", "type": "code_edit", "priority": "p2"}, "priority"),
            ({"id": "job-1", "type": "code_edit", "text": 4}, "text"),
            ({"id": "job-1", "type": "code_edit", "target": "No Worker"}, "target"),
            ({"id": "job-1", "type": "code_edit", "external_action": "wire"}, "external_action"),
            ({"id": "job-1", "type": "code_edit", "human_approval": "yes"}, "human_approval"),
            ({"id": "job-1", "type": "code_edit", "extra": 1}, "field"),
        ):
            decision = self.router.preview(payload)
            self.assertEqual(decision["landing"], "reject", payload)
            self.assertIn(reason, decision["reason"])
        self.assertEqual(self.router.preview(job())["priority"], "P2")
        self.assertEqual(self.router.jobs, {})

    def test_gates_fail_closed_and_g1_g2_skip_the_ladder(self):
        for action in ("send", "post", "payment"):
            decision = self.router.preview(job(id="g1-" + action, external_action=action))
            self.assertEqual(decision["landing"], "escalate")
            self.assertEqual(decision["gate"], "G1")
            self.assertIsNone(decision["worker"])
            self.assertEqual(decision["escalation"]["step"], 5)
            self.assertEqual(decision["escalation"]["role"], "human_owner")
            self.assertTrue(decision["escalation"]["skipped_ladder"])
        approved = self.router.preview(job(id="ok-send", external_action="send", human_approval=True))
        self.assertEqual(approved["landing"], "take")
        self.assertEqual(approved["gate"], None)
        banned = self.router.preview(job(id="g2", text="please payment-send this"))
        self.assertEqual(banned["gate"], "G2")
        self.assertEqual(banned["escalation"]["role"], "human_owner")
        self.assertNotIn("payment-send", json.dumps(banned["command"]))
        unknown_type = self.router.preview(job(id="g3", type="missing-lane"))
        self.assertEqual(unknown_type["gate"], "G3")
        self.assertIsNone(unknown_type["lane"])
        self.assertEqual(unknown_type["escalation"]["step"], 1)
        self.assertEqual(unknown_type["escalation"]["role"], "lane_worker")
        unknown_worker = self.router.preview(job(id="g4a", target="not-a-worker"))
        self.assertEqual(unknown_worker["gate"], "G4")
        self.assertEqual(unknown_worker["reason"], "unknown worker")
        strict_lock = self.router.preview(job(id="g4b", type="refactor", target="grok-build"))
        self.assertEqual(strict_lock["gate"], "G4")
        self.assertEqual(strict_lock["reason"], "strict lane lock")
        self.assertIsNone(strict_lock["worker"])

    def test_retired_worker_is_g2_and_live_peers_still_rank(self):
        spec = json.loads(json.dumps(self.router.spec))
        spec["workers"]["cursor"]["retired"] = True
        router = LR.LaneRouter(spec)
        targeted = router.preview(job(id="ret-1", target="cursor"))
        self.assertEqual(targeted["gate"], "G2")
        self.assertEqual(targeted["reason"], "retired worker")
        mixed = router.preview(job(id="ret-2"))
        self.assertEqual(mixed["landing"], "take")
        self.assertNotEqual(mixed["worker"], "cursor")
        self.assertIn({"worker": "cursor", "reason": "retired worker"}, mixed["skipped"])
        self.assertNotIn("cursor", [row["worker"] for row in mixed["scores"]])
        spec["workers"]["grok-build"]["retired"] = True
        strict = LR.LaneRouter(spec)
        owned = strict.preview(job(id="ret-3", type="lan"))
        self.assertEqual(owned["gate"], "G2")
        self.assertEqual(owned["landing"], "escalate")

    def test_candidate_skips_happen_before_scoring(self):
        self.router.set_usage("grok-build", available=False, breaker_open=True)
        unavailable = self.router.preview(job(id="skip-1", type="lan"))
        self.assertEqual(unavailable["landing"], "escalate")
        self.assertEqual(unavailable["reason"], "strict owner unavailable")
        self.assertEqual(unavailable["scores"], [])
        self.router.set_usage("grok-build", available=True, breaker_open=True)
        opened = self.router.preview(job(id="skip-2", type="lan"))
        self.assertEqual(opened["landing"], "hold")
        self.assertEqual(opened["reason"], "breaker open")
        self.router.set_usage("grok-build", breaker_open=False, headroom=0)
        empty = self.router.preview(job(id="skip-3", type="lan"))
        self.assertEqual(empty["landing"], "hold")
        self.assertEqual(empty["reason"], "out of usage")
        self.router.set_usage("grok-build", headroom=0.10)
        red = self.router.preview(job(id="skip-4", type="lan"))
        self.assertEqual(red["landing"], "hold")
        self.assertEqual(red["reason"], "usage red zone")
        self.router.set_usage("grok-build", headroom=0.11)
        kept = self.router.preview(job(id="skip-5", type="lan"))
        self.assertEqual(kept["landing"], "take")
        self.assertEqual(kept["worker"], "grok-build")
        fresh = LR.LaneRouter.load_default()
        fresh.set_usage("grok-build", breaker_open=True)
        bounced = fresh.preview(job(id="skip-6"))
        self.assertEqual(bounced["landing"], "take")
        self.assertEqual(bounced["worker"], "cursor")
        self.assertEqual(bounced["skipped"], [{"worker": "grok-build", "reason": "breaker open"}])
        self.assertNotIn("grok-build", [row["worker"] for row in bounced["scores"]])
        for name in fresh.workers:
            fresh.set_usage(name, breaker_open=True)
        none = fresh.preview(job(id="skip-7"))
        self.assertEqual(none["landing"], "escalate")
        self.assertEqual(none["reason"], "no eligible worker")

    def test_score_pin_and_tie_break(self):
        pinned = self.router.preview(job(id="pin", target="cursor"))
        cursor = next(row for row in pinned["scores"] if row["worker"] == "cursor")
        plain = next(row for row in self.router.preview(job(id="plain"))["scores"] if row["worker"] == "cursor")
        self.assertEqual(cursor["pin"], 0.10)
        self.assertEqual(plain["pin"], 0.0)
        self.assertEqual(cursor["score"], round(0.5 * 0.9 + 0.4 * 1 + 0.02 * 2 + 0.10, 6))
        self.assertEqual(pinned["landing"], "take")
        self.assertEqual(pinned["worker"], "cursor")
        self.assertEqual(pinned["reason"], "explicit target")
        top = self.router.preview(job(id="top"))
        self.assertEqual(top["worker"], "grok-build")
        self.assertEqual(top["scores"][0]["score"], round(0.5 * 0.9 + 0.4 * 1 + 0.02 * 4, 6))
        outside = self.router.preview(job(id="out", type="browser", target="claude-code"))
        self.assertEqual(outside["landing"], "take")
        self.assertEqual(outside["worker"], "agy-gemini")
        self.assertTrue(all(row["pin"] == 0 for row in outside["scores"]))
        tied = LR.LaneRouter({
            "workers": {
                "beta": {"priority": 2, "concurrency": 1},
                "alpha": {"priority": 1, "concurrency": 1},
            },
            "lanes": {"wide": {"mode": "shared", "members": [
                {"id": "alpha", "fit": 0.84},
                {"id": "beta", "fit": 0.80},
            ]}},
        })
        # 0.5*0.84 + 0.4 + 0.02*1 == 0.5*0.80 + 0.4 + 0.02*2 == 0.84. Higher priority wins.
        decision = tied.preview(job(id="tie", type="wide"))
        self.assertEqual(decision["scores"][0]["score"], decision["scores"][1]["score"])
        self.assertEqual(decision["worker"], "beta")
        fit = LR.LaneRouter({
            "workers": {
                "beta": {"priority": 2, "concurrency": 1},
                "alpha": {"priority": 2, "concurrency": 1},
            },
            "lanes": {"wide": {"mode": "shared", "members": [
                {"id": "alpha", "fit": 0.80},
                {"id": "beta", "fit": 0.60},
            ]}},
        })
        # Same score once beta receives the pin. Higher fit wins the tie.
        flipped = fit.preview(job(id="fit", type="wide", target="beta"))
        self.assertEqual(flipped["scores"][0]["score"], flipped["scores"][1]["score"])
        self.assertEqual(flipped["worker"], "alpha")
        named = LR.LaneRouter({
            "workers": {
                "beta": {"priority": 2, "concurrency": 1},
                "alpha": {"priority": 2, "concurrency": 1},
            },
            "lanes": {"wide": {"mode": "shared", "members": [
                {"id": "alpha", "fit": 0.5},
                {"id": "beta", "fit": 0.5},
            ]}},
        })
        self.assertEqual(named.preview(job(id="id", type="wide"))["worker"], "alpha")

    def test_shared_bounce_and_strict_hold(self):
        self.router.set_inflight("grok-build", 1)
        bounced = self.router.preview(job(id="bounce"))
        self.assertEqual(bounced["landing"], "bounce")
        self.assertEqual(bounced["bounce_from"], "grok-build")
        self.assertEqual(bounced["worker"], "cursor")
        self.router.set_inflight("cursor", 2)
        targeted = self.router.preview(job(id="pin-cap", target="cursor"))
        self.assertEqual(targeted["bounce_from"], "cursor")
        self.assertEqual(targeted["landing"], "bounce")
        self.assertNotEqual(targeted["worker"], "cursor")
        for name in self.router.workers:
            self.router.set_inflight(name, self.router.cap_for(name))
        full = self.router.preview(job(id="full"))
        self.assertEqual(full["landing"], "hold")
        self.assertEqual(full["reason"], "pool full")
        self.assertTrue(full["held"])
        strict = LR.LaneRouter.load_default()
        strict.set_inflight("cursor", 2)
        held = strict.preview(job(id="cap", type="refactor"))
        self.assertEqual(held["landing"], "hold")
        self.assertEqual(held["reason"], "at cap")
        self.assertNotEqual(held["landing"], "escalate")

    def test_default_concurrency_caps(self):
        router = LR.LaneRouter(caps_map())
        self.assertEqual(router.cap_for("solo"), 1)
        self.assertEqual(router.cap_for("pool-a"), 2)
        first = router.enqueue(job(id="s1", type="owned"))
        second = router.enqueue(job(id="s2", type="owned"))
        self.assertEqual(first["landing"], "take")
        self.assertEqual(second["landing"], "hold")
        self.assertEqual(second["reason"], "at cap")
        wide = LR.LaneRouter(caps_map())
        landings = [wide.enqueue(job(id="p%s" % i, type="only"))["landing"] for i in range(3)]
        self.assertEqual(landings, ["take", "take", "hold"])
        self.assertEqual(wide.jobs["p3"]["reason"] if "p3" in wide.jobs else wide.jobs["p2"]["reason"], "pool full")

    def test_sequencer_orders_tiers_and_does_not_block_other_workers(self):
        first = self.router.enqueue(job(id="a", type="lan", priority="P2"), now=1)
        self.assertEqual(first["worker"], "grok-build")
        earlier = self.router.enqueue(job(id="b", type="lan", priority="P2"), now=10)
        later = self.router.enqueue(job(id="d", type="lan", priority="P2"), now=11)
        other = self.router.enqueue(job(id="c", type="refactor", priority="P2"), now=12)
        self.assertEqual(earlier["landing"], "hold")
        self.assertEqual(later["landing"], "hold")
        self.assertEqual(other["landing"], "take")
        self.assertEqual(other["worker"], "cursor")
        self.router.complete("a")
        self.assertEqual(self.router.jobs["b"]["state"], "assigned")
        self.assertEqual(self.router.jobs["b"]["worker"], "grok-build")
        self.assertEqual(self.router.jobs["d"]["state"], "waiting")
        router = LR.LaneRouter.load_default()
        router.enqueue(job(id="a", type="lan"), now=1)
        router.enqueue(job(id="b", type="lan", priority="P2"), now=20)
        router.enqueue(job(id="d", type="lan", priority="P2"), now=5)
        router.complete("a")
        self.assertEqual(router.jobs["d"]["state"], "assigned")
        self.assertEqual(router.jobs["b"]["state"], "waiting")
        jumped = LR.LaneRouter.load_default()
        jumped.enqueue(job(id="a", type="lan", priority="P2"), now=1)
        jumped.enqueue(job(id="b", type="lan", priority="P2"), now=2)
        urgent = jumped.enqueue(job(id="e", type="lan", priority="P0"), now=3)
        self.assertEqual(urgent["landing"], "hold")
        jumped.complete("a")
        self.assertEqual(jumped.jobs["e"]["state"], "assigned")
        self.assertEqual(jumped.jobs["b"]["state"], "waiting")
        same = LR.LaneRouter.load_default()
        same.enqueue(job(id="a", type="lan"), now=1)
        same.enqueue(job(id="b", type="lan"), now=10)
        same.enqueue(job(id="d", type="lan"), now=10)
        same.complete("a")
        self.assertEqual(same.jobs["b"]["state"], "assigned")
        self.assertEqual(same.jobs["d"]["state"], "waiting")
        self.assertLess(same.jobs["b"]["seq"], same.jobs["d"]["seq"])

    def test_backpressure_holds_background_work_only(self):
        router = LR.LaneRouter.load_default()
        router.set_disk_headroom(0.04)
        background = router.enqueue(job(id="bg", priority="P3"))
        urgent = router.enqueue(job(id="hot", priority="P0"))
        self.assertEqual(background["landing"], "hold")
        self.assertEqual(background["reason"], "backpressure")
        self.assertEqual(urgent["landing"], "take")
        self.assertEqual(router.jobs["bg"]["state"], "waiting")
        router.set_disk_headroom(0.05)
        router.pump()
        self.assertEqual(router.jobs["bg"]["state"], "assigned")
        self.assertIn(router.jobs["bg"]["landing"], ("take", "bounce"))
        deep = LR.LaneRouter({
            "backpressure_depth": 2,
            "workers": {
                "owner-a": {"priority": 1, "concurrency": 1},
                "pool-a": {"priority": 3, "concurrency": 2},
            },
            "lanes": {
                "owned": {"mode": "strict", "owner": "owner-a"},
                "pool": {"mode": "shared", "members": [{"id": "pool-a", "fit": 1.0}]},
            },
        })
        deep.set_usage("owner-a", breaker_open=True)
        deep.enqueue(job(id="h1", type="owned"))
        deep.enqueue(job(id="h2", type="owned"))
        held = deep.enqueue(job(id="bg", type="pool", priority="P3"))
        taken = deep.enqueue(job(id="hot", type="pool", priority="P0"))
        self.assertEqual(held["reason"], "backpressure")
        self.assertEqual(taken["landing"], "take")
        self.assertEqual(taken["worker"], "pool-a")
        self.assertEqual(deep.jobs["bg"]["state"], "waiting")
        metrics = deep.metrics()
        self.assertGreaterEqual(metrics["queue_depth"], 2)
        self.assertIsNone(metrics["disk_headroom"])

    def test_override_audit_and_emergency_g4_only(self):
        path = os.path.join(self.tmp, "audit.jsonl")
        router = LR.LaneRouter.load_default(audit_path=path)
        before = router.preview(job(id="before", type="refactor", target="grok-build"))
        self.assertEqual(before["gate"], "G4")
        with self.assertRaises(ValueError):
            router.override("redirect", "refactor", "owner", redirect_to="grok-build", emergency=False, now=2)
        self.assertNotIn("refactor", router.overrides)
        self.assertEqual(router.audit[-1]["kind"], "override_refused")
        router.override("redirect", "refactor", "owner", redirect_to="grok-build", emergency=True, now=3)
        taken = router.preview(job(id="after", type="refactor", target="grok-build"))
        self.assertEqual(taken["landing"], "take")
        self.assertEqual(taken["worker"], "grok-build")
        self.assertIsNone(taken["gate"])
        blocked = router.preview(job(id="pay", type="refactor", external_action="payment"))
        banned = router.preview(job(id="term", type="refactor", text="public-post now"))
        self.assertEqual(blocked["gate"], "G1")
        self.assertEqual(banned["gate"], "G2")
        router.override("pause", "lan", "owner", now=4)
        paused = router.preview(job(id="paused", type="lan"))
        self.assertEqual(paused["landing"], "hold")
        self.assertEqual(paused["reason"], "paused")
        router.override("clear", "lan", "owner", now=5)
        self.assertNotIn("lan", router.overrides)
        with self.assertRaises(ValueError):
            router.override("clear", "lan", "owner", now=6)
        lines = open(path, encoding="utf-8").read().splitlines()
        self.assertGreaterEqual(len(lines), 2)
        self.assertEqual(len(lines), len(router.audit))
        self.assertIn("override_refused", lines[0])
        self.assertEqual(json.loads(lines[0])["n"], 1)
        self.assertEqual(json.loads(lines[-1])["kind"], "clear")
        size = os.path.getsize(path)
        router.preview(job(id="quiet"))
        router.canary()
        router.observability()
        self.assertEqual(os.path.getsize(path), size)
        self.assertFalse(hasattr(router, "remove_banned"))
        router.append_banned("wire-send", "owner")
        self.assertEqual(router.preview(job(id="new-term", text="wire-send"))["gate"], "G2")
        with self.assertRaises(ValueError):
            router.append_banned("wire-send", "owner")

    def test_stop_review_invariants_hold_only_the_halted_job(self):
        router = LR.LaneRouter.load_default()
        assigned = router.enqueue(job(id="job-1", type="refactor"))
        self.assertEqual(assigned["worker"], "cursor")
        self.assertFalse(router.specs_locked())
        router.halt("job-1", "cursor")
        self.assertTrue(router.specs_locked())
        self.assertFalse(router.rewrite_spec("cursor", "rewrite the spec")["ok"])
        with self.assertRaises(ValueError):
            router.clear("job-1", "reviewer")
        with self.assertRaises(ValueError):
            router.resume("job-1", "reviewer")
        router.handoff("job-1", "cursor")
        with self.assertRaises(ValueError):
            router.clear("job-1", "cursor")
        router.clear("job-1", "reviewer")
        self.assertTrue(router.specs_locked())
        with self.assertRaises(ValueError):
            router.rewrite_spec("reviewer", " ")
        resumed = router.resume("job-1", "reviewer")
        self.assertEqual(resumed["phase"], "resumed")
        self.assertFalse(router.specs_locked())
        self.assertTrue(router.rewrite_spec("reviewer", "a small edit")["ok"])
        other = LR.LaneRouter.load_default()
        other.enqueue(job(id="held", type="lan"))
        other.halt("held", "grok-build")
        nxt = other.enqueue(job(id="next", type="lan"))
        self.assertEqual(nxt["landing"], "take")
        self.assertEqual(nxt["worker"], "grok-build")
        self.assertEqual(other.jobs["held"]["state"], "halted")
        self.assertFalse(other.observability()["views"]["escalation"]["zero_bottleneck"])

    def test_escalation_ladder_and_undefined_landing(self):
        router = LR.LaneRouter.load_default()
        router.enqueue(job(id="miss", type="missing-lane"))
        self.assertEqual(router.escalations["miss"]["step"], 1)
        self.assertEqual(router.advance_escalation("miss", resolved=True)["step"], 2)
        self.assertEqual(router.advance_escalation("miss")["step"], 3)
        self.assertEqual(router.advance_escalation("miss")["step"], 4)
        closed = router.advance_escalation("miss", resolved=True)
        self.assertTrue(closed["closed"])
        self.assertEqual(closed["resolved_by"], "router_owner")
        router.enqueue(job(id="pay", external_action="send"))
        held = router.advance_escalation("pay")
        self.assertEqual(held["step"], 5)
        self.assertEqual(held["role"], "human_owner")
        self.assertFalse(held["closed"])
        again = router.advance_escalation("pay", resolved=True)
        self.assertEqual(again["step"], 5)
        undefined = LR.normalize_landing({"landing": "maybe", "job_id": "z", "lane": "code_edit"})
        self.assertEqual(undefined["landing"], "escalate")
        self.assertEqual(undefined["reason"], "undefined landing")
        self.assertEqual(undefined["escalation"]["role"], "lane_worker")

    def test_canary_is_healthy_and_side_effect_free(self):
        self.router.set_usage("cursor", headroom=0.5)
        self.router.enqueue(job(id="keep", type="research"))
        audit = list(self.router.audit)
        jobs = set(self.router.jobs)
        report = self.router.canary()
        self.assertEqual(report["status"], "HEALTHY")
        self.assertEqual(report["passed"], 8)
        self.assertEqual(report["total"], 8)
        self.assertEqual(len(report["cases"]), 8)
        self.assertEqual(self.router.audit, audit)
        self.assertEqual(set(self.router.jobs), jobs)
        self.assertEqual(self.router.usage["cursor"]["headroom"], 0.5)
        bare = dict(self.router.spec)
        bare["banned_terms"] = []
        degraded = LR.LaneRouter(bare).canary()
        self.assertEqual(degraded["status"], "DEGRADED")
        self.assertLess(degraded["passed"], 8)
        view = LR.LaneRouter.load_default().observability()
        self.assertEqual(view["credit"], "Federalist Patriot")
        self.assertEqual(view["mode"], "decide-only")
        self.assertFalse(view["writes"])
        self.assertEqual(set(view["views"]), {"control_map", "simulator", "escalation", "health"})
        self.assertEqual(view["status"]["canary"], "HEALTHY")
        self.assertTrue(view["views"]["escalation"]["zero_bottleneck"])
        self.assertEqual(view["views"]["health"]["policy"]["unbypassable"], ["G1", "G2"])
        self.assertEqual(view["views"]["health"]["policy"]["emergency_may_override"], ["G4"])
        self.assertGreaterEqual(len(view["views"]["simulator"]["presets"]), 4)
        json.dumps(view)

    def test_preview_overlay_does_not_stick_and_default_opens_nothing(self):
        stressed = self.router.preview(job(id="red", headroom=0.10))
        self.assertEqual(stressed["landing"], "escalate")
        self.assertEqual(stressed["reason"], "no eligible worker")
        again = self.router.preview(job(id="after"))
        self.assertEqual(again["landing"], "take")
        opened = []
        real = os.open

        def spy(path, flags, mode=0o777):
            opened.append(path)
            return real(path, flags, mode)

        os.open = spy
        try:
            quiet = LR.LaneRouter.load_default()
            quiet.preview(job())
            quiet.canary()
            quiet.observability()
            quiet.enqueue(job(id="saved", type="research"))
        finally:
            os.open = real
        self.assertEqual(opened, [])

    def test_cli_and_panel_are_read_only(self):
        env = os.environ.copy()
        env["DENSITYROUTER_CONFIG"] = os.path.join(HERE, "fixtures", "test.config")
        env["DISPATCH_STATE"] = self.tmp
        env["DISPATCH_KILL"] = os.path.join(self.tmp, "missing-kill")
        proc = subprocess.run(
            [sys.executable, "dispatcher.py", "lane-decide", "--type", "research", "--id", "cli-1"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        body = json.loads(proc.stdout)
        self.assertEqual(body["landing"], "take")
        self.assertEqual(body["worker"], "agy-gemini")
        self.assertNotIn("text", body)
        refused = subprocess.run(
            [sys.executable, "dispatcher.py", "lane-decide", "--type", "Bad Type", "--id", "cli-2"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(refused.returncode, 2)
        self.assertEqual(json.loads(refused.stdout)["landing"], "reject")
        gated = subprocess.run(
            [sys.executable, "dispatcher.py", "lane-decide", "--type", "code_edit", "--external", "send", "--id", "cli-3"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(gated.returncode, 0, gated.stderr)
        self.assertEqual(json.loads(gated.stdout)["gate"], "G1")
        httpd = ThreadingHTTPServer((panel.HOST, 0), panel.Handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            code, raw = _request(port, "GET", "/api/lanes")
            self.assertEqual(code, 200)
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(payload["credit"], "Federalist Patriot")
            self.assertEqual(payload["status"]["canary"], "HEALTHY")
            page_code, page = _request(port, "GET", "/lanes")
            self.assertEqual(page_code, 200)
            text = page.decode("utf-8")
            for token in ("Control Map", "Route Simulator", "Escalation and Stop-Review", "Health and Audit", "Federalist Patriot"):
                self.assertIn(token, text)
            home_code, home = _request(port, "GET", "/")
            self.assertEqual(home_code, 200)
            self.assertIn("Reserve floor", home.decode("utf-8"))
            preview_code, preview = _request(port, "POST", "/api/lanes/preview", {"id": "panel-1", "type": "research"})
            self.assertEqual(preview_code, 200)
            self.assertEqual(json.loads(preview.decode("utf-8"))["worker"], "agy-gemini")
            again_code, again = _request(port, "GET", "/api/lanes")
            self.assertEqual(again_code, 200)
            self.assertEqual(json.loads(again.decode("utf-8"))["queue"], [])
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5)


def _request(port, method, path, obj=None):
    url = "http://%s:%s%s" % (panel.HOST, port, path)
    data = None if obj is None else json.dumps(obj).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read()
        finally:
            exc.close()


if __name__ == "__main__":
    unittest.main()
