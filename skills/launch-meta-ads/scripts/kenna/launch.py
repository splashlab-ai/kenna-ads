"""Persist each Meta write before making it, and keep its result across sessions."""
from __future__ import annotations

import errno
import hashlib
import hmac
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slots(plan):
    yield "campaign", "campaign", None
    if plan.get("schema_version") == 2:
        for ad_set in plan["ad_sets"]:
            yield f"adset:{ad_set['index']}", "adset", ad_set
            for ad in plan["ads"]:
                if ad["ad_set_index"] == ad_set["index"]:
                    yield f"creative:{ad['source_row']}", "creative", ad
                    yield f"ad:{ad['source_row']}", "ad", ad
    else:
        yield "adset", "adset", None
        for ad in plan["ads"]:
            yield f"creative:{ad['source_row']}", "creative", ad
            yield f"ad:{ad['source_row']}", "ad", ad


def object_count(plan):
    ad_set_count = len(plan["ad_sets"]) if plan.get("schema_version") == 2 else 1
    return 1 + ad_set_count + 2 * len(plan["ads"])


def _parents(plan, kind, entry, objects):
    """Resolve each operation's recorded parents without sharing sibling ad sets."""
    if plan.get("schema_version") == 2:
        parents = {"campaign": objects["campaign"]} if "campaign" in objects else {}
        if kind in ("creative", "ad"):
            parents["adset"] = objects[f"adset:{entry['ad_set_index']}"]
    else:
        parents = {name: objects[name] for name in ("campaign", "adset") if name in objects}
    if kind == "ad":
        parents["creative"] = objects[f"creative:{entry['source_row']}"]
    return parents


def _activation_slots(plan):
    # The campaign is the final delivery switch for the entire set.
    for ad in plan["ads"]:
        yield f"ad:{ad['source_row']}", "ad"
    if plan.get("schema_version") == 2:
        for ad_set in plan["ad_sets"]:
            yield f"adset:{ad_set['index']}", "adset"
    else:
        yield "adset", "adset"
    yield "campaign", "campaign"


