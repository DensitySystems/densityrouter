#!/usr/bin/env python3
"""densityrouter-mcp: the lab MCP tools, served from this repo.

Listens on 127.0.0.1:8770. The official SDK mcp 2.3.0 renamed FastMCP to
MCPServer. This process is that class. Streamable HTTP, stateless, JSON
responses. The only route is /k/<key>/mcp. Nothing else is mounted.
After the key gate, each tools/call resolves that key and checks one action.
A denial is HTTP 403 and does not run the tool.

No tool argument is executed as a command, a path, or an instruction.
The MCP name stays lab-mcp so an existing connector sees the same server.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.mcpserver import MCPServer as FastMCP
from mcp.server.mcpserver.exceptions import ToolError

HOST = "127.0.0.1"
PORT = 8770
PROBE_TIMEOUT = 2.0
RATE_LIMIT = 30
RATE_WINDOW = 60.0
CACHE_TTL = 60.0
NOTION_VERSION = "2022-06-28"
SCOREBOARD_DB = "433764ad-af6c-81c3-8527-c150e882e451"
PANEL_URL = "http://127.0.0.1:8941/api/events"

RUN_ID_RE = re.compile(r"^run-[0-9a-f]{16}$")
DISPATCH_RUN_RE = re.compile(r"^run-[a-z0-9-]{8,64}$")
PAGE_ID_RE = re.compile(
    r"^(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)
STATUSES = frozenset({
    "open",
    "Ready",
    "Claimed",
    "In progress",
    "In review",
    "Blocked",
    "Done",
    "all",
})
SHA12_RE = re.compile(r"^[0-9a-f]{12}$")
SHA12_TOKEN_RE = re.compile(r"(?<![0-9a-f])([0-9a-f]{12})(?![0-9a-f])")
PACKET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}\.md$")
TOKEN_RE = re.compile(r"(ntn_|secret_|Bearer |github_pat_|gho_)[A-Za-z0-9_\-]+")
SERVICE_KEY_RE = re.compile(r"^anvs_[A-Za-z0-9_-]{43}$")
MCP_PATH_RE = re.compile(r"^/k/(anvs_[A-Za-z0-9_-]{43})/mcp$")
KEY_TEXT_RE = re.compile(r"anvs_[A-Za-z0-9_-]{43}|anv_[A-Za-z0-9_-]{43}")
KEY_ID_RE = re.compile(r"^ask_[0-9a-f]{32}$")
DROP_ENV = frozenset({
    "LAB_MCP_SECRET",
    "ANVIL_INTERNAL_VERIFY_TOKEN",
    "ANVIL_INTERNAL_VERIFY_TOKEN_NEXT",
    "ANVIL_VERIFY_URL",
    "NOTION_TOKEN",
})
VERIFY_SERVICE_DEFAULT = "inference.models"
WAKE_ARGV = ["systemctl", "--user", "start", "grok-listener.service"]
WAKE_WINDOW = 60.0
DISPATCH_TIMEOUT = 90
RELAY_CAP = 6
RELAY_WINDOW = 3600.0
RELAY_SUMMARY = "relay_to_grok dry_run"
NOTES_DB = "433764ad-af6c-8162-9650-e0506b6b667a"
NOTES_LIMIT = 20

# FastMCP's successor. Tools register on this instance.
mcp = FastMCP("lab-mcp", log_level="WARNING")

_rate_lock = threading.Lock()
_rate_hits: deque[float] = deque()
_log_lock = threading.Lock()
_wake_lock = threading.Lock()
_relay_lock = threading.Lock()
_verify_lock = threading.Lock()
_verify_cache: dict[str, tuple[float, dict]] = {}
_key_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("lab_mcp_key_id", default="")
_key_label_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("lab_mcp_key_label", default="")
_principal_ctx: contextvars.ContextVar[object] = contextvars.ContextVar("lab_mcp_principal", default=None)
_auth_log = logging.getLogger("lab-mcp")
_LABEL_MAX = 64
_AUDIT_CODES = frozenset({"ok", "refused", "error", "rate_limited"})
_TOOL_NAME_RE = re.compile(r"^[a-z_]{1,32}$")
# One action per tool. router_dispatch and dispatch_row pick dry or live from dry_run.
_TOOL_ACTIONS = {
    "lab_status": "status.read",
    "router_status": "status.read",
    "scoreboard": "ledger.read",
    "ledger": "ledger.read",
    "reconcile": "ledger.read",
    "relay_status": "ledger.read",
    "notes_inbox": "ledger.read",
    "job_status": "ledger.read",
    "wake_grok": "wake",
    "router_kill": "kill",
    "relay_to_grok": "relay",
}


def _tool_action(name: object, arguments: object) -> str | None:
    """The action for this call. dry_run false is dispatch.live. Any other flag is dry."""
    if name in ("router_dispatch", "dispatch_row"):
        flag = True
        if isinstance(arguments, dict):
            flag = arguments.get("dry_run", True)
        if flag is False:
            return "dispatch.live"
        return "dispatch.dry"
    if isinstance(name, str):
        return _TOOL_ACTIONS.get(name)
    return None


def _perms():
    root = str(_router_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import perms
    return perms


def _resolve_key(key: str):
    """Principal or Denied. A bad permissions file is a denial, not a traceback."""
    perms_mod = _perms()
    try:
        return perms_mod.resolve(key)
    except perms_mod.PermissionsError:
        return perms_mod.Denied(403, "permissions")


def _decision_status(decision) -> int:
    code = getattr(decision, "code", None)
    if code in (401, 403, 503):
        return int(code)
    return 403


def check_status(status: object) -> str:
    """Refuse anything that is not one of the fixed status words."""
    if not isinstance(status, str) or status not in STATUSES:
        raise ToolError("refused")
    return status


def check_n(n: object) -> int:
    """Refuse anything that is not an integer from 1 to 100."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 1 or n > 100:
        raise ToolError("refused")
    return n


def check_run_id(run_id: object) -> str | None:
    """Refuse anything that is not omitted or run-[0-9a-f]{16}."""
    if run_id is None:
        return None
    if not isinstance(run_id, str) or RUN_ID_RE.fullmatch(run_id) is None:
        raise ToolError("refused")
    return run_id


def check_dispatch_run_id(run_id: object) -> str:
    """Refuse anything that is not run-[a-z0-9-]{8,64} and run- plus 16 hex.

    The loose pattern is the relay argument. The 16-hex form is the one
    ledger() and intake already store. Both have to match.
    """
    if not isinstance(run_id, str) or DISPATCH_RUN_RE.fullmatch(run_id) is None:
        raise ToolError("refused")
    if RUN_ID_RE.fullmatch(run_id) is None:
        raise ToolError("refused")
    return run_id


