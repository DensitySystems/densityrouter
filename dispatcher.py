#!/usr/bin/env python3
"""Harness dispatcher, phase 1 (DRY-RUN ONLY). Clean-room, in-house; no HarnessRouter code.
Packet: PACKET-HARNESS-DISPATCHER-BUILD-20261024.md (4b0e58e34dcc). Design r2 6da41176a7c4.
Never sends, never self-GOs, never writes GO/CLOSE. stdlib only.

PRECEDENCE (CA M3), one order, everywhere:
  1. hard rules: KILL file, laws (LAN -> Grok Build), lease
     (no cap gate: a missing, null, or 0 cap is no ceiling; enabled is not a skip)
  2. score = A^0.6 * U^0.4 * H
     A harness with config score "ability" uses A^0.6 * H and is not multiplied by U.
     On code_edit, grokbot is skipped before scoring: relay seat is not a builder.
     When every scored harness is config-gap, score = A^0.6 * H (basis ability-only).
     Ties then go to the lowest recent usage-counter count, then fallback order.
  3. fallback order (Grok Build > Cursor > AGY/Gemini) ONLY as tie-break
     (|score diff| < 1e-9) or when every score is unknown.
     The density profile skips a pool whose remaining fraction is at or under 0.10.
     0.4 above is the usage exponent. The floor number lives in densityrouter.defaults.json.
"""
import argparse, fcntl, hashlib, json, os, re, secrets, sys, time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import drconfig as C
KILL = os.environ.get("DISPATCH_KILL", os.path.join(HERE, "KILL"))
# Router build 8 / usage layer: only config harnesses with route=true are route candidates
# candidate. It keeps its own usage pool for logging only (usage_layer.POOLS).
FALLBACK = C.routed()  # config: harnesses with route=true, in file order
ROUTE_EXCLUDED = tuple(h for h, v in C.harnesses().items() if not v.get("route"))
U_DEFAULT = 0.3
# Reviewer GATE-LOG l288: 168*((0.9/0.8)**1.5-1)*1.15/168 rounded to 0.2224. S3 stays strict.
K_STEP_REL = 0.2224
PHASE1_NOTE = "PHASE 1: no usage snapshots -> routing by ability alone (U=0.3 neutral default, CA L2)"

# L3: adapter owners. Process off is the KILL file. enabled=false is not a balancer flag.
ADAPTERS = {h: {"owner": v.get("owner", "unset"), "off": v.get("off", "KILL file")} for h, v in C.harnesses().items()}

def check_kill():
    if os.path.exists(KILL):
        print(f"KILLED: {KILL} present; refusing to act.", file=sys.stderr); sys.exit(3)

def load(p):
    with open(p) as f: return json.load(f)

def sha256f(p):
    h = hashlib.sha256()
    with open(p, "rb") as f: h.update(f.read())
    return h.hexdigest()

# ---------- M2 redaction ----------
SHA_FIELDS = {"sha", "sha256", "packet_sha", "receipt_sha", "commit"}
SHA_RE = re.compile(r"^(?:[0-9a-f]{12}|[0-9a-f]{64})$")
LONGHEX = re.compile(r"\b[0-9a-fA-F]{20,}\b")
SECRET_RES = [re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+"),
              re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"),
              re.compile(r"\b(?:sk|pk|ghp|gho|xox[abp]|AKIA|AIza)[-_A-Za-z0-9]{10,}")]

def redact_text(s):
    hits = 0
    for r in SECRET_RES + [LONGHEX]:
        s, n = r.subn("[REDACTED]", s); hits += n
    return s, hits

def redact(obj, key=None):
    """returns (clean, hits). sha-shaped values pass only in SHA_FIELDS."""
    if isinstance(obj, dict):
        out, h = {}, 0
        for k, v in obj.items():
            c, n = redact(v, k); out[k] = c; h += n
        return out, h
    if isinstance(obj, list):
        out, h = [], 0
        for v in obj:
            c, n = redact(v); out.append(c); h += n
        return out, h
    if isinstance(obj, str):
        if key in SHA_FIELDS and SHA_RE.match(obj): return obj, 0
        return redact_text(obj)
    return obj, 0

# ---------- M1 lease ----------
def lease_dir(): return (os.environ.get("DISPATCH_STATE") or C.path("state_dir")) + "/leases"

def lease_acquire(job, owner, ttl=600, now=None):
    check_kill()
    now = now or time.time(); d = lease_dir(); os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{job}.json")
    if os.path.exists(p):
        L = load(p)
        live = L["expiry"] > now and not L.get("kill_confirmed")
        receipt = L.get("receipt")
        # Same rule as lease_held: a receipt frees only when _receipt_frees says so.
        if live and receipt and _receipt_frees(receipt, _acquire_time(L)):
            live = False
        if live and L["owner"] != owner:
            return False, f"REFUSED: job {job} leased by {L['owner']} until {int(L['expiry'])}; reroute waits for release, expiry, or confirmed kill"
        os.remove(p)
    try:
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)  # atomic: two racers, one wins
    except FileExistsError:
        return False, f"REFUSED: job {job} lease race lost"
    with os.fdopen(fd, "w") as f:
        json.dump({"job": job, "owner": owner, "start": now, "heartbeat": now, "expiry": now + ttl, "acquired": now}, f)
    return True, f"LEASED {job} -> {owner}"

def lease_release(job, owner, kill_confirmed=False):
    p = os.path.join(lease_dir(), f"{job}.json")
    if not os.path.exists(p): return True, "no lease"
    L = load(p)
    if kill_confirmed:
        L["kill_confirmed"] = True
        with open(p, "w") as f: json.dump(L, f)
        return True, f"KILL CONFIRMED {job}"
    if L["owner"] != owner: return False, "REFUSED: not owner"
    os.remove(p); return True, f"RELEASED {job}"

def lease_extend(job, owner, expiry, receipt=None):
    """Rewrite expiry on the job lease. A real PENDING waits until that deadline or its receipt."""
    p = os.path.join(lease_dir(), f"{job}.json")
    if not os.path.exists(p): return False, "no lease"
    L = load(p)
    if L.get("owner") != owner: return False, "REFUSED: not owner"
    L["expiry"] = expiry
    if receipt: L["receipt"] = receipt
    with open(p, "w") as f: json.dump(L, f)
    return True, f"EXTENDED {job} -> {owner} until {expiry}"

def _acquire_time(L):
    """Acquire time lease_acquire stored. `acquired` is that field; older files used `start`."""
    if isinstance(L, dict) and L.get("acquired") is not None:
        return L.get("acquired")
    if isinstance(L, dict):
        return L.get("start")
    return None

def _receipt_frees(path, acquired):
    """True only for a complete receipt of this run.

    Regular file, non-empty, mtime >= the acquire time, and a line starting with
    "Result:". OSError, TypeError, or ValueError means the receipt does not free.
    """
    try:
        if not os.path.exists(path):
            return False
        if not os.path.isfile(path):
            return False
        if os.path.getsize(path) <= 0:
            return False
        if os.path.getmtime(path) < float(acquired):
            return False
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Result:"):
                    return True
        return False
    except (OSError, TypeError, ValueError):
        return False

def lease_held(job, now=None):
    p = os.path.join(lease_dir(), f"{job}.json")
    if not os.path.exists(p): return None
    L = load(p); now = now or time.time()
    receipt = L.get("receipt")
    # A partial, prior-run, or unreadable receipt does not free; expiry still can.
    if receipt and _receipt_frees(receipt, _acquire_time(L)):
        return None
    return L if (L["expiry"] > now and not L.get("kill_confirmed")) else None

def pending_held(job, now=None):
    """Unexpired async wait at state/pending/<job>.json, or None. Read-only: never writes or deletes.

    A receipt frees only when _receipt_frees is true for the `submitted` time
    submit_async stored. No submit time, or a partial, prior-run, or unreadable
    receipt, does not free. Held while now < deadline.
    """
    now = time.time() if now is None else now
    path = os.path.join((os.environ.get("DISPATCH_STATE") or C.path("state_dir")), "pending", f"{job}.json")
    try:
        with open(path) as f: rec = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(rec, dict) or rec.get("status") == "done":
        return None
    receipt = rec.get("receipt")
    if receipt:
        submitted = rec.get("submitted")
        if submitted is not None and _receipt_frees(receipt, submitted):
            return None
    try:
        if not now < rec["deadline"]: return None
    except (TypeError, KeyError):
        return None
    return rec

