"""Exercise selected materials, local review and multi-group execution."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import os

from kenna.app import Application
from kenna.mcp import TOOLS, _invoke, VERSIONS
from kenna.providers import DemoProvider
from scripts.install import build


def campaign_spec():
    ad = {"filename": "Studio preview.new.mp4", "page_id": "200000000001",
          "video_id": "300000000001", "thumbnail_hash": "1" * 32,
          "primary_text": "Create your next animation with Example Studio.", "headline": "Try Example Studio",
          "call_to_action": "SHOP_NOW", "destination_url": "https://example.com/studio",
          "url_tags": "utm_source=meta&utm_campaign={{campaign.name}}"}
    target = {"countries": ["US", "CA"], "excluded_countries": [], "age_min": 18, "age_max": 65,
              "genders": [], "audience_type": "broad", "interests": [], "custom_audiences": [],
              "excluded_custom_audiences": [], "device": "all", "placements": "facebook_instagram",
              "advantage_audience": 0}
    group = {"name": "USCA_All_18-65_All_Broad_1", "start_time": "2030-06-01T09:00:00-07:00",
             "end_time": "2030-06-08T09:00:00-07:00", "destination_type": "WEBSITE",
             "optimization_goal": "OFFSITE_CONVERSIONS",
             "promoted_object": {"pixel_id": "400000000001", "custom_event_type": "PURCHASE"},
             "attribution_spec": [{"event_type": "CLICK_THROUGH", "window_days": 7}],
             "targeting": target, "ads": [ad]}
    other = deepcopy(group)
    other["name"] = "USCA_All_18-65_All_Broad_2"
    other["ads"][0]["filename"] = "Studio preview.revised.mp4"
    return {"materials_confirmed": True, "project": "Example Studio", "account_id": "act_100000000001", "currency": "USD",
            "timezone": "America/Los_Angeles", "creation_status": "PAUSED",
            "campaign": {"name": "Example Studio | US | Website purchase | June 2030",
                         "objective": "OUTCOME_SALES", "budget_mode": "CBO",
                         "budget": {"type": "lifetime", "amount": "350.00"},
                         "bid_strategy": "LOWEST_COST_WITHOUT_CAP", "special_ad_categories": []},
            "ad_sets": [group, other]}


class CampaignWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Application(self.temp.name, DemoProvider(Path(self.temp.name) / "objects.json"))

    def invoke(self, name, **arguments):
        result = _invoke(self.app, name, arguments, VERSIONS[0])
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def test_context_spec_reaches_multigroup_staging_and_repeat_activation(self):
        spec = campaign_spec()
        spec["creation_status"] = "ACTIVE"
        check = self.invoke("validate_campaign", spec=spec)
        self.assertTrue(check["valid"])
        receipt = self.invoke("prepare_campaign", spec=spec)
        self.assertEqual(receipt["summary"]["budget_totals"], {"lifetime": "USD 350.00"})
        self.assertEqual(len(receipt["summary"]["budgets"]), 1)
        self.assertEqual(receipt["plan"]["ads"][0]["ad_name"], "Studio preview.new")
        staged = self.invoke("stage_launch", plan_id=receipt["plan_id"])
        self.assertEqual(staged["state"], "staged")
        self.assertEqual(len(staged["objects"]), 7)
        self.assertNotEqual(staged["ads"][0]["adset_id"], staged["ads"][1]["adset_id"])
        submitted = self.invoke("activate_launch", plan_id=receipt["plan_id"], confirmation=staged["confirmation_text"])
        repeated = self.invoke("activate_launch", plan_id=receipt["plan_id"], confirmation=staged["confirmation_text"])
        self.assertEqual(submitted["state"], "submitted")
        self.assertEqual(submitted["objects"], repeated["objects"])

    def test_missing_fields_are_reported_without_writing_a_plan(self):
        checked = self.invoke("validate_campaign", spec={"project": "Example Studio"})
        self.assertFalse(checked["valid"])
        self.assertIn("spec.account_id", checked["missing_fields"])
        self.assertIn("spec.campaign", checked["missing_fields"])

    def test_abo_mixed_budgets_and_open_schedule_are_clear_in_review(self):
        spec = campaign_spec()
        spec["currency"] = "JPY"
        spec["campaign"]["budget_mode"] = "ABO"
        spec["campaign"].pop("budget")
        first, second = spec["ad_sets"]
        first["budget"] = {"type": "daily", "amount": "1500"}
        first.pop("end_time")
        second["budget"] = {"type": "lifetime", "amount": "9000"}
        receipt = self.invoke("prepare_campaign", spec=spec)
        self.assertEqual(receipt["summary"]["budget_totals"], {"daily": "JPY 1,500", "lifetime": "JPY 9,000"})
        first_summary, second_summary = receipt["summary"]["ad_sets"]
        self.assertIsNone(first_summary["end_time"])
        self.assertEqual(second_summary["end_time"], second["end_time"])
        self.assertEqual(first_summary["promoted_object"]["custom_event_type"], "PURCHASE")

    def test_native_app_path_keeps_its_app_and_store_identity(self):
        spec = campaign_spec()
        spec["campaign"]["objective"] = "OUTCOME_APP_PROMOTION"
        spec["ad_sets"] = spec["ad_sets"][:1]
        group = spec["ad_sets"][0]
        group.update(destination_type="APP", optimization_goal="APP_INSTALLS",
                     promoted_object={"application_id": "500000000001",
                                      "object_store_url": "https://play.google.com/store/apps/details?id=com.example.studio"})
        group["targeting"]["device"] = "Android"
        group["ads"][0].update(call_to_action="INSTALL_MOBILE_APP",
                                destination_url=group["promoted_object"]["object_store_url"])
        receipt = self.invoke("prepare_campaign", spec=spec)
        self.assertEqual(receipt["summary"]["ad_sets"][0]["destination_type"], "APP")
        self.assertEqual(receipt["summary"]["ad_sets"][0]["promoted_object"]["application_id"], "500000000001")
        self.assertEqual(self.invoke("stage_launch", plan_id=receipt["plan_id"])["state"], "staged")

    def test_paused_plan_never_offers_or_accepts_activation(self):
        spec = campaign_spec()
        receipt = self.invoke("prepare_campaign", spec=spec)
        plan_id = receipt["plan_id"]
        staged = self.invoke("stage_launch", plan_id=plan_id)
        self.assertNotIn("confirmation_text", staged)
        result = _invoke(self.app, "activate_launch", {
            "plan_id": plan_id, "confirmation": f"ACTIVATE {plan_id}",
        }, VERSIONS[0])
        self.assertTrue(result["isError"])
        self.assertTrue(all(ad["configured_status"] == "PAUSED" for ad in staged["ads"]))

    def test_unselected_or_missing_media_cannot_create_an_executable_plan(self):
        for change in ("unconfirmed", "missing_media"):
            spec = campaign_spec()
            if change == "unconfirmed":
                spec["materials_confirmed"] = False
            else:
                spec["ad_sets"][0]["ads"][0].pop("video_id")
                spec["ad_sets"][0]["ads"][0].pop("thumbnail_hash")
            with self.subTest(change=change):
                self.assertFalse(self.invoke("validate_campaign", spec=spec)["valid"])
                result = _invoke(self.app, "prepare_campaign", {"spec": spec}, VERSIONS[0])
                self.assertTrue(result["isError"])
        self.assertEqual(list((Path(self.temp.name) / "receipts").glob("*.json")), [])

    def test_packaged_server_exposes_and_compiles_campaign_spec_over_stdio(self):
        root = Path(__file__).resolve().parents[1]
        package = build(root, Path(self.temp.name) / "marketplace", demo=True, with_mcp=True)
        request = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": VERSIONS[0], "capabilities": {},
                        "clientInfo": {"name": "campaign-workflow-test", "version": "1"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "prepare_campaign", "arguments": {"spec": campaign_spec()}}},
        ]
        process = subprocess.run([sys.executable, str(package / "kenna_agent.py"), "mcp"],
                                 input="\n".join(json.dumps(item) for item in request) + "\n",
                                 text=True, capture_output=True, check=True,
                                 env={"PATH": os.environ["PATH"], "HOME": self.temp.name,
                                      "KENNA_MODE": "demo", "KENNA_STATE_DIR": str(Path(self.temp.name) / "state")})
        responses = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertFalse(responses[1]["result"]["isError"], responses)
        self.assertEqual(responses[1]["result"]["structuredContent"]["summary"]["ad_set_count"], 2)

    def test_local_package_contains_referenced_template(self):
        root = Path(__file__).resolve().parents[1]
        template = "skills/launch-meta-ads/references/sample-campaign.md"
        package = build(root, Path(self.temp.name) / "marketplace")
        self.assertTrue((package / template).is_file())
        self.assertTrue(TOOLS["get_reference_campaign"]["annotations"]["readOnlyHint"])