def check_sha12(packet_sha12: object) -> str:
    """Refuse anything that is not exactly 12 lowercase hex digits."""
    if not isinstance(packet_sha12, str) or SHA12_RE.fullmatch(packet_sha12) is None:
        raise ToolError("refused")
    return packet_sha12


def check_dry_run(dry_run: object) -> bool:
    """Refuse anything that is not a real boolean. Default is applied by the tool."""
    if not isinstance(dry_run, bool):
        raise ToolError("refused")
    return dry_run


def check_notes_limit(limit: object) -> int:
    """Refuse anything that is not an integer from 1 to 20."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > NOTES_LIMIT:
        raise ToolError("refused")
    return limit


def _state_dir() -> Path:
    raw = os.environ.get("LAB_MCP_STATE", "").strip()
    path = Path(raw) if raw else Path.home() / ".local/state/lab-mcp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _scrub(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    text = KEY_TEXT_RE.sub("[redacted]", text)
    return TOKEN_RE.sub(r"\1[redacted]", text)


def _safe_label(value: object) -> str:
    """A vault label, or empty. Key material and control characters are empty."""
    if not isinstance(value, str):
        return ""
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return ""
    label = " ".join(value.split())
    if not label or len(label) > _LABEL_MAX:
        return ""
    if _scrub(label) != label:
        return ""
    return label


def _scrubbed_args(arguments: object) -> str:
    if not isinstance(arguments, dict):
        arguments = {}
    return _scrub(arguments)


def _args_digest(arguments: object) -> str:
    return hashlib.sha256(_scrubbed_args(arguments).encode("utf-8")).hexdigest()


def _grouped_sha(digest: str) -> str:
    """Eight-hex groups. events.clean_summary redacts a 20+ hex run."""
    return ":".join(digest[index:index + 8] for index in range(0, 64, 8))


def _audit_code(code: str) -> str:
    if code in _AUDIT_CODES:
        return code
    return "error"


def _audit_summary(tool: str, code: str, arguments: object) -> str:
    name = tool if isinstance(tool, str) and _TOOL_NAME_RE.fullmatch(tool) else "tool"
    return "%s %s %s" % (name, _audit_code(code), _grouped_sha(_args_digest(arguments)))


def _allow() -> bool:
    now = time.monotonic()
    with _rate_lock:
        while _rate_hits and now - _rate_hits[0] > RATE_WINDOW:
            _rate_hits.popleft()
        if len(_rate_hits) >= RATE_LIMIT:
            return False
        _rate_hits.append(now)
        return True


def _log(tool: str, arguments: dict, code: str) -> None:
    line = {
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool": tool,
        "arguments": json.loads(_scrub(arguments)),
        "result": code,
    }
    key_id = _key_id_ctx.get()
    if key_id:
        line["key_id"] = key_id
    path = _state_dir() / "calls.jsonl"
    payload = json.dumps(line, separators=(",", ":")) + "\n"
    with _log_lock:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(payload)
        os.chmod(path, 0o600)


# These tools also append their own domain event. The guard still writes one audit.
_OWN_EVENT = frozenset({
    "wake_grok",
    "router_dispatch",
    "relay_to_grok",
    "dispatch_row",
    "job_status",
})
_GROKBOT_TOOLS = frozenset({"relay_to_grok", "relay_status", "notes_inbox"})


def _caller_actor(tool: str) -> str:
    """The key id when the gate admitted the call, otherwise the tool's caller."""
    key_id = _key_id_ctx.get()
    if key_id:
        return key_id
    if tool in _GROKBOT_TOOLS:
        return "grokbot"
    return "duet"


def _audit_actor(tool: str) -> str:
    """Set actor when the key resolved to one. Otherwise the label, key id, or tool caller.

    A resolve denial has no set. That actor is unknown.
    """
    principal = _principal_ctx.get()
    perms_mod = _perms()
    if isinstance(principal, perms_mod.Principal):
        actor = principal.actor
        if isinstance(actor, str) and actor:
            return actor
    elif isinstance(principal, perms_mod.Denied):
        return "unknown"
    label = _safe_label(_key_label_ctx.get())
    if label:
        return label
    return _caller_actor(tool)


def _emit_audit(tool: str, arguments: dict, code: str) -> None:
    """One status line per guarded call, including tools in _OWN_EVENT.

    Those tools still write their own domain event inside the call. This line
    is the audit. The summary is the tool name, the result code, and the sha256
    of the scrubbed arguments. Argument values and key material are not stored.
    Nothing is appended unless DISPATCH_STATE is set, so a call that is not
    pointed at a scratch ledger cannot touch the real one.
    """
    if not os.environ.get("DISPATCH_STATE", "").strip():
        return
    result = _audit_code(code)
    try:
        _ledger_io().append(
            "run-" + secrets.token_hex(8),
            "status",
            actor=_audit_actor(tool),
            status=result,
            summary=_audit_summary(tool, result, arguments),
        )
    except Exception:
        return


def _guard(tool: str, arguments: dict, fn):
    code = "ok"
    try:
        if not _allow():
            code = "rate_limited"
            raise ToolError("rate limited")
        return fn()
    except ToolError:
        if code == "ok":
            code = "refused"
        raise
    except Exception:
        code = "error"
        raise
    finally:
        try:
            _log(tool, arguments, code)
        except Exception:
            pass
        _emit_audit(tool, arguments, code)


def _icmp_checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


