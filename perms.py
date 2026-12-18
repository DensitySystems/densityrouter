#!/usr/bin/env python3
"""Permission sets and the key check. Stdlib only.

dispatch, live, and events emit resolve DENSITYROUTER_KEY once and call check.


resolve with no key returns the local set and does not open .env or the network.
auth.mode env reads a 0600 .env. An unknown key is Denied(401). A .env whose
mode is not 0600 is Denied with a code other than 401. auth.mode account-centre
posts the key's sha256 to auth.verify_url and never reads that .env.
"""
import hashlib, hmac, json, os, re, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_ENV = "DENSITYROUTER_CONFIG"
PERMISSIONS_ENV = "DENSITYROUTER_PERMISSIONS"
ENV_PREFIX = "DENSITYROUTER_KEY_"
ACTIONS = (
    "dispatch.dry",
    "dispatch.live",
    "relay",
    "events.emit",
    "ledger.read",
    "status.read",
    "wake",
    "kill",
)
_FORBIDDEN = {"", "*", "all"}
_TOP_FIELDS = {"version", "sets", "account_centre"}
_SET_FIELDS = {"actor", "actions", "harnesses", "repos", "task_types", "live"}
_REPOS = ("DensitySystems/densityrouter", "DensitySystems/densitylabs")
_KEY_ID_RE = re.compile(r"^ask_[0-9a-f]{32}$")
_CACHE_TTL = 60.0
_VERIFY_TIMEOUT = 5
_TOKEN_NAME = "ANVIL_INTERNAL_VERIFY_TOKEN"
_verify_cache = {}


class PermissionsError(ValueError):
    """The permissions file or auth.mode value was refused."""


class Principal:
    """One set after load or resolve. keyed is false only for the no-key local set."""

    def __init__(self, name, body, keyed):
        self.name = name
        self.actor = body["actor"]
        self.actions = tuple(body["actions"])
        self.harnesses = tuple(body["harnesses"])
        self.repos = tuple(body["repos"])
        self.task_types = tuple(body["task_types"])
        self.live = body["live"]
        self.keyed = keyed

    def __repr__(self):
        return "Principal(%s)" % self.name


class Allowed:
    code = None
    reason = None

    def __bool__(self):
        return True

    def __repr__(self):
        return "Allowed()"


class Denied:
    """Denied(401) is an unknown key. Denied(403, reason) is a failed check.

    A .env that is missing or not mode 0600 uses a code other than 401.
    The key and its digest are never stored here.
    """

    def __init__(self, code, reason=None):
        self.code = code
        self.reason = "" if reason is None else reason

    def __bool__(self):
        return False

    def __repr__(self):
        return "Denied(%s, %s)" % (self.code, self.reason)

    def __str__(self):
        return self.reason


def _fail(reason):
    raise PermissionsError("permissions: %s" % reason)


def _builtin_doc():
    return {
        "version": 1,
        "sets": {
            "local": {
                "actor": None,
                "actions": ["dispatch.dry", "ledger.read", "status.read"],
                "harnesses": [],
                "repos": list(_REPOS),
                "task_types": [],
                "live": False,
            },
        },
        "account_centre": {},
    }


def _config_file():
    """Config used only to find the directory beside it. A missing path falls through."""
    env = os.environ.get(CONFIG_ENV)
    if env and os.path.isfile(env):
        return os.path.abspath(env)
    real = os.path.join(HERE, "densityrouter.config")
    if os.path.isfile(real):
        return os.path.abspath(real)
    return None


def _base_dir():
    cfg = _config_file()
    if cfg:
        return os.path.dirname(cfg)
    return HERE


def _string_list(value, known=None):
    if type(value) is not list:
        _fail("list")
    out = []
    for item in value:
        if type(item) is not str:
            _fail("list")
        if item in _FORBIDDEN:
            _fail("forbidden value")
        if known is not None and item not in known:
            _fail("unknown action")
        out.append(item)
    return out


