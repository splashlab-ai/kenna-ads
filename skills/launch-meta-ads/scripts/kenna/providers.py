"""Meta Marketing API v27.0 and an offline, persistent rehearsal provider."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .media import image_bytes, read_image_file
from .plan import delivery_settings

API_ROOT = "https://graph.facebook.com/v27.0/"
EDGES = {"campaign": "campaigns", "adset": "adsets", "creative": "adcreatives", "ad": "ads"}
PAGE_TASKS = {"ADVERTISE", "MANAGE", "PROFILE_PLUS_ADVERTISE", "PROFILE_PLUS_FULL_CONTROL"}
ACCOUNT_FIELDS = "id,name,account_status,currency,timezone_name"


class RejectedWrite(ValueError):
    """Meta explicitly rejected the request before applying it."""
    definitely_not_applied = True


class AuthExpired(RejectedWrite):
    """Meta rejected the credential and did not authorize the operation."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never send the bearer token to a redirected URL.


def _object_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value):
        raise ValueError("Expected a numeric Meta object ID.")
    return value


def _account(value):
    if not isinstance(value, str) or not re.fullmatch(r"act_[0-9]+", value):
        raise ValueError("Expected a Meta account ID in act_123 format.")
    return value


def _wire(values):
    return urlencode({
        key: value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
        for key, value in values.items()
    })