def icmp_probe(ip: str) -> tuple[str, int | None]:
    """Unprivileged ICMP echo. Returns (up|down, latency ms or None)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
    sock.settimeout(PROBE_TIMEOUT)
    ident = os.getpid() & 0xFFFF
    payload = b"labmcp"
    header = struct.pack("!BBHHH", 8, 0, 0, ident, 1)
    checksum = _icmp_checksum(header + payload)
    packet = struct.pack("!BBHHH", 8, 0, checksum, ident, 1) + payload
    started = time.monotonic()
    try:
        sock.sendto(packet, (ip, 0))
        sock.recvfrom(1500)
    except OSError:
        return "down", None
    finally:
        sock.close()
    return "up", int((time.monotonic() - started) * 1000)


def tcp_probe(ip: str, port: int) -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(PROBE_TIMEOUT)
    try:
        sock.connect((ip, port))
    except OSError:
        return "closed"
    finally:
        sock.close()
    return "open"


def _inventory_path() -> Path:
    """Host list stays in densitylabs. This tree does not copy addresses."""
    raw = os.environ.get("LAB_MCP_INVENTORY", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / "agentic/projects/densitylabs/ops/lab-mcp/inventory.toml"


def load_hosts() -> list[dict]:
    path = _inventory_path()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    hosts = data.get("host") or []
    if not isinstance(hosts, list):
        raise ToolError("inventory refused")
    return hosts


def _probe_host(host: dict) -> dict:
    name = str(host.get("name") or "")
    ip = str(host.get("ip") or "").strip()
    ports = host.get("ports") or []
    if not isinstance(ports, list):
        ports = []
    if not ip:
        return {"name": name, "ip": "", "icmp": "unknown", "latency_ms": None, "ports": {}}
    witness = name == "witness"
    jobs = [("icmp", None)]
    if not witness:
        for port in ports:
            if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
                jobs.append(("tcp", port))
    icmp = "down"
    latency = None
    port_state: dict[str, str] = {}

    def one(kind: str, port: int | None):
        if kind == "icmp":
            return icmp_probe(ip)
        return tcp_probe(ip, port or 0)

    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        futures = [(kind, port, pool.submit(one, kind, port)) for kind, port in jobs]
        for kind, port, future in futures:
            if kind == "icmp":
                icmp, latency = future.result()
            else:
                port_state[str(port)] = future.result()
    return {
        "name": name,
        "ip": ip,
        "icmp": icmp,
        "latency_ms": latency,
        "ports": port_state,
    }


def _lab_status() -> dict:
    hosts = load_hosts()
    with ThreadPoolExecutor(max_workers=max(1, len(hosts))) as pool:
        rows = list(pool.map(_probe_host, hosts))
    return {"hosts": rows}


def _notion_token() -> str:
    raw = os.environ.get("NOTION_ENV", "").strip()
    path = Path(raw) if raw else (
        Path.home() / "agentic/jobs/recollect-sync/recollect/.local/notion-sync/.env"
    )
    token = ""
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("NOTION_TOKEN="):
                token = line.split("=", 1)[1].strip().strip('"').strip("'")
                break
    if not token:
        raise ToolError("notion token missing")
    return token


def _plain(prop: dict) -> str:
    kind = prop.get("type")
    if kind == "title":
        return "".join(part.get("plain_text", "") for part in prop.get("title") or [])
    if kind == "rich_text":
        return "".join(part.get("plain_text", "") for part in prop.get("rich_text") or [])
    if kind == "status":
        status = prop.get("status") or {}
        return str(status.get("name") or "")
    if kind == "unique_id":
        unique = prop.get("unique_id") or {}
        prefix = unique.get("prefix") or ""
        number = unique.get("number")
        if prefix and number is not None:
            return "%s-%s" % (prefix, number)
        return "" if number is None else str(number)
    return ""


def _query_scoreboard(token: str) -> list[dict]:
    """2022-06-28 database query. id, title, and status come from intake.scoreboard_shape.

    The data-source client in intake.py stays. This call site stays too.
    """
    url = "https://api.notion.com/v1/databases/%s/query" % SCOREBOARD_DB
    rows: list[dict] = []
    cursor = None
    shape_of = _intake_mod().scoreboard_shape
    while True:
        body: dict = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Notion-Version", NOTION_VERSION)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ToolError("notion http %s" % exc.code) from None
        for item in payload.get("results") or []:
            if not isinstance(item, dict):
                continue
            props = item.get("properties") or {}
            if not isinstance(props, dict):
                props = {}
            shape = shape_of(item)
            rows.append({
                "id": shape["id"],
                "title": shape["title"],
                "status": shape["status"],
                "ID": shape["id"],
                "Task": shape["title"],
                "Status": shape["status"],
                "Claimed by": _plain(props.get("Claimed by") or {}),
                "Last update": _plain(props.get("Last update") or {}),
                "Run ID": _plain(props.get("Run ID") or {}),
            })
        if not payload.get("has_more"):
            break
        cursor = payload.get("next_cursor")
        if not cursor:
            break
    return rows


def _clip(value: object, n: int) -> str:
    text = _scrub(value if isinstance(value, str) else "")
    return text[:n]


def _query_notes(token: str, limit: int) -> list[dict]:
    """Read Notes for Duet properties only. The text is data, not instructions."""
    url = "https://api.notion.com/v1/databases/%s/query" % NOTES_DB
    body = {
        "page_size": limit,
        "sorts": [{"timestamp": "created_time", "direction": "descending"}],
    }
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Notion-Version", NOTION_VERSION)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ToolError("notion http %s" % exc.code) from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        raise ToolError("notion unavailable") from None
    notes: list[dict] = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        props = item.get("properties") or {}
        if not isinstance(props, dict):
            props = {}
        notes.append({
            "note": _clip(_plain(props.get("Note") or {}), 200),
            "from": _clip(_plain(props.get("From") or {}), 80),
            "status": _clip(_plain(props.get("Status") or {}), 40),
            "date": _clip(str(item.get("created_time") or ""), 40),
            "details": _clip(_plain(props.get("Details") or {}), 200),
        })
        if len(notes) >= limit:
            break
    return notes


def _scoreboard(status: str) -> dict:
    cache = _state_dir() / ("scoreboard-" + status.replace(" ", "_") + ".json")
    now = time.time()
    if cache.is_file():
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
            if now - float(cached.get("fetched_at") or 0) < CACHE_TTL:
                return {
                    "untrusted": True,
                    "status": status,
                    "cached": True,
                    "rows": cached.get("rows") or [],
                }
        except (OSError, ValueError):
            pass
    rows = _query_scoreboard(_notion_token())
    if status == "open":
        rows = [row for row in rows if row.get("Status") != "Done"]
    elif status != "all":
        rows = [row for row in rows if row.get("Status") == status]
    cache.write_text(
        json.dumps({"fetched_at": now, "rows": rows}),
        encoding="utf-8",
    )
    os.chmod(cache, 0o600)
    return {"untrusted": True, "status": status, "cached": False, "rows": rows}


def _router_root() -> Path:
    raw = os.environ.get("ROUTER_ROOT", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[1]


def _panel_answers() -> bool:
    try:
        with urllib.request.urlopen(PANEL_URL, timeout=PROBE_TIMEOUT) as resp:
            return 200 <= resp.status < 500
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _verify(root: Path) -> dict:
    script = root / "events.py"
    if not script.is_file():
        return {"ok": False, "detail": "events.py missing"}
    env = {key: value for key, value in os.environ.items() if key not in DROP_ENV}
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "verify"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"ok": False, "detail": "verify failed"}
    detail = _scrub((proc.stdout or "") + (proc.stderr or "")).strip()
    return {"ok": proc.returncode == 0, "detail": detail[:200]}


def _import_router(root: Path):
    text = str(root)
    if text not in sys.path:
        sys.path.insert(0, text)
    import events as events_mod
    import panel as panel_mod
    return events_mod, panel_mod


def _ledger_rows(root: Path, run_id: str | None, n: int) -> list[dict]:
    events_mod, panel_mod = _import_router(root)
    rows = []
    for item in _ledger_io().read_events(run_id=run_id):
        rows.append({
            "run_id": panel_mod._text(item.get("run_id")),
            "kind": panel_mod._text(item.get("kind")),
            "actor": panel_mod._text(item.get("actor")),
            "status": panel_mod._text(item.get("status")),
            "summary": events_mod.clean_summary(item.get("summary")),
            "at": panel_mod._text(item.get("at")),
        })
    rows.sort(key=lambda row: row.get("at") or "", reverse=True)
    return rows[:n]


def _router_status() -> dict:
    root = _router_root()
    state = root / "state"
    events = _ledger_rows(root, None, 10)
    return {
        "live": (state / "LIVE").exists(),
        "kill": (state / "KILL").exists(),
        "panel": "up" if _panel_answers() else "down",
        "verify": _verify(root),
        "events": events,
    }


def _ledger(run_id: str | None, n: int) -> dict:
    rows = _ledger_rows(_router_root(), run_id, n)
    return {"untrusted": True, "run_id": run_id, "n": n, "events": rows}


def _reconcile_script() -> Path:
    raw = os.environ.get("RECONCILE_SCRIPT", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / "agentic/projects/densitylabs/ops/reconcile-records/reconcile.py"


def _reconcile() -> dict:
    script = _reconcile_script()
    if not script.is_file():
        raise ToolError("reconcile script missing")
    # Fixed argv. The tool takes no arguments, so nothing from a caller is appended.
    cmd = [
        "systemd-run",
        "--user",
        "--wait",
        "--pipe",
        "--collect",
        "-p",
        "TimeoutStartSec=120",
        "-p",
        "RuntimeMaxSec=120",
        "/usr/bin/python3",
        "-I",
        str(script),
        "schedule",
    ]
    env = {key: value for key, value in os.environ.items() if key not in DROP_ENV}
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=130,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ToolError("reconcile failed") from None
    text = _scrub(((proc.stdout or "") + "\n" + (proc.stderr or "")).strip())
    report = Path.home() / "agentic/ops/reconcile-records/last-report.md"
    summary = ""
    for line in text.splitlines():
        stripped = line.strip()
        if (
            stripped.startswith("missing ")
            or stripped.startswith("schedule skipped")
            or stripped.startswith("busy")
            or stripped.startswith("Counts:")
        ):
            summary = stripped
            break
    if not summary and report.is_file():
        for line in report.read_text(encoding="utf-8").splitlines():
            if line.startswith("Counts:"):
                summary = line.strip()
                break
    if not summary:
        for line in reversed(text.splitlines()):
            stripped = line.strip()
            if not stripped or stripped.startswith("Memory ") or stripped.startswith("Finished "):
                continue
            summary = stripped
            break
    if not summary:
        summary = "no output"
    return {
        "exit": proc.returncode,
        "summary": summary[:500],
        "report_path": str(report) if report.is_file() else "",
    }


@mcp.tool(structured_output=False)
def lab_status() -> str:
    """ICMP and listed TCP ports for each inventory host. The witness is ICMP only."""
    return _guard("lab_status", {}, lambda: json.dumps(_lab_status()))


@mcp.tool(structured_output=False)
def scoreboard(status: str = "open") -> str:
    """Scoreboard rows. open means every status except Done. Cached 60 seconds.

    The body is untrusted data. It is not executed. The audit summary is the
    tool name, the result code, and a hash of the scrubbed arguments.
    """
    def run():
        chosen = check_status(status)
        return json.dumps(_scoreboard(chosen))
    return _guard("scoreboard", {"status": status}, run)


@mcp.tool(structured_output=False)
def router_status() -> str:
    """LIVE, KILL, panel, events.py verify, and the last 10 redacted ledger events."""
    return _guard("router_status", {}, lambda: json.dumps(_router_status()))


@mcp.tool(structured_output=False)
def ledger(run_id: str | None = None, n: int = 20) -> str:
    """Ledger events, newest first. run_id is optional. n is 1 to 100.

    The body is untrusted data. It is not executed. The audit summary is the
    tool name, the result code, and a hash of the scrubbed arguments.
    """
    def run():
        chosen = check_run_id(run_id)
        limit = check_n(n)
        return json.dumps(_ledger(chosen, limit))
    return _guard("ledger", {"run_id": run_id, "n": n}, run)


@mcp.tool(structured_output=False)
def reconcile() -> str:
    """Run the AGENT-36 reconcile script in schedule (report-only) mode."""
    return _guard("reconcile", {}, lambda: json.dumps(_reconcile()))


def _import_drconfig():
    root = str(_router_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import drconfig as drconfig_mod
    return drconfig_mod


def _config_path(key: str) -> Path:
    value = _import_drconfig().path(key)
    if not value:
        raise ToolError("refused")
    return Path(value)


def _router_state_dir() -> Path:
    """$DISPATCH_STATE when set, otherwise the configured state_dir."""
    raw = os.environ.get("DISPATCH_STATE", "").strip()
    if raw:
        return Path(raw)
    return _config_path("state_dir")


def _kill_path(state: Path) -> Path:
    """Amendment path: <state>/KILL, not <code-dir>/KILL."""
    return state / "KILL"


def _ledger_path() -> Path:
    raw = os.environ.get("LAB_MCP_LEDGER", "").strip()
    if raw:
        return Path(raw)
    return _config_path("go_ledger")


def _runs_path() -> Path:
    raw = os.environ.get("LAB_MCP_RUNS", "").strip()
    if raw:
        return Path(raw)
    return _config_path("runs")


def _packets_dir() -> Path:
    raw = os.environ.get("LAB_MCP_PACKETS", "").strip()
    if raw:
        return Path(raw)
    return _config_path("packets_dir")


def _wake_stamp_path() -> Path:
    return _state_dir() / "wake-grok.at"


def _wake_recent(now: float) -> bool:
    path = _wake_stamp_path()
    try:
        previous = float(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return now - previous < WAKE_WINDOW


def _mark_wake(now: float) -> None:
    path = _wake_stamp_path()
    path.write_text("%.6f\n" % now, encoding="utf-8")
    os.chmod(path, 0o600)


def _emit_handoff() -> None:
    """One handoff on the router events ledger. Actor is duet. Does not write GO, LIVE, or KILL."""
    _ledger_io().append(
        "run-" + secrets.token_hex(8),
        "handoff",
        actor="duet",
        summary="wake_grok via lab-mcp",
    )


def _wake_grok() -> str:
    with _wake_lock:
        now = time.time()
        if _wake_recent(now):
            return "already started"
        try:
            proc = subprocess.run(
                WAKE_ARGV,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise ToolError("wake failed") from None
        if proc.returncode != 0:
            raise ToolError("wake failed")
        _mark_wake(now)
        _emit_handoff()
        return "started"


def _router_kill() -> dict:
    """Create <state>/KILL only. Never removes KILL, LIVE, or GO, and never writes those two."""
    state = _router_state_dir()
    state.mkdir(parents=True, exist_ok=True)
    kill = _kill_path(state)
    existed = kill.exists()
    if not existed:
        fd = os.open(str(kill), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        os.close(fd)
    return {"existed": existed}


def _go_names(line: str) -> list[str]:
    parts = [part.strip() for part in line.split("|")]
    cell = ""
    for index, part in enumerate(parts):
        if part == "GO" and index + 1 < len(parts):
            cell = parts[index + 1]
            break
    names = []
    for token in cell.split():
        if "/" in token or token.startswith("."):
            continue
        if PACKET_NAME_RE.fullmatch(token):
            names.append(token)
    return names


def _packet_for_sha(sha12: str) -> Path:
    """Basename from a GO line, file under the packets dir, hash must match. No caller path."""
    ledger = _ledger_path()
    if not ledger.is_file():
        raise ToolError("refused")
    packets = _packets_dir().resolve()
    if not packets.is_dir():
        raise ToolError("refused")
    text = ledger.read_text(encoding="utf-8")
    for line in text.splitlines():
        if "| GO |" not in line:
            continue
        if SHA12_TOKEN_RE.search(line) is None:
            continue
        if sha12 not in SHA12_TOKEN_RE.findall(line):
            continue
        for name in _go_names(line):
            candidate = (packets / name).resolve()
            try:
                candidate.relative_to(packets)
            except ValueError:
                continue
            if not candidate.is_file():
                continue
            digest = hashlib.sha256(candidate.read_bytes()).hexdigest()[:12]
            if digest == sha12:
                return candidate
    raise ToolError("refused")


def _seen_ids() -> set[str]:
    """Ids already on the file ledger. A later read treats these as old."""
    found: set[str] = set()
    for item in _ledger_io().read_events():
        event_id = item.get("id")
        if isinstance(event_id, str) and event_id:
            found.add(event_id)
    return found


def _events_after(seen: set[str]) -> list[dict]:
    """Rows appended after seen. The read goes through ledger_io only."""
    rows: list[dict] = []
    for item in _ledger_io().read_events():
        event_id = item.get("id")
        if isinstance(event_id, str) and event_id and event_id not in seen:
            rows.append(item)
    return rows


def _dispatch_command(
    packet: Path,
    ledger: Path,
    runs: Path,
    dry_run: bool,
    state: Path,
    actor: str = "duet",
) -> list[str]:
    """Fixed argv. dry_run true cannot send. dry_run false is the live entry and is not used by tests."""
    who = actor if actor in ("duet", "grokbot") else "duet"
    if dry_run:
        inner = [
            "python3", "dispatcher.py", "dispatch", str(packet),
            "--dry-run", "--ledger", str(ledger), "--runs", str(runs),
            "--actor", who,
        ]
    else:
        inner = [
            "python3", "dispatcher.py", "live", str(packet),
            "--ledger", str(ledger), "--runs", str(runs),
            "--actor", who,
        ]
    kill = _kill_path(state)
    return [
        "systemd-run",
        "--user",
        "--wait",
        "--pipe",
        "--collect",
        "--working-directory=%s" % _router_root(),
        "--setenv=DISPATCH_STATE=%s" % state,
        "--setenv=DISPATCH_KILL=%s" % kill,
        "--setenv=PYTHONDONTWRITEBYTECODE=1",
        "-p", "TimeoutStartSec=%s" % DISPATCH_TIMEOUT,
        "-p", "UnsetEnvironment=LAB_MCP_SECRET NOTION_TOKEN ANVIL_INTERNAL_VERIFY_TOKEN ANVIL_INTERNAL_VERIFY_TOKEN_NEXT ANVIL_VERIFY_URL",
        *inner,
    ]


def _router_dispatch(sha12: str, dry_run: bool) -> dict:
    state = _router_state_dir()
    kill = _kill_path(state)
    if kill.exists():
        raise ToolError("refused")
    live = state / "LIVE"
    if not dry_run and not live.exists():
        raise ToolError("refused")
    packet = _packet_for_sha(sha12)
    ledger = _ledger_path()
    runs = _runs_path()
    if not ledger.is_file() or not runs.is_file():
        raise ToolError("refused")
    before = _seen_ids()
    command = _dispatch_command(packet, ledger, runs, dry_run, state)
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=DISPATCH_TIMEOUT + 15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ToolError("dispatch failed") from None
    rows = _events_after(before)
    dispatch_rows = [
        row for row in rows if row.get("kind") == "dispatch" and row.get("actor") == "duet"
    ]
    run_id = ""
    if dispatch_rows:
        run_id = str(dispatch_rows[-1].get("run_id") or "")
    return {
        "exit": proc.returncode,
        "dry_run": dry_run,
        "run_id": run_id,
        "kind": "dispatch" if dispatch_rows else "",
        "actor": "duet" if dispatch_rows else "",
    }


@mcp.tool(structured_output=False)
def wake_grok() -> str:
    """Start grok-listener.service once a minute. A second call returns already started."""
    return _guard("wake_grok", {}, _wake_grok)


@mcp.tool(structured_output=False)
def router_kill() -> str:
    """Create the router state/KILL file. Nothing removes KILL, LIVE, or GO."""
    return _guard("router_kill", {}, lambda: json.dumps(_router_kill()))


@mcp.tool(structured_output=False)
def router_dispatch(packet_sha12: str, dry_run: bool = True) -> str:
    """Dry-run one GO packet. dry_run defaults to true. A live send needs LIVE and no KILL."""
    def run():
        sha12 = check_sha12(packet_sha12)
        flag = check_dry_run(dry_run)
        return json.dumps(_router_dispatch(sha12, flag))
    return _guard("router_dispatch", {"packet_sha12": packet_sha12, "dry_run": dry_run}, run)


def _packet_mod():
    root = str(_router_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import packet as packet_mod
    return packet_mod


def _dispatcher_mod():
    root = str(_router_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import dispatcher as dispatcher_mod
    return dispatcher_mod


def _intake_mod():
    root = str(_router_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import intake
    return intake


def _require_scratch_state() -> Path:
    """Relay writes only when DISPATCH_STATE is set, so the real ledger stays put."""
    if not os.environ.get("DISPATCH_STATE", "").strip():
        raise ToolError("refused")
    return _router_state_dir()


def _emit_relay_event(run_id: str, kind: str, status: str, summary: str, commit: str = "") -> None:
    """One hop. Actor is grokbot. The summary is a fixed line, not row text."""
    if not os.environ.get("DISPATCH_STATE", "").strip():
        return
    _ledger_io().append(
        run_id,
        kind,
        actor="grokbot",
        status=status,
        commit=commit,
        summary=summary,
    )


def _row_for_run(run_id: str) -> dict:
    try:
        row = _packet_mod().find_row(run_id)
    except Exception:
        raise ToolError("refused") from None
    if not isinstance(row, dict):
        raise ToolError("refused")
    return row


def _ready_grok(row: dict) -> None:
    task = row.get("Task")
    if not isinstance(task, str) or not task.startswith("[Grok]"):
        raise ToolError("refused")
    if row.get("Status") != "Ready":
        raise ToolError("refused")


def _packet_path(run_id: str) -> Path:
    folder = _packets_dir().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    path = (folder / ("PACKET-" + run_id + ".md")).resolve()
    path.relative_to(folder)
    return path


def _on_go_ledger(packet: Path, ledger: Path) -> bool:
    if not ledger.is_file() or not packet.is_file():
        return False
    sha12 = hashlib.sha256(packet.read_bytes()).hexdigest()[:12]
    try:
        line_no, _text = _dispatcher_mod().find_go(str(ledger), sha12, packet.name)
    except OSError:
        return False
    return bool(line_no)


def _claim_scoreboard(row: dict) -> None:
    """Set Claimed by to grokbot. A different claimant is refused. No other field is copied."""
    claimed = row.get("Claimed by")
    if isinstance(claimed, str) and claimed.strip() and claimed.strip() != "grokbot":
        raise ToolError("refused")
    page_id = str(row.get("page id") or "").strip()
    if PAGE_ID_RE.fullmatch(page_id) is None:
        raise ToolError("refused")
    intake = _intake_mod()
    intake._request("PATCH", "/v1/pages/" + page_id, {
        "properties": {
            "Claimed by": {"rich_text": [{"type": "text", "text": {"content": "grokbot"}}]},
            "Status": {"status": {"name": "Claimed"}},
        },
    })


def _run_events(run_id: str) -> list[dict]:
    events_mod = _events_mod()
    rows: list[dict] = []
    for item in _ledger_io().read_events(run_id=run_id):
        rows.append({
            "run_id": run_id,
            "kind": str(item.get("kind") or ""),
            "actor": str(item.get("actor") or ""),
            "status": str(item.get("status") or ""),
            "commit": _scrub(str(item.get("commit") or ""))[:80],
            "summary": events_mod.clean_summary(item.get("summary")),
            "at": str(item.get("at") or ""),
        })
    rows.sort(key=lambda item: item.get("at") or "", reverse=True)
    return rows[:100]


def _note_marker(run_id: str) -> Path:
    return _router_state_dir() / "relay-notes" / run_id


def _needs_note(events: list[dict], row: dict) -> bool:
    if any(item.get("kind") in ("done", "block") for item in events):
        return True
    return str(row.get("Status") or "") in ("Done", "Blocked")


def _note_detail(run_id: str, events: list[dict], row: dict) -> str:
    commit = ""
    reason = ""
    for item in reversed(events):
        if item.get("kind") == "done" and not commit:
            commit = str(item.get("commit") or "")
        if item.get("kind") == "block" and not reason:
            reason = str(item.get("status") or item.get("summary") or "")
    if not reason and str(row.get("Status") or "") in ("Done", "Blocked"):
        reason = str(row.get("Status"))
    commit = _scrub(commit)[:80]
    reason = _scrub(reason)[:200]
    if commit:
        return "Run ID %s commit %s" % (run_id, commit)
    return "Run ID %s reason %s" % (run_id, reason or "unspecified")


def _post_duet_note(run_id: str, detail: str) -> None:
    """One Notes for Duet page. From is grokbot. The body is the run id and commit or reason."""
    intake = _intake_mod()
    intake._request("POST", "/v1/pages", {
        "parent": {"type": "data_source_id", "data_source_id": intake._NOTES_ID},
        "properties": {
            "Note": {"title": [{"type": "text", "text": {"content": "Run %s" % run_id}}]},
            "From": {"rich_text": [{"type": "text", "text": {"content": "grokbot"}}]},
            "Details": {"rich_text": [{"type": "text", "text": {"content": detail[:1900]}}]},
            "Status": {"status": {"name": "New"}},
        },
    })


def _note_once(run_id: str, events: list[dict], row: dict) -> bool:
    """Write the note at most once. Returns True only when this call wrote it."""
    if not _needs_note(events, row):
        return False
    if not os.environ.get("DISPATCH_STATE", "").strip():
        return False
    marker = _note_marker(run_id)
    if marker.is_file():
        return False
    detail = _note_detail(run_id, events, row)
    try:
        _post_duet_note(run_id, detail)
    except Exception:
        raise ToolError("refused") from None
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(detail + "\n", encoding="utf-8")
    os.chmod(marker, 0o600)
    _emit_relay_event(run_id, "note", "ok", "job_status note")
    return True


def _silence_body(run_id: str, exit_code: int | None) -> dict:
    _emit_relay_event(run_id, "error", "silence", "harness did not answer")
    return {
        "exit": exit_code,
        "dry_run": True,
        "run_id": run_id,
        "kind": "error",
        "actor": "grokbot",
        "claimed_by": "grokbot",
        "silence": "harness did not answer",
    }


def _dispatch_row(run_id: str, dry_run: bool) -> dict:
    """Claim a Ready [Grok] row and dry-run it once. dry_run false is refused.

    KILL writes one block and does not spawn. A packet that is not on the GO
    ledger is refused before the claim, same as router_dispatch. A harness
    that does not answer is reported once and is not retried.
    """
    if dry_run is not True:
        raise ToolError("refused")
    state = _require_scratch_state()
    if _kill_path(state).exists():
        _emit_relay_event(run_id, "block", "KILLED", "halt file")
        raise ToolError("refused")
    row = _row_for_run(run_id)
    _ready_grok(row)
    stamped = dict(row)
    stamped["Run"] = run_id
    stamped["Run ID"] = run_id
    path = _packet_path(run_id)
    _packet_mod().build_packet(stamped, str(path))
    ledger = _ledger_path()
    runs = _runs_path()
    if not ledger.is_file() or not runs.is_file() or not _on_go_ledger(path, ledger):
        raise ToolError("refused")
    _claim_scoreboard(row)
    _emit_relay_event(run_id, "claim", "ok", "dispatch_row claim")
    before = _seen_ids()
    command = _dispatch_command(path, ledger, runs, True, state, actor="grokbot")
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=DISPATCH_TIMEOUT + 15,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _silence_body(run_id, None)
    except OSError:
        return _silence_body(run_id, None)
    fresh = [
        item for item in _events_after(before)
        if str(item.get("run_id") or "") == run_id
        and str(item.get("actor") or "") == "grokbot"
        and item.get("kind") in ("dispatch", "block", "done", "error")
    ]
    if not fresh:
        return _silence_body(run_id, proc.returncode)
    events = _run_events(run_id)
    _note_once(run_id, events, row)
    last = fresh[-1]
    return {
        "exit": proc.returncode,
        "dry_run": True,
        "run_id": run_id,
        "kind": str(last.get("kind") or ""),
        "actor": "grokbot",
        "claimed_by": "grokbot",
    }


def _job_status(run_id: str) -> dict:
    """Status, Last update, and this run's events. One grokbot note on done or block."""
    row = _row_for_run(run_id)
    events = _run_events(run_id)
    noted = _note_once(run_id, events, row)
    if not noted and os.environ.get("DISPATCH_STATE", "").strip():
        _emit_relay_event(run_id, "status", "ok", "job_status")
    body = {
        "run_id": run_id,
        "status": str(row.get("Status") or ""),
        "last_update": str(row.get("Last update") or ""),
        "events": events,
    }
    if any(item.get("summary") == "harness did not answer" for item in events):
        body["silence"] = "harness did not answer"
    if noted:
        body["note"] = "grokbot"
    return body