def _validate(doc):
    if type(doc) is not dict:
        _fail("document")
    for key in doc:
        if key not in _TOP_FIELDS:
            _fail("unknown field")
    version = doc.get("version")
    if type(version) is not int or version != 1:
        _fail("version")
    centre = doc.get("account_centre", None)
    if "account_centre" not in doc or type(centre) is not dict:
        _fail("account_centre")
    sets = doc.get("sets")
    if type(sets) is not dict:
        _fail("sets")
    normalized = {}
    for name, body in sets.items():
        if type(name) is not str or name in _FORBIDDEN:
            _fail("forbidden value")
        if type(body) is not dict:
            _fail("set")
        for key in body:
            if key not in _SET_FIELDS:
                _fail("unknown field")
        for key in _SET_FIELDS:
            if key not in body:
                _fail("missing field")
        actor = body["actor"]
        if actor is None:
            pass
        elif type(actor) is str:
            if actor in _FORBIDDEN:
                _fail("forbidden value")
        else:
            _fail("actor")
        live = body["live"]
        if type(live) is not bool:
            _fail("live")
        normalized[name] = {
            "actor": actor,
            "actions": _string_list(body["actions"], ACTIONS),
            "harnesses": _string_list(body["harnesses"]),
            "repos": _string_list(body["repos"]),
            "task_types": _string_list(body["task_types"]),
            "live": live,
        }
    return {"version": 1, "sets": normalized, "account_centre": _account_map(centre, normalized)}


def load_sets(path=None):
    """Read permissions.json. A missing file is the built-in local set, not an error."""
    if path:
        chosen = path
    else:
        chosen = os.environ.get(PERMISSIONS_ENV) or ""
        if not chosen:
            chosen = os.path.join(_base_dir(), "permissions.json")
    if not os.path.isfile(chosen):
        return _builtin_doc()
    try:
        with open(chosen, encoding="utf-8") as fh:
            doc = json.load(fh)
    except json.JSONDecodeError:
        raise PermissionsError("permissions: invalid json") from None
    except OSError:
        raise PermissionsError("permissions: unreadable") from None
    return _validate(doc)


def _local_body(doc):
    found = doc["sets"].get("local")
    if found is not None:
        return found
    return _builtin_doc()["sets"]["local"]


def _account_map(centre, sets):
    """ask_<32 lowercase hex> to an existing set name. Any other shape is a load error."""
    mapped = {}
    for key, value in centre.items():
        if type(key) is not str or _KEY_ID_RE.fullmatch(key) is None:
            _fail("account_centre")
        if type(value) is not str or value not in sets:
            _fail("account_centre")
        mapped[key] = value
    return mapped


def _auth_block():
    """auth.mode and auth.verify_url. Missing auth or mode defaults to env."""
    path = _config_file()
    if path is None:
        return {"mode": "env", "verify_url": ""}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        raise PermissionsError("permissions: config") from None
    if type(data) is not dict:
        _fail("config")
    auth = data.get("auth")
    if auth is None:
        return {"mode": "env", "verify_url": ""}
    if type(auth) is not dict:
        _fail("auth.mode")
    mode = auth.get("mode", "env")
    if mode is None or mode == "":
        mode = "env"
    if type(mode) is not str:
        _fail("auth.mode")
    url = auth.get("verify_url", "")
    if url is None:
        url = ""
    if type(url) is not str:
        _fail("auth.verify_url")
    return {"mode": mode, "verify_url": url.strip()}


def _auth_mode():
    """auth.mode from the config file. Missing auth or mode defaults to env."""
    return _auth_block()["mode"]


def _parse_env(text):
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not name.startswith(ENV_PREFIX):
            continue
        set_name = name[len(ENV_PREFIX):].lower().replace("_", "-")
        value = value.strip()
        if set_name in _FORBIDDEN or not value:
            continue
        rows.append((set_name, value))
    return rows


def _resolve_env(key, doc):
    path = os.path.join(_base_dir(), ".env")
    if not os.path.isfile(path):
        return Denied(None, "env_missing")
    if (os.stat(path).st_mode & 0o777) != 0o600:
        return Denied(None, "env_mode")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return Denied(None, "env_unreadable")
    presented = hashlib.sha256(key.encode("utf-8")).digest()
    matched = None
    for name, value in _parse_env(text):
        digest = hashlib.sha256(value.encode("utf-8")).digest()
        if matched is None and hmac.compare_digest(presented, digest):
            matched = name
    body = doc["sets"].get(matched) if matched else None
    if body is None:
        return Denied(401, "unknown_key")
    return Principal(matched, body, keyed=True)


def _named_value(text, wanted):
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() != wanted:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        return value
    return None


