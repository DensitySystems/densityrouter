#!/usr/bin/env python3
"""Diff Scoreboard and Notes snapshots onto the event chain.

One folder of JSON files. Scoreboard rows have ID and page id. Notes have
Note and page id and no ID. Anything else is ignored. State is intake-state.json
under the events state dir, keyed by page id. Events go through events.append_event.
Stdlib only. A second pass of the same folder appends nothing.
"""

from __future__ import annotations

import json
import os
import secrets
import sys

import events

_BOARD_FIELDS = ("ID", "Task", "Status", "Claimed by", "Last update", "Repo", "page id")
_NOTE_FIELDS = ("Note", "From", "Status", "Details", "related row", "page id")
_NOTE_WATCH = ("Note", "Details", "From", "Status", "related row")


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


def _kind(name, stand_in):
    if name in events.KINDS:
        return name
    return stand_in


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


def _ingest_scoreboard(state, snap):
    page_id = _text(snap.get("page id"))
    edit_time = _text(snap.get("edit time"))
    fields = _fields(snap, _BOARD_FIELDS)
    rec = state.get(page_id)
    if _same_snapshot(rec, page_id, edit_time):
        if not rec.get("run_id"):
            rec["run_id"] = _new_run()
        return []
    if not isinstance(rec, dict):
        rec = _blank(page_id)
    stored = _stored_fields(rec)
    if not rec.get("run_id"):
        rec["run_id"] = _new_run()
    run_id = rec["run_id"]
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
            kind = _kind("status", "heartbeat")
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
            _kind("note", "heartbeat"),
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


def ingest(folder):
    """Append events for new or edited snapshots. Return them in emit order."""
    state = _load_state()
    boards, notes = _read_folder(folder)
    emitted = []
    for snap in boards:
        emitted.extend(_ingest_scoreboard(state, snap))
    for snap in notes:
        emitted.extend(_ingest_note(state, snap))
    _save_state(state)
    return emitted


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if len(argv) != 1:
        sys.stderr.write("usage: intake.py FOLDER\n")
        return 2
    ingest(argv[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