def _log_iso(t):
    """ISO-8601 with a numeric offset, seconds resolution."""
    if isinstance(t, datetime):
        dt = t
    elif isinstance(t, str):
        dt = datetime.fromisoformat(t)
    elif isinstance(t, (int, float)) and not isinstance(t, bool):
        dt = datetime.fromtimestamp(t)
    else:
        dt = datetime.now()
    if dt.tzinfo is None:
        dt = dt.astimezone()
    else:
        dt = dt.astimezone()
    return dt.replace(microsecond=0).isoformat(timespec="seconds")

def _usage_slot(rec):
    """dispatch.log token: a remaining percent, or config-gap, or missing."""
    if isinstance(rec, dict):
        state = rec.get("state")
        if state in ("config-gap", "missing"):
            return state
        pct = rec.get("remaining_pct")
        if not isinstance(pct, bool) and isinstance(pct, (int, float)):
            if isinstance(pct, float) and pct.is_integer():
                return str(int(pct))
            return str(pct)
    return "missing"

def dispatch_log_line(job, h, t_start, t_end, before, after, state_dir=None):
    """Append one live-call line to <DISPATCH_STATE>/dispatch.log and return it."""
    if state_dir is None:
        state_dir = (os.environ.get("DISPATCH_STATE") or C.path("state_dir"))
    line = "job=%s harness=%s start=%s end=%s before=%s after=%s" % (
        job, h, _log_iso(t_start), _log_iso(t_end), _usage_slot(before), _usage_slot(after))
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "dispatch.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return line

# ---------- usage ----------
def _usage_writer():
    """Lazy import so dispatcher load does not flip usage_writer's bytecode flag."""
    import usage_writer as UW
    return UW

def _writer_config_gap(h):
    """True when usage_writer would report config-gap for h (declarations unset).

    File absence is not the signal. Unknown harness names are not the writer's gap.
    """
    UW = _usage_writer()
    if h not in UW.HARNESSES:
        return False
    return bool(UW.missing(UW.fields_for(h, None)))

def _observed_burn_pct_per_h(h, udir, now, snap):
    """Observed burn in percent per hour from <udir>/<h>.counter.json, or None.

    Same formula as usage_writer.write_snapshot: used_pct / elapsed_h, elapsed
    floored at MIN_ELAPSED_H. Allowance comes from the writer declaration when
    it is set (used_pct = count / allowance * 100). A missing counter is not a
    rate. A positive count with no allowance uses the snapshot remaining only
    when that remaining is a consistent used-fraction; otherwise None. Never
    substitutes 0 for a missing rate. count == 0 is a real observed 0 (0% of
    any positive allowance).
    """
    UW = _usage_writer()
    if not udir or not os.path.isdir(udir):
        return None
    counter = UW.read_json(UW.counter_path(udir, h))
    if not isinstance(counter, dict):
        return None
    if "count" not in counter or "window_start" not in counter:
        return None
    try:
        count = int(counter["count"])
    except (TypeError, ValueError):
        return None
    if isinstance(counter["count"], bool) or count < 0:
        return None
    try:
        start = UW.coerce_dt(counter["window_start"])
        now_dt = UW.coerce_dt(now)
    except (TypeError, ValueError):
        return None
    elapsed_h = (now_dt - start).total_seconds() / 3600.0
    if elapsed_h < UW.MIN_ELAPSED_H:
        elapsed_h = UW.MIN_ELAPSED_H
    fields = UW.fields_for(h, None)
    allowance = fields.get("allowance")
    if not UW.is_unset(allowance) and not isinstance(allowance, bool):
        try:
            allowance_f = float(allowance)
        except (TypeError, ValueError):
            allowance_f = 0.0
        if allowance_f > 0:
            return (count / allowance_f * 100.0) / elapsed_h
    if count == 0:
        return 0.0
    if not isinstance(snap, dict) or "remaining_pct" not in snap:
        return None
    try:
        rem_pct = float(snap["remaining_pct"])
    except (TypeError, ValueError):
        return None
    used_pct = 100.0 - rem_pct
    if used_pct <= 0:
        return None
    return used_pct / elapsed_h

def _cli_reset(h):
    try:
        import usage_layer as UL
        return UL.latest_reset(h)
    except Exception:
        return False, None

def usage_for(h, udir, now=None):
    """Waste score over the whole window. Returns (U, state).

    expected_unused = remaining - burn * hours_to_reset, all fractions.
    A burn key in the snapshot is used as given. A missing burn is never
    replaced with 0: the Phase 2 counter supplies an observed pct/h, and if
    that rate does not exist the waste term is omitted (neutral, U = rem).

    rem is the remaining fraction. eu is expected_unused. tl is hours_to_reset
    floored at 0. w is window_len_h. When the burn is known and eu > 0 and w > 0:
        prox = min(1, max(0, 1 - tl/w))
        U = rem * (1 + K_STEP_REL + eu * prox)
    Otherwise U = rem (neutral). No min(1, ...) clamp. Distinct positive
    remainders stay distinct. Age > 6h and <= 24h multiplies that U by 0.5.
    Age > 24h is unknown U 0.3, as before.

    K_STEP_REL = 0.2224. reviewer l288 rounds
    168 * ((0.9/0.8)**1.5 - 1) * 1.15 / 168 to that value. Score is
    A^0.6 * U^0.4, so U_A/U_B must exceed (0.9/0.8)**1.5 ≈ 1.1932 for an
    ability-0.8 wasting harness to beat an ability-0.9 harness that is not
    wasting (S3). A term that only multiplies by expected_unused vanishes as
    expected_unused → 0+, so it cannot clear a fixed ratio for every positive
    waste. The step does: at any eu > 0 the multiplier is already
    1 + 0.2224 before the prox term, which is above that bar. The 1.15 factor
    inside the rounding keeps S3 strict. prox is how close reset is inside
    the window (1 at reset, 0 when a full window remains), so the same waste
    scores higher nearer the reset and window length changes U.

    Writer config-gap (declared allowance / window_len_h / reset_at unset)
    writes no snapshot. When the usage directory exists and the writer is in
    that gap, state is "config-gap" and U is 0, which is <= 0.3 and strictly
    below every fresh positive remainder (those have U >= rem > 0). A missing
    directory stays "unknown" / 0.3 so callers that never created a usage dir
    keep the pre-phase result. A snapshot the writer actually wrote (state
    "counter") is scored from its fields and is not config-gap.
    """
    return _usage_math(h, udir, now)[:2]

def _usage_math(h, udir, now=None):
    """Same numbers as usage_for, plus eu and prox when the waste term is computed."""
    if not udir or not os.path.isdir(udir):
        p = os.path.join(udir, "%s.json" % h) if udir else None
        if not p or not os.path.exists(p):
            return U_DEFAULT, "unknown", None, None
    else:
        p = os.path.join(udir, "%s.json" % h)
        if not os.path.exists(p):
            if _writer_config_gap(h):
                return 0.0, "config-gap", None, None
            return U_DEFAULT, "unknown", None, None
    s = load(p); now = now or time.time()
    age_h = (now - datetime.fromisoformat(s["read_at"]).timestamp()) / 3600.0
    if age_h > 24:
        return U_DEFAULT, "unknown(>24h)", None, None
    rem = float(s["remaining_pct"]) / 100.0
    eu = prox = None
    # K_STEP_REL keeps S3 strict: 1 + 0.2224 > (0.9/0.8)**1.5. See the docstring.
    if "burn_pct_per_h" in s and s["burn_pct_per_h"] is not None and not isinstance(s["burn_pct_per_h"], bool):
        burn_pct = float(s["burn_pct_per_h"])
    else:
        burn_pct = _observed_burn_pct_per_h(h, udir, now, s)
    # l296 / t1055u: the reset is the one parsed from the CLI's own /usage (newest parsed ledger row).
    # r3 (GATE-LOG line 298): cursor's date-only reset is stored as 00:00 UTC (flagged date-only) and scored; a legacy bare date or unknown scores waste 0 (U = rem). Without any CLI read the snapshot's reset stands
    # (production declarations are unset, so that path is config-gap; only test fixtures declare one).
    cli_found, cli_reset = _cli_reset(h)
    if cli_found and (not cli_reset or cli_reset == "unknown" or len(cli_reset) == 10):  # date-only: no time printed
        burn_pct = None
    reset_iso = cli_reset if cli_found and burn_pct is not None else s["reset_at"]
    if burn_pct is None:
        u = rem  # neutral: no waste term, and not a fake burn of 0
    else:
        tl = (datetime.fromisoformat(reset_iso).timestamp() - now) / 3600.0
        if tl < 0:
            tl = 0.0
        eu = rem - (burn_pct / 100.0) * tl
        if eu > 0:
            w = float(s["window_len_h"])
            if w > 0:
                # reviewer l288: prox is nearness to reset inside the window.
                prox = min(1.0, max(0.0, 1.0 - tl / w))
                u = rem * (1.0 + K_STEP_REL + eu * prox)
            else:
                u = rem
        else:
            u = rem
    if age_h > 6:
        return u * 0.5, "stale", eu, prox
    return u, "fresh", eu, prox

