"""P2 reserve floor. Injected tests pass F. The density profile floor is 0.10 with compare le.
Run: python3 tests/test_reserve_floor.py
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import dispatcher as D
import harness_call as HC

CAPS_SHA_PREFIX = "0ea30f5ac048"
TEXT = "fix the code"
POOLS = ("grok-build", "cursor", "agy-gemini")
F = 0.25  # injected. Not the product default, and not 0.4 or 0.1.
ABSENT = object()


def _sha_caps():
    h = hashlib.sha256()
    with open(os.path.join(ROOT, "caps.json"), "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class ReserveFloorTests(unittest.TestCase):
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

    def _snaps(self, pcts, burn=None, reset_hours=100):
        udir = os.path.join(self.tmp, "usage")
        os.makedirs(udir, exist_ok=True)
        for h, pct in pcts.items():
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": (self.now + timedelta(hours=reset_hours)).isoformat(),
                "read_at": self.now.isoformat(),
            }
            if burn is not None:
                snap["burn_pct_per_h"] = burn
            with open(os.path.join(udir, h + ".json"), "w") as f:
                json.dump(snap, f)
        return udir

    def _ledger(self, harness, pools):
        import usage_layer as UL
        reading = {"pools": pools}
        UL.append_row({"harness": harness, "pool": harness, "post": reading, "pre": reading})

    def _route(self, udir, floor=F, caps=None):
        kw = {} if floor is ABSENT else {"reserve_floor": floor}
        return D.route(TEXT, self.cap, caps or self.caps, udir=udir, now=self.now_ts, **kw)

    def _ranked(self, result):
        return [row["harness"] for row in result["ranked"]]

    def _why(self, result, harness):
        hits = [why for h, why in result["skipped"] if h == harness]
        self.assertEqual(len(hits), 1, result["skipped"])
        return hits[0]

    def test_above_floor_stays_ranked(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._route(udir)
        self.assertEqual(sorted(self._ranked(result)), sorted(h for h in D.FALLBACK if h != "grokbot"))
        self.assertEqual(result["skipped"], [("grokbot", "relay seat is not a builder")])
        for row in result["ranked"]:
            U, _state = D.usage_for(row["harness"], udir, self.now_ts)
            self.assertEqual(row["U"], round(U, 3))
            if D.C.harness(row["harness"]).get("score") == "ability":
                expect = round((row["A"] ** 0.6) * row["H"], 4)
            else:
                expect = round((row["A"] ** 0.6) * (U ** 0.4) * row["H"], 4)
            self.assertEqual(row["score"], expect)

    def test_past_floor_skips_only_that_pool(self):
        udir = self._snaps({"grok-build": 80, "cursor": 10, "agy-gemini": 80})
        result = self._route(udir)
        self.assertNotIn("cursor", self._ranked(result))
        why = self._why(result, "cursor")
        self.assertIn("reserve", why)
        self.assertIn("cursor", why)
        for h in ("grok-build", "agy-gemini"):
            self.assertIn(h, self._ranked(result))
            row = next(r for r in result["ranked"] if r["harness"] == h)
            U, _state = D.usage_for(h, udir, self.now_ts)
            self.assertEqual(row["U"], round(U, 3))

    def test_floor_beats_a_winning_score(self):
        udir = self._snaps({"grok-build": 40, "cursor": 90, "agy-gemini": 40})
        # 22% is under F and still orange, so the floor is what removes the winner. Red is a later gate.
        self._ledger("cursor", {"included": {"remaining_pct": 22}, "auto": {"remaining_pct": 90}, "api": {"remaining_pct": 90}})
        bare = self._route(udir, floor=ABSENT)
        cursor = next(r for r in bare["ranked"] if r["harness"] == "cursor")
        metered = [r["harness"] for r in bare["ranked"] if r["harness"] in ("grok-build", "cursor", "agy-gemini")]
        self.assertEqual(metered[0], "cursor")
        held = self._route(udir)
        self.assertNotIn("cursor", self._ranked(held))
        self.assertIn("reserve", self._why(held, "cursor"))
        grok = next(r for r in bare["ranked"] if r["harness"] == "grok-build")
        self.assertGreater(cursor["score"], grok["score"])

    def test_tightest_window_agy(self):
        udir = self._snaps({h: 80 for h in POOLS})
        self._ledger("agy-gemini", {
            "gemini_4_argon.weekly": {"remaining_pct": 80},
            "gemini_4_argon.five_hour": {"remaining_pct": 10},
        })
        result = self._route(udir)
        self.assertNotIn("agy-gemini", self._ranked(result))
        self.assertIn("agy-gemini", self._why(result, "agy-gemini"))
        self.assertEqual(sorted(self._ranked(result)), ["claude-code", "cursor", "grok-build"])
        self.assertAlmostEqual(D.pool_remaining_fraction("agy-gemini", udir), 0.10)

    def test_grok_weekly_is_its_only_meter(self):
        udir = self._snaps({"grok-build": 1, "cursor": 80, "agy-gemini": 80})
        self._ledger("grok-build", {"weekly": {"remaining_pct": 80}, "other": {"remaining_pct": 1}})
        result = self._route(udir)
        self.assertIn("grok-build", self._ranked(result))
        self.assertFalse(any(h == "grok-build" for h, _w in result["skipped"]))
        self.assertAlmostEqual(D.pool_remaining_fraction("grok-build", udir), 0.80)

    def test_cursor_on_demand_is_not_the_floor(self):
        udir = self._snaps({h: 80 for h in POOLS})
        self._ledger("cursor", {
            "on_demand": {"spent_usd": 99.0, "limit_usd": 100.0, "remaining_pct": 1.0},
        })
        first = self._route(udir)
        self.assertIn("cursor", self._ranked(first))
        self.assertAlmostEqual(D.pool_remaining_fraction("cursor", udir), 0.80)
        self._ledger("cursor", {
            "included": {"remaining_pct": 80},
            "on_demand": {"spent_usd": 99.0, "limit_usd": 100.0, "remaining_pct": 1.0},
        })
        second = self._route(udir)
        self.assertIn("cursor", self._ranked(second))
        self.assertAlmostEqual(D.pool_remaining_fraction("cursor", udir), 0.80)

    def test_unknown_is_not_full_or_empty(self):
        result = self._route(None)
        self.assertEqual(sorted(self._ranked(result)), sorted(h for h in D.FALLBACK if h != "grokbot"))
        self.assertFalse(any("reserve" in why for _h, why in result["skipped"]))
        for row in result["ranked"]:
            self.assertTrue(row["usage"].startswith("unknown"))
            self.assertEqual(row["U"], D.U_DEFAULT)
        for h in POOLS:
            rem = D.pool_remaining_fraction(h, None)
            self.assertIsNone(rem)
            self.assertNotEqual(rem, 0)
            self.assertNotEqual(rem, 1)
            self.assertNotEqual(rem, 100)

    def test_config_gap_is_not_a_fabricated_zero_remaining(self):
        udir = os.path.join(self.tmp, "gap")
        os.makedirs(udir)
        result = self._route(udir)
        self.assertEqual(sorted(self._ranked(result)), sorted(h for h in D.FALLBACK if h != "grokbot"))
        self.assertFalse(any(why.startswith("reserve") for _h, why in result["skipped"]))
        for row in result["ranked"]:
            self.assertEqual(row["usage"], "config-gap")
            self.assertEqual(row["U"], 0)
        self.assertIsNone(D.pool_remaining_fraction("cursor", udir))

    def test_density_floor_skips_at_equality(self):
        pol = D.C.policy()
        self.assertEqual(pol["reserve_floor"], 0.10)
        self.assertEqual(pol["reserve_compare"], "le")
        above = self._snaps({"grok-build": 80, "cursor": 25, "agy-gemini": 80})
        result = self._route(above, floor=ABSENT)
        self.assertIn("cursor", self._ranked(result))
        self.assertFalse(any("reserve" in why for _h, why in result["skipped"]))
        exact = self._snaps({"grok-build": 80, "cursor": 10, "agy-gemini": 80})
        held = self._route(exact, floor=ABSENT)
        self.assertIn("reserve", self._why(held, "cursor"))
        # An explicit empty floor is the only way a caller turns the check off.
        low = self._snaps({"grok-build": 80, "cursor": 1, "agy-gemini": 80})
        bare = self._route(low, floor=None)
        self.assertNotIn("cursor", self._ranked(bare))
        self.assertIn("zone red", self._why(bare, "cursor"))
        self.assertNotIn("reserve", self._why(bare, "cursor"))

    def test_waste_does_not_keep_a_pool_under_the_floor(self):
        udir = self._snaps({"grok-build": 80, "cursor": 10, "agy-gemini": 80}, burn=0, reset_hours=1)
        U, state = D.usage_for("cursor", udir, self.now_ts)
        self.assertEqual(state, "fresh")
        self.assertGreater(U, 0.10)
        result = self._route(udir)
        self.assertNotIn("cursor", self._ranked(result))
        self.assertIn("reserve", self._why(result, "cursor"))

    def test_enabled_false_does_not_skip_above_floor(self):
        dest = os.path.join(self.tmp, "caps.json")
        with open(dest, "wb") as f:
            f.write(self._caps_raw)
        caps = D.load(dest)
        self.assertIs(caps["cursor"]["enabled"], True)
        caps["cursor"]["enabled"] = False
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._route(udir, caps=caps)
        self.assertIn("cursor", self._ranked(result))
        self.assertFalse(any(h == "cursor" for h, _w in result["skipped"]))

    def test_caps_json_unchanged_p2(self):
        self.assertTrue(_sha_caps().startswith(CAPS_SHA_PREFIX))
        self.assertEqual(D.C.policy()["reserve_floor"], 0.10)
        self.assertNotIn("reserve_floor", self.caps["cursor"])
        self.assertNotIn("grok-bot", D.FALLBACK)
        self.assertNotIn("local", D.FALLBACK)
        self.assertIsNone(D.HEALTH_COOLDOWN_S)


if __name__ == "__main__":
    unittest.main(verbosity=2)
