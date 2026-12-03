"""A stored effort word is sent on the argv only for the harnesses that accept it.
Run: python3 tests/test_effort_send.py
"""
import os, sys, unittest
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
import harness_call as HC

TEXT = "fix the code"
AGY_WORDS = ("low", "medium", "high", "xhigh", "max")
FORBIDDEN = ("--mode", "--force", "--yolo", "-f")


class EffortSendTests(unittest.TestCase):
    def _plain(self, harness):
        return HC.build_argv(harness, TEXT)

    def _effort_before_p(self, argv, word):
        """Fail if --effort sits between -p and the packet. -p consumes the next token."""
        p = argv.index("-p")
        e = argv.index("--effort")
        pkt = argv.index(TEXT)
        self.assertLess(e, p)
        self.assertLess(p, pkt)
        self.assertEqual(argv[e:e + 2], ["--effort", word])
        self.assertEqual(argv[p + 1], TEXT)
        self.assertNotIn("--effort", argv[p:pkt + 1])

    def test_no_effort_matches_today(self):
        grok = [HC.BINS["grok-build"], "-p", TEXT]
        agy = [HC.BINS["agy-gemini"], "-p", TEXT]
        cursor = [HC.BINS["cursor"], "-p", "--trust", "--output-format", "text", "--", TEXT]
        for harness, want in (("grok-build", grok), ("agy-gemini", agy), ("cursor", cursor)):
            self.assertEqual(self._plain(harness), want)
            self.assertEqual(HC.build_argv(harness, TEXT, None), want)
            self.assertEqual(HC.build_argv(harness, TEXT, ""), want)
            self.assertEqual(HC.build_argv(harness, TEXT, effort=None), want)
            self.assertNotIn("--effort", want)

    def test_grok_sends_any_nonempty_word_before_dash_p(self):
        plain = self._plain("grok-build")
        for word in AGY_WORDS + ("turbo", "HIGH"):
            argv = HC.build_argv("grok-build", TEXT, word)
            self.assertEqual(argv, [plain[0], "--effort", word] + plain[1:])
            self.assertNotEqual(argv, plain[:-1] + ["--effort", word, TEXT])
            self._effort_before_p(argv, word)
            self.assertIsNone(HC.forbidden(argv))
            for bad in FORBIDDEN:
                self.assertNotIn(bad, argv)

    def test_agy_sends_only_the_five_words(self):
        plain = self._plain("agy-gemini")
        for word in AGY_WORDS:
            argv = HC.build_argv("agy-gemini", TEXT, word)
            self.assertEqual(argv, [plain[0], "--effort", word] + plain[1:])
            self.assertNotEqual(argv, plain[:-1] + ["--effort", word, TEXT])
            self._effort_before_p(argv, word)
            self.assertIsNone(HC.forbidden(argv))
            for bad in FORBIDDEN:
                self.assertNotIn(bad, argv)
        for word in ("turbo", "HIGH", "none", "auto", " ", "maxx"):
            self.assertEqual(HC.build_argv("agy-gemini", TEXT, word), plain)
            self.assertNotIn("--effort", HC.build_argv("agy-gemini", TEXT, word))

    def test_cursor_never_sends_effort(self):
        plain = self._plain("cursor")
        for word in AGY_WORDS + ("turbo", "HIGH", ""):
            argv = HC.build_argv("cursor", TEXT, word)
            self.assertEqual(argv, plain)
            self.assertNotIn("--effort", argv)
            self.assertNotIn(word, argv) if word else None
            for bad in FORBIDDEN:
                self.assertNotIn(bad, argv)
        self.assertIsNone(HC.forbidden(HC.build_argv("cursor", TEXT, "high")))

    def test_non_string_effort_is_ignored(self):
        for harness in ("grok-build", "agy-gemini", "cursor"):
            plain = self._plain(harness)
            self.assertEqual(HC.build_argv(harness, TEXT, 1), plain)
            self.assertEqual(HC.build_argv(harness, TEXT, ["high"]), plain)


if __name__ == "__main__":
    unittest.main(verbosity=2)