def waste_active(h, udir, now=None):
    """True only when expected unused and nearness to reset are both positive."""
    _u, _state, eu, prox = _usage_math(h, udir, now)
    if eu is None or prox is None:
        return False
    return eu > 0 and prox > 0

# ---------- route ----------
# LAN (phase 1B r2): declared Placement / Network placement / Hosts / Host lines and the
# Objective line only. No body scan. Role names come from the IP schema at runtime.
PLACEMENT_RE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?\**(?P<key>Hosts?|Network placement|Placement)\**\s*:\s*(?P<val>.+)$")
NEG_RE = re.compile(r"(?i)\b(no|not|never|nor|without|don't|do not|barred|forbid\w*|untouched|stays? (?:off|flagged))\b")
NEXT_SEC = re.compile(r"^\s*(?:#+\s|\d+\.\s|[A-Z][A-Za-z /+-]{2,40}:)")
OBJ_RE = re.compile(r"(?im)^\s*(?:\d+\.\s*)?\**Objective\**\s*:\s*(.+)$")
# Word-bounded explicit token: "LAN", which also covers "on the LAN" and "LAN host(s)".
_LAN_TOKEN_RE = re.compile(r"(?i)\bLAN\b")
_FIELD_OFF_RE = re.compile(r"(?i)^\s*(?:none|n/a|box)\b")
_HOSTS_CLAUSE_RE = re.compile(r"(?i)\bHosts?\s*:\s*(.+)$")
_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
# Address-shaped spans are ignored. They are not a LAN signal and are never returned.
_ADDR_RE = re.compile(r"(?i)\b(?:[0-9a-f]{1,4}:){2,}[0-9a-f:]*\b|\b(?:\d{1,3}\.){3}\d{1,3}\b")
# Not roles. Never match, even when a schema label normalises to one of these.
_BARE = frozenset({"router", "switch", "firewall", "homelab"})
_SKIP_CELL = frozenset({"\u2014", "-", "\u2013"})
_SECTION_RE = re.compile(r"(?i)^(?:#{1,6}\s+)?(?:\*\*)?Static assignments\b")
_NEXT_HEAD_RE = re.compile(r"^#{1,6}\s+\S")
_SCHEMA_DEFAULT = C.path("ip_schema")
LAN_HARNESS = C.setting("lan", "harness")  # config lan.harness: the only harness allowed for LAN work (None = LAN work routes nowhere)
_LAN_ROLE_CACHE = {"key": None, "names": frozenset()}

def _norm_name(s):
    """Lowercase, drop non-alphanumerics, strip leading zeros from each digit run."""
    s = re.sub(r"[^a-z0-9]", "", (s or "").lower())
    return re.sub(r"\d+", lambda m: str(int(m.group())), s)

def _split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]

def _is_sep_row(line):
    cells = [c for c in _split_row(line) if c != ""]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c) for c in cells)

def _fqdn_label(cell):
    cell = re.sub(r"[*_`]", "", cell or "").strip()
    if not cell or cell in _SKIP_CELL or cell.lower() == "tbd" or _ADDR_RE.search(cell):
        return None
    label = cell.split(".", 1)[0].strip()
    if not label or label.lower() == "tbd" or label in _SKIP_CELL:
        return None
    name = _norm_name(label)
    if not name or name in _BARE:
        return None
    return name

