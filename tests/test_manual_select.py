"""Packet Effort / Difficulty and Harness / Model lines. They do not change the score.
Run: python3 tests/test_manual_select.py
"""
import json, os, shutil, subprocess, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import dispatcher as D
import harness_call as HC

POOLS = ("grok-build", "cursor", "agy-gemini")
CODE = "Objective: fix the code.\n"
TWO = "Objective: fix a.py and b.py.\n"
RESEARCH = "Objective: Research the eval notes.\n"
EFFORT_KEYS = ("effort", "effort_why", "effort_requested", "effort_from")


class PacketLineTests(unittest.TestCase):
    def test_no_line_is_empty(self):
        self.assertEqual(D.packet_select(CODE), (None, None))
        self.assertEqual(D.packet_select(""), (None, None))

    def test_effort_and_difficulty_are_one_word(self):
        self.assertEqual(D.packet_select("Effort: low\n"), ("low", None))
        self.assertEqual(D.packet_select("Difficulty: max\n"), ("max", None))
        self.assertEqual(D.packet_select("effort: xhigh\n"), ("xhigh", None))

    def test_harness_and_model_are_one_name(self):
        self.assertEqual(D.packet_select("Harness: cursor\n"), (None, "cursor"))
        self.assertEqual(D.packet_select("Model: agy-gemini\n"), (None, "agy-gemini"))
        self.assertEqual(D.packet_select("MODEL: Cursor\n"), (None, "Cursor"))

    def test_first_of_each_pair_wins(self):
        text = "Difficulty: low\nEffort: max\nModel: cursor\nHarness: agy-gemini\n"
        self.assertEqual(D.packet_select(text), ("low", "cursor"))

    def test_blank_value_does_not_block_the_next_line(self):
        text = "Effort:   \nDifficulty: high\nHarness:\nModel: cursor\n"
        self.assertEqual(D.packet_select(text), ("high", "cursor"))

    def test_objective_heading_shape(self):
        text = "1. **Difficulty:** xhigh\n**Model**: **cursor**\n"
        self.assertEqual(D.packet_select(text), ("xhigh", "cursor"))
        text = "**Effort**: low.\n2. Harness: grok-build\n"
        self.assertEqual(D.packet_select(text), ("low", "grok-build"))

    def test_bullet_hash_and_objective_body_are_not_lines(self):
        self.assertEqual(D.packet_select("- Effort: max\n"), (None, None))
        self.assertEqual(D.packet_select("## Model: cursor\n"), (None, None))
        self.assertEqual(D.packet_select("Objective: use Effort: max and Model: cursor.\n"), (None, None))


