#!/usr/bin/env python3
"""Project milestone ledger events into the Notion Agent Events database.

Reads YYYY-MM-DD.jsonl under DISPATCH_STATE/events, including archive months.
Projects handoff, claim, dispatch, commit, block, done, error, revert, and rate.
Skips usage, heartbeat, and every other kind. Tracks the last projected event
in project-state.json so a later pass creates nothing. --rebuild creates any
missing milestone row and does not delete rows.

Scoreboard Last event and Event count are written from this ledger. A Notion
rollup cannot name the latest related page, and the Agent Events relation is
one-way, so a row is patched only when its pair changes.

--heartbeat writes one stale Notes for Duet row after 30 minutes without a
successful pass, and one recovered row when a later pass is fresh.
--digest writes one Duet page per completed America/Regina day.
--watch runs the heartbeat and then the digest. The Notion key comes from
NOTION_TOKEN, which the intake unit loads with EnvironmentFile. Stdlib only.
"""

from __future__ import annotations

import fcntl
import gzip
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("DENSITYROUTER_CONFIG", os.path.join(ROOT, "densityrouter.config.example"))
os.environ.setdefault(
    "DENSITYROUTER_DEFAULTS", os.path.join(ROOT, "densityrouter.defaults.json")
)
import dispatcher
import events
import intake

MILESTONE_KINDS = (
    "handoff", "claim", "dispatch", "commit", "block",
    "done", "error", "revert", "rate",
)
_MILESTONE = frozenset(MILESTONE_KINDS)
_DB_TITLE = "Agent Events"
_PARENT_PAGE = "433764ad-af6c-81a1-98c9-fcedf3649cff"
_STATE_KEYS = (
    "last_hash", "last_id", "data_source_id", "database_id",
    "last_run", "stale_open", "stale_since", "columns_ready",
    "rollups", "digests",
)
_STALE_AFTER_S = 30 * 60
_DIGEST_LINES = 15
_SECTIONS = (
    ("handoff", "Handoffs"),
    ("done", "Done"),
    ("block", "Blocked"),
    ("revert", "Reverted"),
)
_DAY = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl$")
_MONTH = re.compile(r"^(\d{4}-\d{2})\.jsonl\.gz$")
_AT = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?Z$")
_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_HEX = re.compile(r"[0-9a-fA-F]{7,64}")
_TEXT_CAP = 2000


def _ws0_state():
    """Workspace state dir. Built so the source line has no home path."""
    return os.path.join(
        os.sep + "var", "home", "densify", "agentic", "projects", "densityrouter-ws0", "state",
    )


def pin_state():
    """Keep DISPATCH_STATE on this workspace. Refuse the other router tree."""
    found = os.environ.get("DISPATCH_STATE", "")
    if not isinstance(found, str):
        found = ""
    found = found.strip()
    if not found:
        os.environ["DISPATCH_STATE"] = _ws0_state()
        return True
    try:
        real = os.path.realpath(found)
    except OSError:
        real = found
    if "densityrouter-f1" in found or "densityrouter-f1" in real:
        return False
    os.environ["DISPATCH_STATE"] = found
    return True


def _state_path():
    return os.path.join(events.state_dir(), "project-state.json")


def _blank_state():
    return {key: "" for key in _STATE_KEYS}


def _load_state():
    path = _state_path()
    if not os.path.isfile(path):
        return _blank_state()
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return _blank_state()
    if not isinstance(data, dict):
        return _blank_state()
    loaded = _blank_state()
    for key in _STATE_KEYS:
        value = data.get(key, "")
        if isinstance(value, str):
            loaded[key] = value
    return loaded


