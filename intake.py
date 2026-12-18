#!/usr/bin/env python3
"""Diff Scoreboard and Notes snapshots onto the event chain.

Folder mode: intake.py FOLDER. Scoreboard rows have ID and page id. Notes have
Note and page id and no ID. Anything else is ignored. State is intake-state.json
under the events state dir, keyed by page id. Events go through events.append_event.
Stdlib only. A second pass of the same folder appends nothing.

Live mode: intake.py --live. One query per source for pages last edited after the
watermark kept in intake state. The first pass has no watermark. Those pages become
the same snapshots folder mode already ingests. Empty Scoreboard Run ID text is
written back. A non-empty Run ID is not overwritten.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

import events

_BOARD_FIELDS = ("ID", "Task", "Status", "Claimed by", "Last update", "Repo", "page id")
_NOTE_FIELDS = ("Note", "From", "Status", "Details", "related row", "page id")
_NOTE_WATCH = ("Note", "Details", "From", "Status", "related row")
_NOTION_VERSION = "2025-09-03"
_SCOREBOARD_ID = "433764ad-af6c-8113-9867-000bee2d0376"
_NOTES_ID = "433764ad-af6c-812e-a3eb-000bf1a476e8"
_WATERMARK = "watermark"
_SECRET_TEXT = re.compile(r"(?i)bearer\s+\S+|authorization:\s*\S+|ntn_\S+|secret_\S+")


class NotionError(Exception):
    """Notion call failed. The message has already been scrubbed."""


def _text(value):
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return str(value)


def _state_path():
    return os.path.join(events.state_dir(), "intake-state.json")


def _load_state():
    path = _state_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def _save_state(state):
    directory = events.state_dir()
    os.makedirs(directory, exist_ok=True)
    path = _state_path()
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
    os.replace(temporary, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _new_run():
    return "run-" + secrets.token_hex(8)


def _fields(snap, keys):
    return {key: _text(snap.get(key)) for key in keys}


def _stored_fields(rec):
    if not isinstance(rec, dict):
        return {}
    found = rec.get("fields")
    if not isinstance(found, dict):
        return {}
    return found


def _same_snapshot(rec, page_id, edit_time):
    if not isinstance(rec, dict):
        return False
    stored_page = rec.get("page_id", page_id)
    return stored_page == page_id and rec.get("edit_time") == edit_time


def _read_folder(folder):
    boards = []
    notes = []
    names = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if name.endswith(".json") and os.path.isfile(path):
            names.append(name)
    names.sort()
    for name in names:
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if "ID" in data and "page id" in data:
            boards.append(data)
        elif "Note" in data and "page id" in data and "ID" not in data:
            notes.append(data)
    return boards, notes


def _scoreboard_run(state, row_id):
    if not row_id:
        return ""
    for rec in state.values():
        if not isinstance(rec, dict) or rec.get("type") != "scoreboard":
            continue
        fields = _stored_fields(rec)
        if _text(fields.get("ID")) == row_id and rec.get("run_id"):
            return rec["run_id"]
    return ""


def _emit(run_id, kind, actor, task, status, repo, summary):
    return events.append_event(
        run_id,
        kind,
        actor=actor,
        task=task,
        status=status,
        repo=repo,
        commit="",
        summary=summary,
    )


def _blank(page_id):
    return {
        "page_id": page_id,
        "run_id": "",
        "edit_time": "",
        "type": "",
        "fields": {},
    }


def _adopt_run(rec, snap):
    """Keep a Run ID already on the page when this state row has none.

    Folder snapshots omit the key, so they still mint run- plus 16 hex.
    """
    if rec.get("run_id"):
        return rec["run_id"]
    kept = ""
    if isinstance(snap, dict) and "Run ID" in snap:
        kept = _text(snap.get("Run ID")).strip()
    rec["run_id"] = kept or _new_run()
    return rec["run_id"]


def _ingest_scoreboard(state, snap):
    page_id = _text(snap.get("page id"))
    edit_time = _text(snap.get("edit time"))
    fields = _fields(snap, _BOARD_FIELDS)
    rec = state.get(page_id)
    if _same_snapshot(rec, page_id, edit_time):
        _adopt_run(rec, snap)
        return []
    if not isinstance(rec, dict):
        rec = _blank(page_id)
    stored = _stored_fields(rec)
    run_id = _adopt_run(rec, snap)
    old_status = _text(stored.get("Status"))
    new_status = fields["Status"]
    old_claim = _text(stored.get("Claimed by"))
    new_claim = fields["Claimed by"]
    task = fields["ID"] + " " + page_id
    repo = fields["Repo"]
    summary = fields["Task"]
    emitted = []
    if new_status != old_status:
        kind = ""
        if new_status == "Ready":
            kind = "handoff"
        elif new_status == "Blocked":
            kind = "block"
        elif new_status == "Done":
            kind = "done"
        elif new_status:
            kind = "status"
        if kind:
            emitted.append(_emit(run_id, kind, new_claim, task, new_status, repo, summary))
    if new_claim and new_claim != old_claim:
        emitted.append(_emit(run_id, "claim", new_claim, task, new_status, repo, summary))
    rec["page_id"] = page_id
    rec["run_id"] = run_id
    rec["edit_time"] = edit_time
    rec["type"] = "scoreboard"
    rec["fields"] = fields
    state[page_id] = rec
    return emitted


def _ingest_note(state, snap):
    page_id = _text(snap.get("page id"))
    edit_time = _text(snap.get("date"))
    fields = _fields(snap, _NOTE_FIELDS)
    rec = state.get(page_id)
    if _same_snapshot(rec, page_id, edit_time):
        if not rec.get("run_id"):
            borrowed = _scoreboard_run(state, fields["related row"])
            rec["run_id"] = borrowed or _new_run()
        return []
    had_record = isinstance(rec, dict)
    stored = _stored_fields(rec)
    if not had_record:
        rec = _blank(page_id)
    borrowed = _scoreboard_run(state, fields["related row"])
    if borrowed:
        run_id = borrowed
    elif rec.get("run_id"):
        run_id = rec["run_id"]
    else:
        run_id = _new_run()
    changed = any(_text(stored.get(key)) != fields[key] for key in _NOTE_WATCH)
    date_changed = (not had_record) or rec.get("edit_time") != edit_time
    emitted = []
    if (not had_record) or (date_changed and changed):
        emitted.append(_emit(
            run_id,
            "note",
            fields["From"],
            fields["related row"] + " " + page_id,
            fields["Status"],
            "",
            fields["Note"],
        ))
    rec["page_id"] = page_id
    rec["run_id"] = run_id
    rec["edit_time"] = edit_time
    rec["type"] = "note"
    rec["fields"] = fields
    state[page_id] = rec
    return emitted


def _ingest_snapshots(boards, notes):
    state = _load_state()
    emitted = []
    for snap in boards:
        emitted.extend(_ingest_scoreboard(state, snap))
    for snap in notes:
        emitted.extend(_ingest_note(state, snap))
    _save_state(state)
    return emitted


def ingest(folder):
    """Append events for new or edited snapshots. Return them in emit order."""
    boards, notes = _read_folder(folder)
    return _ingest_snapshots(boards, notes)


def _scrub(text, token=""):
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    if token:
        text = text.replace(token, "[redacted]")
    return _SECRET_TEXT.sub("[redacted]", text)


def _load_token():
    token = os.environ.get("NOTION_TOKEN", "")
    if not isinstance(token, str):
        token = ""
    token = token.strip().strip('"').strip("'")
    if not token:
        raise NotionError("NOTION_TOKEN is not set")
    return token


def _error_body(exc):
    try:
        return exc.read().decode("utf-8", "replace")
    except Exception:
        return ""


def _request(method, path, body=None):
    token = _load_token()
    url = "https://api.notion.com" + path
    payload = None if body is None else json.dumps(body).encode("utf-8")
    delay = 1
    for attempt in range(4):
        req = urllib.request.Request(url, data=payload, method=method)
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Notion-Version", _NOTION_VERSION)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = _error_body(exc)
            if exc.code == 429 and attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise NotionError(_scrub("Notion HTTP %s %s" % (exc.code, detail), token)) from None
        except urllib.error.URLError:
            raise NotionError(_scrub("Notion request failed", token)) from None
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise NotionError("Notion response was not JSON") from None
        if not isinstance(data, dict):
            raise NotionError("Notion response was not an object")
        return data
    raise NotionError("Notion HTTP 429")


def _usable_page(page):
    if not isinstance(page, dict) or page.get("object") != "page":
        return False
    if page.get("archived") or page.get("in_trash"):
        return False
    return bool(_text(page.get("id")))


def _query_pages(source_id, watermark):
    """One filtered query. next_cursor repeats that same body; it does not drop the filter."""
    pages = []
    cursor = ""
    while True:
        body = {"page_size": 100}
        if watermark:
            body["filter"] = {
                "timestamp": "last_edited_time",
                "last_edited_time": {"after": watermark},
            }
        if cursor:
            body["start_cursor"] = cursor
        data = _request("POST", "/v1/data_sources/" + source_id + "/query", body)
        batch = data.get("results")
        if isinstance(batch, list):
            for page in batch:
                if _usable_page(page):
                    pages.append(page)
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
        if not isinstance(cursor, str) or not cursor:
            break
    return pages


def _ensure_run_id():
    data = _request("GET", "/v1/data_sources/" + _SCOREBOARD_ID, None)
    props = data.get("properties")
    if not isinstance(props, dict):
        props = {}
    current = props.get("Run ID")
    if isinstance(current, dict):
        return
    _request("PATCH", "/v1/data_sources/" + _SCOREBOARD_ID, {
        "properties": {"Run ID": {"rich_text": {}}},
    })


def _plain_list(items):
    if not isinstance(items, list):
        return ""
    parts = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("plain_text"), str):
            parts.append(item["plain_text"])
            continue
        text = item.get("text")
        if isinstance(text, dict) and isinstance(text.get("content"), str):
            parts.append(text["content"])
    return "".join(parts)


def _prop_text(prop):
    if not isinstance(prop, dict):
        return ""
    kind = prop.get("type")
    if kind in ("title", "rich_text"):
        return _plain_list(prop.get(kind))
    if kind == "status":
        status = prop.get("status")
        if isinstance(status, dict):
            return _text(status.get("name"))
        return ""
    if kind == "select":
        selected = prop.get("select")
        if isinstance(selected, dict):
            return _text(selected.get("name"))
        return ""
    if kind == "unique_id":
        uid = prop.get("unique_id")
        if not isinstance(uid, dict) or uid.get("number") is None:
            return ""
        prefix = uid.get("prefix") or ""
        number = uid.get("number")
        if prefix:
            return "%s-%s" % (prefix, number)
        return str(number)
    if kind == "url":
        return _text(prop.get("url"))
    return ""


def _norm_id(value):
    return _text(value).replace("-", "").lower()


def _remember(index, page_id, row_id):
    row_id = _text(row_id).strip()
    key = _norm_id(page_id)
    if key and row_id:
        index[key] = row_id


def _id_index(state, boards):
    index = {}
    for page_id, rec in state.items():
        if not isinstance(rec, dict) or rec.get("type") != "scoreboard":
            continue
        fields = _stored_fields(rec)
        _remember(index, rec.get("page_id", page_id), fields.get("ID"))
    for snap in boards:
        _remember(index, snap.get("page id"), snap.get("ID"))
    return index


def _related_row(prop, index):
    if not isinstance(prop, dict):
        return ""
    items = prop.get("relation")
    if not isinstance(items, list):
        return ""
    for item in items:
        if not isinstance(item, dict):
            continue
        found = index.get(_norm_id(item.get("id")), "")
        if found:
            return found
    return ""


def scoreboard_shape(page):
    """id, title, and status shared with the 2022-06-28 database reader.

    id is the ID property. title is the Task title. status is Status.
    Both Scoreboard clients call this. Neither client is removed.
    """
    props = {}
    if isinstance(page, dict):
        found = page.get("properties")
        if isinstance(found, dict):
            props = found
    return {
        "id": _prop_text(props.get("ID")),
        "title": _prop_text(props.get("Task")),
        "status": _prop_text(props.get("Status")),
    }


def _board_snapshot(page):
    props = page.get("properties") if isinstance(page.get("properties"), dict) else {}
    shape = scoreboard_shape(page)
    snap = {
        "ID": shape["id"],
        "Task": shape["title"],
        "Status": shape["status"],
        "Claimed by": _prop_text(props.get("Claimed by")),
        "Last update": _prop_text(props.get("Last update")),
        "Repo": _prop_text(props.get("Repo")),
        "edit time": _text(page.get("last_edited_time")),
        "page id": _text(page.get("id")),
        "id": shape["id"],
        "title": shape["title"],
        "status": shape["status"],
    }
    if "Run ID" in props:
        snap["Run ID"] = _prop_text(props.get("Run ID"))
    return snap


def _note_snapshot(page, index):
    """date is the page last_edited_time, not the Notes Date property."""
    props = page.get("properties") if isinstance(page.get("properties"), dict) else {}
    return {
        "Note": _prop_text(props.get("Note")),
        "From": _prop_text(props.get("From")),
        "Status": _prop_text(props.get("Status")),
        "Details": _prop_text(props.get("Details")),
        "related row": _related_row(props.get("Related task"), index),
        "page id": _text(page.get("id")),
        "date": _text(page.get("last_edited_time")),
    }


def _run_text(page):
    props = page.get("properties") if isinstance(page, dict) else None
    if not isinstance(props, dict) or "Run ID" not in props:
        return ""
    return _prop_text(props.get("Run ID")).strip()


def _write_run_ids(pages):
    state = _load_state()
    for page in pages:
        if _run_text(page):
            continue
        page_id = _text(page.get("id"))
        rec = state.get(page_id)
        if not isinstance(rec, dict):
            continue
        run_id = _text(rec.get("run_id")).strip()
        if not run_id:
            continue
        _request("PATCH", "/v1/pages/" + page_id, {
            "properties": {
                "Run ID": {
                    "rich_text": [{
                        "type": "text",
                        "text": {"content": run_id},
                    }],
                },
            },
        })


def _max_edited(pages):
    stamp = ""
    for page in pages:
        edited = _text(page.get("last_edited_time"))
        if edited and (not stamp or edited > stamp):
            stamp = edited
    return stamp


def live():
    """Query each source once, ingest, then fill Run ID only where it is empty."""
    _ensure_run_id()
    state = _load_state()
    watermark = state.get(_WATERMARK) if isinstance(state.get(_WATERMARK), str) else ""
    boards_pages = _query_pages(_SCOREBOARD_ID, watermark)
    notes_pages = _query_pages(_NOTES_ID, watermark)
    boards = [_board_snapshot(page) for page in boards_pages]
    index = _id_index(state, boards)
    notes = [_note_snapshot(page, index) for page in notes_pages]
    emitted = _ingest_snapshots(boards, notes)
    _write_run_ids(boards_pages)
    stamp = _max_edited(boards_pages + notes_pages)
    if stamp and (not watermark or stamp > watermark):
        state = _load_state()
        state[_WATERMARK] = stamp
        _save_state(state)
    return emitted


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv == ["--live"]:
        try:
            live()
        except NotionError as exc:
            sys.stderr.write(_scrub(str(exc)) + "\n")
            return 1
        return 0
    if len(argv) != 1:
        sys.stderr.write("usage: intake.py FOLDER\n")
        return 2
    ingest(argv[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
