#!/usr/bin/env python3
"""densityrouter central config. The ONE place for real locations (paths, hosts, state and ledger dirs)
and for every harness (names, CLI commands, where they run, account and plan labels). Stdlib only.

Lookup order for the file: $DENSITYROUTER_CONFIG, then <repo>/densityrouter.config. If neither exists the
router STOPS with ConfigMissing (exit 9 from the CLIs); it never falls back to the .example placeholders silently.
To run against the example on purpose (docs, smoke tests) set DENSITYROUTER_CONFIG=densityrouter.config.example.
Format: JSON. Keys starting with "_" are comments and are ignored. Relative paths resolve
against the repo folder; a leading "~" expands to the running user's home.
The older env overrides (DISPATCH_STATE, DISPATCH_IP_SCHEMA, DISPATCH_USAGE_DIR,
USAGE_LEDGER, GROK_BUILD_BIN, CURSOR_AGENT_BIN) still win over the config value when set."""
import copy, json, os, re, threading
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_ENV = "DENSITYROUTER_CONFIG"
REAL = os.path.join(HERE, "densityrouter.config")
EXAMPLE = os.path.join(HERE, "densityrouter.config.example")
_CACHE = {"key": None, "data": None}

class ConfigMissing(SystemExit):
    """Raised when no real config is found. Exits 9 with the reason on stderr (never a silent fallback)."""
    def __init__(self, msg):
        import sys
        super().__init__(9); self.msg = msg
        sys.stderr.write("densityrouter: CONFIG MISSING: %s\n" % msg)

def config_path():
    p = os.environ.get(CONFIG_ENV)
    if p:
        if not os.path.exists(p): raise ConfigMissing("$%s=%s does not exist" % (CONFIG_ENV, p))
        return p
    if os.path.exists(REAL): return REAL
    raise ConfigMissing("no densityrouter.config next to the code and $%s unset. Copy %s to %s and fill it in "
                        "(see README 'First run'); the .example is never used silently." % (CONFIG_ENV, os.path.basename(EXAMPLE), REAL))

