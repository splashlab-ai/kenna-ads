import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from kenna.app import Application
from kenna.providers import AuthExpired, DemoProvider, MetaProvider
from kenna.video_upload import BLOCK_SIZE


HEADER = b"\x00\x00\x00\x14ftypisom"


class VideoUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "Director’s take.MP4"
        self.path.write_bytes(HEADER)
        self.provider = MetaProvider("test-token")

    def test_streams_server_ranges_then_reports_upload_separately_from_processing(self):
        payload = HEADER + bytes(range(256)) * (BLOCK_SIZE // 256 * 2) + b"last"
        self.path.write_bytes(payload)
        first_end = 2 * BLOCK_SIZE + 1
        offsets = [(0, first_end), (first_end, len(payload))]
        calls = []

        def post(request, *, timeout):
            self.assertEqual(request.full_url, "https://graph-video.facebook.com/v27.0/act_42/advideos")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
            self.assertGreater(timeout, 0)
            data = request.data
            if isinstance(data, bytes):
                fields = parse_qs(data.decode())
                phase = fields["upload_phase"][0]
                calls.append(phase)
                if phase == "start":
                    self.assertEqual(fields["file_size"], [str(len(payload))])
                    return {"video_id": "123", "upload_session_id": "17",
                            "start_offset": "0", "end_offset": str(first_end)}
                self.assertEqual(fields, {"upload_phase": ["finish"], "upload_session_id": ["17"],
                                          "title": [self.path.name]})
                return {"success": True}
            calls.append("transfer")
            start, end = offsets.pop(0)
            boundary = request.get_header("Content-type").split("boundary=")[1].encode()
            prefix, *blocks, suffix = list(data)
            self.assertTrue(prefix.startswith(b"--" + boundary + b"\r\n"))
            self.assertIn(b'name="video_file_chunk"; filename="video.mp4"', prefix)
            self.assertIn(b"Content-Type: video/mp4", prefix)
            self.assertIn(b'name="upload_session_id"\r\n\r\n17\r\n', prefix)
            self.assertIn(b'name="start_offset"\r\n\r\n' + str(start).encode() + b"\r\n", prefix)
            self.assertIn(b'name="upload_phase"\r\n\r\ntransfer\r\n', prefix)
            self.assertLessEqual(max(map(len, blocks)), BLOCK_SIZE)
            self.assertEqual(b"".join(blocks), payload[start:end])
            self.assertEqual(suffix, b"\r\n--" + boundary + b"--\r\n")
            self.assertEqual(int(request.get_header("Content-length")), len(prefix) + end - start + len(suffix))
            return {"start_offset": str(end), "end_offset": str(len(payload))}

        self.provider._request_json = post
        result = self.provider.upload_ad_video_file("act_42", self.path)
        self.assertEqual(calls, ["start", "transfer", "transfer", "finish"])
        self.assertEqual(result, {"mode": "meta", "account_id": "act_42", "video_id": "123",
                                  "filename": self.path.name, "upload_status": "uploaded", "video_status": "unknown"})

    def test_no_universal_legacy_size_ceiling(self):
        size = 4_300_000_000
        actual = self.path.stat()
        reported = SimpleNamespace(st_mode=actual.st_mode, st_size=size, st_mtime_ns=actual.st_mtime_ns)

        def reject_after_start(request, **kwargs):
            self.assertEqual(parse_qs(request.data.decode())["file_size"], [str(size)])
            raise AuthExpired("token expired")

        self.provider._request_json = Mock(side_effect=reject_after_start)
        with patch("kenna.video_upload.os.fstat", return_value=reported), self.assertRaisesRegex(AuthExpired, "Reconnect"):
            self.provider.upload_ad_video_file("act_42", self.path)
        self.provider._request_json.assert_called_once()

    def test_finish_uncertainty_preserves_id_without_restarting_or_leaking_transport_text(self):
        size = len(HEADER)
        self.provider._request_json = Mock(side_effect=[
            {"video_id": "123", "upload_session_id": "17", "start_offset": "0", "end_offset": str(size)},
            {"start_offset": str(size), "end_offset": str(size)},
            RuntimeError("transport containing sensitive details")])
        with self.assertRaisesRegex(ValueError, "Check video 123") as err:
            self.provider.upload_ad_video_file("act_42", self.path)
        self.assertNotIn("sensitive", str(err.exception))
        self.assertEqual(self.provider._request_json.call_count, 3)

    def test_rejects_invalid_or_incomplete_offsets_without_retry(self):
        for reply in ({"start_offset": "0", "end_offset": "999"}, {"start_offset": "0", "end_offset": "2"},
                      {"start_offset": "4", "end_offset": "4"}, {"start_offset": "-1", "end_offset": "4"}):
            with self.subTest(reply=reply):
                self.provider._request_json = Mock(side_effect=[
                    {"video_id": "123", "upload_session_id": "17", "start_offset": "0", "end_offset": "4"}, reply])
                with self.assertRaisesRegex(ValueError, "Check video 123"):
                    self.provider.upload_ad_video_file("act_42", self.path)
                self.assertEqual(self.provider._request_json.call_count, 2)

    def test_rejects_unsupported_containers_and_nonregular_inputs_before_contacting_meta(self):
        self.provider._request_json = Mock()
        for filename, content in (("misnamed.mp4", b"\xff\xd8\xff\xe0JPEG"), ("clip.txt", HEADER), ("empty.mov", b"")):
            with self.subTest(filename=filename):
                path = self.directory / filename
                path.write_bytes(content)
                with self.assertRaises(ValueError):
                    self.provider.upload_ad_video_file("act_42", path)
        if hasattr(os, "mkfifo") and hasattr(os, "O_NONBLOCK"):
            path = self.directory / "stream.mp4"
            os.mkfifo(path)
            with self.assertRaisesRegex(ValueError, "regular video"):
                self.provider.upload_ad_video_file("act_42", path)
        self.provider._request_json.assert_not_called()

    def test_status_is_read_only_and_account_scoped(self):
        self.provider._rows = Mock(return_value=[{"id": "44"}, {"id": "123", "status": {"video_status": "ready"}}])
        result = self.provider.ad_video_status("act_42", "123")
        self.assertEqual(result["video_status"], "ready")
        self.provider._rows.assert_called_once_with("act_42/advideos", "id,status")
        self.assertEqual(self.provider.ad_video_status("act_42", "44")["video_status"], "unknown")
        with self.assertRaisesRegex(ValueError, "not visible"):
            self.provider.ad_video_status("act_42", "17")

    def test_demo_persistence_and_test_account_guard(self):
        state = self.directory / "demo.json"
        app = Application(self.directory, DemoProvider(state), test_account_id="act_42")
        with self.assertRaisesRegex(ValueError, "confirmed test account"):
            app.upload_ad_video_file("act_12", self.directory / "absent.mp4")
        one = app.upload_ad_video_file("act_42", self.path)
        two = app.upload_ad_video_file("act_42", self.path)
        self.assertEqual(one, two)
        self.assertTrue(one["video_id"].isdigit())
        self.assertEqual(one["video_status"], "ready")
        reopened = DemoProvider(state)
        self.assertEqual(reopened.ad_video_status("act_42", one["video_id"])["video_status"], "ready")
        with self.assertRaisesRegex(ValueError, "selected account"):
            reopened.ad_video_status("act_12", one["video_id"])
