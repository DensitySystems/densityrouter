#!/usr/bin/env python3
"""Report one UTC day's ledger against the git copy and Agent Events.

The ws0 side is the hot day file the F1 mirror reads. The git copy is the
directory that mirror writes, <DENSITYROUTER_EVENTS_REPO>/events, which is
workflow-records/events after F3. Set DENSITYROUTER_EVENTS_COPY to point at
another directory. This does not read or write densityrouter records/events.

Report only. It does not edit the ledger, the git copy, or Agent Events.
When the day is off, it writes one Notes for Duet row. A clean day writes
nothing. The Notion key is NOTION_TOKEN from the environment, or the Account
Centre copy intake already loads, read when a query or a note is needed.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault(
    "DENSITYROUTER_CONFIG",
    os.path.join(ROOT, "densityrouter.config.example"),
)
os.environ.setdefault(
    "DENSITYROUTER_DEFAULTS",
    os.path.join(ROOT, "densityrouter.defaults.json"),
)
import dispatcher
import events
import intake
import packet
import project

DEFAULT_LEDGER = "/var/home/densify/agentic/projects/densityrouter-ws0/state/events"
DEFAULT_COPY_REPO = "/var/home/densify/agentic/projects/workflow-records"
ROW_ID = "434764ad-af6c-8139-8340-f55986eb7050"
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEAD = re.compile(r"^[0-9a-f]{40}$")
_SHOW = 20


def day_ok(day):
    if not isinstance(day, str) or _DAY.match(day) is None:
        return False
    try:
        found = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        return False
    return found.isoformat() == day


def yesterday_utc(today=None):
    if today is None:
        today = datetime.now(timezone.utc).date()
    return (today - timedelta(days=1)).isoformat()


def default_ledger():
    source = os.environ.get("DENSITYROUTER_EVENTS_SOURCE")
    if source:
        return source
    state = os.environ.get("DISPATCH_STATE")
    if state:
        return os.path.join(state, "events")
    return DEFAULT_LEDGER


def default_copy():
    explicit = os.environ.get("DENSITYROUTER_EVENTS_COPY")
    if explicit:
        return explicit
    repo = os.environ.get("DENSITYROUTER_EVENTS_REPO", DEFAULT_COPY_REPO)
    return os.path.join(repo, "events")


def copy_label(path):
    parent = os.path.basename(os.path.dirname(path.rstrip(os.sep)))
    name = os.path.basename(path.rstrip(os.sep)) or "events"
    if parent:
        return parent + "/" + name
    return name


def git_head(repo):
    """HEAD of a checkout, or unknown. Stderr is dropped."""
    if not repo or not os.path.isdir(repo):
        return "unknown"
    try:
        proc = subprocess.run(
            ["git", "-C", repo, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
        )
    except OSError:
        return "unknown"
    if proc.returncode != 0:
        return "unknown"
    text = proc.stdout.strip()
    if _HEAD.match(text) is None:
        return "unknown"
    return text


def scrub(text):
    """Strip bearer values and key prefixes. A git commit hash stays.

    dispatcher.redact_text also blanks 20-hex runs. Those runs are the commit
    hashes this report exists to show, so that pass is not used here.
    """
    cleaned = text or ""
    if not isinstance(cleaned, str):
        cleaned = ""
    for pattern in dispatcher.SECRET_RES:
        cleaned = pattern.sub("[redacted]", cleaned)
    return intake._scrub(cleaned)


def _clip(text, limit=1900):
    if len(text) <= limit:
        return text
    return text[:limit]


def _ident(row):
    if not isinstance(row, dict):
        return ""
    ident = row.get("id")
    if isinstance(ident, str):
        return ident
    return ""


def read_day(directory, day):
    """Rows, None when the file is absent, or 'link' / 'unreadable'."""
    path = os.path.join(directory, day + ".jsonl")
    if os.path.islink(path):
        return "link"
    if not os.path.isfile(path):
        return None
    try:
        handle = open(path, encoding="utf-8")
    except OSError:
        return "unreadable"
    rows = []
    with handle:
        for index, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                rows.append({"_bad": index})
                continue
            if not isinstance(item, dict):
                rows.append({"_bad": index})
                continue
            rows.append(item)
    return rows


def _prior_hash(directory, day):
    try:
        found = datetime.strptime(day, "%Y-%m-%d").date() - timedelta(days=1)
    except ValueError:
        return None
    rows = read_day(directory, found.isoformat())
    if not isinstance(rows, list) or not rows:
        return None
    last = rows[-1]
    digest = last.get("hash") if isinstance(last, dict) else None
    if isinstance(digest, str) and len(digest) == 64:
        return digest
    return None


def chain_faults(rows, label, prior):
    faults = []
    previous = prior
    for row in rows:
        if not isinstance(row, dict) or row.get("_bad"):
            number = row.get("_bad") if isinstance(row, dict) else "?"
            faults.append("%s line %s is not an event" % (label, number))
            previous = object()
            continue
        ident = _ident(row) or "line"
        try:
            digest = events.event_hash(row)
        except (KeyError, TypeError, ValueError):
            faults.append("%s %s hash cannot be checked" % (label, ident))
            previous = object()
            continue
        stored = row.get("hash")
        if stored != digest:
            faults.append("%s %s stored hash does not match" % (label, ident))
        if previous is not None and row.get("prev") != previous:
            faults.append("%s %s prev is not the previous hash" % (label, ident))
        previous = stored if isinstance(stored, str) else digest
    return faults


def _ids(rows):
    found = []
    if not isinstance(rows, list):
        return found
    for row in rows:
        ident = _ident(row)
        if ident:
            found.append(ident)
    return found


def missing_ids(left, right):
    """Ids from left that right does not have, in left's order. Counts repeats."""
    pool = {}
    for ident in right:
        pool[ident] = pool.get(ident, 0) + 1
    missing = []
    for ident in left:
        have = pool.get(ident, 0)
        if have:
            pool[ident] = have - 1
            continue
        missing.append(ident)
    return missing