def _strip(o):
    if isinstance(o, dict): return {k: _strip(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, list): return [_strip(v) for v in o]
    return o

def load(path=None):
    p = path or config_path()
    st = os.stat(p); key = (p, st.st_mtime_ns, st.st_size)
    if path is None and _CACHE["key"] == key: return _CACHE["data"]
    with open(p, encoding="utf-8") as f: data = _strip(json.load(f))
    if path is None: _CACHE.update(key=key, data=data)
    return data

def expand(p):
    """'~' -> home, relative -> under the repo folder. None/'' stays None."""
    if not p: return None
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(HERE, p)

def path(key, env=None):
    """paths.<key> from the config; an env var named by `env` wins when set."""
    if env and os.environ.get(env): return os.environ[env]
    return expand((load().get("paths") or {}).get(key))

def harnesses():
    """{name: settings} in file order (also the fallback order for routed harnesses)."""
    return dict(load().get("harnesses") or {})

def harness(h): return dict(harnesses().get(h) or {})

def routed():
    """Route candidates in fallback order: harnesses with "route": true."""
    return [h for h, v in harnesses().items() if v.get("route")]

def setting(section, key, default=None):
    return (load().get(section) or {}).get(key, default)

# ---------- routing policy: one shipped file, one profile name in the machine config ----------
DEFAULTS = os.path.join(HERE, "densityrouter.defaults.json")
DEFAULTS_ENV = "DENSITYROUTER_DEFAULTS"
_POL = {"key": None, "doc": None}
_WRITE = threading.Lock()
PRESETS = ("density", "clutch", "nidhi-shared", "nourhelmi")
_PROFILE_NAMES = PRESETS + ("custom",)
_COMPARE = ("le", "lt")
_UNKNOWN = ("keep", "exclude")
_POOLS = ("grok-build", "cursor", "agy-gemini")
_PROFILE_KEYS = {"reserve_floor", "reserve_compare", "unknown_remaining", "unknown_by_harness", "effort_sent", "breaker", "zones"}

def defaults_path():
    """Shipped defaults, unless $DENSITYROUTER_DEFAULTS names another file. The machine config is not a copy of these numbers."""
    p = os.environ.get(DEFAULTS_ENV)
    if p:
        if not os.path.exists(p):
            raise ValueError("$%s=%s does not exist" % (DEFAULTS_ENV, p))
        return p
    return DEFAULTS

def _defaults():
    path = defaults_path()
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    if _POL["key"] != key:
        with open(path, encoding="utf-8") as f:
            _POL["doc"] = _strip(json.load(f))
        _POL["key"] = key
    return _POL["doc"]

def routing_profile(data=None):
    """routing.profile from the machine config. Anything else in that object is ignored. Unset means density."""
    data = load() if data is None else data
    routing = data.get("routing") if isinstance(data, dict) else None
    if not isinstance(routing, dict):
        return "density"
    name = routing.get("profile")
    if name in (None, ""):
        return "density"
    return name

def _merge_policy(base, overlay):
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in overlay.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            merged = dict(out[k])
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    breaker = dict(out.get("breaker") or {})
    if "flat_s" in breaker:
        for key in ("usage_ladder_s", "timed_out_s", "other_s"):
            breaker.pop(key, None)
    out["breaker"] = breaker
    if not isinstance(out.get("unknown_by_harness"), dict):
        out["unknown_by_harness"] = {}
    return out

def policy(name=None):
    """Density profile, with the named profile's keys laid over it. A bad name or compare raises."""
    doc = _defaults()
    profiles = doc.get("profiles") or {}
    if "density" not in profiles:
        raise ValueError("routing defaults have no density profile")
    chosen = routing_profile() if name is None else name
    if chosen not in _PROFILE_NAMES or chosen not in profiles:
        raise ValueError("unknown routing profile %s" % chosen)
    merged = _merge_policy(profiles["density"], profiles[chosen])
    # Other presets omit the key. They do not inherit density's send flag.
    if chosen != "density" and "effort_sent" not in (profiles.get(chosen) or {}):
        merged["effort_sent"] = False
    sent = merged.get("effort_sent")
    if chosen == "density":
        if sent not in (True, False):
            raise ValueError("routing profile density effort_sent must be true or false")
    elif sent is not False:
        raise ValueError("routing profile %s effort_sent stays false" % chosen)
    if merged.get("reserve_compare") not in _COMPARE:
        raise ValueError("routing profile %s compare must be le or lt" % chosen)
    floor = merged.get("reserve_floor")
    if floor is not None and (isinstance(floor, bool) or not isinstance(floor, (int, float))):
        raise ValueError("routing profile %s reserve_floor is not a number" % chosen)
    if merged.get("unknown_remaining") not in ("keep", "exclude"):
        raise ValueError("routing profile %s unknown_remaining must be keep or exclude" % chosen)
    zones = merged.get("zones") or {}
    if not (zones.get("green", 0) > zones.get("yellow", 0) > zones.get("orange", 0)):
        raise ValueError("routing profile %s zone bands must fall from green to orange" % chosen)
    return merged

def _whole(n, name, lo, hi):
    if isinstance(n, bool) or not isinstance(n, (int, float)) or int(n) != n:
        raise ValueError("%s must be a whole number" % name)
    n = int(n)
    if n < lo or n > hi:
        raise ValueError("%s must be from %s to %s" % (name, lo, hi))
    return n

def normalize_profile(body):
    """A full custom profile. Preset files stay sparse. effort_sent cannot be turned on."""
    if not isinstance(body, dict):
        raise ValueError("profile must be an object")
    extra = set(body) - _PROFILE_KEYS
    if extra:
        raise ValueError("unknown profile keys: %s" % ", ".join(sorted(extra)))
    if body.get("reserve_compare") not in _COMPARE:
        raise ValueError("reserve_compare must be le or lt")
    if body.get("unknown_remaining") not in _UNKNOWN:
        raise ValueError("unknown_remaining must be keep or exclude")
    if body.get("effort_sent") is not False:
        raise ValueError("effort_sent stays false")
    floor = body.get("reserve_floor", None)
    if floor is not None:
        if isinstance(floor, bool) or not isinstance(floor, (int, float)):
            raise ValueError("reserve_floor must be a fraction from 0 to 1, or null")
        floor = float(floor)
        if floor < 0 or floor > 1:
            raise ValueError("reserve_floor must be a fraction from 0 to 1, or null")
    raw_unknown = body.get("unknown_by_harness") or {}
    if not isinstance(raw_unknown, dict):
        raise ValueError("unknown_by_harness must be an object")
    unknown = {}
    for name, value in raw_unknown.items():
        if name not in _POOLS:
            raise ValueError("unknown_by_harness has no pool %s" % name)
        if value not in _UNKNOWN:
            raise ValueError("unknown_by_harness.%s must be keep or exclude" % name)
        if value != body.get("unknown_remaining"):
            unknown[name] = value
    breaker = body.get("breaker")
    if not isinstance(breaker, dict):
        raise ValueError("breaker must be an object")
    stored_breaker = {
        "consecutive": _whole(breaker.get("consecutive"), "consecutive", 1, 20),
        "hourly": _whole(breaker.get("hourly"), "hourly", 1, 100),
        "hour_s": _whole(breaker.get("hour_s"), "hour_s", 60, 86400),
    }
    if "flat_s" in breaker:
        extra_b = set(breaker) - {"consecutive", "hourly", "hour_s", "flat_s"}
        if extra_b:
            raise ValueError("flat breaker has extra keys: %s" % ", ".join(sorted(extra_b)))
        stored_breaker["flat_s"] = _whole(breaker.get("flat_s"), "flat_s", 1, 3600)
    else:
        extra_b = set(breaker) - {"consecutive", "hourly", "hour_s", "usage_ladder_s", "timed_out_s", "other_s"}
        if extra_b:
            raise ValueError("breaker has extra keys: %s" % ", ".join(sorted(extra_b)))
        ladder = breaker.get("usage_ladder_s")
        if not isinstance(ladder, list) or len(ladder) != 5:
            raise ValueError("usage_ladder_s must be five whole numbers")
        nums = [_whole(x, "usage_ladder_s", 1, 3600) for x in ladder]
        if nums != sorted(nums):
            raise ValueError("usage_ladder_s must not decrease")
        stored_breaker["usage_ladder_s"] = nums
        stored_breaker["timed_out_s"] = _whole(breaker.get("timed_out_s"), "timed_out_s", 1, 3600)
        stored_breaker["other_s"] = _whole(breaker.get("other_s"), "other_s", 1, 3600)
    zones = body.get("zones")
    if not isinstance(zones, dict) or set(zones) != {"green", "yellow", "orange"}:
        raise ValueError("zones must be green, yellow, and orange")
    green = _whole(zones.get("green"), "zones.green", 1, 100)
    yellow = _whole(zones.get("yellow"), "zones.yellow", 1, 100)
    orange = _whole(zones.get("orange"), "zones.orange", 1, 100)
    if not (green > yellow > orange):
        raise ValueError("zone bands must fall from green to orange")
    return {
        "reserve_floor": floor,
        "reserve_compare": body["reserve_compare"],
        "unknown_remaining": body["unknown_remaining"],
        "unknown_by_harness": unknown,
        "effort_sent": False,
        "breaker": stored_breaker,
        "zones": {"green": green, "yellow": yellow, "orange": orange},
    }

def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)

