"""Regression for the actual in-memory agent -> MCP -> provider call path."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from kenna.app import Application, ConnectedMeta, make_application
from kenna.mcp import handle
from kenna.providers import AuthExpired, DemoProvider
from tests.test_native_plan import CAMPAIGN, AD_SET, ADS


def tool(app, name, arguments=None):
    request = {"jsonrpc":"2.0", "id":7, "method":"tools/call",
               "params":{"name":name,"arguments":arguments or {}}}
    reply = handle(app, json.dumps(request).encode(), "2025-11-25")["result"]
    if reply["isError"]:
        raise AssertionError(reply["content"])
    return reply["structuredContent"]


class AgentWorkflow(unittest.TestCase):
    def test_no_table_input_for_entire_agent_workflow(self):
        with TemporaryDirectory() as directory:
            app = Application(directory, DemoProvider(Path(directory) / "demo.json"))
            with patch("kenna.plan.csv.reader", side_effect=AssertionError("Used CSV importer")):
                self.assertEqual("demo", tool(app, "get_meta_connection")["mode"])
                account = tool(app, "list_ad_accounts")["accounts"][0]
                assets = tool(app, "list_ad_assets", {"account_id": account["id"]})
                # These values can come directly from a previous conversation or research tool result.
                prepared = tool(app, "prepare_launch", {
                    "materials_confirmed": True,
                    "campaign": {**CAMPAIGN, "account_id": account["id"], "page_id": assets["pages"][0]["id"]},
                    "ad_set": {**AD_SET, "timezone": account["timezone_name"], "currency": account["currency"]},
                    "ads": [{**ad, "image_hash": image["hash"]} for ad, image in zip(ADS, assets["images"])]
                })
                self.assertEqual("USD 350.00", prepared["summary"]["shared_lifetime_budget"])
                ref = {"plan_id": prepared["plan_id"]}
                staged = tool(app, "stage_launch", ref)
                receipt = tool(app, "activate_launch", {**ref, "confirmation": staged["confirmation_text"]})
                latest = tool(app, "get_launch_status", {**ref, "refresh": True})
                self.assertEqual("submitted", latest["state"])
                self.assertEqual(receipt["objects"], latest["objects"])
                self.assertEqual(2, len(latest["ads"]))

    def test_missing_auth_is_actionable_and_never_opens_demo(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"KENNA_STATE_DIR":directory}, clear=True):
            login = Mock()
            login.status.return_value = {"connected":False,"local_command":"python3 kenna_agent.py connect-meta --token"}
            app = make_application(login=login)
            result = tool(app, "get_meta_connection")
            self.assertEqual("meta", result["mode"])
            self.assertEqual("authorization_required", result["status"])
            self.assertEqual(login.status.return_value["local_command"], result["local_command"])
            self.assertFalse((Path(directory)/"demo.json").exists())
            # User-independent preparation still works when asset IDs are known.
            self.assertEqual("prepared", tool(app, "prepare_launch", {"campaign":CAMPAIGN,"ad_set":AD_SET,"ads":ADS,"materials_confirmed":True})["state"])
            login.token.assert_not_called()

    def test_revocation_disables_credential_and_requests_reconnection(self):
        login = Mock()
        provider = ConnectedMeta(login)
        with patch("kenna.app.MetaProvider") as meta:
            meta.return_value.accounts.side_effect = AuthExpired("Reconnect your Meta account.")
            with self.assertRaises(AuthExpired):
                provider.accounts()
        login.invalidate.assert_called_once_with(login.token.return_value)
