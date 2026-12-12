#!/usr/bin/env python3
"""Append-only event chain.

One JSON object per line in <state_dir>/events/YYYY-MM-DD.jsonl (UTC).
hash is sha256 of the canonical JSON of every field except hash.
prev is the previous line's hash, across day files, or 64 zeros at genesis.
Stdlib only. Summaries go through dispatcher.redact_text.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import sys
from datetime import datetime, timezone

import drconfig as C
import dispatcher

# Fixed order is the canonical order. Do not sort these keys.
KEYS = (
    "v", "id", "at", "run_id", "task", "parent_id", "actor", "kind",
    "status", "harness", "effort", "packet_sha12", "repo", "commit",
    "summary", "tokens", "cost", "prev", "hash",
)
KINDS = frozenset({
    "handoff", "claim", "dispatch", "start", "commit", "block",
    "done", "error", "heartbeat", "rate", "revert", "usage",
    "status", "note",
})
GENESIS = "0" * 64
_DAY = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl$")
_STRINGS = (
    "id", "at", "run_id", "task", "parent_id", "actor", "kind",
    "status", "harness", "effort", "packet_sha12", "repo", "commit", "summary",
)


def state_dir():
    """DISPATCH_STATE wins, otherwise paths.state_dir. Same rule as lease_dir."""
    found = os.environ.get("DISPATCH_STATE")
    if found:
        return found
    return C.path("state_dir")


def events_dir():
    return os.path.join(state_dir(), "events")


def _day_names(directory):
    if not os.path.isdir(directory):
        return []
    names = []
    for entry in os.listdir(directory):
        match = _DAY.match(entry)
        if match:
            names.append(match.group(1))
    names.sort()
    return names


def _hex64(value):
    if not isinstance(value, str) or len(value) != 64:
        return False
    return all(char in "0123456789abcdef" for char in value)


def event_hash(event):
    """Lowercase sha256 of canonical JSON for every field except hash."""
    body = {key: event[key] for key in KEYS if key != "hash"}
    blob = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def clean_summary(text):
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    cleaned, _hits = dispatcher.redact_text(text)
    if not isinstance(cleaned, str):
        cleaned = ""
    return cleaned[:200]


def _as_text(value):
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return str(value)


def _stored_tokens(value):
    if value is None:
        return None
    if type(value) is int:
        return value
    raise ValueError("bad tokens")


def _stored_cost(value):
    if value is None:
        return None
    if type(value) is int:
        return value
    if type(value) is float and value == value and value not in (float("inf"), float("-inf")):
        return value
    raise ValueError("bad cost")


def _optional_int(value):
    """CLI token count. Omitted stays null. A provided value is an int."""
    if value is None or value == "":
        return None
    if type(value) is int:
        return value
    if isinstance(value, str):
        text = value.strip()
        body = text[1:] if text[:1] in "+-" else text
        if body.isdigit():
            return int(text)
    raise ValueError("bad tokens")


def _optional_number(value):
    """CLI cost. Omitted stays null. A provided value is an int or a float."""
    if value is None or value == "":
        return None
    if type(value) is int:
        return value
    if type(value) is float:
        return _stored_cost(value)
    if isinstance(value, str):
        text = value.strip()
        body = text[1:] if text[:1] in "+-" else text
        if body.isdigit():
            return int(text)
        try:
            number = float(text)
        except ValueError:
            raise ValueError("bad cost") from None
        return _stored_cost(number)
    raise ValueError("bad cost")


def _new_id(now):
    return now.strftime("%Y%m%dT%H%M%S%fZ") + "-" + secrets.token_hex(4)


def _last_stored_hash(path):
    """Hash field of the last non-empty line, or None when the file has none."""
    if not os.path.isfile(path):
        return None
    last = None
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last = line
    if last is None:
        return None
    item = json.loads(last)
    if not isinstance(item, dict):
        raise ValueError("bad event")
    digest = item.get("hash")
    if not _hex64(digest):
        raise ValueError("bad hash")
    return digest


def previous_hash(directory, day):
    """Last hash in this day, else the latest earlier day, else genesis."""
    names = [name for name in _day_names(directory) if name <= day]
    for name in reversed(names):
        found = _last_stored_hash(os.path.join(directory, name + ".jsonl"))
        if found:
            return found
    return GENESIS


def _build(now, prev, run_id, kind, actor, task, status, repo, commit, summary,
           harness, effort, packet_sha12, parent_id, tokens, cost):
    event = {
        "v": 1,
        "id": _new_id(now),
        "at": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "run_id": _as_text(run_id),
        "task": _as_text(task),
        "parent_id": _as_text(parent_id),
        "actor": _as_text(actor),
        "kind": kind,
        "status": _as_text(status),
        "harness": _as_text(harness),
        "effort": _as_text(effort),
        "packet_sha12": _as_text(packet_sha12),
        "repo": _as_text(repo),
        "commit": _as_text(commit),
        "summary": summary,
        "tokens": tokens,
        "cost": cost,
        "prev": prev,
    }
    event["hash"] = event_hash(event)
    return event


def append_event(run_id, kind, actor="", task="", status="", repo="", commit="", summary="",
                 harness="", effort="", packet_sha12="", parent_id="", tokens=None, cost=None):
    """Lock, read the previous hash, and append one line. Unknown kinds do not write."""
    if kind not in KINDS:
        raise ValueError("unknown kind")
    tokens = _stored_tokens(tokens)
    cost = _stored_cost(cost)
    summary = clean_summary(summary)
    directory = events_dir()
    os.makedirs(directory, exist_ok=True)
    lock_path = os.path.join(directory, ".lock")
    with open(lock_path, "a+") as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        try:
            now = datetime.now(timezone.utc)
            day = now.strftime("%Y-%m-%d")
            prev = previous_hash(directory, day)
            event = _build(
                now, prev, run_id, kind, actor, task, status, repo, commit, summary,
                harness, effort, packet_sha12, parent_id, tokens, cost,
            )
            line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
            path = os.path.join(directory, day + ".jsonl")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return event
        finally:
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)


def _content_ok(item):
    if not isinstance(item, dict) or list(item) != list(KEYS):
        return False
    if type(item.get("v")) is not int or item["v"] != 1:
        return False
    if item.get("kind") not in KINDS:
        return False
    for key in _STRINGS:
        if not isinstance(item.get(key), str):
            return False
    if not _hex64(item.get("prev")) or not _hex64(item.get("hash")):
        return False
    try:
        digest = event_hash(item)
    except (TypeError, ValueError):
        return False
    return digest == item["hash"]


def _file_ok(path, expected):
    try:
        handle = open(path, encoding="utf-8")
    except OSError:
        return False, expected
    with handle:
        for raw in handle:
            if not raw.strip():
                continue
            try:
                item = json.loads(raw)
            except ValueError:
                return False, expected
            if not _content_ok(item) or item["prev"] != expected:
                return False, expected
            expected = item["hash"]
    return True, expected


def _boundary(directory, day):
    """Recomputed hash of the latest earlier day, genesis when there is none.

    None means that prior line was edited or cannot be read.
    """
    names = [name for name in _day_names(directory) if name < day]
    for name in reversed(names):
        path = os.path.join(directory, name + ".jsonl")
        try:
            last = None
            with open(path, encoding="utf-8") as handle:
                for raw in handle:
                    if raw.strip():
                        last = raw
        except OSError:
            return None
        if last is None:
            continue
        try:
            item = json.loads(last)
        except ValueError:
            return None
        if not _content_ok(item):
            return None
        return item["hash"]
    return GENESIS


def verify_chain(day=None):
    """True when prev links and recomputed hashes hold.

    With day, check that file and its link from the prior day file.
    Without day, check every day file. A missing events directory is an empty chain.
    """
    try:
        directory = events_dir()
    except Exception:
        return False
    if day is not None:
        if _DAY.match(day + ".jsonl") is None:
            return False
        path = os.path.join(directory, day + ".jsonl")
        if not os.path.isfile(path):
            return False
        expected = _boundary(directory, day)
        if expected is None:
            return False
        return _file_ok(path, expected)[0]
    if not os.path.isdir(directory):
        return True
    expected = GENESIS
    for name in _day_names(directory):
        ok, expected = _file_ok(os.path.join(directory, name + ".jsonl"), expected)
        if not ok:
            return False
    return True


def _cmd_emit(args):
    if args.kind not in KINDS:
        print("unknown kind", file=sys.stderr)
        return 1
    try:
        event = append_event(
            args.run,
            args.kind,
            actor=args.actor,
            task=args.task,
            status=args.status,
            repo=args.repo,
            commit=args.commit,
            summary=args.summary,
            harness=args.harness,
            effort=args.effort,
            packet_sha12=args.packet_sha12,
            parent_id=args.parent_id,
            tokens=_optional_int(args.tokens),
            cost=_optional_number(args.cost),
        )
    except Exception:
        print("warning: event write failed", file=sys.stderr)
        return 0
    print(event["id"])
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="events.py")
    subs = parser.add_subparsers(dest="command", required=True)
    emit = subs.add_parser("emit")
    emit.add_argument("--run", required=True)
    emit.add_argument("--kind", required=True)
    emit.add_argument("--actor", default="")
    emit.add_argument("--task", default="")
    emit.add_argument("--status", default="")
    emit.add_argument("--repo", default="")
    emit.add_argument("--commit", default="")
    emit.add_argument("--summary", default="")
    emit.add_argument("--harness", default="")
    emit.add_argument("--effort", default="")
    emit.add_argument("--packet-sha12", default="")
    emit.add_argument("--parent-id", default="")
    emit.add_argument("--tokens", default=None)
    emit.add_argument("--cost", default=None)
    verify = subs.add_parser("verify")
    verify.add_argument("--day", default=None)
    args = parser.parse_args(argv)
    if args.command == "emit":
        return _cmd_emit(args)
    if verify_chain(args.day):
        return 0
    print("verify: chain broken", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