def _roles_from_schema(text):
    """First dot-label of each FQDN cell in the Static assignments table. No addresses."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if _SECTION_RE.match(line.strip()):
            start = i + 1
            break
    if start is None:
        return set()
    body = []
    for line in lines[start:]:
        if _NEXT_HEAD_RE.match(line.strip()):
            break
        body.append(line)
    i = 0
    while i < len(body):
        line = body[i].strip()
        if line.startswith("|"):
            headers = [re.sub(r"[*_`]", "", c).strip().lower() for c in _split_row(line)]
            if "fqdn" in headers:
                idx = headers.index("fqdn")
                i += 1
                if i < len(body) and _is_sep_row(body[i]):
                    i += 1
                roles = set()
                while i < len(body) and body[i].strip().startswith("|"):
                    row = _split_row(body[i])
                    if idx < len(row):
                        name = _fqdn_label(row[idx])
                        if name:
                            roles.add(name)
                    i += 1
                return roles
        i += 1
    return set()

def lan_roles(path=None):
    """Normalised lab-host role names from the IP schema. Empty if it is missing or yields none.
    Cached per (path, mtime). Never prints or returns addresses."""
    path = path or os.environ.get("DISPATCH_IP_SCHEMA", _SCHEMA_DEFAULT)
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
    except OSError:
        key = (path, None, None)
    if _LAN_ROLE_CACHE["key"] != key:
        names = frozenset()
        if key[1] is not None:
            try:
                with open(path, encoding="utf-8") as f:
                    names = frozenset(_roles_from_schema(f.read()))
            except (OSError, UnicodeError):
                names = frozenset()
        _LAN_ROLE_CACHE["key"] = key
        _LAN_ROLE_CACHE["names"] = names
    return set(_LAN_ROLE_CACHE["names"])

def _hosts_tokens(val):
    cleaned = _ADDR_RE.sub(" ", val or "")
    out = []
    for tok in _WORD_RE.findall(cleaned):
        name = _norm_name(tok)
        if name:
            out.append(name)
    return out

def _field_is_lan(key, val, roles):
    val = (val or "").strip()
    if _FIELD_OFF_RE.match(val):
        return False
    if _LAN_TOKEN_RE.search(val):
        return True
    if not re.fullmatch(r"(?i)hosts?", key or ""):
        return False
    toks = _hosts_tokens(val)
    if roles:
        return any(t in roles for t in toks)
    return any(t not in _BARE for t in toks)  # schema missing or empty: fail closed

def is_lan(text):
    """LAN only from a declared Placement / Network placement / Hosts / Host line, or the Objective line.
    Explicit LAN token, or a Hosts/Host value that names a lan_roles() name. No body scan.
    A value starting none / n/a / box is not LAN. A missing or empty schema fails closed on Hosts."""
    roles = lan_roles()
    for m in PLACEMENT_RE.finditer(text or ""):
        if _field_is_lan(m.group("key"), m.group("val"), roles):
            return True
    for obj in OBJ_RE.findall(text or ""):
        if _LAN_TOKEN_RE.search(obj):
            return True
        for hm in _HOSTS_CLAUSE_RE.finditer(obj):
            if _field_is_lan("Hosts", hm.group(1), roles):
                return True
    return False

TYPES = {"browser": r"(?i)\bbrowser\b|\bweb ?pages?\b|\bwebsite\b|\bsite playbook\b", "research": r"(?i)research|eval|read-only|summar(?:y|ies|ize|ise)",
         "refactor": r"(?i)refactor|repo-wide", "code_edit": r"(?i)code|build|script|fix"}

CLS_SKIP = re.compile(r"(?i)^\s*(?:#+\s*|\d+\.\s*|[-*]\s*)?\**(Basis|Input|Inputs|Boundaries|Gates|NEVER|NOT covered|Out of scope|Anti-jobs|Scars|Reviewer notes|Sources?)\b")

# Negated clause: from the negation word up to the end of the clause (. ; ! ? or end of line).
# Only the clause is dropped, so "Read-only: do not edit any file." keeps its "Read-only" signal.
NEG_CLAUSE_RE = re.compile(r"(?i)\b(?:no|not|never|nor|without|don't|do not|does not|must not|cannot|can't)\b[^.;!?\n]*")
# Whole-line markers: a line that says a thing is barred/untouched carries no positive work signal.
NEG_LINE_RE = re.compile(r"(?i)\b(barred|forbid\w*|untouched|stays? (?:off|flagged))\b")

def strip_negated(line):
    """Drop negated clauses ("do not fix the build script") but keep the rest of the line."""
    if NEG_LINE_RE.search(line): return ""
    return NEG_CLAUSE_RE.sub(" ", line)

def classify_text(text):
    """CA 2: classify on the declared Objective only (first sentence-ish line). No Objective ->
    whole text minus Basis/Input/Boundaries/NOT covered/Scars sections, so a packet that merely
    discusses 'browser jobs' is not routed as browser."""
    m = OBJ_RE.findall(text)
    if m: return " ".join(strip_negated(x) for x in m)
    keep, skip = [], False
    for line in text.splitlines():
        if CLS_SKIP.match(line): skip = True; continue
        if skip and NEXT_SEC.match(line): skip = False
        if not skip:
            kept = strip_negated(line)
            if kept.strip(): keep.append(kept)
    return "\n".join(keep)

def classify(text):
    t0 = classify_text(text)
    for t, r in TYPES.items():
        if re.search(r, t0): return t
    return "code_edit"

# Effort word. Paths are counted on the classified text. Boundaries and Gates are read
# from the raw packet, and the heading word itself is not a positive line.
_PATH_SUFFIX = r"py|pyw|md|json|js|mjs|cjs|ts|tsx|css|html|htm|sh|toml|yml|yaml|txt"
PATH_RE = re.compile(
    r"`([^`\n]+)`"
    r"|((?:(?:\.\./|\./|~/|~|/)?)(?:[\w.-]+/)+[\w.-]+\.(?:" + _PATH_SUFFIX + r"))\b"
    r"|([\w.-]+\.(?:" + _PATH_SUFFIX + r"))\b",
    re.I)
BOUND_RE = re.compile(r"(?i)^\s*(?:#+\s*|\d+\.\s*|[-*]\s*)?\**(Boundaries|Gates)\b\**\s*:?\s*(.*)$")
_EFFORT_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_EFFORT_KEYS = ("effort", "effort_why", "effort_requested", "effort_from")

def _path_key(raw):
    return (raw or "").strip().strip("`").strip().lower().rstrip(".,:;)")

def path_keys(scope):
    """Distinct path keys in scope, in find order. Case is folded. One backtick is one key."""
    found = []
    for m in PATH_RE.finditer(scope or ""):
        raw = next((g for g in m.groups() if g), "")
        key = _path_key(raw)
        if key and key not in found:
            found.append(key)
    return found

def effort_scope(text):
    """Objective lines when any exist, otherwise the classified text. Negated clauses are already gone."""
    objs = OBJ_RE.findall(text or "")
    if objs:
        return "\n".join(strip_negated(x) for x in objs)
    return classify_text(text or "")

def _line_positive(line):
    if NEG_LINE_RE.search(line or ""):
        return False
    return _EFFORT_WORD_RE.search(strip_negated(line or "")) is not None

def section_constrained(text):
    """True when a Boundaries or Gates body still says something after negation is removed."""
    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        m = BOUND_RE.match(lines[i])
        if not m:
            i += 1
            continue
        body = [m.group(2)]
        i += 1
        while i < len(lines) and not NEXT_SEC.match(lines[i]):
            body.append(lines[i])
            i += 1
        if any(_line_positive(line) for line in body):
            return True
    return False

def effort_facts(text):
    """Packet facts the ability row does not price. `multi-site`, `constrained`, or both."""
    facts = set()
    if len(path_keys(effort_scope(text))) >= 2:
        facts.add("multi-site")
    if section_constrained(text):
        facts.add("constrained")
    return facts

def effort_rule(facts):
    facts = set(facts or ())
    if facts == {"multi-site", "constrained"}:
        return "multi-site+constrained"
    if facts == {"multi-site"}:
        return "multi-site"
    if facts == {"constrained"}:
        return "constrained"
    return None

def effort_word(facts):
    """`medium` for one fact, `high` for both. Never `low`, `xhigh`, or `max`."""
    rule = effort_rule(facts)
    if rule == "multi-site+constrained":
        return "high"
    if rule in ("multi-site", "constrained"):
        return "medium"
    return None

def _clear_effort(item):
    for key in _EFFORT_KEYS:
        item.pop(key, None)

def _write_effort(item, effort=None, why=None, requested=None, source=None):
    _clear_effort(item)
    if effort is not None:
        item["effort"] = effort
    if why is not None:
        item["effort_why"] = why
    if requested is not None:
        item["effort_requested"] = requested
    if source is not None:
        item["effort_from"] = source

# Same heading shape as Objective. Effort and Difficulty are one word.
# Harness and Model are one route-harness name. Run is one id. The first of each wins.
_SELECT_RE = re.compile(
    r"(?im)^[ \t]*(?:\d+\.[ \t]*)?\**(?P<key>Effort|Difficulty|Harness|Model|Run)\**[ \t]*:[ \t]*(?P<val>[^\n]+)$")

def _select_token(raw):
    text = (raw or "").strip().strip("*_`\"'").strip()
    if not text:
        return None
    tok = text.split()[0].strip("*_`\"'").rstrip(".,:;")
    return tok or None

def packet_select(text):
    """(effort word or None, harness token or None) from packet lines. No line leaves both empty.
    A Run line is not an effort or a harness."""
    effort = None
    harness = None
    for m in _SELECT_RE.finditer(text or ""):
        key = m.group("key").lower()
        if key == "run":
            continue
        val = _select_token(m.group("val"))
        if not val:
            continue
        if key in ("effort", "difficulty"):
            if effort is None:
                effort = val
        elif harness is None:
            harness = val
    return effort, harness

_REPO_RE = re.compile(
    r"(?im)^[ \t]*(?:\d+\.[ \t]*)?\**Repo\**[ \t]*:[ \t]*(?P<val>\S+)")

def packet_repo(text):
    """First Repo token, or None when the packet has no Repo line."""
    match = _REPO_RE.search(text or "")
    if not match:
        return None
    val = match.group("val").strip().strip("*_`\"'")
    return val or None

def packet_run(text):
    """First non-blank Run token, or None. Blank does not block a later Run line.
    A live.py command line is not a Run line."""
    for m in _SELECT_RE.finditer(text or ""):
        if m.group("key").lower() != "run":
            continue
        val = _select_token(m.group("val"))
        if val:
            return val
    return None

def new_run_id():
    """Timestamp plus random hex. Not the job hash."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y%m%dT%H%M%S%fZ") + "-" + secrets.token_hex(4)

def packet_pin_name(text, route):
    """Ranked harness named by a packet Harness or Model line, else None."""
    route = route or {}
    why = route.get("decided_by")
    prefix = "packet harness -> "
    if isinstance(why, str) and why.startswith(prefix):
        name = why[len(prefix):].strip().split()
        if name:
            return name[0]
    _word, token = packet_select(text or "")
    name = _fallback_name(token)
    if not name:
        return None
    row = next((r for r in (route.get("ranked") or []) if r.get("harness") == name), None)
    if not isinstance(row, dict) or row.get("score") is None:
        return None
    return name

def summary_effort(text, route, harness):
    """Packet Effort or Difficulty word, else the word that would be sent, else empty."""
    selected, _token = packet_select(text or "")
    if selected:
        return selected
    if C.policy().get("effort_sent") is not True:
        return ""
    row = next((r for r in ((route or {}).get("ranked") or []) if r.get("harness") == harness), None)
    if not isinstance(row, dict):
        return ""
    word = row.get("effort")
    if isinstance(word, str) and word != "":
        return word
    return ""

class _RunBits:
    __slots__ = ("run_id", "harness", "effort", "sha12", "pinned")

    def __init__(self, run_id, harness, effort, sha12, pinned):
        self.run_id = run_id
        self.harness = "" if harness is None else str(harness)
        self.effort = "" if effort is None else str(effort)
        self.sha12 = ("" if not sha12 else str(sha12).lower())[:12]
        self.pinned = bool(pinned)

def run_bits(text, route, harness, pinned, sha12):
    """One invocation's run id and the summary prefix. The job hash is not the id."""
    return _RunBits(
        packet_run(text) or new_run_id(),
        harness,
        summary_effort(text, route, harness),
        sha12,
        pinned,
    )

