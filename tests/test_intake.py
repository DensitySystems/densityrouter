"""Intake snapshots onto the event chain. Temp DISPATCH_STATE only. No network.
Run: python3 -m unittest tests.test_intake
"""
import json, os, shutil, sys, tempfile, unittest
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
INTAKE = os.path.join(HERE, "fixtures", "intake")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
_prev_state = os.environ.get("DISPATCH_STATE")
_boot_state = tempfile.mkdtemp(prefix="intake-import-")
os.environ["DISPATCH_STATE"] = _boot_state
sys.path.insert(0, ROOT)
import events
import intake
if _prev_state is None:
    os.environ.pop("DISPATCH_STATE", None)
else:
    os.environ["DISPATCH_STATE"] = _prev_state
shutil.rmtree(_boot_state, ignore_errors=True)


def _load(name):
    with open(os.path.join(INTAKE, name), encoding="utf-8") as handle:
        return json.load(handle)


def _write(path, data):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


class IntakeSnapshots(unittest.TestCase):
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

    def _stage(self):
        folder = os.path.join(self.tmp, "snaps")
        os.makedirs(folder)
        for name in sorted(os.listdir(INTAKE)):
            if name.endswith(".json"):
                shutil.copy(os.path.join(INTAKE, name), os.path.join(folder, name))
        return folder

    def _chain_count(self):
        directory = os.path.join(self.tmp, "events")
        count = 0
        if not os.path.isdir(directory):
            return 0
        for name in os.listdir(directory):
            if not name.endswith(".jsonl"):
                continue
            with open(os.path.join(directory, name), encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        count += 1
        return count

    def test_one_pass_emits_expected_kinds_in_filename_order(self):
        names = sorted(name for name in os.listdir(INTAKE) if name.endswith(".json"))
        self.assertEqual(names, [
            "01-row-a.json",
            "02-row-b.json",
            "03-row-c.json",
            "04-row-d.json",
            "05-note-a.json",
        ])
        row_a = _load("01-row-a.json")
        row_b = _load("02-row-b.json")
        row_c = _load("03-row-c.json")
        row_d = _load("04-row-d.json")
        note = _load("05-note-a.json")
        status_kind = "status" if "status" in events.KINDS else "heartbeat"
        note_kind = "note" if "note" in events.KINDS else "heartbeat"
        emitted = intake.ingest(self._stage())
        self.assertEqual([row["kind"] for row in emitted], [
            "handoff", status_kind, "claim", "block", "done", note_kind,
        ])
        ready, progress, claim, blocked, done, noted = emitted
        self.assertEqual(ready["task"], row_a["ID"] + " " + row_a["page id"])
        self.assertEqual(ready["status"], "Ready")
        self.assertEqual(ready["actor"], "")
        self.assertEqual(ready["repo"], row_a["Repo"])
        self.assertEqual(ready["commit"], "")
        self.assertEqual(ready["summary"], row_a["Task"])
        self.assertEqual(progress["task"], row_b["ID"] + " " + row_b["page id"])
        self.assertIn(row_b["ID"], progress["task"])
        self.assertIn(row_b["page id"], progress["task"])
        self.assertEqual(progress["status"], row_b["Status"])
        self.assertEqual(progress["actor"], row_b["Claimed by"])
        self.assertEqual(progress["summary"], row_b["Task"])
        self.assertEqual(progress["repo"], row_b["Repo"])
        self.assertEqual(progress["commit"], "")
        self.assertEqual(claim["task"], progress["task"])
        self.assertEqual(claim["status"], row_b["Status"])
        self.assertEqual(claim["actor"], row_b["Claimed by"])
        self.assertEqual(claim["run_id"], progress["run_id"])
        self.assertEqual(claim["repo"], row_b["Repo"])
        self.assertEqual(claim["commit"], "")
        self.assertEqual(claim["summary"], row_b["Task"])
        self.assertEqual(blocked["task"], row_c["ID"] + " " + row_c["page id"])
        self.assertEqual(blocked["status"], "Blocked")
        self.assertEqual(blocked["actor"], "")
        self.assertEqual(blocked["summary"], row_c["Task"])
        self.assertEqual(blocked["repo"], row_c["Repo"])
        self.assertEqual(blocked["commit"], "")
        self.assertEqual(done["task"], row_d["ID"] + " " + row_d["page id"])
        self.assertEqual(done["status"], "Done")
        self.assertEqual(done["actor"], "")
        self.assertEqual(done["summary"], row_d["Task"])
        self.assertEqual(done["repo"], row_d["Repo"])
        self.assertEqual(done["commit"], "")
        self.assertEqual(noted["task"], note["related row"] + " " + note["page id"])
        self.assertIn(note["related row"], noted["task"])
        self.assertIn(note["page id"], noted["task"])
        self.assertEqual(noted["status"], note["Status"])
        self.assertEqual(noted["actor"], note["From"])
        self.assertEqual(noted["summary"], note["Note"])
        self.assertEqual(noted["repo"], "")
        self.assertEqual(noted["commit"], "")
        self.assertEqual(noted["run_id"], ready["run_id"])
        self.assertNotEqual(progress["run_id"], ready["run_id"])
        self.assertRegex(ready["run_id"], r"^run-[0-9a-f]{16}$")
        self.assertTrue(events.verify_chain())
        self.assertEqual(self._chain_count(), len(emitted))

    def test_second_pass_appends_nothing(self):
        folder = self._stage()
        first = intake.ingest(folder)
        self.assertGreater(len(first), 0)
        count = self._chain_count()
        second = intake.ingest(folder)
        self.assertEqual(second, [])
        self.assertEqual(self._chain_count(), count)
        self.assertTrue(events.verify_chain())

    def test_edit_time_bump_same_status_and_claimant_appends_nothing(self):
        folder = self._stage()
        first = intake.ingest(folder)
        self.assertGreater(len(first), 0)
        count = self._chain_count()
        for name, stamp in (
            ("01-row-a.json", "2026-04-01T12:00:00Z"),
            ("02-row-b.json", "2026-04-02T12:00:00Z"),
        ):
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            data["edit time"] = stamp
            _write(path, data)
        bumped = intake.ingest(folder)
        self.assertEqual(bumped, [])
        self.assertEqual(self._chain_count(), count)
        again = intake.ingest(folder)
        self.assertEqual(again, [])
        self.assertEqual(self._chain_count(), count)
        self.assertTrue(events.verify_chain())

    def test_ready_to_blocked_appends_one_block_and_keeps_run_id(self):
        folder = self._stage()
        first = intake.ingest(folder)
        ready = [row for row in first if row["task"] == "ROW-A page-a" and row["kind"] == "handoff"]
        self.assertEqual(len(ready), 1)
        run_id = ready[0]["run_id"]
        count = self._chain_count()
        path = os.path.join(folder, "01-row-a.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(data["Status"], "Ready")
        data["Status"] = "Blocked"
        data["edit time"] = "2026-04-01T18:00:00Z"
        _write(path, data)
        emitted = intake.ingest(folder)
        self.assertEqual(len(emitted), 1)
        block = emitted[0]
        self.assertEqual(block["kind"], "block")
        self.assertEqual(block["status"], "Blocked")
        self.assertEqual(block["task"], "ROW-A page-a")
        self.assertEqual(block["actor"], "")
        self.assertEqual(block["run_id"], run_id)
        self.assertEqual(block["commit"], "")
        self.assertEqual(self._chain_count(), count + 1)
        self.assertEqual(intake.ingest(folder), [])
        self.assertTrue(events.verify_chain())


if __name__ == "__main__":
    unittest.main(verbosity=2)
