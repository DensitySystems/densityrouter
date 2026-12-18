"""Permission gate on dispatch, live, and events emit. Temp state and temp keys only.
Run: python3 -m unittest tests.test_perm_gate
"""
import hashlib, json, os, shutil, stat, subprocess, sys, tempfile, unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "test.config")
EXAMPLE = os.path.join(ROOT, "permissions.example.json")
os.environ.setdefault("DENSITYROUTER_CONFIG", FIXTURE)
os.environ.setdefault("DENSITYROUTER_DEFAULTS", os.path.join(ROOT, "densityrouter.defaults.json"))

DUET_KEY = "duet-gate-key"
GROKBOT_KEY = "grokbot-gate-key"
LISTENER_KEY = "listener-gate-key"


def _rows(state):
    directory = os.path.join(state, "events")
    found = []
    if not os.path.isdir(directory):
        return found
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(directory, name), encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    found.append(json.loads(line))
    return found


def _tree_text(state):
    parts = []
    for dirpath, _dirs, files in os.walk(state):
        for name in files:
            path = os.path.join(dirpath, name)
            try:
                with open(path, encoding="utf-8") as handle:
                    parts.append(handle.read())
            except (OSError, UnicodeError):
                continue
    return "\n".join(parts)


class PermGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.state)
        self.config = os.path.join(self.tmp, "densityrouter.config")
        shutil.copy(FIXTURE, self.config)
        with open(EXAMPLE, encoding="utf-8") as handle:
            doc = json.load(handle)
        self.perms = os.path.join(self.tmp, "permissions.json")
        with open(self.perms, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
        self.env_file = os.path.join(self.tmp, ".env")
        fd = os.open(self.env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("DENSITYROUTER_KEY_DUET=%s\n" % DUET_KEY)
            handle.write("DENSITYROUTER_KEY_GROKBOT=%s\n" % GROKBOT_KEY)
            handle.write("DENSITYROUTER_KEY_LISTENER=%s\n" % LISTENER_KEY)
        os.chmod(self.env_file, 0o600)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _base_env(self):
        env = os.environ.copy()
        for name in ("DENSITYROUTER_KEY", "DENSITYROUTER_ACTOR", "DISPATCH_LIVE"):
            env.pop(name, None)
        env["DENSITYROUTER_CONFIG"] = self.config
        env["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
        env["DENSITYROUTER_PERMISSIONS"] = self.perms
        env["DISPATCH_STATE"] = self.state
        env["DISPATCH_KILL"] = os.path.join(self.tmp, "no-kill")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _packet(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        ledger = os.path.join(self.tmp, "ledger.md")
        runs = os.path.join(self.tmp, "RUNS.tsv")
        with open(ledger, "w", encoding="utf-8") as handle:
            handle.write("| 1 | GO | %s %s |\n" % (name, sha))
        with open(runs, "w", encoding="utf-8") as handle:
            handle.write("x\t%s\n" % path)
        return path, ledger, runs

    def _run(self, script, args, env):
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, script), *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_sources_call_perms_check(self):
        for name in ("dispatcher.py", "live.py", "events.py"):
            with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("perms.check", text, name)

    def test_hello_dry_run_without_key_or_file(self):
        env = os.environ.copy()
        for name in ("DENSITYROUTER_KEY", "DENSITYROUTER_ACTOR", "DISPATCH_LIVE"):
            env.pop(name, None)
        env["DENSITYROUTER_CONFIG"] = os.path.join(ROOT, "densityrouter.config")
        env["DENSITYROUTER_DEFAULTS"] = os.path.join(ROOT, "densityrouter.defaults.json")
        env["DENSITYROUTER_PERMISSIONS"] = os.path.join(self.tmp, "missing-permissions.json")
        env["DISPATCH_STATE"] = self.state
        env["DISPATCH_KILL"] = os.path.join(self.tmp, "no-kill")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = self._run(
            "dispatcher.py",
            ["dispatch", "packets/PACKET-hello.md", "--dry-run"],
            env,
        )
        self.assertEqual(result.returncode, 0, result.stdout[-500:])
        self.assertIn("WOULD DISPATCH (dry-run, nothing sent)", result.stdout)
        self.assertNotIn("perm_denied", result.stdout)

    def test_duet_live_is_one_block(self):
        path, ledger, runs = self._packet(
            "PACKET-DUET.md",
            "Objective: Read-only research summary.\nRepo: DensitySystems/densityrouter\nRun: duet-live\n",
        )
        env = self._base_env()
        env["DENSITYROUTER_KEY"] = DUET_KEY
        result = self._run(
            "live.py",
            [path, "--ledger", ledger, "--runs", runs],
            env,
        )
        self.assertEqual(result.returncode, 2, result.stdout[-800:])
        self.assertIn("perm_denied:", result.stdout)
        self.assertFalse(DUET_KEY in result.stdout)
        self.assertFalse(DUET_KEY in result.stderr)
        rows = _rows(self.state)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "block")
        self.assertEqual(rows[0]["actor"], "duet")
        self.assertTrue(rows[0]["status"].startswith("perm_denied:"))
        self.assertFalse(DUET_KEY in _tree_text(self.state))

    def test_grokbot_actor_mismatch(self):
        path, ledger, runs = self._packet(
            "PACKET-MISMATCH.md",
            "Objective: Read-only research summary.\nRepo: DensitySystems/densityrouter\nRun: mismatch\n",
        )
        env = self._base_env()
        env["DENSITYROUTER_KEY"] = GROKBOT_KEY
        result = self._run(
            "live.py",
            [path, "--ledger", ledger, "--runs", runs, "--actor", "jonathan"],
            env,
        )
        self.assertEqual(result.returncode, 2, result.stdout[-800:])
        self.assertIn("perm_denied:actor_mismatch", result.stdout)
        rows = _rows(self.state)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor"], "grokbot")
        self.assertEqual(rows[0]["status"], "perm_denied:actor_mismatch")
        self.assertFalse(GROKBOT_KEY in result.stdout + result.stderr + _tree_text(self.state))

    def test_grokbot_grok_build_passes(self):
        path, ledger, runs = self._packet(
            "PACKET-GROK.md",
            "Objective: Read-only research summary.\nRepo: DensitySystems/densityrouter\n"
            "Harness: grok-build\nRun: grok-pass\n",
        )
        env = self._base_env()
        env["DENSITYROUTER_KEY"] = GROKBOT_KEY
        result = self._run(
            "live.py",
            [path, "--ledger", ledger, "--runs", runs, "--harness", "grok-build"],
            env,
        )
        self.assertNotIn("perm_denied", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout[-800:])
        self.assertIn("WOULD DISPATCH (dry-run, nothing sent)", result.stdout)
        self.assertFalse(GROKBOT_KEY in result.stdout + result.stderr + _tree_text(self.state))

    def test_events_verify_exits_0(self):
        env = self._base_env()
        env.pop("DENSITYROUTER_PERMISSIONS", None)
        result = self._run("events.py", ["verify"], env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_router_key_exports_one_set(self):
        script = os.path.join(ROOT, "ops", "router-key.sh")
        code = (
            "import os, sys\n"
            "key = os.environ.get('DENSITYROUTER_KEY', '')\n"
            "sys.stdout.write('yes\\n' if len(key) >= 8 else 'no\\n')\n"
            "names = [name for name in os.environ if name.startswith('DENSITYROUTER_KEY_')]\n"
            "sys.exit(0 if not names else 3)\n"
        )
        env = os.environ.copy()
        env["ROUTER_KEY_FILE"] = self.env_file
        env["DENSITYROUTER_KEY_OPERATOR"] = "operator-should-drop"
        result = subprocess.run(
            [script, "listener", sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "yes\n")
        self.assertFalse(LISTENER_KEY in result.stdout)
        self.assertFalse(LISTENER_KEY in result.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(self.env_file).st_mode), 0o600)
