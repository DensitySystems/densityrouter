"""Event chain. Temp DISPATCH_STATE only. No network.
Run: python3 -m unittest tests.test_events
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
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
        ):
            if key in fields:
                args.extend([flag, fields[key]])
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
