"""Publish closed event days. Temp directories only. No network and no git push.
Run: python3 -m unittest tests.test_publish_events
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "ops"))
import events as E
import publish_events as P

GENESIS = "0" * 64
TODAY = date(2026, 12, 12)
COMMIT = "0123456789abcdef0123456789abcdef01234567"


class GitBox:
    """Local git for add and commit. Fetch, rebase, and push never leave the box."""

    def __init__(self):
        self.calls = []
        self.push_fails_left = 0
        self.rebase_code = 0

    def __call__(self, repo, args):
        self.calls.append(list(args))
        if args[0] == "rebase" or args[0] in ("fetch", "push"):
            code = 0
            if args[0] == "push":
                if "--force" in args or "-f" in args:
                    code = 1
                elif self.push_fails_left > 0:
                    self.push_fails_left -= 1
                    code = 1
            elif args[0] == "rebase" and args != ["--abort"]:
                code = self.rebase_code
            return subprocess.CompletedProcess(["git", *args], code, "", "")
        return subprocess.run(
            ["git", "-C", repo, *args],
            capture_output=True,
            text=True,
        )


class PublishClosed(unittest.TestCase):
    def setUp(self):
        self._env = {
            key: os.environ.get(key)
            for key in ("DENSITYROUTER_CONFIG", "DENSITYROUTER_DEFAULTS", "DISPATCH_STATE")
        }
        os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
        os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
        self.tmp = tempfile.mkdtemp()
        self.source = os.path.join(self.tmp, "ledger")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.source)
        os.makedirs(self.repo)
        self.git = GitBox()
        self._git("init", "-b", "main", self.repo)
        self._git("-C", self.repo, "config", "user.name", "publish-test")
        self._git("-C", self.repo, "config", "user.email", "publish-test@example.com")
        self._git("-C", self.repo, "config", "commit.gpgsign", "false")
        readme = os.path.join(self.repo, "README")
        with open(readme, "w", encoding="utf-8") as handle:
            handle.write("seed\n")
        self._git("-C", self.repo, "add", "README")
        self._git("-C", self.repo, "commit", "-m", "seed")
        self.head = self._head()

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _git(self, *args):
        proc = subprocess.run(["git", *args], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def _head(self):
        return self._git("-C", self.repo, "rev-parse", "HEAD").stdout.strip()

    def _run(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = P.publish_closed(self.source, self.repo, today=TODAY, git_run=self.git)
        return code, err.getvalue()

    def _write(self, root, name, data):
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def _event(self, day, prev, summary="routing token stays", task="", commit=COMMIT, token="abcd1234"):
        row = {key: "" for key in E.KEYS}
        row["v"] = 1
        row["id"] = day.replace("-", "") + "T120000000000Z-" + token
        row["at"] = day + "T12:00:00.000000Z"
        row["run_id"] = "run-1"
        row["kind"] = "note"
        row["packet_sha12"] = "abc123def456"
        row["commit"] = commit
        row["summary"] = summary
        row["task"] = task
        row["tokens"] = None
        row["cost"] = None
        row["prev"] = prev
        row["hash"] = E.event_hash(row)
        line = json.dumps(
            {key: row[key] for key in E.KEYS},
            ensure_ascii=False,
            separators=(",", ":"),
        ) + "\n"
        return row, line.encode("utf-8")

    def _dest(self, name):
        return os.path.join(self.repo, "records", "events", name)

    def _actions(self):
        return [call for call in self.git.calls if call[0] in ("add", "commit", "fetch", "rebase", "push")]

    def test_open_utc_day_is_not_copied(self):
        _row, blob = self._event(TODAY.isoformat(), GENESIS)
        self._write(self.source, TODAY.isoformat() + ".jsonl", blob)
        self._write(self.source, "archive/2026-12-11.jsonl.gz", b"not-a-day")
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertFalse(os.path.exists(self._dest(TODAY.isoformat() + ".jsonl")))
        self.assertFalse(os.path.isdir(os.path.join(self.repo, "records")))
        self.assertEqual(self._actions(), [])
        self.assertEqual(self._head(), self.head)

    def test_no_new_closed_file_means_no_commit(self):
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(self._actions(), [])
        self._write(self.source, "notes.txt", b"leave me\n")
        self._write(self.source, "2026-12-11.jsonl.gz", b"gzip")
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(self._actions(), [])
        self.assertFalse(os.path.isdir(os.path.join(self.repo, "records")))
        self.assertEqual(self._head(), self.head)
        missing = os.path.join(self.tmp, "absent")
        code = P.publish_closed(missing, self.repo, today=TODAY, git_run=self.git)
        self.assertEqual(code, 0)
        self.assertEqual(self._actions(), [])

    def test_identical_file_means_no_commit(self):
        _row, blob = self._event("2026-12-11", GENESIS)
        self._write(self.source, "2026-12-11.jsonl", blob)
        dest = self._write(self.repo, os.path.join("records", "events", "2026-12-11.jsonl"), blob)
        stamp = os.stat(dest).st_mtime_ns
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(self._actions(), [])
        self.assertEqual(os.stat(dest).st_mtime_ns, stamp)
        with open(dest, "rb") as handle:
            self.assertEqual(handle.read(), blob)
        self.assertEqual(self._head(), self.head)

    def test_redacted_line_leaves_the_file_out(self):
        secret = "sk-testkey1234567890"
        _clean, hits = dispatcher_redact(secret)
        self.assertGreater(hits, 0)
        _row, blob = self._event("2026-12-11", GENESIS, task=secret)
        self._write(self.source, "2026-12-11.jsonl", blob)
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(err.splitlines(), ["2026-12-11.jsonl"])
        self.assertNotIn(secret, err)
        self.assertNotIn("sk-", err)
        self.assertFalse(os.path.exists(self._dest("2026-12-11.jsonl")))
        self.assertEqual(self._actions(), [])
        self.assertEqual(self._head(), self.head)
        with open(os.path.join(self.source, "2026-12-11.jsonl"), "rb") as handle:
            self.assertEqual(handle.read(), blob)

    def test_password_or_api_key_assignment_leaves_the_file_out(self):
        password = "password=hunter2"
        api_key = "api-key=shortkey"
        _text, password_hits = dispatcher_redact(password)
        _text, api_hits = dispatcher_redact(api_key)
        self.assertEqual(password_hits, 0)
        self.assertEqual(api_hits, 0)
        _row, first = self._event("2026-12-10", GENESIS, summary=password, token="aaaa1111")
        _row, second = self._event("2026-12-11", GENESIS, task=api_key, token="bbbb2222")
        self._write(self.source, "2026-12-10.jsonl", first)
        self._write(self.source, "2026-12-11.jsonl", second)
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(sorted(err.splitlines()), ["2026-12-10.jsonl", "2026-12-11.jsonl"])
        self.assertNotIn("password", err)
        self.assertNotIn("api", err)
        self.assertNotIn("hunter2", err)
        self.assertFalse(os.path.exists(self._dest("2026-12-10.jsonl")))
        self.assertFalse(os.path.exists(self._dest("2026-12-11.jsonl")))
        self.assertEqual(self._actions(), [])

    def test_broken_chain_is_not_committed(self):
        _row, blob = self._event("2026-12-11", "1" * 64)
        self._write(self.source, "2026-12-11.jsonl", blob)
        previous = b"keep-previous\n"
        dest = self._write(self.repo, os.path.join("records", "events", "2026-12-11.jsonl"), previous)
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        with open(dest, "rb") as handle:
            self.assertEqual(handle.read(), previous)
        self.assertFalse(os.path.exists(dest + ".publish-tmp"))
        self.assertEqual(self._actions(), [])
        self.assertEqual(self._head(), self.head)
        os.remove(dest)
        code, err = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertFalse(os.path.exists(dest))
        self.assertEqual(self._actions(), [])

    def test_clean_closed_day_is_the_only_git_add(self):
        _row, blob = self._event("2026-12-11", GENESIS)
        raw = blob.decode("utf-8")
        _text, hits = dispatcher_redact(raw)
        self.assertGreater(hits, 0)
        self._write(self.source, "2026-12-11.jsonl", blob)
        _open, open_blob = self._event(TODAY.isoformat(), _row["hash"], token="cccc3333")
        self._write(self.source, TODAY.isoformat() + ".jsonl", open_blob)
        self._write(self.source, "archive/2026-12-01.jsonl.gz", b"archived")
        seen = []
        real = subprocess.run

        def spy(cmd, *args, **kwargs):
            env = kwargs.get("env") or {}
            seen.append((list(cmd), env.get("DISPATCH_STATE")))
            return real(cmd, *args, **kwargs)

        with mock.patch("publish_events.subprocess.run", spy):
            code, err = self._run()
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertFalse(os.path.exists(self._dest(TODAY.isoformat() + ".jsonl")))
        self.assertFalse(os.path.exists(os.path.join(self.repo, "records", "events", "archive")))
        with open(self._dest("2026-12-11.jsonl"), "rb") as handle:
            self.assertEqual(handle.read(), blob)
        verifies = [item for item in seen if item[0][-1:] == ["verify"]]
        self.assertEqual(len(verifies), 1)
        self.assertEqual(verifies[0][1], os.path.join(self.repo, "records"))
        self.assertNotEqual(verifies[0][1], self.source)
        adds = [call for call in self.git.calls if call[0] == "add"]
        self.assertEqual(adds, [["add", "--", "records/events/2026-12-11.jsonl"]])
        commits = [call for call in self.git.calls if call[0] == "commit"]
        self.assertEqual(len(commits), 1)
        self.assertEqual(commits[0][commits[0].index("-m") + 1], "Publish closed event day 2026-12-11.")
        self.assertEqual(commits[0][-1], "records/events/2026-12-11.jsonl")
        pushes = [call for call in self.git.calls if call[0] == "push"]
        self.assertEqual(pushes, [["push", "origin", "main"]])
        for call in self.git.calls:
            self.assertNotIn("--force", call)
            self.assertNotIn("-f", call)
        names = [call[0] for call in self.git.calls]
        self.assertLess(names.index("add"), names.index("commit"))
        self.assertLess(names.index("commit"), names.index("fetch"))
        self.assertLess(names.index("fetch"), names.index("rebase"))
        self.assertLess(names.index("rebase"), names.index("push"))
        shown = self._git(
            "-C", self.repo, "show", "--name-only", "--pretty=format:", "HEAD",
        ).stdout.splitlines()
        self.assertEqual([line for line in shown if line], ["records/events/2026-12-11.jsonl"])
        self.assertNotEqual(self._head(), self.head)

    def test_several_closed_days_are_added_oldest_first(self):
        first, first_blob = self._event("2026-12-10", GENESIS, token="aaaa1111")
        _second, second_blob = self._event("2026-12-11", first["hash"], token="bbbb2222")
        self._write(self.source, "2026-12-11.jsonl", second_blob)
        self._write(self.source, "2026-12-10.jsonl", first_blob)
        code, err = self._run()
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        adds = [call for call in self.git.calls if call[0] == "add"]
        self.assertEqual(adds, [[
            "add", "--",
            "records/events/2026-12-10.jsonl",
            "records/events/2026-12-11.jsonl",
        ]])
        shown = self._git(
            "-C", self.repo, "show", "--name-only", "--pretty=format:", "HEAD",
        ).stdout.splitlines()
        self.assertEqual(
            [line for line in shown if line],
            ["records/events/2026-12-10.jsonl", "records/events/2026-12-11.jsonl"],
        )

    def test_rejected_push_is_retried_once_and_never_forced(self):
        _row, blob = self._event("2026-12-11", GENESIS)
        self._write(self.source, "2026-12-11.jsonl", blob)
        self.git.push_fails_left = 1
        code, err = self._run()
        self.assertEqual(code, 0, err)
        pushes = [call for call in self.git.calls if call[0] == "push"]
        self.assertEqual(pushes, [["push", "origin", "main"], ["push", "origin", "main"]])
        self.assertEqual(len([call for call in self.git.calls if call[0] == "fetch"]), 2)
        rebases = [call for call in self.git.calls if call[0] == "rebase"]
        self.assertEqual(rebases, [["rebase", "origin/main"], ["rebase", "origin/main"]])
        for call in self.git.calls:
            self.assertNotIn("--force", call)
            self.assertNotIn("--force-with-lease", call)
        self.git.calls = []
        self.git.push_fails_left = 2
        os.remove(self._dest("2026-12-11.jsonl"))
        self._git("-C", self.repo, "reset", "--hard", self.head)
        code, err = self._run()
        self.assertNotEqual(code, 0)
        self.assertEqual(err.splitlines(), ["publish: push failed"])
        pushes = [call for call in self.git.calls if call[0] == "push"]
        self.assertEqual(len(pushes), 2)
        self.assertTrue(all(call == ["push", "origin", "main"] for call in pushes))


def dispatcher_redact(text):
    import dispatcher
    return dispatcher.redact_text(text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