def _lab_token():
    """ANVIL_INTERNAL_VERIFY_TOKEN from ~/.config/lab-mcp/env, only when it is mode 0600."""
    path = os.path.expanduser("~/.config/lab-mcp/env")
    if not os.path.isfile(path):
        return None
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        return None
    if mode != 0o600:
        return None
    try:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
    except OSError:
        return None
    value = _named_value(text, _TOKEN_NAME)
    if type(value) is not str or len(value) < 32:
        return None
    return value


def _runtime_token():
    """Process env when it is already set and long enough. Otherwise the 0600 lab file."""
    raw = os.environ.get(_TOKEN_NAME)
    if type(raw) is str and len(raw.strip()) >= 32:
        return raw.strip()
    return _lab_token()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


def _post_verify(url, token, digest):
    """POST the hash. Returns (status, body) or (None, b'') when verify cannot be reached."""
    payload = {"keyHash": digest, "service": "router"}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        resp = opener.open(req, timeout=_VERIFY_TIMEOUT)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(8192)
        except Exception:
            raw = b""
        finally:
            exc.close()
        return exc.code, raw
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, b""
    if resp is None:
        return 302, b""
    try:
        return resp.status, resp.read(8192)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, b""
    finally:
        resp.close()


def _from_verify(status, raw, doc):
    if status is None or status == 429 or status >= 500 or (status >= 300 and status < 400):
        return Denied(503, "verify_unavailable")
    if status == 401:
        return Denied(401, "unauthorized")
    if status != 200:
        if status == 403:
            return Denied(403, "scope")
        return Denied(503, "verify_unavailable")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return Denied(503, "verify_unavailable")
    if type(body) is not dict or body.get("valid") is not True:
        return Denied(401, "unauthorized")
    services = body.get("services")
    if type(services) is not list or "router" not in services:
        return Denied(403, "scope")
    key_obj = body.get("key")
    key_id = key_obj.get("id") if type(key_obj) is dict else None
    if type(key_id) is not str:
        return Denied(403, "unmapped")
    set_name = doc["account_centre"].get(key_id)
    found = doc["sets"].get(set_name) if type(set_name) is str else None
    if found is None:
        return Denied(403, "unmapped")
    return Principal(set_name, found, keyed=True)


def _account_centre_fetch(digest, doc, settings):
    url = settings["verify_url"]
    if not url:
        return Denied(503, "verify_unavailable")
    token = _runtime_token()
    if not token:
        return Denied(503, "verify_unavailable")
    status, raw = _post_verify(url, token, digest)
    return _from_verify(status, raw, doc)


def _resolve_account_centre(key, doc, settings):
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    now = time.monotonic()
    hit = _verify_cache.get(digest)
    if hit is not None and now - hit[0] < _CACHE_TTL:
        return hit[1]
    result = _account_centre_fetch(digest, doc, settings)
    _verify_cache[digest] = (time.monotonic(), result)
    return result


def resolve(key=None):
    """Return a Principal, or Denied. No key skips .env and the network and returns set local.

    With a key, auth.mode selects the source. account-centre never falls back to .env.
    """
    if key is None or key == "":
        return Principal("local", _local_body(load_sets()), keyed=False)
    if type(key) is not str:
        return Denied(401, "unknown_key")
    doc = load_sets()
    settings = _auth_block()
    mode = settings["mode"]
    if mode == "env":
        return _resolve_env(key, doc)
    if mode == "account-centre":
        return _resolve_account_centre(key, doc, settings)
    _fail("auth.mode")


def check(principal, action, harness=None, repo=None, task_type=None, actor=None):
    """Allowed, or Denied(403, reason). Empty harness or repo lists allow none.

    An empty task_types list allows any task type. dispatch.live also needs
    live true. A keyed caller whose actor is set, and who passes a different
    actor, is actor_mismatch. A null set actor keeps the caller's actor.
    """
    if type(principal) is not Principal:
        return Denied(403, "principal")
    if (
        actor is not None
        and principal.keyed
        and principal.actor is not None
        and actor != principal.actor
    ):
        return Denied(403, "actor_mismatch")
    if action not in principal.actions:
        return Denied(403, "action")
    if action == "dispatch.live" and principal.live is not True:
        return Denied(403, "live")
    if harness is not None and harness not in principal.harnesses:
        return Denied(403, "harness")
    if repo is not None and repo not in principal.repos:
        return Denied(403, "repo")
    if task_type is not None and len(principal.task_types) > 0 and task_type not in principal.task_types:
        return Denied(403, "task_type")
    return Allowed()