def format_event_summary(pinned, tail=""):
    """Summary is pinned=true or pinned=false, then the status tail when one is set."""
    flag = "true" if pinned else "false"
    tail = "" if tail is None else str(tail)
    if tail:
        return "pinned=%s %s" % (flag, tail)
    return "pinned=%s" % flag

def kill_reason():
    return "KILLED: %s present; refusing to act." % KILL

def router_actor(flag=None, env=None):
    """Event actor. A non-empty --actor flag wins, else DENSITYROUTER_ACTOR, else empty."""
    e = os.environ if env is None else env
    if isinstance(flag, str) and flag.strip() != "":
        return flag.strip()
    val = e.get("DENSITYROUTER_ACTOR") if hasattr(e, "get") else None
    if isinstance(val, str) and val.strip() != "":
        return val.strip()
    return ""

def presented_key(env=None):
    """DENSITYROUTER_KEY for this command. Blank is no key. The value is not logged."""
    e = os.environ if env is None else env
    raw = e.get("DENSITYROUTER_KEY") if hasattr(e, "get") else None
    if isinstance(raw, str) and raw.strip() != "":
        return raw.strip()
    return None

def resolve_command(env=None):
    """One resolve for the command. A bad permissions file is a denial, not a traceback."""
    import perms
    try:
        return perms.resolve(presented_key(env))
    except perms.PermissionsError:
        return perms.Denied(None, "permissions")

def permissions_file_present():
    """True when load_sets would read a file. A missing path is the built-in local set."""
    import perms
    chosen = os.environ.get(perms.PERMISSIONS_ENV) or ""
    if not chosen:
        chosen = os.path.join(perms._base_dir(), "permissions.json")
    return os.path.isfile(chosen)

def claimed_actor(flag=None, env=None):
    """Actor the caller asked for. Empty is None so a missing flag is not a mismatch."""
    asked = router_actor(flag, env)
    return asked or None

def bound_actor(principal, flag=None, env=None):
    """Keyed sets use the set actor. Set local keeps --actor and DENSITYROUTER_ACTOR.

    A resolve denial has no set. The event actor is unknown, including a 401.
    """
    import perms
    if not isinstance(principal, perms.Principal):
        return "unknown"
    if (not principal.keyed) or principal.name == "local" or principal.actor is None:
        return router_actor(flag, env)
    return principal.actor

def denial_applies(principal, decision, action):
    """Apply a denial for a key, a permissions file, or an action the set names.

    No key and no permissions file uses the built-in local set. That set allows
    dispatch.dry, so the README hello dry-run still exits 0. It does not name
    dispatch.live or events.emit. Those denials wait for a file or a key so the
    existing suite keeps today's path.
    """
    import perms
    if isinstance(principal, perms.Denied):
        return True
    if not isinstance(decision, perms.Denied):
        return False
    if not isinstance(principal, perms.Principal):
        return True
    if principal.keyed or permissions_file_present() or action in principal.actions:
        return True
    return False

def perm_status(decision):
    import perms
    reason = decision.reason if isinstance(decision, perms.Denied) else ""
    if not reason:
        reason = "denied"
    return "perm_denied:" + reason

def append_router_event(run_id, kind, status, summary, state_dir=None, harness="", effort="", packet_sha12="", actor=""):
    """Append one event under state_dir/events. actor, harness, effort, and packet_sha12 are stored on the row."""
    import events as event_log
    key = "DISPATCH_STATE"
    current = os.environ.get(key)
    swap = bool(state_dir) and current != state_dir
    if swap:
        os.environ[key] = state_dir
    try:
        sha12 = "" if not packet_sha12 else str(packet_sha12).lower()
        who = "" if actor is None else str(actor)
        return event_log.append_event(
            run_id, kind, actor=who, status=status or "", summary=summary or "",
            harness="" if harness is None else str(harness),
            effort="" if effort is None else str(effort),
            packet_sha12=sha12,
        )
    finally:
        if swap:
            if current is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = current

def _peek_run_sha(packet):
    """(run id, sha12). Unreadable packet -> a new id and an empty sha."""
    try:
        with open(packet, "rb") as handle:
            raw = handle.read()
    except OSError:
        return new_run_id(), ""
    sha12 = hashlib.sha256(raw).hexdigest()[:12]
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        text = raw.decode("utf-8", "replace")
    return packet_run(text) or new_run_id(), sha12

def emit_kill_peek(packet, pin=None, state_dir=None, actor=""):
    """Block event before check_kill. Packet is read only for Run and sha."""
    run_id, sha12 = _peek_run_sha(packet)
    harness = pin if isinstance(pin, str) else ""
    summary = format_event_summary(bool(harness), kill_reason())
    append_router_event(
        run_id, "block", kill_reason(), summary, state_dir=state_dir,
        harness=harness, effort="", packet_sha12=sha12, actor=actor or "",
    )

def _emit_dry_result(text, out, ok, actor=""):
    handoff = out.get("handoff") or {}
    harness = handoff.get("would_send_to") or ""
    named = packet_pin_name(text, out.get("route"))
    pinned = bool(named) and named == harness
    ctx = run_bits(text, out.get("route"), harness, pinned, (handoff.get("packet_sha") or "")[:12])
    if ok:
        summary = format_event_summary(ctx.pinned)
        append_router_event(
            ctx.run_id, "dispatch", "dry-run", summary,
            harness=ctx.harness, effort=ctx.effort, packet_sha12=ctx.sha12,
            actor=actor or "",
        )
        return
    status = handoff.get("status") or "HOLD"
    summary = format_event_summary(ctx.pinned, status)
    append_router_event(
        ctx.run_id, "block", status, summary,
        harness=ctx.harness, effort=ctx.effort, packet_sha12=ctx.sha12,
        actor=actor or "",
    )

def _fallback_name(name):
    """Route harness for a packet token, or None when that name is not routed."""
    if not name:
        return None
    if name in FALLBACK:
        return name
    folded = name.lower()
    for h in FALLBACK:
        if h.lower() == folded:
            return h
    return None

def _promote_ranked(rows, name):
    """Move a ranked harness first. Does not write score fields.
    An unranked name leaves the list. Returns True only when the row moved."""
    if not name:
        return False
    idx = next((i for i, row in enumerate(rows) if row.get("harness") == name), None)
    if idx is None or idx == 0:
        return False
    rows.insert(0, rows.pop(idx))
    return True

def apply_effort(ranked, explanations, text):
    """Write the effort word onto each ranked harness. Yellow and orange remove it.
    A skipped harness is not in `ranked` and keeps the caller word route already copied."""
    facts = effort_facts(text)
    auto = effort_word(facts)
    auto_rule = effort_rule(facts)
    by_h = {item.get("harness"): item for item in explanations}
    for row in ranked:
        caller = row.get("effort")
        if caller in (None, ""):
            caller = None
        if caller is not None:
            chosen, rule = caller, "stored"
        elif auto is not None:
            chosen, rule = auto, auto_rule
        else:
            chosen, rule = None, None
        ceiling = row.get("ceiling")
        targets = [row]
        item = by_h.get(row.get("harness"))
        if item is not None and item is not row:
            targets.append(item)
        if ceiling in ("yellow", "orange") and chosen is not None:
            why = "clipped-" + ceiling
            for target in targets:
                _write_effort(target, why=why, requested=chosen, source=rule)
        elif chosen is not None:
            for target in targets:
                _write_effort(target, effort=chosen, why=rule)
        else:
            for target in targets:
                _clear_effort(target)

UNKNOWN = "UNKNOWN"

# ---------- CA N2: corpus without *.bak* ----------
import fnmatch
def corpus(d=None, pat="*.md"):
    import glob
    d = d or C.path("packets_dir")
    return sorted(p for p in glob.glob(os.path.join(d, pat)) if not fnmatch.fnmatch(os.path.basename(p), "*.bak*"))

# HEALTH_COOLDOWN_S stays None. It is not the breaker switch. A caller may still pass
# cooldown_s to health_skip (the old single length for every class). The breaker below
# is what route uses when that length is unset. Its numbers come from the routing profile.
HEALTH_COOLDOWN_S = None
_FLOOR_UNSET = object()
FAIL_CLASSES = {"failed_retryable", "timed_out", "failed_hold:usage", "failed_hold:not_installed", "cancelled", "STALE"}
# Live walk moves to the next harness only for these. Every other status stops.
# failed_hold:not_installed is a missing binary: an unpinned walk moves on. A pin still tries only that harness.
WALK_STATUSES = {"failed_retryable", "timed_out", "failed_hold:usage", "failed_hold:not_installed"}
HEALTH_GAP = "gap 6: HEALTH_COOLDOWN_S unset, cooldown not applied"

