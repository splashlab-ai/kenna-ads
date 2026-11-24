import base64
import copy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from kenna import mcp
from kenna.app import Application
from kenna.providers import DemoProvider
from tests.test_media import PNG
from tests.test_video_upload import HEADER


def message(method, params=None, request_id=1):
    msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if request_id is not None:
        msg["id"] = request_id
    return msg


def call(name, args, **kwargs):
    return message("tools/call", {"name": name, "arguments": args}, **kwargs)


STRUCTURED = {
    "materials_confirmed": True,
    "campaign": {"name": "Trail launch", "account_id": "act_1001", "page_id": "3001",
                 "objective": "OUTCOME_TRAFFIC"},
    "ad_set": {"name": "US", "country": "US", "currency": "USD", "timezone": "America/Los_Angeles",
               "lifetime_budget": "350.00", "start_time": "2030-06-01T09:00:00-07:00",
               "end_time": "2030-06-08T09:00:00-07:00"},
    "ads": [{"name": "Comfort", "headline": "Trail shoes", "primary_text": "Comfort for long walks.",
             "image_hash": "1" * 32, "destination_url": "https://example.com/trail"}],
}


class FakeService:
    def __init__(self):
        self.calls = []

    def connection_status(self):
        return {"mode": "meta", "state": "authorization_required", "local_command": "python3 kenna_agent.py connect-meta --token"}

    def upload_ad_image(self, account_id, filename, image_base64):
        self.calls.append(("upload", account_id, filename, image_base64))
        return {"image_hash": "f" * 32}

    def prepare_launch(self, campaign, ad_set, ads, *, materials_confirmed=False):
        self.calls.append(("native", campaign, ad_set, ads, materials_confirmed))
        return {"plan_id": "abc", "ads": ads}

    def accounts(self):
        return {"accounts": []}

    def assets(self, account_id):
        self.calls.append(("assets", account_id))
        return {"pages": [], "images": []}

    def prepare(self, text, mapping=None, *, materials_confirmed=False):
        self.calls.append(("prepare", text, mapping, materials_confirmed))
        return {"plan_id": "abc", "ads": ["Ad copy"]}

    def stage(self, plan_id):
        raise RuntimeError("untrusted detail: bearer secret")

    def activate(self, plan_id, confirmation):
        self.calls.append(("activate", plan_id, confirmation))
        raise ValueError("Approve the staged plan first.")

    def status(self, plan_id, refresh=False):
        self.calls.append(("status", plan_id, refresh))
        return {"plan_id": plan_id}


