"""Packet markdown from a scoreboard row. Stdlib unittest. Synthetic rows only.

build_packet writes the file and does not run live.py. The body has no interpreter
line. packet_run returns the Run token and ignores a live.py line if one is added.
A fake token in the row stays out of the text. A missing run id is run- plus 16 hex.
"""
import ast, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
import os as _os
_os.environ.setdefault("DENSITYROUTER_CONFIG", _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "test.config"))
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import dispatcher as D
import packet


FAKE = "ntn_fakeTokenValue123456"
BEARER = "Bearer super-secret-value"
FILE_SECRET = "notion-file-secret-value-zzzz"


def _row(**extra):
    row = {
        "ID": "ROW-SYN",
        "Task": "Sketch the packet writer",
        "Status": "Ready",
        "Claimed by": "",
        "Last update": "2026-03-01T12:00:00Z",
        "Repo": "DensitySystems/densityrouter",
        "page id": "page-syn",
    }
    row.update(extra)
    return row


class PacketBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "PACKET-SYN.md")
        self._token = packet._read_env_token
        packet._read_env_token = lambda path=None: ""

    def tearDown(self):
        packet._read_env_token = self._token
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip_run_token_ignores_live_line(self):
        out = packet.build_packet(_row(Run="run-syn-1"), self.path)
        with open(self.path, encoding="utf-8") as handle:
            saved = handle.read()
        self.assertEqual(saved, out["text"])
        self.assertEqual(out["run"], "run-syn-1")
        self.assertEqual(out["path"], self.path)
        self.assertNotIn("command", out)
        self.assertNotIn("live.py", out["text"])
        work = packet.work_in()
        self.assertEqual(out["text"], "Objective: Sketch the packet writer\nRepo: DensitySystems/densityrouter\nRun: run-syn-1\nWork in: %s\n" % work)
        self.assertEqual(D.packet_run(out["text"]), "run-syn-1")
        self.assertEqual(D.packet_run(saved), out["run"])
        self.assertNotEqual(D.packet_run(out["text"]), "other-token")
        poisoned = out["text"] + "python3 live.py %s --run other-token\n" % self.path
        self.assertEqual(D.packet_run(poisoned), "run-syn-1")
        self.assertIsNone(D.packet_run("Objective: use Run: hidden and Harness: cursor.\n"))
        self.assertEqual(D.packet_run("1. **Run:** abc\n"), "abc")
        with open(os.path.join(ROOT, "packet.py"), encoding="utf-8") as handle:
            src = handle.read()
        tree = ast.parse(src)
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append((node.module or "").split(".")[0])
        self.assertNotIn("live", imported)
        self.assertNotIn("subprocess", imported)
        names = [node.id for node in ast.walk(tree) if isinstance(node, ast.Name)]
        self.assertNotIn("DISPATCH_LIVE", names)
        spawned = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        self.assertFalse(any(isinstance(call.func, ast.Attribute) and call.func.attr in ("Popen", "run", "system") for call in spawned))

    def test_run_id_when_run_is_absent(self):
        out = packet.build_packet(_row(**{"Run ID": "run-from-id"}), self.path)
        self.assertEqual(out["run"], "run-from-id")
        self.assertEqual(D.packet_run(out["text"]), "run-from-id")
        self.assertIn("Run: run-from-id\n", out["text"])
        self.assertNotIn("live.py", out["text"])

    def test_fake_token_is_absent_from_packet_and_command(self):
        packet._read_env_token = lambda path=None: FILE_SECRET
        task = "ship %s now %s and %s" % (FAKE, BEARER, FILE_SECRET)
        out = packet.build_packet(_row(Task=task, Repo="org/%s" % FAKE, Run="run-clean"), self.path)
        blob = out["text"]
        self.assertNotIn(FAKE, blob)
        self.assertNotIn("ntn_", blob)
        self.assertNotIn("Bearer", blob)
        self.assertNotIn("super-secret-value", blob)
        self.assertNotIn(FILE_SECRET, blob)
        self.assertIn("Objective:", out["text"])
        self.assertEqual(out["run"], "run-clean")
        self.assertEqual(D.packet_run(out["text"]), "run-clean")


    def test_cli_fake_row_writes_acceptance_work_in_and_no_key(self):
        packet._read_env_token = lambda path=None: FILE_SECRET
        row = _row(**{
            "Run ID": "run-fake-1",
            "Task": "ship %s now" % FAKE,
            "Acceptance criteria": "the line is present %s" % FILE_SECRET,
            "Harness": "grok-build",
        })
        original = getattr(packet, "find_row")
        def fake_find(run_id):
            self.assertEqual(run_id, "run-fake-1")
            return row
        packet.find_row = fake_find
        dest = os.path.join(self.tmp, "PACKET-FAKE.md")
        try:
            rc = packet.main(["--run", "run-fake-1", "--out", dest])
        finally:
            packet.find_row = original
        self.assertEqual(rc, 0)
        with open(dest, encoding="utf-8") as handle:
            saved = handle.read()
        self.assertIn("Objective: ship now", saved)
        self.assertIn("Acceptance: the line is present", saved)
        self.assertIn("Harness: grok-build", saved)
        self.assertIn("Work in: %s" % packet.work_in(), saved)
        self.assertIn("Run: run-fake-1", saved)
        self.assertEqual(D.packet_run(saved), "run-fake-1")
        self.assertNotIn(FAKE, saved)
        self.assertNotIn("ntn_", saved)
        self.assertNotIn(FILE_SECRET, saved)
        self.assertNotIn("super-secret-value", saved)
        self.assertNotIn("live.py", saved)

    def test_missing_run_mints_run_plus_16_hex(self):
        out = packet.build_packet(_row(), self.path)
        self.assertRegex(out["run"], r"^run-[0-9a-f]{16}$")
        self.assertIn("Run: %s\n" % out["run"], out["text"])
        self.assertEqual(D.packet_run(out["text"]), out["run"])
        self.assertNotIn("live.py", out["text"])


if __name__ == "__main__":
    unittest.main()
