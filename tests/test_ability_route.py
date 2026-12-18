"""claude-code and grokbot score on ability alone. The other three keep A^0.6 * U^0.4 * H.

Stdlib unittest. Temp usage dirs only. No network and no real CLI.
"""
import json, os, shutil, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import dispatcher as D
import harness_call as HC

METERED = ("grok-build", "cursor", "agy-gemini")
ABILITY = ("claude-code", "grokbot")
CODE = "Objective: fix the script.\n"
REFACTOR = "Objective: repo-wide refactor of the modules.\n"
FORBIDDEN = ("--dangerously-skip-permissions", "--force", "--yolo", "-f", "--mode")


def _ability(A, H=1.0):
    return round((A ** 0.6) * H, 4)


def _metered(A, U, H=1.0):
    return round((A ** 0.6) * (U ** 0.4) * H, 4)


class AbilityRoute(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cap = D.load(os.path.join(ROOT, "capability-map.json"))
        self.caps = D.load(os.path.join(ROOT, "caps.json"))
        self.now = datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)
        self.now_ts = self.now.timestamp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _snaps(self, remain):
        udir = os.path.join(self.tmp, "usage-%s" % len(os.listdir(self.tmp)))
        os.makedirs(udir)
        for h, pct in remain.items():
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": (self.now + timedelta(hours=100)).isoformat(),
                "burn_pct_per_h": None,
                "read_at": self.now.isoformat(),
            }
            with open(os.path.join(udir, h + ".json"), "w", encoding="utf-8") as handle:
                json.dump(snap, handle)
        return udir

    def _route(self, text, udir):
        return D.route(text, self.cap, self.caps, udir=udir, now=self.now_ts)

    def _row(self, result, name):
        return next(row for row in result["ranked"] if row["harness"] == name)

    def test_maps_match_the_locked_numbers(self):
        self.assertEqual(self.cap["grokbot"], self.cap["grok-build"])
        self.assertEqual(self.cap["claude-code"], self.cap["cursor"])
        for name in ABILITY:
            self.assertIs(self.caps[name]["enabled"], True)
            self.assertEqual(self.caps[name]["used_today"], 0)
            self.assertNotIn("test_call_cap", self.caps[name])
            self.assertEqual(D.C.harness(name).get("score"), "ability")
        for name in METERED:
            self.assertNotEqual(D.C.harness(name).get("score"), "ability")
        self.assertEqual(list(D.FALLBACK), ["grok-build", "cursor", "agy-gemini", "claude-code", "grokbot"])

    def test_ability_ranks_above_metered_when_u_is_below_one(self):
        remain = {h: 80 for h in D.FALLBACK}
        result = self._route(CODE, self._snaps(remain))
        self.assertEqual(result["basis"], "usage")
        self.assertEqual(result["task_type"], "code_edit")
        claude = self._row(result, "claude-code")
        grok = self._row(result, "grok-build")
        cursor = self._row(result, "cursor")
        self.assertEqual(claude["score"], _ability(0.9))
        self.assertEqual(grok["score"], _metered(0.9, grok["U"]))
        self.assertEqual(cursor["score"], grok["score"])
        self.assertGreater(claude["score"], grok["score"])
        names = [row["harness"] for row in result["ranked"]]
        self.assertNotIn("grokbot", names)
        self.assertEqual(dict(result["skipped"])["grokbot"], "relay seat is not a builder")
        self.assertLess(names.index("claude-code"), names.index("grok-build"))
        self.assertLess(names.index("grok-build"), names.index("cursor"))
        self.assertLess(names.index("cursor"), names.index("agy-gemini"))

    def test_config_gap_u_does_not_zero_ability_harnesses(self):
        udir = self._snaps({h: 50 for h in METERED})
        result = self._route(REFACTOR, udir)
        self.assertEqual(result["basis"], "usage")
        for name in ABILITY:
            row = self._row(result, name)
            self.assertEqual(row["usage"], "config-gap")
            self.assertEqual(row["U"], 0.0)
            self.assertEqual(row["score"], _ability(row["A"]))
            self.assertNotEqual(row["score"], 0)
            self.assertGreater(row["score"], self._row(result, "cursor")["score"])
        names = [row["harness"] for row in result["ranked"]]
        self.assertLess(names.index("cursor"), names.index("grok-build"))
        self.assertLess(names.index("grok-build"), names.index("agy-gemini"))

    def test_basis_stays_ability_only_only_when_every_row_is_config_gap(self):
        udir = os.path.join(self.tmp, "gap")
        os.makedirs(udir)
        result = self._route(CODE, udir)
        self.assertEqual(result["basis"], "ability-only")
        self.assertTrue(all(row["usage"] == "config-gap" for row in result["ranked"]))
        names = [row["harness"] for row in result["ranked"]]
        self.assertEqual(names, ["grok-build", "cursor", "claude-code", "agy-gemini"])
        self.assertNotIn("grokbot", names)
        self.assertEqual(self._row(result, "grok-build")["score"], self._row(result, "claude-code")["score"])
        self.assertEqual(result["decided_by"], "score tie -> fallback order")

    def test_grokbot_effort_and_claude_code_argv(self):
        text = "fix the code"
        grok = HC.build_argv("grokbot", text)
        self.assertEqual(grok[1:], ["-p", text])
        sent = HC.build_argv("grokbot", text, "high")
        self.assertEqual(sent, [grok[0], "--effort", "high", "-p", text])
        self.assertLess(sent.index("--effort"), sent.index("-p"))
        claude = HC.build_argv("claude-code", text, "high")
        self.assertEqual(claude[1:], ["-p", text])
        self.assertNotIn("--effort", claude)
        for argv in (grok, sent, claude):
            self.assertIsNone(HC.forbidden(argv))
            for bad in FORBIDDEN:
                self.assertNotIn(bad, argv)
        self.assertNotIn("claude-job", " ".join(claude))


if __name__ == "__main__":
    unittest.main()
