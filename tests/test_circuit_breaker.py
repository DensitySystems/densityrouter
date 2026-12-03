"""P1 circuit breaker. stdlib unittest, temp DISPATCH_STATE, no real CLI.
Run: python3 tests/test_circuit_breaker.py
"""
import hashlib, os, shutil, subprocess, sys, tempfile, unittest
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import dispatcher as D
import harness_call as HC
import live as LV

CAPS_SHA_PREFIX = "02a81b2eb0a8"
TEXT = "fix the code"
POOLS = ("grok-build", "cursor", "agy-gemini")


def _sha_caps():
    h = hashlib.sha256()
    with open(os.path.join(ROOT, "caps.json"), "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class CircuitBreakerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("DISPATCH_STATE", "DISPATCH_KILL")}
        os.environ["DISPATCH_STATE"] = self.tmp
        self._kill = D.KILL
        D.KILL = os.path.join(self.tmp, "KILL")
        os.environ["DISPATCH_KILL"] = D.KILL
        self._run = HC.subprocess.run
        self._subprocess_run = subprocess.run

        def boom(*a, **k):
            raise AssertionError("subprocess.run")

        subprocess.run = boom
        HC.subprocess.run = boom
        self.cap = D.load(os.path.join(ROOT, "capability-map.json"))
        self.caps = D.load(os.path.join(ROOT, "caps.json"))

    def tearDown(self):
        subprocess.run = self._subprocess_run
        HC.subprocess.run = self._run
        D.KILL = self._kill
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _route(self, now):
        return D.route(TEXT, self.cap, self.caps, now=now)

    def _ranked(self, result):
        return [row["harness"] for row in result["ranked"]]

    def _why(self, result, harness):
        hits = [why for h, why in result["skipped"] if h == harness]
        self.assertEqual(len(hits), 1, result["skipped"])
        return hits[0]

    def _fail(self, harness, status, now):
        return HC.record_health(harness, status, now=now)

    def test_one_failure_stays_closed(self):
        self.assertIsNone(D.HEALTH_COOLDOWN_S)
        rec = self._fail("cursor", "failed_retryable", 1_000.0)
        self.assertEqual(rec["state"], "closed")
        self.assertEqual(rec["failure_count"], 1)
        result = self._route(1_001.0)
        self.assertIn("cursor", self._ranked(result))
        row = next(r for r in result["ranked"] if r["harness"] == "cursor")
        self.assertEqual(row["H"], 1.0)
        self.assertIsNotNone(row["score"])
        self.assertIsNone(result["health_gap"])
        self.assertNotIn("cursor", [h for h, _w in result["skipped"]])

    def test_three_consecutive_opens_only_that_pool(self):
        t = 2_000.0
        for i in range(3):
            rec = self._fail("cursor", "failed_retryable", t + i)
        self.assertEqual(rec["state"], "open")
        self.assertEqual(rec["until"], t + 2 + 300)
        result = self._route(t + 3)
        self.assertNotIn("cursor", self._ranked(result))
        self.assertIn("breaker open", self._why(result, "cursor"))
        for h in ("grok-build", "agy-gemini"):
            self.assertIn(h, self._ranked(result))
            row = HC.read_health().get(h)
            self.assertTrue(row is None or row.get("state") == "closed")

    def test_five_in_an_hour_opens(self):
        base = 1_700_000_000.0
        # A done between failures zeroes the consecutive count and keeps the hourly stamps.
        steps = (
            ("failed_retryable", 0), ("failed_retryable", 10), ("done", 11),
            ("failed_retryable", 20), ("failed_retryable", 30), ("done", 31),
            ("failed_retryable", 40),
        )
        rec = None
        for status, off in steps:
            rec = self._fail("agy-gemini", status, base + off)
        self.assertEqual(rec["failure_count"], 1)
        self.assertEqual(len(rec["error_timestamps"]), 5)
        self.assertEqual(rec["state"], "open")
        self.assertEqual(rec["until"], base + 40 + 300)
        # A stamp older than an hour does not count. Two later failures stay under both thresholds.
        other = 1_800_000_000.0
        self._fail("cursor", "failed_retryable", other)
        self._fail("cursor", "done", other + 1)
        for i in range(2):
            rec_c = self._fail("cursor", "failed_retryable", other + 4000 + i)
        self.assertEqual(rec_c["state"], "closed")
        self.assertEqual(rec_c["failure_count"], 2)
        self.assertEqual(len(rec_c["error_timestamps"]), 2)
        self.assertNotIn(other, rec_c["error_timestamps"])

    def test_open_does_not_slide(self):
        t = 3_000.0
        for i in range(3):
            rec = self._fail("cursor", "cancelled", t + i)
        opened, until = rec["opened_at"], rec["until"]
        again = self._fail("cursor", "cancelled", t + 50)
        self.assertEqual(again["opened_at"], opened)
        self.assertEqual(again["until"], until)
        self.assertEqual(again["state"], "open")

    def test_usage_class_uses_429_ladder(self):
        t = 5_000.0
        expect = (5, 10, 20, 40, 60)
        now = t
        for dur in expect:
            for _ in range(3):
                rec = self._fail("grok-build", "failed_hold:usage", now)
                now += 0.1
            self.assertEqual(rec["state"], "open")
            self.assertEqual(rec["cooldown_seconds"], dur)
            self.assertEqual(rec["until"], rec["opened_at"] + dur)
            self.assertNotEqual(dur, 900)
            now = rec["until"]  # half-open; the next failure is a new open
        self.assertEqual(HC.read_health()["grok-build"]["usage_opens"], 5)

    def test_timeout_class_is_30s(self):
        t = 6_000.0
        for i in range(3):
            rec = self._fail("cursor", "timed_out", t + i)
        self.assertEqual(rec["cooldown_seconds"], 30)
        self.assertEqual(rec["until"], rec["opened_at"] + 30)

    def test_unmapped_class_is_300s(self):
        t = 7_000.0
        for status in ("cancelled", "STALE", "failed_hold:not_installed"):
            harness = {"cancelled": "cursor", "STALE": "agy-gemini", "failed_hold:not_installed": "grok-build"}[status]
            first = self._fail(harness, status, t)
            if status == "failed_hold:not_installed":
                result = self._route(t + 1)
                self.assertIn(harness, self._ranked(result))
            for i in range(1, 3):
                rec = self._fail(harness, status, t + i)
            self.assertEqual(rec["state"], "open")
            self.assertEqual(rec["cooldown_seconds"], 300)
            self.assertEqual(rec["until"], rec["opened_at"] + 300)
            t += 1000

    def test_half_open_single_flight(self):
        t = 8_000.0
        for i in range(3):
            rec = self._fail("cursor", "failed_retryable", t + i)
        later = rec["until"]
        open_view = self._route(later)
        self.assertIn("cursor", self._ranked(open_view))
        self.assertTrue(D.acquire_probe("cursor"))
        busy = self._route(later)
        self.assertNotIn("cursor", self._ranked(busy))
        self.assertEqual(self._why(busy, "cursor"), "breaker half-open probe busy")
        for h in ("grok-build", "agy-gemini"):
            self.assertIn(h, self._ranked(busy))
        self.assertFalse(D.acquire_probe("cursor"))
        D.release_probe("cursor")

    def test_probe_success_closes(self):
        t = 9_000.0
        for i in range(3):
            rec = self._fail("agy-gemini", "timed_out", t + i)
        done = self._fail("agy-gemini", "done", rec["until"])
        self.assertEqual(done["state"], "closed")
        self.assertEqual(done["failure_count"], 0)
        result = self._route(rec["until"] + 1)
        self.assertIn("agy-gemini", self._ranked(result))
        row = next(r for r in result["ranked"] if r["harness"] == "agy-gemini")
        self.assertEqual(row["H"], 1.0)

    def test_probe_failure_reopens(self):
        t = 10_000.0
        for i in range(3):
            rec = self._fail("cursor", "failed_retryable", t + i)
        nxt = self._fail("cursor", "failed_retryable", rec["until"])
        self.assertEqual(nxt["state"], "open")
        self.assertEqual(nxt["until"], rec["until"] + 300)
        self.assertNotEqual(nxt["opened_at"], rec["opened_at"])

    def test_success_while_open_does_not_close(self):
        t = 11_000.0
        for i in range(3):
            rec = self._fail("cursor", "cancelled", t + i)
        done = self._fail("cursor", "done", rec["opened_at"] + 1)
        self.assertEqual(done["state"], "open")
        self.assertEqual(done["until"], rec["until"])
        self.assertEqual(done["opened_at"], rec["opened_at"])

    def test_reload_sees_open(self):
        t = 12_000.0
        for i in range(3):
            rec = self._fail("grok-build", "timed_out", t + i)
        fresh = D.read_health()["grok-build"]
        self.assertEqual(fresh["state"], "open")
        self.assertEqual(fresh["until"], rec["until"])

    def test_pending_writes_nothing(self):
        self._fail("cursor", "failed_retryable", 13_000.0)
        with open(D.health_path(), "rb") as f:
            before = f.read()
        self.assertIsNone(HC.record_health("cursor", "PENDING", now=13_001.0))
        with open(D.health_path(), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_pin_open_is_refused(self):
        t = 14_000.0
        for i in range(3):
            self._fail("cursor", "failed_retryable", t + i)
        route = self._route(t + 5)
        ok, why = LV.check_pin({"route": route}, "cursor")
        self.assertFalse(ok)
        self.assertIn("breaker open", why)

    def test_injected_health_still_bypasses_file(self):
        t = 15_000.0
        for i in range(3):
            self._fail("agy-gemini", "timed_out", t + i)
        def boom(*a, **k):
            raise AssertionError("health file read")
        saved = D.read_health
        D.read_health = boom
        try:
            result = D.route(TEXT, self.cap, self.caps, now=t + 5, health={"agy-gemini": 0.5})
        finally:
            D.read_health = saved
        self.assertNotIn("health_gap", result)
        self.assertIn("agy-gemini", self._ranked(result))
        row = next(r for r in result["ranked"] if r["harness"] == "agy-gemini")
        self.assertEqual(row["H"], 0.5)

    def test_caps_json_unchanged_p1(self):
        before = _sha_caps()
        self._fail("cursor", "timed_out", 16_000.0)
        self._route(16_001.0)
        self.assertEqual(_sha_caps(), before)
        self.assertTrue(before.startswith(CAPS_SHA_PREFIX))
        self.assertIsNone(D.HEALTH_COOLDOWN_S)

    def test_pools_do_not_share_counts(self):
        t = 17_000.0
        for i in range(3):
            self._fail("grok-build", "failed_retryable", t + i)
        data = HC.read_health()
        self.assertEqual(data["grok-build"]["failure_count"], 3)
        for h in ("cursor", "agy-gemini"):
            self.assertNotIn(h, data)

    def test_no_grok_bot_or_local_key(self):
        self.assertNotIn("grok-bot", D.FALLBACK)
        self.assertNotIn("local", D.FALLBACK)


if __name__ == "__main__":
    unittest.main(verbosity=2)