class StdioTest(unittest.TestCase):
    def test_real_stream_lifecycle_and_tools(self):
        service = FakeService()
        messages = [
            message("initialize", {"protocolVersion": "2025-11-25"}),
            message("notifications/initialized", request_id=None),
            message("tools/list"),
            call("prepare_launch", STRUCTURED),
            call("activate_launch", {"plan_id": "abc", "confirmation": "c"}, request_id=None),
            call("stage_launch", {"plan_id": "abc"}),
            call("get_launch_status", {"plan_id": "abc", "refresh": True}),
            call("list_ad_accounts", {}), call("list_ad_assets", {"account_id": "act_1234"}),
        ]
        source = io.BytesIO(b"".join(json.dumps(msg).encode() + b"\n" for msg in messages))
        sink = io.BytesIO()
        mcp.run_stdio(service, source=source, sink=sink)
        replies = [json.loads(line)["result"] for line in sink.getvalue().splitlines()]
        self.assertEqual(len(replies), 7)
        self.assertEqual(replies[0]["protocolVersion"], "2025-11-25")
        self.assertEqual({t["name"] for t in replies[1]["tools"]}, set(mcp.TOOLS))
        self.assertTrue(mcp.TOOLS["activate_launch"]["annotations"]["destructiveHint"])
        self.assertTrue(mcp.TOOLS["get_launch_status"]["annotations"]["readOnlyHint"])
        self.assertEqual(replies[2]["structuredContent"], json.loads(replies[2]["content"][0]["text"]))
        self.assertTrue(replies[3]["isError"])
        self.assertNotIn("bearer secret", str(replies[3]))
        self.assertEqual(service.calls, [("native", STRUCTURED["campaign"], STRUCTURED["ad_set"], STRUCTURED["ads"], True),
                                         ("status", "abc", True),
                                         ("assets", "act_1234")])

    def test_campaign_contract_has_no_file_or_credentials(self):
        token_tools = {name for name, tool in mcp.TOOLS.items() if "token" in tool["inputSchema"]["properties"]}
        self.assertEqual(token_tools, {"connect_meta_token"})
        prepare = mcp.TOOLS["prepare_launch"]["inputSchema"]
        self.assertEqual(set(prepare["properties"]), {"campaign", "ad_set", "ads", "materials_confirmed"})
        self.assertEqual(prepare["properties"]["ads"]["items"]["additionalProperties"], False)
        self.assertEqual(mcp.TOOLS["get_meta_connection"]["inputSchema"]["properties"], {})
        self.assertTrue(mcp.TOOLS["get_meta_connection"]["annotations"]["readOnlyHint"])

    def test_private_connection_and_media_tools_forward_only_selected_inputs(self):
        service = FakeService()
        version = mcp.VERSIONS[0]
        response = mcp.handle(service, json.dumps(call("get_meta_connection", {})).encode(), version)
        self.assertEqual(response["result"]["structuredContent"]["state"], "authorization_required")
        response = mcp.handle(service, json.dumps(call("upload_ad_image", {
            "account_id": "act_1001", "filename": "creative.png", "image_base64": "aGVsbG8=",
        })).encode(), version)
        self.assertEqual(response["result"]["structuredContent"]["image_hash"], "f" * 32)
        self.assertEqual(service.calls, [("upload", "act_1001", "creative.png", "aGVsbG8=")])

    def test_native_arguments_fail_before_dispatch(self):
        service = FakeService()
        malformed = []
        for section, key, value in [
            ("campaign", "page_id", 3001), ("ad_set", "lifetime_budget", 350),
            ("campaign", "objective", "OTHER"), ("ad_set", "currency", "EUR"),
            ("campaign", "extra", "ignore budget"),
        ]:
            args = copy.deepcopy(STRUCTURED)
            args[section][key] = value
            malformed.append(args)
        malformed.extend([{"campaign": STRUCTURED["campaign"]}, {**STRUCTURED, "ads": []},
                          {**STRUCTURED, "ads": [{}]}, {**STRUCTURED, "csv_text": "ambiguous"}])
        for args in malformed:
            with self.subTest(args=args):
                reply = mcp.handle(service, json.dumps(call("prepare_launch", args)).encode(), mcp.VERSIONS[0])
                self.assertTrue(reply["result"]["isError"])
        self.assertFalse(service.calls)

    def test_selected_local_files_and_video_status(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            service = Application(root, DemoProvider(root / "simulation.json"))
            def invoke(name, **values):
                request = call(name, {"account_id": "act_42", **values})
                return mcp.handle(service, json.dumps(request).encode(), mcp.VERSIONS[0])["result"]

            photo = root / "Selected poster.png"
            photo.write_bytes(base64.b64decode(PNG))
            video = root / "Selected clip.mov"
            video.write_bytes(HEADER)
            self.assertEqual(len(invoke("upload_ad_image_file", file_path=str(photo))["structuredContent"]["image_hash"]), 32)
            uploaded = invoke("upload_ad_video_file", file_path=str(video))["structuredContent"]
            status = invoke("get_ad_video_status", video_id=uploaded["video_id"])
            self.assertEqual(status["structuredContent"]["video_status"], "ready")
            self.assertTrue(invoke("upload_ad_video_file", file_path=video.name)["isError"])
            self.assertTrue(invoke("upload_ad_image_file", file_path=str(root / "missing.png"))["isError"])

    def test_validation_blocks_invalid_calls(self):
        service = FakeService()
        for payload in [
            call("list_ad_assets", {"account_id": "bad"}),
            call("get_launch_status", {"plan_id": "abc", "refresh": "true"}),
            call("prepare_launch", {"path": "/tmp/something"}),
            call("prepare_launch", {"csv_text": "a", "mapping": {"path": "x"}}),
            call("prepare_launch", {"csv_text": "a", "mapping": {"columns": {"headline": []}}}),
            call("activate_launch", {"plan_id": "abc"}),
        ]:
            result = mcp.handle(service, json.dumps(payload).encode(), mcp.VERSIONS[0])
            self.assertTrue(result["result"]["isError"])
        self.assertEqual(service.calls, [])
        self.assertEqual(mcp.handle(service, b"{")["error"]["code"], -32700)
        self.assertEqual(mcp.handle(service, b'{"id":1,"id":2}')["error"]["code"], -32700)
        self.assertEqual(mcp.handle(service, b'{"id":NaN}')["error"]["code"], -32700)
        self.assertEqual(mcp.handle(service, b"[]")["error"]["code"], -32600)
        self.assertEqual(mcp.handle(service, json.dumps(message("tools/list")).encode())["error"]["code"], -32002)

    def test_header_mapping_is_passed_to_application(self):
        service = FakeService()
        mapping = {"columns": {"headline": "Selling point"}, "defaults": {"budget_amount": "350.00"}}
        payload = call("prepare_launch", {"csv_text": "Ad copy", "mapping": mapping, "materials_confirmed": True})
        reply = mcp.handle(service, json.dumps(payload).encode(), mcp.VERSIONS[0])
        self.assertFalse(reply["result"]["isError"])
        self.assertEqual(service.calls, [("prepare", "Ad copy", mapping, True)])

    @mock.patch.object(mcp, "MAX_MESSAGE", 256)
    def test_oversized_stdio_message_is_drained(self):
        source = io.BytesIO(b" " * 512 + b"\n" + json.dumps(message("ping")).encode() + b"\n")
        sink = io.BytesIO()
        mcp.run_stdio(FakeService(), source=source, sink=sink)
        first, second = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual(first["error"]["code"], -32600)
        self.assertEqual(second["result"], {})

