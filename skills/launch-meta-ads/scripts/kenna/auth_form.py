"""A short-lived local password form for agents running on the user's computer."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import select
import subprocess
import sys
import time
from urllib.parse import parse_qs

from .desktop_auth import DesktopAuth


LIFETIME = 300
FORM = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Connect Meta to Kenna Ads</title>
<h1>Connect Meta to Kenna Ads</h1><p>Your token will be saved on this computer.</p>
<form method="post"><p><label>Meta access token
<input type="password" name="token" autocomplete="off" maxlength="8192" required autofocus>
</label></p><button type="submit">Connect</button></form></html>"""


class FormHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        # The capability path is private. Never log request lines or form data.
        pass

    def reply(self, status, message):
        body = message.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def current(self):
        return (self.headers.get_all("Host") == [self.server.authority]
                and self.path == self.server.form_path
                and time.monotonic() < self.server.deadline and not self.server.used)

    def do_GET(self):
        if self.current():
            self.reply(200, FORM)
        else:
            self.reply(404, "This connection link is unavailable. Request a new link in your conversation.")

    def do_POST(self):
        if not self.current() or self.headers.get_all("Origin") != ["http://" + self.server.authority]:
            self.reply(403, "Open the connection link on this computer to enter your token.")
            return
        if self.headers.get_content_type() != "application/x-www-form-urlencoded" or "Transfer-Encoding" in self.headers:
            self.reply(415, "Use the token entry form.")
            return
        try:
            sizes = self.headers.get_all("Content-Length", [])
            if len(sizes) != 1 or not (0 < int(sizes[0]) <= 25000):
                raise ValueError()
            size = int(sizes[0])
            body = self.rfile.read(size)
            if len(body) != size or not self.current():
                raise ValueError()
            values = parse_qs(body.decode("ascii"), strict_parsing=True, max_num_fields=1)
            if set(values) != {"token"} or len(values["token"]) != 1:
                raise ValueError()
            status = self.server.auth.save_token(values["token"][0])
        except (ValueError, OSError):
            self.reply(400, "Could not save the token. Check the value and credential storage, then try again.")
            return
        self.server.used = True
        if status.get("configuration_detail"):
            self.reply(200, "Token saved. The host's existing environment credential takes priority. Return to your conversation.")
        else:
            self.reply(200, "Token saved. Return to your conversation to verify your Meta account.")


def serve_form(directory, ready, lifetime=LIFETIME):
    with HTTPServer(("127.0.0.1", 0), FormHandler) as server:
        server.authority = f"127.0.0.1:{server.server_address[1]}"
        server.form_path = "/connect/" + secrets.token_urlsafe(32)
        server.auth = DesktopAuth(directory)
        server.deadline = time.monotonic() + lifetime
        server.used = False
        server.timeout = 0.5
        ready({"mode": "meta", "status": "awaiting_token", "expires_in_seconds": lifetime,
               "authorization_url": "http://" + server.authority + server.form_path,
               "next_step": "Open this link on the same computer to enter your token, then recheck connection."})
        while not server.used and time.monotonic() < server.deadline:
            server.handle_request()


def start_token_form(directory):
    """Return the local link when the detached form's listener is ready."""
    if os.name != "posix":
        raise ValueError("Use a host-managed private credential on this operating system.")
    child = subprocess.Popen(
        [sys.executable, "-m", "kenna.auth_form", str(Path(directory).resolve())],
        cwd=Path(__file__).resolve().parents[1], start_new_session=True,
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdout=subprocess.PIPE)
    try:
        readable, _, _ = select.select([child.stdout], [], [], 8)
        if not readable:
            raise ValueError()
        return json.loads(child.stdout.readline(4096))
    except (OSError, ValueError):
        child.kill()
        child.wait()
        raise ValueError("Could not open a local token form. Use a private host prompt or the local password dialog.") from None
    finally:
        child.stdout.close()


if __name__ == "__main__":
    os.umask(0o077)
    def announce(data):
        print(json.dumps(data), flush=True)
        sys.stdout.close()
    serve_form(sys.argv[1], announce)
