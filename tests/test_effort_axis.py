"""P4 effort is stored beside the harness and is not sent.
Run: python3 tests/test_effort_axis.py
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
STORED = {"grok-build": "high", "cursor": "max", "agy-gemini": "low"}


def _sha_caps():
    h = hashlib.sha256()
    with open(os.path.join(ROOT, "caps.json"), "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class EffortAxisTests(unittest.TestCase):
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
        self.caps = D.load(os.path.join(ROOT, "caps.json"))
        self.now = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
        self.now_ts = self.now.timestamp()
        self.templates = {h: HC.build_argv(h, TEXT) for h in D.FALLBACK}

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

    def _snaps(self, pcts):
        udir = os.path.join(self.tmp, "usage")
        os.makedirs(udir, exist_ok=True)
        for h, pct in pcts.items():
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": (self.now + timedelta(hours=100)).isoformat(),
                "read_at": self.now.isoformat(),
            }
            with open(os.path.join(udir, h + ".json"), "w") as f:
                json.dump(snap, f)
        return udir

    def _route(self, udir, effort=None):
        kw = {} if effort is None else {"effort": effort}
        return D.route(TEXT, self.cap, self.caps, udir=udir, now=self.now_ts, **kw)

    def _row(self, result, harness):
        return next(r for r in result["ranked"] if r["harness"] == harness)

    def _argv_unchanged(self):
        for h, argv in self.templates.items():
            again = HC.build_argv(h, TEXT)
            self.assertEqual(again, argv)
            self.assertIsInstance(again, list)
            self.assertIn(TEXT, again)
            self.assertNotIn("--effort", again)
            for word in ("high", "max", "low", "xhigh", "yellow", "orange"):
                self.assertNotIn(word, again)

    def test_effort_does_not_change_the_winner(self):
        udir = self._snaps({h: 80 for h in POOLS})
        empty = self._route(udir)
        high = self._route(udir, {"grok-build": "high"})
        other = self._route(udir, {"grok-build": "max"})
        self.assertEqual(empty["ranked"][0]["harness"], high["ranked"][0]["harness"])
        self.assertEqual(empty["ranked"][0]["score"], high["ranked"][0]["score"])
        self.assertEqual(high["ranked"][0]["score"], other["ranked"][0]["score"])
        self.assertNotIn("effort", self._row(empty, "grok-build"))
        self.assertEqual(self._row(high, "grok-build")["effort"], "high")
        self.assertEqual(self._row(other, "grok-build")["effort"], "max")
        for left, right in zip(empty["ranked"], high["ranked"]):
            self.assertEqual(left["harness"], right["harness"])
            self.assertEqual(left["score"], right["score"])

    def test_effort_is_not_a_harness_name(self):
        self.assertEqual(list(D.FALLBACK), ["grok-build", "cursor", "agy-gemini", "claude-code", "grokbot"])
        for h in D.FALLBACK:
            self.assertNotIn("@", h)
        self.assertNotIn("model@effort", "".join(D.FALLBACK))

    def test_invoke_unchanged_for_all_three(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 80})
        self._route(udir)
        self._argv_unchanged()
        result = self._route(udir, STORED)
        self._argv_unchanged()
        self.assertEqual(self._row(result, "cursor")["zone"], "yellow")
        cursor = self._row(result, "cursor")
        self.assertNotIn("effort", cursor)
        self.assertEqual(cursor["effort_why"], "clipped-yellow")
        self.assertEqual(cursor["effort_requested"], "max")
        self.assertEqual(cursor["effort_from"], "stored")
        self.assertEqual(self._row(result, "grok-build")["effort"], "high")
        self.assertEqual(self._row(result, "agy-gemini")["effort"], "low")

    def test_missing_contract_does_not_return_not_dispatched(self):
        for h in D.FALLBACK:
            argv = HC.build_argv(h, TEXT)
            self.assertIsInstance(argv, list)
            self.assertNotEqual(argv, HC.NOT_DISPATCHED)
            self.assertTrue(argv)

    def test_zone_ceiling_is_recorded_not_sent(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 30})
        result = self._route(udir, STORED)
        self.assertNotIn("ceiling", self._row(result, "grok-build"))
        self.assertEqual(self._row(result, "cursor")["ceiling"], "yellow")
        self.assertEqual(self._row(result, "agy-gemini")["ceiling"], "orange")
        self._argv_unchanged()

    def test_red_skip_ignores_stored_effort(self):
        udir = self._snaps({"grok-build": 80, "cursor": 15, "agy-gemini": 80})
        result = self._route(udir, STORED)
        ranked = [row["harness"] for row in result["ranked"]]
        self.assertNotIn("cursor", ranked)
        why = [w for h, w in result["skipped"] if h == "cursor"]
        self.assertEqual(len(why), 1)
        self.assertIn("zone red", why[0])
        self._argv_unchanged()

    def test_gas_is_absent(self):
        udir = self._snaps({h: 50 for h in POOLS})
        result = self._route(udir, STORED)
        blob = json.dumps(result)
        for word in ("gas", "token_multiplier", "prompt_strategy", "GasStellung", "costWeight"):
            self.assertNotIn(word, blob)

    def test_caps_json_unchanged_p4(self):
        self.assertTrue(_sha_caps().startswith(CAPS_SHA_PREFIX))
        self.assertEqual(D.C.policy()["reserve_floor"], 0.10)
        self.assertIs(D.C.policy()["effort_sent"], True)
        self.assertNotIn("grok-bot", D.FALLBACK)
        self.assertNotIn("local", D.FALLBACK)
        for h in D.FALLBACK:
            self.assertIsInstance(HC.build_argv(h, TEXT), list)


if __name__ == "__main__":
    unittest.main(verbosity=2)