def health_path():
    """health.json under $DISPATCH_STATE, else <dispatcher>/state. No harness_call import."""
    return os.path.join((os.environ.get("DISPATCH_STATE") or C.path("state_dir")), "health.json")

def read_health(path=None):
    """Harness -> {class, ts}. {} if the file is missing or unreadable. No subprocess."""
    path = health_path() if path is None else path
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}

def _health_has_failure(recs):
    if not isinstance(recs, dict):
        return False
    for rec in recs.values():
        if isinstance(rec, dict) and rec.get("class") in FAIL_CLASSES:
            return True
    return False

def health_skip(h, rec, now, n):
    """True when rec's class is a failure, n is set, and now is still before ts + n."""
    if n is None or not isinstance(rec, dict):
        return False
    if rec.get("class") not in FAIL_CLASSES:
        return False
    try:
        return now < rec["ts"] + n
    except (TypeError, KeyError):
        return False

def _blank_health():
    return {
        "class": None, "ts": None, "state": "closed", "failure_count": 0,
        "opened_at": None, "cooldown_seconds": None, "until": None,
        "error_timestamps": [], "open_class": None, "usage_opens": 0,
    }

def _coerce_health(rec):
    """A stored row, or a blank closed row. Old rows that only have class and ts stay closed."""
    base = _blank_health()
    if not isinstance(rec, dict):
        return base
    if "class" in rec:
        base["class"] = rec.get("class")
    if "ts" in rec:
        base["ts"] = rec.get("ts")
    state = rec.get("state")
    if state in ("closed", "open", "half_open"):
        base["state"] = state
    try:
        base["failure_count"] = int(rec.get("failure_count") or 0)
    except (TypeError, ValueError):
        base["failure_count"] = 0
    try:
        base["usage_opens"] = int(rec.get("usage_opens") or 0)
    except (TypeError, ValueError):
        base["usage_opens"] = 0
    for key in ("opened_at", "cooldown_seconds", "until", "open_class"):
        if key in rec:
            base[key] = rec.get(key)
    stamps = rec.get("error_timestamps")
    if isinstance(stamps, list):
        kept = []
        for t in stamps:
            if isinstance(t, bool) or not isinstance(t, (int, float)):
                continue
            kept.append(float(t))
        base["error_timestamps"] = kept
    return base

def breaker_state(rec, now):
    """closed, open, or half_open. half_open is open whose until has passed. It is not written back here."""
    rec = _coerce_health(rec)
    until = rec.get("until")
    if rec["state"] == "open" and isinstance(until, (int, float)) and not isinstance(until, bool) and now >= until:
        return "half_open"
    if rec["state"] in ("open", "half_open"):
        return rec["state"]
    return "closed"

def _breaker_duration(status, rec, breaker):
    """Seconds for a new open. A flat profile uses one length. Otherwise usage steps the ladder."""
    if "flat_s" in breaker:
        return float(breaker["flat_s"])
    if status == "failed_hold:usage":
        ladder = tuple(breaker["usage_ladder_s"])
        step = rec["usage_opens"]
        if step < 0:
            step = 0
        dur = ladder[step if step < len(ladder) else -1]
        rec["usage_opens"] = step + 1
        return dur
    if status == "timed_out":
        return float(breaker["timed_out_s"])
    return float(breaker["other_s"])

def _open_breaker(rec, status, now, stamps, breaker):
    dur = _breaker_duration(status, rec, breaker)
    rec["state"] = "open"
    rec["class"] = status
    rec["ts"] = now
    rec["opened_at"] = now
    rec["cooldown_seconds"] = dur
    rec["until"] = now + dur
    rec["open_class"] = status
    rec["error_timestamps"] = stamps
    return rec

def apply_health(prev, status, now, profile=None):
    """One harness row after a done or a failure class. PENDING and other statuses never get here."""
    rec = _coerce_health(prev)
    now = float(now)
    breaker = C.policy(profile)["breaker"]
    hour_s = float(breaker["hour_s"])
    consecutive = int(breaker["consecutive"])
    hourly = int(breaker["hourly"])
    view = breaker_state(rec, now)
    if status == "done":
        rec["class"] = "done"
        rec["ts"] = now
        if view == "open":
            return rec  # a done while the breaker is still open does not close it
        if view == "half_open":
            rec["state"] = "closed"
            rec["failure_count"] = 0
            rec["opened_at"] = None
            rec["cooldown_seconds"] = None
            rec["until"] = None
            rec["open_class"] = None
            return rec
        rec["state"] = "closed"
        rec["failure_count"] = 0
        return rec
    stamps = [t for t in rec["error_timestamps"] if now - t < hour_s]
    stamps.append(now)
    if view == "open":
        rec["class"] = status
        rec["ts"] = now
        rec["error_timestamps"] = stamps  # opened_at and until stay
        return rec
    if view == "half_open":
        rec["failure_count"] = rec["failure_count"] + 1
        return _open_breaker(rec, status, now, stamps, breaker)
    rec["failure_count"] = rec["failure_count"] + 1
    rec["class"] = status
    rec["ts"] = now
    rec["error_timestamps"] = stamps
    rec["state"] = "closed"
    if rec["failure_count"] >= consecutive or len(stamps) >= hourly:
        return _open_breaker(rec, status, now, stamps, breaker)
    return rec

def commit_health(harness, status, now=None, profile=None):
    """Lock, apply one status, replace health.json. None when the status is not recorded."""
    if status != "done" and status not in FAIL_CLASSES:
        return None
    now = time.time() if now is None else float(now)
    path = health_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    lock_path = path + ".lock"
    with open(lock_path, "a+") as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        try:
            data = read_health(path)
            rec = apply_health(data.get(harness), status, now, profile=profile)
            data[harness] = rec
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)
    return rec

def probe_path(h):
    return os.path.join(os.path.dirname(health_path()), "probes", h)

def _probe_owner_alive(path):
    try:
        with open(path) as f:
            pid = int((f.read() or "0").strip() or "0")
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True

def probe_held(h):
    path = probe_path(h)
    return os.path.exists(path) and _probe_owner_alive(path)

def acquire_probe(h):
    """One in-flight probe for this harness. False when a live owner already holds it."""
    path = probe_path(h)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            if _probe_owner_alive(path):
                return False
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            continue
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    return False

def release_probe(h):
    try:
        os.remove(probe_path(h))
    except FileNotFoundError:
        pass

def breaker_gate(h, now=None):
    """go, probe (lock held), or skip. Closed harnesses are go and take no lock."""
    now = time.time() if now is None else float(now)
    rec = read_health().get(h)
    view = breaker_state(rec, now) if isinstance(rec, dict) else "closed"
    if view == "open":
        until = rec.get("until") if isinstance(rec, dict) else None
        opened = rec.get("open_class") if isinstance(rec, dict) else None
        return "skip", "breaker open %s until %s" % (opened or rec.get("class"), until)
    if view == "half_open":
        if acquire_probe(h):
            return "probe", None
        return "skip", "breaker half-open probe busy"
    return "go", None

def _recent_use(h, udir):
    """This harness's usage-counter count, or 0 when the counter is missing."""
    if not udir:
        return 0
    UW = _usage_writer()
    try:
        counter = UW.read_json(UW.counter_path(udir, h))
        if not isinstance(counter, dict) or "count" not in counter:
            return 0
        n = counter["count"]
        if isinstance(n, bool):
            return 0
        return int(n)
    except (OSError, TypeError, ValueError):
        return 0

def _snapshot_remaining_fraction(h, udir):
    """Writer snapshot remaining as a fraction, or None. Does not invent 0 or 100."""
    if not udir or not os.path.isdir(udir):
        return None
    try:
        snap = load(os.path.join(udir, "%s.json" % h))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(snap, dict):
        return None
    pct = snap.get("remaining_pct")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)):
        return None
    return float(pct) / 100.0

def pool_remaining_fraction(h, udir=None):
    """Tightest allowance fraction from the latest parsed reading, else the snapshot, else None."""
    import usage_layer as UL
    frac = UL.latest_allowance_fraction(h)
    if frac is not None:
        return frac
    return _snapshot_remaining_fraction(h, udir)