def _instant(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("Expected an ISO timestamp with an explicit UTC offset.")
    return dt.astimezone(timezone.utc)


def _payload(kind, plan, ad, parents):
    if plan.get("schema_version") == 2:
        from .campaign_provider import payload
        return payload(kind, plan, ad, parents)
    delivery = plan["delivery"]
    if delivery != delivery_settings():
        raise ValueError("Unsupported delivery settings in this plan.")
    if kind == "campaign":
        return {"name": plan["campaign_name"], "objective": plan["objective"],
                "special_ad_categories": delivery["special_ad_categories"], "buying_type": delivery["buying_type"],
                "is_adset_budget_sharing_enabled": False, "status": "PAUSED"}
    if kind == "adset":
        return {
            "name": plan["adset_name"], "campaign_id": parents["campaign"],
            "billing_event": delivery["billing_event"], "optimization_goal": delivery["optimization_goal"],
            "bid_strategy": delivery["bid_strategy"], "destination_type": delivery["destination_type"],
            "lifetime_budget": plan["budget_minor"], "start_time": plan["start_time"],
            "end_time": plan["end_time"], "status": "PAUSED",
            "targeting": {"geo_locations": {"countries": [plan["country"]]},
                          "age_min": delivery["age_min"], "age_max": delivery["age_max"],
                          "targeting_automation": {"advantage_audience": delivery["advantage_audience"]},
                          "publisher_platforms": delivery["publisher_platforms"],
                          "facebook_positions": delivery["facebook_positions"]},
        }
    if kind == "creative":
        return {
            "name": ad["ad_name"],
            "object_story_spec": {"page_id": plan["page_id"], "link_data": {
                "image_hash": ad["image_hash"], "link": ad["destination_url"],
                "message": ad["primary_text"], "name": ad["headline"],
                "call_to_action": {"type": delivery["call_to_action_type"], "value": {"link": ad["destination_url"]}},
            }},
        }
    if kind == "ad":
        return {"name": ad["ad_name"], "adset_id": parents["adset"],
                "creative": {"creative_id": parents["creative"]}, "status": "PAUSED"}
    raise ValueError("Unsupported Meta object type.")


class _ImageUploads:
    def upload_ad_image(self, account_id, filename, image_base64):
        _account(account_id)
        return self._upload_image(account_id, filename, image_bytes(filename, image_base64))

    def upload_ad_image_file(self, account_id, path):
        _account(account_id)
        filename, data = read_image_file(path)
        return self._upload_image(account_id, filename, data)


class MetaProvider(_ImageUploads):
    """Single-account operator credentials. Authentication stays in the transport."""
    mode = "meta"

    def __init__(self, token=None):
        credential = os.environ.get("KENNA_META_ACCESS_TOKEN", "") if token is None else token
        self._token = credential.strip()
        if not self._token:
            raise ValueError("Set KENNA_META_ACCESS_TOKEN in the operator's environment.")
        self._opener = build_opener(_NoRedirect())

    def _call(self, method, path, **values):
        # Paths are built exclusively from validated IDs and local edge constants.
        url = API_ROOT + path
        data = _wire(values)
        if method == "GET":
            url += "?" + data
        request = Request(url, method=method, data=data.encode() if method == "POST" else None,
                          headers={"Authorization": "Bearer " + self._token,
                                   "Content-Type": "application/x-www-form-urlencoded"})
        return self._request_json(request)

    def _request_json(self, request, *, timeout=30):
        try:
            with self._opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as exc:
            try:
                body = json.load(exc)
                details = body.get("error", {}) if isinstance(body, dict) else {}
                code = details.get("code") if isinstance(details, dict) else None
                subcode = details.get("error_subcode") if isinstance(details, dict) else None
            except (OSError, HTTPException, ValueError):
                code, subcode = None, None
            # Some error bodies echo request parameters, signed URLs or token values.
            label = f"Meta rejected the request (HTTP {exc.code}"
            if type(code) is int:
                label += f", code {code}"
            if type(subcode) is int:
                label += f", subcode {subcode}"
            label += ")."
            hints = {10: " Check the app's advertising permissions.",
                     100: " Review the submitted fields and account requirements.",
                     190: " Reconnect your Meta account.",
                     200: " Check the account and Page permissions."}
            if type(code) is int:
                label += hints.get(code, "")
            if exc.code in (400, 401, 403) and code == 190:
                raise AuthExpired(label) from None
            if request.get_method() == "POST" and exc.code in (400, 401, 403) and code in (10, 100, 200):
                raise RejectedWrite(label) from None
            raise RuntimeError(label) from None
        except (OSError, HTTPException, URLError, ValueError) as exc:
            raise RuntimeError(f"Meta transport failed ({type(exc).__name__}); verify remote status.") from None
        if not isinstance(result, dict) or "error" in result:
            raise RuntimeError("Meta returned an unexpected response. Verify remote status.")
        return result

    def _rows(self, path, fields, **filters):
        """Follow only opaque cursor values, never an API-provided URL."""
        seen = set()
        while True:
            result = self._call("GET", path, fields=fields, limit=100, **filters)
            rows = result.get("data")
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("Unexpected Meta collection response.")
            yield from rows
            paging = result.get("paging") or {}
            if not paging.get("next"):
                return
            cursor = paging.get("cursors", {}).get("after")
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                raise ValueError("Meta pagination could not be completed.")
            seen.add(cursor)
            filters["after"] = cursor

    def accounts(self):
        return [{k: row[k] for k in ACCOUNT_FIELDS.split(",") if k in row}
                for row in self._rows("me/adaccounts", ACCOUNT_FIELDS)]

    def _pages(self):
        for row in self._rows("me/accounts", "id,name,tasks"):
            if PAGE_TASKS.intersection(row.get("tasks") or []):
                yield {"id": row["id"], "name": row.get("name", "")}

    def assets(self, account_id):
        account_id = _account(account_id)
        result = {"pages": [], "images": [], "pixels": [], "applications": [], "discovery_errors": {}}

        def named(rows):
            return [{"id": _object_id(str(row["id"])), "name": row.get("name", "")} for row in rows]

        collections = {
            "pages": lambda: named(self._pages()),
            "images": lambda: [{"hash": row["hash"], "name": row.get("name", "")}
                               for row in self._rows(account_id + "/adimages", "hash,name,status")
                               if row.get("status") != "DELETED"],
            "pixels": lambda: named(self._rows(account_id + "/adspixels", "id,name")),
            "applications": lambda: named(self._rows(account_id + "/advertisable_applications", "id,name")),
        }
        for collection, read in collections.items():
            try:
                result[collection] = read()
            except AuthExpired:
                raise  # Reconnection is required; do not disguise it as an empty asset list.
            except Exception:
                # A failed edge must not discard useful results or expose provider error details.
                result["discovery_errors"][collection] = {
                    "code": "read_failed",
                    "message": "Could not read this collection. Check Meta permissions and connectivity. "
                               "This does not establish that the account has no such assets.",
                }
        return result

    def reference_campaign(self, account_id, campaign_id, adset_id=None, ad_id=None):
        from .campaign_provider import reference_campaign
        return reference_campaign(self, account_id, campaign_id, adset_id, ad_id)

    def _upload_image(self, account_id, filename, data):
        boundary = secrets.token_hex(24)
        mime_type = "image/png" if filename.lower().endswith(".png") else "image/jpeg"
        prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="filename"; filename="{filename}"\r\n'
                  f'Content-Type: {mime_type}\r\n\r\n').encode("utf-8")
        suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
        # urllib sends each part separately without copying the image into an encoded form.
        request = Request(API_ROOT + account_id + "/adimages", method="POST", data=(prefix, data, suffix),
                          headers={"Authorization": "Bearer " + self._token,
                                   "Content-Type": f"multipart/form-data; boundary={boundary}",
                                   "Content-Length": str(len(prefix) + len(data) + len(suffix))})
        try:
            result = self._request_json(request, timeout=300)
        except RuntimeError:
            raise ValueError("The upload outcome is unknown. Check the target account's images before retrying.") from None
        images = result.get("images")
        if isinstance(images, dict) and len(images) == 1:
            image = next(iter(images.values()))
            digest = image.get("hash") if isinstance(image, dict) else None
            if isinstance(digest, str) and re.fullmatch("[0-9a-fA-F]{32}", digest):
                return {"mode": self.mode, "account_id": account_id, "image_hash": digest.lower(),
                        "filename": filename}
        raise ValueError("Meta returned no verified image hash. Check the account's images before retrying.")

    def upload_ad_video_file(self, account_id, file_path):
        from .video_upload import upload_video
        return upload_video(self, _account(account_id), file_path)

    def ad_video_status(self, account_id, video_id):
        from .video_upload import video_status
        account_id = _account(account_id)
        video_id = _object_id(video_id)
        for row in self._rows(account_id + "/advideos", "id,status"):
            if row.get("id") == video_id:
                return {"mode": self.mode, "account_id": account_id, "video_id": video_id,
                        "video_status": video_status(row)}
        raise ValueError("The selected video is not visible in this ad account. Check its ID and account access.")

    def preflight(self, plan):
        if plan.get("schema_version") == 2:
            from .campaign_provider import preflight
            return preflight(self, plan)
        if plan.get("delivery") != delivery_settings():
            raise ValueError("Unsupported delivery settings in this plan.")
        account_id = _account(plan["account_id"])
        _object_id(plan["page_id"])
        if _instant(plan["start_time"]) <= datetime.now(timezone.utc):
            raise ValueError("The planned start time has passed. Prepare a new schedule.")
        if _instant(plan["end_time"]) <= _instant(plan["start_time"]):
            raise ValueError("The end time must follow the start time.")
        if (plan["budget_type"], plan["currency"], plan["objective"]) != ("lifetime", "USD", "OUTCOME_TRAFFIC"):
            raise ValueError("This release supports USD lifetime budgets for website traffic.")
        actual = self._call("GET", account_id, fields=ACCOUNT_FIELDS)
        if (actual.get("id"), str(actual.get("account_status")), actual.get("currency"),
            actual.get("timezone_name")) != (account_id, "1", plan["currency"], plan["timezone"]):
            raise ValueError("Meta account, active status, currency or timezone differs from the plan.")
        if not any(row["id"] == plan["page_id"] for row in self._pages()):
            raise ValueError("The authorized identity lacks an advertising task on the selected Page.")
        wanted = {ad["image_hash"].lower() for ad in plan["ads"]}
        ordered = sorted(wanted)
        for index in range(0, len(ordered), 25):
            hashes = ordered[index:index + 25]
            rows = self._rows(account_id + "/adimages", "hash,status", hashes=hashes)
            found = {row["hash"].lower() for row in rows if row.get("status") != "DELETED"}
            if set(hashes) - found:
                raise ValueError("Some selected images were not found in the active account library.")
        return {"mode": self.mode, "account_id": account_id, "account_name": actual.get("name"),
                "page_id": plan["page_id"], "image_count": len(wanted)}

    def create(self, kind, plan, ad, parents):
        payload = _payload(kind, plan, ad, parents)
        response = self._call("POST", _account(plan["account_id"]) + "/" + EDGES[kind], **payload)
        return _object_id(response.get("id"))

    def activate(self, kind, obj_id):
        if kind not in ("campaign", "adset", "ad"):
            raise ValueError("Only a campaign, ad set or ad may be activated.")
        result = self._call("POST", _object_id(obj_id), status="ACTIVE")
        if result.get("success") is not True:
            raise RuntimeError("Meta activation returned no acknowledgement. Verify remote status.")

    def read(self, kind, obj_id):
        fields = "id,name,status" if kind == "creative" else "id,name,status,effective_status"
        if kind not in EDGES:
            raise ValueError("Unsupported object type.")
        requested = fields if kind == "creative" else fields + ",issues_info"
        result = self._call("GET", _object_id(obj_id), fields=requested)
        if result.get("id") != obj_id:
            raise ValueError("Meta returned an unexpected object ID.")
        observation = {key: result[key] for key in fields.split(",") if key in result}
        for issue in result.get("issues_info") or []:
            if not isinstance(issue, dict):
                continue
            severity = issue.get("error_type")
            group = "warning_codes" if severity in ("SOFT_ERROR", "WARNING") else "issue_codes"
            code = issue.get("error_code")
            observation.setdefault(group, []).append(code if type(code) is int else "UNSPECIFIED")
        return observation

    def preview(self, ad_id):
        result = self._call("GET", _object_id(ad_id), fields="preview_shareable_link")
        link = result.get("preview_shareable_link")
        if not isinstance(link, str):
            return None
        try:
            parsed = urlsplit(link)
        except ValueError:
            return None
        if self._token in link or any(key.lower() == "access_token" for key, _ in parse_qsl(parsed.query)):
            return None
        allowed_hosts = {"www.facebook.com", "facebook.com", "fb.me", "business.facebook.com"}
        if (parsed.scheme == "https" and parsed.netloc in allowed_hosts and
                not any(char.isspace() for char in link)):
            return link
        return None

    def _child_ids(self, parent, edge):
        return {row["id"] for row in self._rows(_object_id(parent) + "/" + edge, "id")}

    def _verify_object(self, kind, plan, ad, parents, remote_id, *, recover):
        if plan.get("schema_version") == 2:
            from .campaign_provider import verify_object
            return verify_object(self, kind, plan, ad, parents, remote_id, recover=recover)
        fields = {
            "campaign": "objective,special_ad_categories,buying_type,daily_budget,lifetime_budget,is_adset_budget_sharing_enabled",
            "adset": "campaign_id,billing_event,optimization_goal,bid_strategy,destination_type,lifetime_budget,start_time,end_time,targeting",
            "ad": "adset_id,creative", "creative": "object_story_spec",
        }
        actual = self._call("GET", _object_id(remote_id), fields="id,account_id,name,status," + fields[kind])
        expected = _payload(kind, plan, ad, parents)

        def check(matches, component):
            if not matches:
                raise ValueError(f"Staged {component} differs from the approved plan. Review in Ads Manager.")

        check(actual.get("id") == remote_id and actual.get("name") == expected["name"] and
              actual.get("account_id") == _account(plan["account_id"])[4:], "identity")
        if recover and kind != "creative":
            check(actual.get("status") == "PAUSED", "object status")
        if kind == "campaign":
            check(actual.get("objective") == expected["objective"] and
                  actual.get("buying_type") == expected["buying_type"] and
                  actual.get("special_ad_categories") in ([], ["NONE"]) and
                  actual.get("is_adset_budget_sharing_enabled") in (False, 0, "0") and
                  all(actual.get(k, "0") in ("0", 0) for k in ("daily_budget", "lifetime_budget")), "campaign")
        elif kind == "adset":
            check(all(actual.get(k) == expected[k] for k in
                      ("campaign_id", "billing_event", "optimization_goal", "bid_strategy", "destination_type")) and
                  str(actual.get("lifetime_budget")) == str(plan["budget_minor"]), "budget or optimization")
            check(all(_instant(actual[k]) == _instant(expected[k]) for k in ("start_time", "end_time")), "schedule")
            target = actual.get("targeting") or {}
            geography = target.get("geo_locations") or {}
            want = expected["targeting"]
            check(geography.get("countries") == want["geo_locations"]["countries"] and
                  set(geography) <= {"countries", "location_types"} and
                  set(geography.get("location_types", ["home", "recent"])) == {"home", "recent"} and
                  all(target.get(k) == want[k] for k in
                      ("publisher_platforms", "facebook_positions", "age_min", "age_max", "targeting_automation")) and
                  set(target) <= set(want), "targeting or placements")
        elif kind == "ad":
            check(actual.get("adset_id") == parents["adset"] and
                  (actual.get("creative") or {}).get("id") == parents["creative"], "ad linkage")
        else:
            story = actual.get("object_story_spec") or {}
            link = story.get("link_data") or {}
            wanted = expected["object_story_spec"]["link_data"]
            other_media = {"photo_data", "video_data", "text_data", "template_data"}
            check(story.get("page_id") == plan["page_id"] and not (other_media & set(story)) and
                  not link.get("child_attachments") and
                  all(link.get(k) == v for k, v in wanted.items()), "creative")

    def verify_created(self, kind, plan, ad, parents, remote_id):
        """Check a specific operator-identified candidate after an ambiguous create."""
        self._verify_object(kind, plan, ad, parents, remote_id, recover=True)
        edge = {"campaign": "adsets", "adset": "ads"}.get(kind)
        if edge and self._child_ids(remote_id, edge):
            raise ValueError("The recovery candidate already has unplanned child entities.")

    def verify_staged(self, plan, objects):
        """Read back material settings and detect extra ads or ad sets before activation."""
        if plan.get("schema_version") == 2:
            from .campaign_provider import verify_staged
            return verify_staged(self, plan, objects)
        campaign, adset = objects["campaign"], objects["adset"]
        self._verify_object("campaign", plan, None, {}, campaign, recover=False)
        self._verify_object("adset", plan, None, {"campaign": campaign}, adset, recover=False)
        expected_ads = {objects[f"ad:{ad['source_row']}"] for ad in plan["ads"]}
        if self._child_ids(campaign, "adsets") != {adset} or self._child_ids(adset, "ads") != expected_ads:
            raise ValueError("Staged child inventory differs from the approved plan. Review in Ads Manager.")
        for ad in plan["ads"]:
            row = ad["source_row"]
            creative = objects[f"creative:{row}"]
            self._verify_object("creative", plan, ad, {}, creative, recover=False)
            self._verify_object("ad", plan, ad, {"adset": adset, "creative": creative},
                                objects[f"ad:{row}"], recover=False)


