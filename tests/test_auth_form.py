import io
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock

from kenna.auth_form import FormHandler


class Socket:
    def __init__(self, request):
        self.incoming = io.BytesIO(request)
        self.output = bytearray()

    def makefile(self, *_args):
        return self.incoming

    def sendall(self, data):
        self.output.extend(data)

    def settimeout(self, _timeout):
        pass


class LocalTokenFormTests(unittest.TestCase):
    def setUp(self):
        self.auth = Mock()
        self.auth.save_token.return_value = {"connected": True}
        self.server = SimpleNamespace(auth=self.auth, authority="127.0.0.1:49152",
                                      form_path="/connect/example-once", used=False,
                                      deadline=time.monotonic()+60)

    def request(self, method, *, path=None, host=None, origin=None):
        path = path or self.server.form_path
        body = "token=fake-token" if method == "POST" else ""
        lines = [f"{method} {path} HTTP/1.1", "Host: " + (host or self.server.authority),
                 "Content-Type: application/x-www-form-urlencoded", f"Content-Length: {len(body)}"]
        if origin is not None:
            lines.append("Origin: " + origin)
        sock = Socket(("\r\n".join(lines) + "\r\n\r\n" + body).encode("ascii"))
        FormHandler(sock, ("127.0.0.1", 50000), self.server)
        return bytes(sock.output)

    def test_valid_form_and_one_time_submission(self):
        form = self.request("GET")
        self.assertIn(b"200 OK", form)
        self.assertIn(b'type="password"', form)
        self.assertIn(b"Cache-Control: no-store", form)
        origin = "http://" + self.server.authority
        result = self.request("POST", origin=origin)
        self.assertIn(b"200 OK", result)
        self.assertNotIn(b"fake-token", result)
        self.assertIn(b"403", self.request("POST", origin=origin))
        self.auth.save_token.assert_called_once_with("fake-token")

    def test_cross_origin_requests_wrong_links_and_expiry_cannot_save(self):
        origin = "http://" + self.server.authority
        self.assertIn(b"404", self.request("GET", path="/connect/wrong"))
        self.assertIn(b"404", self.request("GET", host="example.invalid"))
        self.assertIn(b"403", self.request("POST", origin="http://example.invalid"))
        self.assertIn(b"403", self.request("POST"))
        self.server.deadline = time.monotonic()-1
        self.assertIn(b"403", self.request("POST", origin=origin))
        self.auth.save_token.assert_not_called()
