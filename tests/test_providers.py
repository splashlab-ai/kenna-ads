import copy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs

from kenna.plan import prepare
from kenna.providers import DemoProvider, MetaProvider, RejectedWrite, _NoRedirect, _payload


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "research.csv"


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.plan = prepare(EXAMPLE.read_text(), materials_confirmed=True)
        self.meta = MetaProvider(token="TEST_BEARER")
        self.ad = self.plan["ads"][0]

    def test_transport_uses_header_and_form_encoding_never_query_token(self):
        self.meta._opener = Mock()
        self.meta._opener.open.return_value = BytesIO(b'{"id":"111"}')
        self.assertEqual(self.meta.create("campaign", self.plan, None, {}), "111")
        req = self.meta._opener.open.call_args.args[0]
        self.assertEqual(req.full_url, f"https://graph.facebook.com/v27.0/{self.plan['account_id']}/campaigns")
        self.assertEqual(req.get_header("Authorization"), "Bearer TEST_BEARER")
        form = parse_qs(req.data.decode())
        self.assertEqual(form["status"], ["PAUSED"])
        self.assertEqual(form["special_ad_categories"], ["[]"])
        self.assertNotIn("TEST_BEARER", str(form))
        self.assertIsNone(_NoRedirect().redirect_request(None))

    def test_transport_redacts_provider_echo_and_distinguishes_retry(self):
        for status, code, expected in [(400, 100, RejectedWrite), (500, 1, RuntimeError)]:
            self.meta._opener = Mock()
            data = BytesIO(json.dumps({"error": {"code": code, "message": "https://SECRET"}}).encode())
            self.meta._opener.open.side_effect = HTTPError("https://SECRET", status, "SECRET", {}, data)
            with self.assertRaises(expected) as raised:
                self.meta.activate("ad", "44")
            self.assertNotIn("SECRET", str(raised.exception))
        self.meta._opener.open.side_effect = URLError("TEST_BEARER")
        with self.assertRaisesRegex(RuntimeError, "Meta transport failed") as raised:
            self.meta.activate("ad", "44")
        self.assertNotIn("TEST_BEARER", str(raised.exception))

    def test_creation_scopes_budget_and_links_by_source_ad(self):
        self.meta._call = Mock(return_value={"id": "7"})
        parents = {"campaign": "11", "adset": "22", "creative": "33"}
        for kind, required in [("campaign", "campaigns"), ("adset", "adsets"),
                               ("creative", "adcreatives"), ("ad", "ads")]:
            self.meta.create(kind, self.plan, self.ad, parents)
            call = self.meta._call.call_args
            self.assertEqual(call.args, ("POST", f"{self.plan['account_id']}/{required}"))
            if kind != "creative":
                self.assertEqual(call.kwargs["status"], "PAUSED")
            if kind == "adset":
                self.assertEqual(call.kwargs["lifetime_budget"], 35000)
                self.assertEqual(call.kwargs["targeting"]["facebook_positions"], ["feed"])
                self.assertEqual(call.kwargs["billing_event"], "IMPRESSIONS")
            else:
                self.assertNotIn("lifetime_budget", call.kwargs)
            if kind == "creative":
                link = call.kwargs["object_story_spec"]["link_data"]
                self.assertEqual(link["image_hash"], self.ad["image_hash"])
                self.assertEqual(link["call_to_action"]["value"]["link"], self.ad["destination_url"])
            if kind == "ad":
                self.assertEqual(call.kwargs["creative"]["creative_id"], "33")

    def test_preflight_handles_pagination_account_page_images_and_schedule(self):
        account = {"id": self.plan["account_id"], "account_status": 1, "currency": "USD",
                   "timezone_name": self.plan["timezone"], "name": "Example"}
        def serve(method, path, **kwargs):
            self.assertEqual(method, "GET")
            if path == self.plan["account_id"]:
                return account
            if path == "me/accounts":
                if "after" not in kwargs:
                    return {"data": [{"id": "5", "tasks": ["ANALYZE"]}],
                            "paging": {"next": "https://bogus.invalid", "cursors": {"after": "c2"}}}
                return {"data": [{"id": self.plan["page_id"], "tasks": ["ADVERTISE"]}]}
            self.assertEqual(path, f"{self.plan['account_id']}/adimages")
            return {"data": [{"hash": h, "status": "ACTIVE"} for h in kwargs["hashes"]]}
        self.meta._call = Mock(side_effect=serve)
        self.assertEqual(self.meta.preflight(self.plan)["image_count"], 2)
        account["currency"] = "EUR"
        with self.assertRaisesRegex(ValueError, "currency"):
            self.meta.preflight(self.plan)
        with self.assertRaisesRegex(ValueError, "passed"):
            self.meta.preflight(dict(self.plan, start_time="2000-12-01T16:00:00+00:00"))

    def test_read_retains_effective_status_and_safe_issue_identifiers(self):
        self.meta._call = Mock(return_value={
            "id": "42", "status": "PAUSED", "effective_status": "DISAPPROVED",
            "issues_info": [{"error_code": 123, "error_message": "PRIVATE", "error_type": "HARD_ERROR"},
                            {"error_code": 999, "error_type": "SOFT_ERROR"}],
        })
        observed = self.meta.read("ad", "42")
        self.assertEqual(observed["effective_status"], "DISAPPROVED")
        self.assertEqual(observed["issue_codes"], [123])
        self.assertEqual(observed["warning_codes"], [999])
        self.assertNotIn("PRIVATE", str(observed))

    def test_no_unsafe_preview_or_missing_ack(self):
        self.meta._call = Mock(return_value={"preview_shareable_link": "https://www.facebook.com.evil.invalid/ad"})
        self.assertIsNone(self.meta.preview("77"))
        self.meta._call.return_value = {"preview_shareable_link": "https://fb.me/adspreview/123"}
        self.assertEqual(self.meta.preview("77"), "https://fb.me/adspreview/123")
        self.meta._call.return_value = {}
        with self.assertRaisesRegex(RuntimeError, "acknowledgement"):
            self.meta.activate("campaign", "77")
        with self.assertRaises(ValueError):
            self.meta.read("ad", "https://example.com/")

    def test_verify_staged_checks_budget_target_creative_and_new_children(self):
        ids = {"campaign": "1", "adset": "2", "creative:2": "32", "creative:3": "33",
               "ad:2": "42", "ad:3": "43"}
        common = {"account_id": self.plan["account_id"][4:]}
        entities = {
            "1": dict(common, id="1", **_payload("campaign", self.plan, None, {})),
            "2": dict(common, id="2", **_payload("adset", self.plan, None, ids)),
            "1/adsets": {"data": [{"id": "2"}]},
            "2/ads": {"data": [{"id": "42"}, {"id": "43"}]},
        }
        for ad in self.plan["ads"]:
            row = ad["source_row"]
            cid, aid = ids[f"creative:{row}"], ids[f"ad:{row}"]
            entities[cid] = dict(common, id=cid, **_payload("creative", self.plan, ad, {}))
            entities[aid] = dict(common, id=aid, name=ad["ad_name"], creative={"id": cid}, adset_id="2")
        self.meta._call = Mock(side_effect=lambda _, path, **kw: entities[path])
        self.meta.verify_staged(self.plan, ids)
        with self.assertRaisesRegex(ValueError, "unplanned child"):
            self.meta.verify_created("adset", self.plan, None, {"campaign": "1"}, "2")
        self.meta.verify_created("creative", self.plan, self.ad, {}, "32")
        entities["42"]["status"] = "ACTIVE"
        with self.assertRaisesRegex(ValueError, "object status"):
            self.meta.verify_created("ad", self.plan, self.ad, {"adset": "2", "creative": "32"}, "42")
        for path, prop, value in [("2", "lifetime_budget", 99999),
                                  ("2", "targeting", {"geo_locations": {"countries": ["DE"]}}),
                                  ("2/ads", "data", [{"id": "42"}, {"id": "43"}, {"id": "999"}]),
                                  ("32", "object_story_spec", {"page_id": "500"}),
                                  ("42", "creative", {"id": "33"})]:
            with self.subTest(prop=prop):
                old = copy.deepcopy(entities[path][prop])
                entities[path][prop] = value
                with self.assertRaisesRegex(ValueError, "differs"):
                    self.meta.verify_staged(self.plan, ids)
                entities[path][prop] = old

    def test_demo_is_durable_and_does_not_emit_fake_external_links(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "demo.json"
            demo = DemoProvider(path)
            ad_id = demo.create("ad", self.plan, self.ad, {"adset": "demo1", "creative": "demo2"})
            self.assertEqual(demo.read("ad", ad_id)["status"], "PAUSED")
            demo.activate("ad", ad_id)
            another = DemoProvider(path)
            self.assertEqual(another.read("ad", ad_id)["status"], "ACTIVE")
            self.assertEqual(demo.accounts()[0]["id"], self.plan["account_id"])
            self.assertIn(self.ad["image_hash"], [r["hash"] for r in demo.assets(self.plan["account_id"])["images"]])
            self.assertIsNone(another.preview(ad_id))