class DemoProvider(_ImageUploads):
    """Single-process offline provider, persisted as a small atomic JSON file."""
    mode = "demo"

    def __init__(self, state_path):
        self.path = Path(state_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._save({"version": 1, "objects": {}, "images": []})
        else:
            self._load()

    def _load(self):
        try:
            with self.path.open(encoding="utf-8") as source:
                state = json.load(source)
        except (UnicodeError, ValueError):
            raise ValueError("Demo state must be a JSON receipt. Use a fresh demo state path.") from None
        if (not isinstance(state, dict) or state.get("version") != 1
                or not isinstance(state.get("objects"), dict) or not isinstance(state.get("images"), list)):
            raise ValueError("Demo state is invalid. Use a fresh demo state path.")
        return state

    def _save(self, state):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             delete=False) as output:
                temporary = output.name
                json.dump(state, output, ensure_ascii=False, indent=2, allow_nan=False)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary:
                Path(temporary).unlink(missing_ok=True)

    def accounts(self):
        return [{"id": "act_100000000001", "name": "Demo account", "account_status": 1,
                 "currency": "USD", "timezone_name": "America/Los_Angeles"}]

    def assets(self, account_id):
        _account(account_id)
        images = [{"hash": "1" * 32, "name": "Example A"}, {"hash": "2" * 32, "name": "Example B"}]
        images.extend({"hash": row["hash"], "name": row["name"]}
                      for row in self._load()["images"] if row["account"] == account_id)
        return {"pages": [{"id": "200000000001", "name": "Demo Page"}], "images": images,
                "pixels": [{"id": "300000000001", "name": "Demo Pixel"}],
                "applications": [{"id": "400000000001", "name": "Demo App"}],
                "discovery_errors": {}}

    def reference_campaign(self, account_id, campaign_id, adset_id=None, ad_id=None):
        _account(account_id)
        _object_id(campaign_id)
        if adset_id is not None:
            _object_id(adset_id)
        if ad_id is not None:
            _object_id(ad_id)
        return {"mode": "demo", "account_id": account_id, "campaign": None, "ad_sets": [], "ads": [],
                "message": "Offline simulation has no real reference campaign. Connect Meta to read its settings."}

    def _upload_image(self, account_id, filename, data):
        digest = sha256(data).hexdigest()[:32]
        state = self._load()
        if not any(row["account"] == account_id and row["hash"] == digest for row in state["images"]):
            state["images"].append({"account": account_id, "hash": digest, "name": filename})
            self._save(state)
        return {"mode": self.mode, "account_id": account_id, "image_hash": digest, "filename": filename}

    def upload_ad_video_file(self, account_id, file_path):
        from .video_upload import BLOCK_SIZE, open_video
        account_id = _account(account_id)
        digest = sha256()
        with open_video(file_path) as (path, stream, _meta):
            for block in iter(lambda: stream.read(BLOCK_SIZE), b""):
                digest.update(block)
        video_id = str(int.from_bytes(digest.digest()[:8], "big"))
        state = self._load()
        videos = state.setdefault("videos", {})
        videos.setdefault(account_id, {})[video_id] = path.name
        self._save(state)
        return {"mode": self.mode, "account_id": account_id, "filename": path.name, "video_id": video_id,
                "upload_status": "uploaded", "video_status": "ready"}

    def ad_video_status(self, account_id, video_id):
        account_id = _account(account_id)
        video_id = _object_id(video_id)
        if video_id not in self._load().get("videos", {}).get(account_id, {}):
            raise ValueError("This demo video is not in the selected account.")
        return {"mode": self.mode, "account_id": account_id, "video_id": video_id, "video_status": "ready"}

    def preflight(self, plan):
        return {"mode": self.mode, "account_id": plan["account_id"], "page_id": plan["page_id"],
                "image_count": len({a["image_hash"] for a in plan["ads"] if a.get("image_hash")})}

    @staticmethod
    def _id(kind, plan, ad):
        index = ad.get("source_row", ad.get("index", "")) if ad else ""
        key = f"{plan['plan_id']}:{kind}:{index}"
        return "demo-" + sha256(key.encode()).hexdigest()[:24]

    def create(self, kind, plan, ad, parents):
        payload = _payload(kind, plan, ad, parents)
        identifier = self._id(kind, plan, ad)
        status = "ACTIVE" if kind == "creative" else "PAUSED"
        state = self._load()
        if identifier not in state["objects"]:
            state["objects"][identifier] = {"kind": kind, "name": payload["name"], "status": status}
            self._save(state)
        return identifier

    def activate(self, kind, obj_id):
        if kind not in ("ad", "adset", "campaign"):
            raise ValueError("Invalid demo activation.")
        state = self._load()
        row = state["objects"].get(obj_id)
        if row is None or row["kind"] != kind:
            raise ValueError("Unknown demo object.")
        row["status"] = "ACTIVE"
        self._save(state)

    def read(self, kind, obj_id):
        row = self._load()["objects"].get(obj_id)
        if row is None or row["kind"] != kind:
            raise ValueError("Unknown demo object.")
        return {"id": obj_id, "name": row["name"], "status": row["status"], "effective_status": row["status"]}

    def verify_created(self, kind, plan, ad, parents, remote_id):
        if remote_id != self._id(kind, plan, ad):
            raise ValueError("Demo candidate belongs to another operation.")
        current = self.read(kind, remote_id)
        if kind != "creative" and current["status"] != "PAUSED":
            raise ValueError("Demo candidate is not paused.")

    def verify_staged(self, plan, objects):
        for key, identifier in objects.items():
            self.read(key.partition(":")[0], identifier)

    def preview(self, ad_id):
        return None
