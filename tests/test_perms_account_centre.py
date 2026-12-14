"""Account-centre verify mode. Stdlib unittest. Fake verify on loopback, random port."""
import builtins, hashlib, json, os, shutil, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import perms

FAKE_BEARER = "a" * 32
KEY = "centre-presented-key"
KEY_ID = "ask_" + ("c" * 32)
OTHER_ID = "ask_" + ("d" * 32)
_LOOPBACK = ".".join(("127", "0", "0", "1"))


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        self.server.posts.append({
            "body": raw,
            "authorization": self.headers.get("Authorization"),
            "content_type": self.headers.get("Content-Type"),
        })
        code = self.server.reply_status
        if 300 <= code < 400:
            self.send_response(code)
            self.send_header("Location", "http://%s:%d/gone" % (_LOOPBACK, self.server.server_address[1]))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        payload = self.server.reply_body
        data = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return


class AccountCentreTests(unittest.TestCase):
    def setUp(self):
        perms._verify_cache.clear()
        self._env = dict(os.environ)
        self._open = builtins.open
        os.environ["ANVIL_INTERNAL_VERIFY_TOKEN"] = FAKE_BEARER
        os.environ.pop("DENSITYROUTER_PERMISSIONS", None)
        builtins.open = self._guard_open
        self.tmp = tempfile.mkdtemp()
        self.config = os.path.join(self.tmp, "densityrouter.config")
        self.server = ThreadingHTTPServer((_LOOPBACK, 0), _Handler)
        self.server.daemon_threads = True
        self.server.posts = []
        self.server.reply_status = 200
        self.server.reply_body = self._ok_body(KEY_ID)
        self._up = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self._write_config(self._url())
        self._write_perms(KEY_ID, "duet")

    def tearDown(self):
        builtins.open = self._open
        self._stop()
        os.environ.clear()
        os.environ.update(self._env)
        shutil.rmtree(self.tmp, ignore_errors=True)
        perms._verify_cache.clear()

    def _guard_open(self, path, *args, **kwargs):
        name = path if type(path) is str else ""
        if name.endswith("/lab-mcp/env"):
            raise AssertionError("opened lab env")
        return self._open(path, *args, **kwargs)

    def _url(self):
        return "http://%s:%d/verify" % (_LOOPBACK, self.port)

    def _stop(self):
        if self._up:
            self.server.shutdown()
            self.server.server_close()
            self._up = False

    def _write_config(self, url):
        with open(self.config, "w", encoding="utf-8") as fh:
            json.dump({"auth": {"mode": "account-centre", "verify_url": url}}, fh)
        os.environ["DENSITYROUTER_CONFIG"] = self.config

    def _set(self, actor):
        return {
            "actor": actor,
            "actions": ["status.read", "ledger.read"],
            "harnesses": [],
            "repos": ["DensitySystems/densityrouter"],
            "task_types": [],
            "live": False,
        }

    def _write_perms(self, key_id, set_name):
        doc = {
            "version": 1,
            "sets": {"duet": self._set("duet"), "operator": self._set("jonathan")},
            "account_centre": {key_id: set_name},
        }
        path = os.path.join(self.tmp, "permissions.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        os.environ["DENSITYROUTER_PERMISSIONS"] = path
        return path

    def _write_env(self, mode=0o600):
        path = os.path.join(self.tmp, ".env")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("DENSITYROUTER_KEY_OPERATOR=%s\n" % KEY)
        os.chmod(path, mode)
        return path

    def _ok_body(self, key_id, services=None):
        if services is None:
            services = ["router"]
        return {"valid": True, "services": services, "key": {"id": key_id}}

    def _assert_clean(self, got):
        digest = hashlib.sha256(KEY.encode("utf-8")).hexdigest()
        text = "%s %s" % (got, repr(got))
        self.assertNotIn(KEY, text)
        self.assertNotIn(digest, text)
        self.assertNotIn(FAKE_BEARER, text)

    def _assert_post_shape(self):
        self.assertEqual(len(self.server.posts), 1)
        posted = self.server.posts[0]
        body = json.loads(posted["body"].decode("utf-8"))
        self.assertNotIn("key", body)
        self.assertEqual(set(body), {"keyHash", "service"})
        self.assertEqual(body["service"], "router")
        digest = hashlib.sha256(KEY.encode("utf-8")).hexdigest()
        self.assertEqual(body["keyHash"], digest)
        self.assertEqual(digest, digest.lower())
        self.assertEqual(len(digest), 64)
        self.assertEqual(posted["authorization"], "Bearer " + FAKE_BEARER)
        self.assertEqual(posted["content_type"], "application/json")

    def test_valid_with_router_maps_to_its_set(self):
        got = perms.resolve(KEY)
        self.assertIsInstance(got, perms.Principal)
        self.assertEqual(got.name, "duet")
        self.assertTrue(got.keyed)
        self.assertEqual(got.actor, "duet")
        self._assert_post_shape()
        self._assert_clean(got)

    def test_valid_without_router_is_403(self):
        self.server.reply_body = self._ok_body(KEY_ID, services=["inference"])
        got = perms.resolve(KEY)
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 403)
        self.assertEqual(got.reason, "scope")
        self._assert_clean(got)

    def test_unmapped_key_id_is_403(self):
        self.server.reply_body = self._ok_body(OTHER_ID)
        got = perms.resolve(KEY)
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 403)
        self.assertEqual(got.reason, "unmapped")
        self._assert_clean(got)

    def test_401_stays_401(self):
        self.server.reply_status = 401
        self.server.reply_body = {"valid": False}
        got = perms.resolve(KEY)
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 401)
        self._assert_clean(got)

    def test_server_down_is_503(self):
        self._write_env()
        self._stop()
        got = perms.resolve(KEY)
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 503)
        self.assertEqual(got.reason, "verify_unavailable")
        self.assertNotEqual(getattr(got, "name", None), "operator")
        self._assert_clean(got)

    def test_second_call_within_60s_makes_no_second_post(self):
        first = perms.resolve(KEY)
        second = perms.resolve(KEY)
        self.assertIsInstance(first, perms.Principal)
        self.assertIsInstance(second, perms.Principal)
        self.assertEqual(first.name, "duet")
        self.assertEqual(second.name, "duet")
        self.assertEqual(len(self.server.posts), 1)
        self._assert_post_shape()

    def test_env_key_is_ignored(self):
        self._write_env()
        got = perms.resolve(KEY)
        self.assertIsInstance(got, perms.Principal)
        self.assertEqual(got.name, "duet")
        self.assertNotEqual(got.name, "operator")
        self.assertTrue(got.keyed)
        self._assert_post_shape()

    def test_redirect_is_503(self):
        self.server.reply_status = 302
        self.server.reply_body = None
        got = perms.resolve(KEY)
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 503)
        self.assertEqual(got.reason, "verify_unavailable")
        self.assertEqual(len(self.server.posts), 1)

    def test_no_key_is_local_and_does_not_post(self):
        got = perms.resolve(None)
        self.assertIsInstance(got, perms.Principal)
        self.assertEqual(got.name, "local")
        self.assertFalse(got.keyed)
        self.assertEqual(self.server.posts, [])


if __name__ == "__main__":
    unittest.main()
