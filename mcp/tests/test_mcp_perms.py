"""Permission sets after the key gate. Scratch files only. No live key and no network verify."""

import hashlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_lab_mcp as lab

import server

BUILDER_KEY = "anvs_" + ("C" * 43)
BUILDER_ID = "ask_" + ("c" * 32)
_LOOPBACK = ".".join(("127", "0", "0", "1"))
_TOKEN = "b" * 32
SHA = "0123456789ab"
RUN = "run-0123456789abcdef"

_DUET_ACTIONS = ["status.read", "ledger.read", "wake", "kill", "relay", "dispatch.dry"]
_BUILDER_ACTIONS = ["events.emit", "ledger.read", "status.read"]

DRY = [
    ("lab_status", {}, "_lab_status"),
    ("scoreboard", {"status": "open"}, "_scoreboard"),
    ("router_status", {}, "_router_status"),
    ("ledger", {"n": 1}, "_ledger"),
    ("reconcile", {}, "_reconcile"),
    ("wake_grok", {}, "_wake_grok"),
    ("router_kill", {}, "_router_kill"),
    ("router_dispatch", {"packet_sha12": SHA, "dry_run": True}, "_router_dispatch"),
    ("dispatch_row", {"run_id": RUN, "dry_run": True}, "_dispatch_row"),
    ("relay_to_grok", {"row_id": SHA, "dry_run": True}, "_relay_to_grok"),
    ("relay_status", {"row_id": SHA}, "_relay_status"),
    ("notes_inbox", {"limit": 1}, "_notes_inbox"),
    ("job_status", {"run_id": RUN}, "_job_status"),
]


def _set(actor, actions):
    return {
        "actor": actor,
        "actions": actions,
        "harnesses": [],
        "repos": ["DensitySystems/densityrouter", "DensitySystems/densitylabs"],
        "task_types": [],
        "live": False,
    }


