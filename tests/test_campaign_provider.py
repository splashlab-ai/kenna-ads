import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from kenna.campaign_plan import prepare_campaign
from kenna.launch import _parents, _slots
from kenna.providers import DemoProvider, MetaProvider, _payload


def website_spec():
    return {
        "materials_confirmed": True, "project": "Example app", "account_id": "act_123", "currency": "USD",
        "timezone": "Etc/UTC", "creation_status": "PAUSED",
        "campaign": {"name": "Example purchase", "objective": "OUTCOME_SALES",
                     "budget_mode": "ABO", "bid_strategy": "LOWEST_COST_WITHOUT_CAP",
                     "special_ad_categories": []},
        "ad_sets": [{
            "name": "US broad", "budget": {"type": "daily", "amount": "10.00"},
            "start_time": "2099-01-01T00:00:00+00:00", "destination_type": "WEBSITE",
            "optimization_goal": "OFFSITE_CONVERSIONS",
            "promoted_object": {"pixel_id": "456", "custom_event_type": "PURCHASE"},
            "attribution_spec": [{"event_type": "CLICK_THROUGH", "window_days": 7}],
            "targeting": {"countries": ["US"], "excluded_countries": [], "age_min": 18,
                          "age_max": 65, "genders": [], "audience_type": "broad",
                          "interests": [], "custom_audiences": [], "excluded_custom_audiences": [],
                          "device": "all", "placements": "facebook_instagram", "advantage_audience": 0},
            "ads": [{"filename": "Complete Name.v2.png", "page_id": "789", "image_hash": "a" * 32,
                     "primary_text": "Make a film", "headline": "Try this app",
                     "call_to_action": "LEARN_MORE", "destination_url": "https://example.com/buy",
                     "url_tags": "utm_source=meta&utm_campaign={{campaign.id}}"}],
        }],
    }


def fake_entities(plan):
    objects, entities = {}, {}
    for index, (slot, kind, entry) in enumerate(_slots(plan), 1):
        identifier = str(index)
        values = _payload(kind, plan, entry, _parents(plan, kind, entry, objects))
        if kind == "ad":
            values["creative"] = {"id": values["creative"]["creative_id"]}
        entities[identifier] = {"id": identifier, "account_id": plan["account_id"][4:], **values}
        objects[slot] = identifier
    entities[objects["campaign"] + "/adsets"] = {
        "data": [{"id": objects[f"adset:{group['index']}"]} for group in plan["ad_sets"]],
    }
    for group in plan["ad_sets"]:
        entities[objects[f"adset:{group['index']}"] + "/ads"] = {
            "data": [{"id": objects[f"ad:{ad['source_row']}"]} for ad in plan["ads"]
                     if ad["ad_set_index"] == group["index"]],
        }
    return objects, entities


class CampaignProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = MetaProvider(token="OFFLINE_TEST_TOKEN")
        self.spec = website_spec()

    def test_cbo_and_abo_spend_is_scoped_once(self):
        self.spec["ad_sets"].append(copy.deepcopy(self.spec["ad_sets"][0]))
        self.spec["ad_sets"][1]["name"] = "Second group"
        plan = prepare_campaign(self.spec)
        self.assertNotIn("daily_budget", _payload("campaign", plan, None, {}))
        for group in plan["ad_sets"]:
            values = _payload("adset", plan, group, {"campaign": "100"})
            self.assertEqual(values["daily_budget"], 1000)
            self.assertEqual(values["promoted_object"]["custom_event_type"], "PURCHASE")
        self.spec["campaign"].update(budget_mode="CBO", budget={"type": "daily", "amount": "25.00"},
                                     bid_strategy="COST_CAP", bid_amount="3.25")
        for group in self.spec["ad_sets"]:
            group.pop("budget")
        plan = prepare_campaign(self.spec)
        campaign = _payload("campaign", plan, None, {})
        self.assertEqual(campaign["daily_budget"], 2500)
        self.assertEqual(campaign["bid_strategy"], "COST_CAP")
        for group in plan["ad_sets"]:
            values = _payload("adset", plan, group, {"campaign": "100"})
            self.assertNotIn("daily_budget", values)
            self.assertNotIn("bid_strategy", values)
            self.assertEqual(values["bid_amount"], 325)

    def test_roas_payload_keeps_scaled_constraint(self):
        self.spec["campaign"].update(bid_strategy="LOWEST_COST_WITH_MIN_ROAS", roas_goal="1.2345")
        self.spec["ad_sets"][0]["optimization_goal"] = "VALUE"
        plan = prepare_campaign(self.spec)
        values = _payload("adset", plan, plan["ad_sets"][0], {"campaign": "100"})
        self.assertEqual(values["bid_constraints"], {"roas_average_floor": 12345})
        self.assertNotIn("bid_amount", values)

    def test_native_app_video_payload_contains_store_app_and_thumbnail(self):
        self.spec["campaign"]["objective"] = "OUTCOME_APP_PROMOTION"
        group = self.spec["ad_sets"][0]
        group.update(destination_type="APP", optimization_goal="APP_INSTALLS", promoted_object={
            "application_id": "222", "object_store_url": "https://play.google.com/store/apps/details?id=com.example.app",
        })
        group["targeting"]["device"] = "Android"
        ad = group["ads"][0]
        ad.pop("image_hash")
        ad.update(filename="Demo.final.mp4", video_id="333", thumbnail_hash="b" * 32,
                  destination_url=group["promoted_object"]["object_store_url"], call_to_action="INSTALL_MOBILE_APP",
                  instagram_user_id="444")
        plan = prepare_campaign(self.spec)
        values = _payload("adset", plan, plan["ad_sets"][0], {"campaign": "100"})
        self.assertEqual(values["promoted_object"]["application_id"], "222")
        self.assertNotIn("pixel_id", values["promoted_object"])
        self.assertEqual(values["targeting"]["user_os"], ["Android"])
        creative = _payload("creative", plan, plan["ads"][0], {})
        story = creative["object_story_spec"]
        self.assertEqual(story["instagram_user_id"], "444")
        self.assertEqual(story["video_data"]["image_hash"], "b" * 32)
        self.assertEqual(story["video_data"]["call_to_action"]["value"]["link"], ad["destination_url"])
        self.assertEqual(creative["name"], "Demo.final")

    def test_preflight_checks_account_asset_associations_without_writes(self):
        plan = prepare_campaign(self.spec)
        responses = {
            "act_123": {"id": "act_123", "account_status": 1, "currency": "USD", "timezone_name": "Etc/UTC"},
            "me/accounts": {"data": [{"id": "789", "tasks": ["ADVERTISE"]}]},
            "act_123/adimages": {"data": [{"hash": "a" * 32, "status": "ACTIVE"}]},
            "act_123/adspixels": {"data": [{"id": "456"}]},
        }
        def get_only(method, path, **kwargs):
            self.assertEqual(method, "GET")
            return responses[path]
        self.provider._call = Mock(side_effect=get_only)
        self.assertEqual(self.provider.preflight(plan)["ad_set_count"], 1)
        responses["act_123/adspixels"]["data"] = []
        with self.assertRaisesRegex(ValueError, "adspixels"):
            self.provider.preflight(plan)
        responses["act_123"]["currency"] = "EUR"
        with self.assertRaisesRegex(ValueError, "currency"):
            self.provider.preflight(plan)

    def test_readback_detects_budget_event_attribution_tracking_and_children_drift(self):
        self.spec["ad_sets"].append(copy.deepcopy(self.spec["ad_sets"][0]))
        self.spec["ad_sets"][1]["name"] = "Second group"
        plan = prepare_campaign(self.spec)
        objects, entities = fake_entities(plan)
        self.provider._call = Mock(side_effect=lambda _, path, **kwargs: entities[path])
        self.provider.verify_staged(plan, objects)
        first = objects["adset:1"]
        creative = objects["creative:1"]
        changes = [
            (first, "daily_budget", 99999),
            (first, "promoted_object", {"pixel_id": "999", "custom_event_type": "PURCHASE"}),
            (first, "attribution_spec", [{"event_type": "CLICK_THROUGH", "window_days": 1}]),
            (first, "bid_amount", 123),
            (first, "end_time", "2099-01-02T00:00:00+00:00"),
            (creative, "url_tags", "utm_source=someone_else"),
            (objects["campaign"] + "/adsets", "data", [{"id": first}, {"id": "999"}]),
            (first + "/ads", "data", [{"id": "999"}]),
        ]
        for path, key, value in changes:
            with self.subTest(key=key):
                original = copy.deepcopy(entities[path])
                entities[path][key] = value
                with self.assertRaisesRegex(ValueError, "differs"):
                    self.provider.verify_staged(plan, objects)
                entities[path] = original

    def test_reference_selects_specific_ad_and_preserves_required_settings(self):
        account = {"id": "act_123", "currency": "USD", "timezone_name": "Etc/UTC", "secret": "DO_NOT_RETURN"}
        campaign = {"id": "11", "account_id": "123", "objective": "OUTCOME_SALES"}
        group = {"id": "22", "account_id": "123", "campaign_id": "11", "destination_type": "WEBSITE",
                 "promoted_object": {"pixel_id": "456", "custom_event_type": "PURCHASE"},
                 "attribution_spec": [{"event_type": "CLICK_THROUGH", "window_days": 7}]}
        ad = {"id": "33", "account_id": "123", "adset_id": "22", "creative": {"id": "44"}}
        creative = {"id": "44", "account_id": "123", "object_story_spec": {"page_id": "789"}, "url_tags": "utm_source=meta"}
        responses = {"act_123": account, "11": campaign, "11/adsets": {"data": [group]},
                     "22/ads": {"data": [ad]}, "44": creative}
        def read(method, path, **kwargs):
            self.assertEqual(method, "GET")
            return responses[path]
        self.provider._call = Mock(side_effect=read)
        result = self.provider.reference_campaign("act_123", "11", "22", "33")
        self.assertEqual(result["ad_sets"][0]["promoted_object"], group["promoted_object"])
        self.assertEqual(result["ads"][0]["creative"]["url_tags"], "utm_source=meta")
        self.assertNotIn("secret", result["account"])
        self.assertNotIn("daily_budget", result["campaign"])
        with self.assertRaisesRegex(ValueError, "not found"):
            self.provider.reference_campaign("act_123", "11", "22", "999")
        campaign["account_id"] = "987"
        with self.assertRaisesRegex(ValueError, "does not belong"):
            self.provider.reference_campaign("act_123", "11")

    def test_demo_ids_distinguish_ad_sets_and_never_fabricate_reference(self):
        self.spec["ad_sets"].append(copy.deepcopy(self.spec["ad_sets"][0]))
        plan = prepare_campaign(self.spec)
        with TemporaryDirectory() as directory:
            demo = DemoProvider(Path(directory) / "demo.json")
            first = demo.create("adset", plan, plan["ad_sets"][0], {"campaign": "demo-campaign"})
            second = demo.create("adset", plan, plan["ad_sets"][1], {"campaign": "demo-campaign"})
            self.assertNotEqual(first, second)
            self.assertIsNone(demo.reference_campaign("act_123", "123")["campaign"])
