"""Intake snapshots onto the event chain. Temp DISPATCH_STATE only. No network.
Run: python3 -m unittest tests.test_intake
"""
import email.message
import io
import json, os, shutil, sys, tempfile, unittest
from unittest import mock
import urllib.error
import urllib.request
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
        emitted = intake.ingest(self._stage())
        self.assertEqual([row["kind"] for row in emitted], [
            "handoff", "status", "claim", "block", "done", "note",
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


def _rich(text):
    return {
        "type": "rich_text",
        "rich_text": [{"type": "text", "plain_text": text, "text": {"content": text}}],
    }


def _title(parts):
    return {
        "type": "title",
        "title": [{"type": "text", "plain_text": part, "text": {"content": part}} for part in parts],
    }


def _status(name):
    return {"type": "status", "status": {"name": name}}


def _uid(number):
    return {"type": "unique_id", "unique_id": {"prefix": "AGENT", "number": number}}


def _page(page_id, edited, props):
    return {
        "object": "page",
        "id": page_id,
        "archived": False,
        "in_trash": False,
        "last_edited_time": edited,
        "properties": props,
    }


class _Resp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeNotion:
    """In-memory Notion. urlopen never touches the network."""

    def __init__(self, boards, notes, schema=True, split=False):
        self.boards = boards
        self.notes = notes
        self.schema = schema
        self.split = split
        self.calls = []
        self.page_patches = []
        self.schema_patches = []

    def urlopen(self, req, timeout=None):
        body = None
        if req.data:
            body = json.loads(req.data.decode("utf-8"))
        path = req.full_url.split("https://api.notion.com", 1)[-1]
        self.calls.append((req.get_method(), path, body))
        scoreboard = "/v1/data_sources/" + intake._SCOREBOARD_ID
        notes = "/v1/data_sources/" + intake._NOTES_ID
        if req.get_method() == "GET" and path == scoreboard:
            props = {"Task": {"type": "title"}}
            if self.schema:
                props["Run ID"] = {"type": "rich_text", "rich_text": {}}
            return _Resp({"properties": props})
        if req.get_method() == "PATCH" and path == scoreboard:
            self.schema_patches.append(body)
            self.schema = True
            return _Resp({"id": intake._SCOREBOARD_ID})
        if req.get_method() == "POST" and path == scoreboard + "/query":
            return _Resp(self._query(self.boards, body, True))
        if req.get_method() == "POST" and path == notes + "/query":
            return _Resp(self._query(self.notes, body, False))
        if req.get_method() == "PATCH" and path.startswith("/v1/pages/"):
            self._patch(path[len("/v1/pages/"):], body)
            return _Resp({"object": "page"})
        raise AssertionError("unexpected call")

    def _query(self, pages, body, split_ok):
        chosen = list(pages)
        filt = (body or {}).get("filter")
        if filt:
            after = filt["last_edited_time"]["after"]
            chosen = [page for page in chosen if page["last_edited_time"] > after]
        cursor = (body or {}).get("start_cursor")
        if self.split and split_ok:
            if not cursor:
                return {
                    "object": "list",
                    "results": chosen[:1],
                    "has_more": True,
                    "next_cursor": "cur-1",
                }
            if cursor != "cur-1":
                raise AssertionError("bad cursor")
            return {
                "object": "list",
                "results": chosen[1:],
                "has_more": False,
                "next_cursor": None,
            }
        return {"object": "list", "results": chosen, "has_more": False, "next_cursor": None}

    def _patch(self, page_id, body):
        run_id = body["properties"]["Run ID"]["rich_text"][0]["text"]["content"]
        self.page_patches.append((page_id, run_id))
        for page in self.boards:
            if page["id"] != page_id:
                continue
            if intake._run_text(page):
                raise AssertionError("overwrite")
            page["properties"]["Run ID"] = _rich(run_id)
            page["last_edited_time"] = "2026-04-02T00:00:00.000Z"


class IntakeLive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._prev = os.environ.get("DISPATCH_STATE")
        self._token = os.environ.get("NOTION_TOKEN")
        os.environ["DISPATCH_STATE"] = self.tmp
        os.environ["NOTION_TOKEN"] = "ntn_testtokenvalue"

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

    def _state(self):
        with open(os.path.join(self.tmp, "intake-state.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def _queries(self, fake, source_id):
        path = "/v1/data_sources/" + source_id + "/query"
        return [call for call in fake.calls if call[0] == "POST" and call[1] == path]

    def test_live_maps_filters_and_second_pass_writes_nothing(self):
        empty_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        kept_id = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        note_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        kept_run = "run-aabbccddeeff0011"
        boards = [
            _page(empty_id, "2026-04-01T00:00:00.000Z", {
                "ID": _uid(7),
                "Task": _title(["Sketch", " intake"]),
                "Status": _status("Ready"),
                "Claimed by": _rich(""),
                "Last update": _rich("opened"),
                "Repo": _rich("DensitySystems/densityrouter"),
                "Run ID": _rich(""),
            }),
            _page(kept_id, "2026-04-01T00:30:00.000Z", {
                "ID": _uid(8),
                "Task": _title(["Wire the claim path"]),
                "Status": _status("In progress"),
                "Claimed by": _rich("Casey Quinn"),
                "Last update": _rich("claimed"),
                "Repo": _rich("DensitySystems/densityrouter"),
                "Run ID": _rich(kept_run),
            }),
        ]
        notes = [
            _page(note_id, "2026-04-01T01:00:00.000Z", {
                "Note": _title(["Looks clear"]),
                "From": _rich("Riley Chen"),
                "Status": _status("New"),
                "Details": _rich("detail"),
                "Date": {"type": "created_time", "created_time": "1999-01-01T00:00:00.000Z"},
                "Related task": {
                    "type": "relation",
                    "relation": [{"id": kept_id}],
                    "has_more": False,
                },
            }),
        ]
        fake = FakeNotion(boards, notes)
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            emitted = intake.live()
        self.assertEqual([row["kind"] for row in emitted], ["handoff", "status", "claim", "note"])
        handoff, status, claim, noted = emitted
        self.assertEqual(handoff["task"], "AGENT-7 " + empty_id)
        self.assertEqual(handoff["status"], "Ready")
        self.assertEqual(handoff["actor"], "")
        self.assertEqual(handoff["summary"], "Sketch intake")
        self.assertEqual(handoff["repo"], "DensitySystems/densityrouter")
        self.assertRegex(handoff["run_id"], r"^run-[0-9a-f]{16}$")
        self.assertNotEqual(handoff["run_id"], kept_run)
        self.assertEqual(status["task"], "AGENT-8 " + kept_id)
        self.assertEqual(status["status"], "In progress")
        self.assertEqual(status["actor"], "Casey Quinn")
        self.assertEqual(status["run_id"], kept_run)
        self.assertEqual(claim["kind"], "claim")
        self.assertEqual(claim["run_id"], kept_run)
        self.assertEqual(claim["actor"], "Casey Quinn")
        self.assertEqual(noted["task"], "AGENT-8 " + note_id)
        self.assertNotIn(kept_id, noted["task"])
        self.assertEqual(noted["actor"], "Riley Chen")
        self.assertEqual(noted["summary"], "Looks clear")
        self.assertEqual(noted["run_id"], kept_run)
        self.assertEqual(noted["repo"], "")
        state = self._state()
        self.assertEqual(state[note_id]["edit_time"], "2026-04-01T01:00:00.000Z")
        self.assertEqual(state[note_id]["fields"]["related row"], "AGENT-8")
        self.assertEqual(state[note_id]["fields"]["Details"], "detail")
        self.assertEqual(state[empty_id]["fields"]["Last update"], "opened")
        self.assertEqual(state[empty_id]["run_id"], handoff["run_id"])
        self.assertEqual(state["watermark"], "2026-04-01T01:00:00.000Z")
        self.assertEqual(fake.schema_patches, [])
        self.assertEqual(fake.page_patches, [(empty_id, handoff["run_id"])])
        first_board = self._queries(fake, intake._SCOREBOARD_ID)
        first_notes = self._queries(fake, intake._NOTES_ID)
        self.assertEqual(len(first_board), 1)
        self.assertEqual(len(first_notes), 1)
        self.assertNotIn("filter", first_board[0][2])
        self.assertNotIn("start_cursor", first_board[0][2])
        self.assertNotIn("filter", first_notes[0][2])
        count = self._chain_count()
        self.assertEqual(count, len(emitted))
        marked = len(fake.calls)
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            second = intake.live()
        self.assertEqual(second, [])
        self.assertEqual(self._chain_count(), count)
        self.assertEqual(fake.page_patches, [(empty_id, handoff["run_id"])])
        self.assertEqual(fake.schema_patches, [])
        second_board = self._queries(fake, intake._SCOREBOARD_ID)[1:]
        second_notes = self._queries(fake, intake._NOTES_ID)[1:]
        self.assertEqual(len(second_board), 1)
        self.assertEqual(len(second_notes), 1)
        expected = {
            "timestamp": "last_edited_time",
            "last_edited_time": {"after": "2026-04-01T01:00:00.000Z"},
        }
        self.assertEqual(second_board[0][2]["filter"], expected)
        self.assertEqual(second_notes[0][2]["filter"], expected)
        self.assertNotIn("start_cursor", second_board[0][2])
        self.assertEqual(self._state()["watermark"], "2026-04-02T00:00:00.000Z")
        self.assertEqual(len(fake.calls) - marked > 0, True)
        self.assertTrue(events.verify_chain())
        notes[0]["last_edited_time"] = "2026-04-03T00:00:00.000Z"
        notes[0]["properties"]["Details"] = _rich("edited detail")
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            third = intake.live()
        self.assertEqual(len(third), 1)
        self.assertEqual(third[0]["kind"], "note")
        self.assertEqual(third[0]["task"], "AGENT-8 " + note_id)
        self.assertNotIn(kept_id, third[0]["task"])
        self.assertEqual(third[0]["summary"], "Looks clear")
        self.assertEqual(fake.page_patches, [(empty_id, handoff["run_id"])])

    def test_pagination_repeats_the_same_filter(self):
        early = "2026-03-01T00:00:00.000Z"
        with open(os.path.join(self.tmp, "intake-state.json"), "w", encoding="utf-8") as handle:
            json.dump({"watermark": early}, handle)
            handle.write("\n")
        boards = []
        for number, page_id, stamp in (
            (1, "11111111-1111-1111-1111-111111111111", "2026-04-01T00:00:00.000Z"),
            (2, "22222222-2222-2222-2222-222222222222", "2026-04-01T02:00:00.000Z"),
        ):
            boards.append(_page(page_id, stamp, {
                "ID": _uid(number),
                "Task": _title(["Row %s" % number]),
                "Status": _status("Ready"),
                "Claimed by": _rich(""),
                "Last update": _rich(""),
                "Repo": _rich("DensitySystems/densityrouter"),
                "Run ID": _rich(""),
            }))
        fake = FakeNotion(boards, [], split=True)
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            emitted = intake.live()
        self.assertEqual([row["kind"] for row in emitted], ["handoff", "handoff"])
        board_queries = self._queries(fake, intake._SCOREBOARD_ID)
        note_queries = self._queries(fake, intake._NOTES_ID)
        self.assertEqual(len(board_queries), 2)
        self.assertEqual(len(note_queries), 1)
        filt = {
            "timestamp": "last_edited_time",
            "last_edited_time": {"after": early},
        }
        self.assertEqual(board_queries[0][2]["filter"], filt)
        self.assertNotIn("start_cursor", board_queries[0][2])
        self.assertEqual(board_queries[1][2]["filter"], filt)
        self.assertEqual(board_queries[1][2]["start_cursor"], "cur-1")
        self.assertEqual(note_queries[0][2]["filter"], filt)
        self.assertEqual(len(fake.page_patches), 2)
        posted = [call for call in fake.calls if call[0] == "POST"]
        self.assertEqual(len(posted), 3)
        for call in posted:
            self.assertIn("filter", call[2])

    def test_run_id_property_is_added_without_touching_others(self):
        fake = FakeNotion([], [], schema=False)
        with mock.patch("urllib.request.urlopen", fake.urlopen):
            emitted = intake.live()
        self.assertEqual(emitted, [])
        self.assertEqual(fake.schema_patches, [{
            "properties": {"Run ID": {"rich_text": {}}},
        }])
        self.assertEqual(fake.page_patches, [])
        self.assertEqual(len(self._queries(fake, intake._SCOREBOARD_ID)), 1)
        self.assertEqual(len(self._queries(fake, intake._NOTES_ID)), 1)

    def test_token_cannot_appear_in_an_error_string(self):
        token = os.environ["NOTION_TOKEN"]
        leaked = "secret_othervalue"
        blob = ("nope Authorization: Bearer %s %s" % (token, leaked)).encode("utf-8")

        def urlopen(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url,
                403,
                "forbidden",
                email.message.EmailMessage(),
                io.BytesIO(blob),
            )

        stderr = io.StringIO()
        with mock.patch("urllib.request.urlopen", urlopen):
            with mock.patch("sys.stderr", stderr):
                code = intake.main(["--live"])
        text = stderr.getvalue()
        self.assertEqual(code, 1)
        self.assertNotIn("ntn_", text)
        self.assertNotIn("secret_", text)
        self.assertNotIn(token, text)
        self.assertNotIn(leaked, text)
        self.assertIn("403", text)

    def test_folder_pass_keeps_watermark_and_appends_once(self):
        with open(os.path.join(self.tmp, "intake-state.json"), "w", encoding="utf-8") as handle:
            json.dump({"watermark": "2026-01-01T00:00:00.000Z"}, handle)
            handle.write("\n")
        folder = os.path.join(self.tmp, "snaps")
        os.makedirs(folder)
        for name in sorted(os.listdir(INTAKE)):
            if name.endswith(".json"):
                shutil.copy(os.path.join(INTAKE, name), os.path.join(folder, name))

        def urlopen(req, timeout=None):
            raise AssertionError("network")

        with mock.patch("urllib.request.urlopen", urlopen):
            first = intake.ingest(folder)
            second = intake.ingest(folder)
        self.assertGreater(len(first), 0)
        self.assertEqual(second, [])
        self.assertEqual(self._state()["watermark"], "2026-01-01T00:00:00.000Z")
        self.assertEqual(self._chain_count(), len(first))
        self.assertTrue(events.verify_chain())


if __name__ == "__main__":
    unittest.main(verbosity=2)