class LaunchService:
    """Single-user execution with one automatic JSON receipt per launch."""

    def __init__(self, receipt_directory, provider):
        if provider.mode not in ("meta", "demo"):
            raise ValueError("Unsupported execution mode")
        self.mode = provider.mode
        self.provider = provider
        self.directory = Path(receipt_directory)
        if str(receipt_directory) == ":memory:" or self.directory.is_file():
            raise ValueError("Use a persistent receipts directory; existing databases are not imported")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _path(self, plan_id):
        if (not isinstance(plan_id, str) or len(plan_id) != 64
                or any(ch not in "0123456789abcdef" for ch in plan_id)):
            raise ValueError("Invalid plan ID")
        return self.directory / f"{self.mode}-{plan_id}.json"

    @staticmethod
    def _verify_plan(plan):
        content = dict(plan)
        plan_id = content.pop("plan_id", None)
        digest = hashlib.sha256(_encode(content).encode("utf-8")).hexdigest()
        if not isinstance(plan_id, str) or not hmac.compare_digest(digest, plan_id):
            raise ValueError("Plan contents differ from its fingerprint; prepare the plan again")
        return plan_id

    def _read(self, plan_id):
        try:
            record = json.loads(self._path(plan_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError(f"Unknown plan in {self.mode} mode; prepare it first") from None
        except (OSError, ValueError):
            raise ValueError("Receipt cannot be read; keep it and check Meta before retrying") from None
        try:
            if (record["version"] != 1 or record["mode"] != self.mode
                    or self._verify_plan(record["plan"]) != plan_id
                    or not isinstance(record["operations"], list)):
                raise ValueError("Invalid receipt")
        except (KeyError, TypeError, ValueError):
            raise ValueError("Receipt is invalid; keep it and check Meta before retrying") from None
        return record

    def _store(self, record):
        """Replace a complete receipt only after its bytes have reached local storage."""
        path = self._path(record["plan"]["plan_id"])
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                             prefix=".receipt-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            if os.name != "nt":
                descriptor = os.open(self.directory, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @contextmanager
    def _work_lock(self, plan_id):
        """One local launch at a time; the OS releases this lock after a crash."""
        with (self.directory / ".execution.lock").open("a+b") as handle:
            try:
                if os.name == "nt":
                    import msvcrt
                    if handle.seek(0, 2) == 0:
                        handle.write(bytes(1))
                        handle.flush()
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                yield False
            else:
                yield True

    def save(self, plan):
        self._verify_plan(plan)
        plan_id = plan["plan_id"]
        with self._work_lock(plan_id) as acquired:
            if not acquired:
                raise ValueError("Another launch is being executed; wait before preparing another plan")
            if not self._path(plan_id).exists():
                self._store({"version": 1, "mode": self.mode, "plan": plan, "operations": []})
        return self.status(plan_id)

    def _plan(self, plan_id):
        return self._read(plan_id)["plan"]

    def _ops(self, plan_id):
        return self._read(plan_id)["operations"]

    def _preflight(self, plan):
        end = plan.get("end_time")
        if end and datetime.fromisoformat(end) <= datetime.now(timezone.utc):
            raise ValueError("Schedule has ended; prepare a plan with new dates")
        result = self.provider.preflight(plan)
        if isinstance(result, dict) and result.get("ok") is False:
            raise ValueError(f"Provider preflight failed: {result.get('error') or result.get('reason') or 'check account and assets'}")

    def _finish(self, plan_id, action, slot, state, remote_id=None, detail=None):
        record = self._read(plan_id)
        operation = next(op for op in record["operations"]
                         if op["action"] == action and op["slot"] == slot)
        operation.update(state=state, detail=detail, updated_at=_now())
        if remote_id is not None:
            operation["remote_id"] = remote_id
        self._store(record)

    def _write(self, plan_id, action, slot, kind, object_id, apply):
        """Record intent before the API call; unknown outcomes block automatic repeats."""
        record = self._read(plan_id)
        old = next((op for op in record["operations"]
                    if op["action"] == action and op["slot"] == slot), None)
        if old and old["state"] != "rejected":
            return old["remote_id"] if old["state"] == "confirmed" else None
        pending = {"action": action, "slot": slot, "kind": kind, "state": "pending",
                   "remote_id": object_id, "detail": None, "updated_at": _now()}
        if old is None:
            record["operations"].append(pending)
        else:
            old.update(pending)
        self._store(record)
        try:
            result = apply()
            remote_id = object_id if action == "activate" else result
            if not isinstance(remote_id, str) or not remote_id:
                raise ValueError("The provider returned no object ID")
        except Exception as error:
            # A timeout or a failed parse can happen AFTER the provider has acted.
            state = "rejected" if getattr(error, "definitely_not_applied", False) else "uncertain"
            self._finish(plan_id, action, slot, state, detail=str(error))
            return None
        self._finish(plan_id, action, slot, "confirmed", remote_id)
        return remote_id

    def stage(self, plan_id):
        plan = self._plan(plan_id)
        if plan.get("materials_confirmed") is not True:
            raise ValueError("User-selected materials are required before creating any advertising objects")
        with self._work_lock(plan_id) as acquired:
            if not acquired:
                return self.status(plan_id)
            return self._stage(plan)

    def _stage(self, plan):
        plan_id = plan["plan_id"]
        ops = self._ops(plan_id)
        objects = self._objects(ops)
        if len(objects) == object_count(plan):
            # Refresh the current preview even when opening this plan in another session.
            return self.status(plan_id, refresh=True)
        self._preflight(plan)
        for slot, kind, ad in _slots(plan):
            if slot in objects:
                continue
            parents = _parents(plan, kind, ad, objects)
            remote_id = self._write(plan_id, "create", slot, kind, None,
                                    lambda: self.provider.create(kind, plan, ad, parents))
            if not remote_id:
                return self.status(plan_id)
            objects[slot] = remote_id
        return self.status(plan_id, refresh=True)

    @staticmethod
    def _objects(ops):
        return {op["slot"]: op["remote_id"] for op in ops
                if op["action"] == "create" and op["state"] == "confirmed"}

    def _reconcile_activations(self, plan_id, ops):
        """Resolve lost acknowledgements from remote status, even after the schedule ends."""
        for op in ops:
            if op["action"] != "activate" or op["state"] not in ("uncertain", "pending"):
                continue
            reading = self.provider.read(op["kind"], op["remote_id"])
            configured = reading.get("configured_status") or reading.get("status")
            if configured != "ACTIVE":
                return False
            self._finish(plan_id, "activate", op["slot"], "confirmed", op["remote_id"],
                         "Reconciled from provider configured status ACTIVE")
        return True

    def _check_configured_statuses(self, plan, objects, ops):
        activations = {op["slot"] for op in ops
                       if op["action"] == "activate" and op["state"] == "confirmed"}
        for slot, kind in _activation_slots(plan):
            reading = self.provider.read(kind, objects[slot])
            configured = reading.get("configured_status") or reading.get("status")
            effective = reading.get("effective_status")
            blocked = {"DISAPPROVED", "WITH_ISSUES", "PENDING_BILLING_INFO", "DELETED", "ARCHIVED"}
            if effective in blocked or reading.get("issue_codes"):
                raise ValueError(f"{slot}: provider reports {effective!r}, "
                                 f"issues {reading.get('issue_codes') or []}. Review the account before continuing.")
            expected = "ACTIVE" if slot in activations else "PAUSED"
            if configured != expected:
                raise ValueError(f"{slot}: expected configured status {expected}, provider returned {configured!r}. "
                                 "Review the account before continuing.")

    def activate(self, plan_id, confirmation):
        plan = self._plan(plan_id)
        if plan.get("test_only"):
            raise ValueError("This test-only plan cannot be activated")
        if plan.get("creation_status") == "PAUSED":
            raise ValueError("This plan requests PAUSED objects; prepare and review an ACTIVE plan before activation")
        if plan.get("materials_confirmed") is not True:
            raise ValueError("User-selected materials are required before activation")
        if confirmation != f"ACTIVATE {plan_id}":
            raise ValueError("Activation requires the exact confirmation text for this plan")
        with self._work_lock(plan_id) as acquired:
            if not acquired:
                return self.status(plan_id)
            return self._activate(plan)

    def _activate(self, plan):
        plan_id = plan["plan_id"]
        ops = self._ops(plan_id)
        objects = self._objects(ops)
        if len(objects) != object_count(plan):
            raise ValueError("All objects must be staged and previewed before activation")
        slots = list(_activation_slots(plan))
        if not self._reconcile_activations(plan_id, ops):
            return self.status(plan_id, refresh=True)
        ops = self._ops(plan_id)
        if sum(op["action"] == "activate" and op["state"] == "confirmed" for op in ops) == len(slots):
            return self.status(plan_id, refresh=True)
        self._preflight(plan)
        self.provider.verify_staged(plan, objects)
        self._check_configured_statuses(plan, objects, ops)
        for slot, kind in slots:
            if slot == "campaign":
                # An editor can change the account while child activations are in progress.
                # Recheck the spend-bearing configuration before opening the delivery gate.
                self.provider.verify_staged(plan, objects)
                self._check_configured_statuses(plan, objects, self._ops(plan_id))
            object_id = objects[slot]
            if not self._write(plan_id, "activate", slot, kind, object_id,
                               lambda: self.provider.activate(kind, object_id)):
                break
        return self.status(plan_id, refresh=True)

    def reconcile(self, plan_id, slot, remote_id):
        """Adopt a positively identified creation. Never clear a claim to allow a retry."""
        plan = self._plan(plan_id)
        with self._work_lock(plan_id) as acquired:
            if not acquired:
                raise ValueError("This plan is being executed; wait for the current operation")
            ops = self._ops(plan_id)
            prior = next((op for op in ops if op["action"] == "create" and op["slot"] == slot), None)
            if not prior or prior["state"] not in ("uncertain", "pending"):
                raise ValueError("Only an unresolved creation can be reconciled")
            if not isinstance(remote_id, str) or not remote_id:
                raise ValueError("A provider-verified object ID is required")
            for path in self.directory.glob(f"{self.mode}-*.json"):
                linked = self._read(path.stem.removeprefix(self.mode + "-"))
                if any(op["action"] == "create" and op["state"] == "confirmed"
                       and op["remote_id"] == remote_id for op in linked["operations"]):
                    raise ValueError("This object already belongs to a recorded creation")
            _, kind, ad = next(entry for entry in _slots(plan) if entry[0] == slot)
            objects = self._objects(ops)
            parents = _parents(plan, kind, ad, objects)
            self.provider.verify_created(kind, plan, ad, parents, remote_id)
            self._finish(plan_id, "create", slot, "confirmed", remote_id,
                         "User reconciliation verified against provider")
            return self.status(plan_id, refresh=True)

    def _refresh(self, plan_id, plan, objects):
        readings = {}
        for slot, kind, _ in _slots(plan):
            if slot not in objects or kind == "creative":
                continue
            item = {"checked_at": _now()}
            try:
                observed = self.provider.read(kind, objects[slot])
                item["configured_status"] = observed.get("configured_status") or observed.get("status")
                item["effective_status"] = observed.get("effective_status")
                for field in ("issue_codes", "warning_codes"):
                    if observed.get(field):
                        item[field] = observed[field]
            except Exception as error:
                item["read_error"] = str(error)
            if kind == "ad":
                try:
                    item["preview"] = self.provider.preview(objects[slot])
                except Exception as error:
                    item["preview_error"] = str(error)
            readings[slot] = item
        return readings

    def status(self, plan_id, refresh=False):
        record = self._read(plan_id)
        plan, ops = record["plan"], record["operations"]
        objects = self._objects(ops)
        observations = self._refresh(plan_id, plan, objects) if refresh else {}
        ads = []
        for ad in plan["ads"]:
            slot = f"ad:{ad['source_row']}"
            result = {"source_row": ad["source_row"], "ad_name": ad["ad_name"],
                      "ad_id": objects.get(slot), "creative_id": objects.get(f"creative:{ad['source_row']}")}
            if plan.get("schema_version") == 2:
                result.update(ad_set_index=ad["ad_set_index"],
                              adset_id=objects.get(f"adset:{ad['ad_set_index']}"))
            result.update(observations.get(slot, {}))
            if self.mode == "meta" and result["ad_id"]:
                query = urlencode({"act": plan["account_id"].removeprefix("act_"),
                                   "selected_ad_ids": result["ad_id"]})
                result["ads_manager_url"] = "https://adsmanager.facebook.com/adsmanager/manage/ads?" + query
            ads.append(result)
        receipt = {"plan_id": plan_id, "mode": self.mode, "plan": plan, "operations": ops,
                   "objects": objects, "observations": observations, "ads": ads,
                   "receipt_file": str(self._path(plan_id))}
        if plan.get("schema_version") == 2:
            receipt["campaign_id"] = objects.get("campaign")
            receipt["ad_sets"] = [
                {"index": ad_set["index"], "name": ad_set["name"],
                 "adset_id": objects.get(f"adset:{ad_set['index']}")}
                for ad_set in plan["ad_sets"]
            ]
        if any(op["state"] in ("uncertain", "pending") for op in ops):
            state = "needs_reconciliation"
            receipt["recovery"] = (
                "A write is in flight or its result is unknown. Check status after the active worker finishes. "
                "For a timed-out activation, retry activation only after checking the configured status; "
                "Kenna can adopt a confirmed ACTIVE result. For an unresolved creation or interrupted "
                "worker, find the exact creation ID in account activity, then use operator reconciliation. "
                "Do not delete the receipt or start the same launch again to bypass this check."
            )
        elif any(op["state"] == "rejected" for op in ops):
            state = "rejected"
            receipt["recovery"] = "The provider confirmed no change. Correct the reported problem and retry the same step."
        else:
            activated = sum(op["action"] == "activate" for op in ops)
            if activated == sum(1 for _ in _activation_slots(plan)):
                state = "submitted"
            elif activated:
                state = "activating"
            elif len(objects) == object_count(plan):
                state = "staged"
            else:
                state = "staging" if ops else "prepared"
        if (len(objects) == object_count(plan) and state != "submitted"
                and plan.get("creation_status") != "PAUSED" and not plan.get("test_only")):
            receipt["confirmation_text"] = f"ACTIVATE {plan_id}"
        receipt["state"] = state
        return receipt
