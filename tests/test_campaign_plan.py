from copy import deepcopy
import hashlib
import json
import unittest

from kenna.campaign_plan import prepare_campaign, validate_campaign


def website_spec():
    """An invented purchase draft for validation, with no connection to a live account."""
    return {
        "project": "Example Studio", "account_id": "act_100000000001", "account_name": "Demo account",
        "currency": "USD", "timezone": "America/Los_Angeles", "creation_status": "PAUSED",
        "materials_confirmed": True,
        "campaign": {
            "name": "Example Studio | US | Website purchase | November 2030",
            "objective": "OUTCOME_SALES", "budget_mode": "ABO",
            "bid_strategy": "LOWEST_COST_WITHOUT_CAP", "special_ad_categories": [],
        },
        "ad_sets": [{
            "name": "US_all_18-65_all_broad_1", "budget": {"type": "lifetime", "amount": "350"},
            "start_time": "2030-11-01T09:00:00-07:00", "end_time": "2030-11-08T09:00:00-08:00",
            "destination_type": "WEBSITE", "optimization_goal": "OFFSITE_CONVERSIONS",
            "promoted_object": {"pixel_id": "300000000001", "custom_event_type": "PURCHASE"},
            "attribution_spec": [{"event_type": "CLICK_THROUGH", "window_days": 7},
                                 {"event_type": "VIEW_THROUGH", "window_days": 1}],
            "targeting": {"countries": ["US"], "excluded_countries": [], "age_min": 18, "age_max": 65,
                          "genders": [], "audience_type": "broad", "interests": [],
                          "custom_audiences": [], "excluded_custom_audiences": [], "device": "all",
                          "placements": "facebook_instagram", "advantage_audience": 0},
            "ads": [{"filename": "Studio preview.new.1.png", "page_id": "200000000001",
                     "image_hash": "a" * 32, "primary_text": "Create your next animation.",
                     "headline": "From prompt to animation", "call_to_action": "SHOP_NOW",
                     "destination_url": "https://example.com/studio?utm_source=meta"}],
        }],
    }


def app_spec(platform="Android", goal="APP_INSTALLS"):
    spec = website_spec()
    spec["campaign"]["objective"] = "OUTCOME_APP_PROMOTION"
    group = spec["ad_sets"][0]
    group.update(destination_type="APP", optimization_goal=goal)
    store = ("https://play.google.com/store/apps/details?id=com.example.studio"
             if platform == "Android" else "https://apps.apple.com/us/app/studio/id123456789")
    group["promoted_object"] = {"application_id": "400000000001", "object_store_url": store}
    if goal != "APP_INSTALLS":
        group["promoted_object"]["custom_event_type"] = "PURCHASE"
    group["attribution_spec"] = [{"event_type": "CLICK_THROUGH", "window_days": 1}]
    group["targeting"]["device"] = platform
    group["ads"][0].update(destination_url=store, call_to_action="INSTALL_MOBILE_APP")
    if platform == "iOS":
        spec["campaign"].update(is_skadnetwork_attribution=False,
                               promoted_object={"application_id": "400000000001", "object_store_url": store})
    return spec


