"""P5 per-candidate explanation. No Jev score, posterior, or cost weight.
Run: python3 tests/test_route_explanation.py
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
POOLS = ("grok-build", "cursor", "agy-gemini", "claude-code", "grokbot")
SCORE_KEYS = ("A", "U", "usage", "H", "score")


def _sha_caps():
    h = hashlib.sha256()
    with open(os.path.join(ROOT, "caps.json"), "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class RouteExplanationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("DISPATCH_STATE", "DISPATCH_KILL", "USAGE_LEDGER")}
        os.environ["DISPATCH_STATE"] = self.tmp
        os.environ.pop("USAGE_LEDGER", None)
        self._kill = D.KILL
        D.KILL = os.path.join(self.tmp, "KILL")
        os.environ["DISPATCH_KILL"] = D.KILL
        self.cap = D.load(os.path.join(ROOT, "capability-map.json"))
        self.caps = D.load(os.path.join(ROOT, "caps.json"))
        self.now = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
        self.now_ts = self.now.timestamp()

    def tearDown(self):
        D.KILL = self._kill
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
                "harness": h, "remaining_pct": pct, "window_len_h": 168,
                "reset_at": (self.now + timedelta(hours=100)).isoformat(),
                "read_at": self.now.isoformat(),
            }
            with open(os.path.join(udir, h + ".json"), "w") as f:
                json.dump(snap, f)
        return udir

    def _route(self, udir, floor=None, effort=None, text=None, job=None):
        kw = {}
        if floor is not None:
            kw["reserve_floor"] = floor
        if effort is not None:
            kw["effort"] = effort
        if job is not None:
            kw["job"] = job
        return D.route(text or TEXT, self.cap, self.caps, udir=udir, now=self.now_ts, **kw)

    def _by(self, result):
        self.assertEqual(len(result["explanations"]), len(D.FALLBACK))
        return {item["harness"]: item for item in result["explanations"]}

    def test_each_harness_is_present(self):
        udir = self._snaps({h: 80 for h in POOLS})
        found = self._by(self._route(udir))
        self.assertEqual(set(found), set(POOLS))

    def test_pool_is_named_on_each(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 30})
        found = self._by(self._route(udir))
        known = {"grok-build": 80, "cursor": 50, "agy-gemini": 30}
        for h, pct in known.items():
            item = found[h]
            self.assertEqual(item["pool"], C_pool(h))
            self.assertEqual(item["remaining_pct"], pct)
        for h in ("claude-code", "grokbot"):
            self.assertIn(h, found)
        self.assertNotEqual(found["grok-build"]["remaining_pct"], found["cursor"]["remaining_pct"])
        self.assertNotIn("cursor", json.dumps({k: v for k, v in found["grok-build"].items() if k != "harness"}))

    def test_skip_codes_are_distinct(self):
        udir = self._snaps({"grok-build": 22, "cursor": 80, "agy-gemini": 80})
        t_agy = 1_000.0
        for i in range(3):
            HC.record_health("agy-gemini", "failed_retryable", t_agy + i)
        agy_until = HC.read_health()["agy-gemini"]["until"]
        t_cursor = 10_000.0
        for i in range(3):
            HC.record_health("cursor", "failed_retryable", t_cursor + i)
        self.assertTrue(D.acquire_probe("agy-gemini"))
        mixed = D.route(TEXT, self.cap, self.caps, udir=udir, now=agy_until, reserve_floor=0.25)
        codes = {item["harness"]: item["codes"] for item in mixed["explanations"]}
        self.assertEqual(codes["cursor"], ["breaker open"])
        self.assertEqual(codes["agy-gemini"], ["half-open busy"])
        self.assertEqual(codes["grok-build"], ["reserve"])
        for item in mixed["explanations"]:
            if not item["ranked"]:
                self.assertFalse(any(k in item for k in SCORE_KEYS))
        os.remove(os.path.join(self.tmp, "health.json"))
        D.release_probe("agy-gemini")
        red = self._by(self._route(self._snaps({"grok-build": 80, "cursor": 15, "agy-gemini": 80})))
        self.assertEqual(red["cursor"]["codes"], ["zone red"])
        four = ["breaker open", "half-open busy", "reserve", "zone red"]
        self.assertEqual(len(set(four)), 4)
        lan = self._route(udir, text="Placement: on the LAN\nObjective: fix the code\n")
        lan_by = self._by(lan)
        for h in ("cursor", "agy-gemini"):
            self.assertFalse(lan_by[h]["ranked"])
            self.assertEqual(lan_by[h]["codes"], [lan["skipped"][[s[0] for s in lan["skipped"]].index(h)][1]])
            self.assertIn("hard: LAN", lan_by[h]["codes"][0])
        self.assertTrue(lan_by["grok-build"]["ranked"])

    def test_ranked_row_keeps_score_terms(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._route(udir)
        item = self._by(result)["grok-build"]
        row = next(r for r in result["ranked"] if r["harness"] == "grok-build")
        for key in SCORE_KEYS:
            self.assertEqual(item[key], row[key])
        U, state = D.usage_for("grok-build", udir, self.now_ts)
        self.assertEqual(item["usage"], state)
        self.assertEqual(item["U"], round(U, 3))
        self.assertEqual(item["score"], round((item["A"] ** 0.6) * (U ** 0.4) * item["H"], 4))
        self.assertTrue(result["decided_by"].startswith("score"))

    def test_skipped_row_has_no_borrowed_score(self):
        udir = self._snaps({"grok-build": 80, "cursor": 15, "agy-gemini": 80})
        result = self._route(udir)
        found = self._by(result)
        winner = found["grok-build"]["score"]
        skipped = found["cursor"]
        self.assertEqual(skipped["codes"], ["zone red"])
        for key in SCORE_KEYS:
            self.assertNotIn(key, skipped)
        self.assertNotEqual(skipped.get("score"), winner)

    def test_zone_yellow_is_visible_and_ranked(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 80})
        item = self._by(self._route(udir))["cursor"]
        self.assertTrue(item["ranked"])
        self.assertEqual(item["zone"], "yellow")
        self.assertEqual(item["ceiling"], "yellow")
        self.assertNotIn("zone red", item["codes"])
        self.assertEqual(item["codes"], [])

    def test_effort_shown_when_stored(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 30})
        found = self._by(self._route(udir, effort={"cursor": "max"}))
        self.assertNotIn("effort", found["cursor"])
        self.assertEqual(found["cursor"]["effort_why"], "clipped-yellow")
        self.assertEqual(found["cursor"]["effort_requested"], "max")
        self.assertEqual(found["cursor"]["effort_from"], "stored")
        self.assertEqual(found["cursor"]["ceiling"], "yellow")
        self.assertNotIn("effort", found["grok-build"])
        self.assertNotIn("effort_why", found["grok-build"])
        self.assertNotIn("effort", found["agy-gemini"])
        self.assertNotIn("effort_why", found["agy-gemini"])
        self.assertEqual(found["agy-gemini"]["ceiling"], "orange")
        self.assertNotIn("ceiling", found["grok-build"])

    def test_route_choose_prints_the_same_fields(self):
        when = datetime.now(timezone.utc)
        udir = os.path.join(self.tmp, "cli-usage")
        os.makedirs(udir)
        for h in POOLS:
            snap = {"harness": h, "remaining_pct": 80, "window_len_h": 168,
                    "reset_at": (when + timedelta(hours=100)).isoformat(), "read_at": when.isoformat()}
            with open(os.path.join(udir, h + ".json"), "w") as f:
                json.dump(snap, f)
        packet = os.path.join(self.tmp, "packet.md")
        with open(packet, "w") as f:
            f.write(TEXT)
        env = os.environ.copy()
        env["DENSITYROUTER_CONFIG"] = os.path.join(ROOT, "tests", "fixtures", "test.config")
        env["DISPATCH_STATE"] = self.tmp
        env["DISPATCH_KILL"] = D.KILL
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "dispatcher.py"), "route-choose", packet, "--usage-dir", udir],
            cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        printed = json.loads(proc.stdout[proc.stdout.index("{"):])
        direct = D.route(TEXT, self.cap, self.caps, udir=udir, now=when.timestamp())
        self.assertEqual(printed["explanations"], direct["explanations"])
        self.assertEqual(printed["decided_by"], direct["decided_by"])
        self.assertEqual(printed["ranked"][0]["harness"], direct["ranked"][0]["harness"])
        self.assertNotIn(TEXT, json.dumps(printed["explanations"]))

    def test_no_judge_cost_or_posterior(self):
        udir = self._snaps({h: 80 for h in POOLS})
        blob = json.dumps(self._route(udir))
        for word in ("jev", "posterior", "costWeight", "outcomeWeight"):
            self.assertNotIn(word, blob)

    def test_lease_held_explains_itself(self):
        udir = self._snaps({h: 80 for h in POOLS})
        self.assertTrue(D.lease_acquire("job-explain", "grok-build", now=self.now_ts)[0])
        result = self._route(udir, job="job-explain")
        self.assertEqual(result["ranked"], [])
        self.assertEqual(result["decided_by"], "hard: lease held -> no reroute")
        for item in result["explanations"]:
            self.assertFalse(item["ranked"])
            self.assertEqual(item["codes"], ["hard: lease held -> no reroute"])
            for key in SCORE_KEYS:
                self.assertNotIn(key, item)

    def test_caps_json_unchanged_p5(self):
        self.assertTrue(_sha_caps().startswith(CAPS_SHA_PREFIX))
        self.assertNotIn("grok-bot", D.FALLBACK)
        self.assertNotIn("local", D.FALLBACK)


def C_pool(h):
    import drconfig as C
    return C.harness(h).get("pool")


if __name__ == "__main__":
    unittest.main(verbosity=2)
