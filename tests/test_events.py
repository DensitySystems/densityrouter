"""Event chain. Temp DISPATCH_STATE only. No network.
Run: python3 -m unittest tests.test_events
"""
import gzip, hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
sys.path.insert(0, ROOT)
import events as E

ORDER = (
    "v", "id", "at", "run_id", "task", "parent_id", "actor", "kind",
    "status", "harness", "effort", "packet_sha12", "repo", "commit",
    "summary", "tokens", "cost", "prev", "hash",
)
GENESIS = "0" * 64


def canon_hash(row):
    body = {key: row[key] for key in ORDER if key != "hash"}
    blob = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class EventChain(unittest.TestCase):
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

    def _env(self):
        env = os.environ.copy()
        env["DISPATCH_STATE"] = self.tmp
        env["DENSITYROUTER_CONFIG"] = FIXTURE
        env["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
        return env

    def _run(self, *args, env=None):
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, "events.py"), *args],
            cwd=ROOT,
            env=env or self._env(),
            capture_output=True,
            text=True,
        )

    def _paths(self):
        directory = os.path.join(self.tmp, "events")
        if not os.path.isdir(directory):
            return []
        names = [name for name in os.listdir(directory) if name.endswith(".jsonl")]
        names.sort()
        return [os.path.join(directory, name) for name in names]

    def _rows(self):
        found = []
        for path in self._paths():
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        found.append(json.loads(line))
        return found

    def _emit(self, kind, **fields):
        args = ["emit", "--run", fields.get("run_id", "run-1"), "--kind", kind]
        for flag, key in (
            ("--actor", "actor"), ("--task", "task"), ("--status", "status"),
            ("--repo", "repo"), ("--commit", "commit"), ("--summary", "summary"),
            ("--harness", "harness"), ("--effort", "effort"),
            ("--packet-sha12", "packet_sha12"), ("--parent-id", "parent_id"),
            ("--tokens", "tokens"), ("--cost", "cost"),
        ):
            if key in fields:
                args.extend([flag, str(fields[key])])
        result = self._run(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(result.stdout, lines[0] + "\n")
        matched = [row for row in self._rows() if row["id"] == lines[0]]
        self.assertEqual(len(matched), 1)
        return matched[0]

    def _assert_chain(self, rows):
        prev = GENESIS
        seen = set()
        for row in rows:
            self.assertEqual(list(row), list(ORDER))
            self.assertEqual(row["prev"], prev)
            self.assertEqual(row["hash"], canon_hash(row))
            self.assertEqual(row["v"], 1)
            self.assertIsNone(row["tokens"])
            self.assertIsNone(row["cost"])
            self.assertNotIn(row["id"], seen)
            seen.add(row["id"])
            prev = row["hash"]

    def test_append_writes_an_ordered_line(self):
        self.assertEqual(E.KEYS, ORDER)
        empty = self._run("verify")
        self.assertEqual(empty.returncode, 0)
        self.assertEqual(empty.stdout, "")
        self.assertEqual(empty.stderr, "")
        row = self._emit(
            "dispatch",
            actor="maker",
            task="AGENT-43",
            status="ok",
            repo="DensitySystems/densityrouter",
            commit="313b465",
            summary="café log",
        )
        self.assertEqual(row["run_id"], "run-1")
        self.assertEqual(row["task"], "AGENT-43")
        self.assertEqual(row["actor"], "maker")
        self.assertEqual(row["kind"], "dispatch")
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["repo"], "DensitySystems/densityrouter")
        self.assertEqual(row["commit"], "313b465")
        self.assertEqual(row["summary"], "café log")
        self.assertEqual(row["parent_id"], "")
        self.assertEqual(row["harness"], "")
        self.assertEqual(row["effort"], "")
        self.assertEqual(row["packet_sha12"], "")
        self.assertEqual(row["prev"], GENESIS)
        self.assertRegex(row["at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
        self.assertRegex(row["id"], r"^\d{8}T\d{12}Z-[0-9a-f]{8}$")
        path = self._paths()[0]
        with open(path, encoding="utf-8") as handle:
            raw = handle.read()
        self.assertIn("café", raw)
        self.assertNotIn("\\u00e9", raw)
        self.assertTrue(raw.endswith("\n"))
        self.assertEqual(raw.count("\n"), 1)
        places = [raw.index('"%s"' % key) for key in ORDER]
        self.assertEqual(places, sorted(places))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        nxt = self._emit("done", summary="next")
        self.assertEqual(nxt["prev"], row["hash"])
        self.assertNotEqual(nxt["id"], row["id"])
        self.assertGreaterEqual(nxt["id"][:22], row["id"][:22])
        self._assert_chain(self._rows())
        self.assertEqual(self._run("verify").returncode, 0)
        self.assertEqual(self._run("verify", "--day", row["at"][:10]).returncode, 0)

    def test_cross_day_chain_and_genesis(self):
        first = self._emit("start", summary="day one")
        self.assertEqual(first["prev"], GENESIS)
        self.assertEqual(len(first["prev"]), 64)
        directory = os.path.join(self.tmp, "events")
        current = [name for name in os.listdir(directory) if name.endswith(".jsonl")]
        self.assertEqual(len(current), 1)
        os.rename(os.path.join(directory, current[0]), os.path.join(directory, "2020-01-02.jsonl"))
        second = self._emit("commit", summary="day two")
        third = self._emit("done", summary="day two again")
        self.assertEqual(second["prev"], first["hash"])
        self.assertEqual(third["prev"], second["hash"])
        self.assertNotEqual(second["at"][:10], "2020-01-02")
        self.assertEqual(third["at"][:10], second["at"][:10])
        names = sorted(name for name in os.listdir(directory) if name.endswith(".jsonl"))
        self.assertEqual(names, ["2020-01-02.jsonl", second["at"][:10] + ".jsonl"])
        self._assert_chain(self._rows())
        self.assertEqual(self._run("verify").returncode, 0)
        self.assertEqual(self._run("verify", "--day", "2020-01-02").returncode, 0)
        checked = self._run("verify", "--day", second["at"][:10])
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_verify_catches_an_edited_line_and_a_broken_link(self):
        row = self._emit("start", summary="clean")
        path = self._paths()[0]
        with open(path, encoding="utf-8") as handle:
            item = json.loads(handle.read())
        item["summary"] = "changed"
        edited = json.dumps({key: item[key] for key in ORDER}, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(edited)
        failed = self._run("verify")
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn("changed", failed.stdout)
        self.assertNotIn("changed", failed.stderr)
        day_failed = self._run("verify", "--day", row["at"][:10])
        self.assertNotEqual(day_failed.returncode, 0)
        self.assertNotIn("changed", day_failed.stdout + day_failed.stderr)

        os.remove(path)
        first = self._emit("handoff", summary="kept")
        directory = os.path.join(self.tmp, "events")
        current = [name for name in os.listdir(directory) if name.endswith(".jsonl")]
        os.rename(os.path.join(directory, current[0]), os.path.join(directory, "2020-01-03.jsonl"))
        second = self._emit("claim", summary="linked")
        today = second["at"][:10]
        today_path = os.path.join(directory, today + ".jsonl")
        with open(today_path, encoding="utf-8") as handle:
            linked = json.loads(handle.read())
        linked["prev"] = GENESIS
        linked["hash"] = canon_hash(linked)
        with open(today_path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({key: linked[key] for key in ORDER}, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.assertNotEqual(linked["hash"], first["hash"])
        self.assertNotEqual(self._run("verify", "--day", today).returncode, 0)
        self.assertNotEqual(self._run("verify").returncode, 0)
        self.assertEqual(self._run("verify", "--day", "2020-01-03").returncode, 0)

    def test_concurrent_writers_keep_one_chain(self):
        procs = []
        for index in range(8):
            procs.append(subprocess.Popen(
                [
                    sys.executable, os.path.join(ROOT, "events.py"),
                    "emit", "--run", "run-c", "--kind", "heartbeat",
                    "--actor", "w%s" % index, "--summary", "n%s" % index,
                ],
                cwd=ROOT,
                env=self._env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ))
        ids = []
        for proc in procs:
            out, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(err, "")
            self.assertEqual(out, out.strip() + "\n")
            ids.append(out.strip())
        self.assertEqual(len(set(ids)), 8)
        rows = self._rows()
        self.assertEqual(len(rows), 8)
        self.assertEqual({row["id"] for row in rows}, set(ids))
        self._assert_chain(rows)
        self.assertEqual(self._run("verify").returncode, 0)
        self.assertEqual(os.stat(self._paths()[0]).st_mode & 0o777, 0o600)

    def test_summary_is_redacted_and_capped(self):
        secret = "sk-testkey1234567890"
        row = self._emit("error", task=secret, summary=secret + " " + ("p" * 400))
        self.assertEqual(row["task"], secret)
        self.assertNotIn(secret, row["summary"])
        self.assertIn("[REDACTED]", row["summary"])
        self.assertLessEqual(len(row["summary"]), 200)
        self.assertEqual(len(row["summary"]), 200)
        long_row = self._emit("rate", summary="n" * 250)
        self.assertEqual(long_row["summary"], "n" * 200)
        self.assertNotIn(secret, long_row["summary"])
        with open(self._paths()[0], encoding="utf-8") as handle:
            stored = handle.read()
        self.assertIn("[REDACTED]", stored)
        self.assertEqual(stored.count(secret), 1)
        self._assert_chain(self._rows())
        self.assertEqual(self._run("verify").returncode, 0)

    def test_unknown_kind_writes_nothing(self):
        result = self._run("emit", "--run", "run-1", "--kind", "explode", "--summary", "nope")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self._paths(), [])
        self._emit("start", summary="kept")
        again = self._run("emit", "--run", "run-1", "--kind", "nope")
        self.assertNotEqual(again.returncode, 0)
        self.assertEqual(again.stdout, "")
        self.assertEqual(len(self._rows()), 1)
        self.assertEqual(self._rows()[0]["summary"], "kept")

    def test_write_failure_warns_and_exits_zero(self):
        blocked = os.path.join(self.tmp, "not-a-dir")
        with open(blocked, "w", encoding="utf-8") as handle:
            handle.write("x")
        env = self._env()
        env["DISPATCH_STATE"] = blocked
        result = self._run("emit", "--run", "run-1", "--kind", "start", "--summary", "lost", env=env)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.splitlines(), ["warning: event write failed"])
        self.assertEqual(self._paths(), [])

    def test_append_and_emit_store_optional_fields(self):
        self.assertEqual(E.KEYS, ORDER)
        written = E.append_event(
            "run-fields", "dispatch",
            harness="cursor", effort="max", packet_sha12="abc123def456",
            parent_id="parent-9", tokens=12, cost=1.5, summary="pinned=true",
        )
        row = [item for item in self._rows() if item["id"] == written["id"]][0]
        self.assertEqual(list(row), list(ORDER))
        self.assertEqual(row["harness"], "cursor")
        self.assertEqual(row["effort"], "max")
        self.assertEqual(row["packet_sha12"], "abc123def456")
        self.assertEqual(row["parent_id"], "parent-9")
        self.assertEqual(row["tokens"], 12)
        self.assertIs(type(row["tokens"]), int)
        self.assertEqual(row["cost"], 1.5)
        self.assertIs(type(row["cost"]), float)
        self.assertEqual(row["summary"], "pinned=true")
        self.assertNotIn("12", row["summary"])
        self.assertNotIn("1.5", row["summary"])
        zero = E.append_event("run-zero", "note", tokens=0, cost=0, summary="zeros")
        stored = [item for item in self._rows() if item["id"] == zero["id"]][0]
        self.assertEqual(stored["tokens"], 0)
        self.assertIs(type(stored["tokens"]), int)
        self.assertEqual(stored["cost"], 0)
        self.assertIs(type(stored["cost"]), int)
        self.assertEqual(stored["harness"], "")
        self.assertEqual(stored["summary"], "zeros")
        omitted = E.append_event("run-omit", "start", summary="plain")
        self.assertEqual(omitted["harness"], "")
        self.assertEqual(omitted["effort"], "")
        self.assertEqual(omitted["packet_sha12"], "")
        self.assertEqual(omitted["parent_id"], "")
        self.assertIsNone(omitted["tokens"])
        self.assertIsNone(omitted["cost"])
        self.assertEqual(omitted["summary"], "plain")
        emitted = self._emit(
            "done",
            harness="grok-build",
            effort="low",
            packet_sha12="def456abc123",
            parent_id="parent-emit",
            tokens=0,
            cost=1.25,
            summary="pinned=false done",
        )
        self.assertEqual(list(emitted), list(ORDER))
        self.assertEqual(emitted["harness"], "grok-build")
        self.assertEqual(emitted["effort"], "low")
        self.assertEqual(emitted["packet_sha12"], "def456abc123")
        self.assertEqual(emitted["parent_id"], "parent-emit")
        self.assertEqual(emitted["tokens"], 0)
        self.assertIs(type(emitted["tokens"]), int)
        self.assertEqual(emitted["cost"], 1.25)
        self.assertIs(type(emitted["cost"]), float)
        self.assertEqual(emitted["summary"], "pinned=false done")
        self.assertNotIn("1.25", emitted["summary"])
        blank = self._emit("rate", summary="no extras")
        self.assertEqual(blank["harness"], "")
        self.assertEqual(blank["effort"], "")
        self.assertEqual(blank["packet_sha12"], "")
        self.assertEqual(blank["parent_id"], "")
        self.assertIsNone(blank["tokens"])
        self.assertIsNone(blank["cost"])
        self.assertTrue(E.verify_chain())
        self.assertEqual(self._run("verify").returncode, 0)

    def test_old_and_new_lines_verify_on_one_day(self):
        old = E.append_event(
            "run-old", "dispatch",
            summary="harness=cursor effort=low packet_sha12=abc123def456 pinned=false",
        )
        self.assertEqual(old["harness"], "")
        self.assertEqual(old["effort"], "")
        self.assertEqual(old["packet_sha12"], "")
        self.assertIsNone(old["tokens"])
        self.assertIsNone(old["cost"])
        self.assertIn("harness=", old["summary"])
        self.assertIn("effort=", old["summary"])
        self.assertIn("packet_sha12=", old["summary"])
        for key in ORDER:
            if key == "summary" or not isinstance(old[key], str):
                continue
            self.assertNotIn("harness=", old[key])
            self.assertNotIn("effort=", old[key])
            self.assertNotIn("packet_sha12=", old[key])
        new = E.append_event(
            "run-new", "block",
            harness="cursor", effort="low", packet_sha12="abc123def456",
            parent_id="run-old", tokens=3, cost=0.5, summary="pinned=false HOLD",
        )
        self.assertEqual(list(old), list(ORDER))
        self.assertEqual(list(new), list(ORDER))
        self.assertEqual(old["prev"], GENESIS)
        self.assertEqual(new["prev"], old["hash"])
        self.assertEqual(new["harness"], "cursor")
        self.assertEqual(new["effort"], "low")
        self.assertEqual(new["packet_sha12"], "abc123def456")
        self.assertEqual(new["parent_id"], "run-old")
        self.assertEqual(new["tokens"], 3)
        self.assertIs(type(new["tokens"]), int)
        self.assertEqual(new["cost"], 0.5)
        self.assertIs(type(new["cost"]), float)
        self.assertEqual(new["summary"], "pinned=false HOLD")
        self.assertNotIn("harness=", new["summary"])
        self.assertNotIn("effort=", new["summary"])
        self.assertNotIn("packet_sha12=", new["summary"])
        day = old["at"][:10]
        self.assertEqual(new["at"][:10], day)
        rows = self._rows()
        self.assertEqual([item["id"] for item in rows], [old["id"], new["id"]])
        self.assertEqual(rows[0]["hash"], canon_hash(rows[0]))
        self.assertEqual(rows[1]["hash"], canon_hash(rows[1]))
        self.assertEqual(rows[1]["prev"], rows[0]["hash"])
        self.assertTrue(E.verify_chain(day))
        self.assertTrue(E.verify_chain())
        self.assertEqual(self._run("verify", "--day", day).returncode, 0)
        self.assertEqual(self._run("verify").returncode, 0)

    def _events(self):
        return os.path.join(self.tmp, "events")

    def _hot(self):
        directory = self._events()
        if not os.path.isdir(directory):
            return []
        return sorted(name for name in os.listdir(directory) if name.endswith(".jsonl"))

    def _event_blob(self, day, prev, summary, kind="note", token="abcd1234"):
        row = {
            "v": 1,
            "id": day.replace("-", "") + "T120000000000Z-" + token,
            "at": day + "T12:00:00.000000Z",
            "run_id": "run-old",
            "task": "",
            "parent_id": "",
            "actor": "",
            "kind": kind,
            "status": "",
            "harness": "",
            "effort": "",
            "packet_sha12": "",
            "repo": "",
            "commit": "",
            "summary": summary,
            "tokens": None,
            "cost": None,
            "prev": prev,
        }
        row["hash"] = E.event_hash(row)
        line = json.dumps({key: row[key] for key in ORDER}, ensure_ascii=False, separators=(",", ":")) + "\n"
        return row, line.encode("utf-8")

    def _put_day(self, day, prev, summary, kind="note", token="abcd1234"):
        row, blob = self._event_blob(day, prev, summary, kind=kind, token=token)
        directory = self._events()
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, day + ".jsonl")
        with open(path, "ab") as handle:
            handle.write(blob)
        os.chmod(path, 0o600)
        return row, blob

    def _gunzip(self, path):
        with gzip.open(path, "rb") as handle:
            return handle.read()

    def _gz_mtime(self, path):
        with open(path, "rb") as handle:
            header = handle.read(8)
        return int.from_bytes(header[4:8], "little")

    def _seed_gz(self, month, payload):
        directory = os.path.join(self._events(), "archive")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, month + ".jsonl.gz")
        with open(path, "wb") as handle:
            handle.write(gzip.compress(payload, mtime=0))
        os.chmod(path, 0o600)
        return path

    def _file_stamp(self, path):
        st = os.stat(path)
        with open(path, "rb") as handle:
            return handle.read(), st.st_mtime_ns

    def test_compact_moves_old_months_and_keeps_today(self):
        first, first_bytes = self._put_day("2020-01-31", GENESIS, "café", kind="start")
        second, second_bytes = self._put_day(
            "2020-01-31", first["hash"], "still january", kind="note", token="bbbb2222",
        )
        jan_bytes = first_bytes + second_bytes
        feb, feb_bytes = self._put_day("2020-02-01", second["hash"], "february", kind="commit")
        directory = self._events()
        with open(os.path.join(directory, "keep.txt"), "w", encoding="utf-8") as handle:
            handle.write("leave me\n")
        today = E.append_event("run-today", "done", summary="today")
        today_name = today["at"][:10] + ".jsonl"
        self.assertEqual(today["prev"], feb["hash"])
        self.assertNotIn(today_name, ("2020-01-31.jsonl", "2020-02-01.jsonl"))
        with open(os.path.join(directory, today_name), "rb") as handle:
            today_before = handle.read()
        result = self._run("compact", "--keep-days", "30")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")
        self.assertEqual(self._hot(), [today_name])
        self.assertFalse(os.path.exists(os.path.join(directory, "2020-01-31.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(directory, "2020-02-01.jsonl")))
        jan_gz = os.path.join(directory, "archive", "2020-01.jsonl.gz")
        feb_gz = os.path.join(directory, "archive", "2020-02.jsonl.gz")
        self.assertEqual(self._gunzip(jan_gz), jan_bytes)
        self.assertEqual(self._gunzip(feb_gz), feb_bytes)
        self.assertIn("café".encode("utf-8"), self._gunzip(jan_gz))
        self.assertNotIn("\\u00e9".encode("utf-8"), self._gunzip(jan_gz))
        self.assertEqual(self._gz_mtime(jan_gz), 0)
        self.assertEqual(self._gz_mtime(feb_gz), 0)
        self.assertEqual(os.stat(jan_gz).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(feb_gz).st_mode & 0o777, 0o600)
        with open(os.path.join(directory, today_name), "rb") as handle:
            self.assertEqual(handle.read(), today_before)
        with open(os.path.join(directory, "keep.txt"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "leave me\n")
        self.assertTrue(os.path.isfile(os.path.join(directory, ".lock")))
        self.assertTrue(E.verify_chain())
        self.assertTrue(E.verify_chain(today["at"][:10]))
        self.assertTrue(E.verify_chain("2020-01-31"))
        self.assertTrue(E.verify_chain("2020-02-01"))
        for day in (today["at"][:10], "2020-01-31", "2020-02-01"):
            checked = self._run("verify", "--day", day)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            self.assertEqual(checked.stdout, "")
            self.assertEqual(checked.stderr, "")
        whole = self._run("verify")
        self.assertEqual(whole.returncode, 0, whole.stderr)
        with open(os.path.join(directory, today_name), encoding="utf-8") as handle:
            first_hot = json.loads(handle.readline())
        self.assertEqual(first_hot["prev"], feb["hash"])
        self.assertEqual(list(first_hot), list(ORDER))
        added = E.append_event("run-today", "note", summary="linked")
        self.assertEqual(added["prev"], today["hash"])
        self.assertNotEqual(added["prev"], GENESIS)
        self.assertTrue(E.verify_chain())
        self.assertEqual(self._run("verify").returncode, 0)
        self.assertEqual(self._run("verify", "--day", today["at"][:10]).returncode, 0)
        stamped = {}
        for folder, _dirs, names in os.walk(directory):
            for name in names:
                path = os.path.join(folder, name)
                stamped[path] = self._file_stamp(path)
        hot_before = self._hot()
        again = self._run("compact", "--keep-days", "30")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, "")
        self.assertEqual(self._hot(), hot_before)
        for path, (data, mtime) in stamped.items():
            again_data, again_mtime = self._file_stamp(path)
            self.assertEqual(again_data, data, path)
            self.assertEqual(again_mtime, mtime, path)

    def test_keep_window_leaves_the_boundary_day_hot(self):
        today = datetime.now(timezone.utc).date()
        edge = (today - timedelta(days=30)).isoformat()
        older = (today - timedelta(days=31)).isoformat()
        older_row, older_bytes = self._put_day(older, GENESIS, "older", kind="start")
        _edge, _edge_bytes = self._put_day(edge, older_row["hash"], "edge", kind="note")
        result = self._run("compact")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(edge + ".jsonl", self._hot())
        self.assertNotIn(older + ".jsonl", self._hot())
        archived = os.path.join(self._events(), "archive", older[:7] + ".jsonl.gz")
        self.assertEqual(self._gunzip(archived), older_bytes)
        if edge[:7] != older[:7]:
            self.assertFalse(os.path.exists(os.path.join(self._events(), "archive", edge[:7] + ".jsonl.gz")))
        self.assertTrue(E.verify_chain())
        self.assertTrue(E.verify_chain(edge))
        self.assertTrue(E.verify_chain(older))
        self.assertEqual(self._run("verify", "--day", older).returncode, 0)

    def test_keep_days_zero_keeps_today_only(self):
        today = datetime.now(timezone.utc).date()
        yesterday = (today - timedelta(days=1)).isoformat()
        row, raw = self._put_day(yesterday, GENESIS, "yesterday", kind="start")
        live = E.append_event("run-1", "note", summary="today")
        self.assertEqual(live["at"][:10], today.isoformat())
        self.assertEqual(live["prev"], row["hash"])
        result = self._run("compact", "--keep-days", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._hot(), [today.isoformat() + ".jsonl"])
        path = os.path.join(self._events(), "archive", yesterday[:7] + ".jsonl.gz")
        self.assertEqual(self._gunzip(path), raw)
        self.assertEqual(self._gz_mtime(path), 0)
        self.assertTrue(E.verify_chain())
        self.assertEqual(self._run("verify", "--day", yesterday).returncode, 0)
        self.assertEqual(self._run("verify", "--day", today.isoformat()).returncode, 0)

    def test_negative_keep_days_and_missing_dir(self):
        missing = self._run("compact")
        self.assertEqual(missing.returncode, 0)
        self.assertEqual(missing.stdout, "")
        self.assertEqual(missing.stderr, "")
        self.assertFalse(os.path.exists(self._events()))
        _row, raw = self._put_day("2020-01-31", GENESIS, "jan", kind="start")
        refused = self._run("compact", "--keep-days", "-1")
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(refused.stdout, "")
        self.assertEqual(refused.stderr.splitlines(), ["compact: bad keep-days"])
        self.assertEqual(self._hot(), ["2020-01-31.jsonl"])
        self.assertFalse(os.path.isdir(os.path.join(self._events(), "archive")))
        with open(os.path.join(self._events(), "2020-01-31.jsonl"), "rb") as handle:
            self.assertEqual(handle.read(), raw)

    def test_compact_refuses_a_mismatched_at_date(self):
        jan, jan_bytes = self._put_day("2020-01-31", GENESIS, "jan", kind="start")
        self._put_day("2020-03-01", jan["hash"], "wrong", kind="note", token="cccc3333")
        os.rename(
            os.path.join(self._events(), "2020-03-01.jsonl"),
            os.path.join(self._events(), "2020-02-01.jsonl"),
        )
        self._put_day("2020-02-02", jan["hash"], "later", kind="done", token="dddd4444")
        result = self._run("compact", "--keep-days", "30")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.splitlines(), ["compact: refused"])
        self.assertEqual(self._hot(), ["2020-02-01.jsonl", "2020-02-02.jsonl"])
        jan_gz = os.path.join(self._events(), "archive", "2020-01.jsonl.gz")
        self.assertEqual(self._gunzip(jan_gz), jan_bytes)
        self.assertFalse(os.path.exists(os.path.join(self._events(), "archive", "2020-02.jsonl.gz")))
        self.assertFalse(os.path.exists(os.path.join(self._events(), "archive", "2020-03.jsonl.gz")))

    def test_later_days_of_a_month_rebuild_without_duplicating(self):
        first, first_bytes = self._put_day("2020-01-10", GENESIS, "tenth", kind="start")
        second, second_bytes = self._put_day("2020-01-20", first["hash"], "twentieth", kind="note")
        today = E.append_event("run-today", "done", summary="still hot")
        self.assertEqual(today["prev"], second["hash"])
        seeded = self._seed_gz("2020-01", first_bytes)
        _before, mtime = self._file_stamp(seeded)
        result = self._run("compact", "--keep-days", "30")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._hot(), [today["at"][:10] + ".jsonl"])
        self.assertEqual(self._gunzip(seeded), first_bytes + second_bytes)
        self.assertEqual(self._gz_mtime(seeded), 0)
        self.assertNotEqual(self._file_stamp(seeded)[1], mtime)
        self.assertTrue(E.verify_chain())
        self.assertTrue(E.verify_chain("2020-01-10"))
        self.assertTrue(E.verify_chain("2020-01-20"))
        self.assertEqual(self._run("verify", "--day", "2020-01-20").returncode, 0)
        stamped = self._file_stamp(seeded)
        again = self._run("compact", "--keep-days", "30")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self._file_stamp(seeded), stamped)
        self.assertEqual(self._hot(), [today["at"][:10] + ".jsonl"])

    def test_identical_archived_day_is_dropped_without_a_rewrite(self):
        row, raw = self._put_day("2020-01-15", GENESIS, "same", kind="start")
        today = E.append_event("run-today", "note", summary="hot")
        self.assertEqual(today["prev"], row["hash"])
        seeded = self._seed_gz("2020-01", raw)
        before = self._file_stamp(seeded)
        result = self._run("compact", "--keep-days", "30")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._file_stamp(seeded), before)
        self.assertEqual(self._gz_mtime(seeded), 0)
        self.assertEqual(self._hot(), [today["at"][:10] + ".jsonl"])
        self.assertTrue(E.verify_chain())
        self.assertTrue(E.verify_chain("2020-01-15"))
        self.assertEqual(self._run("verify", "--day", today["at"][:10]).returncode, 0)
        added = E.append_event("run-today", "done", summary="after")
        self.assertEqual(added["prev"], today["hash"])
        self.assertTrue(E.verify_chain())

    def test_conflicting_archived_bytes_stay_hot(self):
        real, real_bytes = self._put_day("2020-01-31", GENESIS, "real", kind="start")
        _other, other_bytes = self._event_blob(
            "2020-01-31", GENESIS, "other", kind="start", token="ffff0000",
        )
        self.assertNotEqual(other_bytes, real_bytes)
        self._put_day("2020-02-01", real["hash"], "next", kind="commit", token="eeee5555")
        seeded = self._seed_gz("2020-01", other_bytes)
        before = self._file_stamp(seeded)
        result = self._run("compact", "--keep-days", "30")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.splitlines(), ["compact: refused"])
        self.assertEqual(self._file_stamp(seeded), before)
        self.assertEqual(self._hot(), ["2020-01-31.jsonl", "2020-02-01.jsonl"])
        with open(os.path.join(self._events(), "2020-01-31.jsonl"), "rb") as handle:
            self.assertEqual(handle.read(), real_bytes)
        self.assertFalse(os.path.exists(os.path.join(self._events(), "archive", "2020-02.jsonl.gz")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
