"""Permission sets: load, .env keys, and check. Stdlib unittest. No network."""
import hashlib, json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import perms

EXAMPLE = os.path.join(ROOT, "permissions.example.json")
REPOS = ["DensitySystems/densityrouter", "DensitySystems/densitylabs"]


class PermsTests(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = tempfile.mkdtemp()
        self.config = os.path.join(self.tmp, "densityrouter.config")
        with open(self.config, "w", encoding="utf-8") as fh:
            fh.write("{}\n")
        os.environ["DENSITYROUTER_CONFIG"] = self.config
        os.environ.pop("DENSITYROUTER_PERMISSIONS", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _doc(self, **overrides):
        body = {
            "actor": "duet",
            "actions": ["status.read", "ledger.read"],
            "harnesses": ["grok-build"],
            "repos": ["DensitySystems/densityrouter"],
            "task_types": ["research"],
            "live": False,
        }
        body.update(overrides)
        return {"version": 1, "sets": {"duet": body}, "account_centre": {}}

    def _write_perms(self, doc):
        path = os.path.join(self.tmp, "permissions.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return path

    def _write_env(self, text, mode):
        path = os.path.join(self.tmp, ".env")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(path, mode)
        return path

    def _keyed(self, set_name, secret):
        os.environ["DENSITYROUTER_PERMISSIONS"] = EXAMPLE
        token = set_name.upper().replace("-", "_")
        self._write_env("DENSITYROUTER_KEY_%s=%s\n" % (token, secret), 0o600)
        got = perms.resolve(secret)
        self.assertIsInstance(got, perms.Principal)
        self.assertEqual(got.name, set_name)
        self.assertTrue(got.keyed)
        return got

    def test_actions_constant(self):
        self.assertEqual(perms.ACTIONS, (
            "dispatch.dry",
            "dispatch.live",
            "relay",
            "events.emit",
            "ledger.read",
            "status.read",
            "wake",
            "kill",
        ))

    def test_missing_file_is_local_dry_run_and_reads(self):
        missing = os.path.join(self.tmp, "missing-permissions.json")
        doc = perms.load_sets(missing)
        self.assertEqual(list(doc["sets"]), ["local"])
        local = doc["sets"]["local"]
        self.assertEqual(local["actions"], ["dispatch.dry", "ledger.read", "status.read"])
        self.assertIsNone(local["actor"])
        self.assertFalse(local["live"])
        self.assertEqual(local["harnesses"], [])
        self.assertEqual(local["repos"], REPOS)
        self.assertEqual(local["task_types"], [])
        self._write_env("DENSITYROUTER_KEY_OPERATOR=operator-test-key\n", 0o644)
        principal = perms.resolve(None)
        self.assertIsInstance(principal, perms.Principal)
        self.assertEqual(principal.name, "local")
        self.assertFalse(principal.keyed)
        for action in ("dispatch.dry", "ledger.read", "status.read"):
            self.assertIsInstance(perms.check(principal, action), perms.Allowed)
        for action in ("dispatch.live", "relay", "events.emit", "wake", "kill"):
            denied = perms.check(principal, action)
            self.assertIsInstance(denied, perms.Denied)
            self.assertEqual(denied.code, 403)

    def test_wildcard_all_empty_and_unknown_action_refused(self):
        cases = [
            self._doc(actions=["*"]),
            self._doc(actions=["all"]),
            self._doc(actions=[""]),
            self._doc(harnesses=["*"]),
            self._doc(repos=["all"]),
            self._doc(task_types=[""]),
            self._doc(actor=""),
            self._doc(actions=["dispatch.nope"]),
        ]
        for doc in cases:
            path = self._write_perms(doc)
            with self.assertRaises(perms.PermissionsError):
                perms.load_sets(path)

    def test_unknown_field_refused(self):
        top = self._doc()
        top["note"] = "nope"
        inside = self._doc()
        inside["sets"]["duet"]["note"] = "nope"
        for doc in (top, inside):
            path = self._write_perms(doc)
            with self.assertRaises(perms.PermissionsError):
                perms.load_sets(path)

    def test_version_live_and_account_centre_refused(self):
        bad_version = self._doc()
        bad_version["version"] = 2
        bad_bool = self._doc()
        bad_bool["version"] = True
        bad_centre = self._doc()
        bad_centre["account_centre"] = {"later": True}
        cases = (
            bad_version,
            bad_bool,
            self._doc(live=1),
            self._doc(live="true"),
            bad_centre,
        )
        for doc in cases:
            path = self._write_perms(doc)
            with self.assertRaises(perms.PermissionsError):
                perms.load_sets(path)

    def test_example_file(self):
        doc = perms.load_sets(EXAMPLE)
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["account_centre"], {})
        sets = doc["sets"]
        self.assertEqual(list(sets), [
            "operator", "duet", "grokbot", "grok-build", "cursor", "claude-code", "local",
        ])
        self.assertEqual(list(sets["operator"]["actions"]), list(perms.ACTIONS))
        self.assertTrue(sets["operator"]["live"])
        self.assertEqual(sets["operator"]["actor"], "jonathan")
        self.assertEqual(sets["operator"]["harnesses"], [
            "grok-build", "cursor", "agy-gemini", "grokbot", "claude-code",
        ])
        self.assertNotIn("dispatch.live", sets["duet"]["actions"])
        self.assertFalse(sets["duet"]["live"])
        self.assertEqual(sets["duet"]["actor"], "duet")
        self.assertEqual(sets["duet"]["harnesses"], [])
        self.assertEqual(sets["grokbot"]["actor"], "grokbot")
        self.assertEqual(sets["grokbot"]["harnesses"], ["grok-build"])
        self.assertEqual(sets["grokbot"]["task_types"], ["browser", "research", "refactor"])
        self.assertTrue(sets["grokbot"]["live"])
        self.assertNotIn("code_edit", sets["grokbot"]["task_types"])
        for name in ("grok-build", "cursor", "claude-code"):
            self.assertEqual(sets[name]["actor"], name)
            self.assertEqual(sets[name]["actions"], ["events.emit", "ledger.read", "status.read"])
            self.assertEqual(sets[name]["harnesses"], [])
            self.assertEqual(sets[name]["repos"], [])
            self.assertEqual(sets[name]["task_types"], [])
            self.assertFalse(sets[name]["live"])
        self.assertIsNone(sets["local"]["actor"])
        self.assertFalse(sets["local"]["live"])
        self.assertEqual(sets["local"]["actions"], ["dispatch.dry", "ledger.read", "status.read"])
        for name in ("operator", "duet", "grokbot", "local"):
            self.assertEqual(sets[name]["repos"], REPOS)

    def test_env_key_resolves_to_its_set(self):
        os.environ["DENSITYROUTER_PERMISSIONS"] = EXAMPLE
        self._write_env(
            "# DENSITYROUTER_KEY_OPERATOR=commented-operator-key\n"
            "DENSITYROUTER_KEY_OPERATOR=operator-test-key\n"
            "DENSITYROUTER_KEY_GROKBOT=grokbot-test-key\n",
            0o600,
        )
        got = perms.resolve("grokbot-test-key")
        self.assertIsInstance(got, perms.Principal)
        self.assertEqual(got.name, "grokbot")
        self.assertTrue(got.keyed)
        self.assertEqual(got.actor, "grokbot")
        commented = perms.resolve("commented-operator-key")
        self.assertIsInstance(commented, perms.Denied)
        self.assertEqual(commented.code, 401)

    def test_wrong_key_is_401(self):
        os.environ["DENSITYROUTER_PERMISSIONS"] = EXAMPLE
        secret = "grokbot-test-key"
        wrong = "not-the-grokbot-key"
        self._write_env("DENSITYROUTER_KEY_GROKBOT=%s\n" % secret, 0o600)
        got = perms.resolve(wrong)
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 401)
        digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()
        text = "%s %s" % (got, repr(got))
        self.assertNotIn(secret, text)
        self.assertNotIn(wrong, text)
        self.assertNotIn(digest, text)

    def test_env_mode_0644_refused(self):
        os.environ["DENSITYROUTER_PERMISSIONS"] = EXAMPLE
        secret = "grokbot-test-key"
        path = self._write_env("DENSITYROUTER_KEY_GROKBOT=%s\n" % secret, 0o644)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o644)
        got = perms.resolve(secret)
        self.assertIsInstance(got, perms.Denied)
        self.assertNotEqual(got.code, 401)
        self.assertEqual(got.reason, "env_mode")
        self.assertNotIn(secret, repr(got))

    def test_duet_dispatch_live_is_403(self):
        principal = self._keyed("duet", "duet-test-key")
        got = perms.check(principal, "dispatch.live", actor="duet")
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 403)
        self.assertIsInstance(perms.check(principal, "dispatch.dry", actor="duet"), perms.Allowed)

    def test_grokbot_harness_cursor_is_403(self):
        principal = self._keyed("grokbot", "grokbot-test-key")
        got = perms.check(principal, "dispatch.dry", harness="cursor", actor="grokbot")
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 403)
        ok = perms.check(
            principal, "dispatch.live", harness="grok-build",
            repo="DensitySystems/densityrouter", task_type="browser", actor="grokbot",
        )
        self.assertIsInstance(ok, perms.Allowed)

    def test_grokbot_task_type_code_edit_is_403(self):
        principal = self._keyed("grokbot", "grokbot-test-key")
        got = perms.check(principal, "dispatch.dry", task_type="code_edit", actor="grokbot")
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 403)
        self.assertIsInstance(
            perms.check(principal, "dispatch.dry", task_type="refactor", actor="grokbot"),
            perms.Allowed,
        )

    def test_keyed_grokbot_actor_mismatch(self):
        principal = self._keyed("grokbot", "grokbot-test-key")
        got = perms.check(principal, "status.read", actor="jonathan")
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 403)
        self.assertEqual(got.reason, "actor_mismatch")
        self.assertIsInstance(perms.check(principal, "status.read", actor="grokbot"), perms.Allowed)

    def test_local_keeps_caller_actor(self):
        principal = perms.resolve(None)
        self.assertEqual(principal.name, "local")
        self.assertIsNone(principal.actor)
        self.assertFalse(principal.keyed)
        for caller in ("jonathan", "duet", "grokbot"):
            got = perms.check(principal, "dispatch.dry", actor=caller)
            self.assertIsInstance(got, perms.Allowed)

    def test_empty_task_types_allows_any(self):
        principal = perms.resolve(None)
        self.assertEqual(principal.task_types, ())
        for task in ("code_edit", "browser", "research", "refactor", "other"):
            got = perms.check(principal, "status.read", task_type=task)
            self.assertIsInstance(got, perms.Allowed)

    def test_repo_not_in_list_rejected(self):
        principal = perms.resolve(None)
        bad = perms.check(principal, "dispatch.dry", repo="Other/repo")
        self.assertIsInstance(bad, perms.Denied)
        self.assertEqual(bad.code, 403)
        self.assertEqual(bad.reason, "repo")
        for repo in REPOS:
            self.assertIsInstance(perms.check(principal, "dispatch.dry", repo=repo), perms.Allowed)

    def test_dispatch_live_requires_live_true(self):
        os.environ["DENSITYROUTER_PERMISSIONS"] = self._write_perms(
            self._doc(actions=["dispatch.live", "dispatch.dry"], live=False, actor="duet")
        )
        self._write_env("DENSITYROUTER_KEY_DUET=duet-test-key\n", 0o600)
        principal = perms.resolve("duet-test-key")
        self.assertIsInstance(principal, perms.Principal)
        denied = perms.check(principal, "dispatch.live", actor="duet")
        self.assertIsInstance(denied, perms.Denied)
        self.assertEqual(denied.code, 403)
        self.assertEqual(denied.reason, "live")
        self.assertIsInstance(perms.check(principal, "dispatch.dry", actor="duet"), perms.Allowed)

    def test_auth_mode_defaults_to_env(self):
        with open(self.config, encoding="utf-8") as fh:
            self.assertNotIn("auth", json.load(fh))
        os.environ["DENSITYROUTER_PERMISSIONS"] = EXAMPLE
        self._write_env("DENSITYROUTER_KEY_CURSOR=cursor-test-key\n", 0o600)
        got = perms.resolve("cursor-test-key")
        self.assertIsInstance(got, perms.Principal)
        self.assertEqual(got.name, "cursor")
        self.assertTrue(got.keyed)

    def test_account_centre_missing_url_ignores_env(self):
        perms._verify_cache.clear()
        with open(self.config, "w", encoding="utf-8") as fh:
            json.dump({"auth": {"mode": "account-centre"}}, fh)
        secret = "duet-test-key"
        self._write_env("DENSITYROUTER_KEY_DUET=%s\n" % secret, 0o600)
        real_open = open

        def guard(path, *args, **kwargs):
            name = path if type(path) is str else ""
            if name.endswith("/lab-mcp/env"):
                raise AssertionError("opened lab env")
            return real_open(path, *args, **kwargs)

        local = perms.resolve(None)
        self.assertEqual(local.name, "local")
        self.assertFalse(local.keyed)
        import builtins
        builtins.open = guard
        try:
            got = perms.resolve(secret)
        finally:
            builtins.open = real_open
        self.assertIsInstance(got, perms.Denied)
        self.assertEqual(got.code, 503)
        self.assertEqual(got.reason, "verify_unavailable")
        self.assertNotIsInstance(got, perms.Principal)
        text = "%s %s" % (got, repr(got))
        self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
