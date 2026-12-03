"""Metering ledger. Temp files only. No real CLI and no live state directory.
Run: python3 -m unittest tests.test_meter_ledger
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
sys.path.insert(0, ROOT)
import drconfig as C
import meter_ledger as M
import usage_layer as U
from http.server import ThreadingHTTPServer
import panel

USER = "user_abc12345"


class MeterLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ledger = os.path.join(self.tmp, "usage-ledger.jsonl")
        self.meter = os.path.join(self.tmp, "meter-ledger.jsonl")
        self._env = {k: os.environ.get(k) for k in ("DENSITYROUTER_CONFIG", "USAGE_LEDGER", "METER_LEDGER", "DISPATCH_STATE")}
        os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
        os.environ["USAGE_LEDGER"] = self.ledger
        os.environ["METER_LEDGER"] = self.meter
        os.environ["DISPATCH_STATE"] = self.tmp
        C._CACHE["key"] = None
        self._run = subprocess.run
        self.httpd = ThreadingHTTPServer((panel.HOST, 0), panel.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        subprocess.run = self._run
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        C._CACHE["key"] = None
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _request(self, method, path, obj=None, headers=None):
        url = "http://%s:%s%s" % (panel.HOST, self.port, path)
        data = None if obj is None else json.dumps(obj).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        last = None
        for _ in range(20):
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status, resp.read()
            except urllib.error.HTTPError as exc:
                try:
                    return exc.code, exc.read()
                finally:
                    exc.close()
            except urllib.error.URLError as exc:
                last = exc
                time.sleep(0.05)
        raise last

    def _json(self, method, path, obj=None, headers=None):
        code, raw = self._request(method, path, obj, headers)
        return code, json.loads(raw.decode("utf-8"))

    def _lines(self, path):
        with open(path, encoding="utf-8") as handle:
            return [line for line in handle.read().splitlines() if line.strip()]

    def test_usage_log_writes_who_where_and_under(self):
        U.append_row({
            "ts": "2026-10-29T12:00:00-06:00",
            "request_id": "req-1",
            "bot_id": "dispatch",
            "harness": "grok-build",
            "screen_tail": "secret screen",
            "pre": {"pools": {"weekly": {"remaining_pct": 72}}},
            "post": {"pools": {"weekly": {"remaining_pct": 70}}},
        }, self.ledger)
        usage = self._lines(self.ledger)
        self.assertEqual(len(usage), 1)
        self.assertIn("secret screen", usage[0])
        meter = [json.loads(line) for line in self._lines(self.meter)]
        self.assertEqual(len(meter), 1)
        row = meter[0]
        self.assertEqual(set(row), set(M.FIELDS))
        self.assertEqual(row["event"], "usage")
        self.assertEqual(row["user"], "dispatch")
        self.assertEqual(row["under"], "grok-build")
        self.assertTrue(row["where"].endswith(":grok-build"))
        self.assertEqual(row["instance"], "req-1")
        self.assertNotIn("secret", json.dumps(row))
        self.assertNotIn("remaining_pct", json.dumps(row))
        board = U.usage_board(self.ledger)
        self.assertNotIn("users", board)
        card = next(item for item in board["harnesses"] if item["harness"] == "grok-build")
        self.assertIsNone(card["subscription"])

    def test_round_stores_the_signed_in_user_without_a_cli(self):
        def boom(*args, **kwargs):
            raise AssertionError("cli")
        subprocess.run = boom
        out = U.record_usage_round(
            names=["grok-build"],
            capture=lambda argv, keys: "",
            ledger=self.ledger,
            meter_user=USER,
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(len(self._lines(self.ledger)), 1)
        row = json.loads(self._lines(self.meter)[0])
        self.assertEqual(row["user"], USER)
        self.assertEqual(row["event"], "usage")
        self.assertEqual(row["instance"], "usage_round")
        self.assertEqual(row["under"], "grok-build")

    def test_meter_failure_still_writes_the_usage_ledger(self):
        def boom(*args, **kwargs):
            raise RuntimeError("meter down")
        original = M.note_usage
        M.note_usage = boom
        try:
            path = U.append_row({"ts": "2026-10-29T12:01:00-06:00", "bot_id": "panel", "harness": "cursor", "event": "usage_round"}, self.ledger)
        finally:
            M.note_usage = original
        self.assertEqual(path, self.ledger)
        self.assertEqual(len(self._lines(self.ledger)), 1)
        self.assertFalse(os.path.exists(self.meter))

    def test_shell_command_is_hashed_and_chained(self):
        self.assertIsNone(M.note_shell("  \n"))
        self.assertFalse(os.path.exists(self.meter))
        secret = "echo SUPER_SECRET_MARKER"
        first = M.note_shell(secret, where="host:work", user="densify", under="densify")
        U.append_row({
            "ts": "2026-10-29T12:04:00-06:00",
            "request_id": "req-shell",
            "bot_id": "dispatch",
            "harness": "grok-build",
        }, self.ledger)
        second = M.note_shell("printf ok", where="host:work", user="densify", under="densify")
        with open(self.meter, encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("SUPER_SECRET_MARKER", text)
        self.assertNotIn("printf ok", text)
        h1 = hashlib.sha256(secret.encode("utf-8")).hexdigest()
        h2 = hashlib.sha256(b"printf ok").hexdigest()
        c1 = hashlib.sha256((M.GENESIS + "\n" + h1).encode("utf-8")).hexdigest()
        c2 = hashlib.sha256((c1 + "\n" + h2).encode("utf-8")).hexdigest()
        self.assertEqual(first["hash"], h1)
        self.assertEqual(first["chain"], c1)
        self.assertEqual(second["hash"], h2)
        self.assertEqual(second["chain"], c2)
        rows = [json.loads(line) for line in self._lines(self.meter)]
        self.assertEqual([row["event"] for row in rows], ["shell", "usage", "shell"])
        self.assertEqual(set(rows[1]), set(M.FIELDS))
        self.assertEqual(rows[0]["hash"], h1)
        self.assertEqual(rows[2]["chain"], c2)
        self.assertEqual(rows[0]["instance"], "bash")
        self.assertEqual(rows[0]["user"], "densify")
        self.assertEqual(os.stat(self.meter).st_mode & 0o777, 0o600)
        body = M.view(self.meter)
        self.assertEqual(body["rows"][0]["hash"], h1)
        code, api = self._json("GET", "/api/meter")
        self.assertEqual(code, 200)
        self.assertEqual(api["rows"][0]["hash"], h1)
        self.assertNotIn("SUPER_SECRET_MARKER", json.dumps(api))
        filler = {
            "at": "2026-10-29T12:05:00-06:00",
            "event": "session",
            "user": "densify",
            "under": "densify",
            "where": "host:work",
            "instance": "bash",
        }
        for _ in range(120):
            M.append_record(dict(filler), self.meter)
        third = M.note_shell("true", where="host:work", user="densify", under="densify")
        h3 = hashlib.sha256(b"true").hexdigest()
        self.assertEqual(third["hash"], h3)
        self.assertEqual(third["chain"], hashlib.sha256((c2 + "\n" + h3).encode("utf-8")).hexdigest())

    def test_kpi_counts_known_tokens_since_the_user_started(self):
        from datetime import datetime, timedelta
        started = datetime.now().astimezone()
        current = started.isoformat()
        earlier = (started - timedelta(days=3)).isoformat()
        U.append_row({
            "ts": current,
            "request_id": "req-burn",
            "bot_id": "dispatch",
            "harness": "grok-build",
            "request_usage": {"tokens": 100},
            "tokens": {"input": 40, "output": 60},
        }, self.ledger)
        U.append_row({
            "ts": earlier,
            "request_id": "req-old",
            "bot_id": "dispatch",
            "harness": "grok-build",
            "request_usage": {"tokens": 50},
        }, self.ledger)
        U.append_row({
            "ts": current,
            "event": "usage_round",
            "bot_id": "dispatch",
            "harness": "grok-build",
            "request_usage": {"tokens": 7},
        }, self.ledger)
        U.append_row({
            "ts": current,
            "request_id": "req-other",
            "bot_id": "other_user_1",
            "harness": "cursor",
            "request_usage": {"tokens": 9},
            "tokens": {"input": "unknown", "output": "unknown"},
        }, self.ledger)
        M.note_shell("echo secret-command", where="host:work", user="densify", under="densify")
        body = M.view(self.meter)
        dispatch = next(item for item in body["users"] if item["user"] == "dispatch")
        self.assertEqual(dispatch["tokens"], 100)
        other = next(item for item in body["users"] if item["user"] == "other_user_1")
        self.assertEqual(other["tokens"], 9)
        shell = next(item for item in body["users"] if item["user"] == "densify")
        self.assertEqual(shell["tokens"], 0)
        self.assertIn(body["kpi"]["user"], ("dispatch", "other_user_1"))
        self.assertNotEqual(body["kpi"]["user"], "densify")
        self.assertEqual(body["kpi"]["tokens"], next(item["tokens"] for item in body["users"] if item["user"] == body["kpi"]["user"]))
        self.assertNotIn("secret-command", json.dumps(body))
        code, api = self._json("GET", "/api/meter")
        self.assertEqual(code, 200)
        self.assertEqual(next(item["tokens"] for item in api["users"] if item["user"] == "dispatch"), 100)
        self.assertEqual(api["kpi"]["tokens"], next(item["tokens"] for item in api["users"] if item["user"] == api["kpi"]["user"]))

    def test_hash_kpis_aggregate_one_users_known_tokens(self):
        from datetime import datetime
        who = "ab" * 32
        now = datetime.now().astimezone().isoformat()
        U.append_row({
            "ts": now, "request_id": "req-a", "bot_id": who, "harness": "grok-build",
            "request_usage": {"tokens": 250},
        }, self.ledger)
        U.append_row({
            "ts": now, "request_id": "req-b", "bot_id": who, "harness": "grok-build",
            "request_usage": {"tokens": 150},
        }, self.ledger)
        U.append_row({
            "ts": now, "event": "usage_round", "bot_id": who, "harness": "grok-build",
            "request_usage": {"tokens": 7},
        }, self.ledger)
        U.append_row({
            "ts": now, "request_id": "req-c", "bot_id": "desk", "harness": "cursor",
            "request_usage": {"tokens": 11},
        }, self.ledger)
        M.note_shell("echo hidden-command", where="host:work", user="densify", under="densify")
        body = M.view(self.meter)
        self.assertEqual([item["user"] for item in body["kpis"]], [who])
        kpi = body["kpis"][0]
        self.assertEqual(kpi["tokens"], 400)
        self.assertEqual(kpi["readings"], 2)
        self.assertEqual(kpi["events"], 3)
        self.assertEqual(kpi["under"], "grok-build")
        self.assertNotIn("hidden-command", json.dumps(body))
        self.assertNotIn("desk", json.dumps(body["kpis"]))
        code, api = self._json("GET", "/api/meter")
        self.assertEqual(code, 200)
        self.assertEqual(api["kpis"][0]["tokens"], 400)

    def test_session_row_uses_the_same_fields(self):
        M.append_record({
            "at": "2026-10-29T12:02:00-06:00",
            "event": "session",
            "user": USER,
            "under": "op0123456789ab",
            "where": "core-b:/project",
            "instance": "bash",
        }, self.meter)
        body = M.view(self.meter)
        self.assertEqual(body["users"][0]["user"], USER)
        self.assertEqual(body["users"][0]["count"], 1)
        self.assertEqual(body["rows"][0]["instance"], "bash")
        self.assertEqual(body["rows"][0]["where"], "core-b:/project")

    def test_panel_lists_the_ledger_and_checks_the_user_header(self):
        U.append_row({"ts": "2026-10-29T12:03:00-06:00", "bot_id": "panel", "harness": "cursor", "request_id": "req-2"}, self.ledger)
        code, body = self._json("GET", "/api/meter")
        self.assertEqual(code, 200)
        self.assertEqual(body["rows"][-1]["user"], "panel")
        self.assertEqual(body["rows"][-1]["instance"], "req-2")
        seen = {}
        original = U.record_usage_round

        def fake(names=None, capture=None, ledger=None, now=None, meter_user=None):
            seen["user"] = meter_user
            return []

        U.record_usage_round = fake
        try:
            code, _ = self._json("POST", "/api/usage/refresh", {}, {"X-Anvil-Meter-User": USER})
            self.assertEqual(code, 200)
            self.assertEqual(seen["user"], USER)
            code, _ = self._json("POST", "/api/usage/refresh", {}, {"X-Anvil-Meter-User": "bad id"})
            self.assertEqual(code, 200)
            self.assertIsNone(seen["user"])
            code, _ = self._json("POST", "/api/usage/refresh", {}, {"X-Anvil-Meter-User": "short"})
            self.assertEqual(code, 200)
            self.assertIsNone(seen["user"])
        finally:
            U.record_usage_round = original
