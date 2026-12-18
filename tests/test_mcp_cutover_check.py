"""Cut-over check against a local test server. No unit control and no live port.

Run: python3 -m unittest tests.test_mcp_cutover_check
"""
import json
import os
import re
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "ops", "mcp-cutover-check.py")
_LOOPBACK = ".".join(("127", "0", "0", "1"))
KEY = "anvs_" + ("C" * 43)
THIRTEEN = (
    "lab_status",
    "scoreboard",
    "router_status",
    "ledger",
    "reconcile",
    "wake_grok",
    "router_kill",
    "router_dispatch",
    "relay_to_grok",
    "relay_status",
    "notes_inbox",
    "dispatch_row",
    "job_status",
)
_DOTTED = re.compile(r"(?:\d{1,3}\.){3}\d{1,3}")


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        self.server.hits.append({
            "path": self.path,
            "body": raw,
            "accept": self.headers.get("Accept") or "",
        })
        if self.path != self.server.want_path:
            self._send(404, b"")
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            self._send(400, b"")
            return
        method = payload.get("method")
        if method == "initialize" and self.server.fail_initialize:
            body = {"jsonrpc": "2.0", "id": payload.get("id"), "error": {"code": -1, "message": "no"}}
        elif method == "initialize":
            body = {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "result": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "serverInfo": {"name": "lab-mcp", "version": "0"},
                },
            }
        elif method == "tools/list":
            body = {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "result": {"tools": [{"name": name} for name in self.server.tool_names]},
            }
        else:
            self._send(400, b"")
            return
        self._send(200, json.dumps(body).encode("utf-8"))

    def _send(self, code, data):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return


class _Box:
    def __init__(self, names, fail_initialize=False):
        self.httpd = ThreadingHTTPServer((_LOOPBACK, 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.tool_names = list(names)
        self.httpd.fail_initialize = fail_initialize
        self.httpd.hits = []
        self.httpd.want_path = "/k/%s/mcp" % KEY
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _run(port, key=KEY):
    env = os.environ.copy()
    if key is None:
        env.pop("MCP_CUTOVER_KEY", None)
    else:
        env["MCP_CUTOVER_KEY"] = key
    return subprocess.run(
        [sys.executable, SCRIPT, str(port)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )


class CutoverCheckTests(unittest.TestCase):
    def test_script_exits_0_and_prints_the_thirteen_names(self):
        box = _Box(tuple(reversed(THIRTEEN)))
        self.addCleanup(box.close)
        self.assertNotEqual(box.port, 8770)
        proc = _run(box.port)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), list(THIRTEEN))
        self.assertNotIn(KEY, proc.stdout)
        self.assertNotIn(KEY, proc.stderr)
        methods = [json.loads(hit["body"].decode("utf-8"))["method"] for hit in box.httpd.hits]
        self.assertEqual(methods, ["initialize", "tools/list"])
        self.assertTrue(all(hit["path"] == box.httpd.want_path for hit in box.httpd.hits))
        self.assertTrue(all("application/json" in hit["accept"] for hit in box.httpd.hits))

    def test_a_different_set_exits_nonzero(self):
        # The old eleven-name list is no longer exact.
        names = list(THIRTEEN[:-2])
        box = _Box(names)
        self.addCleanup(box.close)
        self.assertNotEqual(box.port, 8770)
        proc = _run(box.port)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertIn("thirteen", proc.stderr)
        self.assertNotIn(KEY, proc.stderr)

    def test_initialize_failure_does_not_list_tools(self):
        box = _Box(THIRTEEN, fail_initialize=True)
        self.addCleanup(box.close)
        proc = _run(box.port)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        methods = [json.loads(hit["body"].decode("utf-8"))["method"] for hit in box.httpd.hits]
        self.assertEqual(methods, ["initialize"])

    def test_missing_key_does_not_connect(self):
        box = _Box(THIRTEEN)
        self.addCleanup(box.close)
        proc = _run(box.port, key=None)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(box.httpd.hits, [])
        self.assertNotIn(KEY, proc.stderr)

    def test_source_has_no_unit_control_and_no_dotted_address(self):
        with open(SCRIPT, encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("systemctl", text)
        self.assertIsNone(_DOTTED.search(text))
        self.assertNotIn("socket.", text)
        self.assertNotIn("HTTPServer", text)
        self.assertEqual(len(THIRTEEN), 13)
        self.assertIn("dispatch_row", THIRTEEN)
        self.assertIn("job_status", THIRTEEN)


if __name__ == "__main__":
    unittest.main()
