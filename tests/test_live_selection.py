"""Live call uses the stored effort word, and a packet Harness or Model line pins the walk.
Run: python3 tests/test_live_selection.py
"""
import json, os, shutil, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import dispatcher as D
import drconfig as C
import harness_call as HC
import live as LV
import usage_layer as UL

CODE = "Objective: fix the code.\n"
TWO = "Objective: fix a.py and b.py.\n"
RESEARCH = "Objective: Research the eval notes.\n"
ON = {"DISPATCH_LIVE": "1"}


class LiveSelection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("DISPATCH_STATE", "DISPATCH_KILL", "DENSITYROUTER_CONFIG", "USAGE_LEDGER")}
        os.environ["DISPATCH_STATE"] = self.tmp
        os.environ["USAGE_LEDGER"] = os.path.join(self.tmp, "usage-ledger.jsonl")
        self._kill = D.KILL
        D.KILL = os.path.join(self.tmp, "KILL")
        os.environ["DISPATCH_KILL"] = D.KILL
        self.capmap = D.load(os.path.join(ROOT, "capability-map.json"))
        self.caps = D.load(os.path.join(ROOT, "caps.json"))
        self.calls = []

    def tearDown(self):
        D.KILL = self._kill
        C._CACHE["key"] = None
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _call(self, h, job=None, packet=None, argv=None, **k):
        self.calls.append({"h": h, "argv": list(argv) if argv else argv})
        return {"harness": h, "status": "done", "stdout": "OK"}

    def _fail(self, h, job=None, packet=None, argv=None, **k):
        self.calls.append({"h": h, "argv": list(argv) if argv else argv})
        return {"harness": h, "status": "failed_retryable", "stdout": ""}

    def _go(self, text, name, pin=None, udir=None, call_fn=None, real=False, **kw):
        self.calls = []
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        sha12 = D.sha256f(path)[:12]
        ledger = os.path.join(self.tmp, name + ".ledger")
        runs = os.path.join(self.tmp, name + ".runs")
        with open(ledger, "w", encoding="utf-8") as f:
            f.write("| 1 | GO | %s %s |\n" % (name, sha12))
        with open(runs, "w", encoding="utf-8") as f:
            f.write("x\t%s\n" % path)
        env = dict(ON)
        env["DISPATCH_STATE"] = self.tmp
        fn = {} if real else {"call_fn": call_fn or self._call}
        rc, out = LV.run(path, ledger, runs, self.capmap, self.caps, udir, env=env,
                         pin=pin, **fn, **kw)
        return rc, out, path

    def _scores(self, route):
        return {row["harness"]: row["score"] for row in route["ranked"]}

    def _boost(self, pcts, burn=0, window=24, hours=1):
        """Known burn 0 near reset. U rises above 1 so a metered row can beat an ability twin."""
        udir = os.path.join(self.tmp, "boost-%d" % len(os.listdir(self.tmp)))
        os.makedirs(udir)
        now = datetime.now(timezone.utc)
        for h, pct in pcts.items():
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": window,
                "reset_at": (now + timedelta(hours=hours)).isoformat(),
                "read_at": now.isoformat(),
            }
            if burn is not None:
                snap["burn_pct_per_h"] = burn
            with open(os.path.join(udir, h + ".json"), "w", encoding="utf-8") as f:
                json.dump(snap, f)
        return udir

    def _ahead(self):
        return self._boost({h: 80 for h in D.FALLBACK})

    def _snaps(self, pcts):
        udir = os.path.join(self.tmp, "usage-%s" % len(pcts))
        os.makedirs(udir, exist_ok=True)
        now = datetime.now(timezone.utc)
        for h, pct in pcts.items():
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": (now + timedelta(hours=100)).isoformat(),
                "read_at": now.isoformat(),
            }
            with open(os.path.join(udir, h + ".json"), "w", encoding="utf-8") as f:
                json.dump(snap, f)
        return udir

    def _profile(self, name):
        with open(os.path.join(ROOT, "tests", "fixtures", "test.config"), encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["routing"] = {"profile": name}
        path = os.path.join(self.tmp, "profile-%s.config" % name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        os.environ["DENSITYROUTER_CONFIG"] = path
        C._CACHE["key"] = None

    def _noread(self, h):
        return {"harness": h, "parse_ok": False, "state": "not_read", "pools": {}, "primary": None}

    def _arm_session(self, prompts, opened):
        """Fake the session and harness_call.call. The real session is not started."""
        class Sess:
            def __init__(self, cwd):
                self.cwd = cwd
                self.restarts = 0
                self.pid = None
                self.last_reading = None
            def alive(self):
                return False
            def fence(self):
                pass

        def session_fn(cwd):
            opened.append(cwd)
            return Sess(cwd)

        def fake_call(sess, prompt, timeout=600):
            prompts.append(prompt)
            return 0, "OK", False

        def refuse(cwd=None):
            raise AssertionError("grok_router_session")

        saved = (
            HC.call, UL.grok_router_session, UL.grok_session_call,
            UL.grok_session_usage, UL.grok_session_reply, UL.read_session_usage,
        )
        HC.call = self._call
        UL.grok_router_session = refuse
        UL.grok_session_call = fake_call
        UL.grok_session_usage = lambda **k: None
        UL.grok_session_reply = lambda *a, **k: ""
        UL.read_session_usage = lambda sess, now=None: self._noread("grok-build")
        return saved, session_fn

    def _disarm(self, saved):
        (
            HC.call, UL.grok_router_session, UL.grok_session_call,
            UL.grok_session_usage, UL.grok_session_reply, UL.read_session_usage,
        ) = saved

    def test_density_sends_the_stored_word(self):
        self.assertIs(C.policy()["effort_sent"], True)
        udir = self._ahead()
        rc, out, _path = self._go(TWO, "PACKET-EFFORT.md", udir=udir)
        direct = D.route(TWO, self.capmap, self.caps, udir=udir)
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual([c["h"] for c in self.calls], ["grok-build"])
        argv = self.calls[0]["argv"]
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        self.assertEqual(self._scores(out["route"]), self._scores(direct))
        self.assertNotIn("pinned", out["handoff"])

    def test_no_effort_word_has_no_flag(self):
        rc, out, _path = self._go(CODE, "PACKET-PLAIN.md")
        direct = D.route(CODE, self.capmap, self.caps)
        self.assertEqual(rc, 0, out["handoff"]["status"])
        argv = self.calls[0]["argv"]
        self.assertNotIn("--effort", argv)
        self.assertEqual(self._scores(out["route"]), self._scores(direct))
        bare = HC.build_argv("grok-build", CODE)
        self.assertNotIn("--effort", bare)

    def test_packet_harness_pins_the_walk(self):
        text = RESEARCH + "Harness: cursor\n"
        rc, out, _path = self._go(text, "PACKET-PIN.md", call_fn=self._fail)
        base = D.route(RESEARCH, self.capmap, self.caps)
        self.assertEqual(out["route"]["decided_by"], "packet harness -> cursor")
        self.assertEqual(self._scores(out["route"]), self._scores(base))
        self.assertEqual(rc, 6)
        self.assertEqual([c["h"] for c in self.calls], ["cursor"])
        self.assertEqual(out["handoff"]["would_send_to"], "cursor")
        self.assertEqual(out["handoff"]["walked"], ["cursor"])
        self.assertTrue(out["handoff"]["pinned"])
        self.assertNotIn("--effort", self.calls[0]["argv"])

    def test_model_line_on_the_winner_still_pins(self):
        text = RESEARCH + "Model: agy-gemini\n"
        udir = self._ahead()
        rc, out, _path = self._go(text, "PACKET-MODEL.md", udir=udir, call_fn=self._fail)
        self.assertTrue(out["route"]["decided_by"].startswith("score"))
        self.assertEqual(out["route"]["ranked"][0]["harness"], "agy-gemini")
        self.assertEqual(rc, 6)
        self.assertEqual([c["h"] for c in self.calls], ["agy-gemini"])
        self.assertTrue(out["handoff"]["pinned"])
        self.assertEqual(out["handoff"]["would_send_to"], "agy-gemini")
        self.assertEqual(out["handoff"]["walked"], ["agy-gemini"])

    def test_operator_pin_overrides_the_packet(self):
        text = RESEARCH + "Harness: cursor\n"
        rc, out, _path = self._go(text, "PACKET-OP.md", pin="grok-build")
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual([c["h"] for c in self.calls], ["grok-build"])
        self.assertEqual(out["handoff"]["would_send_to"], "grok-build")
        self.assertEqual(out["handoff"]["balancer_choice"], "cursor")
        self.assertTrue(out["handoff"]["pinned"])

    def test_unranked_line_does_not_pin(self):
        udir = self._boost({"grok-build": 80, "agy-gemini": 80})
        cursor = {
            "harness": "cursor",
            "remaining_pct": 15,
            "window_len_h": 168,
            "reset_at": (datetime.now(timezone.utc) + timedelta(hours=100)).isoformat(),
            "read_at": datetime.now(timezone.utc).isoformat(),
        }
        with open(os.path.join(udir, "cursor.json"), "w", encoding="utf-8") as handle:
            json.dump(cursor, handle)
        text = CODE + "Harness: cursor\n"
        rc, out, _path = self._go(text, "PACKET-RED.md", udir=udir)
        direct = D.route(text, self.capmap, self.caps, udir=udir)
        self.assertNotIn("cursor", [row["harness"] for row in out["route"]["ranked"]])
        self.assertEqual(self._scores(out["route"]), self._scores(direct))
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual([c["h"] for c in self.calls], ["grok-build"])
        self.assertNotIn("pinned", out["handoff"])

    def test_cursor_argv_has_no_effort_flag(self):
        text = TWO + "Harness: cursor\n"
        rc, out, _path = self._go(text, "PACKET-CURSOR.md")
        row = next(r for r in out["route"]["ranked"] if r["harness"] == "cursor")
        self.assertEqual(row["effort"], "medium")
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual([c["h"] for c in self.calls], ["cursor"])
        argv = self.calls[0]["argv"]
        self.assertNotIn("--effort", argv)
        self.assertNotIn("medium", argv)

    def test_grok_session_prompt_has_no_effort(self):
        prompts, opened = [], []
        saved, session_fn = self._arm_session(prompts, opened)
        try:
            rc, out, _path = self._go(
                CODE, "PACKET-SESS.md", udir=self._ahead(), real=True,
                session_fn=session_fn,
                reader_fn=self._noread,
                reap_fn=lambda *a, **k: [])
        finally:
            self._disarm(saved)
        row = next(r for r in out["route"]["ranked"] if r["harness"] == "grok-build")
        self.assertNotIn("effort", row)
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual(len(opened), 1)
        self.assertEqual(prompts, [CODE])
        self.assertNotIn("--effort", prompts[0])
        self.assertEqual(self.calls, [])
        self.assertEqual(out["attempts"][0].get("argv0"), "grok (persistent session)")

    def test_grok_effort_word_uses_argv_not_session(self):
        prompts, opened = [], []
        saved, session_fn = self._arm_session(prompts, opened)
        try:
            udir = self._ahead()
            rc, out, _path = self._go(
                TWO, "PACKET-GROK-EFFORT.md", udir=udir, real=True,
                session_fn=session_fn,
                reader_fn=self._noread,
                reap_fn=lambda *a, **k: [])
        finally:
            self._disarm(saved)
        direct = D.route(TWO, self.capmap, self.caps, udir=udir)
        row = next(r for r in out["route"]["ranked"] if r["harness"] == "grok-build")
        self.assertIs(C.policy()["effort_sent"], True)
        self.assertEqual(row["effort"], "medium")
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual(opened, [])
        self.assertEqual(prompts, [])
        self.assertEqual([c["h"] for c in self.calls], ["grok-build"])
        argv = self.calls[0]["argv"]
        self.assertEqual(argv, HC.build_argv("grok-build", TWO, "medium"))
        self.assertEqual(argv[argv.index("-p") - 2:argv.index("-p")], ["--effort", "medium"])
        self.assertNotEqual(out["attempts"][0].get("argv0"), "grok (persistent session)")
        self.assertEqual(self._scores(out["route"]), self._scores(direct))

    def test_clutch_keeps_the_session_when_the_word_is_not_sent(self):
        self._profile("clutch")
        self.assertIs(C.policy()["effort_sent"], False)
        prompts, opened = [], []
        saved, session_fn = self._arm_session(prompts, opened)
        try:
            udir = self._ahead()
            rc, out, _path = self._go(
                TWO, "PACKET-CLUTCH-SESS.md", udir=udir, real=True,
                session_fn=session_fn,
                reader_fn=self._noread,
                reap_fn=lambda *a, **k: [])
        finally:
            self._disarm(saved)
        density = D.route(TWO, self.capmap, self.caps, udir=udir, profile="density")
        row = next(r for r in out["route"]["ranked"] if r["harness"] == "grok-build")
        self.assertEqual(row["effort"], "medium")
        self.assertEqual(row["score"], density["ranked"][0]["score"])
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual(len(opened), 1)
        self.assertEqual(prompts, [TWO])
        self.assertNotIn("--effort", prompts[0])
        self.assertNotIn("medium", prompts[0])
        self.assertEqual(self.calls, [])
        self.assertEqual(out["attempts"][0].get("argv0"), "grok (persistent session)")

    def test_unattended_grok_uses_headless_argv(self):
        prompts, opened = [], []
        saved, _session_fn = self._arm_session(prompts, opened)
        try:
            rc, out, _path = self._go(
                CODE, "PACKET-HEADLESS.md", udir=self._ahead(), real=True,
                reader_fn=self._noread,
                reap_fn=lambda *a, **k: [])
        finally:
            self._disarm(saved)
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual(opened, [])
        self.assertEqual(prompts, [])
        self.assertEqual([c["h"] for c in self.calls], ["grok-build"])
        argv = self.calls[0]["argv"]
        self.assertEqual(argv, HC.build_argv("grok-build", CODE))
        self.assertIn("-p", argv)
        self.assertNotEqual(out["attempts"][0].get("argv0"), "grok (persistent session)")

    def test_clutch_does_not_send_the_word(self):
        self._profile("clutch")
        self.assertIs(C.policy()["effort_sent"], False)
        rc, out, _path = self._go(TWO, "PACKET-CLUTCH.md")
        density = D.route(TWO, self.capmap, self.caps, profile="density")
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual(out["route"]["ranked"][0]["effort"], "medium")
        self.assertEqual(out["route"]["ranked"][0]["score"], density["ranked"][0]["score"])
        self.assertNotIn("--effort", self.calls[0]["argv"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
