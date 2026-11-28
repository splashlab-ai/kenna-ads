"""Local Meta credentials shared by the CLI and the optional MCP adapter."""
from __future__ import annotations

import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import stat
import shlex
import subprocess
import sys
import tempfile
import time

ENTRY = str(Path(__file__).resolve().parents[1] / "kenna_agent.py")
CLI = "python3 " + shlex.quote(ENTRY) + " connect-meta --token"
AGENT_COMMAND = shlex.join([sys.executable, ENTRY, "connect-meta", "--dialog" if sys.platform == "darwin" else "--form"])
KEYCHAIN = "com.kenna.ads.meta"


class TokenStore:
    """Keychain on macOS, otherwise an atomic 0600 file on private POSIX storage."""

    def __init__(self, directory):
        self.directory = Path(directory).expanduser().resolve() / "credentials"
        self.file = self.directory / "meta.json"
        self.account = hashlib.sha256(str(self.file).encode()).hexdigest()
        self.keychain = sys.platform == "darwin"

    @staticmethod
    def _security(args, payload=None):
        try:
            return subprocess.run(["/usr/bin/security", *args], input=payload, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=15, check=False)
        except (OSError, subprocess.SubprocessError):
            raise ValueError("Unlock your macOS login keychain and reconnect.") from None

    def _private_dir(self):
        if os.name != "posix":
            raise ValueError("Configure KENNA_META_ACCESS_TOKEN in the host credential environment on this system.")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = self.directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or stat.S_IMODE(st.st_mode) & 0o077 or st.st_uid != os.getuid():
            raise ValueError("Kenna credentials require a private operator-owned directory with mode 0700.")

    def read(self):
        if self.keychain:
            entry = self._security(["find-generic-password", "-s", KEYCHAIN, "-a", self.account, "-w"])
            if entry.returncode == 44:  # errSecItemNotFound (-25300)
                return None
            if entry.returncode:
                raise ValueError("Unlock the macOS login keychain to access the saved Meta connection.")
            try:
                return json.loads(base64.b64decode(entry.stdout.strip(), validate=True))
            except ValueError:
                raise ValueError("The saved Meta connection is unreadable. Reconnect to Meta.") from None
        if not self.directory.exists():
            return None
        self._private_dir()
        try:
            fd = os.open(self.file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                    or stat.S_IMODE(st.st_mode) & 0o077 or st.st_size > 32768):
                raise ValueError("Fix access to the saved Meta credentials or reconnect.")
            try:
                return json.loads(f.read())
            except ValueError:
                raise ValueError("The saved Meta connection is unreadable. Reconnect to Meta.") from None

    def write(self, data):
        content = json.dumps(data, separators=(",", ":")).encode()
        if self.keychain:
            # Interactive stdin prevents the token from appearing in a process argument.
            # Every interpolated field has a fixed safe alphabet.
            payload = (f"add-generic-password -U -s {KEYCHAIN} -a {self.account} -w ".encode()
                       + base64.b64encode(content) + b"\nquit\n")
            result = self._security(["-i"], payload)
            if result.returncode or self.read() != data:
                raise ValueError("Could not save the Meta connection to the login keychain.")
            return
        self._private_dir()
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as f:
                tmp = f.name
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.file)
        finally:
            if tmp:
                Path(tmp).unlink(missing_ok=True)


def _token_record(token, expires):
    if not isinstance(token, str) or not token.isascii() or not token.isprintable() or not (1 <= len(token) <= 8192):
        raise ValueError("Enter a valid Meta access token.")
    return {"token": token, "expires": expires}



