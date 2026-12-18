"""Project milestone ledger rows into Agent Events. Temp DISPATCH_STATE only.
Run: python3 -m pytest tests/test_project.py
"""
import email.message
import gzip
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
_prev_state = os.environ.get("DISPATCH_STATE")
_boot_state = tempfile.mkdtemp(prefix="project-import-")
os.environ["DISPATCH_STATE"] = _boot_state
sys.path.insert(0, ROOT)
import events
import project
if _prev_state is None:
    os.environ.pop("DISPATCH_STATE", None)
else:
    os.environ["DISPATCH_STATE"] = _prev_state
shutil.rmtree(_boot_state, ignore_errors=True)

UNIT = os.path.join(ROOT, "ops", "densityrouter-intake.service")
PAGE = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
SECRET = "supersecretvalue"
TOKEN = "ntn_testtokenvalue"


def _title_of(props):
    block = props.get("Event") or {}
    items = block.get("title") or []
    if not items:
        return ""
    return items[0]["text"]["content"]


def _rich_of(props, name):
    block = props.get(name) or {}
    items = block.get("rich_text") or []
    if not items:
        return ""
    return items[0]["text"]["content"]


class _Resp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeNotion:
    def __init__(self, omit=(), reject_relation=False, fail=None):
        self.omit = set(omit)
        self.reject_relation = reject_relation
        self.fail = fail
        self.pages = []
        self.calls = []
        self.patches = []
        self.databases = 0
        self.have_db = False

    def urlopen(self, req, timeout=None):
        if self.fail:
            raise self.fail(req)
        path = req.full_url.split("://", 1)[-1]
        path = "/" + path.split("/", 1)[1]
        method = req.get_method()
        body = None
        if req.data:
            body = json.loads(req.data.decode("utf-8"))
        self.calls.append((method, path))
        if method == "DELETE":
            raise AssertionError("delete")
        if method == "POST" and path == "/v1/search":
            return _Resp(self._search(body))
        if method == "POST" and path == "/v1/databases":
            self.databases += 1
            self.have_db = True
            return _Resp({
                "object": "database",
                "id": "db-1",
                "data_sources": [{"id": "ds-1", "name": "Agent Events"}],
            })
        if method == "GET" and path == "/v1/databases/db-1":
            return _Resp({
                "object": "database",
                "id": "db-1",
                "data_sources": [{"id": "ds-1", "name": "Agent Events"}],
            })
        if method == "GET" and path == "/v1/data_sources/ds-1":
            return _Resp(self._schema())
        if method == "GET" and path.startswith("/v1/data_sources/"):
            raise urllib.error.HTTPError(
                req.full_url, 404, "missing", email.message.EmailMessage(), io.BytesIO(b"{}"),
            )
        if method == "PATCH" and path == "/v1/data_sources/ds-1":
            self.patches.append(body)
            props = (body or {}).get("properties") or {}
            self.omit.difference_update(props)
            return _Resp(self._schema())
        if method == "POST" and path == "/v1/data_sources/ds-1/query":
            return _Resp(self._query(body))
        if method == "POST" and path == "/v1/pages":
            props = body["properties"]
            if self.reject_relation and "Scoreboard" in props:
                raise urllib.error.HTTPError(
                    req.full_url, 400, "bad relation", email.message.EmailMessage(), io.BytesIO(b"{}"),
                )
            self.pages.append(props)
            return _Resp({"object": "page", "id": "page-%s" % len(self.pages)})
        raise AssertionError("unexpected %s %s" % (method, path))

    def _schema(self):
        props = {}
        for name, spec in project._schema_properties().items():
            if name in self.omit:
                continue
            props[name] = {"type": next(iter(spec))}
        return {"object": "data_source", "id": "ds-1", "properties": props}

    def _search(self, body):
        value = ((body or {}).get("filter") or {}).get("value")
        if self.have_db and value == "data_source":
            return {
                "object": "list",
                "results": [{
                    "object": "data_source",
                    "id": "ds-1",
                    "title": [{"plain_text": "Agent Events"}],
                    "parent": {"type": "database_id", "database_id": "db-1"},
                }],
                "has_more": False,
                "next_cursor": None,
            }
        return {"object": "list", "results": [], "has_more": False, "next_cursor": None}

    def _query(self, body):
        wanted = body["filter"]["title"]["equals"]
        found = [props for props in self.pages if _title_of(props) == wanted]
        return {
            "object": "list",
            "results": [{"object": "page", "id": "found"}] if found else [],
            "has_more": False,
            "next_cursor": None,
        }


class ProjectLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._prev = os.environ.get("DISPATCH_STATE")
        self._token = os.environ.get("NOTION_TOKEN")
        os.environ["DISPATCH_STATE"] = self.tmp
        os.environ["NOTION_TOKEN"] = TOKEN

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("DISPATCH_STATE", None)
        else:
            os.environ["DISPATCH_STATE"] = self._prev
        if self._token is None:
            os.environ.pop("NOTION_TOKEN", None)
        else:
            os.environ["NOTION_TOKEN"] = self._token
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, fake, rebuild=False):
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            return project.project(rebuild=rebuild)

    def _state(self):
        with open(os.path.join(self.tmp, "project-state.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def _emit_all(self):
        for kind in sorted(events.KINDS):
            events.append_event(
                "run-" + kind,
                kind,
                actor="Ada",
                task="AGENT-50 " + PAGE,
                status="Ready",
                repo="DensitySystems/densityrouter",
                commit=COMMIT if kind == "commit" else "",
                summary="bearer " + SECRET + " " + kind,
                harness="grok-build" if kind == "dispatch" else "",
            )

    def test_milestone_allow_list_and_second_pass_adds_nothing(self):
        self._emit_all()
        fake = FakeNotion()
        created = self._run(fake)
        kinds = sorted(props["Kind"]["select"]["name"] for props in fake.pages)
        self.assertEqual(kinds, sorted(project.MILESTONE_KINDS))
        self.assertEqual(created, len(project.MILESTONE_KINDS))
        self.assertNotIn("usage", kinds)
        self.assertNotIn("heartbeat", kinds)
        self.assertNotIn("note", kinds)
        self.assertNotIn("status", kinds)
        self.assertNotIn("start", kinds)
        commit_row = next(props for props in fake.pages if props["Kind"]["select"]["name"] == "commit")
        self.assertEqual(_rich_of(commit_row, "Commit"), COMMIT)
        dispatch_row = next(props for props in fake.pages if props["Kind"]["select"]["name"] == "dispatch")
        self.assertEqual(_rich_of(dispatch_row, "Harness"), "grok-build")
        self.assertEqual(dispatch_row["Scoreboard"]["relation"], [{"id": PAGE}])
        for props in fake.pages:
            blob = json.dumps(props)
            self.assertNotIn(SECRET, blob)
            self.assertNotIn(TOKEN, blob)
        posts = [call for call in fake.calls if call == ("POST", "/v1/pages")]
        queries = [call for call in fake.calls if call[0] == "POST" and call[1].endswith("/query")]
        again = self._run(fake)
        self.assertEqual(again, 0)
        self.assertEqual(len(fake.pages), len(project.MILESTONE_KINDS))
        self.assertEqual([call for call in fake.calls if call == ("POST", "/v1/pages")], posts)
        self.assertEqual(
            [call for call in fake.calls if call[0] == "POST" and call[1].endswith("/query")],
            queries,
        )
        self.assertEqual(fake.databases, 1)
        stored = self._state()
        self.assertNotIn(TOKEN, json.dumps(stored))
        self.assertEqual(stored["data_source_id"], "ds-1")
        rows = []
        for name in sorted(os.listdir(os.path.join(self.tmp, "events"))):
            if not name.endswith(".jsonl"):
                continue
            with open(os.path.join(self.tmp, "events", name), encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        rows.append(json.loads(line))
        self.assertEqual(stored["last_hash"], rows[-1]["hash"])
        self.assertEqual(stored["last_id"], rows[-1]["id"])

    def test_incremental_then_rebuild_backfills_without_delete(self):
        events.append_event("run-1", "handoff", task="AGENT-50 " + PAGE, summary="first")
        events.append_event("run-1", "usage", summary="meter")
        events.append_event("run-1", "heartbeat", summary="beat")
        fake = FakeNotion()
        self.assertEqual(self._run(fake), 1)
        self.assertEqual(self._run(fake), 0)
        events.append_event("run-1", "done", task="AGENT-50 " + PAGE, summary="finished")
        self.assertEqual(self._run(fake), 1)
        self.assertEqual(
            [props["Kind"]["select"]["name"] for props in fake.pages],
            ["handoff", "done"],
        )
        removed = fake.pages.pop(0)
        fake.pages.append({
            "Event": {"title": [{"type": "text", "text": {"content": "not-from-ledger"}}]},
            "Kind": {"select": {"name": "note"}},
        })
        self.assertEqual(self._run(fake), 0)
        self.assertNotIn(_title_of(removed), [_title_of(props) for props in fake.pages])
        created = self._run(fake, rebuild=True)
        titles = [_title_of(props) for props in fake.pages]
        self.assertEqual(created, 1)
        self.assertIn(_title_of(removed), titles)
        self.assertEqual(titles.count("not-from-ledger"), 1)
        self.assertEqual(titles.count(_title_of(removed)), 1)
        self.assertNotIn("DELETE", [call[0] for call in fake.calls])
        self.assertEqual(self._run(fake, rebuild=True), 0)
        self.assertEqual(len(fake.pages), 3)

    def test_parses_archive_and_hot_files(self):
        archive = os.path.join(self.tmp, "events", "archive")
        os.makedirs(archive)
        old = "\n".join([
            json.dumps({
                "id": "arch-old",
                "at": "2026-11-02T01:02:03.123456Z",
                "kind": "handoff",
                "run_id": "run-old",
                "task": "AGENT-1 " + OTHER,
                "actor": "Ann",
                "status": "Ready",
                "harness": "cursor",
                "repo": "DensitySystems/densityrouter",
                "commit": "",
                "summary": "archived",
                "hash": "a" * 64,
            }),
            json.dumps({
                "id": "arch-usage",
                "at": "2026-11-02T01:02:04.000000Z",
                "kind": "usage",
                "run_id": "run-old",
                "summary": "skip me",
            }),
            "not-json",
            json.dumps({
                "id": "arch-dup",
                "at": "2026-12-18T00:00:00.000000Z",
                "kind": "claim",
                "run_id": "run-dup",
                "summary": "hidden by hot day",
                "hash": "b" * 64,
            }),
        ]) + "\n"
        with gzip.open(os.path.join(archive, "2026-11.jsonl.gz"), "wb") as handle:
            handle.write(old.encode("utf-8"))
        hot = os.path.join(self.tmp, "events", "2026-12-18.jsonl")
        with open(hot, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "id": "hot-beat",
                "at": "2026-12-18T00:00:01.000000Z",
                "kind": "heartbeat",
                "run_id": "run-hot",
                "summary": "beat",
                "hash": "c" * 64,
            }) + "\n")
            handle.write(json.dumps({
                "id": "hot-claim",
                "at": "2026-12-18T00:00:02.500000Z",
                "kind": "claim",
                "run_id": "run-hot",
                "task": "no page here",
                "actor": "Bea",
                "status": "In progress",
                "harness": "",
                "repo": "DensitySystems/densityrouter",
                "commit": COMMIT,
                "summary": "bearer " + SECRET,
                "hash": "d" * 64,
            }) + "\n")
        fake = FakeNotion()
        created = self._run(fake)
        self.assertEqual(created, 2)
        self.assertEqual([_title_of(props) for props in fake.pages], ["arch-old", "hot-claim"])
        first, second = fake.pages
        self.assertEqual(first["At"]["date"]["start"], "2026-11-02T01:02:03Z")
        self.assertEqual(first["Scoreboard"]["relation"], [{"id": OTHER}])
        self.assertEqual(_rich_of(first, "Harness"), "cursor")
        self.assertNotIn("Scoreboard", second)
        self.assertEqual(_rich_of(second, "Commit"), COMMIT)
        self.assertNotIn(SECRET, json.dumps(second))
        self.assertEqual(self._state()["last_id"], "hot-claim")
        self.assertEqual(self._run(fake), 0)

    def test_missing_column_is_added_and_state_loss_does_not_recreate(self):
        events.append_event("run-1", "rate", summary="one")
        fake = FakeNotion(omit=["Summary"])
        self.assertEqual(self._run(fake), 1)
        self.assertEqual(len(fake.patches), 1)
        self.assertIn("Summary", fake.patches[0]["properties"])
        self.assertNotIn("Event", fake.patches[0]["properties"])
        os.remove(os.path.join(self.tmp, "project-state.json"))
        self.assertEqual(self._run(fake), 0)
        self.assertEqual(fake.databases, 1)
        self.assertEqual(len(fake.pages), 1)

    def test_bad_relation_retries_without_it(self):
        events.append_event("run-1", "block", task="AGENT-9 " + PAGE, summary="stuck")
        fake = FakeNotion(reject_relation=True)
        self.assertEqual(self._run(fake), 1)
        self.assertEqual(len(fake.pages), 1)
        self.assertNotIn("Scoreboard", fake.pages[0])
        posts = [call for call in fake.calls if call == ("POST", "/v1/pages")]
        self.assertEqual(len(posts), 2)

    def test_token_cannot_appear_in_an_error_string(self):
        leaked = "secret_othervalue"

        def fail(req):
            blob = ("nope Authorization: Bearer %s %s" % (TOKEN, leaked)).encode("utf-8")
            raise urllib.error.HTTPError(
                req.full_url, 403, "forbidden", email.message.EmailMessage(), io.BytesIO(blob),
            )

        fake = FakeNotion(fail=fail)
        stderr = io.StringIO()
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            with mock.patch("sys.stderr", stderr):
                code = project.main([])
        text = stderr.getvalue()
        self.assertEqual(code, 1)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("ntn_", text)
        self.assertNotIn(leaked, text)
        self.assertIn("403", text)

    def test_refuses_f1_without_network_or_mkdir(self):
        target = os.path.join(self.tmp, "densityrouter-f1")
        os.environ["DISPATCH_STATE"] = target
        def boom(req, timeout=None):
            raise AssertionError("network")
        stderr = io.StringIO()
        with mock.patch("urllib.request.urlopen", boom):
            with mock.patch("sys.stderr", stderr):
                code = project.main(["--rebuild"])
        self.assertEqual(code, 2)
        self.assertIn("refusing", stderr.getvalue())
        self.assertFalse(os.path.exists(target))
        self.assertEqual(project.main(["--nope"]), 2)

    def test_pin_defaults_to_the_unit_state(self):
        with open(UNIT, encoding="utf-8") as handle:
            text = handle.read()
        prev = os.environ.pop("DISPATCH_STATE")
        try:
            self.assertTrue(project.pin_state())
            pinned = os.environ["DISPATCH_STATE"]
        finally:
            os.environ["DISPATCH_STATE"] = prev
        self.assertIn("DISPATCH_STATE=" + pinned, text)
        self.assertNotIn("densityrouter-f1", pinned)
        self.assertTrue(pinned.endswith(os.path.join("densityrouter-ws0", "state")))
        start = post = envfile = ""
        for line in text.splitlines():
            if line.startswith("ExecStart="):
                start = line.split("=", 1)[1]
            elif line.startswith("ExecStartPost="):
                post = line.split("=", 1)[1]
            elif line.startswith("EnvironmentFile="):
                envfile = line
        self.assertTrue(start.endswith("intake.py --live"))
        self.assertTrue(post.endswith("project.py"))
        self.assertEqual(os.path.dirname(start.split()[-2]), os.path.dirname(post.split()[-1]))
        self.assertEqual(text.count("ExecStartPost="), 1)
        self.assertTrue(envfile.startswith("EnvironmentFile="))
        self.assertNotIn("densityrouter-f1", text)
        source = open(os.path.join(ROOT, "project.py"), encoding="utf-8").read()
        self.assertNotIn("notion-sync", source)
        self.assertNotIn("NOTION_TOKEN=", source)

    def test_stdout_is_a_count(self):
        events.append_event("run-1", "error", summary="boom")
        fake = FakeNotion()
        stdout = io.StringIO()
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            with mock.patch("sys.stdout", stdout):
                code = project.main([])
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue(), "projected 1\n")
        self.assertNotIn(TOKEN, stdout.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
