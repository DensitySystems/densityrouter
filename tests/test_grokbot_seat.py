"""code_edit does not rank grokbot. The relay seat is not a builder.

The capability map is left as it is. research may still rank grokbot.
cursor and agy-gemini stay on a code_edit ranking.

Stdlib unittest. No network and no real CLI.
Run: python3 -m unittest tests.test_grokbot_seat
"""
import os, sys, unittest
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import dispatcher as D

REASON = "relay seat is not a builder"
CODE = "Objective: fix the script.\n"
RESEARCH = "Objective: research the eval notes.\n"
REFACTOR = "Objective: repo-wide refactor of the modules.\n"
BROWSER = "Objective: check a website with the browser.\n"


class GrokbotSeat(unittest.TestCase):
    def setUp(self):
        self.cap = D.load(os.path.join(ROOT, "capability-map.json"))
        self.caps = D.load(os.path.join(ROOT, "caps.json"))

    def _names(self, result):
        return [row["harness"] for row in result["ranked"]]

    def _explanation(self, result, name):
        return next(item for item in result["explanations"] if item["harness"] == name)

    def test_code_edit_skips_grokbot_before_scoring(self):
        self.assertEqual(self.cap["grokbot"]["code_edit"], 0.9)
        result = D.route(CODE, self.cap, self.caps)
        self.assertEqual(result["task_type"], "code_edit")
        self.assertNotIn("grokbot", self._names(result))
        self.assertIn("cursor", self._names(result))
        self.assertIn("agy-gemini", self._names(result))
        self.assertEqual(dict(result["skipped"])["grokbot"], REASON)
        fact = self._explanation(result, "grokbot")
        self.assertFalse(fact["ranked"])
        self.assertEqual(fact["codes"], [REASON])
        for key in ("A", "U", "usage", "H", "score"):
            self.assertNotIn(key, fact)

    def test_research_may_include_grokbot(self):
        result = D.route(RESEARCH, self.cap, self.caps)
        self.assertEqual(result["task_type"], "research")
        self.assertIn("grokbot", self._names(result))
        self.assertNotIn("grokbot", [h for h, _why in result["skipped"]])
        fact = self._explanation(result, "grokbot")
        self.assertTrue(fact["ranked"])
        self.assertIn("score", fact)

    def test_refactor_and_browser_may_include_grokbot(self):
        for text, task in ((REFACTOR, "refactor"), (BROWSER, "browser")):
            result = D.route(text, self.cap, self.caps)
            self.assertEqual(result["task_type"], task)
            self.assertIn("grokbot", self._names(result))
            self.assertNotIn("grokbot", [h for h, _why in result["skipped"]])


if __name__ == "__main__":
    unittest.main()
