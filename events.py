#!/usr/bin/env python3
"""Append-only event chain.

One JSON object per line in <state_dir>/events/YYYY-MM-DD.jsonl (UTC).
hash is sha256 of the canonical JSON of every field except hash.
prev is the previous line's hash, across day files, or 64 zeros at genesis.
compact moves aged day files into events/archive/YYYY-MM.jsonl.gz.
The gzip payload is the original day-file bytes in date order, not re-serialized JSON.
Stdlib only. Summaries go through dispatcher.redact_text.
"""

from __future__ import annotations

import argparse
import fcntl
import gzip
import hashlib
import json
import os
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone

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
_MONTH = re.compile(r"^(\d{4}-\d{2})\.jsonl\.gz$")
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


def _parse_day(name):
    try:
        parsed = datetime.strptime(name, "%Y-%m-%d").date()
    except ValueError:
        return None
    if parsed.isoformat() != name:
        return None
    return parsed


def _archive_dir(directory):
    return os.path.join(directory, "archive")


def _archive_path(directory, month):
    return os.path.join(_archive_dir(directory), month + ".jsonl.gz")


def _archive_months(directory):
    folder = _archive_dir(directory)
    if not os.path.isdir(folder):
        return []
    months = []
    for entry in os.listdir(folder):
        match = _MONTH.match(entry)
        if match:
            months.append(match.group(1))
    months.sort()
    return months


def _json_day(raw):
    """at[:10] of a JSON line, None when empty, False when the line has no day."""
    if isinstance(raw, bytes):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            text = stripped.decode("utf-8")
        except UnicodeError:
            return False
    else:
        stripped = raw.strip()
        if not stripped:
            return None
        text = stripped
    try:
        item = json.loads(text)
    except ValueError:
        return False
    if not isinstance(item, dict):
        return False
    at = item.get("at")
    if not isinstance(at, str) or len(at) < 10:
        return False
    day = at[:10]
    if _DAY.match(day + ".jsonl") is None:
        return False
    return day


def _split_payload(payload):
    """Day slices of a concatenated jsonl blob. None when a line has no day.

    Empty lines stay with the current day. The slices join back to payload.
    """
    if payload == b"":
        return []
    groups = []
    for line in payload.splitlines(keepends=True):
        aday = _json_day(line)
        if aday is None:
            if groups:
                groups[-1][1].extend(line)
            else:
                groups.append([None, bytearray(line)])
            continue
        if aday is False:
            return None
        if groups and groups[-1][0] in (None, aday):
            groups[-1][0] = aday
            groups[-1][1].extend(line)
            continue
        groups.append([aday, bytearray(line)])
    if not groups or groups[0][0] is None:
        return None
    out = []
    seen = set()
    for day, buf in groups:
        if day in seen:
            return None
        seen.add(day)
        out.append((day, bytes(buf)))
    if b"".join(blob for _, blob in out) != payload:
        return None
    return out


def _day_blob_ok(day, blob):
    """True when every non-empty line's at date is the file's own day."""
    if blob == b"":
        return True
    groups = _split_payload(blob)
    if not groups or len(groups) != 1:
        return False
    got, raw = groups[0]
    return got == day and raw == blob


def _indexed_archives(directory):
    """Month text plus the first month each archived day was stored in."""
    texts = {}
    day_month = {}
    for month in _archive_months(directory):
        path = _archive_path(directory, month)
        with gzip.open(path, "rb") as handle:
            payload = handle.read()
        text = payload.decode("utf-8")
        texts[month] = text
        for raw in text.splitlines():
            aday = _json_day(raw)
            if not aday:
                continue
            day_month.setdefault(aday, month)
    return texts, day_month


def _archive_day_lines(text, day):
    """Non-empty lines stored for one day, in order. None when the day is absent.

    A corrupt line after the day has started is included so the checker fails.
    """
    lines = []
    armed = False
    for raw in text.splitlines(keepends=True):
        if not raw.strip():
            continue
        aday = _json_day(raw)
        if aday == day:
            armed = True
            lines.append(raw)
        elif armed:
            if aday is False:
                lines.append(raw)
            break
    if not lines:
        return None
    return lines


def _load_month(directory, month):
    """(payload, day slices) or None when the gzip cannot be split safely."""
    path = _archive_path(directory, month)
    try:
        with gzip.open(path, "rb") as handle:
            payload = handle.read()
    except OSError:
        return None
    groups = _split_payload(payload)
    if groups is None:
        return None
    for day, _blob in groups:
        if day[:7] != month:
            return None
    return payload, groups