class CampaignPlanTests(unittest.TestCase):
    def test_user_material_selection_is_required_before_plan_creation(self):
        for selection in (None, False, 1, "true"):
            spec = website_spec()
            if selection is None:
                del spec["materials_confirmed"]
            else:
                spec["materials_confirmed"] = selection
            with self.subTest(selection=selection):
                report = validate_campaign(spec)
                self.assertFalse(report["valid"])
                self.assertTrue(any(item["path"] == "spec.materials_confirmed" for item in report["errors"]))
                with self.assertRaises(ValueError):
                    prepare_campaign(spec)
        self.assertIs(prepare_campaign(website_spec())["materials_confirmed"], True)

    def test_confirmation_does_not_replace_actual_creative_assets(self):
        spec = website_spec()
        del spec["ad_sets"][0]["ads"][0]["image_hash"]
        report = validate_campaign(spec)
        self.assertFalse(report["valid"])
        self.assertIn("spec.ad_sets[0].ads[0]", report["missing_fields"])
        self.assertIn("select media", report["errors"][0]["message"])
        spec["ad_sets"][0]["ads"] = []
        self.assertFalse(validate_campaign(spec)["valid"])

    def test_multi_adset_abo_counts_budget_once_per_group_and_derives_names(self):
        spec = website_spec()
        second = deepcopy(spec["ad_sets"][0])
        second["name"] = "US_all_18-65_all_broad_2"
        second["budget"]["amount"] = "150.25"
        second["ads"].append(deepcopy(second["ads"][0]))
        spec["ad_sets"].append(second)
        plan = prepare_campaign(spec)
        self.assertEqual(plan["schema_version"], 2)
        self.assertEqual(plan["budget_minor"], 50025)
        self.assertEqual([ad["ad_set_index"] for ad in plan["ads"]], [1, 2, 2])
        self.assertEqual([ad["source_row"] for ad in plan["ads"]], [1, 2, 3])
        self.assertEqual(plan["ads"][0]["ad_name"], "Studio preview.new.1")
        self.assertNotIn("ads", plan["ad_sets"][0])
        self.assertNotIn("minor", spec["ad_sets"][0]["budget"])
        data = {key: value for key, value in plan.items() if key != "plan_id"}
        wire = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        self.assertEqual(plan["plan_id"], hashlib.sha256(wire.encode()).hexdigest())

    def test_cbo_has_one_shared_budget_for_multiple_groups(self):
        spec = website_spec()
        spec["campaign"].update(budget_mode="CBO", budget={"type": "daily", "amount": "40"})
        del spec["ad_sets"][0]["budget"]
        del spec["ad_sets"][0]["end_time"]
        spec["ad_sets"].append(deepcopy(spec["ad_sets"][0]))
        plan = prepare_campaign(spec)
        self.assertEqual(plan["budget_totals"], {"daily": 4000, "lifetime": 0})
        self.assertIsNone(plan["end_time"])
        self.assertTrue(all("budget" not in group for group in plan["ad_sets"]))

    def test_daily_and_lifetime_budgets_are_never_summed_together(self):
        spec = website_spec()
        other = deepcopy(spec["ad_sets"][0])
        other["budget"] = {"type": "daily", "amount": "50"}
        spec["ad_sets"].append(other)
        plan = prepare_campaign(spec)
        self.assertEqual(plan["budget_type"], "mixed")
        self.assertIsNone(plan["budget_minor"])
        self.assertEqual(plan["budget_totals"], {"daily": 5000, "lifetime": 35000})

    def test_jpy_uses_integer_account_units(self):
        spec = website_spec()
        spec["currency"] = "JPY"
        spec["ad_sets"][0]["budget"]["amount"] = "35000"
        self.assertEqual(prepare_campaign(spec)["budget_minor"], 35000)
        spec["ad_sets"][0]["budget"]["amount"] = "350.25"
        self.assertFalse(validate_campaign(spec)["valid"])

    def test_conversion_target_matches_selected_lane(self):
        for platform in ("Android", "iOS"):
            for goal in ("APP_INSTALLS", "OFFSITE_CONVERSIONS", "APP_INSTALLS_AND_OFFSITE_CONVERSIONS", "VALUE"):
                with self.subTest(platform=platform, goal=goal):
                    self.assertTrue(validate_campaign(app_spec(platform, goal))["valid"])
        spec = app_spec()
        spec["ad_sets"][0]["targeting"]["device"] = "iOS"
        self.assertIn("targeting.device", validate_campaign(spec)["errors"][0]["path"])
        spec = app_spec()
        spec["ad_sets"][0]["promoted_object"]["pixel_id"] = "999"
        self.assertIn("pixel_id", validate_campaign(spec)["errors"][0]["path"])

    def test_ios_requires_explicit_campaign_attribution_and_same_app(self):
        spec = app_spec("iOS")
        del spec["campaign"]["is_skadnetwork_attribution"]
        self.assertIn("spec.campaign.is_skadnetwork_attribution", validate_campaign(spec)["missing_fields"])
        spec = app_spec("iOS")
        spec["campaign"]["promoted_object"]["application_id"] = "999"
        self.assertIn("same iOS app", validate_campaign(spec)["errors"][0]["message"])

    def test_app_creative_cannot_point_at_another_app(self):
        spec = app_spec()
        spec["ad_sets"][0]["ads"][0]["destination_url"] = "https://play.google.com/store/apps/details?id=com.other.app"
        self.assertIn("promoted app", validate_campaign(spec)["errors"][0]["message"])

    def test_cost_and_roas_values_use_correct_scaling(self):
        spec = website_spec()
        spec["campaign"].update(bid_strategy="COST_CAP", bid_amount="12.34")
        self.assertEqual(prepare_campaign(spec)["campaign"]["bid_amount_minor"], 1234)
        spec["campaign"].update(bid_strategy="LOWEST_COST_WITH_MIN_ROAS", roas_goal="1.2345")
        del spec["campaign"]["bid_amount"]
        self.assertFalse(validate_campaign(spec)["valid"])
        spec["ad_sets"][0]["optimization_goal"] = "VALUE"
        self.assertEqual(prepare_campaign(spec)["campaign"]["bid_constraints"], {"roas_average_floor": 12345})

    def test_worldwide_dsa_and_exclusions(self):
        spec = website_spec()
        target = spec["ad_sets"][0]["targeting"]
        del target["countries"]
        target.update(worldwide=True, excluded_countries=["CN"])
        self.assertIn("dsa_beneficiary", validate_campaign(spec)["missing_fields"][0])
        spec["ad_sets"][0].update(dsa_beneficiary="Example Studio", dsa_payor="Example Studio")
        self.assertTrue(validate_campaign(spec)["valid"])

    def test_required_fields_are_collected_for_agent_followup(self):
        report = validate_campaign({"campaign": {}, "ad_sets": []})
        self.assertFalse(report["valid"])
        self.assertIn("spec.project", report["missing_fields"])
        self.assertIn("spec.account_id", report["missing_fields"])
        self.assertIn("spec.campaign.name", report["missing_fields"])

    def test_material_edit_changes_plan_fingerprint(self):
        spec = website_spec()
        old = prepare_campaign(spec)["plan_id"]
        spec["ad_sets"][0]["ads"][0]["primary_text"] += " New version."
        self.assertNotEqual(prepare_campaign(spec)["plan_id"], old)

    def test_valid_video_uses_existing_video_and_thumbnail(self):
        spec = website_spec()
        ad = spec["ad_sets"][0]["ads"][0]
        del ad["image_hash"]
        ad.update(filename="Studio preview.1.mp4", video_id="500000000001", thumbnail_hash="B" * 32)
        self.assertEqual(prepare_campaign(spec)["ads"][0]["thumbnail_hash"], "b" * 32)
        del ad["thumbnail_hash"]
        self.assertIn("thumbnail_hash", validate_campaign(spec)["missing_fields"][0])

    def test_invalid_combinations_and_types_have_paths(self):
        cases = [
            (lambda s: s.update(currency="ZZZ"), "spec.currency"),
            (lambda s: s["campaign"].update(budget={"type": "daily", "amount": "1"}), "spec.campaign.budget"),
            (lambda s: s["ad_sets"][0]["budget"].update(amount="1e3"), "spec.ad_sets[0].budget.amount"),
            (lambda s: s["ad_sets"][0].update(start_time="2030-11-01T09:00:00-08:00"), "start_time"),
            (lambda s: s["ad_sets"][0]["targeting"].update(age_min=True), "age_min"),
            (lambda s: s["ad_sets"][0]["targeting"].update(countries=["US", "US"]), "countries"),
            (lambda s: s["ad_sets"][0]["targeting"].update(excluded_countries=["US"]), "excluded_countries"),
            (lambda s: s["ad_sets"][0]["ads"][0].update(name="renamed"), "name"),
            (lambda s: s["ad_sets"][0]["ads"][0].update(destination_url="https://user:pass@example.com"), "destination_url"),
            (lambda s: s["ad_sets"][0]["ads"][0].update(video_id="999"), "ads[0]"),
            (lambda s: s["campaign"].update(bid_amount="1"), "bid_amount"),
            (lambda s: s.update(access_token="fake"), "access_token"),
        ]
        for edit, path in cases:
            with self.subTest(path=path):
                spec = website_spec()
                edit(spec)
                report = validate_campaign(spec)
                self.assertFalse(report["valid"])
                self.assertTrue(any(path in error["path"] for error in report["errors"]))


if __name__ == "__main__":
    unittest.main()
