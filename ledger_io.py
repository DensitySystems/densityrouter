"""File ledger behind one read and one append.

read_events walks the hot day jsonl files. append calls events.append_event.
No database client. Kinds stay the set in events.KINDS. Unknown kinds do not write.
Archives stay on the compact path in events.py and are not a second client.
"""

from __future__ import annotations

import json
import os

import events


def _as_text(value):
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return str(value)


def _day_paths(directory):
    """Hot YYYY-MM-DD.jsonl paths, oldest day first."""
    return [
        os.path.join(directory, name + ".jsonl")
        for name in events._day_names(directory)
    ]


def _rows_in(path):
    """Dicts from one day file. Blank and bad lines are skipped."""
    rows = []
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            text = raw.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def read_events(directory=None, run_id=None, packet_sha12=None):
    """Stored rows from hot day files, oldest first.

    directory defaults to events.events_dir(). run_id and packet_sha12 are
    exact filters. None means that filter is off. A missing directory is empty.
    """
    if directory is None:
        directory = events.events_dir()
    if not os.path.isdir(directory):
        return []
    rows = []
    for path in _day_paths(directory):
        try:
            rows.extend(_rows_in(path))
        except OSError:
            continue
    if run_id is not None:
        rows = [item for item in rows if _as_text(item.get("run_id")) == run_id]
    if packet_sha12 is not None:
        rows = [item for item in rows if item.get("packet_sha12") == packet_sha12]
    return rows


def append(run_id, kind, actor="", task="", status="", repo="", commit="", summary="",
           harness="", effort="", packet_sha12="", parent_id="", tokens=None, cost=None):
    """Append one event through events.append_event. No new kind."""
    return events.append_event(
        run_id,
        kind,
        actor=actor,
        task=task,
        status=status,
        repo=repo,
        commit=commit,
        summary=summary,
        harness=harness,
        effort=effort,
        packet_sha12=packet_sha12,
        parent_id=parent_id,
        tokens=tokens,
        cost=cost,
    )
