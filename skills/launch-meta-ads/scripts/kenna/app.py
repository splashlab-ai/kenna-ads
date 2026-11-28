"""Local CLI operations, also exposed by the optional stdio MCP adapter."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from .launch import LaunchService
from .plan import prepare, prepare_structured
from .providers import AuthExpired, DemoProvider, MetaProvider


class Application:
    def __init__(self, state_dir, provider, test_account_id=None):
        self.directory = Path(state_dir)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (self.directory / "launches.sqlite3").exists():
            raise ValueError("This directory contains v0.3 SQLite receipts. Keep them and use v0.3 to "
                             "finish existing plans. Select a fresh KENNA_STATE_DIR for new plans; "
                             "do not recreate unresolved old launches.")
        if test_account_id is not None and not re.fullmatch(r"act_[0-9]+", test_account_id):
            raise ValueError("KENNA_TEST_ACCOUNT_ID must be the confirmed full act_ account ID.")
        self.test_account_id = test_account_id
        self.provider = provider
        self.journal = LaunchService(self.directory / "receipts", provider)

    def connection_status(self):
        if self.provider.mode == "demo":
            return {"mode": "demo", "connected": False, "status": "demo",
                    "message": "Offline simulation. No Meta advertising account is connected."}
        result = self.provider.connection_status()
        if self.test_account_id:
            result = {**result, "test_account_id": self.test_account_id, "activation_disabled": True}
        return result

    def start_meta_connection(self):
        if self.provider.mode == "demo":
            raise ValueError("The offline demo does not use Meta credentials.")
        from .auth_form import start_token_form
        return start_token_form(self.directory)

    def connect_meta_token(self, token):
        if self.provider.mode == "demo":
            raise ValueError("The offline demo does not use Meta credentials.")
        return self.provider.login.save_token(token)

    def _write_account(self, account_id):
        if self.test_account_id and account_id != self.test_account_id:
            raise ValueError("Test mode only permits writes to the confirmed test account " + self.test_account_id)

    def _save(self, plan):
        self._write_account(plan["account_id"])
        if self.test_account_id:
            plan = {key: value for key, value in plan.items() if key != "plan_id"}
            plan.update(test_only=True, test_account_id=self.test_account_id)
            encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            plan["plan_id"] = hashlib.sha256(encoded.encode()).hexdigest()
        return self._decorate(self.journal.save(plan))

    def prepare_launch(self, campaign, ad_set, ads, *, materials_confirmed=False):
        return self._save(prepare_structured(campaign, ad_set, ads, materials_confirmed=materials_confirmed))

    def validate_campaign(self, spec):
        from .campaign_plan import validate_campaign
        return validate_campaign(spec)

    def prepare_campaign(self, spec):
        from .campaign_plan import prepare_campaign
        return self._save(prepare_campaign(spec))

    def reference_campaign(self, account_id, campaign_id, adset_id=None, ad_id=None):
        return {"mode": self.provider.mode, **self.provider.reference_campaign(
            account_id, campaign_id, adset_id=adset_id, ad_id=ad_id)}

    def upload_ad_image(self, account_id, filename, image_base64):
        self._write_account(account_id)
        return self.provider.upload_ad_image(account_id, filename, image_base64)

    def upload_ad_image_file(self, account_id, path):
        self._write_account(account_id)
        return self.provider.upload_ad_image_file(account_id, path)

    def upload_ad_video_file(self, account_id, file_path):
        self._write_account(account_id)
        return self.provider.upload_ad_video_file(account_id, file_path)

    def ad_video_status(self, account_id, video_id):
        return self.provider.ad_video_status(account_id, video_id)

    def accounts(self):
        return {"mode": self.provider.mode, "accounts": self.provider.accounts()}

    def assets(self, account_id):
        return {"mode": self.provider.mode, "account_id": account_id, **self.provider.assets(account_id)}

    def prepare(self, csv_text, mapping=None, *, materials_confirmed=False):
        if mapping is not None:
            from .intake import map_csv
            csv_text = map_csv(csv_text, mapping)
        return self._save(prepare(csv_text, materials_confirmed=materials_confirmed))

    def stage(self, plan_id):
        receipt = self.journal.status(plan_id)
        self._write_account(receipt["plan"]["account_id"])
        if self.test_account_id and not receipt["plan"].get("test_only"):
            raise ValueError("Test mode requires a plan prepared in test mode. Check existing objects "
                             "before preparing a fresh test plan; do not reuse a non-test plan.")
        return self._decorate(self.journal.stage(plan_id))

    def status(self, plan_id, refresh=False):
        return self._decorate(self.journal.status(plan_id, refresh=refresh))

    def activate(self, plan_id, confirmation):
        receipt = self.journal.status(plan_id)
        if self.test_account_id or receipt["plan"].get("test_only"):
            raise ValueError("Test mode prohibits activation. All test ads must remain PAUSED.")
        if receipt["plan"].get("creation_status") == "PAUSED":
            raise ValueError("This plan requests PAUSED. Prepare and confirm a new ACTIVE plan to enable delivery.")
        if confirmation != f"ACTIVATE {plan_id}":
            raise ValueError("After the user approves this exact plan and budget, supply ACTIVATE <plan_id>.")
        return self._decorate(self.journal.activate(plan_id, confirmation))

    def _decorate(self, receipt):
        plan = receipt["plan"]
        if plan.get("schema_version") == 2:
            from .campaign_review import campaign_summary
            receipt["summary"] = campaign_summary(plan)
        else:
            amount = plan["budget_minor"]
            receipt["summary"] = {
                "shared_lifetime_budget": f"{plan['currency']} {amount // 100:,}.{amount % 100:02d}",
                "ad_count": len(plan["ads"]), "budget_level": "one ad set",
                "account": plan["account_id"], "page": plan["page_id"], "country": plan["country"],
                "from": plan["start_time"], "until": plan["end_time"], "account_timezone": plan["timezone"],
                "placement": "Facebook Feed", "goal": "Website traffic / link clicks",
                "audience_age": "18–65+", "cta": "Learn More", "special_ad_categories": [],
            }
        disabled = bool(self.test_account_id or plan.get("test_only") or plan.get("creation_status") == "PAUSED")
        receipt["activation_disabled"] = disabled
        if disabled:
            receipt.pop("confirmation_text", None)
        return receipt


class ConnectedMeta:
    """Use the current local credential for each Meta request."""
    mode = "meta"

    def __init__(self, login):
        self.login = login

    def connection_status(self):
        info = self.login.status()
        return {"mode": "meta", "status": "credential_available" if info.get("connected") else "authorization_required", **info}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        def call(*args, **kwargs):
            credential = self.login.token()
            try:
                return getattr(MetaProvider(token=credential), name)(*args, **kwargs)
            except AuthExpired:
                self.login.invalidate(credential)
                raise
        return call


def state_directory():
    return Path(os.getenv("KENNA_STATE_DIR") or Path.home() / ".local" / "state" / "kenna-ads")


def make_application(login=None):
    mode = os.getenv("KENNA_MODE", "meta")
    directory = state_directory()
    if mode == "demo":
        provider = DemoProvider(directory / "demo.json")
    elif mode == "meta":
        if login is None:
            from .desktop_auth import DesktopAuth
            login = DesktopAuth(directory)
        provider = ConnectedMeta(login)
    else:
        raise ValueError("KENNA_MODE must be demo or meta.")
    return Application(directory, provider, test_account_id=os.getenv("KENNA_TEST_ACCOUNT_ID") or None)
