import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from kenna.launch import LaunchService, _activation_slots, object_count


def campaign_plan():
    plan = {
        "schema_version": 2,
        "materials_confirmed": True,
        "account_id": "act_123",
        "end_time": None,
        "ad_sets": [{"index": 1, "name": "Android"}, {"index": 2, "name": "iOS"}],
        "ads": [
            {"source_row": 1, "ad_set_index": 1, "ad_name": "Android A"},
            {"source_row": 2, "ad_set_index": 1, "ad_name": "Android B"},
            {"source_row": 3, "ad_set_index": 2, "ad_name": "iOS A"},
        ],
    }
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    plan["plan_id"] = hashlib.sha256(encoded.encode()).hexdigest()
    return plan


class MultiProvider:
    mode = "meta"

    def __init__(self):
        self.objects = {}
        self.activations = []
        self.fail_create = None
        self.fail_activate = None
        self.verify_calls = 0

    def preflight(self, plan):
        return {"ok": True}

    def create(self, kind, plan, entry, parents):
        object_id = str(100 + len(self.objects))
        self.objects[object_id] = {
            "kind": kind, "entry": entry, "parents": dict(parents),
            "status": "PAUSED", "effective_status": "PAUSED",
        }
        if kind in ("creative", "ad"):
            group = self.objects[parents["adset"]]["entry"]
            if group["index"] != entry["ad_set_index"]:
                raise AssertionError("Ad was attached to another ad set")
        if (kind, entry and entry.get("index", entry.get("source_row"))) == self.fail_create:
            raise ConnectionError("Creation response lost")
        return object_id

    def verify_created(self, kind, plan, entry, parents, remote_id):
        actual = self.objects[remote_id]
        if (actual["kind"], actual["entry"], actual["parents"]) != (kind, entry, parents):
            raise ValueError("Recovery candidate does not match the operation")

    def activate(self, kind, object_id):
        self.activations.append((kind, object_id))
        self.objects[object_id].update(status="ACTIVE", effective_status="PENDING_REVIEW")
        if object_id == self.fail_activate:
            raise ConnectionError("Activation response lost")

    def verify_staged(self, plan, objects):
        self.verify_calls += 1

    def read(self, kind, object_id):
        return self.objects[object_id]

    def preview(self, ad_id):
        return None


class MultiLaunchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "receipts"
        self.provider = MultiProvider()
        self.service = LaunchService(self.path, self.provider)
        self.plan = campaign_plan()
        self.plan_id = self.plan["plan_id"]
        self.service.save(self.plan)

    def test_distinct_groups_restart_and_campaign_last(self):
        receipt = self.service.stage(self.plan_id)
        self.assertEqual(receipt["state"], "staged")
        self.assertEqual(len(receipt["objects"]), object_count(self.plan))
        self.assertEqual(object_count(self.plan), 9)
        self.assertEqual(receipt["campaign_id"], receipt["objects"]["campaign"])
        self.assertEqual(len(receipt["ad_sets"]), 2)
        self.assertNotEqual(receipt["ad_sets"][0]["adset_id"], receipt["ad_sets"][1]["adset_id"])
        for ad in receipt["ads"]:
            self.assertEqual(ad["adset_id"], receipt["objects"][f"adset:{ad['ad_set_index']}"])
            self.assertIn("ads_manager_url", ad)

        resumed = LaunchService(self.path, self.provider)
        resumed.stage(self.plan_id)
        activated = resumed.activate(self.plan_id, receipt["confirmation_text"])
        self.assertEqual(activated["state"], "submitted")
        expected = [(kind, receipt["objects"][slot]) for slot, kind in _activation_slots(self.plan)]
        self.assertEqual(self.provider.activations, expected)
        self.assertEqual([kind for kind, _ in expected], ["ad", "ad", "ad", "adset", "adset", "campaign"])
        self.assertEqual(self.provider.verify_calls, 2)
        resumed.activate(self.plan_id, receipt["confirmation_text"])
        self.assertEqual(len(self.provider.objects), 9)
        self.assertEqual(len(self.provider.activations), 6)

    def test_lost_second_group_creation_is_adopted_with_right_parent(self):
        self.provider.fail_create = ("adset", 2)
        uncertain = self.service.stage(self.plan_id)
        self.assertEqual(uncertain["state"], "needs_reconciliation")
        self.assertNotIn("adset:2", uncertain["objects"])
        self.assertEqual(len(self.provider.objects), 7)
        self.provider.fail_create = None
        resumed = LaunchService(self.path, self.provider)
        self.assertEqual(resumed.stage(self.plan_id)["state"], "needs_reconciliation")
        self.assertEqual(len(self.provider.objects), 7)
        resumed.reconcile(self.plan_id, "adset:2", "106")
        receipt = resumed.stage(self.plan_id)
        self.assertEqual(receipt["state"], "staged")
        self.assertEqual(receipt["ads"][2]["adset_id"], "106")
        self.assertEqual(len(self.provider.objects), 9)

    def test_lost_second_group_ad_has_correct_recovery_lineage(self):
        self.provider.fail_create = ("ad", 3)
        self.service.stage(self.plan_id)
        self.provider.fail_create = None
        self.service.reconcile(self.plan_id, "ad:3", "108")
        self.assertEqual(self.service.stage(self.plan_id)["state"], "staged")
        self.assertEqual(len(self.provider.objects), 9)

    def test_lost_adset_activation_is_reconciled_once(self):
        staged = self.service.stage(self.plan_id)
        self.provider.fail_activate = staged["objects"]["adset:2"]
        receipt = self.service.activate(self.plan_id, staged["confirmation_text"])
        self.assertEqual(receipt["state"], "needs_reconciliation")
        self.assertEqual(len(self.provider.activations), 5)
        self.assertEqual(self.provider.objects[staged["objects"]["campaign"]]["status"], "PAUSED")
        self.provider.fail_activate = None
        receipt = self.service.activate(self.plan_id, staged["confirmation_text"])
        self.assertEqual(receipt["state"], "submitted")
        self.assertEqual(len(self.provider.activations), 6)

    def test_second_group_drift_keeps_campaign_paused(self):
        staged = self.service.stage(self.plan_id)

        def verify(plan, objects):
            if self.provider.activations:
                raise ValueError("Second group's targeting changed")

        self.provider.verify_staged = verify
        with self.assertRaisesRegex(ValueError, "targeting changed"):
            self.service.activate(self.plan_id, staged["confirmation_text"])
        self.assertEqual(len(self.provider.activations), 5)
        self.assertEqual(self.provider.objects[staged["objects"]["campaign"]]["status"], "PAUSED")


if __name__ == "__main__":
    unittest.main()