def write_custom(body, path=None):
    """Store a full custom profile in the defaults file. Presets are not overwritten."""
    stored = normalize_profile(body)
    path = path or defaults_path()
    with _WRITE:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        profiles = raw.get("profiles")
        if not isinstance(profiles, dict):
            raise ValueError("defaults file has no profiles object")
        for preset in PRESETS:
            if preset not in profiles:
                raise ValueError("defaults file is missing the %s profile" % preset)
        profiles["custom"] = stored
        raw["profiles"] = profiles
        _write_json(path, raw)
        _POL["key"] = None
    return stored

def set_routing_profile(name, path=None):
    """Write routing.profile and nothing else. The name must already exist in the defaults file."""
    if name not in _PROFILE_NAMES:
        raise ValueError("unknown routing profile %s" % name)
    doc = _defaults()
    if name not in (doc.get("profiles") or {}):
        raise ValueError("routing profile %s is not in the defaults file" % name)
    path = path or config_path()
    with _WRITE:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        routing = raw.get("routing")
        if not isinstance(routing, dict):
            routing = {}
        routing["profile"] = name
        raw["routing"] = routing
        _write_json(path, raw)
        _CACHE["key"] = None
    return name

def panel_state():
    """What the control page shows. Effective policy is the merge the router will use."""
    doc = _defaults()
    profiles = doc.get("profiles") or {}
    try:
        active = routing_profile()
        harnesses = routed()
        config_error = None
    except ConfigMissing as exc:
        active = None
        harnesses = list(_POOLS)
        config_error = exc.msg
    presets = []
    for name in PRESETS:
        if name not in profiles:
            continue
        presets.append({"name": name, "effective": policy(name)})
    custom = None
    if "custom" in profiles:
        custom = {"effective": policy("custom")}
    return {
        "active": active,
        "config_error": config_error,
        "harnesses": harnesses,
        "presets": presets,
        "custom": custom,
        "locked": [
            "The score stays A^0.6 × U^0.4 × H.",
            "Effort is stored on a ranked harness and is not sent. A yellow or orange ceiling removes it.",
            "caps.json does not skip a harness.",
            "Unknown-remaining rules on this page stay with grok-build, cursor, and agy-gemini.",
        ],
    }