class ManualSelectTests(unittest.TestCase):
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

    def _snaps(self, pcts, burn=None, reset_for=None):
        udir = os.path.join(self.tmp, "usage")
        os.makedirs(udir, exist_ok=True)
        for h, pct in pcts.items():
            reset = self.now + timedelta(hours=100)
            if reset_for and h in reset_for:
                reset = reset_for[h]
            snap = {
                "harness": h,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": reset.isoformat(),
                "read_at": self.now.isoformat(),
            }
            if burn is not None:
                snap["burn_pct_per_h"] = burn.get(h, 0) if isinstance(burn, dict) else burn
            with open(os.path.join(udir, h + ".json"), "w") as f:
                json.dump(snap, f)
        return udir

    def _route(self, udir, text, effort=None, job=None):
        kw = {}
        if effort is not None:
            kw["effort"] = effort
        if job is not None:
            kw["job"] = job
        return D.route(text, self.cap, self.caps, udir=udir, now=self.now_ts, **kw)

    def _by(self, result):
        return {item["harness"]: item for item in result["explanations"]}

    def _row(self, result, harness):
        return next(r for r in result["ranked"] if r["harness"] == harness)

    def _scores(self, result):
        return {r["harness"]: r["score"] for r in result["ranked"]}

    def _assert_kept(self, item, word, why):
        self.assertEqual(item["effort"], word)
        self.assertEqual(item["effort_why"], why)
        self.assertNotIn("effort_requested", item)
        self.assertNotIn("effort_from", item)

    def _assert_clip(self, item, ceiling, word, source):
        self.assertNotIn("effort", item)
        self.assertEqual(item["effort_why"], "clipped-" + ceiling)
        self.assertEqual(item["effort_requested"], word)
        self.assertEqual(item["effort_from"], source)

    def _pairs_match(self, result):
        found = self._by(result)
        for row in result["ranked"]:
            item = found[row["harness"]]
            for key in EFFORT_KEYS:
                self.assertEqual(row.get(key), item.get(key), row["harness"] + " " + key)

    def test_no_line_matches_today(self):
        udir = self._snaps({h: 80 for h in POOLS})
        got = self._route(udir, TWO)
        base = self._route(udir, CODE)
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in base["ranked"]])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertEqual(got["decided_by"], base["decided_by"])
        self.assertEqual(got["task_type"], "code_edit")
        for row in got["ranked"]:
            self._assert_kept(row, "medium", "multi-site")

    def test_effort_line_is_the_caller_word_on_every_ranked(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = TWO + "Effort: low\n"
        got = self._route(udir, text)
        via = self._route(udir, TWO, effort={h: "low" for h in D.FALLBACK})
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in via["ranked"]])
        self.assertEqual(self._scores(got), self._scores(via))
        self.assertEqual(got["decided_by"], "score")
        self.assertEqual(got["task_type"], "code_edit")
        self.assertNotIn("grokbot", [r["harness"] for r in got["ranked"]])
        self._pairs_match(got)
        for row in got["ranked"]:
            self._assert_kept(row, "low", "stored")
        for key in EFFORT_KEYS:
            for h in D.FALLBACK:
                self.assertEqual(self._by(got)[h].get(key), self._by(via)[h].get(key))

    def test_difficulty_line_is_the_same_word(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = "1. **Difficulty:** max\n" + CODE
        got = self._route(udir, text)
        base = self._route(udir, CODE)
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in base["ranked"]])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertNotIn("difficulty", json.dumps(got).lower())
        for row in got["ranked"]:
            self._assert_kept(row, "max", "stored")

    def test_effort_dict_wins_over_the_line(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = TWO + "Effort: max\n"
        got = self._route(udir, text, effort={"grok-build": "low"})
        self._assert_kept(self._row(got, "grok-build"), "low", "stored")
        for h in ("cursor", "agy-gemini"):
            self._assert_kept(self._row(got, h), "max", "stored")
        self._pairs_match(got)
        self.assertEqual(self._scores(got), self._scores(self._route(udir, TWO)))

    def test_dict_word_is_the_one_that_clips(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 80})
        text = CODE + "Difficulty: low\n"
        got = self._route(udir, text, effort={"cursor": "max"})
        cursor = self._row(got, "cursor")
        self.assertEqual(cursor["ceiling"], "yellow")
        self._assert_clip(cursor, "yellow", "max", "stored")
        for h in ("grok-build", "agy-gemini"):
            self._assert_kept(self._row(got, h), "low", "stored")
        self._pairs_match(got)

    def test_line_word_on_yellow_is_clipped(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 30})
        text = CODE + "Effort: max\n"
        got = self._route(udir, text)
        base = self._route(udir, CODE)
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in base["ranked"]])
        self.assertEqual(self._scores(got), self._scores(base))
        self._assert_clip(self._row(got, "cursor"), "yellow", "max", "stored")
        self._assert_clip(self._row(got, "agy-gemini"), "orange", "max", "stored")
        self._assert_kept(self._row(got, "grok-build"), "max", "stored")

    def test_manual_harness_moves_first_and_keeps_scores(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = RESEARCH + "Harness: cursor\n"
        got = self._route(udir, text)
        base = self._route(udir, RESEARCH)
        self.assertEqual([r["harness"] for r in base["ranked"]][0], "agy-gemini")
        self.assertEqual([r["harness"] for r in got["ranked"]], ["cursor", "agy-gemini", "grokbot", "grok-build", "claude-code"])
        self.assertEqual([h for h in [r["harness"] for r in got["ranked"]] if h in ("grok-build", "cursor", "agy-gemini")], ["cursor", "agy-gemini", "grok-build"])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertEqual(got["decided_by"], "packet harness -> cursor")
        self.assertEqual(got["task_type"], "research")
        self.assertEqual(got["basis"], "usage")
        self.assertLess(got["ranked"][0]["score"], got["ranked"][1]["score"])
        self.assertEqual(got["skipped"], base["skipped"])
        for row in got["ranked"]:
            for key in EFFORT_KEYS:
                self.assertNotIn(key, row)

    def test_model_line_is_the_same_name(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = "**Model**: Cursor\n" + CODE + "Difficulty: low\n"
        got = self._route(udir, text)
        base = self._route(udir, CODE)
        self.assertEqual(got["ranked"][0]["harness"], "cursor")
        self.assertEqual([r["harness"] for r in got["ranked"]][1:], ["claude-code", "grok-build", "agy-gemini"])
        tail = [r["harness"] for r in got["ranked"]][1:]
        self.assertEqual([h for h in tail if h in ("grok-build", "agy-gemini")], ["grok-build", "agy-gemini"])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertEqual(got["decided_by"], "packet harness -> cursor")
        for row in got["ranked"]:
            self._assert_kept(row, "low", "stored")
        self.assertNotIn("difficulty", json.dumps(got).lower())

    def test_naming_the_score_winner_leaves_decided_by(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = RESEARCH + "Model: agy-gemini\n"
        got = self._route(udir, text)
        base = self._route(udir, RESEARCH)
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in base["ranked"]])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertEqual(got["decided_by"], base["decided_by"])
        self.assertTrue(got["decided_by"].startswith("score"))

    def test_unranked_harness_keeps_order_and_the_skip(self):
        udir = self._snaps({"grok-build": 80, "cursor": 15, "agy-gemini": 80})
        text = CODE + "Harness: cursor\n"
        got = self._route(udir, text)
        base = self._route(udir, CODE)
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in base["ranked"]])
        self.assertNotIn("cursor", [r["harness"] for r in got["ranked"]])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertEqual(got["skipped"], base["skipped"])
        self.assertEqual(got["decided_by"], base["decided_by"])
        why = [w for h, w in got["skipped"] if h == "cursor"]
        self.assertEqual(why, [w for h, w in base["skipped"] if h == "cursor"])
        self.assertEqual(len(why), 1)
        self.assertIn("zone red", why[0])
        item = self._by(got)["cursor"]
        self.assertFalse(item["ranked"])
        self.assertEqual(item["codes"], self._by(base)["cursor"]["codes"])
        self.assertNotIn("score", item)
        self.assertNotIn("manual_score", json.dumps(got))

    def test_lan_skip_stays_the_lan_skip(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = "Placement: on the LAN\n" + CODE + "Model: agy-gemini\n"
        base_text = "Placement: on the LAN\n" + CODE
        got = self._route(udir, text)
        base = self._route(udir, base_text)
        self.assertEqual([r["harness"] for r in got["ranked"]], ["grok-build"])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertEqual(got["skipped"], base["skipped"])
        why = [w for h, w in got["skipped"] if h == "agy-gemini"]
        self.assertEqual(len(why), 1)
        self.assertIn("hard: LAN", why[0])
        self.assertNotIn("score", self._by(got)["agy-gemini"])

    def test_unknown_name_adds_no_row(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = CODE + "Harness: not-a-harness\n"
        got = self._route(udir, text)
        base = self._route(udir, CODE)
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in base["ranked"]])
        self.assertEqual(self._scores(got), self._scores(base))
        self.assertEqual(got["skipped"], base["skipped"])
        self.assertEqual(got["decided_by"], base["decided_by"])
        self.assertNotIn("not-a-harness", [r["harness"] for r in got["ranked"]])
        self.assertNotIn("not-a-harness", [item["harness"] for item in got["explanations"]])

    def test_ability_only_form_stays(self):
        udir = os.path.join(self.tmp, "gap")
        os.makedirs(udir)
        text = RESEARCH + "Model: grok-build\n"
        got = self._route(udir, text)
        base = self._route(udir, RESEARCH)
        self.assertEqual(got["basis"], "ability-only")
        self.assertEqual(base["basis"], "ability-only")
        self.assertEqual(got["ranked"][0]["harness"], "grok-build")
        self.assertEqual(self._scores(got), self._scores(base))
        for row in got["ranked"]:
            self.assertEqual(row["score"], round((row["A"] ** 0.6) * row["H"], 4))
            self.assertNotEqual(row["score"], round((row["A"] ** 0.6) * (row["U"] ** 0.4) * row["H"], 4))

    def test_lease_does_not_place_the_named_harness(self):
        udir = self._snaps({h: 80 for h in POOLS})
        self.assertTrue(D.lease_acquire("job-manual", "grok-build", now=self.now_ts)[0])
        text = TWO + "Effort: low\nHarness: cursor\n"
        got = self._route(udir, text, job="job-manual")
        self.assertEqual(got["ranked"], [])
        self.assertEqual(got["decided_by"], "hard: lease held -> no reroute")
        for item in got["explanations"]:
            self.assertFalse(item["ranked"])
            self.assertEqual(item["codes"], ["hard: lease held -> no reroute"])
            self.assertNotIn("effort_why", item)
            self.assertNotIn("score", item)


if __name__ == "__main__":
    unittest.main(verbosity=2)