def _under_floor(rem, floor, compare):
    """le skips remaining equal to the floor. lt leaves that remaining ranked."""
    if compare == "lt":
        return rem < floor
    return rem <= floor

def _unknown_excludes(h, pol):
    if pol.get("unknown_remaining") == "exclude":
        return True
    return (pol.get("unknown_by_harness") or {}).get(h) == "exclude"

def _reserve_reason(h, udir, floor, compare="le", exclude_unknown=False):
    """Skip reason for the reserve rule. None keeps the harness ranked for this check."""
    rem = pool_remaining_fraction(h, udir)
    if rem is None:
        if exclude_unknown:
            return "reserve %s remaining unknown" % h
        return None
    if floor is None:
        return None
    try:
        floor_f = float(floor)
    except (TypeError, ValueError):
        return None
    if not _under_floor(rem, floor_f, compare):
        return None
    return "reserve %s remaining %.4f" % (h, rem)

def budget_zone(remaining_pct, zones=None):
    """Zone from remaining percent. Bands come from the routing profile. None if unknown."""
    if remaining_pct is None or isinstance(remaining_pct, bool):
        return None
    try:
        pct = float(remaining_pct)
    except (TypeError, ValueError):
        return None
    bands = zones or C.policy()["zones"]
    if pct >= float(bands["green"]):
        return "green"
    if pct >= float(bands["yellow"]):
        return "yellow"
    if pct >= float(bands["orange"]):
        return "orange"
    return "red"

def _snapshot_record(h, udir):
    if not udir or not os.path.isdir(udir):
        return None
    try:
        snap = load(os.path.join(udir, "%s.json" % h))
    except (OSError, ValueError, TypeError):
        return None
    return snap if isinstance(snap, dict) else None

def zone_remaining_pct(h, udir, now=None):
    """Remaining percent for the zone. A snapshot older than 24h, a config-gap, and unknown are None."""
    import usage_layer as UL
    pct = UL.latest_allowance_percent(h)
    if pct is not None:
        return pct
    snap = _snapshot_record(h, udir)
    if snap is None:
        return None
    raw = snap.get("remaining_pct")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        read_at = datetime.fromisoformat(snap["read_at"]).timestamp()
        now_ts = time.time() if now is None else float(now)
        age_h = (now_ts - read_at) / 3600.0
    except (TypeError, ValueError, KeyError):
        return None
    if age_h > 24:
        return None
    return float(raw)

def _apply_zone(h, udir, now, zones=None):
    """(zone or None, skip reason or None). Yellow and orange alert and stay. Red skips unless waste is active."""
    pct = zone_remaining_pct(h, udir, now)
    zone = budget_zone(pct, zones)
    if zone is None:
        return None, None
    if zone == "red" and not waste_active(h, udir, now):
        return zone, "zone red %s" % h
    if zone in ("yellow", "orange"):
        import usage_layer as UL
        UL.zone_alert_line(h, zone)
    return zone, None

def route(text, capmap, caps, udir=None, health=None, job=None, now=None, cooldown_s=None, *, reserve_floor=_FLOOR_UNSET, effort=None, profile=None):
    pol = C.policy(profile)
    if reserve_floor is _FLOOR_UNSET:
        floor = pol.get("reserve_floor")
        compare = pol.get("reserve_compare") or "le"
    else:
        floor = reserve_floor
        compare = pol.get("reserve_compare") or "le"
    zones = pol["zones"]
    effort_map = effort or {}
    line_effort, line_name = packet_select(text)
    asked = _fallback_name(line_name)
    from_file = health is None
    if from_file:
        health_recs = read_health()
        n = HEALTH_COOLDOWN_S if cooldown_s is None else cooldown_s
        health_now = time.time() if now is None else now
        # A stored failure is a breaker row, not this gap string. The string stays for callers that name it.
        health_gap = None
    else:
        health = health or {}  # caller dict: H = health.get(h, 1.0); do not read the file
    ttype = classify(text); lan = is_lan(text)
    rows, skipped, explanations = [], [], []
    held = (lease_held(job, now) or pending_held(job, now)) if job else None

    def _caller_effort(h):
        """Dict word for this harness, else the packet Effort or Difficulty word."""
        stored = effort_map.get(h)
        if stored not in (None, ""):
            return stored
        if line_effort not in (None, ""):
            return line_effort
        return None

    def _facts(h):
        """One harness explanation. Score terms are added only when this harness is scored."""
        item = {"harness": h, "pool": C.harness(h).get("pool") or h, "ranked": False, "codes": []}
        rem = pool_remaining_fraction(h, udir)
        if rem is not None:
            item["remaining_pct"] = rem * 100.0
        zone = budget_zone(zone_remaining_pct(h, udir, now), zones)
        if zone is not None:
            item["zone"] = zone
        if zone in ("yellow", "orange"):
            item["ceiling"] = zone
        stored = _caller_effort(h)
        if stored is not None:
            item["effort"] = stored
        return item

    def _skip(h, fact, code, reason):
        fact["ranked"] = False
        fact["codes"] = [code]
        explanations.append(fact)
        skipped.append((h, reason))

    for h in FALLBACK:
        # No cap gate. A missing, null, or 0 cap is no ceiling, and a positive
        # daily_cap / used_today pair does not skip either. enabled is not a
        # skip and is not a score weight. caps is accepted and not consulted.
        fact = _facts(h)
        if lan and h != LAN_HARNESS:
            reason = "hard: LAN work -> %s only (config lan.harness)" % LAN_HARNESS
            _skip(h, fact, reason, reason)
            continue
        if from_file:
            rec = health_recs.get(h)
            if health_skip(h, rec, health_now, n):
                reason = "health: cooldown %s until %s" % (rec["class"], rec["ts"] + n)
                _skip(h, fact, reason, reason)
                continue
            view = breaker_state(rec, health_now) if isinstance(rec, dict) else "closed"
            if n is None and view == "open":
                _skip(h, fact, "breaker open", "breaker open %s until %s" % (rec.get("open_class") or rec.get("class"), rec.get("until")))
                continue
            if n is None and view == "half_open" and probe_held(h):
                _skip(h, fact, "half-open busy", "breaker half-open probe busy")
                continue
            H = 1.0
        else:
            H = health.get(h, 1.0)
        reserve = _reserve_reason(h, udir, floor, compare, _unknown_excludes(h, pol))
        if reserve:
            _skip(h, fact, "reserve", reserve)
            continue
        zone, zone_skip = _apply_zone(h, udir, now, zones)
        if zone_skip:
            _skip(h, fact, "zone red", zone_skip)
            continue
        if ttype == "code_edit" and h == "grokbot":
            reason = "relay seat is not a builder"
            _skip(h, fact, reason, reason)
            continue
        A = capmap[h].get(ttype)
        U, ustate = usage_for(h, udir, now)
        if A is None:
            score = None
        elif C.harness(h).get("score") == "ability":
            score = (A ** 0.6) * H
        else:
            score = (A ** 0.6) * (U ** 0.4) * H
        row = {"harness": h, "A": A, "U": round(U, 3), "usage": ustate, "H": H, "zone": zone,
               "route_via": capmap[h].get("route_via") or C.harness(h).get("route_via", "Harness"), "host": capmap[h].get("host") or C.harness(h).get("host", "box"),
               "score": None if score is None else round(score, 4), "fb": FALLBACK.index(h)}
        if zone in ("yellow", "orange"):
            row["ceiling"] = zone
        stored = _caller_effort(h)
        if stored is not None:
            row["effort"] = stored
        rows.append(row)
        fact["ranked"] = True
        fact["codes"] = []
        fact["A"] = row["A"]
        fact["U"] = row["U"]
        fact["usage"] = row["usage"]
        fact["H"] = row["H"]
        fact["score"] = row["score"]
        explanations.append(fact)
    # Every scored harness in config-gap: ignore the gap and score on ability alone.
    ability_only = bool(rows) and all(r["usage"] == "config-gap" for r in rows)
    if ability_only:
        for r in rows:
            A = r["A"]
            raw = None if A is None else (A ** 0.6) * r["H"]
            r["score"] = None if raw is None else round(raw, 4)
        scored = {r["harness"]: r["score"] for r in rows}
        for item in explanations:
            if item.get("ranked") and item["harness"] in scored:
                item["score"] = scored[item["harness"]]
    known = [r for r in rows if r["score"] is not None]
    if known:
        if ability_only:
            rows = sorted(known, key=lambda r: (-r["score"], _recent_use(r["harness"], udir), r["fb"])) + [r for r in rows if r["score"] is None]
        else:
            rows = sorted(known, key=lambda r: (-r["score"], r["fb"])) + [r for r in rows if r["score"] is None]
        tie = len(known) > 1 and abs(rows[0]["score"] - rows[1]["score"]) < 1e-9
        if tie and ability_only and _recent_use(rows[0]["harness"], udir) != _recent_use(rows[1]["harness"], udir):
            why = "score tie -> lowest recent use"
        else:
            why = "score tie -> fallback order" if tie else "score"
    else:
        rows.sort(key=lambda r: r["fb"]); why = "all scores unknown -> fallback order"
    # Scores are already final. A ranked packet harness moves first; a skip stays the skip.
    if not held and _promote_ranked(rows, asked):
        why = "packet harness -> %s" % asked
    lease_why = "hard: lease held -> no reroute"
    if held:  # M1: no (re)route while a live lease or unexpired pending wait exists
        rows = []
        for item in explanations:
            item["ranked"] = False
            item["codes"] = [lease_why]
            for key in ("A", "U", "usage", "H", "score"):
                item.pop(key, None)
    phase1 = all(r["usage"].startswith("unknown") for r in rows)
    out = {"task_type": ttype, "lan": lan, "lease": held, "ranked": rows, "skipped": skipped,
           "decided_by": why if not held else lease_why, "phase1": phase1,
           "basis": "ability-only" if ability_only else "usage", "explanations": explanations}
    if from_file:
        out["health_gap"] = health_gap
    if not held:
        apply_effort(out["ranked"], out["explanations"], text)
    return out