def shared_order_faults(ledger, copy):
    positions = {}
    hashes = {}
    if isinstance(copy, list):
        for index, row in enumerate(copy):
            ident = _ident(row)
            if not ident or ident in positions:
                continue
            positions[ident] = index
            hashes[ident] = row.get("hash")
    faults = []
    last = -1
    if not isinstance(ledger, list):
        return faults
    for row in ledger:
        ident = _ident(row)
        if not ident or ident not in positions:
            continue
        index = positions[ident]
        if hashes[ident] != row.get("hash"):
            faults.append("%s hash differs" % ident)
        if index < last:
            faults.append("%s out of hash order" % ident)
        last = index
    return faults


def milestone_ids(rows):
    found = []
    if not isinstance(rows, list):
        return found
    allowed = set(project.MILESTONE_KINDS)
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in allowed:
            continue
        ident = _ident(row)
        if ident:
            found.append(ident)
    return found


def _event_title(page):
    if not isinstance(page, dict):
        return ""
    props = page.get("properties")
    if not isinstance(props, dict):
        return ""
    return intake._prop_text(props.get("Event"))


def _query(request, source_id, body):
    data = request("POST", "/v1/data_sources/" + source_id + "/query", body)
    if not isinstance(data, dict):
        raise intake.NotionError("Notion query was not an object")
    results = data.get("results")
    if not isinstance(results, list):
        raise intake.NotionError("Notion query was not a list")
    return data, results


def notion_ids_for_day(request, source_id, day):
    found = set()
    cursor = ""
    while True:
        body = {
            "page_size": 100,
            "filter": {"property": "At", "date": {"equals": day}},
        }
        if cursor:
            body["start_cursor"] = cursor
        data, results = _query(request, source_id, body)
        for page in results:
            title = _event_title(page)
            if title:
                found.add(title)
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
        if not isinstance(cursor, str) or not cursor:
            break
    return found


