from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from kenna.plan import MAX_ADS, prepare, prepare_structured


ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN = {"name": "Trail shoes launch", "account_id": "act_100000000001",
            "page_id": "200000000001", "objective": "OUTCOME_TRAFFIC"}
AD_SET = {"name": "US website traffic", "country": "US", "currency": "USD",
          "timezone": "America/Los_Angeles", "lifetime_budget": "350.00",
          "start_time": "2030-06-01T09:00:00-07:00", "end_time": "2030-06-08T09:00:00-07:00"}
ADS = [
    {"name": "Grip", "headline": "Grip on loose trails", "primary_text": "A textured sole for your next trail walk.",
     "image_hash": "1" * 32, "destination_url": "https://example.com/trail-shoes"},
    {"name": "Comfort", "headline": "Comfort on long walks", "primary_text": "A cushioned fit for everyday trail walks.",
     "image_hash": "2" * 32, "destination_url": "https://example.com/trail-shoes"},
]


class NativePlanTests(unittest.TestCase):
    def test_available_assets_still_require_user_selection(self):
        with self.assertRaisesRegex(ValueError, "user must supply or select"):
            prepare_structured(CAMPAIGN, AD_SET, ADS)
        for value in (False, 1, "true", None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "materials_confirmed"):
                prepare_structured(CAMPAIGN, AD_SET, ADS, materials_confirmed=value)

    def test_fileless_input_and_existing_journal_share_one_identity(self):
        expected = prepare((ROOT / "examples/research.csv").read_text(), materials_confirmed=True)
        with patch("kenna.plan.csv.reader", side_effect=AssertionError("unexpected CSV parser")):
            actual = prepare_structured(CAMPAIGN, AD_SET, ADS, materials_confirmed=True)
        self.assertEqual(actual, expected)
        self.assertEqual(actual["budget_minor"], 35000)
        self.assertEqual([ad["source_row"] for ad in actual["ads"]], [2, 3])

    def test_copy_and_image_remain_per_variant_and_change_the_plan_id(self):
        original = prepare_structured(CAMPAIGN, AD_SET, ADS, materials_confirmed=True)
        edited = deepcopy(ADS)
        edited[0]["primary_text"] = 'New shoes, new trails.\n“Try them today.”'
        after_edit = prepare_structured(CAMPAIGN, AD_SET, edited, materials_confirmed=True)
        self.assertNotEqual(original["plan_id"], after_edit["plan_id"])
        self.assertEqual(after_edit["ads"][0]["primary_text"], edited[0]["primary_text"])
        self.assertEqual(after_edit["ads"][1], original["ads"][1])
        self.assertEqual(after_edit["budget_minor"], original["budget_minor"])

    def test_rejects_unknown_missing_or_wrongly_typed_fields(self):
        cases = [
            ({"campaign": {**CAMPAIGN, "bogus": "value"}}, "campaign: unrecognized fields: bogus"),
            ({"campaign": {k: v for k, v in CAMPAIGN.items() if k != "page_id"}}, "campaign: missing required fields: page_id"),
            ({"campaign": {**CAMPAIGN, "page_id": 123}}, "campaign.page_id"),
            ({"ad_set": {**AD_SET, "lifetime_budget": 350.12}}, "ad_set.lifetime_budget"),
            ({"ads": [{**ADS[0], "lifetime_budget": "700"}]}, "ads[0]: unrecognized fields: lifetime_budget"),
            ({"ads": [ADS[0], {**ADS[1], "headline": ""}]}, "ads[1].headline"),
            ({"ads": [None]}, "ads[0]: expected an object"),
            ({"ads": [{**ADS[0], "headline": "text\x00extra"}]}, "ads[0].headline"),
            ({"ads": [{**ADS[0], "headline": "invalid\ud800"}]}, "ads[0].headline"),
        ]
        for overrides, reason in cases:
            with self.subTest(reason=reason), self.assertRaises(ValueError) as result:
                prepare_structured(**{**{"campaign": CAMPAIGN, "ad_set": AD_SET, "ads": ADS}, **overrides}, materials_confirmed=True)
            self.assertIn(reason, str(result.exception))
            self.assertNotIn("CSV", str(result.exception))

    def test_domain_validation_reports_agent_field_paths(self):
        cases = [
            ("campaign", "objective", "OUTCOME_SALES", "campaign.objective"),
            ("campaign", "account_id", "account-1", "campaign.account_id"),
            ("ad_set", "currency", "EUR", "ad_set.currency"),
            ("ad_set", "lifetime_budget", "35e1", "ad_set.lifetime_budget"),
            ("ad_set", "timezone", "Zone/Unknown", "ad_set.timezone"),
            ("ad_set", "start_time", "2030-06-01", "ad_set.start_time"),
            ("ads", "destination_url", "//example.com/", "ads[0].destination_url"),
            ("ads", "image_hash", "wrong", "ads[0].image_hash"),
        ]
        for section, field, value, expected in cases:
            draft = deepcopy({"campaign": CAMPAIGN, "ad_set": AD_SET, "ads": ADS})
            subject = draft[section][0] if section == "ads" else draft[section]
            subject[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError) as error:
                prepare_structured(**draft, materials_confirmed=True)
            self.assertTrue(str(error.exception).startswith(expected + ":"))

    def test_requires_one_to_one_hundred_variants(self):
        for invalid in (None, {}, (), [], [ADS[0]] * (MAX_ADS + 1)):
            with self.subTest(kind=type(invalid)), self.assertRaisesRegex(ValueError, "1 to 100"):
                prepare_structured(CAMPAIGN, AD_SET, invalid, materials_confirmed=True)
        self.assertEqual(len(prepare_structured(CAMPAIGN, AD_SET, [ADS[0]] * MAX_ADS, materials_confirmed=True)["ads"]), MAX_ADS)
