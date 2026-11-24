import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kenna.launch import LaunchService
from tests.test_multi_launch import MultiProvider, campaign_plan


def changed_plan(**changes):
    plan = campaign_plan()
    plan.pop("plan_id")
    plan.update(changes)
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    plan["plan_id"] = hashlib.sha256(encoded.encode()).hexdigest()
    return plan


class JsonReceiptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "receipts"
        self.provider = MultiProvider()
        self.service = LaunchService(self.directory, self.provider)
        self.plan = campaign_plan()
        self.plan_id = self.plan["plan_id"]
        self.service.save(self.plan)

    def test_json_is_persisted_before_each_external_write(self):
        create = self.provider.create

        def checked(kind, plan, entry, parents):
            files = list(self.directory.glob("*.json"))
            self.assertEqual(len(files), 1)
            record = json.loads(files[0].read_text())
            self.assertEqual(record["plan"], plan)
            self.assertEqual(record["operations"][-1]["state"], "pending")
            self.assertEqual(record["operations"][-1]["kind"], kind)
            return create(kind, plan, entry, parents)

        self.provider.create = checked
        receipt = self.service.stage(self.plan_id)
        stored = json.loads(Path(receipt["receipt_file"]).read_text())
        self.assertTrue(all(op["state"] == "confirmed" for op in stored["operations"]))
        if os.name != "nt":
            self.assertEqual(Path(receipt["receipt_file"]).stat().st_mode & 0o777, 0o600)

    def test_failed_atomic_replace_prevents_api_call_and_preserves_receipt(self):
        original = self.service.status(self.plan_id)
        with patch("kenna.launch.os.replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.service.stage(self.plan_id)
        self.assertFalse(self.provider.objects)
        self.assertEqual(self.service.status(self.plan_id), original)
        self.assertFalse(list(self.directory.glob(".receipt-*")))

    def test_corrupt_receipt_is_not_replaced_or_executed(self):
        path = Path(self.service.status(self.plan_id)["receipt_file"])
        path.write_text("broken")
        with self.assertRaisesRegex(ValueError, "Receipt cannot be read"):
            self.service.save(self.plan)
        with self.assertRaisesRegex(ValueError, "Receipt cannot be read"):
            self.service.stage(self.plan_id)
        self.assertFalse(self.provider.objects)
        self.assertEqual(path.read_text(), "broken")

    def test_existing_database_file_is_not_treated_as_an_empty_receipt_directory(self):
        existing = self.directory.parent / "old.sqlite3"
        existing.write_bytes(b"SQLite format 3\x00")
        with self.assertRaisesRegex(ValueError, "not imported"):
            LaunchService(existing, self.provider)

    def test_paused_plan_cannot_be_activated(self):
        plan = changed_plan(creation_status="PAUSED")
        self.service.save(plan)
        receipt = self.service.stage(plan["plan_id"])
        self.assertNotIn("confirmation_text", receipt)
        with self.assertRaisesRegex(ValueError, "PAUSED"):
            self.service.activate(plan["plan_id"], "ACTIVATE " + plan["plan_id"])
        self.assertFalse(self.provider.activations)
        self.assertTrue(all(item["status"] == "PAUSED" for item in self.provider.objects.values()))

    def test_test_only_plan_cannot_be_activated_after_restart(self):
        plan = changed_plan(creation_status="ACTIVE", test_only=True, test_account_id="act_123")
        self.service.save(plan)
        receipt = self.service.stage(plan["plan_id"])
        self.assertNotIn("confirmation_text", receipt)
        restarted = LaunchService(self.directory, self.provider)
        with self.assertRaisesRegex(ValueError, "test-only"):
            restarted.activate(plan["plan_id"], "ACTIVATE " + plan["plan_id"])
        self.assertFalse(self.provider.activations)

    def test_unselected_materials_block_before_any_creation(self):
        plan = changed_plan(materials_confirmed=False)
        self.service.save(plan)
        with self.assertRaisesRegex(ValueError, "User-selected materials"):
            self.service.stage(plan["plan_id"])
        self.assertFalse(self.provider.objects)


if __name__ == "__main__":
    unittest.main()
