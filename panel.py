#!/usr/bin/env python3
"""Local control page. Listens on localhost only. Stdlib only.

    python3 panel.py

Routing writes routing.profile and profiles.custom. Stats reads the usage ledger.
Read usage appends one /usage row per harness and does not send a prompt.
Harnesses edits route, account, and timeout, and can add a bot copied from grok, cursor, or agy.
The metering ledger records who used the system and each usage log. The score does not read it.
"""
import json, os, re, sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import drconfig as C
import events as E

PAGE = os.path.join(HERE, "panel.html")
FONT_DIR = os.path.join(HERE, "fonts")
FONTS = {
    "/fonts/satoshi/Satoshi-Regular.woff2": "Satoshi-Regular.woff2",
    "/fonts/satoshi/Satoshi-Medium.woff2": "Satoshi-Medium.woff2",
    "/fonts/satoshi/Satoshi-Bold.woff2": "Satoshi-Bold.woff2",
}
HOST = "localhost"
PORT = 8941
MAX_BODY = 65536


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("panel %s\n" % (fmt % args))

    def _send(self, code, body, content_type):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj), "application/json")

    def _read(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > MAX_BODY:
            raise ValueError("body is too large")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            raise ValueError("body is empty")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("body is not JSON") from exc

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        font = FONTS.get(path)
        if font:
            try:
                with open(os.path.join(FONT_DIR, font), "rb") as f:
                    self._send(200, f.read(), "font/woff2")
            except OSError:
                self._json(404, {"error": "not found"})
            return
        if path in ("/", "/stats", "/harness", "/lanes"):
            try:
                with open(PAGE, "rb") as f:
                    page = f.read()
            except OSError:
                self._json(500, {"error": "panel page is missing"})
                return
            self._send(200, page, "text/html; charset=utf-8")
            return
        if path == "/api/panel":
            try:
                self._json(200, C.panel_state())
            except (OSError, ValueError) as exc:
                self._json(500, {"error": str(exc)})
            return
        if path == "/api/stats":
            self._usage_json(lambda U: U.usage_board())
            return
        if path == "/api/harness":
            try:
                self._json(200, C.harness_view())
            except (OSError, ValueError) as exc:
                self._json(500, {"error": str(exc)})
            return
        if path == "/api/meter":
            try:
                import meter_ledger as M
                self._json(200, M.view())
            except (OSError, ValueError, C.ConfigMissing):
                self._json(500, {"error": "meter ledger unavailable"})
            return
        if path == "/api/events":
            try:
                self._json(200, {"events": today_events()})
            except (OSError, ValueError) as exc:
                self._json(500, {"error": str(exc)})
            return
        if path == "/api/lanes":
            self._lane_json(lambda router: router.observability())
            return
        self._json(404, {"error": "not found"})

    def _meter_user(self):
        raw = self.headers.get("X-Anvil-Meter-User") or ""
        if re.fullmatch(r"[A-Za-z0-9_-]{8,80}", raw):
            return raw
        return None

    def _usage_json(self, fn):
        try:
            import usage_layer as U
            self._json(200, fn(U))
        except C.ConfigMissing as exc:
            self._json(409, {"error": exc.msg})
        except (OSError, ValueError) as exc:
            self._json(500, {"error": str(exc)})

    def _lane_json(self, fn):
        """Read-only lane views. Credit: Federalist Patriot. Writes nothing."""
        try:
            self._json(200, fn(_lane_router()))
        except (OSError, ValueError):
            self._json(500, {"error": "lane router unavailable"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            body = self._read()
            if path == "/api/lanes/preview":
                if not isinstance(body, dict):
                    raise ValueError("body must be an object")
                self._lane_json(lambda router: router.preview(body))
                return
            if path == "/api/profile":
                name = body.get("name") if isinstance(body, dict) else None
                C.set_routing_profile(name)
                self._json(200, C.panel_state())
                return
            if path == "/api/custom":
                profile = body.get("profile") if isinstance(body, dict) else None
                C.normalize_profile(profile)
                C.config_path()
                C.write_custom(profile)
                C.set_routing_profile("custom")
                self._json(200, C.panel_state())
                return
            if path == "/api/usage/refresh":
                meter_user = self._meter_user()
                def run(U, meter_user=meter_user):
                    summary = U.record_usage_round(meter_user=meter_user)
                    board = U.usage_board()
                    board["round"] = summary
                    return board
                self._usage_json(run)
                return
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
            if path == "/api/harness":
                C.add_harness(
                    body.get("name"),
                    body.get("family"),
                    route=body.get("route", False),
                    account=body.get("account") or None,
                    timeout_s=None if body.get("timeout_s") in ("", None) else body.get("timeout_s"),
                    bin_path=body.get("bin") or None,
                )
                self._json(200, C.harness_view())
                return
            if path == "/api/harness/update":
                changes = {key: value for key, value in body.items() if key != "name"}
                C.update_harness(body.get("name"), changes)
                self._json(200, C.harness_view())
                return
            if path == "/api/harness/remove":
                C.remove_harness(body.get("name"))
                self._json(200, C.harness_view())
                return
            self._json(404, {"error": "not found"})
        except C.ConfigMissing as exc:
            self._json(409, {"error": exc.msg})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except OSError as exc:
            self._json(500, {"error": str(exc)})


def _lane_router():
    """Fresh decide-only router. Credit: Federalist Patriot. No audit file."""
    import lane_router as LR
    return LR.LaneRouter.load_default()


def _text(value):
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return str(value)


def today_events():
    """Today's UTC ledger rows from DISPATCH_STATE. Summaries are already redacted."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    directory = E.events_dir()
    if not os.path.isdir(directory):
        return []
    path = os.path.join(directory, day + ".jsonl")
    if not os.path.isfile(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            at = _text(item.get("at"))
            if not at.startswith(day):
                continue
            rows.append({
                "run_id": _text(item.get("run_id")),
                "kind": _text(item.get("kind")),
                "actor": _text(item.get("actor")),
                "status": _text(item.get("status")),
                "summary": E.clean_summary(item.get("summary")),
                "at": at,
            })
    return rows


def main():
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    sys.stdout.write("routing control http://%s:%s/\n" % (HOST, PORT))
    sys.stdout.flush()
    httpd.serve_forever()


if __name__ == "__main__":
    main()
