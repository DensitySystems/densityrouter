"""Routing profiles. Numbers live in densityrouter.defaults.json. The machine config names one profile.
Run: python3 tests/test_routing_profiles.py
"""
import json, os, shutil, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import drconfig as C
import dispatcher as D
import harness_call as HC

TEXT = "fix the code"
POOLS = ("grok-build", "cursor", "agy-gemini")


class RoutingProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("DISPATCH_STATE", "DISPATCH_KILL", "DENSITYROUTER_CONFIG")}
        os.environ["DISPATCH_STATE"] = self.tmp
        self._kill = D.KILL
        D.KILL = os.path.join(self.tmp, "KILL")
        os.environ["DISPATCH_KILL"] = D.KILL
        self.cap = D.load(os.path.join(ROOT, "capability-map.json"))
        self.caps = D.load(os.path.join(ROOT, "caps.json"))
        self.now_dt = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
        self.now = self.now_dt.timestamp()

    def tearDown(self):
        D.KILL = self._kill
        C._CACHE["key"] = None
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _snaps(self, pcts):
        udir = os.path.join(self.tmp, "usage")
        os.makedirs(udir, exist_ok=True)
        for h, pct in pcts.items():
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": (self.now_dt + timedelta(hours=100)).isoformat(),
                "read_at": self.now_dt.isoformat(),
            }
            with open(os.path.join(udir, h + ".json"), "w") as f:
                json.dump(snap, f)
        return udir

    def _route(self, udir, profile=None):
        return D.route(TEXT, self.cap, self.caps, udir=udir, now=self.now, health={}, profile=profile)

    def _ranked(self, result):
        return [row["harness"] for row in result["ranked"]]

    def test_density_is_the_shipped_default(self):
        self.assertEqual(C.routing_profile(), "density")
        pol = C.policy()
        self.assertEqual(pol["reserve_floor"], 0.10)
        self.assertEqual(pol["reserve_compare"], "le")
        self.assertEqual(pol["unknown_remaining"], "keep")
        self.assertEqual(pol["breaker"]["usage_ladder_s"], [5, 10, 20, 40, 60])
        self.assertEqual(pol["breaker"]["timed_out_s"], 30)
        self.assertEqual(pol["breaker"]["other_s"], 300)
        self.assertIs(pol["effort_sent"], True)
        self.assertIsNone(D.HEALTH_COOLDOWN_S)

    def test_machine_config_names_a_profile_and_does_not_carry_the_floor(self):
        with open(os.environ["DENSITYROUTER_CONFIG"], encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["routing"] = {"profile": "nidhi-shared", "reserve_floor": 0.99, "breaker": {"flat_s": 1}}
        path = os.path.join(self.tmp, "machine.config")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        os.environ["DENSITYROUTER_CONFIG"] = path
        C._CACHE["key"] = None
        self.assertEqual(C.routing_profile(), "nidhi-shared")
        pol = C.policy()
        self.assertEqual(pol["reserve_floor"], 0.40)
        self.assertNotIn("flat_s", pol["breaker"])
        self.assertEqual(pol["breaker"]["other_s"], 300)

    def test_unknown_profile_raises(self):
        with self.assertRaises(ValueError):
            C.policy("litellm")

    def test_clutch_uses_one_cooldown(self):
        pol = C.policy("clutch")
        self.assertEqual(pol["breaker"]["flat_s"], 300)
        self.assertNotIn("usage_ladder_s", pol["breaker"])
        self.assertEqual(pol["reserve_floor"], 0.10)
        self.assertEqual(pol["zones"], C.policy("density")["zones"])
        for status in ("failed_hold:usage", "timed_out", "failed_retryable"):
            rec = None
            for i in range(3):
                rec = D.apply_health(rec, status, 1_000_000.0 + i, profile="clutch")
            self.assertEqual(rec["state"], "open")
            self.assertEqual(rec["cooldown_seconds"], 300)

    def test_nidhi_shared_floor_and_unknown(self):
        pol = C.policy("nidhi-shared")
        self.assertEqual(pol["reserve_floor"], 0.40)
        self.assertEqual(pol["reserve_compare"], "lt")
        self.assertEqual(pol["unknown_remaining"], "exclude")
        exact = self._snaps({h: 40 for h in POOLS})
        held = self._route(exact, "nidhi-shared")
        self.assertEqual(sorted(self._ranked(held)), sorted(POOLS))
        under = self._snaps({h: 39 for h in POOLS})
        low = self._route(under, "nidhi-shared")
        self.assertFalse(self._ranked(low))
        self.assertTrue(all("reserve" in why for _h, why in low["skipped"]))
        unknown = self._route(None, "nidhi-shared")
        self.assertFalse(self._ranked(unknown))
        self.assertTrue(all("unknown" in why for _h, why in unknown["skipped"]))

    def test_nourhelmi_excludes_unknown_cursor_only(self):
        pol = C.policy("nourhelmi")
        self.assertEqual(pol["reserve_floor"], 0.10)
        self.assertEqual(pol["reserve_compare"], "le")
        self.assertEqual(pol["unknown_by_harness"], {"cursor": "exclude"})
        self.assertEqual(pol["unknown_remaining"], "keep")
        result = self._route(None, "nourhelmi")
        self.assertNotIn("cursor", self._ranked(result))
        self.assertIn("grok-build", self._ranked(result))
        self.assertIn("agy-gemini", self._ranked(result))
        why = [w for h, w in result["skipped"] if h == "cursor"]
        self.assertEqual(len(why), 1)
        self.assertIn("unknown", why[0])
        exact = self._snaps({h: 10 for h in D.FALLBACK})
        held = self._route(exact, "nourhelmi")
        self.assertFalse(self._ranked(held))

    def test_profile_does_not_change_the_score_or_send_effort(self):
        udir = self._snaps({h: 80 for h in POOLS})
        density = self._route(udir, "density")
        clutch = self._route(udir, "clutch")
        self.assertEqual(density["ranked"][0]["harness"], clutch["ranked"][0]["harness"])
        self.assertEqual(density["ranked"][0]["score"], clutch["ranked"][0]["score"])
        self.assertIs(C.policy("density")["effort_sent"], True)
        for name in ("clutch", "nidhi-shared", "nourhelmi"):
            self.assertIs(C.policy(name)["effort_sent"], False)
        for h in D.FALLBACK:
            argv = HC.build_argv(h, TEXT)
            self.assertIsInstance(argv, list)
            self.assertNotIn("--effort", argv)


if __name__ == "__main__":
    unittest.main(verbosity=2)
