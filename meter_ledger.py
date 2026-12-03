"""Metering ledger.

One JSON line per use, per usage log, and per hashed shell command.
The router score does not read this file. Shell rows store a sha256, not the command.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import socket
from datetime import datetime

FIELDS = ("at", "event", "user", "under", "where", "instance")
EVENTS = {"usage", "session", "shell"}
GENESIS = "0" * 64


def meter_path(usage_ledger=None):
    override = os.environ.get("METER_LEDGER")
    if override:
        return override
    if not usage_ledger:
        import usage_layer as U
        usage_ledger = U.ledger_path()
    directory = os.path.dirname(usage_ledger) or "."
    return os.path.join(directory, "meter-ledger.jsonl")


def _text(value, limit=80):
    if not isinstance(value, str):
        return "unknown"
    text = "".join(ch for ch in value if ch.isprintable()).strip()
    return (text or "unknown")[:limit]


def _under(harness):
    try:
        import drconfig as C
        spec = C.harness(harness) if harness else {}
    except Exception:
        spec = {}
    for key in ("account", "subscription"):
        label = spec.get(key) if isinstance(spec, dict) else None
        if isinstance(label, str) and label.strip() and not label.strip().startswith("<"):
            return label.strip()
    return harness or "unknown"


def _sha(value):
    if not isinstance(value, str) or len(value) != 64:
        return None
    for char in value:
        if char not in "0123456789abcdef":
            return None
    return value


def _account(value):
    if isinstance(value, str) and value.strip():
        return _text(value)
    for key in ("USER", "LOGNAME"):
        found = os.environ.get(key)
        if isinstance(found, str) and found.strip():
            return _text(found)
    return "unknown"


def note_shell(command, where_cwd=False, user=None, under=None, where=None):
    """Record one shell command as a sha256. The command text is not stored."""
    if not isinstance(command, str) or not command.strip():
        return None
    who = _account(user)
    account = _account(under) if isinstance(under, str) and under.strip() else who
    host = socket.gethostname() or "host"
    if isinstance(where, str) and where.strip():
        place = where
    elif where_cwd:
        try:
            place = "%s:%s" % (host, os.getcwd())
        except OSError:
            place = "%s:shell" % host
    else:
        place = "%s:shell" % host
    record = {
        "at": datetime.now().astimezone().isoformat(),
        "event": "shell",
        "user": who,
        "under": account,
        "where": _text(place, 120),
        "instance": "bash",
        "hash": hashlib.sha256(command.encode("utf-8")).hexdigest(),
    }
    return append_record(record, meter_path())


def note_usage(row, usage_ledger=None, user=None):
    """Record one usage log. Stores who, where, and the account it ran under."""
    if not isinstance(row, dict):
        return None
    harness = row.get("harness") if isinstance(row.get("harness"), str) else "unknown"
    who = user if isinstance(user, str) and user.strip() else row.get("bot_id")
    instance = row.get("event") if isinstance(row.get("event"), str) else row.get("request_id")
    host = socket.gethostname() or "host"
    record = {
        "at": row.get("ts") if isinstance(row.get("ts"), str) and row.get("ts").strip() else datetime.now().astimezone().isoformat(),
        "event": "usage",
        "user": _text(who),
        "under": _text(_under(harness)),
        "where": _text("%s:%s" % (host, harness), 120),
        "instance": _text(instance if isinstance(instance, str) else "usage"),
    }
    return append_record(record, meter_path(usage_ledger))


def _last_chain(handle):
    """Newest shell chain in an open binary ledger, or the genesis chain."""
    handle.seek(0, os.SEEK_END)
    pos = handle.tell()
    carry = b""
    while pos > 0:
        take = 8192 if pos >= 8192 else pos
        pos -= take
        handle.seek(pos)
        blob = handle.read(take) + carry
        lines = blob.split(b"\n")
        carry = lines[0] if pos > 0 else b""
        if pos > 0:
            lines = lines[1:]
        for raw in reversed(lines):
            if not raw.strip():
                continue
            try:
                item = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            found = _sha(item.get("chain")) if isinstance(item, dict) else None
            if found:
                handle.seek(0, os.SEEK_END)
                return found
    handle.seek(0, os.SEEK_END)
    return GENESIS


def append_record(record, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    payload = {key: record[key] for key in FIELDS}
    digest = _sha(record.get("hash"))
    if digest and record.get("event") == "shell":
        payload["hash"] = digest
    with open(path, "ab+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            if payload.get("hash"):
                payload["chain"] = hashlib.sha256(
                    (_last_chain(handle) + "\n" + payload["hash"]).encode("utf-8")
                ).hexdigest()
                record["hash"] = payload["hash"]
                record["chain"] = payload["chain"]
            handle.seek(0, os.SEEK_END)
            handle.write((json.dumps(payload, sort_keys=True) + "\n").encode("utf-8"))
            handle.flush()
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return record


def read_records(path=None, limit=5000):
    path = path or meter_path()
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as handle:
        lines = handle.readlines()[-limit:]
    rows = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("event") not in EVENTS:
            continue
        row = {key: _text(item.get(key), 120 if key in ("where", "at") else 80) for key in FIELDS}
        for key in ("hash", "chain"):
            found = _sha(item.get(key))
            if found:
                row[key] = found
        rows.append(row)
    return rows


def _belongs(row, user, under):
    bot = row.get("bot_id")
    if isinstance(bot, str) and bot == user:
        return True
    name = row.get("harness") if isinstance(row.get("harness"), str) else ""
    return bool(name) and _under(name) == under


def _with_tokens(users, meter_rows):
    try:
        import usage_layer as U
        ledger = U.read_ledger()
    except Exception:
        ledger = []
        U = None
    usage_keys = {(row["user"], row["under"]) for row in meter_rows if row.get("event") == "usage"}
    enriched = []
    for user in users:
        burned = {"tokens": 0, "readings": 0}
        if U is not None and hasattr(U, "known_tokens_burned"):
            try:
                burned = U.known_tokens_burned(
                    ledger,
                    since=user["first"],
                    match=lambda row, who=user: _belongs(row, who["user"], who["under"]),
                )
            except Exception:
                burned = {"tokens": 0, "readings": 0}
        item = dict(user)
        item["tokens"] = burned.get("tokens") or 0
        item["readings"] = burned.get("readings") or 0
        enriched.append(item)
    chosen = None
    for item in enriched:
        if (item["user"], item["under"]) not in usage_keys:
            continue
        if chosen is None or item["last"] > chosen["last"]:
            chosen = item
    kpi = None
    if chosen:
        kpi = {
            "user": chosen["user"],
            "under": chosen["under"],
            "since": chosen["first"],
            "tokens": chosen["tokens"],
        }
    return enriched, kpi


def users_of(rows):
    found = {}
    for row in rows:
        key = (row["user"], row["under"])
        item = found.get(key)
        if item is None:
            found[key] = {"user": row["user"], "under": row["under"], "first": row["at"], "last": row["at"], "count": 1}
            continue
        item["last"] = row["at"]
        item["count"] += 1
    return sorted(found.values(), key=lambda item: item["last"])


def _hash_kpis(users):
    """One stored KPI per hashed user. The total is known tokens since they started."""
    found = []
    for user in users:
        if not _sha(user.get("user")):
            continue
        found.append({
            "user": user["user"],
            "under": user["under"],
            "since": user["first"],
            "last": user["last"],
            "events": user["count"],
            "tokens": user.get("tokens") or 0,
            "readings": user.get("readings") or 0,
        })
    found.sort(key=lambda item: item["last"], reverse=True)
    return found


def view(path=None, limit=80):
    rows = read_records(path)
    users, kpi = _with_tokens(users_of(rows), rows)
    body = {"users": users, "rows": rows[-limit:], "kpis": _hash_kpis(users)}
    if kpi:
        body["kpi"] = kpi
    return body