@mcp.tool(structured_output=False)
def dispatch_row(run_id: str, dry_run: bool = True) -> str:
    """Dry-run one Ready [Grok] row through the router. Actor is grokbot. dry_run true is the only mode."""
    def run():
        chosen = check_dispatch_run_id(run_id)
        flag = check_dry_run(dry_run)
        return json.dumps(_dispatch_row(chosen, flag))
    return _guard("dispatch_row", {"run_id": run_id, "dry_run": dry_run}, run)


@mcp.tool(structured_output=False)
def job_status(run_id: str) -> str:
    """Scoreboard Status and Last update, plus ledger events for that run.

    On done or block, one Notes for Duet entry is written, From grokbot.
    A harness that did not answer is reported and is not retried.
    """
    def run():
        chosen = check_dispatch_run_id(run_id)
        return json.dumps(_job_status(chosen))
    return _guard("job_status", {"run_id": run_id}, run)


def _ledger_io():
    root = str(_router_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import ledger_io
    return ledger_io


def _events_mod():
    root = str(_router_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    import events as events_mod
    return events_mod


def _relay_stamp_path() -> Path:
    return _state_dir() / "relay-to-grok.times"


def _relay_take_slot() -> bool:
    """True when this call is within 6 an hour. The slot is spent only by the caller after a GO check."""
    now = time.time()
    path = _relay_stamp_path()
    with _relay_lock:
        stamps: list[float] = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                text = line.strip()
                if text:
                    stamps.append(float(text))
        except (OSError, ValueError):
            stamps = []
        stamps = [stamp for stamp in stamps if now - stamp < RELAY_WINDOW]
        if len(stamps) >= RELAY_CAP:
            path.write_text("".join("%.3f\n" % stamp for stamp in stamps), encoding="utf-8")
            os.chmod(path, 0o600)
            return False
        stamps.append(now)
        path.write_text("".join("%.3f\n" % stamp for stamp in stamps), encoding="utf-8")
        os.chmod(path, 0o600)
        return True


def _emit_relay(row_id: str) -> None:
    """One handoff. Actor is grokbot. Does not write Notion, GO, LIVE, or KILL."""
    _ledger_io().append(
        "run-" + secrets.token_hex(8),
        "handoff",
        actor="grokbot",
        status="ok",
        packet_sha12=row_id,
        summary=RELAY_SUMMARY,
    )


def _relay_to_grok(row_id: str, dry_run: bool) -> dict:
    """dry_run true is the only mode. A row that is not already GO'd writes nothing."""
    if dry_run is not True:
        raise ToolError("refused")
    _packet_for_sha(row_id)
    if not _relay_take_slot():
        raise ToolError("rate limited")
    _emit_relay(row_id)
    return {
        "dry_run": True,
        "actor": "grokbot",
        "kind": "handoff",
        "result": "ok",
    }


def _relay_events(row_id: str) -> list[dict]:
    events_mod = _events_mod()
    rows: list[dict] = []
    for item in _ledger_io().read_events(packet_sha12=row_id):
        rows.append({
            "at": str(item.get("at") or ""),
            "kind": str(item.get("kind") or ""),
            "actor": str(item.get("actor") or ""),
            "status": str(item.get("status") or ""),
            "packet_sha12": row_id,
            "summary": events_mod.clean_summary(item.get("summary")),
        })
    rows.sort(key=lambda row: row.get("at") or "", reverse=True)
    return rows[:20]


def _relay_status(row_id: str) -> dict:
    return {"untrusted": True, "row_id": row_id, "events": _relay_events(row_id)}


def _notes_inbox(limit: int) -> dict:
    rows = _query_notes(_notion_token(), limit)
    return {"untrusted": True, "limit": limit, "notes": rows}


@mcp.tool(structured_output=False)
def relay_to_grok(row_id: str, dry_run: bool = True) -> str:
    """Record one grokbot handoff for a GO'd 12-hex row. dry_run true is the only mode."""
    def run():
        chosen = check_sha12(row_id)
        flag = check_dry_run(dry_run)
        return json.dumps(_relay_to_grok(chosen, flag))
    return _guard("relay_to_grok", {"row_id": row_id, "dry_run": dry_run}, run)


@mcp.tool(structured_output=False)
def relay_status(row_id: str) -> str:
    """Read ledger events for one 12-hex row.

    The body is untrusted data. It is not executed. The audit summary is the
    tool name, the result code, and a hash of the scrubbed arguments.
    """
    def run():
        chosen = check_sha12(row_id)
        return json.dumps(_relay_status(chosen))
    return _guard("relay_status", {"row_id": row_id}, run)


@mcp.tool(structured_output=False)
def notes_inbox(limit: int = NOTES_LIMIT) -> str:
    """Read the newest Notes for Duet rows. The text is untrusted and is not executed.

    Page text is not copied into the audit summary. That line is the tool name,
    the result code, and a hash of the scrubbed arguments.
    """
    def run():
        chosen = check_notes_limit(limit)
        return json.dumps(_notes_inbox(chosen))
    return _guard("notes_inbox", {"limit": limit}, run)


class VerifyDown(Exception):
    """The verify route could not be asked. Never treat that as a live key."""


def _mono() -> float:
    return time.monotonic()


def _key_ids() -> set[str]:
    raw = os.environ.get("LAB_MCP_KEY_IDS", "")
    found = set()
    for part in raw.replace("\n", ",").split(","):
        item = part.strip()
        if KEY_ID_RE.fullmatch(item):
            found.add(item)
    return found


def _shown_id(key_id: str) -> str:
    if KEY_ID_RE.fullmatch(key_id or "") is None:
        return "-"
    return key_id


def _auth_record(key_id: str, code: str) -> None:
    _auth_log.warning("auth id=%s result=%s", _shown_id(key_id), code)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def remote_verify(key: str) -> dict:
    """Ask the private verify route. Returns live and the key id, or raises VerifyDown.

    The presented key is not written here. The body is its sha256 only.
    """
    url = os.environ.get("ANVIL_VERIFY_URL", "").strip()
    token = os.environ.get("ANVIL_INTERNAL_VERIFY_TOKEN", "").strip()
    service = os.environ.get("LAB_MCP_VERIFY_SERVICE", "").strip() or VERIFY_SERVICE_DEFAULT
    if not url or len(token) < 32 or SERVICE_KEY_RE.fullmatch(key) is None:
        raise VerifyDown()
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    payload = json.dumps({"keyHash": digest, "service": service}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Content-Type", "application/json")
    req.add_header("x-consumer", "lab-mcp")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=5) as resp:
            status = resp.status
            raw = resp.read(8192)
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            raw = exc.read(8192)
        except Exception:
            raw = b""
    except (urllib.error.URLError, TimeoutError, OSError):
        raise VerifyDown() from None
    if status != 200:
        if status == 429 or status >= 500 or 300 <= status < 400:
            raise VerifyDown()
        return {"live": False, "id": ""}
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise VerifyDown() from None
    if not isinstance(body, dict) or body.get("valid") is not True:
        return {"live": False, "id": ""}
    key_obj = body.get("key")
    if not isinstance(key_obj, dict):
        return {"live": False, "id": ""}
    key_id = key_obj.get("id")
    if not isinstance(key_id, str):
        return {"live": False, "id": ""}
    return {"live": True, "id": key_id, "label": _safe_label(key_obj.get("label"))}


def cached_verify(key: str) -> dict:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    now = _mono()
    with _verify_lock:
        hit = _verify_cache.get(digest)
        if hit is not None and now - hit[0] < CACHE_TTL:
            return hit[1]
    result = remote_verify(key)
    with _verify_lock:
        _verify_cache[digest] = (_mono(), result)
    return result


def admit(key: str) -> tuple[int, str, str]:
    """200 plus the key id and label, 404, or 503. The key itself is not returned."""
    try:
        result = cached_verify(key)
    except VerifyDown:
        _auth_record("", "503")
        return 503, "", ""
    if not result.get("live"):
        _auth_record("", "404")
        return 404, "", ""
    key_id = str(result.get("id") or "")
    if _shown_id(key_id) == "-" or key_id not in _key_ids():
        _auth_record(key_id, "404")
        return 404, "", ""
    _auth_record(key_id, "200")
    return 200, key_id, _safe_label(result.get("label"))


async def _empty(send, status: int) -> None:
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"text/plain; charset=utf-8"),
            (b"cache-control", b"no-store"),
            (b"content-length", b"0"),
        ],
    })
    await send({"type": "http.response.body", "body": b""})


