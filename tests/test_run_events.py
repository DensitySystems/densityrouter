"""Run id and dispatch events. Temp DISPATCH_STATE, ledger, runs, and KILL only.
DISPATCH_LIVE=1 is only an env dict passed to live.run. Fake call_fn. No real harness.
Run: python3 -m unittest tests.test_run_events
"""
import hashlib, json, os, re, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import dispatcher as D
import drconfig as C
import events as E
import harness_call as H
import live as LV

RUN_NEW = re.compile(r"^\d{8}T\d{12}Z-[0-9a-f]{8}$")
BASE = "Objective: Fix a script in the box scratch dir.\n"


class RunEvents(unittest.TestCase):
    def setUp(self):
        self.assertNotEqual(os.environ.get("DISPATCH_LIVE"), "1")
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.state)
        self._env = {k: os.environ.get(k) for k in ("DISPATCH_STATE", "DISPATCH_KILL", "DISPATCH_LIVE", "DENSITYROUTER_ACTOR")}
        os.environ["DISPATCH_STATE"] = self.state
        os.environ.pop("DISPATCH_LIVE", None)
        os.environ.pop("DENSITYROUTER_ACTOR", None)
        self._kill = D.KILL
        D.KILL = os.path.join(self.tmp, "KILL")
        os.environ["DISPATCH_KILL"] = D.KILL
        self._call = H.call
        self._run = H.subprocess.run

        def boom(*_a, **_k):
            raise AssertionError("real harness")

        H.call = boom
        H.subprocess.run = boom
        self.capmap = D.load(os.path.join(ROOT, "capability-map.json"))
        self.caps = D.load(os.path.join(ROOT, "caps.json"))
        for spec in C.harnesses().values():
            binary = spec.get("bin")
            if binary:
                self.assertFalse(os.path.exists(os.path.expanduser(binary)))

    def tearDown(self):
        H.call = self._call
        H.subprocess.run = self._run
        D.KILL = self._kill
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertNotEqual(os.environ.get("DISPATCH_LIVE"), "1")

    def _packet(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        sha12 = D.sha256f(path)[:12]
        ledger = os.path.join(self.tmp, name + ".ledger.md")
        runs = os.path.join(self.tmp, name + ".runs.tsv")
        with open(ledger, "w", encoding="utf-8") as handle:
            handle.write("| 1 | GO | %s %s |\n" % (name, sha12))
        with open(runs, "w", encoding="utf-8") as handle:
            handle.write("x\t%s\n" % path)
        return path, ledger, runs, sha12

    def _rows(self):
        directory = os.path.join(self.state, "events")
        found = []
        if not os.path.isdir(directory):
            return found
        names = sorted(name for name in os.listdir(directory) if name.endswith(".jsonl"))
        for name in names:
            with open(os.path.join(directory, name), encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        found.append(json.loads(line))
        return found

    def _raw(self):
        directory = os.path.join(self.state, "events")
        names = sorted(name for name in os.listdir(directory) if name.endswith(".jsonl"))
        chunks = []
        for name in names:
            with open(os.path.join(directory, name), encoding="utf-8") as handle:
                chunks.append(handle.read())
        return "".join(chunks)

    def _live(self, path, ledger, runs, env, **kw):
        merged = dict(env)
        merged.setdefault("DISPATCH_STATE", self.state)
        self.assertNotEqual(os.environ.get("DISPATCH_LIVE"), "1")
        return LV.run(path, ledger, runs, self.capmap, self.caps, env=merged, **kw)

    def test_run_line_shape_ignores_objective_and_blank(self):
        self.assertEqual(D.packet_select("Run: first-id\nEffort: low\nHarness: cursor\n"), ("low", "cursor"))
        self.assertEqual(D.packet_select(BASE), (None, None))
        self.assertEqual(D.packet_run("1. **Run:** abc\n"), "abc")
        self.assertEqual(D.packet_run("**Run**: xyz.\n"), "xyz")
        self.assertEqual(D.packet_run("Run:   \n2. **Run:** kept\nRun: later\n"), "kept")
        self.assertIsNone(D.packet_run("Objective: use Run: hidden and Harness: cursor.\n"))
        self.assertIsNone(D.packet_run("- Run: no\n"))
        self.assertIsNone(D.packet_run("## Run: no\n"))
        self.assertIsNone(D.packet_run("Run:\nRun:   \n"))

    def test_dry_run_writes_one_dispatch_event(self):
        path, ledger, runs, sha12 = self._packet("PACKET-DRY.md", BASE + "Effort: low\n")
        ok, out, _hits = D.dry_run(path, ledger, runs, self.capmap, self.caps)
        self.assertTrue(ok)
        self.assertNotIn("run_id", out)
        self.assertNotIn("run_id", out["handoff"])
        harness = out["handoff"]["would_send_to"]
        self.assertTrue(harness)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["kind"], "dispatch")
        self.assertEqual(row["status"], "dry-run")
        self.assertEqual(row["harness"], harness)
        self.assertEqual(row["effort"], "low")
        self.assertEqual(row["packet_sha12"], sha12)
        self.assertEqual(row["parent_id"], "")
        self.assertIsNone(row["tokens"])
        self.assertIsNone(row["cost"])
        self.assertEqual(row["summary"], "pinned=false")
        self.assertNotIn("harness=", row["summary"])
        self.assertNotIn("effort=", row["summary"])
        self.assertNotIn("packet_sha12=", row["summary"])
        self.assertNotEqual(row["run_id"], out["handoff"]["job"])
        self.assertRegex(row["run_id"], RUN_NEW)
        self.assertEqual(self._raw().count("\n"), 1)
        self.assertTrue(E.verify_chain())
        self.assertFalse(os.path.exists(os.path.join(self.state, "dispatch.log")))
        print("DRY_RUN_EVENT " + self._raw().strip())

    def test_missing_run_line_mints_a_new_id_each_call(self):
        first, ledger, runs, _sha = self._packet("PACKET-A.md", BASE)
        second, ledger2, runs2, _sha2 = self._packet("PACKET-B.md", BASE + "Effort: high\n")
        ok1, out1, _ = D.dry_run(first, ledger, runs, self.capmap, self.caps)
        ok2, out2, _ = D.dry_run(second, ledger2, runs2, self.capmap, self.caps)
        self.assertTrue(ok1 and ok2)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["run_id"], rows[1]["run_id"])
        for row, out in ((rows[0], out1), (rows[1], out2)):
            self.assertRegex(row["run_id"], RUN_NEW)
            self.assertNotEqual(row["run_id"], out["handoff"]["job"])
            self.assertEqual(row["status"], "dry-run")

    def test_run_line_first_wins_not_inside_objective(self):
        text = "\n".join((
            "Objective: ship Run: hidden-id in this sentence.",
            "Run:   ",
            "Run: first-id",
            "2. **Run:** second-id",
            "Effort: low",
            "",
        ))
        path, ledger, runs, sha12 = self._packet("PACKET-RUN.md", text)
        ok, out, _hits = D.dry_run(path, ledger, runs, self.capmap, self.caps)
        self.assertTrue(ok)
        row = self._rows()[0]
        self.assertEqual(row["run_id"], "first-id")
        self.assertNotIn("hidden-id", row["run_id"])
        self.assertNotEqual(row["run_id"], "second-id")
        self.assertNotEqual(row["run_id"], out["handoff"]["job"])
        self.assertEqual(row["packet_sha12"], sha12)
        self.assertEqual(row["effort"], "low")
        self.assertEqual(row["summary"], "pinned=false")
        self.assertNotIn("packet_sha12=", row["summary"])
        self.assertNotIn("harness=", row["summary"])
        self.assertNotIn("effort=", row["summary"])
        self.assertEqual(row["status"], "dry-run")

    def test_packet_harness_sets_pinned(self):
        text = BASE + "Effort: max\nHarness: cursor\n"
        path, ledger, runs, sha12 = self._packet("PACKET-PIN.md", text)
        ok, out, _hits = D.dry_run(path, ledger, runs, self.capmap, self.caps)
        self.assertTrue(ok)
        self.assertEqual(out["handoff"]["would_send_to"], "cursor")
        row = self._rows()[0]
        self.assertEqual(row["summary"], "pinned=true")
        self.assertEqual(row["harness"], "cursor")
        self.assertEqual(row["effort"], "max")
        self.assertEqual(row["packet_sha12"], sha12)
        self.assertNotIn("harness=", row["summary"])
        self.assertNotIn("effort=", row["summary"])
        self.assertNotIn("packet_sha12=", row["summary"])

    def test_offline_live_is_one_dry_run_event(self):
        path, ledger, runs, sha12 = self._packet("PACKET-OFF.md", BASE + "Run: off-id\nEffort: low\n")
        calls = []

        def fake(h, job=None, **_k):
            calls.append(h)
            raise AssertionError("sent")

        rc, out = self._live(path, ledger, runs, {}, call_fn=fake)
        self.assertEqual((rc, out["mode"], calls), (0, "offline", []))
        self.assertEqual(out["handoff"]["status"], "WOULD DISPATCH (dry-run, nothing sent)")
        self.assertNotIn("run_id", out["handoff"])
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "dispatch")
        self.assertEqual(rows[0]["status"], "dry-run")
        self.assertEqual(rows[0]["run_id"], "off-id")
        harness = out["handoff"]["would_send_to"]
        self.assertEqual(rows[0]["summary"], "pinned=false")
        self.assertEqual(rows[0]["harness"], harness)
        self.assertEqual(rows[0]["effort"], "low")
        self.assertEqual(rows[0]["packet_sha12"], sha12)
        self.assertNotIn("harness=", rows[0]["summary"])
        self.assertNotIn("effort=", rows[0]["summary"])
        self.assertNotIn("packet_sha12=", rows[0]["summary"])

    def test_live_fake_call_writes_dispatch_then_done(self):
        path, ledger, runs, sha12 = self._packet("PACKET-LIVE.md", BASE + "Run: live-id\nEffort: low\n")
        calls = []
        at_call = []

        def fake(h, job=None, **_k):
            at_call.extend(self._rows())
            calls.append(h)
            return {"harness": h, "status": "done", "stdout": "ok"}

        rc, out = self._live(path, ledger, runs, {"DISPATCH_LIVE": "1"}, call_fn=fake)
        self.assertEqual(rc, 0, out["handoff"]["status"])
        self.assertEqual(calls, [out["handoff"]["would_send_to"]])
        self.assertEqual(len(at_call), 1)
        self.assertEqual(at_call[0]["kind"], "dispatch")
        self.assertEqual(at_call[0]["status"], "live")
        self.assertEqual(at_call[0]["run_id"], "live-id")
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["kind"] for row in rows], ["dispatch", "done"])
        self.assertEqual(rows[0]["run_id"], rows[1]["run_id"])
        self.assertEqual(rows[1]["status"], out["handoff"]["status"])
        self.assertIn("(done)", rows[1]["status"])
        self.assertEqual(rows[0]["summary"], "pinned=false")
        self.assertEqual(rows[1]["summary"], "pinned=false " + rows[1]["status"])
        for row in rows:
            self.assertEqual(row["harness"], calls[0])
            self.assertEqual(row["effort"], "low")
            self.assertEqual(row["packet_sha12"], sha12)
            self.assertEqual(row["parent_id"], "")
            self.assertIsNone(row["tokens"])
            self.assertIsNone(row["cost"])
            self.assertNotIn("harness=", row["summary"])
            self.assertNotIn("effort=", row["summary"])
            self.assertNotIn("packet_sha12=", row["summary"])
        self.assertNotEqual(os.environ.get("DISPATCH_LIVE"), "1")

    def test_live_fake_call_error_and_pending(self):
        path, ledger, runs, _sha = self._packet("PACKET-ERR.md", BASE + "Run: err-id\n")

        def refused(h, job=None, **_k):
            return {"harness": h, "status": "REFUSED", "stdout": ""}

        rc, out = self._live(path, ledger, runs, {"DISPATCH_LIVE": "1"}, call_fn=refused)
        self.assertEqual(rc, 6)
        rows = self._rows()
        self.assertEqual([row["kind"] for row in rows], ["dispatch", "error"])
        self.assertEqual(rows[0]["run_id"], rows[1]["run_id"])
        self.assertEqual(rows[1]["run_id"], "err-id")
        self.assertEqual(rows[1]["status"], out["handoff"]["status"])
        self.assertIn("REFUSED", rows[1]["status"])

        path2, ledger2, runs2, _sha2 = self._packet("PACKET-PEND.md", BASE + "Run: pend-id\n")

        def pending(h, job=None, **_k):
            return {"harness": h, "status": "PENDING", "stdout": "", "deadline": 1, "receipt": None}

        rc2, out2 = self._live(path2, ledger2, runs2, {"DISPATCH_LIVE": "1"}, call_fn=pending)
        self.assertEqual(rc2, 0)
        kinds = [row["kind"] for row in self._rows() if row["run_id"] == "pend-id"]
        self.assertEqual(kinds, ["dispatch", "done"])
        done = [row for row in self._rows() if row["run_id"] == "pend-id"][1]
        self.assertEqual(done["status"], out2["handoff"]["status"])
        self.assertIn("PENDING", done["status"])

    def test_hold_is_one_block(self):
        path, ledger, runs, sha12 = self._packet("PACKET-HOLD.md", BASE + "Run: hold-id\nEffort: low\n")
        with open(ledger, "w", encoding="utf-8") as handle:
            handle.write("")
        ok, out, _hits = D.dry_run(path, ledger, runs, self.capmap, self.caps)
        self.assertFalse(ok)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "block")
        self.assertEqual(rows[0]["status"], "HOLD")
        self.assertEqual(rows[0]["status"], out["handoff"]["status"])
        self.assertEqual(rows[0]["run_id"], "hold-id")
        self.assertEqual(rows[0]["packet_sha12"], sha12)
        self.assertEqual(rows[0]["effort"], "low")
        self.assertTrue(rows[0]["harness"])
        self.assertEqual(rows[0]["summary"], "pinned=false HOLD")
        self.assertNotIn("packet_sha12=", rows[0]["summary"])
        self.assertNotIn("harness=", rows[0]["summary"])
        self.assertNotIn("effort=", rows[0]["summary"])
        self.assertNotIn("dispatch", [row["kind"] for row in rows])

    def test_live_hold_before_call_is_only_a_block(self):
        path, ledger, runs, _sha = self._packet("PACKET-LHOLD.md", BASE + "Run: live-hold\n")
        with open(ledger, "w", encoding="utf-8") as handle:
            handle.write("")
        calls = []

        def fake(h, job=None, **_k):
            calls.append(h)
            raise AssertionError("sent")

        rc, out = self._live(path, ledger, runs, {"DISPATCH_LIVE": "1"}, call_fn=fake)
        self.assertEqual((rc, calls), (2, []))
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "block")
        self.assertEqual(rows[0]["run_id"], "live-hold")
        self.assertEqual(rows[0]["status"], out["handoff"]["status"])
        self.assertEqual(rows[0]["status"], "HOLD (live: dry-run checks failed, nothing sent)")

    def test_live_pin_redaction_and_lease_holds(self):
        path, ledger, runs, sha12 = self._packet("PACKET-PINHOLD.md", BASE + "Effort: low\nRun: pin-hold\n")
        calls = []

        def fake(h, job=None, **_k):
            calls.append(h)
            raise AssertionError("sent")

        rc, out = self._live(path, ledger, runs, {"DISPATCH_LIVE": "1"}, call_fn=fake, pin="not-a-harness")
        self.assertEqual((rc, calls), (7, []))
        row = self._rows()[0]
        self.assertEqual(row["kind"], "block")
        self.assertEqual(row["run_id"], "pin-hold")
        self.assertEqual(row["status"], out["handoff"]["status"])
        self.assertIn("pinned harness not-a-harness refused", row["status"])
        self.assertEqual(row["harness"], "not-a-harness")
        self.assertEqual(row["effort"], "low")
        self.assertEqual(row["packet_sha12"], sha12)
        self.assertEqual(row["summary"], "pinned=true " + row["status"])
        self.assertNotIn("harness=", row["summary"])
        self.assertNotIn("effort=", row["summary"])
        self.assertNotIn("packet_sha12=", row["summary"])

        secret = "Bearer abc.def-ghi"
        path2, ledger2, runs2, _sha2 = self._packet(
            "PACKET-REDACT.md", BASE + "Run: red-hold\nAuthorization: %s\n" % secret)
        rc2, out2 = self._live(path2, ledger2, runs2, {"DISPATCH_LIVE": "1"}, call_fn=fake)
        self.assertEqual(rc2, 8)
        red = [item for item in self._rows() if item["run_id"] == "red-hold"]
        self.assertEqual(len(red), 1)
        self.assertEqual(red[0]["kind"], "block")
        self.assertEqual(red[0]["status"], out2["handoff"]["status"])
        self.assertIn("redaction hits", red[0]["status"])
        self.assertNotIn(secret, self._raw())
        self.assertEqual(calls, [])

        path3, ledger3, runs3, _sha3 = self._packet("PACKET-LEASE.md", BASE + "Run: lease-hold\n")
        real = D.lease_acquire

        def refuse(job, owner, ttl=600, now=None):
            return False, "REFUSED: test"

        D.lease_acquire = refuse
        try:
            rc3, out3 = self._live(path3, ledger3, runs3, {"DISPATCH_LIVE": "1"}, call_fn=fake)
        finally:
            D.lease_acquire = real
        self.assertEqual(rc3, 5)
        leased = [item for item in self._rows() if item["run_id"] == "lease-hold"]
        self.assertEqual(len(leased), 1)
        self.assertEqual(leased[0]["kind"], "block")
        self.assertEqual(leased[0]["status"], "HOLD (live: lease refused, nothing sent)")
        self.assertEqual(leased[0]["status"], out3["handoff"]["status"])
        self.assertEqual(calls, [])

    def test_kill_block_on_dry_run_and_unreadable_packet(self):
        path, ledger, runs, sha12 = self._packet("PACKET-KILL.md", BASE + "Run: kill-id\nEffort: low\n")
        with open(D.KILL, "w", encoding="utf-8") as handle:
            handle.write("stop\n")
        with self.assertRaises(SystemExit) as caught:
            D.dry_run(path, ledger, runs, self.capmap, self.caps)
        self.assertEqual(caught.exception.code, 3)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "block")
        self.assertEqual(rows[0]["run_id"], "kill-id")
        self.assertIn("KILLED", rows[0]["status"])
        self.assertIn(D.KILL, rows[0]["status"])
        self.assertEqual(rows[0]["harness"], "")
        self.assertEqual(rows[0]["effort"], "")
        self.assertEqual(rows[0]["packet_sha12"], sha12)
        self.assertEqual(rows[0]["parent_id"], "")
        self.assertIsNone(rows[0]["tokens"])
        self.assertIsNone(rows[0]["cost"])
        self.assertEqual(rows[0]["summary"], "pinned=false " + rows[0]["status"])
        self.assertNotIn("harness=", rows[0]["summary"])
        self.assertNotIn("effort=", rows[0]["summary"])
        self.assertNotIn("packet_sha12=", rows[0]["summary"])

        os.remove(D.KILL)
        shutil.rmtree(os.path.join(self.state, "events"))
        with open(D.KILL, "w", encoding="utf-8") as handle:
            handle.write("stop\n")
        missing = os.path.join(self.tmp, "missing-packet.md")
        with self.assertRaises(SystemExit) as missing_exit:
            D.dry_run(missing, ledger, runs, self.capmap, self.caps)
        self.assertEqual(missing_exit.exception.code, 3)
        row = self._rows()[0]
        self.assertEqual(row["kind"], "block")
        self.assertRegex(row["run_id"], RUN_NEW)
        self.assertEqual(row["harness"], "")
        self.assertEqual(row["effort"], "")
        self.assertEqual(row["packet_sha12"], "")
        self.assertTrue(row["summary"].startswith("pinned=false "))
        self.assertNotIn("harness=", row["summary"])
        self.assertNotIn("effort=", row["summary"])
        self.assertNotIn("packet_sha12=", row["summary"])
        self.assertNotIn("packet_sha12=" + sha12, row["summary"])

    def test_live_kill_before_call_and_during_walk(self):
        path, ledger, runs, _sha = self._packet("PACKET-LKILL.md", BASE + "Run: live-kill\n")
        with open(D.KILL, "w", encoding="utf-8") as handle:
            handle.write("stop\n")
        calls = []

        def fake(h, job=None, **_k):
            calls.append(h)
            raise AssertionError("sent")

        with self.assertRaises(SystemExit) as caught:
            self._live(path, ledger, runs, {"DISPATCH_LIVE": "1"}, call_fn=fake)
        self.assertEqual(caught.exception.code, 3)
        self.assertEqual(calls, [])
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "block")
        self.assertEqual(rows[0]["run_id"], "live-kill")
        self.assertIn("KILLED", rows[0]["status"])

        os.remove(D.KILL)
        shutil.rmtree(os.path.join(self.state, "events"))
        path2, ledger2, runs2, _sha2 = self._packet("PACKET-WALK.md", BASE + "Run: walk-kill\n")
        walked = []

        def fail_then_kill(h, job=None, **_k):
            seen = self._rows()
            self.assertEqual([item["kind"] for item in seen], ["dispatch"])
            self.assertEqual(seen[0]["run_id"], "walk-kill")
            walked.append(h)
            with open(D.KILL, "w", encoding="utf-8") as handle:
                handle.write("stop\n")
            return {"harness": h, "status": "failed_retryable", "stdout": ""}

        with self.assertRaises(SystemExit) as walked_exit:
            self._live(path2, ledger2, runs2, {"DISPATCH_LIVE": "1"}, call_fn=fail_then_kill)
        self.assertEqual(walked_exit.exception.code, 3)
        self.assertEqual(len(walked), 1)
        kinds = [item["kind"] for item in self._rows() if item["run_id"] == "walk-kill"]
        self.assertEqual(kinds, ["dispatch", "block"])

    def test_router_actor_flag_beats_env(self):
        os.environ["DENSITYROUTER_ACTOR"] = "from-env"
        self.assertEqual(D.router_actor("  grokbot  "), "grokbot")
        self.assertEqual(D.router_actor(""), "from-env")
        self.assertEqual(D.router_actor("   "), "from-env")
        self.assertEqual(D.router_actor(None), "from-env")
        os.environ["DENSITYROUTER_ACTOR"] = "   "
        self.assertEqual(D.router_actor(None), "")
        os.environ.pop("DENSITYROUTER_ACTOR", None)
        self.assertEqual(D.router_actor(None, env={}), "")
        self.assertEqual(D.router_actor(None), "")

    def test_dry_run_actor_stays_on_its_field(self):
        path, ledger, runs, sha12 = self._packet("PACKET-ACTOR.md", BASE + "Run: actor-id\nEffort: low\n")
        ok, out, _hits = D.dry_run(path, ledger, runs, self.capmap, self.caps, actor="grokbot")
        self.assertTrue(ok)
        row = self._rows()[0]
        self.assertEqual(row["actor"], "grokbot")
        self.assertEqual(row["kind"], "dispatch")
        self.assertEqual(row["run_id"], "actor-id")
        harness = out["handoff"]["would_send_to"]
        self.assertEqual(row["harness"], harness)
        self.assertEqual(row["effort"], "low")
        self.assertEqual(row["packet_sha12"], sha12)
        self.assertEqual(row["summary"], "pinned=false")
        self.assertNotIn("grokbot", row["summary"])
        self.assertNotIn("harness=", row["summary"])
        self.assertNotIn("effort=", row["summary"])
        self.assertNotIn("packet_sha12=", row["summary"])

    def test_live_actor_on_dispatch_and_done(self):
        path, ledger, runs, sha12 = self._packet("PACKET-LIVE-ACTOR.md", BASE + "Run: live-actor\nEffort: low\n")

        def fake(h, job=None, **_k):
            return {"harness": h, "status": "done", "stdout": "ok"}

        rc, out = self._live(path, ledger, runs, {"DISPATCH_LIVE": "1"}, call_fn=fake, actor="grokbot")
        self.assertEqual(rc, 0, out["handoff"]["status"])
        rows = self._rows()
        self.assertEqual([row["kind"] for row in rows], ["dispatch", "done"])
        self.assertEqual({row["run_id"] for row in rows}, {"live-actor"})
        for row in rows:
            self.assertEqual(row["actor"], "grokbot")
            self.assertEqual(row["harness"], out["handoff"]["would_send_to"])
            self.assertEqual(row["effort"], "low")
            self.assertEqual(row["packet_sha12"], sha12)
            self.assertNotIn("grokbot", row["summary"])
            self.assertNotIn("harness=", row["summary"])
            self.assertNotIn("effort=", row["summary"])
            self.assertNotIn("packet_sha12=", row["summary"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