# ---------- dry-run ----------
def find_go(ledger, sha12, name):
    with open(ledger) as f:
        for i, l in enumerate(f, 1):
            if "| GO |" in l and re.search(r"(?<![0-9a-f])" + re.escape(sha12) + r"(?![0-9a-f])", l) and re.search(r"(?<![\w.-])" + re.escape(name.replace(".md", "")) + r"(?:\.md)?(?![\w-])", l): return i, l.strip()
    return None, None

def find_runs(runs, path):
    with open(runs) as f:
        for l in f:
            if path in l or os.path.basename(path) in l: return l.strip()
    return None

def dry_run(packet, ledger, runs, capmap, caps, udir=None, emit=True, actor=""):
    if os.path.exists(KILL):
        emit_kill_peek(packet, actor=actor)  # Run and sha only; check_kill still exits 3
    check_kill()
    sha = sha256f(packet); name = os.path.basename(packet)
    with open(packet) as f: text = f.read()
    gl, gline = find_go(ledger, sha[:12], name)
    rrow = find_runs(runs, packet)
    job = hashlib.sha256((sha + ":run").encode()).hexdigest()[:16]  # idempotency key
    r = route(text, capmap, caps, udir, job=job)
    ok = bool(gl and rrow and r["ranked"])
    handoff = {"would_send_to": r["ranked"][0]["harness"] if r["ranked"] else None,
               "packet": packet, "packet_sha": sha, "job": job, "go_line": gl,
               "status": "WOULD DISPATCH (dry-run, nothing sent)" if ok else "HOLD"}
    out, hits = redact({"handoff": handoff, "route": r, "runs_row_found": bool(rrow)})
    if emit:
        _emit_dry_result(text, out, ok, actor=actor)
    return ok, out, hits

def main():
    check_kill()  # KILL first, before parsing anything
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("usage-snapshot"); a.add_argument("--usage-dir")
    a = sp.add_parser("capmap"); a.add_argument("key")
    a = sp.add_parser("route-choose"); a.add_argument("packet"); a.add_argument("--usage-dir")
    a = sp.add_parser("dispatch"); a.add_argument("packet"); a.add_argument("--dry-run", action="store_true", required=True)
    a.add_argument("--ledger", default=C.path("go_ledger")); a.add_argument("--runs", default=C.path("runs")); a.add_argument("--usage-dir")
    a.add_argument("--actor", default=None, help="event actor; a non-empty value wins over DENSITYROUTER_ACTOR")
    a = sp.add_parser("adapters")
    a = sp.add_parser("lane-decide", help="Federalist Patriot lane router dry-run; decides only and writes nothing")
    a.add_argument("--map", default=None)
    a.add_argument("--id", default="preview")
    a.add_argument("--type", required=True)
    a.add_argument("--priority", default="P2")
    a.add_argument("--target", default=None)
    a.add_argument("--text", default="")
    a.add_argument("--external", default=None)
    a.add_argument("--approved", action="store_true")
    a = sp.add_parser("live", help="LIVE-WIRING r1: live caller; offline unless env DISPATCH_LIVE is exactly 1")
    a.add_argument("packet"); a.add_argument("--ledger", default=C.path("go_ledger")); a.add_argument("--runs", default=C.path("runs")); a.add_argument("--usage-dir")
    a.add_argument("--harness", help="tests and operator use only: pin this harness after full checks; refusal exits 7; unset leaves routing unchanged")
    a.add_argument("--actor", default=None, help="event actor; a non-empty value wins over DENSITYROUTER_ACTOR")
    x = ap.parse_args(); check_kill()
    capmap = load(os.path.join(HERE, "capability-map.json")); caps = load(os.path.join(HERE, "caps.json"))
    if x.cmd == "usage-snapshot":
        for h in FALLBACK:
            u, s = usage_for(h, x.usage_dir); print(f"{h:12} U={u:.3f} {s}")
        if all(usage_for(h, x.usage_dir)[1].startswith("unknown") for h in FALLBACK): print(PHASE1_NOTE)
    elif x.cmd == "capmap":
        print(json.dumps(capmap.get(x.key) or {h: v.get(x.key) for h, v in capmap.items()}, indent=1))
    elif x.cmd == "route-choose":
        with open(x.packet) as f: pt = f.read()
        r = route(pt, capmap, caps, x.usage_dir)
        if r["phase1"]: print(PHASE1_NOTE)
        print("PRECEDENCE: hard rules -> score -> fallback (tie/unknown only)")
        print(json.dumps(r, indent=1))
    elif x.cmd == "dispatch":
        import perms
        principal = resolve_command()
        actor = bound_actor(principal, x.actor)
        if isinstance(principal, perms.Principal):
            decision = perms.check(principal, "dispatch.dry", actor=claimed_actor(x.actor))
        else:
            decision = principal
        if denial_applies(principal, decision, "dispatch.dry"):
            status = perm_status(decision)
            run_id, sha12 = _peek_run_sha(x.packet)
            summary = format_event_summary(False, status)
            append_router_event(
                run_id, "block", status, summary, packet_sha12=sha12, actor=actor,
            )
            print(json.dumps({"handoff": {"status": status, "packet": x.packet}}, indent=1))
            sys.exit(2)
        ok, out, hits = dry_run(x.packet, x.ledger, x.runs, capmap, caps, x.usage_dir, actor=actor)
        if out["route"]["phase1"]: print(PHASE1_NOTE)
        print(json.dumps(out, indent=1)); print(f"redaction_hits={hits}")
        sys.exit(0 if ok else 2)
    elif x.cmd == "live":
        import live as LV  # lazy: offline commands never import the live path
        rc, out = LV.run(x.packet, x.ledger, x.runs, capmap, caps, x.usage_dir, pin=x.harness, actor=router_actor(x.actor))
        print(json.dumps(out, indent=1)); sys.exit(rc)
    elif x.cmd == "adapters":
        print(json.dumps(ADAPTERS, indent=1)); print(f"global kill file: {KILL}")
    elif x.cmd == "lane-decide":
        # Federalist Patriot lane router. Decide only. No send, no audit write.
        import lane_router as LR
        try:
            router = LR.LaneRouter.load(x.map) if x.map else LR.LaneRouter.load_default()
            decision = router.preview({
                "id": x.id,
                "type": x.type,
                "priority": x.priority,
                "text": x.text,
                "target": x.target,
                "external_action": x.external,
                "human_approval": bool(x.approved),
            })
        except (OSError, ValueError):
            print("lane-decide refused", file=sys.stderr)
            sys.exit(2)
        print(json.dumps(decision, indent=1, sort_keys=True))
        sys.exit(0 if decision["landing"] != "reject" else 2)

if __name__ == "__main__": main()
