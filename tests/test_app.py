"""Local execution, review identity, and no-spend test boundaries."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kenna.app import Application
from kenna.providers import DemoProvider


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "research.csv"
ACCOUNT = "act_100000000001"


class FakeRemote(DemoProvider):
    mode = "meta"


class AppTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.directory = Path(self.work.name)
        self.provider = FakeRemote(self.directory / "objects.json")
        self.app = Application(self.directory, self.provider)
        self.plan_id = self.app.prepare(EXAMPLE.read_text(), materials_confirmed=True)["plan_id"]
        self.confirm = f"ACTIVATE {self.plan_id}"

    def test_activation_requires_matching_reviewed_plan_and_is_repeatable(self):
        with self.assertRaises(ValueError):
            self.app.activate(self.plan_id, self.confirm)
        receipt = self.app.stage(self.plan_id)
        self.assertNotIn("operator_approval", receipt)
        with self.assertRaisesRegex(ValueError, "ACTIVATE"):
            self.app.activate(self.plan_id, "ACTIVATE another-plan")
        self.assertEqual("submitted", self.app.activate(self.plan_id, self.confirm)["state"])
        self.assertEqual("submitted", self.app.activate(self.plan_id, self.confirm)["state"])

    def test_unknown_creation_stops_retries_and_survives_restart(self):
        with patch.object(self.provider, "create", side_effect=RuntimeError("timeout")) as create:
            result = self.app.stage(self.plan_id)
            self.assertEqual("needs_reconciliation", result["state"])
            self.app.stage(self.plan_id)
            create.assert_called_once()
        reopened = Application(self.directory, self.provider)
        result = reopened.status(self.plan_id)
        self.assertEqual("needs_reconciliation", result["state"])
        self.assertNotIn("recovery_url", result)
        record = json.loads(Path(result["receipt_file"]).read_text())
        self.assertEqual(record["operations"][0]["state"], "uncertain")

    def test_new_budget_requires_its_own_confirmation(self):
        self.app.stage(self.plan_id)
        changed = EXAMPLE.read_text().replace(",350", ",250")
        other = self.app.prepare(changed, materials_confirmed=True)["plan_id"]
        self.assertNotEqual(self.plan_id, other)
        self.app.stage(other)
        with self.assertRaisesRegex(ValueError, "ACTIVATE"):
            self.app.activate(other, self.confirm)

    def test_test_account_rejects_other_account_before_any_write(self):
        guarded = Application(self.directory, self.provider, test_account_id="act_999")
        with patch.object(self.provider, "create") as create:
            with self.assertRaises(ValueError):
                guarded.stage(self.plan_id)
            create.assert_not_called()
        with patch.object(self.provider, "upload_ad_image") as upload:
            with self.assertRaises(ValueError):
                guarded.upload_ad_image(ACCOUNT, "selected.png", "ignored")
            upload.assert_not_called()

    def test_test_only_plan_cannot_activate_after_guard_is_removed(self):
        guarded = Application(self.directory, self.provider, test_account_id=ACCOUNT)
        receipt = guarded.prepare(EXAMPLE.read_text(), materials_confirmed=True)
        self.assertTrue(receipt["plan"]["test_only"])
        self.assertEqual(receipt["plan"]["test_account_id"], ACCOUNT)
        self.assertNotEqual(receipt["plan_id"], self.plan_id)
        plan_id = receipt["plan_id"]
        staged = guarded.stage(plan_id)
        self.assertEqual(staged["state"], "staged")
        self.assertTrue(all(ad["configured_status"] == "PAUSED" for ad in staged["ads"]))
        unguarded = Application(self.directory, self.provider)
        with patch.object(self.provider, "activate") as activate:
            for app in (guarded, unguarded):
                with self.assertRaises(ValueError):
                    app.activate(plan_id, f"ACTIVATE {plan_id}")
            activate.assert_not_called()

    def test_test_guard_also_blocks_activation_of_preexisting_live_plan(self):
        self.app.stage(self.plan_id)
        guarded = Application(self.directory, self.provider, test_account_id=ACCOUNT)
        with patch.object(self.provider, "activate") as activate:
            with self.assertRaises(ValueError):
                guarded.activate(self.plan_id, self.confirm)
            activate.assert_not_called()