def notion_has_event(request, source_id, event_id):
    _data, results = _query(request, source_id, {
        "page_size": 1,
        "filter": {
            "property": "Event",
            "title": {"equals": event_id},
        },
    })
    for page in results:
        if _event_title(page) == event_id:
            return True
    return False


def stored_source(state_dir):
    if not state_dir:
        return ""
    path = os.path.join(state_dir, "project-state.json")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return ""
    source = data.get("data_source_id") if isinstance(data, dict) else ""
    if isinstance(source, str):
        return source
    return ""


def discover_source(state_dir, request):
    found = stored_source(state_dir)
    if found:
        return found
    if request is None:
        return ""
    try:
        located = project._find_source()
    except intake.NotionError:
        return ""
    if isinstance(located, dict) and isinstance(located.get("id"), str):
        return located["id"]
    return ""


def live_request():
    """Put the Account Centre Notion key into the environment. Do not log it."""
    token = packet._notion_token()
    if not isinstance(token, str):
        token = ""
    token = token.strip().strip('"').strip("'")
    if len(token) < 16:
        raise intake.NotionError("NOTION_TOKEN is not set")
    os.environ["NOTION_TOKEN"] = token
    return intake._request


def _rich(text):
    return {"rich_text": [{"type": "text", "text": {"content": text}}]}


def post_note(request, day, details):
    """One Notes for Duet row. A rejected relation is retried once without it."""
    title = _clip(scrub("Router ledger reconcile " + day), 200)
    body_text = _clip(scrub(details))
    properties = {
        "Note": {"title": [{"type": "text", "text": {"content": title}}]},
        "From": _rich("Grok Build"),
        "Details": _rich(body_text),
        "Status": {"status": {"name": "New"}},
        "Related task": {"relation": [{"id": ROW_ID}]},
    }
    page = {
        "parent": {"type": "data_source_id", "data_source_id": intake._NOTES_ID},
        "properties": properties,
    }
    try:
        data = request("POST", "/v1/pages", page)
    except intake.NotionError as exc:
        if "400" not in str(exc):
            raise
        properties.pop("Related task", None)
        data = request("POST", "/v1/pages", page)
    if not isinstance(data, dict):
        return ""
    url = data.get("url")
    if isinstance(url, str) and url.startswith("https://"):
        return url
    return ""


def _section(title, rows):
    lines = ["%s: %s" % (title, len(rows))]
    for row in rows[:_SHOW]:
        lines.append("- " + row)
    extra = len(rows) - len(rows[:_SHOW])
    if extra:
        lines.append("- and %s more" % extra)
    return lines


def render(report):
    lines = [
        "day %s" % report["day"],
        "ledger %s" % report["ledger_head"],
        "git copy %s %s" % (report["copy_label"], report["copy_head"]),
        "report only",
    ]
    if not report["off"]:
        if report["notion"] == "skipped":
            lines.append("files in sync")
            lines.append("Agent Events not checked")
        else:
            lines.append("in sync")
        return "\n".join(lines)
    lines.append("off")
    lines.extend(_section("missing from git copy", report["missing_git"]))
    lines.extend(_section("missing from Agent Events", report["missing_notion"]))
    lines.extend(_section("in git copy but not the ledger", report["extra_git"]))
    lines.extend(_section("out of hash order", report["order"]))
    if report["notion"] == "unread":
        lines.append("Agent Events could not be read")
    if report["notion"] == "absent":
        lines.append("Agent Events database was not found")
    if report["notion"] == "skipped":
        lines.append("Agent Events not checked")
    return "\n".join(lines)


def _file_fault(rows, label):
    if rows == "link" or rows == "unreadable":
        return ["%s day file could not be read" % label]
    return []