def _install(monkeypatch, tmp_path, sets, keys, mode="env", verify_url="", centre=None):
    """Temp config, permissions, and a mode-0600 .env. The checkout files are not the ones read."""
    config = tmp_path / "gate-config.json"
    auth = {"mode": mode}
    if verify_url:
        auth["verify_url"] = verify_url
    config.write_text(json.dumps({"auth": auth}), encoding="utf-8")
    doc = {"version": 1, "sets": sets, "account_centre": centre or {}}
    perms_path = tmp_path / "gate-permissions.json"
    perms_path.write_text(json.dumps(doc), encoding="utf-8")
    lines = []
    for name, value in keys.items():
        lines.append("DENSITYROUTER_KEY_%s=%s" % (name.upper().replace("-", "_"), value))
    env_path = tmp_path / ".env"
    fd = os.open(str(env_path), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    monkeypatch.setenv("DENSITYROUTER_CONFIG", str(config))
    monkeypatch.setenv("DENSITYROUTER_PERMISSIONS", str(perms_path))
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    import perms
    perms._verify_cache.clear()
    return perms


def _duet_sets():
    return {
        "duet": _set("duet", _DUET_ACTIONS),
        "grok-build": _set("grok-build", _BUILDER_ACTIONS),
    }


def _post(client, key, name, arguments, req_id=1):
    return client.post(
        "/k/%s/mcp" % key,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )


def _calls_path(tmp_path):
    return tmp_path / "mcp-state" / "calls.jsonl"


@pytest.fixture(scope="module")
def client():
    app = server.http_app()
    with TestClient(app, base_url="http://%s:8770" % _LOOPBACK) as http:
        yield http


@pytest.fixture(autouse=True)
def allow_test_key(monkeypatch):
    monkeypatch.setenv("LAB_MCP_KEY_IDS", lab.TEST_ID)
    monkeypatch.delenv("ANVIL_VERIFY_URL", raising=False)
    monkeypatch.delenv("ANVIL_INTERNAL_VERIFY_TOKEN", raising=False)
    monkeypatch.delenv("LAB_MCP_SECRET", raising=False)

    def fake(key):
        if key == lab.TEST_KEY:
            return {"live": True, "id": lab.TEST_ID}
        if key == BUILDER_KEY:
            return {"live": True, "id": BUILDER_ID}
        return {"live": False, "id": ""}

    monkeypatch.setattr(server, "remote_verify", fake)
    server._verify_cache.clear()


@pytest.fixture
def real_router_untouched():
    before = lab._fingerprint(lab.REAL_STATE)
    yield
    lab._assert_real_untouched(before, lab.REAL_STATE)


def test_port_path_caps_and_the_action_map():
    assert server.PORT == 8770
    assert server.MCP_PATH_RE.fullmatch("/k/%s/mcp" % lab.TEST_KEY)
    assert server.RATE_LIMIT == 30
    assert server.RELAY_CAP == 6
    names = set(server._TOOL_ACTIONS) | {"router_dispatch", "dispatch_row"}
    assert names == set(lab.EIGHT)
    assert len(DRY) == 13
    assert {item[0] for item in DRY} == set(lab.EIGHT)
    assert server._tool_action("router_dispatch", {"dry_run": True}) == "dispatch.dry"
    assert server._tool_action("router_dispatch", {}) == "dispatch.dry"
    assert server._tool_action("dispatch_row", {"dry_run": False}) == "dispatch.live"
    assert server._tool_action("wake_grok", {}) == "wake"
    assert server._tool_action("not_a_tool", {}) is None


def test_initialize_and_tools_list_skip_the_set_check(client, monkeypatch):
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    import perms

    def boom(key=None):
        raise AssertionError("resolve called")

    monkeypatch.setattr(perms, "resolve", boom)
    assert lab._init(client, lab.TEST_KEY).status_code == 200
    listed = client.post(
        "/k/%s/mcp" % lab.TEST_KEY,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    assert listed.status_code == 200
    names = sorted(tool["name"] for tool in listed.json()["result"]["tools"])
    assert names == lab.EIGHT


def test_duet_key_calls_all_thirteen_tools_in_dry_mode(
    client, tmp_path, monkeypatch, real_router_untouched
):
    state = tmp_path / "state"
    server._rate_hits.clear()
    _install(
        monkeypatch,
        tmp_path,
        _duet_sets(),
        {"duet": lab.TEST_KEY, "grok-build": BUILDER_KEY},
    )
    lab._point_scratch(monkeypatch, tmp_path, state)
    lab._no_spawn(monkeypatch)
    called = []
    for _name, _args, inner in DRY:
        def make(label=inner):
            def fn(*_a, **_k):
                called.append(label)
                if label == "_wake_grok":
                    return "started"
                return {}
            return fn
        monkeypatch.setattr(server, inner, make())
    for index, (name, arguments, _inner) in enumerate(DRY, start=1):
        response = _post(client, lab.TEST_KEY, name, arguments, index)
        assert response.status_code == 200
        assert response.json()["result"].get("isError") is not True
        assert lab.TEST_KEY not in response.text
        assert BUILDER_KEY not in response.text
    assert called == [item[2] for item in DRY]
    rows = lab._event_rows(state)
    assert len(rows) == 13
    for row, (name, _arguments, _inner) in zip(rows, DRY):
        assert row["kind"] == "status"
        assert row["actor"] == "duet"
        assert row["status"] == "ok"
        assert row["summary"].startswith("%s ok " % name)
        blob = json.dumps(row)
        assert lab.TEST_KEY not in blob
        assert BUILDER_KEY not in blob
    calls = _calls_path(tmp_path)
    text = calls.read_text(encoding="utf-8")
    assert len([line for line in text.splitlines() if line.strip()]) == 13
    assert lab.TEST_KEY not in text
    assert not (state / "KILL").exists()
    assert not (state / "LIVE").exists()
    assert not (state / "GO").exists()


def _deny(client, tmp_path, monkeypatch, key, tool, arguments, actor, inner):
    state = tmp_path / "state"
    server._rate_hits.clear()
    monkeypatch.setenv("LAB_MCP_KEY_IDS", "%s,%s" % (lab.TEST_ID, BUILDER_ID))
    _install(
        monkeypatch,
        tmp_path,
        _duet_sets(),
        {"duet": lab.TEST_KEY, "grok-build": BUILDER_KEY},
    )
    lab._point_scratch(monkeypatch, tmp_path, state)
    lab._no_spawn(monkeypatch)
    called = []

    def fn(*_a, **_k):
        called.append(tool)
        return {}

    monkeypatch.setattr(server, inner, fn)
    response = _post(client, key, tool, arguments)
    assert response.status_code == 403
    assert response.text == ""
    assert key not in response.text
    assert called == []
    row = lab._one_audit(state, tool, "refused", arguments, (key, lab.TEST_KEY, BUILDER_KEY, SHA, RUN))
    assert row["actor"] == actor
    assert not _calls_path(tmp_path).exists()
    assert not (state / "KILL").exists()
    assert not (state / "LIVE").exists()
    assert not (state / "GO").exists()


def test_duet_key_router_dispatch_live_is_403(
    client, tmp_path, monkeypatch, real_router_untouched
):
    _deny(
        client,
        tmp_path,
        monkeypatch,
        lab.TEST_KEY,
        "router_dispatch",
        {"packet_sha12": SHA, "dry_run": False},
        "duet",
        "_router_dispatch",
    )


def test_duet_key_dispatch_row_live_is_403(
    client, tmp_path, monkeypatch, real_router_untouched
):
    _deny(
        client,
        tmp_path,
        monkeypatch,
        lab.TEST_KEY,
        "dispatch_row",
        {"run_id": RUN, "dry_run": False},
        "duet",
        "_dispatch_row",
    )


def test_builder_set_key_on_wake_grok_is_403(
    client, tmp_path, monkeypatch, real_router_untouched
):
    _deny(
        client,
        tmp_path,
        monkeypatch,
        BUILDER_KEY,
        "wake_grok",
        {},
        "grok-build",
        "_wake_grok",
    )


def test_unknown_key_after_the_gate_is_401(
    client, tmp_path, monkeypatch, real_router_untouched
):
    state = tmp_path / "state"
    _install(monkeypatch, tmp_path, _duet_sets(), {"duet": BUILDER_KEY})
    lab._point_scratch(monkeypatch, tmp_path, state)
    called = []
    monkeypatch.setattr(server, "_wake_grok", lambda: called.append("wake") or "started")
    response = _post(client, lab.TEST_KEY, "wake_grok", {})
    assert response.status_code == 401
    assert response.text == ""
    assert called == []
    row = lab._event_rows(state)
    assert len(row) == 1
    assert row[0]["actor"] == "unknown"
    assert row[0]["kind"] == "status"
    assert row[0]["summary"].startswith("wake_grok refused ")
    assert lab.TEST_KEY not in json.dumps(row[0])


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        self.server.posts.append(raw)
        body = json.dumps({
            "valid": True,
            "services": ["router"],
            "key": {"id": lab.TEST_ID},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


def test_account_centre_mode_uses_the_mapped_set(
    client, tmp_path, monkeypatch, real_router_untouched
):
    """A .env row would bind this key to grok-build, which cannot wake. The map says duet."""
    httpd = ThreadingHTTPServer((_LOOPBACK, 0), _Handler)
    httpd.posts = []
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        port = httpd.server_address[1]
        url = "http://%s:%d/verify" % (_LOOPBACK, port)
        state = tmp_path / "state"
        monkeypatch.setenv("ANVIL_INTERNAL_VERIFY_TOKEN", _TOKEN)
        _install(
            monkeypatch,
            tmp_path,
            _duet_sets(),
            {"grok-build": lab.TEST_KEY},
            mode="account-centre",
            verify_url=url,
            centre={lab.TEST_ID: "duet"},
        )
        lab._point_scratch(monkeypatch, tmp_path, state)
        lab._no_spawn(monkeypatch)
        called = []
        monkeypatch.setattr(server, "_wake_grok", lambda: called.append("wake") or "started")
        response = _post(client, lab.TEST_KEY, "wake_grok", {})
        assert response.status_code == 200
        assert called == ["wake"]
        assert lab.TEST_KEY not in response.text
        assert len(httpd.posts) == 1
        posted = json.loads(httpd.posts[0].decode("utf-8"))
        assert set(posted) == {"keyHash", "service"}
        assert posted["service"] == "router"
        digest = hashlib.sha256(lab.TEST_KEY.encode("utf-8")).hexdigest()
        assert posted["keyHash"] == digest
        assert lab.TEST_KEY not in httpd.posts[0].decode("utf-8")
        rows = lab._event_rows(state)
        assert len(rows) == 1
        assert rows[0]["actor"] == "duet"
        assert rows[0]["summary"].startswith("wake_grok ok ")
    finally:
        httpd.shutdown()
        httpd.server_close()
