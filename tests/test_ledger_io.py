"""File ledger read interface. Temp DISPATCH_STATE only. No network.

Run: python3 -m unittest tests.test_ledger_io
"""
import os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.environ["DENSITYROUTER_CONFIG"] = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
sys.path.insert(0, ROOT)
import events as E
import ledger_io as L


class LedgerIO(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._prev = os.environ.get("DISPATCH_STATE")
        os.environ["DISPATCH_STATE"] = self.tmp

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("DISPATCH_STATE", None)
        else:
            os.environ["DISPATCH_STATE"] = self._prev
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_append_then_read_returns_the_same_actor_and_kind(self):
        directory = os.path.join(self.tmp, "events")
        self.assertEqual(L.read_events(directory), [])
        written = L.append("run-1", "note", actor="ada", summary="kept")
        self.assertEqual(os.path.realpath(E.events_dir()), os.path.realpath(directory))
        rows = L.read_events(directory)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor"], written["actor"])
        self.assertEqual(rows[0]["kind"], written["kind"])
        self.assertEqual(rows[0]["actor"], "ada")
        self.assertEqual(rows[0]["kind"], "note")
        second = L.append("run-2", "status", actor="beau", summary="next")
        again = L.read_events()
        self.assertEqual(
            [(row["actor"], row["kind"]) for row in again],
            [(written["actor"], written["kind"]), (second["actor"], second["kind"])],
        )

    def test_filters_keep_the_matching_actor_and_kind(self):
        L.append("run-a", "status", actor="duet", packet_sha12="abc123abc123")
        L.append("run-b", "handoff", actor="grokbot", packet_sha12="def456def456")
        by_run = L.read_events(run_id="run-a")
        self.assertEqual([(row["actor"], row["kind"]) for row in by_run], [("duet", "status")])
        by_sha = L.read_events(packet_sha12="def456def456")
        self.assertEqual([(row["actor"], row["kind"]) for row in by_sha], [("grokbot", "handoff")])

    def test_unknown_kind_does_not_write(self):
        kinds = set(E.KINDS)
        with self.assertRaises(ValueError):
            L.append("run-1", "ledger_io_kind", actor="ada")
        self.assertEqual(set(E.KINDS), kinds)
        self.assertEqual(L.read_events(), [])
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "events")))

    def test_bad_line_is_skipped(self):
        written = L.append("run-1", "note", actor="ada")
        path = os.path.join(self.tmp, "events", written["at"][:10] + ".jsonl")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("not-json\n")
        rows = L.read_events()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor"], "ada")
        self.assertEqual(rows[0]["kind"], "note")

    def test_module_has_no_database_client(self):
        with open(os.path.join(ROOT, "ledger_io.py"), encoding="utf-8") as handle:
            text = handle.read()
        for name in ("sqlite3", "psycopg", "asyncpg", "sqlalchemy"):
            self.assertNotIn(name, text)


if __name__ == "__main__":
    unittest.main()
