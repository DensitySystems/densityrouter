"""Effort word on a ranked harness. It does not change the score or the argv.
Run: python3 tests/test_effort_select.py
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
POOLS = ("grok-build", "cursor", "agy-gemini")
CODE = "Objective: fix the code.\n"
TWO = "Objective: fix a.py and b.py.\n"
REFACTOR = "Objective: Refactor the repo-wide helpers.\n"
RESEARCH = "Objective: Research the eval notes.\n"
BOTH = TWO + "Gates: keep the public API.\n"
NEG_BOUND = TWO + "4. Boundaries: no router, switch, or firewall writes. No LAN changes.\n"
KEEP = RESEARCH + "Boundaries: keep the citations.\n"
EFFORT_KEYS = ("effort", "effort_why", "effort_requested", "effort_from")


def _sha_caps():
    h = hashlib.sha256()
    with open(os.path.join(ROOT, "caps.json"), "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class EffortFactTests(unittest.TestCase):
    def test_two_paths_are_multi_site(self):
        self.assertEqual(D.effort_facts(TWO), {"multi-site"})
        self.assertEqual(D.effort_word(D.effort_facts(TWO)), "medium")

    def test_one_path_is_not(self):
        text = "Objective: fix a.py.\n"
        self.assertEqual(D.path_keys(D.effort_scope(text)), ["a.py"])
        self.assertNotIn("multi-site", D.effort_facts(text))

    def test_repeated_path_is_one_key(self):
        text = "Fix a.py and a.py."
        self.assertEqual(D.path_keys(D.effort_scope(text)), ["a.py"])
        self.assertNotIn("multi-site", D.effort_facts(text))

    def test_case_folds_to_one_key(self):
        text = "Fix A.py and a.py."
        self.assertEqual(D.path_keys(D.effort_scope(text)), ["a.py"])
        self.assertNotIn("multi-site", D.effort_facts(text))

    def test_tilde_path_is_one_key(self):
        text = "Read ~/scratch/router-build/e2e/dispatcher/README.md and reply"
        self.assertEqual(len(D.path_keys(D.effort_scope(text))), 1)
        self.assertNotIn("multi-site", D.effort_facts(text))

    def test_two_backticks_are_two_keys(self):
        text = "see `src/a.py` and `src/b.py`"
        self.assertEqual(D.path_keys(D.effort_scope(text)), ["src/a.py", "src/b.py"])
        self.assertIn("multi-site", D.effort_facts(text))

    def test_one_backtick_with_two_names_is_one_key(self):
        text = "see `a.py and b.py`"
        self.assertEqual(len(D.path_keys(D.effort_scope(text))), 1)
        self.assertNotIn("multi-site", D.effort_facts(text))

    def test_version_tokens_are_not_paths(self):
        self.assertEqual(D.path_keys(D.effort_scope("v0.2 and A^0.6")), [])
        self.assertEqual(D.effort_facts("v0.2 and A^0.6"), set())

    def test_negated_second_path_is_dropped(self):
        text = "Fix a.py. Do not edit b.py."
        self.assertEqual(D.path_keys(D.effort_scope(text)), ["a.py"])
        self.assertNotIn("multi-site", D.effort_facts(text))

    def test_paths_in_boundaries_are_not_sites(self):
        text = "Objective: fix the code.\nBoundaries: keep a.py and b.py.\n"
        self.assertNotIn("multi-site", D.effort_facts(text))
        self.assertEqual(D.effort_facts(text), {"constrained"})

    def test_negative_boundaries_are_not_constrained(self):
        self.assertNotIn("constrained", D.effort_facts(NEG_BOUND))
        self.assertEqual(D.effort_facts(NEG_BOUND), {"multi-site"})

    def test_positive_gates_are_constrained(self):
        self.assertEqual(D.effort_facts("Gates: keep the public API.\n"), {"constrained"})

    def test_heading_word_alone_is_not_positive(self):
        self.assertEqual(D.effort_facts("Boundaries:\n"), set())
        self.assertEqual(D.effort_facts("Boundaries: a.py\n"), set())

    def test_inline_boundaries_on_the_objective_is_not_constrained(self):
        text = "Objective: fix a.py. Boundaries: keep the API.\n"
        self.assertNotIn("constrained", D.effort_facts(text))
        self.assertEqual(D.effort_word(D.effort_facts(text)), None)

    def test_both_facts_are_high(self):
        self.assertEqual(D.effort_facts(BOTH), {"multi-site", "constrained"})
        self.assertEqual(D.effort_word(D.effort_facts(BOTH)), "high")

    def test_refactor_sentence_has_no_facts(self):
        self.assertEqual(D.effort_facts(REFACTOR), set())
        self.assertEqual(D.effort_word(D.effort_facts(REFACTOR)), None)

    def test_two_positive_sections_are_one_fact(self):
        text = "Objective: fix the code.\nBoundaries: keep the citations.\nGates: keep the public API.\n"
        self.assertEqual(D.effort_facts(text), {"constrained"})
        self.assertEqual(D.effort_word(D.effort_facts(text)), "medium")


class EffortSelectTests(unittest.TestCase):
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
        self.templates = {h: HC.build_argv(h, TWO) for h in D.FALLBACK}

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

    def _same_score(self, udir, text, control, effort=None):
        got = self._route(udir, text, effort=effort)
        base = self._route(udir, control, effort=effort)
        self.assertEqual(got["task_type"], base["task_type"])
        self.assertEqual(got["decided_by"], base["decided_by"])
        self.assertEqual([r["harness"] for r in got["ranked"]], [r["harness"] for r in base["ranked"]])
        self.assertEqual([r["score"] for r in got["ranked"]], [r["score"] for r in base["ranked"]])
        return got

    def _by(self, result):
        return {item["harness"]: item for item in result["explanations"]}

    def _row(self, result, harness):
        return next(r for r in result["ranked"] if r["harness"] == harness)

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

    def _assert_bare(self, item):
        for key in EFFORT_KEYS:
            self.assertNotIn(key, item)

    def _pairs_match(self, result):
        found = self._by(result)
        for row in result["ranked"]:
            item = found[row["harness"]]
            for key in EFFORT_KEYS:
                self.assertEqual(row.get(key), item.get(key), row["harness"] + " " + key)

    def test_no_facts_add_no_keys(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._same_score(udir, CODE, "Objective: fix the script.\n")
        self.assertEqual(result["ranked"][0]["harness"], "claude-code")
        self.assertEqual(result["task_type"], "code_edit")
        metered = [row["harness"] for row in result["ranked"] if row["harness"] in ("grok-build", "cursor", "agy-gemini")]
        self.assertEqual(metered[0], "grok-build")
        for item in result["explanations"]:
            self._assert_bare(item)
        refactor = self._route(udir, REFACTOR)
        self.assertEqual(refactor["task_type"], "refactor")
        self.assertEqual(refactor["ranked"][0]["harness"], "claude-code")
        ref_metered = [row["harness"] for row in refactor["ranked"] if row["harness"] in ("grok-build", "cursor", "agy-gemini")]
        self.assertEqual(ref_metered[0], "cursor")
        for item in refactor["explanations"]:
            self._assert_bare(item)

    def test_multi_site_stores_medium_on_every_ranked(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._same_score(udir, TWO, CODE)
        self.assertEqual(result["task_type"], "code_edit")
        self._pairs_match(result)
        for row in result["ranked"]:
            self._assert_kept(row, "medium", "multi-site")

    def test_constrained_stores_medium_and_keeps_research(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._same_score(udir, KEEP, RESEARCH)
        self.assertEqual(result["task_type"], "research")
        self.assertEqual(result["ranked"][0]["harness"], "agy-gemini")
        self._pairs_match(result)
        for row in result["ranked"]:
            self._assert_kept(row, "medium", "constrained")

    def test_both_facts_store_high(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._same_score(udir, BOTH, CODE)
        self.assertEqual(result["task_type"], "code_edit")
        for row in result["ranked"]:
            self._assert_kept(row, "high", "multi-site+constrained")

    def test_negative_boundaries_do_not_raise_the_word(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._same_score(udir, NEG_BOUND, TWO)
        for row in result["ranked"]:
            self._assert_kept(row, "medium", "multi-site")

    def test_caller_word_beats_a_higher_auto_word(self):
        udir = self._snaps({h: 80 for h in POOLS})
        effort = {"grok-build": "low"}
        result = self._same_score(udir, TWO, CODE, effort=effort)
        self._assert_kept(self._row(result, "grok-build"), "low", "stored")
        for h in ("cursor", "agy-gemini"):
            self._assert_kept(self._row(result, h), "medium", "multi-site")
        self._pairs_match(result)

    def test_stored_max_on_yellow_is_clipped(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 80})
        result = self._same_score(udir, TWO, CODE, effort={"cursor": "max"})
        cursor = self._row(result, "cursor")
        self.assertEqual(cursor["ceiling"], "yellow")
        self._assert_clip(cursor, "yellow", "max", "stored")
        for h in ("grok-build", "agy-gemini"):
            self._assert_kept(self._row(result, h), "medium", "multi-site")
        self._pairs_match(result)

    def test_stored_max_on_green_is_kept(self):
        udir = self._snaps({h: 80 for h in POOLS})
        result = self._route(udir, CODE, effort={"grok-build": "max"})
        self._assert_kept(self._row(result, "grok-build"), "max", "stored")
        for h in ("cursor", "agy-gemini"):
            self._assert_bare(self._row(result, h))
        self._pairs_match(result)

    def test_auto_medium_on_orange_is_clipped(self):
        udir = self._snaps({"grok-build": 80, "cursor": 80, "agy-gemini": 30})
        result = self._same_score(udir, TWO, CODE)
        agy = self._row(result, "agy-gemini")
        self.assertEqual(agy["ceiling"], "orange")
        self._assert_clip(agy, "orange", "medium", "multi-site")
        for h in ("grok-build", "cursor"):
            self._assert_kept(self._row(result, h), "medium", "multi-site")
        self._pairs_match(result)

    def test_red_waste_keeps_the_word(self):
        udir = self._snaps(
            {"grok-build": 80, "cursor": 15, "agy-gemini": 80},
            burn=0,
            reset_for={"cursor": self.now},
        )
        self.assertTrue(D.waste_active("cursor", udir, self.now_ts))
        result = self._same_score(udir, TWO, CODE)
        order = [r["harness"] for r in result["ranked"]]
        self.assertEqual(order, ["grok-build", "claude-code", "agy-gemini", "cursor"])
        self.assertEqual([h for h in order if h in ("grok-build", "cursor", "agy-gemini")], ["grok-build", "agy-gemini", "cursor"])
        cursor = self._row(result, "cursor")
        self.assertEqual(cursor["zone"], "red")
        self.assertNotIn("ceiling", cursor)
        for row in result["ranked"]:
            self._assert_kept(row, "medium", "multi-site")

    def test_lease_adds_no_effort_why(self):
        udir = self._snaps({h: 80 for h in POOLS})
        self.assertTrue(D.lease_acquire("job-effort", "grok-build", now=self.now_ts)[0])
        result = self._route(udir, TWO, job="job-effort")
        self.assertEqual(result["ranked"], [])
        self.assertEqual(result["decided_by"], "hard: lease held -> no reroute")
        for item in result["explanations"]:
            self.assertNotIn("effort_why", item)

    def test_lan_sets_the_word_only_on_the_ranked_harness(self):
        udir = self._snaps({h: 80 for h in POOLS})
        text = "Placement: on the LAN\n" + TWO
        result = self._route(udir, text)
        self.assertEqual([r["harness"] for r in result["ranked"]], ["grok-build"])
        self._assert_kept(self._row(result, "grok-build"), "medium", "multi-site")
        found = self._by(result)
        for h in ("cursor", "agy-gemini"):
            self.assertFalse(found[h]["ranked"])
            self._assert_bare(found[h])

    def test_argv_unchanged_with_medium_high_and_clipped(self):
        udir = self._snaps({"grok-build": 80, "cursor": 50, "agy-gemini": 80})
        self._route(udir, TWO)
        self._route(udir, BOTH)
        self._route(udir, TWO, effort={"cursor": "max"})
        for h, argv in self.templates.items():
            again = HC.build_argv(h, TWO)
            self.assertEqual(again, argv)
            self.assertNotIn("--effort", again)
            for word in ("medium", "high", "max", "low", "xhigh"):
                self.assertNotIn(word, again)

    def test_route_choose_prints_the_effort_keys(self):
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
            f.write(TWO)
        env = os.environ.copy()
        env["DENSITYROUTER_CONFIG"] = os.path.join(ROOT, "tests", "fixtures", "test.config")
        env["DISPATCH_STATE"] = self.tmp
        env["DISPATCH_KILL"] = D.KILL
        real_run = self._subprocess_run
        proc = real_run(
            [sys.executable, os.path.join(ROOT, "dispatcher.py"), "route-choose", packet, "--usage-dir", udir],
            cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        printed = json.loads(proc.stdout[proc.stdout.index("{"):])
        direct = D.route(TWO, self.cap, self.caps, udir=udir, now=when.timestamp())
        self.assertEqual(printed["explanations"], direct["explanations"])
        for item in printed["explanations"]:
            if item["harness"] == "grokbot":
                self.assertFalse(item["ranked"])
                self.assertNotIn("effort", item)
                self.assertEqual(item["codes"], ["relay seat is not a builder"])
                continue
            self.assertEqual(item["effort"], "medium")
            self.assertEqual(item["effort_why"], "multi-site")

    def test_caps_json_unchanged(self):
        self.assertTrue(_sha_caps().startswith(CAPS_SHA_PREFIX))
        self.assertIs(D.C.policy()["effort_sent"], True)
        self.assertNotIn("model@effort", "".join(D.FALLBACK))

    def test_no_difficulty_or_judge_keys(self):
        udir = self._snaps({h: 80 for h in POOLS})
        blob = json.dumps(self._route(udir, BOTH))
        for word in ("difficulty", "bpb", "kolmogorov", "jev"):
            self.assertNotIn(word, blob)


if __name__ == "__main__":
    unittest.main(verbosity=2)
