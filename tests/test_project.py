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
from datetime import datetime, timedelta, timezone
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
import intake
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
    def __init__(self, omit=(), reject_relation=False, fail=None, board_props=None):
        self.omit = set(omit)
        self.reject_relation = reject_relation
        self.fail = fail
        self.pages = []
        self.calls = []
        self.patches = []
        self.databases = 0
        self.have_db = False
        self.board_props = {} if board_props is None else dict(board_props)
        self.board_patches = []
        self.row_writes = []
        self.notes = []
        self.digests = []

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
        if method == "GET" and path == "/v1/data_sources/" + intake._SCOREBOARD_ID:
            return _Resp({
                "object": "data_source",
                "id": intake._SCOREBOARD_ID,
                "properties": self.board_props,
            })
        if method == "GET" and path.startswith("/v1/data_sources/"):
            raise urllib.error.HTTPError(
                req.full_url, 404, "missing", email.message.EmailMessage(), io.BytesIO(b"{}"),
            )
        if method == "PATCH" and path == "/v1/data_sources/ds-1":
            self.patches.append(body)
            props = (body or {}).get("properties") or {}
            self.omit.difference_update(props)
            return _Resp(self._schema())
        if method == "PATCH" and path == "/v1/data_sources/" + intake._SCOREBOARD_ID:
            self.board_patches.append(body)
            props = (body or {}).get("properties") or {}
            for name, spec in props.items():
                self.board_props[name] = {"type": next(iter(spec))}
            return _Resp({
                "object": "data_source",
                "id": intake._SCOREBOARD_ID,
                "properties": self.board_props,
            })
        if method == "POST" and path == "/v1/data_sources/ds-1/query":
            return _Resp(self._query(body))
        if method == "PATCH" and path.startswith("/v1/pages/"):
            page_id = path.rsplit("/", 1)[-1]
            self.row_writes.append((page_id, body.get("properties") or {}))
            return _Resp({"object": "page", "id": page_id})
        if method == "POST" and path == "/v1/pages":
            parent = body.get("parent") or {}
            if parent.get("type") == "page_id":
                page = self._stored_page(body, "digest")
                self.digests.append(page)
                return _Resp(page)
            source = parent.get("data_source_id")
            if source and source != "ds-1":
                page = self._stored_page(body, "note")
                self.notes.append(page)
                return _Resp(page)
            props = body["properties"]
            if self.reject_relation and "Scoreboard" in props:
                raise urllib.error.HTTPError(
                    req.full_url, 400, "bad relation", email.message.EmailMessage(), io.BytesIO(b"{}"),
                )
            self.pages.append(props)
            return _Resp({"object": "page", "id": "page-%s" % len(self.pages)})
        raise AssertionError("unexpected %s %s" % (method, path))

    def _stored_page(self, body, kind):
        return {
            "object": "page",
            "id": "%s-%s" % (kind, len(self.notes) + len(self.digests) + 1),
            "parent": body.get("parent") or {},
            "properties": body.get("properties") or {},
            "children": body.get("children") or [],
        }

    def _schema(self):
        props = {}
        for name, spec in project._schema_properties().items():
            if name in self.omit:
                continue
            props[name] = {"type": next(iter(spec))}
        return {"object": "data_source", "id": "ds-1", "properties": props}

    def _search(self, body):
        value = ((body or {}).get("filter") or {}).get("value")
        query = (body or {}).get("query") or ""
        if value == "page":
            found = []
            for page in self.notes + self.digests:
                if project._result_title(page) == query:
                    found.append(page)
            return {
                "object": "list",
                "results": found,
                "has_more": False,
                "next_cursor": None,
            }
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


def _note_title(page):
    return project._result_title(page)


def _digest_text(page):
    parts = []
    for block in page.get("children") or []:
        rich = ((block.get("paragraph") or {}).get("rich_text") or [])
        for item in rich:
            parts.append(item["text"]["content"])
    return "\n".join(parts)


def _raw_event(event_id, at, kind, task="", harness="", summary="", tokens=None, cost=None):
    item = {
        "id": event_id,
        "at": at,
        "kind": kind,
        "run_id": "run-" + event_id,
        "task": task,
        "actor": "Ada",
        "status": "",
        "harness": harness,
        "repo": "DensitySystems/densityrouter",
        "commit": "",
        "summary": summary,
        "hash": "e" * 64,
    }
    if tokens is not None:
        item["tokens"] = tokens
    if cost is not None:
        item["cost"] = cost
    return item


