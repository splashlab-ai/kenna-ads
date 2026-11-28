import io
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kenna.desktop_auth import DesktopAuth, TokenStore, connect_interactive, connect_dialog

SKILL_ENTRY = Path(__file__).resolve().parents[1] / "skills" / "launch-meta-ads" / "scripts" / "kenna_agent.py"


class DesktopAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = {}
        self.now = 1234567
        self.auth = DesktopAuth(self.temp.name, env=self.env, clock=lambda: self.now)
        self.auth.store.keychain = False

    def test_credential_lifecycle_and_receipt_secrecy(self):
        self.assertFalse(self.auth.status()["connected"])
        self.auth.store.write({"token":"test-owned-credential", "expires": self.now + 20})
        self.assertEqual("test-owned-credential", self.auth.token())
        status = self.auth.status()
        self.assertTrue(status["connected"])
        self.assertNotIn("test-owned-credential", json.dumps(status))
        self.assertEqual(0o600, self.auth.store.file.stat().st_mode & 0o777)
        self.assertEqual(0o700, self.auth.store.directory.stat().st_mode & 0o777)
        self.now += 21
        self.assertFalse(self.auth.status()["connected"])

    def test_invalidating_env_and_replacing_for_running_process(self):
        self.env["KENNA_META_ACCESS_TOKEN"] = "invalid-env-credential"
        self.auth.invalidate("invalid-env-credential")
        self.assertFalse(self.auth.status()["connected"])
        self.auth.store.write({"token":"changed-from-another-process", "expires":None})
        self.assertEqual("changed-from-another-process", self.auth.token())
        self.auth.invalidate()
        self.assertFalse(self.auth.status()["connected"])
        self.env["KENNA_META_ACCESS_TOKEN"] = "new-credential"
        self.assertEqual("new-credential", self.auth.token())
        self.auth.invalidate("rejected-other-process")
        self.assertEqual("new-credential", self.auth.token())

    def test_permissions(self):
        self.auth.store.write({"token":"credentials", "expires":None})
        self.auth.store.file.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "access"):
            self.auth.token()

    def test_status_uses_only_local_token_configuration(self):
        self.env.update({"KENNA_META_APP_SECRET": "unused-private-secret",
                         "KENNA_META_DESKTOP_REDIRECT_URI": "https://example.org/meta/callback"})
        status = self.auth.status(start_login=True)
        self.assertFalse(status["connected"])
        self.assertNotIn("authorization_url", status)
        self.assertNotIn("unused-private-secret", json.dumps(status))
        self.assertEqual(["python3", str(SKILL_ENTRY), "connect-meta", "--token"], shlex.split(status["local_command"]))
        self.assertIn("existing Meta token", status["next_step"])

    def test_locked_credential_store_returns_operator_instruction(self):
        with patch.object(self.auth.store, "read", side_effect=ValueError("Unlock the macOS login keychain.")):
            status = self.auth.status(start_login=True)
        self.assertFalse(status["connected"])
        self.assertIn("keychain", status["configuration_detail"])
        self.assertEqual(["python3", str(SKILL_ENTRY), "connect-meta", "--token"], shlex.split(status["local_command"]))

    def test_terminal_token_input_requires_interactive_owner(self):
        with patch("kenna.desktop_auth.sys.stdin.isatty", return_value=False), self.assertRaisesRegex(ValueError, "interactive"):
            connect_interactive(self.temp.name, token_only=True)
        with (patch("kenna.desktop_auth.sys.stdin.isatty", return_value=True),
              patch("kenna.desktop_auth.DesktopAuth", return_value=self.auth),
              patch("kenna.desktop_auth.getpass.getpass", return_value="private-token-for-test")):
            status = connect_interactive(self.temp.name, token_only=True)
        self.assertTrue(status["connected"])
        self.assertNotIn("private-token-for-test", json.dumps(status))

    def test_default_connect_prompts_for_token_without_oauth_setup(self):
        with (patch("kenna.desktop_auth.sys.stdin.isatty", return_value=True),
              patch("kenna.desktop_auth.DesktopAuth", return_value=self.auth),
              patch("kenna.desktop_auth.getpass.getpass", return_value="local-token") as prompt):
            status = connect_interactive(self.temp.name)
        self.assertTrue(status["connected"])
        prompt.assert_called_once()
        self.assertEqual("local-token", self.auth.token())
        self.assertNotIn("local-token", json.dumps(status))

    def test_macos_dialog_stores_only_the_token_and_never_returns_it(self):
        token = "fake-dialog-token"
        with (patch("kenna.desktop_auth.sys.platform", "darwin"),
              patch("kenna.desktop_auth.DesktopAuth", return_value=self.auth),
              patch("kenna.desktop_auth.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, token.encode(), b"")) as call):
            status = connect_dialog(self.temp.name)
        self.assertTrue(status["connected"])
        self.assertNotIn(token, json.dumps(status))
        self.assertNotIn(token, repr(call.call_args))
        self.assertIn("hiddenAnswer: true", call.call_args.args[0][-1])
        self.assertEqual(self.auth.token(), token)

    def test_cancelled_dialog_and_invalid_entry_preserve_saved_token(self):
        self.auth.save_token("old-token")
        with (patch("kenna.desktop_auth.sys.platform", "darwin"),
              patch("kenna.desktop_auth.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 1, b"", b"User canceled. (-128)"))):
            self.assertEqual(connect_dialog(self.temp.name)["status"], "cancelled")
        with self.assertRaisesRegex(ValueError, "single string"):
            self.auth.save_token("bad value")
        self.assertEqual(self.auth.token(), "old-token")

    def test_distinct_environment_credential_remains_effective_after_save(self):
        self.env["KENNA_META_ACCESS_TOKEN"] = "env-token"
        status = self.auth.save_token("different-token")
        self.assertEqual("env-token", self.auth.token())
        self.assertIn("priority", status["configuration_detail"])
        self.assertNotIn("different-token", json.dumps(status))

    def test_token_stdin_respects_size_and_omits_input_from_output(self):
        from kenna_agent import main
        env={"KENNA_MODE": "meta", "KENNA_STATE_DIR": self.temp.name}
        for data, rc in [(b"x"*8192 + b"\r\n", 0), (b"x"*8193 + b"\r\n", 1),
                         (b"not-a-token with-a-space", 1), (b"bad-\xff", 1)]:
            with self.subTest(length=len(data)):
                with (patch.dict(os.environ, env, clear=True),
                      patch("kenna.desktop_auth.DesktopAuth", return_value=self.auth),
                      patch("sys.stdin", io.TextIOWrapper(io.BytesIO(data))),
                      patch("sys.stdout", io.StringIO()) as out,
                      patch("sys.stderr", io.StringIO()) as err,
                      patch("os.umask")):
                    self.assertEqual(main(["connect-meta","--token-stdin"]), rc)
                    self.assertNotIn("x"*10, out.getvalue() + err.getvalue())
                    self.assertNotIn("not-a-token", out.getvalue() + err.getvalue())
        self.assertEqual(self.auth.token(), "x"*8192)

    def test_keychain_writes_through_stdin(self):
        store = TokenStore(self.temp.name)
        store.keychain = True
        commands = []
        state = {}
        def security(args, payload=None):
            commands.append(args)
            if payload:
                state["item"] = payload.split(b" -w ")[1].splitlines()[0]
            return subprocess.CompletedProcess(args, 0, stdout=state["item"])
        with patch.object(store, "_security", side_effect=security):
            record = {"token":"private-token-for-test", "expires":None}
            store.write(record)
            self.assertEqual(record, store.read())
        self.assertNotIn("private-token-for-test", str(commands))


if __name__ == "__main__":
    unittest.main()