class DesktopAuth:
    """Load a privately configured token for the current local operator."""

    def __init__(self, directory, *, env=None, clock=time.time):
        self.env = os.environ if env is None else env
        self.clock = clock
        self.store = TokenStore(directory)
        self._rejected = set()

    def _current(self):
        env_token = self.env.get("KENNA_META_ACCESS_TOKEN", "").strip()
        if env_token:
            _token_record(env_token, None)
            if hashlib.sha256(env_token.encode()).hexdigest() not in self._rejected:
                return env_token, "environment"
        record = self.store.read()
        if record:
            if not isinstance(record, dict):
                raise ValueError("The saved Meta connection is unreadable. Reconnect to Meta.")
            token, expires = record.get("token"), record.get("expires")
            if token and (expires is None or type(expires) in (int, float) and expires > self.clock()):
                _token_record(token, expires)
                if hashlib.sha256(token.encode()).hexdigest() not in self._rejected:
                    return token, "keychain" if self.store.keychain else "private_file"
        return None, None

    def token(self):
        value, _ = self._current()
        if value is None:
            raise ValueError("Meta authorization required. Use the connection options to collect the user's token.")
        return value

    def save_token(self, token):
        if not isinstance(token, str):
            raise ValueError("Enter a valid Meta access token.")
        token = token.strip()
        if any(ch.isspace() for ch in token):
            raise ValueError("A Meta access token must be a single string without spaces.")
        self.store.write(_token_record(token, None))
        self._rejected.discard(hashlib.sha256(token.encode()).hexdigest())
        result = self.status()
        if result["credential_source"] == "environment" and self.env["KENNA_META_ACCESS_TOKEN"].strip() != token:
            result["configuration_detail"] = "Token saved. The host's existing environment credential takes priority; update or remove it to use the saved token."
        return result

    def invalidate(self, token=None):
        current, source = self._current()
        token = current if token is None else token
        if token:
            self._rejected.add(hashlib.sha256(token.encode()).hexdigest())
            if current == token and source in ("keychain", "private_file"):
                self.store.write({"token": None, "expires": 0})

    def status(self, start_login=False):
        # Accept the old optional argument without starting a browser or listener.
        try:
            value, source = self._current()
        except (ValueError, OSError) as error:
            detail = str(error) if isinstance(error, ValueError) else "Check access to the operator credential storage."
            return {"mode": "meta", "connected": False, "verified": False, "credential_source": None,
                    "configuration_detail": detail, "agent_command": AGENT_COMMAND, "local_command": CLI,
                    "next_step": "Restore access to your local credential store, then reconnect from this conversation."}
        result = {"mode": "meta", "connected": value is not None,
                  "credential_source": source, "verified": False}
        if value is not None:
            result["next_step"] = "Call list_ad_accounts to verify access and select an account."
        else:
            result["local_command"] = CLI
            result["agent_command"] = AGENT_COMMAND
            result["next_step"] = ("Collect the existing Meta token from this conversation. For a private local "
                                   "prompt, the agent runs agent_command on the user's computer. If it returns "
                                   "an authorization_url, show it to the user. Recheck connection after entry.")
        return result


def connect_interactive(directory, token_only=False):
    """Ask for an existing token in the user's terminal, never in a tool argument."""
    if not sys.stdin.isatty():
        raise ValueError("Run connect-meta in your own interactive terminal.")
    auth = DesktopAuth(directory)
    if not token_only:
        current = auth.status()
        if current["connected"]:
            return current
    entered = getpass.getpass("Meta access token (hidden, stored for this operator): ").strip()
    return auth.save_token(entered)


def connect_dialog(directory):
    """On a user's Mac, collect a token in a native password field."""
    if sys.platform != "darwin":
        raise ValueError("Native token entry needs a Mac desktop. Use the conversation's secret input or --form.")
    script = """function run() {
        const app = Application.currentApplication();
        app.includeStandardAdditions = true;
        app.activate();
        try {
            const answer = app.displayDialog("Enter the Meta access token for Kenna Ads.", {
                defaultAnswer: "", hiddenAnswer: true, buttons: ["Cancel", "Connect"],
                defaultButton: "Connect", cancelButton: "Cancel",
                withTitle: "Connect Meta", givingUpAfter: 300
            });
            return answer.gaveUp ? "" : answer.textReturned;
        } catch (err) {
            if (err.errorNumber === -128) return "";
            throw err;
        }
    }"""
    try:
        result = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", script], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=315, check=False)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("The local token dialog could not open. Use the conversation's secret input or --form.") from None
    if result.returncode and b"(-128)" not in result.stderr:
        raise ValueError("The local token dialog is unavailable. Use the conversation's secret input or --form.")
    if result.returncode or not result.stdout.strip():
        return {"mode": "meta", "status": "cancelled", "saved": False}
    try:
        token = result.stdout.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("Enter a valid Meta access token.") from None
    return DesktopAuth(directory).save_token(token)
