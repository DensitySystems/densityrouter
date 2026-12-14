#!/usr/bin/env python3
"""Permission sets and the key check. Stdlib only. Not wired into the router.

resolve with no key returns the local set and does not open .env. A .env whose
mode is not 0600 is Denied with a code other than 401. An unknown key is
Denied(401). auth.mode "account-centre" is left for Router perms 4.
"""
import hashlib, hmac, json, os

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
    if "account_centre" not in doc or type(centre) is not dict or len(centre) != 0:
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
    return {"version": 1, "sets": normalized, "account_centre": {}}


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


def _auth_mode():
    """auth.mode from the config file. Missing auth or mode defaults to env."""
    path = _config_file()
    if path is None:
        return "env"
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        raise PermissionsError("permissions: config") from None
    if type(data) is not dict:
        _fail("config")
    auth = data.get("auth")
    if auth is None:
        return "env"
    if type(auth) is not dict:
        _fail("auth.mode")
    mode = auth.get("mode", "env")
    if mode is None or mode == "":
        return "env"
    if type(mode) is not str:
        _fail("auth.mode")
    return mode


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


def resolve(key=None):
    """Return a Principal, or Denied. No key skips .env and returns set local.

    With a key, auth.mode selects the source. Only env is implemented.
    """
    if key is None or key == "":
        return Principal("local", _local_body(load_sets()), keyed=False)
    if type(key) is not str:
        return Denied(401, "unknown_key")
    doc = load_sets()
    mode = _auth_mode()
    if mode == "env":
        return _resolve_env(key, doc)
    if mode == "account-centre":
        # Router perms 4 implements this branch. Callers stay on resolve(key).
        raise NotImplementedError("auth.mode account-centre is not implemented")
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
