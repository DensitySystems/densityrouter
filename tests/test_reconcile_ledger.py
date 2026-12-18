"""Report-only ledger reconcile. Temp directories only. No network and no git write.
Run: python3 -m unittest tests.test_reconcile_ledger
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "ops"))
import events as E
import intake
import reconcile_ledger as R

DAY = "2026-12-17"
PRIOR = "2026-12-16"
GENESIS = "0" * 64
SECRET = "bearer ntn_abcdefghijklmnopqrstuvwxyz"


def _event(day, prev, kind="note", token="00000001", summary="routing token stays"):
    row = {key: "" for key in E.KEYS}
    row["v"] = 1
    row["id"] = day.replace("-", "") + "T120000000000Z-" + token
    row["at"] = day + "T12:00:00.000000Z"
    row["run_id"] = "run-1"
    row["kind"] = kind
    row["packet_sha12"] = "abc123def456"
    row["commit"] = "0123456789abcdef0123456789abcdef01234567"
    row["summary"] = summary
    row["prev"] = prev
    row["tokens"] = None
    row["cost"] = None
    row["hash"] = E.event_hash(row)
    return row


def _dump(rows):
    lines = []
    for row in rows:
        lines.append(json.dumps(
            {key: row[key] for key in E.KEYS},
            ensure_ascii=False,
            separators=(",", ":"),
        ))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _chain(kinds):
    prev = GENESIS
    rows = []
    for index, kind in enumerate(kinds):
        row = _event(DAY, prev, kind=kind, token="%08x" % (index + 1))
        rows.append(row)
        prev = row["hash"]
    return rows


class Notion:
    def __init__(self):
        self.calls = []
        self.by_day = []
        self.by_title = {}
        self.fail_relation = False
        self.blow = ""
        self.pages = []

    def __call__(self, method, path, body):
        self.calls.append((method, path, json.loads(json.dumps(body))))
        if self.blow and path != "/v1/pages":
            raise intake.NotionError(self.blow)
        if path.endswith("/query"):
            filt = body.get("filter") or {}
            title = filt.get("title") if isinstance(filt.get("title"), dict) else None
            if title and "equals" in title:
                return {"results": self.by_title.get(title["equals"], []), "has_more": False}
            return {"results": list(self.by_day), "has_more": False}
        if path == "/v1/pages":
            if self.blow:
                raise intake.NotionError(self.blow)
            if self.fail_relation and "Related task" in body["properties"]:
                raise intake.NotionError("Notion HTTP 400 relation")
            self.pages.append(body)
            return {"url": "https://app.notion.com/p/reconcile-note"}
        raise AssertionError(path)


def _page(event_id):
    return {
        "properties": {
            "Event": {"type": "title", "title": [{"plain_text": event_id}]},
        },
    }


class ReconcileDay(unittest.TestCase):
    def setUp(self):
        self._env = {
            key: os.environ.get(key)
            for key in (
                "DENSITYROUTER_CONFIG",
                "DENSITYROUTER_DEFAULTS",
                "DENSITYROUTER_EVENTS_SOURCE",
                "DENSITYROUTER_EVENTS_COPY",
                "DENSITYROUTER_EVENTS_REPO",
                "DISPATCH_STATE",
                "NOTION_TOKEN",
            )
        }
        os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
        os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
        self.tmp = tempfile.mkdtemp()
        self.ledger = os.path.join(self.tmp, "ledger")
        self.copy = os.path.join(self.tmp, "repo", "events")
        os.makedirs(self.ledger)
        os.makedirs(self.copy)
        self.notion = Notion()

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp)

    def _write(self, folder, name, blob):
        path = os.path.join(folder, name)
        with open(path, "wb") as handle:
            handle.write(blob)
        return path

    def _put(self, rows, copy_rows=None):
        blob = _dump(rows)
        other = blob if copy_rows is None else _dump(copy_rows)
        ledger_path = self._write(self.ledger, DAY + ".jsonl", blob)
        copy_path = self._write(self.copy, DAY + ".jsonl", other)
        return ledger_path, copy_path, blob, other

    def _run(self, **kwargs):
        kwargs.setdefault("request", self.notion)
        kwargs.setdefault("source_id", "src-1")
        kwargs.setdefault("ledger_head", "a" * 40)
        kwargs.setdefault("copy_head", "b" * 40)
        return R.reconcile_day(DAY, self.ledger, self.copy, **kwargs)

    def _bytes(self, path):
        with open(path, "rb") as handle:
            return handle.read()

    def test_files_in_sync_and_milestones_present_skip_the_note(self):
        rows = _chain(["done", "heartbeat"])
        self._put(rows)
        self.notion.by_day = [_page(rows[0]["id"])]
        before = os.listdir(self.ledger) + os.listdir(self.copy)
        report = self._run()
        self.assertFalse(report["off"])
        self.assertEqual(report["note"], "")
        self.assertEqual(report["notion"], "ok")
        self.assertEqual(self.notion.pages, [])
        self.assertEqual(before, os.listdir(self.ledger) + os.listdir(self.copy))
        text = R.render(report)
        self.assertIn("in sync", text)
        self.assertNotIn(SECRET, text)

    def test_missing_from_git_posts_one_note_and_leaves_files(self):
        rows = _chain(["note", "note"])
        ledger_path, copy_path, ledger_blob, _copy_blob = self._put(rows, rows[:1])
        report = self._run()
        self.assertTrue(report["off"])
        self.assertEqual(report["missing_git"], [rows[1]["id"]])
        self.assertEqual(report["note"], "https://app.notion.com/p/reconcile-note")
        self.assertEqual(len(self.notion.pages), 1)
        page = self.notion.pages[0]
        self.assertEqual(page["parent"]["data_source_id"], intake._NOTES_ID)
        self.assertEqual(page["properties"]["From"]["rich_text"][0]["text"]["content"], "Grok Build")
        self.assertEqual(page["properties"]["Status"]["status"]["name"], "New")
        self.assertIn(rows[1]["id"], page["properties"]["Details"]["rich_text"][0]["text"]["content"])
        self.assertEqual(self._bytes(ledger_path), ledger_blob)
        self.assertNotEqual(self._bytes(copy_path), ledger_blob)
        self.assertNotIn(SECRET, page["properties"]["Details"]["rich_text"][0]["text"]["content"])

    def test_missing_milestone_from_agent_events(self):
        rows = _chain(["done"])
        self._put(rows)
        report = self._run()
        self.assertEqual(report["missing_notion"], [rows[0]["id"]])
        self.assertTrue(report["off"])
        self.assertEqual(len(self.notion.pages), 1)
        titles = [call[2]["filter"].get("property") for call in self.notion.calls if call[1].endswith("/query")]
        self.assertEqual(titles, ["At", "Event"])

    def test_title_lookup_covers_a_date_filter_miss(self):
        rows = _chain(["claim"])
        self._put(rows)
        self.notion.by_title[rows[0]["id"]] = [_page(rows[0]["id"])]
        report = self._run()
        self.assertFalse(report["off"])
        self.assertEqual(report["missing_notion"], [])
        self.assertEqual(self.notion.pages, [])

    def test_heartbeat_is_not_a_notion_gap(self):
        rows = _chain(["heartbeat", "usage"])
        self._put(rows)
        report = self._run()
        self.assertFalse(report["off"])
        self.assertEqual(self.notion.calls, [])

    def test_broken_prev_is_out_of_hash_order(self):
        rows = _chain(["done", "done"])
        broken = json.loads(json.dumps(rows[1]))
        broken["prev"] = GENESIS
        broken["hash"] = E.event_hash(broken)
        self._put([rows[0], broken])
        self.notion.by_day = [_page(rows[0]["id"]), _page(broken["id"])]
        report = self._run()
        self.assertTrue(report["off"])
        self.assertTrue(any("prev is not the previous hash" in line for line in report["order"]))

    def test_stored_hash_mismatch(self):
        rows = _chain(["done"])
        bad = dict(rows[0])
        bad["hash"] = "f" * 64
        self._put([bad], [bad])
        report = self._run(files_only=True, post=False)
        self.assertTrue(any("stored hash does not match" in line for line in report["order"]))
        self.assertEqual(self.notion.calls, [])

    def test_same_id_different_hash_is_out_of_order(self):
        rows = _chain(["done", "done"])
        changed = _event(DAY, rows[0]["hash"], kind="done", token="00000002", summary="other summary")
        self._put(rows, [rows[0], changed])
        self.notion.by_day = [_page(rows[0]["id"]), _page(rows[1]["id"])]
        report = self._run()
        self.assertTrue(any(rows[1]["id"] + " hash differs" == line for line in report["order"]))
        self.assertEqual(report["missing_git"], [])

    def test_notion_error_does_not_leak_the_token(self):
        rows = _chain(["error"])
        self._put(rows)
        self.notion.blow = "Notion HTTP 500 " + SECRET
        os.environ["NOTION_TOKEN"] = SECRET.split()[-1]
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            report = self._run()
            print(R.scrub(R.render(report)))
        self.assertEqual(report["notion"], "unread")
        self.assertTrue(report["off"])
        self.assertEqual(report["note"], "")
        self.assertNotIn("ntn_", out.getvalue())
        self.assertNotIn("ntn_", err.getvalue())
        self.assertEqual(self.notion.pages, [])

    def test_dry_run_does_not_post(self):
        rows = _chain(["note"])
        self._put(rows, [])
        report = self._run(post=False)
        self.assertTrue(report["off"])
        self.assertEqual(report["note"], "")
        self.assertEqual(self.notion.pages, [])

    def test_files_only_does_not_call_notion(self):
        rows = _chain(["done"])
        self._put(rows, [])
        report = self._run(files_only=True)
        self.assertTrue(report["off"])
        self.assertEqual(report["notion"], "skipped")
        self.assertEqual(report["missing_notion"], [])
        self.assertEqual(self.notion.calls, [])
        self.assertEqual(self.notion.pages, [])
        self.assertIn("Agent Events not checked", R.render(report))

    def test_relation_retry_drops_related_task(self):
        rows = _chain(["block"])
        self._put(rows, [])
        self.notion.fail_relation = True
        report = self._run()
        self.assertEqual(report["note"], "https://app.notion.com/p/reconcile-note")
        self.assertEqual(len(self.notion.pages), 1)
        self.assertNotIn("Related task", self.notion.pages[0]["properties"])

    def test_git_extra_is_off_and_sources_stay_byte_for_byte(self):
        rows = _chain(["rate"])
        copy_path = self._write(self.copy, DAY + ".jsonl", _dump(rows))
        before_copy = self._bytes(copy_path)
        report = self._run()
        self.assertEqual(report["extra_git"], [rows[0]["id"]])
        self.assertFalse(os.path.exists(os.path.join(self.ledger, DAY + ".jsonl")))
        self.assertEqual(self._bytes(copy_path), before_copy)

    def test_empty_day_is_in_sync(self):
        report = self._run()
        self.assertFalse(report["off"])
        self.assertEqual(report["notion"], "ok")
        self.assertEqual(self.notion.calls, [])

    def test_prior_day_link_is_checked(self):
        rows = _chain(["dispatch"])
        prior = _event(PRIOR, GENESIS, kind="note", token="00000009")
        self._write(self.ledger, PRIOR + ".jsonl", _dump([prior]))
        self._write(self.copy, PRIOR + ".jsonl", _dump([prior]))
        self._put(rows)
        self.notion.by_day = [_page(rows[0]["id"])]
        report = self._run()
        self.assertTrue(any("prev is not the previous hash" in line for line in report["order"]))

    def test_commit_hash_survives_scrub_and_a_token_does_not(self):
        head = "a" * 40
        os.environ["NOTION_TOKEN"] = "ntn_abcdefghijklmnopqrstuvwxyz"
        text = R.scrub("ledger " + head + " " + SECRET)
        self.assertIn(head, text)
        self.assertNotIn("ntn_", text)
        self.assertNotIn("bearer", text.lower())

    def test_summary_secret_is_not_in_the_report(self):
        row = _event(DAY, GENESIS, kind="done", summary=SECRET)
        self._put([row], [])
        report = self._run(files_only=True, post=False)
        text = R.render(report)
        self.assertNotIn("ntn_", text)
        self.assertNotIn("bearer", text.lower())
        self.assertIn(row["id"], text)

    def test_absent_database_lists_milestones_and_does_not_create_one(self):
        rows = _chain(["revert"])
        self._put(rows)
        report = self._run(source_id="")
        self.assertEqual(report["notion"], "absent")
        self.assertEqual(report["missing_notion"], [rows[0]["id"]])
        self.assertEqual(self.notion.pages[0]["parent"]["type"], "data_source_id")
        self.assertNotIn("/v1/databases", [call[1] for call in self.notion.calls])

    def test_timer_runs_after_the_mirror_unit(self):
        timer = os.path.join(ROOT, "ops", "densityrouter-events-reconcile.timer")
        service = os.path.join(ROOT, "ops", "densityrouter-events-reconcile.service")
        publish = os.path.join(ROOT, "ops", "densityrouter-events-publish.timer")
        with open(timer, encoding="utf-8") as handle:
            timer_text = handle.read()
        with open(service, encoding="utf-8") as handle:
            service_text = handle.read()
        with open(publish, encoding="utf-8") as handle:
            publish_text = handle.read()
        self.assertIn("OnCalendar=*-*-* 00:50:00", timer_text)
        self.assertIn("OnCalendar=*-*-* 00:20:00", publish_text)
        self.assertIn("reconcile_ledger.py", service_text)
        self.assertIn("EnvironmentFile=", service_text)
        self.assertIn("DENSITYROUTER_EVENTS_REPO=", service_text)
        self.assertNotIn("ntn_", service_text)
        self.assertNotIn("ExecStartPre=", service_text)

    def test_main_files_only_reads_the_env_dirs(self):
        rows = _chain(["commit"])
        self._put(rows)
        os.environ["DENSITYROUTER_EVENTS_SOURCE"] = self.ledger
        os.environ["DENSITYROUTER_EVENTS_COPY"] = self.copy
        os.environ.pop("NOTION_TOKEN", None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = R.main(["--day", DAY, "--files-only"])
        self.assertEqual(code, 0)
        self.assertIn("files in sync", out.getvalue())
        self.assertIn("Agent Events not checked", out.getvalue())
        self.assertNotIn(self.tmp, out.getvalue())

    def test_main_dry_run_exits_nonzero_when_off_and_does_not_need_a_token(self):
        rows = _chain(["note"])
        self._put(rows, [])
        os.environ["DENSITYROUTER_EVENTS_SOURCE"] = self.ledger
        os.environ["DENSITYROUTER_EVENTS_COPY"] = self.copy
        os.environ.pop("NOTION_TOKEN", None)

        def _boom():
            raise AssertionError("token read")

        original = R.live_request
        R.live_request = _boom
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = R.main(["--day", DAY, "--dry-run", "--files-only"])
        finally:
            R.live_request = original
        self.assertEqual(code, 1)
        self.assertIn("off", out.getvalue())
        self.assertNotIn(self.tmp, out.getvalue())


if __name__ == "__main__":
    unittest.main()