class ProjectRollup(ProjectLedger):
    def _calls(self, fake, method, path):
        return [call for call in fake.calls if call == (method, path)]

    def test_changed_rows_are_patched_once_and_a_second_pass_is_quiet(self):
        events.append_event("run-1", "handoff", task="AGENT-51 " + PAGE, summary="first")
        events.append_event("run-1", "usage", task="AGENT-51 " + PAGE, summary="meter", harness="grok-build")
        events.append_event("run-1", "heartbeat", task="AGENT-51 " + PAGE, summary="beat")
        events.append_event("run-1", "done", task="AGENT-51 " + PAGE, summary="bearer " + SECRET)
        events.append_event("run-2", "claim", task="AGENT-52 " + OTHER, summary="other")
        events.append_event("run-3", "rate", summary="no row")
        fake = FakeNotion()
        self.assertEqual(self._run(fake), 4)
        self.assertEqual(len(fake.row_writes), 2)
        self.assertEqual(len(fake.board_patches), 1)
        spec = fake.board_patches[0]["properties"]
        self.assertEqual(spec["Last event"], {"rich_text": {}})
        self.assertEqual(spec["Event count"], {"number": {"format": "number"}})
        self.assertNotIn("rollup", json.dumps(spec))
        by_page = {page_id: props for page_id, props in fake.row_writes}
        self.assertEqual(by_page[PAGE]["Event count"]["number"], 2)
        self.assertTrue(_rich_of(by_page[PAGE], "Last event").startswith("done "))
        self.assertNotIn(SECRET, json.dumps(by_page[PAGE]))
        self.assertEqual(by_page[OTHER]["Event count"]["number"], 1)
        self.assertEqual(len(fake.notes), 0)
        board = "/v1/data_sources/" + intake._SCOREBOARD_ID
        gets = self._calls(fake, "GET", board)
        self.assertEqual(len(gets), 1)
        again = self._run(fake)
        self.assertEqual(again, 0)
        self.assertEqual(len(fake.row_writes), 2)
        self.assertEqual(self._calls(fake, "GET", board), gets)
        events.append_event("run-4", "revert", task="AGENT-52 " + OTHER, summary="back")
        self.assertEqual(self._run(fake), 1)
        self.assertEqual(len(fake.row_writes), 3)
        self.assertEqual(self._calls(fake, "GET", board), gets)
        self.assertEqual(fake.row_writes[-1][0], OTHER)
        self.assertEqual(fake.row_writes[-1][1]["Event count"]["number"], 2)
        self.assertTrue(_rich_of(fake.row_writes[-1][1], "Last event").startswith("revert "))

    def test_existing_columns_are_not_patched_again(self):
        events.append_event("run-1", "block", task="AGENT-51 " + PAGE, summary="stuck")
        fake = FakeNotion(board_props={
            "Last event": {"type": "rich_text"},
            "Event count": {"type": "number"},
        })
        self.assertEqual(self._run(fake), 1)
        self.assertEqual(fake.board_patches, [])
        self.assertEqual(len(fake.row_writes), 1)
        self.assertEqual(self._state()["columns_ready"], "yes")

    def test_heartbeat_notes_once_until_recovery(self):
        start = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        fake = FakeNotion()
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            with mock.patch("project._now", return_value=start):
                events.append_event("run-1", "dispatch", task="AGENT-51 " + PAGE, summary="go")
                self.assertEqual(project.project(), 1)
            self.assertEqual(project.heartbeat(start + timedelta(minutes=29, seconds=59)), "ok")
            self.assertEqual(fake.notes, [])
            self.assertEqual(project.heartbeat(start + timedelta(minutes=30)), "stale")
            self.assertEqual(project.heartbeat(start + timedelta(minutes=90)), "ok")
            self.assertEqual(len(fake.notes), 1)
            title = _note_title(fake.notes[0])
            self.assertEqual(title, "Scoreboard view is stale since 2026-12-18T12:00:00Z")
            self.assertEqual(fake.notes[0]["parent"]["data_source_id"], intake._NOTES_ID)
            self.assertEqual(_rich_of(fake.notes[0]["properties"], "From"), "project.py")
            caught = start + timedelta(hours=2)
            with mock.patch("project._now", return_value=caught):
                self.assertEqual(project.project(), 0)
            self.assertEqual(len(fake.notes), 1)
            self.assertEqual(project.heartbeat(caught + timedelta(minutes=1)), "recovered")
            self.assertEqual(project.heartbeat(caught + timedelta(minutes=2)), "ok")
            self.assertEqual(len(fake.notes), 2)
            self.assertTrue(_note_title(fake.notes[1]).startswith("Scoreboard view recovered from "))
            stored = self._state()
            stored["last_run"] = "2026-12-18T12:00:00Z"
            stored["stale_open"] = ""
            stored["stale_since"] = ""
            with open(os.path.join(self.tmp, "project-state.json"), "w", encoding="utf-8") as handle:
                json.dump(stored, handle)
            self.assertEqual(project.heartbeat(start + timedelta(minutes=30)), "stale")
            self.assertEqual(project.heartbeat(start + timedelta(minutes=31)), "ok")
            self.assertEqual(len(fake.notes), 2)

    def test_never_run_is_one_stale_note(self):
        fake = FakeNotion()
        moment = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            self.assertEqual(project.heartbeat(moment), "stale")
            self.assertEqual(project.heartbeat(moment), "ok")
        self.assertEqual(len(fake.notes), 1)
        self.assertEqual(
            _note_title(fake.notes[0]),
            "Scoreboard view is stale since no projection has run",
        )
        self.assertNotIn(TOKEN, json.dumps(fake.notes))

    def test_digest_waits_for_regina_midnight_and_writes_once(self):
        early = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)
        late = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)
        self.assertEqual(project._regina_day(early).isoformat(), "2026-12-17")
        self.assertEqual(project._regina_day(late).isoformat(), "2026-12-18")
        directory = os.path.join(self.tmp, "events")
        os.makedirs(directory)
        rows = [
            _raw_event("h17", "2026-12-18T05:30:00.000000Z", "handoff", harness="cursor", summary="bearer " + SECRET),
            _raw_event("d17", "2026-12-18T05:40:00.000000Z", "done", harness="grok-build", summary="shipped"),
            _raw_event("b17", "2026-12-18T05:41:00.000000Z", "block", summary="stuck"),
            _raw_event("r17", "2026-12-18T05:42:00.000000Z", "revert", summary="rolled"),
            _raw_event("u17a", "2026-12-18T05:43:00.000000Z", "usage", harness="grok-build", tokens=10, cost=1.5),
            _raw_event("u17b", "2026-12-18T05:44:00.000000Z", "usage", harness="cursor", tokens=4, cost=2),
            _raw_event("u17c", "2026-12-18T05:45:00.000000Z", "usage", tokens=1, cost=0),
            _raw_event("h18", "2026-12-18T06:30:00.000000Z", "handoff", summary="next day"),
        ]
        with open(os.path.join(directory, "2026-12-18.jsonl"), "w", encoding="utf-8") as handle:
            for item in rows:
                handle.write(json.dumps(item) + "\n")
        fake = FakeNotion()
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            self.assertEqual(project.digest(early), [])
            self.assertEqual(fake.calls, [])
            made = project.digest(late)
            self.assertEqual(made, ["Digest 2026-12-17"])
            self.assertEqual(project.digest(late), [])
            stored = self._state()
            stored["digests"] = ""
            with open(os.path.join(self.tmp, "project-state.json"), "w", encoding="utf-8") as handle:
                json.dump(stored, handle)
            self.assertEqual(project.digest(late), ["Digest 2026-12-17"])
        self.assertEqual(len(fake.digests), 1)
        page = fake.digests[0]
        self.assertEqual(page["parent"]["page_id"], project._PARENT_PAGE)
        self.assertEqual(_note_title(page), "Digest 2026-12-17")
        text = _digest_text(page)
        self.assertIn("Handoffs: 1", text)
        self.assertIn("Done: 1", text)
        self.assertIn("Blocked: 1", text)
        self.assertIn("Reverted: 1", text)
        self.assertIn("h17 cursor", text)
        self.assertNotIn("h18", text)
        self.assertNotIn(SECRET, text)
        self.assertIn("[REDACTED]", text)
        self.assertIn("grok-build: 1 events, tokens 10, cost 1.5", text)
        self.assertIn("cursor: 1 events, tokens 4, cost 2", text)
        self.assertIn("(none): 1 events, tokens 1, cost 0", text)
        self.assertNotIn(TOKEN, text)

    def test_watch_unit_is_separate_from_intake(self):
        watch = os.path.join(ROOT, "ops", "densityrouter-project-watch.service")
        timer = os.path.join(ROOT, "ops", "densityrouter-project-watch.timer")
        with open(watch, encoding="utf-8") as handle:
            service = handle.read()
        with open(timer, encoding="utf-8") as handle:
            schedule = handle.read()
        with open(UNIT, encoding="utf-8") as handle:
            intake_unit = handle.read()
        self.assertIn("project.py --watch", service)
        self.assertNotIn("--watch", intake_unit)
        self.assertIn("EnvironmentFile=", service)
        self.assertIn("OnCalendar=*-*-* *:0/15:00", schedule)
        self.assertNotIn("densityrouter-f1", service)
        source = open(os.path.join(ROOT, "project.py"), encoding="utf-8").read()
        self.assertNotIn("NOTION_TOKEN=", source)
        self.assertIn("America/Regina", source)

    def test_heartbeat_refuses_f1(self):
        target = os.path.join(self.tmp, "densityrouter-f1")
        os.environ["DISPATCH_STATE"] = target
        code = project.main(["--heartbeat"])
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(target))
        self.assertEqual(project.main(["--nope"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