def _write_gzip(path, payload):
    """Write one gzip member, mtime 0, mode 0600. Replace only after the bytes are flushed."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    data = gzip.compress(payload, mtime=0)
    try:
        with open(tmp, "wb") as raw:
            raw.write(data)
            raw.flush()
            os.fsync(raw.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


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
    """Last hash in this day, else the latest earlier hot or archived day, else genesis.

    A hot file of the same day wins. Archives are consulted when the hot folder
    has no earlier line, so a later append does not restart at genesis.
    """
    hot = [name for name in _day_names(directory) if name <= day]
    texts, day_month = _indexed_archives(directory)
    archived = [name for name in day_month if name <= day]
    for name in sorted(set(hot) | set(archived), reverse=True):
        if name in hot:
            found = _last_stored_hash(os.path.join(directory, name + ".jsonl"))
            if found:
                return found
        month = day_month.get(name)
        if month is None:
            continue
        lines = _archive_day_lines(texts[month], name)
        if not lines:
            continue
        item = json.loads(lines[-1])
        if not isinstance(item, dict):
            raise ValueError("bad event")
        digest = item.get("hash")
        if not _hex64(digest):
            raise ValueError("bad hash")
        return digest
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


def _lines_ok(lines, expected):
    for raw in lines:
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


def _file_ok(path, expected):
    try:
        handle = open(path, encoding="utf-8")
    except OSError:
        return False, expected
    with handle:
        return _lines_ok(handle, expected)


def _tail_item(path):
    """('ok', item), ('empty', None), or ('bad', None) for the last non-empty line."""
    try:
        handle = open(path, encoding="utf-8")
    except OSError:
        return "bad", None
    with handle:
        last = None
        for raw in handle:
            if raw.strip():
                last = raw
    if last is None:
        return "empty", None
    try:
        item = json.loads(last)
    except ValueError:
        return "bad", None
    if not isinstance(item, dict):
        return "bad", None
    return "ok", item


def _boundary(directory, day):
    """Stored hash of the latest earlier day, genesis when there is none.

    Hot files and archived days both count. None means that prior line was
    edited or cannot be read. Archive names are not part of the hash.
    """
    try:
        texts, day_month = _indexed_archives(directory)
    except (OSError, UnicodeError):
        return None
    hot = [name for name in _day_names(directory) if name < day]
    archived = [name for name in day_month if name < day]
    for name in sorted(set(hot) | set(archived), reverse=True):
        if name in hot:
            status, item = _tail_item(os.path.join(directory, name + ".jsonl"))
            if status == "bad":
                return None
            if status == "ok":
                if not _content_ok(item):
                    return None
                return item["hash"]
        month = day_month.get(name)
        if month is None:
            continue
        lines = _archive_day_lines(texts[month], name)
        if not lines:
            continue
        try:
            item = json.loads(lines[-1])
        except ValueError:
            return None
        if not _content_ok(item):
            return None
        return item["hash"]
    return GENESIS


def _verify_day(directory, day):
    path = os.path.join(directory, day + ".jsonl")
    expected = _boundary(directory, day)
    if expected is None:
        return False
    if os.path.isfile(path):
        return _file_ok(path, expected)[0]
    month = day[:7]
    if month not in _archive_months(directory):
        return False
    try:
        texts, _day_month = _indexed_archives(directory)
    except (OSError, UnicodeError):
        return False
    text = texts.get(month)
    if text is None:
        return False
    lines = _archive_day_lines(text, day)
    if not lines:
        return False
    return _lines_ok(lines, expected)[0]


def _verify_all(directory):
    expected = GENESIS
    try:
        texts, _day_month = _indexed_archives(directory)
    except (OSError, UnicodeError):
        return False
    for month in _archive_months(directory):
        text = texts.get(month)
        if text is None:
            return False
        ok, expected = _lines_ok(text.splitlines(keepends=True), expected)
        if not ok:
            return False
    for name in _day_names(directory):
        ok, expected = _file_ok(os.path.join(directory, name + ".jsonl"), expected)
        if not ok:
            return False
    return True


def verify_chain(day=None):
    """True when prev links and recomputed hashes hold.

    With day, check that hot file or the archived day, and its link from the
    prior day. Without day, walk archive months oldest-first (stored line
    order), then hot day files. A missing events directory is an empty chain.
    """
    try:
        directory = events_dir()
    except Exception:
        return False
    if day is not None:
        if _DAY.match(day + ".jsonl") is None:
            return False
        try:
            return _verify_day(directory, day)
        except (OSError, UnicodeError, ValueError):
            return False
    if not os.path.isdir(directory):
        return True
    try:
        return _verify_all(directory)
    except (OSError, UnicodeError, ValueError):
        return False


def _compact_locked(directory, keep_days):
    today = datetime.now(timezone.utc).date()
    try:
        cutoff = today - timedelta(days=keep_days)
    except OverflowError:
        raise ValueError("bad keep-days") from None
    hot_days = _day_names(directory)
    archives = {}
    for month in _archive_months(directory):
        loaded = _load_month(directory, month)
        if loaded is None:
            raise ValueError("compact refused")
        archives[month] = loaded
    archived = {}
    for _month, (_payload, groups) in archives.items():
        for day, blob in groups:
            archived[day] = blob
    planned = []
    fresh = {}
    refused = False
    for day in hot_days:
        day_date = _parse_day(day)
        if day_date is None or day_date >= cutoff:
            if day_date is None:
                refused = True
            break
        path = os.path.join(directory, day + ".jsonl")
        try:
            with open(path, "rb") as handle:
                blob = handle.read()
        except OSError:
            refused = True
            break
        if blob != b"" and not _day_blob_ok(day, blob):
            refused = True
            break
        have = archived.get(day)
        if have is not None and have != blob:
            refused = True
            break
        planned.append(path)
        if blob == b"" or have == blob:
            continue
        fresh.setdefault(day[:7], []).append((day, blob))
        archived[day] = blob
    planned_set = set(planned)
    remaining = []
    for day in hot_days:
        if os.path.join(directory, day + ".jsonl") not in planned_set:
            remaining.append(day)
    # Every archived date stays strictly older than every day left hot.
    if remaining and archived and max(archived) >= min(remaining):
        raise ValueError("compact refused")
    for month, additions in sorted(fresh.items()):
        payload, groups = archives.get(month, (b"", []))
        merged = {day: blob for day, blob in groups}
        for day, blob in additions:
            merged[day] = blob
        new_payload = b"".join(merged[day] for day in sorted(merged))
        path = _archive_path(directory, month)
        if os.path.isfile(path) and payload == new_payload:
            continue
        _write_gzip(path, new_payload)
    for path in planned:
        os.remove(path)
    if refused:
        raise ValueError("compact refused")


def compact_events(keep_days=30):
    """Archive hot day files strictly older than utc today minus keep_days.

    keep_days 0 keeps today only. A missing events directory does nothing.
    Negative keep_days raises ValueError. The events/.lock flock covers the
    whole compaction, same as append.
    """
    if type(keep_days) is not int or keep_days < 0:
        raise ValueError("bad keep-days")
    directory = events_dir()
    if not os.path.isdir(directory):
        return
    lock_path = os.path.join(directory, ".lock")
    with open(lock_path, "a+") as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        try:
            _compact_locked(directory, keep_days)
        finally:
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)


def _cmd_emit(args):
    if args.kind not in KINDS:
        print("unknown kind", file=sys.stderr)
        return 1
    import perms
    principal = dispatcher.resolve_command()
    actor = dispatcher.bound_actor(principal, args.actor)
    if isinstance(principal, perms.Principal):
        decision = perms.check(
            principal, "events.emit", actor=dispatcher.claimed_actor(args.actor),
        )
    else:
        decision = principal
    if dispatcher.denial_applies(principal, decision, "events.emit"):
        status = dispatcher.perm_status(decision)
        summary = dispatcher.format_event_summary(False, status)
        try:
            append_event(
                args.run, "block", actor=actor, status=status, summary=summary,
                harness=args.harness,
            )
        except Exception:
            print("warning: event write failed", file=sys.stderr)
        print(status, file=sys.stderr)
        return 2
    try:
        event = append_event(
            args.run,
            args.kind,
            actor=actor,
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


def _cmd_compact(args):
    try:
        compact_events(args.keep_days)
    except ValueError as exc:
        if str(exc) == "bad keep-days":
            print("compact: bad keep-days", file=sys.stderr)
        else:
            print("compact: refused", file=sys.stderr)
        return 1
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
    compact = subs.add_parser("compact")
    compact.add_argument("--keep-days", type=int, default=30)
    args = parser.parse_args(argv)
    if args.command == "emit":
        return _cmd_emit(args)
    if args.command == "compact":
        return _cmd_compact(args)
    if verify_chain(args.day):
        return 0
    print("verify: chain broken", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
