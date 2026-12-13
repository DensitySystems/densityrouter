#!/usr/bin/env python3
"""Copy closed UTC event days into events/ and publish them on main.

Reads YYYY-MM-DD.jsonl from the ledger directory. The open UTC day and
events/archive gzip files stay put. Verifies the destination copy with
events.py before any commit. Refuses a target that is not a private GitHub
repo. A night with nothing new commits nothing.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault(
    "DENSITYROUTER_CONFIG",
    os.path.join(ROOT, "densityrouter.config.example"),
)
import dispatcher

DEFAULT_SOURCE = "/var/home/densify/agentic/projects/densityrouter-ws0/state/events"
DEFAULT_REPO = "/var/home/densify/agentic/projects/densityrouter-ws0"
_DAY = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl$")
_GITHUB_ORIGIN = re.compile(
    r"^(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)"
    r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)\.git$"
)
# Hash, prev, packet_sha12, and a hex commit are not secrets.
# A password or api-key assignment is, even when redact_text would not hit.
_HASH_FIELDS = {"hash", "prev", "packet_sha12", "commit"}
_ASSIGNMENT = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:password|api[-_ ]?key)[\"']?\s*[:=]"
)


def _day_from_name(name):
    match = _DAY.match(name)
    if match is None:
        return None
    text = match.group(1)
    try:
        found = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None
    if found.isoformat() != text:
        return None
    return found


def _hex_value(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{12,64}", value) is not None


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def line_is_secret(line):
    """True when the line holds a secret. Hash fields and packet sha12 do not."""
    if _ASSIGNMENT.search(line):
        return True
    try:
        item = json.loads(line)
    except ValueError:
        _text, hits = dispatcher.redact_text(line)
        return hits > 0
    if not isinstance(item, dict):
        _text, hits = dispatcher.redact_text(line)
        return hits > 0
    for key, value in item.items():
        if key in _HASH_FIELDS and _hex_value(value):
            continue
        for text in _strings(value):
            if _ASSIGNMENT.search(text):
                return True
            _clean, hits = dispatcher.redact_text(text)
            if hits:
                return True
    return False


def file_is_secret(data):
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        return True
    for line in text.splitlines():
        if line.strip() and line_is_secret(line):
            return True
    return False


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


def _place(path, data):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".publish-tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _verify(repo):
    """events.py reads <DISPATCH_STATE>/events. Point it at the target repo, not the live source."""
    env = os.environ.copy()
    env["DISPATCH_STATE"] = repo
    env.setdefault("DENSITYROUTER_CONFIG", os.path.join(ROOT, "densityrouter.config.example"))
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "events.py"), "verify"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def _git(repo, args):
    return subprocess.run(
        ["git", "-C", repo, *args],
        capture_output=True,
        text=True,
    )


def _message(rels):
    days = []
    for rel in rels:
        name = os.path.basename(rel)
        if name.endswith(".jsonl"):
            days.append(name[: -len(".jsonl")])
        else:
            days.append(name)
    if len(days) == 1:
        return "Publish closed event day %s." % days[0]
    return "Publish closed event days %s." % ", ".join(days)


def _rel_event(repo, dest):
    rel = os.path.relpath(dest, repo)
    prefix = "events" + os.sep
    if rel.startswith("..") or os.path.isabs(rel) or not rel.startswith(prefix):
        return None
    if os.sep in rel[len(prefix):]:
        return None
    return rel.replace(os.sep, "/")


def _github_slug(url):
    match = _GITHUB_ORIGIN.match(url)
    if match is None:
        return None
    return match.group(1) + "/" + match.group(2)


def origin_is_private(repo):
    """True only when origin is a GitHub repo and gh prints the word true.

    Missing gh, a nonzero status, or any other stdout is not private.
    Stdout and stderr are not logged.
    """
    proc = _git(repo, ["remote", "get-url", "origin"])
    if proc.returncode != 0:
        return False
    slug = _github_slug(proc.stdout.strip())
    if slug is None:
        return False
    try:
        api = subprocess.run(
            ["gh", "api", "repos/" + slug, "--jq", ".private"],
            capture_output=True,
            text=True,
        )
    except OSError:
        return False
    if api.returncode != 0:
        return False
    return api.stdout.strip() == "true"


def _accept_private(repo, private_check):
    try:
        return private_check(repo) is True
    except Exception:
        return False


def _restore_written(written):
    for dest, previous in reversed(written):
        try:
            _undo(dest, previous)
        except OSError:
            print("publish: restore failed", file=sys.stderr)
            return 1
    print("publish: target is not private", file=sys.stderr)
    return 1


def _on_main(repo, git):
    proc = git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    return proc.returncode == 0 and proc.stdout.strip() == "main"


def _fetch_rebase(repo, git):
    fetched = git(repo, ["fetch", "origin"])
    if fetched.returncode != 0:
        print("publish: fetch failed", file=sys.stderr)
        return False
    rebased = git(repo, ["rebase", "origin/main"])
    if rebased.returncode != 0:
        git(repo, ["rebase", "--abort"])
        print("publish: rebase failed", file=sys.stderr)
        return False
    return True


def _push_main(repo, git, private_check):
    """Fetch and rebase, push origin main, and retry that sequence once. Never force."""
    if not _fetch_rebase(repo, git):
        return 1
    if not _accept_private(repo, private_check):
        print("publish: target is not private", file=sys.stderr)
        return 1
    pushed = git(repo, ["push", "origin", "main"])
    if pushed.returncode == 0:
        return 0
    if not _fetch_rebase(repo, git):
        return 1
    if not _accept_private(repo, private_check):
        print("publish: target is not private", file=sys.stderr)
        return 1
    pushed = git(repo, ["push", "origin", "main"])
    if pushed.returncode != 0:
        print("publish: push failed", file=sys.stderr)
        return pushed.returncode or 1
    return 0


def _publish_git(repo, rels, git, private_check):
    if not _on_main(repo, git):
        print("publish: not on main", file=sys.stderr)
        return 1
    added = git(repo, ["add", "--", *rels])
    if added.returncode != 0:
        print("publish: add failed", file=sys.stderr)
        return added.returncode or 1
    committed = git(repo, ["commit", "-m", _message(rels), "--", *rels])
    if committed.returncode != 0:
        print("publish: commit failed", file=sys.stderr)
        return committed.returncode or 1
    return _push_main(repo, git, private_check)


def _closed_names(source, today):
    found = []
    for name in os.listdir(source):
        day = _day_from_name(name)
        if day is None or day >= today:
            continue
        path = os.path.join(source, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        found.append((day.isoformat(), name, path))
    found.sort()
    return found


def _undo(dest, previous):
    if previous is None:
        os.remove(dest)
        return
    _place(dest, previous)


def publish_closed(source, repo, today=None, git_run=None, private_check=None):
    """Copy closed days oldest first. Return 0 when there is nothing to push."""
    if today is None:
        today = datetime.now(timezone.utc).date()
    elif isinstance(today, datetime):
        today = today.astimezone(timezone.utc).date()
    source = os.path.abspath(source)
    repo = os.path.abspath(repo)
    events = os.path.join(repo, "events")
    if not os.path.isdir(source):
        return 0
    git = git_run or _git
    check = origin_is_private if private_check is None else private_check
    copied = []
    written = []
    for _day, name, src in _closed_names(source, today):
        try:
            data = _read(src)
        except OSError:
            print("publish: read failed", file=sys.stderr)
            return 1
        dest = os.path.join(events, name)
        previous = None
        if os.path.isfile(dest) and not os.path.islink(dest):
            try:
                previous = _read(dest)
            except OSError:
                print("publish: read failed", file=sys.stderr)
                return 1
            if previous == data:
                continue
        if file_is_secret(data):
            print(name, file=sys.stderr)
            continue
        try:
            _place(dest, data)
        except OSError:
            print("publish: write failed", file=sys.stderr)
            return 1
        if _verify(repo):
            rel = _rel_event(repo, dest)
            if rel is None:
                print("publish: day file is outside events", file=sys.stderr)
                return 1
            copied.append(rel)
            written.append((dest, previous))
            continue
        try:
            _undo(dest, previous)
        except OSError:
            print("publish: restore failed", file=sys.stderr)
            return 1
    if not copied:
        return 0
    if not _accept_private(repo, check):
        return _restore_written(written)
    return _publish_git(repo, copied, git, check)


def main(argv=None):
    source = os.environ.get("DENSITYROUTER_EVENTS_SOURCE", DEFAULT_SOURCE)
    repo = os.environ.get("DENSITYROUTER_EVENTS_REPO", DEFAULT_REPO)
    return publish_closed(source, repo)


if __name__ == "__main__":
    sys.exit(main())
