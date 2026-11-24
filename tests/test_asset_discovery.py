"""Read-only discovery for advertisers without a reference campaign."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call

from kenna.providers import AuthExpired, DemoProvider, MetaProvider


class AssetDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.provider = MetaProvider(token="private-test-token")
        self.data = {
            "me/accounts": [{"id": "201", "name": "My Page", "tasks": ["ADVERTISE"],
                             "access_token": "never-return-this"},
                            {"id": "202", "name": "Unusable Page", "tasks": ["ANALYZE"]}],
            "act_101/adimages": [{"hash": "a" * 32, "name": "Selected image", "status": "ACTIVE",
                                  "url": "private-url"},
                                 {"hash": "b" * 32, "name": "Deleted image", "status": "DELETED"}],
            "act_101/adspixels": [{"id": "301", "name": "Shop Pixel", "owner_business": {"id": "secret"}}],
            "act_101/advertisable_applications": [{"id": "401", "name": "My App", "secret": "private-app-data"}],
        }
        self.provider._call = Mock(side_effect=lambda method, path, **kwargs: {"data": self.data[path]})

    def test_reads_selected_account_edges_and_returns_only_selection_fields(self):
        result = self.provider.assets("act_101")
        self.assertEqual(result, {
            "pages": [{"id": "201", "name": "My Page"}],
            "images": [{"hash": "a" * 32, "name": "Selected image"}],
            "pixels": [{"id": "301", "name": "Shop Pixel"}],
            "applications": [{"id": "401", "name": "My App"}],
            "discovery_errors": {},
        })
        self.provider._call.assert_has_calls([
            call("GET", "me/accounts", fields="id,name,tasks", limit=100),
            call("GET", "act_101/adimages", fields="hash,name,status", limit=100),
            call("GET", "act_101/adspixels", fields="id,name", limit=100),
            call("GET", "act_101/advertisable_applications", fields="id,name", limit=100),
        ])
        self.assertEqual(self.provider._call.call_count, 4)

    def test_optional_permission_failure_preserves_other_collections_without_raw_error(self):
        def read(method, path, **kwargs):
            if path.endswith("/advertisable_applications"):
                raise RuntimeError("denied token=private-test-token raw-url=private-url")
            return {"data": self.data[path]}
        self.provider._call.side_effect = read
        result = self.provider.assets("act_101")
        self.assertEqual(result["applications"], [])
        self.assertEqual(result["pixels"], [{"id": "301", "name": "Shop Pixel"}])
        self.assertEqual(len(result["pages"]), 1)
        self.assertEqual(len(result["images"]), 1)
        self.assertEqual(set(result["discovery_errors"]), {"applications"})
        self.assertEqual(result["discovery_errors"]["applications"]["code"], "read_failed")
        self.assertNotIn("private-", json.dumps(result))

    def test_successful_empty_collection_is_distinct_from_failed_collection(self):
        self.data["act_101/adspixels"] = []
        result = self.provider.assets("act_101")
        self.assertEqual(result["pixels"], [])
        self.assertNotIn("pixels", result["discovery_errors"])

    def test_page_failure_does_not_discard_account_images_or_conversion_assets(self):
        def read(method, path, **kwargs):
            if path == "me/accounts":
                raise RuntimeError("unexpected private provider response")
            return {"data": self.data[path]}
        self.provider._call.side_effect = read
        result = self.provider.assets("act_101")
        self.assertEqual(result["pages"], [])
        self.assertIn("pages", result["discovery_errors"])
        self.assertEqual(len(result["images"]), 1)
        self.assertEqual(len(result["pixels"]), 1)
        self.assertEqual(len(result["applications"]), 1)

    def test_auth_expiry_propagates_for_reconnection(self):
        def read(method, path, **kwargs):
            if path.endswith("/adspixels"):
                raise AuthExpired("Reconnect your Meta account.")
            return {"data": self.data[path]}
        self.provider._call.side_effect = read
        with self.assertRaisesRegex(AuthExpired, "Reconnect"):
            self.provider.assets("act_101")
        self.assertFalse(any(item.args[1].endswith("/advertisable_applications")
                             for item in self.provider._call.call_args_list))

    def test_discovery_follows_existing_cursor_pagination_not_response_url(self):
        def read(method, path, **kwargs):
            if path.endswith("/advertisable_applications"):
                if kwargs.get("after") == "opaque-next":
                    return {"data": [{"id": "402", "name": "Second App"}]}
                return {"data": self.data[path],
                        "paging": {"next": "https://untrusted.invalid/never-follow",
                                   "cursors": {"after": "opaque-next"}}}
            return {"data": self.data[path]}
        self.provider._call.side_effect = read
        result = self.provider.assets("act_101")
        self.assertEqual([item["id"] for item in result["applications"]], ["401", "402"])
        self.provider._call.assert_any_call("GET", "act_101/advertisable_applications",
                                           fields="id,name", limit=100, after="opaque-next")
        self.assertTrue(all(item.args[1].startswith(("act_101/", "me/"))
                            for item in self.provider._call.call_args_list))

    def test_partial_pagination_failure_is_not_reported_as_complete_inventory(self):
        def read(method, path, **kwargs):
            if path.endswith("/adspixels"):
                if kwargs.get("after"):
                    raise RuntimeError("page failed with sensitive response")
                return {"data": self.data[path],
                        "paging": {"next": "ignored", "cursors": {"after": "next-pixel"}}}
            return {"data": self.data[path]}
        self.provider._call.side_effect = read
        result = self.provider.assets("act_101")
        self.assertEqual(result["pixels"], [])
        self.assertIn("pixels", result["discovery_errors"])
        self.assertEqual(len(result["applications"]), 1)

    def test_invalid_account_is_rejected_before_network(self):
        with self.assertRaises(ValueError):
            self.provider.assets("me")
        self.provider._call.assert_not_called()

    def test_demo_has_named_fictional_conversion_assets(self):
        with TemporaryDirectory() as directory:
            result = DemoProvider(Path(directory) / "demo.json").assets("act_100000000001")
        self.assertEqual(result["pixels"], [{"id": "300000000001", "name": "Demo Pixel"}])
        self.assertEqual(result["applications"], [{"id": "400000000001", "name": "Demo App"}])
        self.assertEqual(result["discovery_errors"], {})