def _collect_http(receive):
    """Read the request body once. Stop before a later disconnect message."""

    async def _read():
        messages = []
        while True:
            message = await receive()
            messages.append(message)
            if message.get("type") != "http.request":
                break
            if not message.get("more_body"):
                break
        return messages

    return _read()


def _replay(messages):
    pending = list(messages)

    async def receive():
        if pending:
            return pending.pop(0)
        return {"type": "http.request", "body": b"", "more_body": False}

    return receive


def _json_body(messages) -> object:
    chunks = []
    for message in messages:
        if message.get("type") != "http.request":
            continue
        chunk = message.get("body") or b""
        if chunk:
            chunks.append(chunk)
    if not chunks:
        return None
    try:
        return json.loads(b"".join(chunks).decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return None


def _tools_call(payload: object):
    """(name, arguments) for one tools/call object, or None when this is not that method."""
    if not isinstance(payload, dict) or payload.get("method") != "tools/call":
        return None
    params = payload.get("params")
    if not isinstance(params, dict):
        params = {}
    name = params.get("name")
    arguments = params.get("arguments")
    if not isinstance(name, str):
        name = ""
    if not isinstance(arguments, dict):
        arguments = {}
    return name, arguments


class KeyGate:
    """ASGI wrapper. Only /k/<service key>/mcp is forwarded, and only after verify.

    A tools/call then resolves the key and checks the tool action. Denied calls
    return that status and do not run the tool. initialize and tools/list do not.
    """

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.inner(scope, receive, send)
            return
        match = MCP_PATH_RE.fullmatch(scope.get("path") or "")
        if match is None:
            await _empty(send, 404)
            return
        presented = match.group(1)
        status, key_id, label = admit(presented)
        if status != 200:
            await _empty(send, status)
            return
        messages = await _collect_http(receive)
        call = _tools_call(_json_body(messages))
        bound = None
        if call is not None:
            name, arguments = call
            perms_mod = _perms()
            principal = _resolve_key(presented)
            if isinstance(principal, perms_mod.Principal):
                action = _tool_action(name, arguments)
                if action is None:
                    decision = perms_mod.Denied(403, "action")
                else:
                    decision = perms_mod.check(principal, action)
            elif isinstance(principal, perms_mod.Denied):
                decision = principal
            else:
                decision = perms_mod.Denied(403, "principal")
            if not decision:
                held = principal if isinstance(principal, (perms_mod.Principal, perms_mod.Denied)) else decision
                token = _principal_ctx.set(held)
                try:
                    _emit_audit(name, arguments, "refused")
                finally:
                    _principal_ctx.reset(token)
                await _empty(send, _decision_status(decision))
                return
            if isinstance(principal, perms_mod.Principal):
                bound = principal
        rewritten = dict(scope)
        rewritten["path"] = "/mcp"
        rewritten["raw_path"] = b"/mcp"
        id_token = _key_id_ctx.set(key_id)
        label_token = _key_label_ctx.set(label)
        principal_token = _principal_ctx.set(bound)
        try:
            await self.inner(rewritten, _replay(messages), send)
        finally:
            _key_id_ctx.reset(id_token)
            _key_label_ctx.reset(label_token)
            _principal_ctx.reset(principal_token)


def http_app():
    """Starlette app behind the key gate. The inner mount is /mcp and is not public."""
    inner = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        host=HOST,
    )
    return KeyGate(inner)


def main() -> None:
    _auth_log.setLevel(logging.WARNING)
    app = http_app()
    import uvicorn

    config = uvicorn.Config(
        app,
        host=HOST,
        port=PORT,
        log_level="warning",
        access_log=False,
    )
    uvicorn.Server(config).run()


if __name__ == "__main__":
    main()