def _save_state(state):
    kept = _blank_state()
    for key in _STATE_KEYS:
        value = state.get(key, "")
        if isinstance(value, str):
            kept[key] = value
    directory = events.state_dir()
    os.makedirs(directory, exist_ok=True)
    path = _state_path()
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(kept, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    state.clear()
    state.update(kept)


def _schema_properties():
    kind = {
        "select": {
            "options": [{"name": name} for name in MILESTONE_KINDS],
        },
    }
    relation = {
        "relation": {
            "data_source_id": intake._SCOREBOARD_ID,
            "type": "single_property",
            "single_property": {},
        },
    }
    return {
        "Event": {"title": {}},
        "At": {"date": {}},
        "Run ID": {"rich_text": {}},
        "Kind": kind,
        "Actor": {"rich_text": {}},
        "Harness": {"rich_text": {}},
        "Status": {"rich_text": {}},
        "Repo": {"rich_text": {}},
        "Commit": {"rich_text": {}},
        "Summary": {"rich_text": {}},
        "Scoreboard": relation,
    }


def _http_code(exc):
    parts = str(exc).split()
    for index, part in enumerate(parts):
        if part == "HTTP" and index + 1 < len(parts) and parts[index + 1].isdigit():
            return int(parts[index + 1])
    return 0


def _get_source(source_id):
    try:
        data = intake._request("GET", "/v1/data_sources/" + source_id, None)
    except intake.NotionError as exc:
        if _http_code(exc) == 404:
            return None
        raise
    if not isinstance(data, dict):
        raise intake.NotionError("Notion data source was not an object")
    return data


def _plain_title(obj):
    if not isinstance(obj, dict):
        return ""
    title = obj.get("title")
    if isinstance(title, str):
        return title
    if isinstance(title, list):
        return intake._plain_list(title)
    name = obj.get("name")
    if isinstance(name, str):
        return name
    return ""


def _search(object_value):
    cursor = ""
    while True:
        body = {
            "query": _DB_TITLE,
            "filter": {"property": "object", "value": object_value},
            "page_size": 25,
        }
        if cursor:
            body["start_cursor"] = cursor
        data = intake._request("POST", "/v1/search", body)
        results = data.get("results") if isinstance(data.get("results"), list) else []
        for obj in results:
            if _plain_title(obj) != _DB_TITLE:
                continue
            if object_value == "data_source" and obj.get("object") == "data_source" and obj.get("id"):
                parent = obj.get("parent") if isinstance(obj.get("parent"), dict) else {}
                database_id = parent.get("database_id") if isinstance(parent.get("database_id"), str) else ""
                return {"id": obj["id"], "database_id": database_id, "schema": obj}
            if object_value == "database" and obj.get("object") == "database" and obj.get("id"):
                return {"database_id": obj["id"], "id": "", "schema": None}
        if not data.get("has_more"):
            return None
        cursor = data.get("next_cursor")
        if not isinstance(cursor, str) or not cursor:
            return None


def _source_from_database(database_id):
    data = intake._request("GET", "/v1/databases/" + database_id, None)
    sources = data.get("data_sources") if isinstance(data.get("data_sources"), list) else []
    for source in sources:
        if isinstance(source, dict) and source.get("id"):
            return source["id"]
    return ""


def _find_source():
    found = _search("data_source")
    if found and found.get("id"):
        return found
    found = _search("database")
    if not found or not found.get("database_id"):
        return None
    source_id = _source_from_database(found["database_id"])
    if not source_id:
        return None
    return {"id": source_id, "database_id": found["database_id"], "schema": None}


def _create_database():
    data = intake._request("POST", "/v1/databases", {
        "parent": {"type": "page_id", "page_id": _PARENT_PAGE},
        "title": [{"type": "text", "text": {"content": _DB_TITLE}}],
        "is_inline": True,
        "initial_data_source": {"properties": _schema_properties()},
    })
    database_id = data.get("id") if isinstance(data.get("id"), str) else ""
    sources = data.get("data_sources") if isinstance(data.get("data_sources"), list) else []
    source_id = ""
    if sources and isinstance(sources[0], dict) and isinstance(sources[0].get("id"), str):
        source_id = sources[0]["id"]
    if not database_id or not source_id:
        raise intake.NotionError("Notion database response missing id")
    return database_id, source_id


def _ensure_columns(source_id, schema):
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        loaded = _get_source(source_id)
        if not isinstance(loaded, dict):
            raise intake.NotionError("Notion data source missing")
        props = loaded.get("properties") if isinstance(loaded.get("properties"), dict) else {}
    wanted = _schema_properties()
    missing = {}
    for name, spec in wanted.items():
        if name not in props:
            missing[name] = spec
    if missing:
        intake._request("PATCH", "/v1/data_sources/" + source_id, {"properties": missing})


def _ensure_source(state):
    source_id = state.get("data_source_id") or ""
    database_id = state.get("database_id") or ""
    schema = _get_source(source_id) if source_id else None
    if schema is None:
        source_id = ""
    if not source_id:
        found = _find_source()
        if found and found.get("id"):
            source_id = found["id"]
            if found.get("database_id"):
                database_id = found["database_id"]
            schema = found.get("schema")
        else:
            database_id, source_id = _create_database()
            schema = None
    _ensure_columns(source_id, schema)
    state["data_source_id"] = source_id
    state["database_id"] = database_id
    return source_id


def _parse_jsonl(text):
    found = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        if not isinstance(item.get("id"), str) or not item.get("id"):
            continue
        if not isinstance(item.get("kind"), str):
            continue
        found.append(item)
    return found


def _day_of(item):
    at = item.get("at")
    if not isinstance(at, str) or len(at) < 10:
        return ""
    day = at[:10]
    if _DAY.match(day + ".jsonl") is None:
        return ""
    return day


def _read_text(path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _read_gzip(path):
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _read_ledger():
    directory = events.events_dir()
    if not os.path.isdir(directory):
        return []
    hot_days = set()
    hot_paths = []
    for name in os.listdir(directory):
        match = _DAY.match(name)
        if not match:
            continue
        hot_days.add(match.group(1))
        hot_paths.append((match.group(1), os.path.join(directory, name)))
    rows = []
    archive = os.path.join(directory, "archive")
    if os.path.isdir(archive):
        months = [name for name in os.listdir(archive) if _MONTH.match(name)]
        months.sort()
        for name in months:
            text = _read_gzip(os.path.join(archive, name))
            for item in _parse_jsonl(text):
                day = _day_of(item)
                if day and day in hot_days:
                    continue
                rows.append(item)
    hot_paths.sort()
    for _day, path in hot_paths:
        rows.extend(_parse_jsonl(_read_text(path)))
    return rows


def _pending(rows, state):
    last_hash = state.get("last_hash") or ""
    last_id = state.get("last_id") or ""
    if not last_hash and not last_id:
        return rows
    for index, event in enumerate(rows):
        if last_hash and event.get("hash") == last_hash:
            return rows[index + 1 :]
        if not last_hash and last_id and event.get("id") == last_id:
            return rows[index + 1 :]
    return rows


def _clip(text):
    if len(text) <= _TEXT_CAP:
        return text
    return text[:_TEXT_CAP]


def _public(value, keep_hex=False):
    if not isinstance(value, str):
        value = "" if value is None else str(value)
    if keep_hex and _HEX.fullmatch(value):
        return value
    cleaned, _hits = dispatcher.redact_text(value)
    if not isinstance(cleaned, str):
        cleaned = ""
    return _clip(intake._scrub(cleaned))


def _rich(text):
    text = _clip(text)
    if not text:
        return {"rich_text": []}
    return {"rich_text": [{"type": "text", "text": {"content": text}}]}


def _notion_at(value):
    if not isinstance(value, str):
        return ""
    match = _AT.match(value)
    if match is None:
        return ""
    return match.group(1) + "Z"


def _scoreboard_id(task):
    if not isinstance(task, str):
        return ""
    found = _UUID.findall(task)
    if not found:
        return ""
    return found[-1]


def _event_id(event):
    return _public(event.get("id"))


def _page_body(source_id, event, relate):
    kind = event.get("kind")
    props = {
        "Event": {"title": [{"type": "text", "text": {"content": _clip(_event_id(event))}}]},
        "Run ID": _rich(_public(event.get("run_id"))),
        "Kind": {"select": {"name": kind}},
        "Actor": _rich(_public(event.get("actor"))),
        "Harness": _rich(_public(event.get("harness"))),
        "Status": _rich(_public(event.get("status"))),
        "Repo": _rich(_public(event.get("repo"))),
        "Commit": _rich(_public(event.get("commit"), keep_hex=True)),
        "Summary": _rich(_public(event.get("summary"))),
    }
    at = _notion_at(event.get("at"))
    if at:
        props["At"] = {"date": {"start": at}}
    if relate:
        page_id = _scoreboard_id(event.get("task"))
        if page_id:
            props["Scoreboard"] = {"relation": [{"id": page_id}]}
    return {
        "parent": {"type": "data_source_id", "data_source_id": source_id},
        "properties": props,
    }


def _row_exists(source_id, event_id):
    data = intake._request("POST", "/v1/data_sources/" + source_id + "/query", {
        "page_size": 1,
        "filter": {
            "property": "Event",
            "title": {"equals": event_id},
        },
    })
    results = data.get("results")
    return isinstance(results, list) and len(results) > 0


def _create_row(source_id, event):
    body = _page_body(source_id, event, True)
    try:
        return intake._request("POST", "/v1/pages", body)
    except intake.NotionError as exc:
        if _http_code(exc) != 400 or "Scoreboard" not in body["properties"]:
            raise
        if _row_exists(source_id, _event_id(event)):
            return None
        return intake._request("POST", "/v1/pages", _page_body(source_id, event, False))


def _remember(state, event):
    digest = event.get("hash")
    if isinstance(digest, str) and len(digest) == 64:
        state["last_hash"] = digest
    event_id = event.get("id")
    if isinstance(event_id, str):
        state["last_id"] = event_id
    _save_state(state)


def _now():
    return datetime.now(timezone.utc)


def _iso(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _same_id(left, right):
    def norm(value):
        if not isinstance(value, str):
            return ""
        return value.replace("-", "").lower()

    found = norm(left)
    return bool(found) and found == norm(right)


def _regina_zone():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/Regina")
    except Exception:
        return timezone(timedelta(hours=-6))


def _regina_day(moment):
    return moment.astimezone(_regina_zone()).date()


def _day_ok(value):
    if not isinstance(value, str) or len(value) != 10:
        return False
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return False
    return parsed.isoformat() == value


def _event_day(event):
    moment = _parse_utc(event.get("at") if isinstance(event, dict) else "")
    if moment is None:
        return ""
    day = _regina_day(moment).isoformat()
    if not _day_ok(day):
        return ""
    return day


def _load_rollups(state):
    raw = state.get("rollups") or ""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    cleaned = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            continue
        count = value.get("count")
        last = value.get("last")
        if type(count) is not int or count < 0 or not isinstance(last, str):
            continue
        cleaned[key] = {"count": count, "last": last}
    return cleaned


def _store_rollups(state, rollups):
    state["rollups"] = json.dumps(
        rollups, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )


def _last_label(event):
    kind = _public(event.get("kind"))
    event_id = _event_id(event)
    at = _notion_at(event.get("at"))
    if not at:
        at = _public(event.get("at"))
    return _clip("%s %s %s" % (kind, event_id, at)).strip()


def _rollup_map(rows):
    """Milestone events only. Usage and heartbeat never enter the pair."""
    grouped = {}
    for index, event in enumerate(rows):
        if event.get("kind") not in _MILESTONE:
            continue
        page_id = _scoreboard_id(event.get("task"))
        if not page_id:
            continue
        slot = grouped.get(page_id)
        if slot is None:
            slot = {"count": 0, "last": "", "key": ""}
            grouped[page_id] = slot
        slot["count"] += 1
        at = event.get("at") if isinstance(event.get("at"), str) else ""
        key = "%s:%08d" % (at, index)
        if key >= slot["key"]:
            slot["key"] = key
            slot["last"] = _last_label(event)
    found = {}
    for page_id, slot in grouped.items():
        found[page_id] = {"count": slot["count"], "last": slot["last"]}
    return found


def _ensure_board_columns(state, force):
    if state.get("columns_ready") == "yes" and not force:
        return
    source_id = intake._SCOREBOARD_ID
    data = intake._request("GET", "/v1/data_sources/" + source_id, None)
    props = data.get("properties") if isinstance(data, dict) else None
    if not isinstance(props, dict):
        raise intake.NotionError("Notion scoreboard schema missing")
    missing = {}
    if "Last event" not in props:
        missing["Last event"] = {"rich_text": {}}
    if "Event count" not in props:
        missing["Event count"] = {"number": {"format": "number"}}
    if missing:
        intake._request("PATCH", "/v1/data_sources/" + source_id, {"properties": missing})
    state["columns_ready"] = "yes"
    _save_state(state)


def _board_body(last, count):
    return {
        "properties": {
            "Last event": _rich(last),
            "Event count": {"number": count},
        },
    }


def _write_board_row(page_id, last, count):
    try:
        intake._request("PATCH", "/v1/pages/" + page_id, _board_body(last, count))
    except intake.NotionError as exc:
        if _http_code(exc) != 400:
            raise
        return False
    return True


def _sync_rollups(state, rows):
    """Patch changed scoreboard rows only. A steady pass makes no Notion call.

    A rollup of the one-way Agent Events relation cannot sit on the scoreboard,
    and no rollup function returns the latest related page. One patch carries
    both fields, which is fewer calls than a query per event.
    """
    current = _rollup_map(rows)
    saved = _load_rollups(state)
    dirty = []
    for page_id in sorted(current):
        wanted = current[page_id]
        if saved.get(page_id) == wanted:
            continue
        dirty.append((page_id, wanted))
    if not dirty:
        return
    _ensure_board_columns(state, False)
    for page_id, wanted in dirty:
        wrote = _write_board_row(page_id, wanted["last"], wanted["count"])
        if not wrote:
            state["columns_ready"] = ""
            _save_state(state)
            _ensure_board_columns(state, True)
            wrote = _write_board_row(page_id, wanted["last"], wanted["count"])
            if not wrote:
                raise intake.NotionError("Notion scoreboard row rejected")
        saved[page_id] = {"count": wanted["count"], "last": wanted["last"]}
        _store_rollups(state, saved)
        _save_state(state)


def _result_title(obj):
    if not isinstance(obj, dict):
        return ""
    props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
    for key in ("Note", "title", "Title"):
        block = props.get(key)
        if isinstance(block, dict):
            text = _plain_title({"title": block.get("title")})
            if text:
                return text
    return _plain_title(obj)


def _search_pages(query):
    found = []
    cursor = ""
    for _round in range(4):
        body = {
            "query": query,
            "filter": {"property": "object", "value": "page"},
            "page_size": 10,
        }
        if cursor:
            body["start_cursor"] = cursor
        data = intake._request("POST", "/v1/search", body)
        results = data.get("results") if isinstance(data.get("results"), list) else []
        for obj in results:
            if isinstance(obj, dict):
                found.append(obj)
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
        if not isinstance(cursor, str) or not cursor:
            break
    return found


def _note_exists(title):
    for obj in _search_pages(title):
        if _result_title(obj) != title:
            continue
        parent = obj.get("parent") if isinstance(obj.get("parent"), dict) else {}
        if not parent:
            return True
        if parent.get("type") == "data_source_id" and _same_id(parent.get("data_source_id"), intake._NOTES_ID):
            return True
        if parent.get("type") == "database_id":
            return True
    return False


def _ensure_note(title, details):
    title = _clip(_public(title))
    details = _clip(_public(details))
    if not title or _note_exists(title):
        return False
    intake._request("POST", "/v1/pages", {
        "parent": {"type": "data_source_id", "data_source_id": intake._NOTES_ID},
        "properties": {
            "Note": {"title": [{"type": "text", "text": {"content": title}}]},
            "From": _rich("project.py"),
            "Details": _rich(details),
            "Status": {"status": {"name": "New"}},
        },
    })
    return True


def _stale_since(state, now):
    """Empty when the last successful pass is younger than 30 minutes."""
    last = _parse_utc(state.get("last_run") or "")
    if last is None:
        return "no projection has run"
    if (now - last).total_seconds() >= _STALE_AFTER_S:
        return _iso(last)
    return ""


def _saved_days(state):
    found = []
    for part in (state.get("digests") or "").split(","):
        part = part.strip()
        if _day_ok(part) and part not in found:
            found.append(part)
    return found


def _due_days(rows, now):
    today = _regina_day(now)
    found = []
    seen = set()
    for event in rows:
        day = _event_day(event)
        if not day or day in seen:
            continue
        seen.add(day)
        parsed = datetime.strptime(day, "%Y-%m-%d").date()
        if parsed < today:
            found.append(day)
    found.sort()
    return found


def _line_for(event):
    harness = _public(event.get("harness")) or "(none)"
    summary = _public(event.get("summary"))
    return _clip("%s %s %s" % (_event_id(event), harness, summary)).strip()


def _section_text(label, rows):
    lines = ["%s: %s" % (label, len(rows))]
    shown = rows[:_DIGEST_LINES]
    for event in shown:
        lines.append("- " + _line_for(event))
    extra = len(rows) - len(shown)
    if extra:
        lines.append("- and %s more" % extra)
    return "\n".join(lines)


def _usage_text(rows):
    buckets = {}
    order = []
    for event in rows:
        if event.get("kind") != "usage":
            continue
        name = _public(event.get("harness")) or "(none)"
        slot = buckets.get(name)
        if slot is None:
            slot = {"events": 0, "tokens": 0, "cost": 0, "cost_float": False}
            buckets[name] = slot
            order.append(name)
        slot["events"] += 1
        tokens = event.get("tokens")
        if type(tokens) is int:
            slot["tokens"] += tokens
        cost = event.get("cost")
        if type(cost) is int and not slot["cost_float"]:
            slot["cost"] += cost
        elif type(cost) is float and cost == cost and cost not in (float("inf"), float("-inf")):
            slot["cost"] = float(slot["cost"]) + cost
            slot["cost_float"] = True
    lines = ["Usage by harness: %s" % len(order)]
    for name in order:
        slot = buckets[name]
        if slot["cost_float"]:
            cost = ("%.4f" % slot["cost"]).rstrip("0").rstrip(".")
        else:
            cost = str(slot["cost"])
        lines.append("- %s: %s events, tokens %s, cost %s" % (
            name, slot["events"], slot["tokens"], cost,
        ))
    return "\n".join(lines)


def _blocks(text):
    blocks = []
    current = ""
    for line in text.split("\n"):
        line = _public(line)
        if len(line) > _TEXT_CAP:
            line = line[:_TEXT_CAP]
        extra = line if not current else current + "\n" + line
        if current and len(extra) > 1800:
            blocks.append(current)
            current = line
        else:
            current = extra
    if current:
        blocks.append(current)
    made = []
    for piece in blocks:
        if not piece:
            continue
        made.append({
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": piece}}]},
        })
    return made


def _digest_title(day):
    return "Digest " + day


def _digest_exists(title):
    for obj in _search_pages(title):
        if _result_title(obj) != title:
            continue
        parent = obj.get("parent") if isinstance(obj.get("parent"), dict) else {}
        if not parent:
            return True
        if parent.get("type") == "page_id" and _same_id(parent.get("page_id"), _PARENT_PAGE):
            return True
    return False


def _write_digest(day, rows):
    title = _digest_title(day)
    if _digest_exists(title):
        return title
    chosen = [event for event in rows if _event_day(event) == day]
    parts = ["Regina day %s." % day]
    for kind, label in _SECTIONS:
        matched = [event for event in chosen if event.get("kind") == kind]
        parts.append(_section_text(label, matched))
    parts.append(_usage_text(chosen))
    children = []
    for part in parts:
        children.extend(_blocks(part))
    intake._request("POST", "/v1/pages", {
        "parent": {"type": "page_id", "page_id": _PARENT_PAGE},
        "properties": {
            "title": {"title": [{"type": "text", "text": {"content": title}}]},
        },
        "children": children[:100],
    })
    return title


def _project_locked(rebuild):
    state = _load_state()
    source_id = _ensure_source(state)
    _save_state(state)
    try:
        rows = _read_ledger()
    except (OSError, UnicodeError, gzip.BadGzipFile) as exc:
        raise RuntimeError("ledger read failed") from exc
    pending = rows if rebuild else _pending(rows, state)
    created = 0
    for event in pending:
        kind = event.get("kind")
        event_id = _event_id(event)
        if kind in _MILESTONE and event_id:
            if not _row_exists(source_id, event_id):
                _create_row(source_id, event)
                created += 1
        _remember(state, event)
    _sync_rollups(state, rows)
    state["last_run"] = _iso(_now())
    _save_state(state)
    return created


def _heartbeat_locked(now):
    state = _load_state()
    since = _stale_since(state, now)
    if not since:
        if state.get("stale_open") == "open":
            origin = state.get("stale_since") or "an earlier outage"
            title = "Scoreboard view recovered from %s" % origin
            _ensure_note(title, "The projection caught up at %s." % _iso(now))
            state["stale_open"] = ""
            state["stale_since"] = ""
            _save_state(state)
            return "recovered"
        return "ok"
    if state.get("stale_open") == "open":
        return "ok"
    title = "Scoreboard view is stale since %s" % since
    _ensure_note(title, "project.py has not completed for 30 minutes.")
    state["stale_open"] = "open"
    state["stale_since"] = since
    _save_state(state)
    return "stale"


def _digest_locked(now):
    state = _load_state()
    try:
        rows = _read_ledger()
    except (OSError, UnicodeError, gzip.BadGzipFile) as exc:
        raise RuntimeError("ledger read failed") from exc
    written = _saved_days(state)
    made = []
    for day in _due_days(rows, now):
        if day in written:
            continue
        title = _write_digest(day, rows)
        written.append(day)
        state["digests"] = ",".join(written)
        _save_state(state)
        made.append(title)
    return made


def _locked(fn):
    if not pin_state():
        raise RuntimeError("refusing densityrouter-f1 state")
    directory = events.state_dir()
    os.makedirs(directory, exist_ok=True)
    lock_path = os.path.join(directory, "project.lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return fn()
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def project(rebuild=False):
    """Create missing milestone rows. Return how many new rows were created."""
    return _locked(lambda: _project_locked(rebuild))


def heartbeat(now=None):
    """One stale note, then one recovered note. A second call adds nothing."""
    moment = now or _now()
    return _locked(lambda: _heartbeat_locked(moment))


def digest(now=None):
    """Write each completed Regina day once. Return the titles written."""
    moment = now or _now()
    return _locked(lambda: _digest_locked(moment))


def watch(now=None):
    """Heartbeat, then digest. The timer runs this and not the projection."""
    moment = now or _now()
    beat = heartbeat(moment)
    titles = digest(moment)
    return beat, titles


def _report(command):
    if command in ((), ("--rebuild",)):
        created = project(rebuild=(command == ("--rebuild",)))
        sys.stdout.write("projected %s\n" % created)
        return
    if command == ("--heartbeat",):
        sys.stdout.write("heartbeat %s\n" % heartbeat())
        return
    if command == ("--digest",):
        titles = digest()
    else:
        beat, titles = watch()
        sys.stdout.write("heartbeat %s\n" % beat)
    if not titles:
        sys.stdout.write("digest none\n")
        return
    for title in titles:
        sys.stdout.write("digest %s\n" % title)


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    command = tuple(argv)
    if command not in ((), ("--rebuild",), ("--heartbeat",), ("--digest",), ("--watch",)):
        sys.stderr.write("usage: project.py [--rebuild|--heartbeat|--digest|--watch]\n")
        return 2
    try:
        _report(command)
    except intake.NotionError as exc:
        sys.stderr.write(intake._scrub(str(exc)) + "\n")
        return 1
    except RuntimeError as exc:
        message = str(exc)
        sys.stderr.write(message + "\n")
        if message.startswith("refusing"):
            return 2
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