# ---------- harnesses the control page can add and edit ----------
_KEPT = ("grok-build", "cursor", "agy-gemini", "grok-bot")
_FAMILIES = {"grok": "grok-build", "cursor": "cursor", "agy": "agy-gemini"}
_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
_BIN_BAD = re.compile(r"[\s$;&|<>'\"`]")
_HARNESS_EDITS = {"route", "account", "timeout_s"}

def _cap_path(path=None):
    """Shipped capability map, unless a caller or $DENSITYROUTER_CAPMAP names another file."""
    if path:
        return path
    env = os.environ.get("DENSITYROUTER_CAPMAP")
    if env:
        if not os.path.exists(env):
            raise ValueError("capability map does not exist")
        return env
    return os.path.join(HERE, "capability-map.json")

def _check_name(name):
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise ValueError("harness name must be a short lowercase slug")
    return name

def _check_account(account):
    if account is None:
        return None
    if not isinstance(account, str) or "\n" in account or "\r" in account or len(account) > 80:
        raise ValueError("account must be one line of at most 80 characters")
    return account

def _check_timeout(timeout_s):
    if timeout_s is None or timeout_s == "":
        return None
    return _whole(timeout_s, "timeout_s", 1, 86400)

def _check_bin(bin_path):
    if bin_path is None or bin_path == "":
        return None
    if not isinstance(bin_path, str) or _BIN_BAD.search(bin_path) or len(bin_path) > 240:
        raise ValueError("bin must be a path without spaces or shell marks")
    return bin_path

def _check_route(route):
    if not isinstance(route, bool):
        raise ValueError("route must be true or false")
    return route

def harness_view():
    """Harnesses for the manage page. The plan name on Stats comes from the usage log."""
    try:
        items = harnesses()
    except ConfigMissing as exc:
        return {"config_error": exc.msg, "harnesses": [], "protected": list(_KEPT), "families": list(_FAMILIES)}
    rows = []
    for name, spec in items.items():
        usage = spec.get("usage") if isinstance(spec.get("usage"), dict) else {}
        timeout = spec.get("timeout_s")
        rows.append({
            "name": name,
            "route": bool(spec.get("route")),
            "account": spec.get("account") if isinstance(spec.get("account"), str) else "",
            "timeout_s": timeout if isinstance(timeout, int) and not isinstance(timeout, bool) else None,
            "pool": spec.get("pool"),
            "parser": usage.get("parser"),
            "has_cli": bool(spec.get("bin") or spec.get("invoke")),
            "protected": name in _KEPT,
        })
    return {"config_error": None, "harnesses": rows, "protected": list(_KEPT), "families": list(_FAMILIES)}

def _load_raw(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)

def _copy_capability(src, dest, cap_path):
    raw = _load_raw(cap_path)
    if not isinstance(raw, dict) or src not in raw or not isinstance(raw.get(src), dict):
        raise ValueError("capability map has no %s row" % src)
    raw[dest] = copy.deepcopy(raw[src])
    _write_json(cap_path, raw)

def _drop_capability(name, cap_path):
    if not os.path.exists(cap_path):
        return
    raw = _load_raw(cap_path)
    if isinstance(raw, dict) and name in raw:
        raw.pop(name, None)
        _write_json(cap_path, raw)

def add_harness(name, family, route=False, account=None, timeout_s=None, bin_path=None, cap_path=None, path=None):
    """Copy one family harness (grok, cursor, or agy) under a new name. Pool is the new name.

    route, account, timeout, and bin replace the copy when they are passed. The capability-map row is copied too.
    """
    name = _check_name(name)
    if family not in _FAMILIES:
        raise ValueError("family must be grok, cursor, or agy")
    if name in _KEPT:
        raise ValueError("that harness already exists")
    route = _check_route(route)
    account = _check_account(account)
    timeout_s = _check_timeout(timeout_s)
    bin_path = _check_bin(bin_path)
    template = _FAMILIES[family]
    path = path or config_path()
    cap_path = _cap_path(cap_path)
    with _WRITE:
        with open(path, encoding="utf-8") as f:
            original = f.read()
        raw = json.loads(original)
        block_map = raw.get("harnesses")
        if not isinstance(block_map, dict):
            raise ValueError("config has no harnesses object")
        if name in block_map:
            raise ValueError("harness %s already exists" % name)
        if template not in block_map or not isinstance(block_map.get(template), dict):
            raise ValueError("config has no %s harness to copy" % template)
        block = copy.deepcopy(block_map[template])
        block["route"] = route
        block["pool"] = name
        if account is not None:
            block["account"] = account
        if timeout_s is not None:
            block["timeout_s"] = timeout_s
        if bin_path is not None:
            block["bin"] = bin_path
        if route and not block.get("bin") and not block.get("invoke"):
            raise ValueError("a routed harness needs a bin and an invoke line")
        block_map[name] = block
        raw["harnesses"] = block_map
        _write_json(path, raw)
        _CACHE["key"] = None
        try:
            _copy_capability(template, name, cap_path)
        except Exception:
            with open(path, "w", encoding="utf-8") as f:
                f.write(original)
            _CACHE["key"] = None
            raise
    return name

