"""Stats page and harness add/edit. Temp config, temp ledger, temp capability map. No real CLI."""
import hashlib, json, os, shutil, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from datetime import datetime
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
sys.path.insert(0, ROOT)
import drconfig as C
import usage_layer as U
from http.server import ThreadingHTTPServer
import panel

NOW = datetime(2026, 10, 25, 14, 59).astimezone()
GROK = "Weekly limit (SuperGrok Heavy)\n███░░░\n%s%%\nResets: October 29, 01:56\n"
AGY = ("GEMINI MODELS\n  Weekly Limit Remaining\n[██] 99.99%%\nRefreshes in 77h 19m\n  Five Hour Limit Remaining\n[██] 100.00%%\n"
       "GEMINI 4 ARGON\n  Gemini 4 Argon Weekly Limit\n[██░] %s%%\nRefreshes in 124h 43m\n")


def _sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        digest.update(f.read())
    return digest.hexdigest()


_CAPS_SHA = _sha(os.path.join(ROOT, "caps.json"))
_MAP_SHA = _sha(os.path.join(ROOT, "capability-map.json"))
_DEFAULTS_SHA = _sha(os.path.join(ROOT, "densityrouter.defaults.json"))


class StatsHarness(unittest.TestCase):
    def setUp(self):
        self.assertTrue(_CAPS_SHA.startswith("02a81b2eb0a8"))
        self.tmp = tempfile.mkdtemp()
        self.config = os.path.join(self.tmp, "machine.config")
        self.cap = os.path.join(self.tmp, "capability-map.json")
        self.ledger = os.path.join(self.tmp, "usage-ledger.jsonl")
        shutil.copy(FIXTURE, self.config)
        shutil.copy(os.path.join(ROOT, "capability-map.json"), self.cap)
        self._env = {k: os.environ.get(k) for k in ("DENSITYROUTER_CONFIG", "DENSITYROUTER_CAPMAP", "DISPATCH_STATE", "USAGE_LEDGER")}
        os.environ["DENSITYROUTER_CONFIG"] = self.config
        os.environ["DENSITYROUTER_CAPMAP"] = self.cap
        os.environ["DISPATCH_STATE"] = self.tmp
        os.environ["USAGE_LEDGER"] = self.ledger
        C._CACHE["key"] = None
        self.httpd = ThreadingHTTPServer((panel.HOST, 0), panel.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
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
        self.assertEqual(_sha(os.path.join(ROOT, "caps.json")), _CAPS_SHA)
        self.assertEqual(_sha(os.path.join(ROOT, "capability-map.json")), _MAP_SHA)
        self.assertEqual(_sha(os.path.join(ROOT, "densityrouter.defaults.json")), _DEFAULTS_SHA)

    def _request(self, method, path, obj=None):
        url = "http://%s:%s%s" % (panel.HOST, self.port, path)
        data = None if obj is None else json.dumps(obj).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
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

    def _json(self, method, path, obj=None):
        code, raw = self._request(method, path, obj)
        return code, json.loads(raw.decode("utf-8"))

    def _machine(self):
        with open(self.config, encoding="utf-8") as f:
            return json.load(f)

    def test_pages_offer_stats_and_harness_sections(self):
        for path, token in (("/", "Reserve floor"), ("/stats", "Read usage"), ("/stats", "Refresh"), ("/harness", "Add a bot"), ("/harness", "Manage harnesses")):
            code, raw = self._request("GET", path)
            self.assertEqual(code, 200)
            self.assertIn(token, raw.decode("utf-8"))
        code, raw = self._request("GET", "/stats")
        text = raw.decode("utf-8")
        start = text.index("async function refreshLogs")
        end = text.index("async function readUsage")
        self.assertIn("/api/usage/refresh", text[start:end])
        self.assertIn("Usage per hash", text)
        self.assertIn('id="hash-user"', text)

    def test_board_reads_the_most_recent_entry(self):
        U.append_row({
            "harness": "agy-gemini",
            "pool": "agy-gemini",
            "ts": "2026-10-25T17:57:26-06:00",
            "parse_ok": False,
            "pre": {
                "parse_ok": True,
                "state": "read",
                "read_at": "2026-10-25T17:57:26-06:00",
                "primary": "gemini_4_argon.weekly",
                "pools": {"gemini_4_argon.weekly": {
                    "remaining_pct": 76.07, "used_pct": 23.93,
                    "reset_at": "2026-10-30T19:39:00-06:00", "window": "weekly",
                }},
            },
            "post": {"parse_ok": False, "state": "parse_failed", "pools": {}},
        }, self.ledger)
        U.append_row({
            "harness": "agy-gemini",
            "ts": "2026-10-26T01:00:00-06:00",
            "parse_ok": False,
            "pre": {"pools": {}, "state": "read_error"},
            "post": {"pools": {}, "state": "read_error"},
        }, self.ledger)
        code, board = self._json("GET", "/api/stats")
        self.assertEqual(code, 200)
        card = next(item for item in board["harnesses"] if item["harness"] == "agy-gemini")
        self.assertEqual(card["meters"], [])
        self.assertFalse(card["has_reading"])
        self.assertFalse(card["stale"])
        self.assertEqual(card["read_at"], "2026-10-26T01:00:00-06:00")
        self.assertEqual(card["attempt_state"], "read_error")
        self.assertIsNone(card["subscription"])
        named = [item["harness"] for item in board["harnesses"]]
        self.assertIn("grok-build", named)
        self.assertIn("cursor", named)
        self.assertEqual(card["token_cost"]["samples"], 0)
        self.assertIsNone(card["token_cost"]["pct_per_set"])

    def test_usage_round_records_plan_and_reset_without_a_snapshot(self):
        snaps = os.path.join(self.tmp, "snaps")
        os.makedirs(snaps)
        os.environ["DISPATCH_USAGE_DIR"] = snaps
        try:
            out = U.record_usage_round(names=["grok-build"], capture=lambda argv, keys: GROK % 9, ledger=self.ledger, now=NOW)
        finally:
            os.environ.pop("DISPATCH_USAGE_DIR", None)
        self.assertEqual(out[0]["parse_ok"], True)
        self.assertEqual(os.listdir(snaps), [])
        with open(self.ledger, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("screen_tail", text)
        board = U.usage_board(self.ledger)
        card = next(item for item in board["harnesses"] if item["harness"] == "grok-build")
        self.assertEqual(card["subscription"], "SuperGrok Heavy")
        meter = card["meters"][0]
        self.assertEqual(meter["remaining_pct"], 91.0)
        self.assertTrue(meter["reset_at"].startswith("2026-10-29T01:56:00"))
        self.assertFalse(card["stale"])
        agy = U.record_usage_round(names=["agy-gemini"], capture=lambda argv, keys: AGY % "83.84", ledger=self.ledger, now=NOW)
        self.assertTrue(agy[0]["parse_ok"])
        again = U.usage_board(self.ledger)
        agy_card = next(item for item in again["harnesses"] if item["harness"] == "agy-gemini")
        self.assertEqual(agy_card["meters"][0]["name"], "gemini_4_argon.weekly")
        self.assertEqual(agy_card["meters"][0]["remaining_pct"], 83.84)

    def test_add_update_and_remove_stay_off_the_shipped_map(self):
        with self.assertRaises(ValueError):
            C.add_harness("Bad", "grok")
        with self.assertRaises(ValueError):
            C.add_harness("spark", "grok", bin_path="has space")
        self.assertNotIn("spark", self._machine()["harnesses"])
        code, body = self._json("POST", "/api/harness", {"name": "spark", "family": "grok", "route": False, "account": "desk"})
        self.assertEqual(code, 200, body)
        spec = self._machine()["harnesses"]["spark"]
        self.assertEqual(spec["pool"], "spark")
        self.assertEqual(spec["usage"]["parser"], "grok")
        self.assertEqual(spec["account"], "desk")
        self.assertFalse(spec["route"])
        self.assertIn("_run_host", spec)
        self.assertEqual(self._machine()["routing"]["profile"], "density")
        with open(self.cap, encoding="utf-8") as f:
            cap = json.load(f)
        self.assertEqual(cap["spark"]["code_edit"], cap["grok-build"]["code_edit"])
        self.assertTrue(U.allowance_meter("spark", "weekly"))
        self.assertFalse(U.allowance_meter("spark", "included"))
        reading = U.read_usage("spark", capture=lambda argv, keys: GROK % 9, now=NOW)
        self.assertTrue(reading["parse_ok"])
        self.assertEqual(reading["pools"]["weekly"]["plan"], "SuperGrok Heavy")
        code, body = self._json("POST", "/api/harness/update", {"name": "spark", "route": True, "account": "desk two", "timeout_s": 90})
        self.assertEqual(code, 200, body)
        spec = self._machine()["harnesses"]["spark"]
        self.assertTrue(spec["route"])
        self.assertEqual(spec["account"], "desk two")
        self.assertEqual(spec["timeout_s"], 90)
        code, body = self._json("POST", "/api/harness/update", {"name": "async-fake", "route": True})
        self.assertEqual(code, 400)
        self.assertFalse(self._machine()["harnesses"]["async-fake"]["route"])
        code, body = self._json("POST", "/api/harness/remove", {"name": "grok-build"})
        self.assertEqual(code, 400)
        self.assertIn("grok-build", self._machine()["harnesses"])
        code, body = self._json("POST", "/api/harness/update", {"name": "spark", "bin": "elsewhere"})
        self.assertEqual(code, 400)
        code, body = self._json("POST", "/api/harness/remove", {"name": "spark"})
        self.assertEqual(code, 200, body)
        self.assertNotIn("spark", self._machine()["harnesses"])
        with open(self.cap, encoding="utf-8") as f:
            self.assertNotIn("spark", json.load(f))
        self.assertIn("_doc", self._machine()["harnesses"])


if __name__ == "__main__":
    unittest.main()
