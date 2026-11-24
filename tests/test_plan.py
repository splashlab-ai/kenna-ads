import csv
import hashlib
import io
import json
from pathlib import Path
import unittest

from kenna.plan import COLUMNS, prepare


EXAMPLE = (Path(__file__).resolve().parents[1] / "examples" / "research.csv").read_text()


def rows():
    return list(csv.DictReader(io.StringIO(EXAMPLE)))


def render(variants, columns=COLUMNS):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=columns)
    writer.writeheader()
    writer.writerows(variants)
    return out.getvalue()


class PlanTests(unittest.TestCase):
    def test_imported_spreadsheet_does_not_implicitly_select_assets(self):
        with self.assertRaisesRegex(ValueError, "user must supply or select"):
            prepare(EXAMPLE)
        with self.assertRaisesRegex(ValueError, "materials_confirmed"):
            prepare(EXAMPLE, materials_confirmed=False)

    def test_two_variants_share_budget_and_map_to_source_rows(self):
        plan = prepare(EXAMPLE, materials_confirmed=True)
        self.assertEqual(plan["budget_minor"], 35000)
        self.assertEqual(plan["budget_type"], "lifetime")
        self.assertEqual([ad["source_row"] for ad in plan["ads"]], [2, 3])
        self.assertEqual([ad["ad_name"] for ad in plan["ads"]], ["Grip", "Comfort"])
        self.assertEqual(plan["start_time"], "2030-06-01T09:00:00-07:00")
        for ad in plan["ads"]:
            self.assertNotIn("budget_minor", ad)

    def test_delivery_and_version_participate_in_confirmation_hash(self):
        base = prepare(EXAMPLE, materials_confirmed=True)
        self.assertEqual(base["schema_version"], 1)
        self.assertEqual(base["delivery"]["facebook_positions"], ["feed"])
        self.assertEqual(base["delivery"]["optimization_goal"], "LINK_CLICKS")
        self.assertEqual(base["delivery"]["billing_event"], "IMPRESSIONS")
        self.assertEqual(base["delivery"]["special_ad_categories"], [])
        base["delivery"]["facebook_positions"].append("video_feeds")
        self.assertEqual(prepare(EXAMPLE, materials_confirmed=True)["delivery"]["facebook_positions"], ["feed"])
        original_id = base.pop("plan_id")
        modified = json.dumps(base, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.assertNotEqual(original_id, hashlib.sha256(modified.encode()).hexdigest())

    def test_canonical_hash_is_stable_across_equivalent_csv_and_changes_with_content(self):
        plan = prepare(EXAMPLE, materials_confirmed=True)
        source = rows()
        source[1]["budget_amount"] = "350"
        self.assertEqual(plan, prepare("\ufeff" + render(source, tuple(reversed(COLUMNS))), materials_confirmed=True))
        source[1]["primary_text"] = "Second edition, featuring “Hike”"
        changed = prepare(render(source), materials_confirmed=True)
        self.assertNotEqual(plan["plan_id"], changed["plan_id"])
        published_id = changed.pop("plan_id")
        canonical = json.dumps(changed, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(published_id, hashlib.sha256(canonical.encode()).hexdigest())

    def test_invalid_or_changed_group_fields_identify_source(self):
        failures = {
            "budget_amount": ["0", "1.001", "NaN", "1e2", "349.99"],
            "budget_type": ["daily"], "currency": ["EUR"], "objective": ["OUTCOME_SALES"],
            "account_id": ["act_0", "act_100000000002"], "page_id": ["1.23456E10"],
            "timezone": ["Earth/Unknown"],
            "start_time": ["2030-06-01T09:00:00", "2030-06-01T09:00:00-08:00", "2030-06-01T09:00:00-06:60"],
            "end_time": ["2030-05-01T09:00:00-07:00"], "country": ["ZZ", "CN"],
            "campaign_name": ["second"], "adset_name": ["second"],
        }
        for key, values in failures.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    data = rows()
                    data[1][key] = value
                    with self.assertRaisesRegex(ValueError, f"row 3, {key}"):
                        prepare(render(data), materials_confirmed=True)

    def test_bad_ad_fields_do_not_create_a_plan(self):
        for key, value in (
            ("image_hash", "https://example.com/banner.jpg"), ("image_hash", ""),
            ("destination_url", "javascript:alert(1)"), ("destination_url", "//example.com"),
            ("destination_url", "https://u:p@example.com"), ("destination_url", "https://exa mple.com"),
            ("destination_url", "https://example.com:abc"), ("destination_url", "https://exa!.com"),
            ("headline", "   "), ("primary_text", ""),
        ):
            with self.subTest(key=key, value=value):
                data = rows()
                data[0][key] = value
                with self.assertRaisesRegex(ValueError, f"row 2, {key}"):
                    prepare(render(data), materials_confirmed=True)

    def test_invalid_csv_header_and_ragged_rows_have_actionable_errors(self):
        header = ",".join(COLUMNS)
        for text, why in (
            ("", "missing columns"), (header, "no ad variants"),
            (header + ",ad_name", "duplicate columns"),
            (header + ",audience", "unrecognized columns"),
            (header + "\nfoo", "expected 17 fields, found 1"),
            (header + '\n"unfinished', "CSV row"),
        ):
            with self.subTest(why=why):
                with self.assertRaisesRegex(ValueError, why):
                    prepare(text, materials_confirmed=True)

    def test_source_rows_follow_spreadsheet_even_for_multiline_copy(self):
        data = rows()
        data[0]["primary_text"] = 'First line.\n"Second", final.'
        raw = render(data)
        header, rest = raw.split("\n", 1)
        plan = prepare(header + "\n\n" + rest, materials_confirmed=True)
        self.assertEqual([ad["source_row"] for ad in plan["ads"]], [3, 4])
        self.assertEqual(plan["ads"][0]["primary_text"], data[0]["primary_text"])

    def test_dst_fold_offsets_represent_distinct_instants(self):
        data = rows()[:1]
        data[0].update(start_time="2026-11-01T01:30:00-07:00", end_time="2026-11-01T01:15:00-08:00")
        self.assertEqual(prepare(render(data), materials_confirmed=True)["end_time"], "2026-11-01T01:15:00-08:00")
        data[0].update(start_time="2026-03-08T02:30:00-08:00", end_time="2026-03-09T01:30:00-07:00")
        with self.assertRaisesRegex(ValueError, "UTC offset does not match"):
            prepare(render(data), materials_confirmed=True)

    def test_cents_roundtrip_without_float(self):
        data = rows()[:1]
        data[0]["budget_amount"] = "19.99"
        self.assertEqual(prepare(render(data), materials_confirmed=True)["budget_minor"], 1999)


if __name__ == "__main__":
    unittest.main()