def _notion_gap(ledger_rows, request, source_id, day, state_dir):
    wanted = milestone_ids(ledger_rows if isinstance(ledger_rows, list) else [])
    if not wanted:
        return [], "ok", request
    caller = request
    if caller is None:
        try:
            caller = live_request()
        except intake.NotionError:
            return [], "unread", None
    source = source_id
    if source is None:
        source = discover_source(state_dir, caller)
    if not source:
        return wanted, "absent", caller
    try:
        present = notion_ids_for_day(caller, source, day)
        missing = []
        for ident in wanted:
            if ident in present:
                continue
            if notion_has_event(caller, source, ident):
                continue
            missing.append(ident)
    except intake.NotionError:
        return [], "unread", caller
    return missing, "ok", caller


def reconcile_day(
    day,
    ledger_dir,
    copy_dir,
    request=None,
    source_id=None,
    post=True,
    files_only=False,
    ledger_head="unknown",
    copy_head="unknown",
    state_dir=None,
):
    """Compare one day. The only write is a Notes for Duet row when post and off."""
    ledger_rows = read_day(ledger_dir, day)
    copy_rows = read_day(copy_dir, day)
    order = []
    order.extend(_file_fault(ledger_rows, "ledger"))
    order.extend(_file_fault(copy_rows, "git copy"))
    if isinstance(ledger_rows, list):
        order.extend(chain_faults(ledger_rows, "ledger", _prior_hash(ledger_dir, day)))
    if isinstance(copy_rows, list):
        order.extend(chain_faults(copy_rows, "git copy", _prior_hash(copy_dir, day)))
    ledger_ids = _ids(ledger_rows)
    copy_ids = _ids(copy_rows)
    missing_git = missing_ids(ledger_ids, copy_ids)
    extra_git = missing_ids(copy_ids, ledger_ids)
    order.extend(shared_order_faults(ledger_rows, copy_rows))
    if files_only:
        missing_notion = []
        notion = "skipped"
        caller = request
    else:
        missing_notion, notion, caller = _notion_gap(
            ledger_rows, request, source_id, day, state_dir,
        )
    report = {
        "day": day,
        "off": bool(missing_git or extra_git or missing_notion or order or notion in ("unread", "absent")),
        "missing_git": missing_git,
        "missing_notion": missing_notion,
        "extra_git": extra_git,
        "order": order,
        "notion": notion,
        "ledger_head": ledger_head,
        "copy_head": copy_head,
        "copy_label": copy_label(copy_dir),
        "note": "",
    }
    if report["off"] and post:
        poster = caller
        if poster is None and not files_only:
            try:
                poster = live_request()
            except intake.NotionError:
                poster = None
        if poster is not None and not files_only:
            try:
                report["note"] = post_note(poster, day, render(report))
            except intake.NotionError:
                report["note"] = ""
    return report


def _heads(ledger_dir, copy_dir):
    copy_repo = os.path.dirname(copy_dir) if os.path.basename(copy_dir.rstrip(os.sep)) == "events" else copy_dir
    return git_head(ROOT), git_head(copy_repo)


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Report one ledger day. Changes nothing but a note.")
    parser.add_argument("--day", default="")
    parser.add_argument("--files-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    day = args.day or yesterday_utc()
    if not day_ok(day):
        print("reconcile: bad day", file=sys.stderr)
        return 2
    ledger_dir = default_ledger()
    copy_dir = default_copy()
    ledger_head, copy_head = _heads(ledger_dir, copy_dir)
    state = os.environ.get("DISPATCH_STATE", "")
    try:
        report = reconcile_day(
            day,
            ledger_dir,
            copy_dir,
            source_id=None,
            post=not args.dry_run,
            files_only=args.files_only,
            ledger_head=ledger_head,
            copy_head=copy_head,
            state_dir=state,
        )
    except OSError:
        print("reconcile: failed", file=sys.stderr)
        return 1
    print(scrub(render(report)))
    if not report["off"]:
        return 0
    if args.dry_run or args.files_only:
        return 1
    if report["note"]:
        return 0
    print("reconcile: note failed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
