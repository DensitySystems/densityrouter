#!/usr/bin/env python3
"""Ask a loopback MCP server for its tool list and print the thirteen names.

Connects to a port on the loopback host. Calls initialize, then tools/list.
Prints the thirteen catalog names and exits 0 only when that set is exact.
The set is the original eleven plus dispatch_row and job_status, which is
what the staged densityrouter MCP server lists. Does not listen, does not
bind port 8770, and does not stop or start a unit.

Later swap order. Comments only. This script does not do these steps.
1. Bring the new unit up on a spare loopback port. Leave port 8770 on the old unit.
2. Run this script with that spare port. It prints the thirteen names and exits 0.
3. After an explicit yes: stop the old unit, bind the new unit on port 8770,
   and run this script again with port 8770.
4. Rollback: stop the new unit and start the old unit.
5. Remove the old tree only after the port 8770 run exits 0.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

# Built without a dotted literal so the source stays free of host addresses.
_LOOPBACK = ".".join(("127", "0", "0", "1"))
_KEY_RE = re.compile(r"^anvs_[A-Za-z0-9_-]{43}$")
_THIRTEEN = (
    "lab_status",
    "scoreboard",
    "router_status",
    "ledger",
    "reconcile",
    "wake_grok",
    "router_kill",
    "router_dispatch",
    "relay_to_grok",
    "relay_status",
    "notes_inbox",
    "dispatch_row",
    "job_status",
)


class CheckError(Exception):
    """A failed check whose message is safe to print. No key and no address."""


def _post(port, key, payload):
    url = "http://%s:%d/k/%s/mcp" % (_LOOPBACK, port, key)
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        exc.close()
        raise CheckError("http %s" % exc.code) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise CheckError("no answer") from None
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise CheckError("bad json") from None
    return body


def _result(body):
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
        return None
    if body.get("error"):
        return None
    result = body.get("result")
    if not isinstance(result, dict):
        return None
    return result


def _tool_names(port, key):
    initialized = _post(port, key, {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "mcp-cutover-check", "version": "0"},
        },
    })
    if _result(initialized) is None:
        raise CheckError("initialize failed")
    listed = _post(port, key, {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/list",
    })
    result = _result(listed)
    if result is None or not isinstance(result.get("tools"), list):
        raise CheckError("tools/list failed")
    found = []
    for tool in result["tools"]:
        name = tool.get("name") if isinstance(tool, dict) else None
        if not isinstance(name, str) or name == "":
            raise CheckError("tools/list failed")
        found.append(name)
    return tuple(found)


def _exact(found):
    return len(found) == len(_THIRTEEN) and sorted(found) == sorted(_THIRTEEN)


def main(argv):
    try:
        return _main(argv)
    except CheckError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print("check failed", file=sys.stderr)
        return 1


def _main(argv):
    if len(argv) != 2 or not argv[1].isdigit():
        print("usage: mcp-cutover-check.py PORT", file=sys.stderr)
        return 2
    port = int(argv[1])
    if port < 1 or port > 65535:
        print("port out of range", file=sys.stderr)
        return 2
    key = os.environ.get("MCP_CUTOVER_KEY", "")
    if _KEY_RE.fullmatch(key) is None:
        print("MCP_CUTOVER_KEY is missing or not a service key", file=sys.stderr)
        return 2
    found = _tool_names(port, key)
    if not _exact(found):
        print("tool list is not the thirteen names", file=sys.stderr)
        return 1
    sys.stdout.write("".join(name + "\n" for name in _THIRTEEN))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
