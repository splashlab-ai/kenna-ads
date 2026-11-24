import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from kenna import mcp
from kenna.app import Application, ConnectedMeta
from kenna.providers import DemoProvider
from tests.test_mcp import call, message


def exchange(*messages, version=mcp.VERSIONS[0], capabilities=None, service=None):
    init = message("initialize", {"protocolVersion": version, "capabilities": capabilities or {}})
    source = io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in (init, *messages)))
    output = io.BytesIO()
    with patch.object(mcp.secrets, "token_hex", side_effect=["one", "two"]):
        mcp.run_stdio(service or Mock(), source=source, sink=output)
    return [json.loads(line) for line in output.getvalue().splitlines()][1:]


def tool_output(resp):
    return json.loads(resp["result"]["content"][0]["text"])


def answer(form_id, action="accept", **content):
    return {"jsonrpc": "2.0", "id": "kenna-question-" + form_id, "result": {"action": action, "content": content}}


class QuestionTransportTests(unittest.TestCase):
    def test_no_form_capability_and_old_protocol_return_the_question(self):
        question = {"prompt": "Daily budget?", "choices": []}
        for version, capabilities in [
            (mcp.VERSIONS[0], {}), (mcp.VERSIONS[0], {"elicitation": {"url": {}}}),
            ("2025-03-26", {"elicitation": {}}),
        ]:
            with self.subTest(version=version, capabilities=capabilities):
                response, = exchange(call("ask_user", question), version=version, capabilities=capabilities)
                self.assertEqual(tool_output(response), {"status": "host_question_required", **question})

    def test_accepted_answers_match_the_originating_call_and_allow_interleaved_requests(self):
        prompt = "What is the landing page?"
        choices = ["Upload images", "Use account images"]
        for version, caps in [("2025-06-18", {}), (mcp.VERSIONS[0], {"form": {}})]:
            form1, ping, result1, form2, result2 = exchange(
                call("ask_user", {"prompt": prompt}, request_id=7),
                message("ping", request_id=8),
                answer("unrelated", answer="Should be ignored"), answer("one", answer="https://example.test"),
                call("ask_user", {"prompt": "Which material?", "choices": choices}, request_id="materials"),
                answer("two", other="Use the selected video"),
                version=version, capabilities={"elicitation": caps},
            )
            self.assertEqual(form1["method"], "elicitation/create")
            self.assertEqual(form1["params"]["message"], prompt)
            self.assertEqual(form1["params"]["requestedSchema"]["required"], ["answer"])
            self.assertEqual(ping, {"jsonrpc": "2.0", "id": 8, "result": {}})
            self.assertEqual(result1["id"], 7)
            self.assertEqual(tool_output(result1), {"status": "answered", "answer": "https://example.test"})
            self.assertEqual(form2["params"]["requestedSchema"]["properties"]["answer"]["enum"], choices)
            self.assertEqual(result2["id"], "materials")
            self.assertEqual(tool_output(result2)["answer"], "Use the selected video")

    def test_cancellation_clears_pending_dialog_and_late_response_is_ignored(self):
        ask = call("ask_user", {"prompt": "Select a market"}, request_id=7)
        cancel = message("notifications/cancelled", {"requestId": 7}, request_id=None)
        form, forwarded, next_form, outcome = exchange(ask, cancel, answer("one", answer="late"), ask,
                                                     answer("two", action="decline"), capabilities={"elicitation": {}})
        self.assertEqual(forwarded["method"], "notifications/cancelled")
        self.assertEqual(forwarded["params"]["requestId"], form["id"])
        self.assertNotEqual(form["id"], next_form["id"])
        self.assertEqual(tool_output(outcome), {"status": "cancelled"})

    def test_host_form_errors_prompt_a_fallback_and_invalid_replies_do_not_become_answers(self):
        ask = call("ask_user", {"prompt": "Select a market", "choices": ["JP", "BR"]})
        failure = {"jsonrpc": "2.0", "id": "kenna-question-one", "error": {"code": -32601, "message": "Unavailable"}}
        _, fallback, _, invalid = exchange(ask, failure, ask, answer("two", answer="not a choice"),
                                          capabilities={"elicitation": {}})
        self.assertEqual(tool_output(fallback)["status"], "host_question_required")
        self.assertTrue(invalid["result"]["isError"])

    def test_questions_and_credentials_take_different_paths(self):
        service = Mock()
        service.start_meta_connection.return_value = {"authorization_url": "http://127.0.0.1:3210/local-demo"}
        service.connect_meta_token.side_effect = ValueError("sensitive input example-invalid-value")
        link, invalid = exchange(call("start_meta_connection", {}), call("connect_meta_token", {"token": "example-invalid-value"}),
                                 service=service, capabilities={"elicitation": {"form": {}}})
        self.assertEqual(tool_output(link)["authorization_url"], service.start_meta_connection.return_value["authorization_url"])
        self.assertTrue(invalid["result"]["isError"])
        self.assertNotIn("example-invalid-value", str(invalid))
        service.connect_meta_token.assert_called_once_with("example-invalid-value")

    def test_only_explicit_credential_call_saves_and_demo_refuses_it(self):
        login = Mock()
        login.save_token.return_value = {"connected": True, "verified": False}
        payload = call("connect_meta_token", {"token": "synthetic-test-input"})
        with TemporaryDirectory() as folder:
            success, = exchange(payload, service=Application(folder, ConnectedMeta(login)))
            self.assertEqual(tool_output(success), {"connected": True, "verified": False})
            self.assertNotIn("synthetic-test-input", str(success))
            demo = Application(folder, DemoProvider(Path(folder) / "demo.json"))
            denied, = exchange(payload, service=demo)
            self.assertTrue(denied["result"]["isError"])
        login.save_token.assert_called_once_with("synthetic-test-input")
