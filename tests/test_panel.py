"""Routing control page. Writes stay on temp copies of the defaults file and the machine config.
Run: python3 tests/test_panel.py
"""
import hashlib, json, os, shutil, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
SHIPPED_DEFAULTS = os.path.join(ROOT, "densityrouter.defaults.json")
CAPS = os.path.join(ROOT, "caps.json")
os.environ["DENSITYROUTER_CONFIG"] = FIXTURE
os.environ["DENSITYROUTER_DEFAULTS"] = SHIPPED_DEFAULTS
sys.path.insert(0, ROOT)
import drconfig as C
import dispatcher as D
from http.server import ThreadingHTTPServer
import panel

PRESETS = ("density", "clutch", "nidhi-shared", "nourhelmi")


def _sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        digest.update(f.read())
    return digest.hexdigest()


_DEFAULTS_SHA = _sha(SHIPPED_DEFAULTS)
_CAPS_SHA = _sha(CAPS)


def _body():
    return {
        "reserve_floor": 0.10,
        "reserve_compare": "le",
        "unknown_remaining": "keep",
        "unknown_by_harness": {},
        "effort_sent": False,
        "breaker": {
            "consecutive": 3,
            "hourly": 5,
            "hour_s": 3600,
            "usage_ladder_s": [5, 10, 20, 40, 60],
            "timed_out_s": 30,
            "other_s": 300,
        },
        "zones": {"green": 70, "yellow": 40, "orange": 20},
    }


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(_CAPS_SHA.startswith("0ea30f5ac048"))
        self.tmp = tempfile.mkdtemp()
        self.defaults = os.path.join(self.tmp, "defaults.json")
        self.config = os.path.join(self.tmp, "machine.config")
        shutil.copy(SHIPPED_DEFAULTS, self.defaults)
        shutil.copy(FIXTURE, self.config)
        self._env = {k: os.environ.get(k) for k in ("DENSITYROUTER_DEFAULTS", "DENSITYROUTER_CONFIG", "DISPATCH_STATE", "USAGE_LEDGER")}
        os.environ["DENSITYROUTER_DEFAULTS"] = self.defaults
        os.environ["DENSITYROUTER_CONFIG"] = self.config
        os.environ["DISPATCH_STATE"] = self.tmp
        os.environ["USAGE_LEDGER"] = os.path.join(self.tmp, "usage-ledger.jsonl")
        C._CACHE["key"] = None
        C._POL["key"] = None
        self.httpd = ThreadingHTTPServer((panel.HOST, 0), panel.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        C._CACHE["key"] = None
        C._POL["key"] = None
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertEqual(_sha(SHIPPED_DEFAULTS), _DEFAULTS_SHA)
        self.assertEqual(_sha(CAPS), _CAPS_SHA)

    def _profiles(self):
        with open(self.defaults, encoding="utf-8") as f:
            return json.load(f)["profiles"]

    def _machine(self):
        with open(self.config, encoding="utf-8") as f:
            return json.load(f)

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

    def test_page_offers_the_levers(self):
        code, raw = self._request("GET", "/")
        self.assertEqual(code, 200)
        icon, _ = self._request("GET", "/favicon.ico")
        self.assertEqual(icon, 204)
        text = raw.decode("utf-8")
        for token in ("Reserve floor", "At or under skips", "Only under skips", "Unknown remaining",
                      "Consecutive", "By failure class", "One length", "Green from", "Save custom",
                      "Adjust as custom", "Try a remaining"):
            self.assertIn(token, text)

    def test_normalize_rejects_a_lever_outside_the_page(self):
        rejected = []
        over = _body()
        over["reserve_floor"] = 1.1
        rejected.append(over)
        flag = _body()
        flag["reserve_floor"] = True
        rejected.append(flag)
        compare = _body()
        compare["reserve_compare"] = "eq"
        rejected.append(compare)
        effort = _body()
        effort["effort_sent"] = True
        rejected.append(effort)
        extra = _body()
        extra["score_exponent"] = 0.4
        rejected.append(extra)
        short = _body()
        short["breaker"] = dict(short["breaker"], usage_ladder_s=[5, 10, 20, 40])
        rejected.append(short)
        down = _body()
        down["breaker"] = dict(down["breaker"], usage_ladder_s=[60, 40, 20, 10, 5])
        rejected.append(down)
        bot = _body()
        bot["unknown_by_harness"] = {"grok-bot": "exclude"}
        rejected.append(bot)
        zones = _body()
        zones["zones"] = {"green": 20, "yellow": 40, "orange": 70}
        rejected.append(zones)
        for body in rejected:
            with self.subTest(body=sorted(body)):
                with self.assertRaises(ValueError):
                    C.normalize_profile(body)

    def test_normalize_drops_a_harness_rule_that_matches_the_pool(self):
        body = _body()
        body["unknown_remaining"] = "exclude"
        body["unknown_by_harness"] = {"cursor": "exclude", "grok-build": "keep"}
        stored = C.normalize_profile(body)
        self.assertEqual(stored["unknown_by_harness"], {"grok-build": "keep"})
        self.assertIs(stored["effort_sent"], False)

    def test_write_custom_leaves_the_presets(self):
        before = self._profiles()
        body = _body()
        body["reserve_floor"] = None
        stored = C.write_custom(body)
        after = self._profiles()
        for name in PRESETS:
            self.assertEqual(after[name], before[name])
        self.assertEqual(after["custom"], stored)
        self.assertIsNone(after["custom"]["reserve_floor"])
        with self.assertRaises(ValueError):
            C.set_routing_profile("litellm")
        C.set_routing_profile("custom")
        self.assertEqual(C.policy()["reserve_floor"], None)
        self.assertEqual(C.routing_profile(), "custom")

    def test_profile_switch_writes_only_the_name(self):
        before = self._machine()
        C.set_routing_profile("nourhelmi")
        after = self._machine()
        self.assertEqual(after["routing"]["_doc"], before["routing"]["_doc"])
        self.assertEqual(after["routing"]["profile"], "nourhelmi")
        before["routing"]["profile"] = "nourhelmi"
        self.assertEqual(before, after)
        self.assertEqual(C.policy()["unknown_by_harness"], {"cursor": "exclude"})
        with self.assertRaises(ValueError):
            C.set_routing_profile("custom")

    def test_panel_lists_presets_and_switches_one(self):
        code, state = self._json("GET", "/api/panel")
        self.assertEqual(code, 200)
        self.assertEqual(state["active"], "density")
        self.assertIsNone(state["custom"])
        self.assertEqual([row["name"] for row in state["presets"]], list(PRESETS))
        clutch = next(row for row in state["presets"] if row["name"] == "clutch")
        self.assertEqual(clutch["effective"]["breaker"]["flat_s"], 300)
        self.assertNotIn("usage_ladder_s", clutch["effective"]["breaker"])
        self.assertEqual(clutch["effective"]["reserve_floor"], 0.10)
        code, state = self._json("POST", "/api/profile", {"name": "clutch"})
        self.assertEqual(code, 200)
        self.assertEqual(state["active"], "clutch")
        self.assertEqual(self._machine()["routing"]["profile"], "clutch")
        self.assertNotIn("reserve_floor", self._machine()["routing"])

    def test_save_custom_selects_it_and_route_uses_it(self):
        before = {name: self._profiles()[name] for name in PRESETS}
        machine = self._machine()
        profile = _body()
        profile["reserve_floor"] = 0.25
        profile["reserve_compare"] = "le"
        profile["unknown_remaining"] = "exclude"
        profile["unknown_by_harness"] = {"cursor": "exclude", "agy-gemini": "keep"}
        profile["breaker"] = {"consecutive": 4, "hourly": 6, "hour_s": 1800, "flat_s": 120}
        profile["zones"] = {"green": 80, "yellow": 50, "orange": 25}
        code, state = self._json("POST", "/api/custom", {"profile": profile})
        self.assertEqual(code, 200, state)
        self.assertEqual(state["active"], "custom")
        effective = state["custom"]["effective"]
        self.assertEqual(effective["reserve_floor"], 0.25)
        self.assertEqual(effective["reserve_compare"], "le")
        self.assertEqual(effective["unknown_by_harness"], {"agy-gemini": "keep"})
        self.assertEqual(effective["breaker"]["flat_s"], 120)
        self.assertNotIn("usage_ladder_s", effective["breaker"])
        self.assertEqual(effective["zones"], {"green": 80, "yellow": 50, "orange": 25})
        after = self._profiles()
        for name in PRESETS:
            self.assertEqual(after[name], before[name])
        saved = self._machine()
        self.assertEqual(saved["routing"]["profile"], "custom")
        self.assertEqual(saved["routing"]["_doc"], machine["routing"]["_doc"])
        now = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
        udir = os.path.join(self.tmp, "usage")
        os.makedirs(udir)
        for harness, pct in (("grok-build", 90), ("cursor", 25), ("agy-gemini", 90)):
            snap = {
                "harness": harness,
                "remaining_pct": pct,
                "window_len_h": 168,
                "reset_at": (now + timedelta(hours=100)).isoformat(),
                "read_at": now.isoformat(),
            }
            with open(os.path.join(udir, harness + ".json"), "w", encoding="utf-8") as f:
                json.dump(snap, f)
        result = D.route(
            "fix the code",
            D.load(os.path.join(ROOT, "capability-map.json")),
            D.load(os.path.join(ROOT, "caps.json")),
            udir=udir,
            now=now.timestamp(),
            health={},
        )
        skipped = dict(result["skipped"])
        self.assertIn("cursor", skipped)
        self.assertIn("reserve", skipped["cursor"])
        self.assertEqual(sorted(row["harness"] for row in result["ranked"]), ["agy-gemini", "grok-build"])

    def test_a_bad_save_and_a_missing_config_leave_custom_unwritten(self):
        bad = _body()
        bad["effort_sent"] = True
        code, body = self._json("POST", "/api/custom", {"profile": bad})
        self.assertEqual(code, 400)
        self.assertNotIn("custom", self._profiles())
        self.assertEqual(self._machine()["routing"]["profile"], "density")
        os.environ["DENSITYROUTER_CONFIG"] = os.path.join(self.tmp, "missing.config")
        C._CACHE["key"] = None
        code, body = self._json("POST", "/api/custom", {"profile": _body()})
        self.assertEqual(code, 409)
        self.assertNotIn("custom", self._profiles())
        code, state = self._json("GET", "/api/panel")
        self.assertEqual(code, 200)
        self.assertTrue(state["config_error"])
        self.assertIsNone(state["active"])

    def test_events_are_today_only_and_read_only(self):
        import events as E
        code, body = self._json("GET", "/api/events")
        self.assertEqual(code, 200)
        self.assertEqual(body, {"events": []})

        directory = os.path.join(self.tmp, "events")
        os.makedirs(directory)
        code, body = self._json("GET", "/api/events")
        self.assertEqual(code, 200)
        self.assertEqual(body, {"events": []})

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        with open(os.path.join(directory, today + ".jsonl"), "w", encoding="utf-8"):
            pass
        code, body = self._json("GET", "/api/events")
        self.assertEqual(code, 200)
        self.assertEqual(body, {"events": []})

        E.append_event("run-today", "done", actor="ada", status="ok", summary="shipped the leaf")
        E.append_event(
            "run-secret",
            "note",
            actor="cy",
            status="open",
            summary="see bearer abcdefghij123456",
        )
        with open(os.path.join(directory, today + ".jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "run_id": "run-old",
                "kind": "note",
                "actor": "bea",
                "status": "open",
                "summary": "not today",
                "at": yesterday + "T12:00:00.000000Z",
            }) + "\n")
        with open(os.path.join(directory, today + ".jsonl"), encoding="utf-8") as handle:
            before = handle.read()
        code, body = self._json("GET", "/api/events")
        self.assertEqual(code, 200)
        self.assertEqual([row["run_id"] for row in body["events"]], ["run-today", "run-secret"])
        self.assertEqual(set(body["events"][0]), {"run_id", "kind", "actor", "status", "summary", "at"})
        self.assertEqual(body["events"][0]["kind"], "done")
        self.assertEqual(body["events"][0]["actor"], "ada")
        self.assertEqual(body["events"][0]["status"], "ok")
        self.assertEqual(body["events"][0]["summary"], "shipped the leaf")
        self.assertTrue(body["events"][0]["at"].startswith(today))
        self.assertNotIn("abcdefghij123456", body["events"][1]["summary"])
        self.assertIn("[REDACTED]", body["events"][1]["summary"])
        self.assertNotIn("run-old", json.dumps(body))
        code, denied = self._json("POST", "/api/events", {"run_id": "nope"})
        self.assertEqual(code, 404)
        self.assertNotIn("events", denied)
        code, body = self._json("GET", "/api/events")
        self.assertEqual([row["run_id"] for row in body["events"]], ["run-today", "run-secret"])
        with open(os.path.join(directory, today + ".jsonl"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), before)


if __name__ == "__main__":
    unittest.main()
