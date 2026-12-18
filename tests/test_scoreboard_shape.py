"""Same Scoreboard id, title, and status from both readers.

One fixture per client. The 2022-06-28 database query and the 2025-09-03
data source query both stay. Fixtures hold no token.
Run: python3 -m unittest tests.test_scoreboard_shape
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "mcp"))

import intake
import server as mcp_server

BOARD = os.path.join(HERE, "fixtures", "scoreboard")
DATABASE_FIXTURE = os.path.join(BOARD, "database-2022-06-28.json")
SOURCE_FIXTURE = os.path.join(BOARD, "data-source-2025-09-03.json")
PAGE_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
EXPECTED = {
    "id": "AGENT-92",
    "title": "[Grok] Router MCP 7: same Scoreboard shape",
    "status": "Backlog",
}
READER = "fixture-reader"


def _load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


class _Resp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _headers(req):
    found = {}
    for key, value in req.header_items():
        found[key.lower()] = value
    return found


class ScoreboardShape(unittest.TestCase):
    def test_fixtures_share_id_title_and_status(self):
        database = _load(DATABASE_FIXTURE)
        source = _load(SOURCE_FIXTURE)
        database_page = database["results"][0]
        source_page = source["results"][0]
        self.assertEqual(database_page["id"], PAGE_ID)
        self.assertEqual(source_page["id"], PAGE_ID)
        self.assertEqual(database_page["parent"]["type"], "database_id")
        self.assertEqual(source_page["parent"]["type"], "data_source_id")
        left = intake.scoreboard_shape(database_page)
        right = intake.scoreboard_shape(source_page)
        self.assertEqual(left, EXPECTED)
        self.assertEqual(right, EXPECTED)
        self.assertEqual(left, right)

    def test_both_call_sites_return_the_same_shape(self):
        database = _load(DATABASE_FIXTURE)
        source = _load(SOURCE_FIXTURE)
        seen = []

        def urlopen(req, timeout=None):
            seen.append(req)
            path = req.full_url.split("https://api.notion.com", 1)[-1]
            if path == "/v1/databases/" + mcp_server.SCOREBOARD_DB + "/query":
                return _Resp(database)
            if path == "/v1/data_sources/" + intake._SCOREBOARD_ID + "/query":
                return _Resp(source)
            raise AssertionError("unexpected scoreboard call")

        previous = os.environ.get("NOTION_TOKEN")
        os.environ["NOTION_TOKEN"] = READER
        try:
            with mock.patch("urllib.request.urlopen", urlopen):
                rows = mcp_server._query_scoreboard(READER)
                pages = intake._query_pages(intake._SCOREBOARD_ID, "")
        finally:
            if previous is None:
                os.environ.pop("NOTION_TOKEN", None)
            else:
                os.environ["NOTION_TOKEN"] = previous

        self.assertEqual(len(rows), 1)
        self.assertEqual(len(pages), 1)
        row = rows[0]
        snap = intake._board_snapshot(pages[0])
        self.assertEqual(
            {"id": row["id"], "title": row["title"], "status": row["status"]},
            EXPECTED,
        )
        self.assertEqual(
            {"id": snap["id"], "title": snap["title"], "status": snap["status"]},
            EXPECTED,
        )
        self.assertEqual(row["ID"], EXPECTED["id"])
        self.assertEqual(row["Task"], EXPECTED["title"])
        self.assertEqual(row["Status"], EXPECTED["status"])
        self.assertEqual(snap["ID"], EXPECTED["id"])
        self.assertEqual(snap["Task"], EXPECTED["title"])
        self.assertEqual(snap["Status"], EXPECTED["status"])
        self.assertEqual(row["Claimed by"], "fixture seat")
        self.assertEqual(row["Last update"], "shape lock")
        self.assertEqual(row["Run ID"], "run-0123456789abcdef")
        self.assertEqual(snap["page id"], PAGE_ID)
        self.assertEqual(snap["Repo"], "DensitySystems/densityrouter")
        self.assertEqual(snap["edit time"], "2026-12-18T00:00:00.000Z")
        self.assertEqual(len(seen), 2)
        paths = []
        versions = []
        for req in seen:
            paths.append(req.full_url.split("https://api.notion.com", 1)[-1])
            headers = _headers(req)
            versions.append(headers.get("notion-version"))
            auth = headers.get("authorization", "")
            self.assertTrue(auth.startswith("Bearer "))
            self.assertNotIn("ntn_", auth)
            self.assertEqual(req.get_method(), "POST")
        self.assertIn("/v1/databases/" + mcp_server.SCOREBOARD_DB + "/query", paths)
        self.assertIn("/v1/data_sources/" + intake._SCOREBOARD_ID + "/query", paths)
        self.assertEqual(sorted(versions), ["2022-06-28", "2025-09-03"])

    def test_both_call_sites_remain_in_source(self):
        with open(os.path.join(ROOT, "intake.py"), encoding="utf-8") as handle:
            intake_src = handle.read()
        with open(os.path.join(ROOT, "mcp", "server.py"), encoding="utf-8") as handle:
            mcp_src = handle.read()
        self.assertIn("def _query_pages(", intake_src)
        self.assertIn("def scoreboard_shape(", intake_src)
        self.assertIn("/v1/data_sources/", intake_src)
        self.assertIn('_NOTION_VERSION = "2025-09-03"', intake_src)
        self.assertIn("def _query_scoreboard(", mcp_src)
        self.assertIn("/v1/databases/", mcp_src)
        self.assertIn('NOTION_VERSION = "2022-06-28"', mcp_src)
        self.assertIn("scoreboard_shape", mcp_src)

    def test_fixtures_hold_no_token(self):
        for path in (DATABASE_FIXTURE, SOURCE_FIXTURE):
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertNotIn("ntn_", text)
            self.assertNotIn("secret_", text)
            self.assertNotIn("Bearer ", text)
            self.assertNotIn("NOTION_TOKEN=", text)


if __name__ == "__main__":
    unittest.main()
