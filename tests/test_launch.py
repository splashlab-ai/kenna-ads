import tempfile
import threading
import unittest
from pathlib import Path

from kenna.launch import LaunchService
from kenna.plan import prepare


class KnownRejection(ValueError):
    definitely_not_applied = True


class Fake:
    mode = "demo"

    def __init__(self):
        self.created = []
        self.activated = []
        self.objects = {}
        self.fail = None

    def preflight(self, plan):
        return {"ok": True}

    def create(self, kind, plan, ad, parents):
        object_id = str(len(self.created) + 11)
        if kind == "ad":
            assert self.objects[parents["creative"]]["kind"] == "creative"
        self.created.append(kind)
        self.objects[object_id] = {"kind": kind, "status": "PAUSED", "effective_status": "PAUSED"}
        if self.fail == kind:
            raise ConnectionError("response lost after write")
        return object_id

    def activate(self, kind, object_id):
        self.activated.append((kind, object_id))
        self.objects[object_id].update(status="ACTIVE", effective_status="PENDING_REVIEW")
        if self.fail == kind:
            raise ConnectionError("response lost after write")

    def read(self, kind, object_id):
        return self.objects[object_id]

    def verify_staged(self, plan, objects):
        if self.fail == "drift":
            raise ValueError("ad set budget differs from preview")

    def verify_created(self, kind, plan, ad, parents, remote_id):
        if remote_id not in self.objects or self.objects[remote_id]["kind"] != kind:
            raise ValueError("candidate does not match")

    def preview(self, ad_id):
        return None


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "receipts"
        self.provider = Fake()
        self.launch = LaunchService(self.path, self.provider)
        self.plan = prepare((Path(__file__).parent.parent / "examples/research.csv").read_text(), materials_confirmed=True)
        self.plan_id = self.plan["plan_id"]
        self.assertEqual(self.launch.save(self.plan)["state"], "prepared")

    def test_success_with_restart_and_approval(self):
        staged = self.launch.stage(self.plan_id)
        self.assertEqual(staged["state"], "staged")
        self.assertEqual(len(staged["ads"]), 2)
        self.assertNotIn("ads_manager_url", staged["ads"][0])
        with self.assertRaisesRegex(ValueError, "exact confirmation"):
            self.launch.activate(self.plan_id, "yes")
        self.assertEqual(self.provider.activated, [])
        self.assertEqual(self.provider.created, ["campaign", "adset", "creative", "ad", "creative", "ad"])
        self.launch = LaunchService(self.path, self.provider)
        self.launch.stage(self.plan_id)
        approval = staged["confirmation_text"]
        activated = self.launch.activate(self.plan_id, approval)
        self.assertEqual(activated["state"], "submitted")
        self.assertTrue(all(a["effective_status"] == "PENDING_REVIEW" for a in activated["ads"]))
        self.assertEqual([kind for kind, _ in self.provider.activated], ["ad", "ad", "adset", "campaign"])
        self.launch.activate(self.plan_id, approval)
        self.assertEqual(len(self.provider.activated), 4)
        self.assertEqual(len(self.provider.created), 6)

    def test_mode_and_immutable_content(self):
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            self.launch.save(dict(self.plan, budget_minor=1))
        other = Fake()
        other.mode = "meta"
        with self.assertRaisesRegex(ValueError, "Unknown plan"):
            LaunchService(self.path, other).stage(self.plan_id)
        self.assertFalse(other.created)
        with self.assertRaisesRegex(ValueError, "staged"):
            self.launch.activate(self.plan_id, f"ACTIVATE {self.plan_id}")

    def test_incomplete_write_is_quarantined_after_restart(self):
        self.provider.fail = "ad"
        receipt = self.launch.stage(self.plan_id)
        self.assertEqual(receipt["state"], "needs_reconciliation")
        self.assertEqual(len(self.provider.created), 4)
        self.provider.fail = None
        other = LaunchService(self.path, self.provider)
        self.assertEqual(other.stage(self.plan_id)["state"], "needs_reconciliation")
        self.assertEqual(len(self.provider.created), 4)

    def test_reconciliation_adopts_existing_object_and_continues(self):
        self.provider.fail = "ad"
        self.launch.stage(self.plan_id)
        self.provider.fail = None
        candidate = next(k for k, v in self.provider.objects.items() if v["kind"] == "ad")
        with self.assertRaisesRegex(ValueError, "already belongs"):
            self.launch.reconcile(self.plan_id, "ad:2", "11")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.launch.reconcile(self.plan_id, "ad:2", "11111")
        self.launch.reconcile(self.plan_id, "ad:2", candidate)
        self.assertEqual(self.launch.stage(self.plan_id)["state"], "staged")
        self.assertEqual(len(self.provider.created), 6)

    def test_reconciles_pending_claim_left_by_interrupted_worker(self):
        create = self.provider.create
        def interrupt(*args):
            create(*args)
            raise KeyboardInterrupt
        self.provider.create = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.launch.stage(self.plan_id)
        relaunched = LaunchService(self.path, self.provider)
        self.assertEqual(relaunched.status(self.plan_id)["state"], "needs_reconciliation")
        self.assertEqual(relaunched.reconcile(self.plan_id, "campaign", "11")["state"], "staging")

    def test_rejected_write_can_resume(self):
        create = self.provider.create

        def reject(kind, *args):
            if kind == "creative":
                raise KnownRejection("invalid image")
            return create(kind, *args)

        self.provider.create = reject
        self.assertEqual(self.launch.stage(self.plan_id)["state"], "rejected")
        self.provider.create = create
        self.assertEqual(self.launch.stage(self.plan_id)["state"], "staged")
        self.assertEqual(len(self.provider.created), 6)

    def test_concurrent_stage_does_not_duplicate(self):
        create = self.provider.create
        entered, release = threading.Event(), threading.Event()

        def blocking(kind, *args):
            if kind == "campaign":
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("test timed out")
            return create(kind, *args)

        self.provider.create = blocking
        result = []
        worker = threading.Thread(target=lambda: result.append(self.launch.stage(self.plan_id)))
        worker.start()
        self.addCleanup(worker.join, 10)
        try:
            self.assertTrue(entered.wait(10))
            second = LaunchService(self.path, self.provider)
            self.assertEqual(second.stage(self.plan_id)["state"], "needs_reconciliation")
            with self.assertRaisesRegex(ValueError, "being executed"):
                second.reconcile(self.plan_id, "campaign", "11")
        finally:
            release.set()
        worker.join(10)
        self.assertEqual(result[0]["state"], "staged")
        self.assertEqual(len(self.provider.created), 6)

    def test_drift_blocks_all_activations(self):
        confirmation = self.launch.stage(self.plan_id)["confirmation_text"]
        self.provider.fail = "drift"
        with self.assertRaisesRegex(ValueError, "budget differs"):
            self.launch.activate(self.plan_id, confirmation)
        self.assertFalse(self.provider.activated)

    def test_ambiguous_activation_reconciled_from_confirmed_object(self):
        confirmation = self.launch.stage(self.plan_id)["confirmation_text"]
        self.provider.fail = "ad"
        self.assertEqual(self.launch.activate(self.plan_id, confirmation)["state"], "needs_reconciliation")
        self.assertEqual(len(self.provider.activated), 1)
        self.provider.fail = None
        self.assertEqual(self.launch.activate(self.plan_id, confirmation)["state"], "submitted")
        self.assertEqual(len(set(self.provider.activated)), 4)
        self.assertEqual(len(self.provider.activated), 4)

    def test_last_campaign_switch_rechecks_budget_after_children_activated(self):
        confirmation = self.launch.stage(self.plan_id)["confirmation_text"]
        def verify(plan, objects):
            if self.provider.activated:
                raise ValueError("budget changed during activation")
        self.provider.verify_staged = verify
        with self.assertRaisesRegex(ValueError, "budget changed during activation"):
            self.launch.activate(self.plan_id, confirmation)
        self.assertEqual([kind for kind, _ in self.provider.activated], ["ad", "ad", "adset"])
        self.assertEqual(self.provider.objects["11"]["status"], "PAUSED")

    def test_disapproval_and_blocking_issues_prevent_activation(self):
        staged = self.launch.stage(self.plan_id)
        ad = self.provider.objects[staged["objects"]["ad:2"]]
        for effective, issues in [("DISAPPROVED", []), ("PAUSED", [100])]:
            ad.update(effective_status=effective, issue_codes=issues, warning_codes=[42])
            with self.assertRaisesRegex(ValueError, "provider reports"):
                self.launch.activate(self.plan_id, staged["confirmation_text"])
        observed = self.launch.status(self.plan_id, refresh=True)["ads"][0]
        self.assertEqual(observed["issue_codes"], [100])
        self.assertEqual(observed["warning_codes"], [42])
        self.assertFalse(self.provider.activated)
        ad["issue_codes"] = []
        self.assertEqual(self.launch.activate(self.plan_id, staged["confirmation_text"])["state"], "submitted")

    def test_read_only_reconciliation_after_start_date(self):
        confirmation = self.launch.stage(self.plan_id)["confirmation_text"]
        self.provider.fail = "campaign"
        self.assertEqual(self.launch.activate(self.plan_id, confirmation)["state"], "needs_reconciliation")
        self.provider.preflight = lambda plan: {"ok": False, "error": "start date has passed"}
        self.assertEqual(self.launch.activate(self.plan_id, confirmation)["state"], "submitted")
        self.assertEqual(len(self.provider.activated), 4)

    def test_externally_active_campaign_blocks_submission(self):
        staged = self.launch.stage(self.plan_id)
        self.provider.objects[staged["objects"]["campaign"]]["status"] = "ACTIVE"
        with self.assertRaisesRegex(ValueError, "expected configured status PAUSED"):
            self.launch.activate(self.plan_id, staged["confirmation_text"])
        self.assertFalse(self.provider.activated)