def update_harness(name, changes, path=None):
    """Edit route, account, or timeout_s. Other harness keys stay as they are."""
    name = _check_name(name)
    if not isinstance(changes, dict):
        raise ValueError("changes must be an object")
    extra = set(changes) - _HARNESS_EDITS
    if extra:
        raise ValueError("harness edit allows route, account, and timeout_s")
    path = path or config_path()
    with _WRITE:
        raw = _load_raw(path)
        block_map = raw.get("harnesses")
        block = block_map.get(name) if isinstance(block_map, dict) else None
        if not isinstance(block, dict):
            raise ValueError("no harness %s" % name)
        if "route" in changes:
            route = _check_route(changes.get("route"))
            if route and not block.get("bin") and not block.get("invoke"):
                raise ValueError("a harness with no CLI cannot be routed")
            block["route"] = route
        if "account" in changes:
            account = _check_account(changes.get("account"))
            block["account"] = "" if account is None else account
        if "timeout_s" in changes:
            block["timeout_s"] = _check_timeout(changes.get("timeout_s"))
        block_map[name] = block
        raw["harnesses"] = block_map
        _write_json(path, raw)
        _CACHE["key"] = None
    return name

def remove_harness(name, cap_path=None, path=None):
    """Remove an added harness and its capability-map row. The original four stay."""
    name = _check_name(name)
    if name in _KEPT:
        raise ValueError("that harness stays")
    path = path or config_path()
    cap_path = _cap_path(cap_path)
    with _WRITE:
        raw = _load_raw(path)
        block_map = raw.get("harnesses")
        if not isinstance(block_map, dict) or name not in block_map:
            raise ValueError("no harness %s" % name)
        block_map.pop(name, None)
        raw["harnesses"] = block_map
        _write_json(path, raw)
        _CACHE["key"] = None
        _drop_capability(name, cap_path)
    return name

# ---------- where each harness CLI runs: local, or over ssh on a role-named host ----------
def run_host(h):
    """harnesses.<h>.run_host: {"mode": "local"} (default) or
    {"mode": "ssh", "host": "<role-host>", "ssh_opts": [...], "remote_cwd": "<dir on that host>"}."""
    r = harness(h).get("run_host") or {"mode": "local"}
    if r.get("mode", "local") not in ("local", "ssh"): raise ValueError(f"{h}: run_host.mode must be local or ssh")
    if r.get("mode") == "ssh" and not r.get("host"): raise ValueError(f"{h}: run_host.mode ssh needs host")
    return dict(r, mode=r.get("mode", "local"))

def is_remote(h): return run_host(h)["mode"] == "ssh"

def ssh_bin():
    import shutil
    b = os.path.expanduser(setting("ssh", "bin", "ssh") or "ssh")
    return b if os.path.isabs(b) else (shutil.which(b) or b)

def wrap(h, argv, tty=False):
    """Local: argv unchanged. ssh: [ssh, *opts, (-t), host, '--', '<quoted remote command>'].
    The remote command is the same argv, shell-quoted, run in run_host.remote_cwd when set. Pure."""
    import shlex
    r = run_host(h)
    if r["mode"] == "local" or argv is None: return argv
    q = lambda a: "~/" + shlex.quote(a[2:]) if a.startswith("~/") else shlex.quote(a)  # let the remote shell expand ~
    cmd = " ".join(q(a) for a in argv)
    if r.get("remote_cwd"): cmd = f"cd {q(r['remote_cwd'])} && {cmd}"
    return [ssh_bin(), *(r.get("ssh_opts") or []), *(["-t"] if tty else []), r["host"], "--", cmd]
