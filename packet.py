#!/usr/bin/env python3
"""Build a dispatch packet from a scoreboard row. Stdlib only.

Writes the markdown and returns it. Does not load the live module, set a live
flag, spawn a process, or create state/LIVE.
"""
import os, re, secrets
from datetime import datetime, timezone

_NTN = re.compile(r"ntn_[A-Za-z0-9_\-]+")
_BEARER = re.compile(r"(?i)bearer\s+\S+")


def _env_file():
    """Sync env file under the operator home. The path is built, not a literal."""
    return os.path.join(
        os.path.expanduser("~"),
        "agentic", "jobs", "recollect-sync", "recollect", ".local", "notion-sync", ".env",
    )


def _read_env_token(path=None):
    """NOTION_TOKEN from the sync env file, or "". Never logged."""
    try:
        with open(path or _env_file(), encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return ""
    for line in lines:
        raw = line.strip()
        if raw.startswith("export "):
            raw = raw[len("export "):].strip()
        if not raw.startswith("NOTION_TOKEN="):
            continue
        value = raw.split("=", 1)[1].strip().strip('"').strip("'")
        return value
    return ""


def _secret_values():
    """Values to strip. Short strings are ignored so a blank env cannot wipe text."""
    found = []
    env = os.environ.get("NOTION_TOKEN")
    if isinstance(env, str) and len(env) >= 16:
        found.append(env)
    file_token = _read_env_token()
    if isinstance(file_token, str) and len(file_token) >= 16 and file_token not in found:
        found.append(file_token)
    return found


def _scrub(text, secrets_list=None):
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    text = _NTN.sub("", text)
    text = _BEARER.sub("", text)
    for secret in secrets_list if secrets_list is not None else _secret_values():
        if secret:
            text = text.replace(secret, "")
    return text


def _one_line(text):
    return " ".join((text or "").split())


def _pick(row, key):
    if not isinstance(row, dict) or key not in row or row[key] is None:
        return ""
    return row[key]


def _new_run():
    now = datetime.now(timezone.utc)
    return now.strftime("%Y%m%dT%H%M%S%fZ") + "-" + secrets.token_hex(4)


def _run_of(row, secrets_list):
    raw = ""
    if isinstance(row, dict):
        if row.get("Run") not in (None, ""):
            raw = row.get("Run")
        elif row.get("Run ID") not in (None, ""):
            raw = row.get("Run ID")
    token = _one_line(_scrub(raw, secrets_list))
    if not token:
        return _new_run()
    return token.split()[0]


def build_packet(row, path):
    """Write the packet at path. Return text, path, command, and run. Do not run it."""
    if not isinstance(row, dict):
        raise TypeError("row must be a dict")
    secrets_list = _secret_values()
    task = _one_line(_scrub(_pick(row, "Task"), secrets_list))
    repo = _one_line(_scrub(_pick(row, "Repo"), secrets_list))
    run = _run_of(row, secrets_list)
    shown = _one_line(_scrub(path, secrets_list))
    command = "python3 live.py %s --run %s" % (shown, run)
    text = "Objective: %s\nRepo: %s\nRun: %s\n%s\n" % (task, repo, run, command)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return {"text": text, "path": path, "command": command, "run": run}
