"""P3 budget zones from remaining percent. THROTTLE_PCT stays None.
Run: python3 tests/test_budget_zones.py
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time, unittest
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import dispatcher as D
import harness_call as HC
import usage_layer as UL

CAPS_SHA_PREFIX = "0ea30f5ac048"
TEXT = "fix the code"
POOLS = ("grok-build", "cursor", "agy-gemini", "claude-code", "grokbot")


def _sha_caps():
    h = hashlib.sha256()
    with open(os.path.join(ROOT, "caps.json"), "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class BudgetZoneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("DISPATCH_STATE", "DISPATCH_KILL", "USAGE_LEDGER")}
        os.environ["DISPATCH_STATE"] = self.tmp
        os.environ.pop("USAGE_LEDGER", None)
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
        with open(os.path.join(ROOT, "caps.json"), "rb") as f:
            self._caps_raw = f.read()
        self.caps = D.load(os.path.join(ROOT, "caps.json"))
        self.now = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
        self.now_ts = self.now.timestamp()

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
        with open(os.path.join(ROOT, "caps.json"), "rb") as f:
            self.assertEqual(f.read(), self._caps_raw)

    def _snaps(self, pcts, burn=None, reset_hours=100, age_hours=0):
        udir = os.path.join(self.tmp, "usage")
        os.makedirs(udir, exist_ok=True)
        read_at = self.now - timedelta(hours=age_hours)
        for h, pct in pcts.items():
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": (self.now + timedelta(hours=reset_hours)).isoformat(),
                "read_at": read_at.isoformat(),
            }
            if burn is not None:
                snap["burn_pct_per_h"] = burn
            with open(os.path.join(udir, h + ".json"), "w") as f:
                json.dump(snap, f)
        return udir

    def _route(self, udir, floor=None, caps=None):
        kw = {} if floor is None else {"reserve_floor": floor}
        return D.route(TEXT, self.cap, caps or self.caps, udir=udir, now=self.now_ts, **kw)

    def _ranked(self, result):
        return [row["harness"] for row in result["ranked"]]

    def _why(self, result, harness):
        hits = [why for h, why in result["skipped"] if h == harness]
        self.assertEqual(len(hits), 1, result["skipped"])
        return hits[0]

    def _row(self, result, harness):
        return next(r for r in result["ranked"] if r["harness"] == harness)

    def _zone_lines(self):
        path = os.path.join(self.tmp, "usage-alerts.log")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [line for line in f.read().splitlines() if " ZONE " in line]

    def test_bands_from_remaining(self):
        bands = (
            (70, "green"), (69.9, "yellow"), (40, "yellow"),
            (39.9, "orange"), (20, "orange"), (19.9, "red"),
        )
        for pct, zone in bands:
            self.assertEqual(D.budget_zone(pct), zone, pct)

    def test_zone_uses_remaining_not_halved_u(self):
        udir = self._snaps({h: 80 for h in POOLS}, age_hours=7)
        result = self._route(udir)
        row = self._row(result, "cursor")
        U, state = D.usage_for("cursor", udir, self.now_ts)
        self.assertEqual(state, "stale")
        self.assertLess(U, 0.5)
        self.assertEqual(row["zone"], "green")
        self.assertEqual(row["U"], round(U, 3))
        self.assertEqual(self._zone_lines(), [])

    def test_red_skips_when_waste_is_neutral(self):
        udir = self._snaps({"grok-build": 80, "cursor": 15, "agy-gemini": 80})
        self.assertFalse(D.waste_active("cursor", udir, self.now_ts))
        result = self._route(udir)
        self.assertNotIn("cursor", self._ranked(result))
        why = self._why(result, "cursor")
        self.assertIn("zone red", why)
        self.assertIn("cursor", why)
        for h in ("grok-build", "agy-gemini"):
            self.assertEqual(self._row(result, h)["zone"], "green")

    def test_red_stays_when_waste_term_is_active(self):
        udir = self._snaps({"grok-build": 80, "cursor": 19, "agy-gemini": 80}, burn=0, reset_hours=1)
        self.assertTrue(D.waste_active("cursor", udir, self.now_ts))
        result = self._route(udir)
        row = self._row(result, "cursor")
        self.assertEqual(row["zone"], "red")
        U, _state = D.usage_for("cursor", udir, self.now_ts)
        self.assertGreater(U, 0.19)
        self.assertEqual(row["U"], round(U, 3))
        self.assertNotIn("cursor", [h for h, _w in result["skipped"]])

    def test_red_skips_when_prox_is_zero(self):
        udir = self._snaps({"grok-build": 80, "cursor": 19, "agy-gemini": 80}, burn=0, reset_hours=200)
        _u, _s, eu, prox = D._usage_math("cursor", udir, self.now_ts)
        self.assertGreater(eu, 0)
        self.assertEqual(prox, 0)
        self.assertFalse(D.waste_active("cursor", udir, self.now_ts))
        result = self._route(udir)
        self.assertIn("zone red", self._why(result, "cursor"))

    def test_yellow_orange_stay_ranked_and_alert(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 30})
        result = self._route(udir)
        self.assertEqual(sorted(self._ranked(result)), sorted(h for h in POOLS if h != "grokbot"))
        self.assertEqual(self._row(result, "cursor")["zone"], "yellow")
        self.assertEqual(self._row(result, "agy-gemini")["zone"], "orange")
        self.assertEqual(self._row(result, "grok-build")["zone"], "green")
        lines = self._zone_lines()
        self.assertEqual(len(lines), 2)
        yellow = next(line for line in lines if "zone=yellow" in line)
        orange = next(line for line in lines if "zone=orange" in line)
        self.assertIn("pool=cursor", yellow)
        self.assertNotIn("grok-build", yellow)
        self.assertNotIn("agy-gemini", yellow)
        self.assertIn("pool=agy-gemini", orange)
        self.assertNotIn("cursor", orange)
        self.assertNotIn("grok-build", orange)

    def test_green_does_not_alert_zone(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._route(udir)
        self.assertTrue(all(row["zone"] == "green" for row in result["ranked"]))
        self.assertEqual(self._zone_lines(), [])

    def test_unknown_has_no_zone(self):
        result = self._route(None)
        self.assertEqual(sorted(self._ranked(result)), sorted(h for h in POOLS if h != "grokbot"))
        self.assertEqual(result["skipped"], [("grokbot", "relay seat is not a builder")])
        for row in result["ranked"]:
            self.assertIsNone(row["zone"])
            self.assertTrue(row["usage"].startswith("unknown"))
            self.assertEqual(row["U"], D.U_DEFAULT)
        self.assertEqual(self._zone_lines(), [])

    def test_pools_are_independent(self):
        udir = self._snaps({"grok-build": 15, "cursor": 80, "agy-gemini": 80})
        result = self._route(udir)
        why = self._why(result, "grok-build")
        self.assertIn("zone red", why)
        self.assertNotIn("cursor", why)
        self.assertNotIn("agy-gemini", why)
        self.assertEqual(self._row(result, "cursor")["zone"], "green")
        self.assertIn("cursor", self._ranked(result))
        self.assertIn("agy-gemini", self._ranked(result))

    def test_throttle_does_not_sleep_or_read_caps(self):
        slept = []
        orig = time.sleep
        time.sleep = lambda *a, **k: slept.append(a)
        try:
            caps = json.loads(self._caps_raw.decode())
            caps["cursor"]["enabled"] = False
            caps["cursor"]["test_call_cap"] = 0
            caps["grok-build"]["enabled"] = False
            udir = self._snaps({"grok-build": 80, "cursor": 15, "agy-gemini": 50})
            result = self._route(udir, caps=caps)
        finally:
            time.sleep = orig
        self.assertEqual(slept, [])
        self.assertIsNone(UL.THROTTLE_PCT)
        self.assertFalse(hasattr(UL, "should_throttle"))
        self.assertEqual(self._row(result, "grok-build")["zone"], "green")
        self.assertEqual(self._row(result, "agy-gemini")["zone"], "yellow")
        self.assertIn("zone red", self._why(result, "cursor"))

    def test_log_only_pool_is_not_routed(self):
        log = os.path.join(self.tmp, "side.log")
        line = UL.zone_alert_line("logged-only", "orange", log=log, now=self.now)
        self.assertIn("pool=logged-only", line)
        self.assertIn("zone=orange", line)
        self.assertNotIn("grok-build", line)
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._route(udir)
        names = self._ranked(result) + [h for h, _w in result["skipped"]]
        self.assertNotIn("logged-only", names)
        self.assertNotIn("logged-only", D.FALLBACK)
        self.assertIsNone(UL.zone_alert_line("logged-only", "green", log=log))

    def test_floor_and_red_overlap(self):
        udir = self._snaps({"grok-build": 80, "cursor": 15, "agy-gemini": 80})
        reserved = self._route(udir, floor=0.25)
        self.assertIn("reserve", self._why(reserved, "cursor"))
        self.assertNotIn("zone red", self._why(reserved, "cursor"))
        red = self._route(udir, floor=0.05)
        self.assertIn("zone red", self._why(red, "cursor"))
        self.assertNotIn("reserve", self._why(red, "cursor"))

    def test_existing_75_and_90_still_log(self):
        self.assertEqual(UL.alert_level(75), 75.0)
        self.assertEqual(UL.alert_level(90), 90.0)
        log = os.path.join(self.tmp, "used.log")
        self.assertIn("level=75%", UL.alert_line("cursor", 75, log=log, now=self.now))
        self.assertIn("level=90%", UL.alert_line("grok-build", 91, log=log, now=self.now))
        with open(log) as f:
            text = f.read()
        self.assertIn("pool=cursor", text)
        self.assertIn("pool=grok-build", text)

    def test_caps_json_unchanged_p3(self):
        self.assertTrue(_sha_caps().startswith(CAPS_SHA_PREFIX))
        self.assertIsNone(UL.THROTTLE_PCT)
        self.assertEqual(D.C.policy()["reserve_floor"], 0.10)
        self.assertIsNone(D.HEALTH_COOLDOWN_S)
        self.assertNotIn("grok-bot", D.FALLBACK)
        self.assertNotIn("local", D.FALLBACK)


if __name__ == "__main__":
    unittest.main(verbosity=2)
