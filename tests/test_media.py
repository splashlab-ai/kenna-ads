import base64
from email.parser import BytesParser
from email.policy import default
from http.client import IncompleteRead
import json
from io import BytesIO
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import zlib

from kenna.app import Application
from kenna.media import image_bytes, MAX_IMAGE_BYTES, read_image_file
from kenna.providers import DemoProvider, MetaProvider, RejectedWrite


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg=="
JPEG = (
    "/9j/wAALCAABAAEBAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9"
    "AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVW"
    "V1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW"
    "19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9sAQwACAgICAgIDAgIDBQMDAwUGBQUFBQYIBgYGBgYICggICAgICAoKCgoKCgoK"
    "DAwMDAwMDg4ODg4PDw8PDw8PDw8P/90ABAAB/9oACAEBAAA/AP38r//Z"
)


class AdImageTests(unittest.TestCase):
    def test_reject_before_network_and_accept_both_image_formats(self):
        provider = MetaProvider("test-token")
        provider._opener = Mock()
        for filename, payload in [("../a.png", PNG), ("a.jpg", PNG), ("a.gif", JPEG), ("a.png", b"x"),
                                  ("a.png", "https://example.com/a.png"), ("a.png", PNG[:-4]),
                                  ("\u202ea.png", PNG), ("C:\\a.jpg", JPEG), ("a.png", "%%%")]:
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                provider.upload_ad_image("act_123", filename, payload)
        with self.assertRaises(ValueError):
            provider.upload_ad_image("me", "a.png", PNG)
        provider._opener.open.assert_not_called()
        self.assertEqual(image_bytes("Artist’s sketch 1.PNG", PNG), base64.b64decode(PNG))
        self.assertEqual(image_bytes("img.jpeg", JPEG), base64.b64decode(JPEG))

    def test_upload_only_sends_bytes_to_account_media_edge(self):
        provider = MetaProvider("test-token")
        provider._opener = Mock()
        image_hash = "a" * 32
        provider._opener.open.return_value = BytesIO(json.dumps(
            {"images": {"bytes": {"hash": image_hash, "url": "sensitive"}}}).encode())
        result = provider.upload_ad_image("act_42", "trail.png", PNG)
        self.assertEqual(result, {"mode": "meta", "account_id": "act_42", "filename": "trail.png", "image_hash": image_hash})
        request = provider._opener.open.call_args.args[0]
        self.assertEqual("POST", request.get_method())
        self.assertEqual("https://graph.facebook.com/v27.0/act_42/adimages", request.full_url)
        body = b"".join(request.data)
        self.assertEqual(len(body), int(request.get_header("Content-length")))
        message = BytesParser(policy=default).parsebytes(
            f'Content-Type: {request.get_header("Content-type")}\r\n\r\n'.encode() + body)
        image, = message.iter_parts()
        self.assertEqual("filename", image.get_param("name", header="content-disposition"))
        self.assertEqual("trail.png", image.get_filename())
        self.assertEqual("image/png", image.get_content_type())
        self.assertEqual(base64.b64decode(PNG), image.get_payload(decode=True))
        self.assertEqual("Bearer test-token", request.get_header("Authorization"))

    def test_lost_result_never_retried_and_payload_not_returned(self):
        provider = MetaProvider("private")
        for unexpected in ({"images": {}}, {"images": {"bytes": {"hash": "not-a-Meta-hash"}}},
                           {"images": {"a": None, "b": None}}, {"raw": PNG}):
            provider._request_json = Mock(return_value=unexpected)
            with self.assertRaisesRegex(ValueError, "before retrying") as ctx:
                provider.upload_ad_image("act_42", "a.png", PNG)
            provider._request_json.assert_called_once()
            self.assertNotIn(PNG, str(ctx.exception))
        provider._request_json = Mock(side_effect=RuntimeError("uncertain"))
        with self.assertRaisesRegex(ValueError, "outcome is unknown"):
            provider.upload_ad_image("act_42", "a.png", PNG)
        provider._request_json.assert_called_once()
        provider._request_json = Mock(side_effect=RejectedWrite("Permission denied."))
        with self.assertRaisesRegex(RejectedWrite, "Permission"):
            provider.upload_ad_image("act_42", "a.png", PNG)

    def test_incomplete_http_response_requires_account_check(self):
        provider = MetaProvider("private")
        provider._opener = Mock()
        provider._opener.open.side_effect = IncompleteRead(b"partial reply")
        with self.assertRaisesRegex(ValueError, "outcome is unknown"):
            provider.upload_ad_image("act_42", "a.png", PNG)
        provider._opener.open.assert_called_once()

    def test_demo_uploads_persist_once_in_correct_account_without_ad_objects(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "demo.json"
            first = DemoProvider(db).upload_ad_image("act_42", "a.jpg", JPEG)
            provider = DemoProvider(db)
            again = provider.upload_ad_image("act_42", "b.jpg", JPEG)
            self.assertEqual(first["image_hash"], again["image_hash"])
            self.assertEqual("demo", first["mode"])
            row = {"hash": first["image_hash"], "name": "a.jpg"}
            self.assertEqual(1, provider.assets("act_42")["images"].count(row))
            self.assertNotIn(row, provider.assets("act_43")["images"])
            state = json.loads(db.read_text())
            self.assertEqual({}, state["objects"])
            self.assertEqual(1, len(state["images"]))

    def test_selected_file_at_30_mb_and_one_byte_over(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "selected.png"
            png = base64.b64decode(PNG)
            # Insert a private ancillary chunk with a valid CRC immediately before IEND.
            with path.open("wb") as stream:
                stream.write(png[:-12])
                chunk = bytes(30_000_000 - len(png) - 12)
                stream.write(struct.pack(">I4s", len(chunk), b"npAD"))
                stream.write(chunk)
                stream.write(struct.pack(">I", zlib.crc32(chunk, zlib.crc32(b"npAD"))))
                stream.write(png[-12:])
                del chunk
            self.assertEqual(MAX_IMAGE_BYTES, path.stat().st_size)
            app = Application(tmp, DemoProvider(Path(tmp) / "demo.json"), test_account_id="act_42")
            result = app.upload_ad_image_file("act_42", path)
            self.assertEqual("selected.png", result["filename"])
            self.assertEqual(result["image_hash"], app.assets("act_42")["images"][-1]["hash"])
            with path.open("ab") as stream:
                stream.write(b"!")
            with self.assertRaisesRegex(ValueError, "30 MB"):
                app.upload_ad_image_file("act_42", path)
            with self.assertRaisesRegex(ValueError, "confirmed test account"):
                app.upload_ad_image_file("act_43", Path(tmp) / "missing.png")

    def test_selected_files_and_attachments_validate_the_actual_bytes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "selected.jpg"
            path.write_bytes(base64.b64decode(PNG))
            with self.assertRaisesRegex(ValueError, "headers"):
                read_image_file(path)
        with patch("kenna.media.MAX_IMAGE_BASE64", len(PNG) - 1), self.assertRaisesRegex(ValueError, "30 MB"):
            image_bytes("a.png", PNG)


class DemoStateTests(unittest.TestCase):
    def test_malformed_or_legacy_state_fails_without_overwrite(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.json"
            original = b"not JSON state"
            path.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "JSON receipt"):
                DemoProvider(path)
            self.assertEqual(original, path.read_bytes())
