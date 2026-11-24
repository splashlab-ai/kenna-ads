"""Exercise the actual local entry point with isolated, offline account state."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from kenna.media import MAX_IMAGE_BYTES
from tests.test_media import PNG
from tests.test_campaign_workflow import campaign_spec


ROOT = Path(__file__).resolve().parents[1]


class LocalCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.env = {"PATH": os.environ["PATH"], "KENNA_MODE": "demo",
                    "KENNA_STATE_DIR": str(self.directory / "state")}

    def run_cli(self, *arguments, payload=None, succeeds=True):
        result = subprocess.run([sys.executable, str(ROOT / "kenna_agent.py"), *arguments],
                                input=json.dumps(payload) if payload is not None else "",
                                text=True, capture_output=True, env=self.env, timeout=15)
        if succeeds:
            self.assertEqual(0, result.returncode, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(0, result.returncode)
        return result.stderr

    def test_user_selected_file_upload_then_paused_launch_via_stdin(self):
        selected = self.directory / "selected creative.png"
        selected.write_bytes(base64.b64decode(PNG))
        uploaded = self.run_cli("upload-image", "act_100000000001", str(selected))
        spec = campaign_spec()
        spec["creation_status"] = "PAUSED"
        for group in spec["ad_sets"]:
            ad = group["ads"][0]
            ad.pop("video_id")
            ad.pop("thumbnail_hash")
            ad.update(filename=selected.name, image_hash=uploaded["image_hash"])
        prepared = self.run_cli("prepare-campaign", payload=spec)
        staged = self.run_cli("stage", prepared["plan_id"])
        self.assertEqual("staged", staged["state"])
        self.assertTrue(staged["activation_disabled"])
        self.assertNotIn("confirmation_text", staged)
        self.assertIn("PAUSED", self.run_cli("activate", prepared["plan_id"],
                                            "--confirm", "ACTIVATE " + prepared["plan_id"], succeeds=False))
        latest = self.run_cli("status", prepared["plan_id"], "--refresh")
        self.assertEqual(staged["objects"], latest["objects"])
        self.assertTrue(Path(latest["receipt_file"]).is_file())
        self.assertFalse(list(self.directory.rglob("*.sqlite*")))

    def test_missing_material_selection_and_assets_block_before_creating(self):
        spec = campaign_spec()
        spec.pop("materials_confirmed")
        result = self.run_cli("validate-campaign", payload=spec)
        self.assertFalse(result["valid"])
        self.assertIn("materials_confirmed", self.run_cli("prepare-campaign", payload=spec, succeeds=False))
        spec["materials_confirmed"] = True
        spec["ad_sets"][0]["ads"][0].pop("video_id")
        self.run_cli("prepare-campaign", payload=spec, succeeds=False)
        self.assertFalse(list((self.directory / "state" / "receipts").glob("*.json")))

    def test_image_path_must_exist_and_match_supported_media(self):
        self.run_cli("upload-image", "act_100000000001", str(self.directory / "missing.png"), succeeds=False)
        invalid = self.directory / "invalid.png"
        invalid.write_text("this is not an image")
        self.run_cli("upload-image", "act_100000000001", str(invalid), succeeds=False)
        oversized = self.directory / "big.png"
        with oversized.open("wb") as stream:
            stream.truncate(MAX_IMAGE_BYTES + 1)
        self.assertIn("30 MB", self.run_cli("upload-image", "act_100000000001", str(oversized), succeeds=False))

    def test_test_only_receipt_stays_blocked_after_environment_removed(self):
        self.env["KENNA_TEST_ACCOUNT_ID"] = "act_100000000001"
        spec = campaign_spec()
        spec["creation_status"] = "ACTIVE"
        prepared = self.run_cli("prepare-campaign", payload=spec)
        self.assertTrue(prepared["plan"]["test_only"])
        self.run_cli("stage", prepared["plan_id"])
        self.env.pop("KENNA_TEST_ACCOUNT_ID")
        self.assertIn("prohibits activation", self.run_cli("activate", prepared["plan_id"],
                      "--confirm", "ACTIVATE " + prepared["plan_id"], succeeds=False))

    def test_test_mode_rejects_previously_prepared_non_test_plan(self):
        spec = campaign_spec()
        spec["creation_status"] = "ACTIVE"
        prepared = self.run_cli("prepare-campaign", payload=spec)
        self.env["KENNA_TEST_ACCOUNT_ID"] = spec["account_id"]
        self.assertIn("prepared in test mode", self.run_cli("stage", prepared["plan_id"], succeeds=False))
        self.assertEqual({}, self.run_cli("status", prepared["plan_id"])["objects"])

    def test_demo_package_cli_stays_offline_with_real_mode_in_environment(self):
        from scripts.install import build
        package = build(ROOT, self.directory / "marketplace", demo=True)
        result = subprocess.run([sys.executable, str(package / "kenna_agent.py"), "accounts"],
                                text=True, capture_output=True, timeout=15,
                                env={**self.env, "KENNA_MODE": "meta"})
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("demo", json.loads(result.stdout)["mode"])

    def test_old_server_and_approval_commands_are_absent(self):
        for command in ("serve", "approve", "configure-approval"):
            self.assertIn("invalid choice", self.run_cli(command, succeeds=False))
