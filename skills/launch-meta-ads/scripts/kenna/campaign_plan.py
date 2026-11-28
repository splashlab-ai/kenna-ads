"""Validate conversation-supplied app and purchase campaigns before any Meta write."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from datetime import datetime
from hashlib import sha256
import json
from pathlib import PurePosixPath
import re
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .plan import COUNTRIES, _schedule, _valid_url


CURRENCY_DIGITS = {currency: 2 for currency in (
    "USD", "EUR", "GBP", "AUD", "CAD", "SGD", "HKD", "CNY", "NZD", "CHF",
    "SEK", "NOK", "DKK", "PLN", "BRL", "MXN", "INR", "ZAR", "TRY", "AED",
)}
CURRENCY_DIGITS.update(JPY=0, KRW=0)
EU_COUNTRIES = frozenset("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())
MAX_AD_SETS = 100
MAX_ADS = 1000


def _text(description, **extra):
    return {"type": "string", "description": description, "minLength": 1, **extra}


def _enum(description, values):
    return _text(description, enum=values)


def _object(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False}


def _array(items, minimum=0, maximum=100):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


ID_SCHEMA = _text("Complete numeric Meta object ID.", pattern=r"^[1-9][0-9]*$", maxLength=64)
MONEY_SCHEMA = _text("Exact positive amount in account major currency units, e.g. 350.00.",
                     pattern=r"^[0-9]+(?:\.[0-9]+)?$", maxLength=32)
BUDGET_SCHEMA = _object({
    "type": _enum("Budget period.", ["daily", "lifetime"]),
    "amount": MONEY_SCHEMA,
})
PROMOTED_SCHEMA = _object({
    "pixel_id": ID_SCHEMA, "application_id": ID_SCHEMA,
    "object_store_url": _text("The app's complete App Store or Google Play listing URL."),
    "custom_event_type": _enum("Tracked optimization event, verified in the account.", [
        "PURCHASE", "COMPLETE_REGISTRATION", "ADD_TO_CART", "INITIATED_CHECKOUT",
        "ADD_PAYMENT_INFO", "CONTENT_VIEW", "LEAD", "SEARCH", "ACHIEVEMENT_UNLOCKED",
        "LEVEL_ACHIEVED", "SPENT_CREDITS", "TUTORIAL_COMPLETION", "SUBSCRIBE",
        "START_TRIAL", "OTHER",
    ]),
}, required=[])
ATTRIBUTION_SCHEMA = _array(_object({
    "event_type": _enum("Explicit attribution event.", [
        "CLICK_THROUGH", "VIEW_THROUGH", "ENGAGED_VIDEO_VIEW",
    ]),
    "window_days": {"type": "integer", "enum": [1, 7]},
}), maximum=3)
TARGETING_SCHEMA = _object({
    "countries": _array(_text("ISO 3166-1 alpha-2 country code.", pattern="^[A-Z]{2}$"), maximum=250),
    "worldwide": {"type": "boolean"},
    "excluded_countries": _array(_text("Excluded ISO country code.", pattern="^[A-Z]{2}$"), maximum=250),
    "age_min": {"type": "integer", "minimum": 18, "maximum": 65},
    "age_max": {"type": "integer", "minimum": 18, "maximum": 65},
    "genders": _array({"type": "integer", "enum": [1, 2]}, maximum=2),
    "audience_type": _enum("How the audience is selected.", ["broad", "interests", "custom"]),
    "interests": _array(_object({"id": ID_SCHEMA, "name": _text("Resolved interest name.")}, required=["id"])),
    "custom_audiences": _array(_object({"id": ID_SCHEMA})),
    "excluded_custom_audiences": _array(_object({"id": ID_SCHEMA})),
    "device": _enum("Target device family.", ["all", "Android", "iOS", "desktop"]),
    "placements": _enum("Placement selection.", ["automatic", "facebook_instagram", "manual"]),
    "advantage_audience": {"type": "integer", "enum": [0, 1],
                           "description": "Explicit Advantage+ audience setting from the reference plan or user."},
    "publisher_platforms": _array(_enum("Publisher.", ["facebook", "instagram"]), minimum=1, maximum=2),
    "facebook_positions": _array(_text("Verified Meta Facebook placement identifier."), minimum=1, maximum=30),
    "instagram_positions": _array(_text("Verified Meta Instagram placement identifier."), minimum=1, maximum=30),
    "user_os": _array(_text("Meta OS identifier, including an explicit version when needed."), minimum=1, maximum=20),
}, required=["excluded_countries", "age_min", "age_max", "genders", "audience_type",
             "interests", "custom_audiences", "excluded_custom_audiences", "device", "placements",
             "advantage_audience"])
AD_SCHEMA = _object({
    "name": _text("Ad name. When filename is supplied it must be the complete filename without its final extension."),
    "filename": _text("Original asset filename. The host resolves file content or account media separately."),
    "page_id": ID_SCHEMA, "instagram_user_id": ID_SCHEMA,
    "image_hash": _text("Account image hash.", pattern="^[a-fA-F0-9]{32}$"),
    "video_id": ID_SCHEMA,
    "thumbnail_hash": _text("Account image hash used for this video's thumbnail.", pattern="^[a-fA-F0-9]{32}$"),
    "primary_text": _text("Final advertising body copy."),
    "headline": _text("Final headline."),
    "call_to_action": _enum("Meta call-to-action identifier.", [
        "LEARN_MORE", "SHOP_NOW", "INSTALL_MOBILE_APP", "USE_MOBILE_APP", "DOWNLOAD",
        "SIGN_UP", "SUBSCRIBE", "WATCH_MORE", "GET_OFFER", "CONTACT_US", "BOOK_TRAVEL",
    ]),
    "destination_url": _text("Complete landing page or app store URL including any inline tracking parameters."),
    "url_tags": _text("Optional Meta URL tags, without a leading question mark."),
}, required=["page_id", "primary_text", "headline", "call_to_action", "destination_url"])
AD_SET_SCHEMA = _object({
    "name": _text("Exact ad set name."), "budget": BUDGET_SCHEMA,
    "start_time": _text("ISO 8601 timestamp with the account timezone's UTC offset."),
    "end_time": _text("ISO 8601 end timestamp. Required for lifetime budgets."),
    "destination_type": _enum("Where the conversion happens.", ["WEBSITE", "APP"]),
    "optimization_goal": _enum("Optimization goal verified against the selected objective.", [
        "OFFSITE_CONVERSIONS", "APP_INSTALLS", "APP_INSTALLS_AND_OFFSITE_CONVERSIONS", "VALUE",
    ]),
    "promoted_object": PROMOTED_SCHEMA,
    "attribution_spec": ATTRIBUTION_SCHEMA,
    "dsa_beneficiary": _text("Beneficiary name for ads targeting the European Union."),
    "dsa_payor": _text("Payer name for ads targeting the European Union."),
    "targeting": TARGETING_SCHEMA,
    "ads": _array(AD_SCHEMA, minimum=1, maximum=100),
}, required=["name", "start_time", "destination_type", "optimization_goal", "promoted_object",
             "attribution_spec", "targeting", "ads"])
CAMPAIGN_SCHEMA = _object({
    "name": _text("Exact Campaign name using the user's naming convention."),
    "objective": _enum("Meta outcome objective.", ["OUTCOME_SALES", "OUTCOME_APP_PROMOTION"]),
    "budget_mode": _enum("CBO sets the budget once on the campaign. ABO sets one budget per ad set.", ["CBO", "ABO"]),
    "budget": BUDGET_SCHEMA,
    "bid_strategy": _enum("Verified bidding strategy.", [
        "LOWEST_COST_WITHOUT_CAP", "COST_CAP", "LOWEST_COST_WITH_MIN_ROAS",
    ]),
    "bid_amount": MONEY_SCHEMA,
    "roas_goal": _text("Minimum ROAS multiplier, e.g. 1.2. Range 0.01–1000, at most four decimals.", maxLength=32),
    "special_ad_categories": _array(_text("Special ad category."), maximum=0),
    "is_skadnetwork_attribution": {"type": "boolean"},
    "promoted_object": _object({"application_id": ID_SCHEMA,
                                "object_store_url": _text("Native iOS app store URL.")}),
})
CAMPAIGN_SCHEMA["required"] = ["name", "objective", "budget_mode", "bid_strategy", "special_ad_categories"]
SPEC_SCHEMA = _object({
    "project": _text("The actual product or app name supplied by this user."),
    "account_id": _text("Full Meta ad account ID.", pattern="^act_[1-9][0-9]*$", maxLength=68),
    "account_name": _text("Account display name returned by the connected account."),
    "currency": _enum("Verified account currency.", list(CURRENCY_DIGITS)),
    "timezone": _text("Verified IANA account timezone."),
    "reference_campaign_id": ID_SCHEMA,
    "materials_confirmed": {"type": "boolean", "description":
        "Set true only after the user supplied or selected the exact media assigned to these ads. "
        "A filename alone does not provide media; resolve selected files to Meta media IDs first."},
    "creation_status": _enum("Requested final status. ACTIVE still uses staging and explicit authorization.", ["PAUSED", "ACTIVE"]),
    "campaign": CAMPAIGN_SCHEMA,
    "ad_sets": _array(AD_SET_SCHEMA, minimum=1, maximum=MAX_AD_SETS),
}, required=["project", "account_id", "currency", "timezone", "materials_confirmed", "creation_status", "campaign", "ad_sets"])


class CampaignValidationError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("; ".join(f"{item['path']}: {item['message']}" for item in errors))


def _fail(path, message, *, missing=False):
    raise CampaignValidationError([{"path": path, "message": message, "missing": missing}])


def _validate_schema(value, schema, path, errors):
    kind = schema["type"]
    valid = {"object": isinstance(value, dict), "array": isinstance(value, list),
             "string": isinstance(value, str), "integer": type(value) is int,
             "boolean": type(value) is bool}[kind]
    if not valid:
        errors.append({"path": path, "message": f"expected {kind}", "missing": False})
        return
    if kind == "object":
        for field in schema.get("required", []):
            if field not in value:
                errors.append({"path": f"{path}.{field}", "message": "required field missing", "missing": True})
        for field, entry in value.items():
            child = schema["properties"].get(field)
            if child is None:
                errors.append({"path": f"{path}.{field}", "message": "unrecognized field", "missing": False})
            else:
                _validate_schema(entry, child, f"{path}.{field}", errors)
    elif kind == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            errors.append({"path": path, "message": f"expected {schema['minItems']}–{schema['maxItems']} entries", "missing": not value})
        for index, entry in enumerate(value):
            _validate_schema(entry, schema["items"], f"{path}[{index}]", errors)
    elif kind == "string":
        if not value.strip() or "\x00" in value:
            errors.append({"path": path, "message": "provide a nonempty value without NUL characters", "missing": not value.strip()})
        elif len(value) > schema.get("maxLength", 10000):
            errors.append({"path": path, "message": "value is too long", "missing": False})
        elif schema.get("pattern") and re.fullmatch(schema["pattern"], value) is None:
            errors.append({"path": path, "message": "value does not match the documented format", "missing": False})
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            errors.append({"path": path, "message": "expected valid Unicode", "missing": False})
    elif kind == "integer":
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            errors.append({"path": path, "message": "outside the documented range", "missing": False})
    if "enum" in schema and value not in schema["enum"]:
        errors.append({"path": path, "message": f"expected one of {schema['enum']}", "missing": False})


def _required(data, field, path):
    if field not in data:
        _fail(f"{path}.{field}", "required for the selected settings", missing=True)
    return data[field]


def _money(value, digits, path):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        _fail(path, "use a positive decimal amount")
    whole, _, fraction = value.partition(".")
    if len(fraction) > digits:
        _fail(path, f"this currency supports {digits} decimal places")
    minor = int(whole) * 10 ** digits + int(fraction.ljust(digits, "0") or "0")
    if not 0 < minor <= 10 ** 15:
        _fail(path, "amount must be positive and at most 10^15 minor units")
    amount = str(minor) if digits == 0 else f"{minor // 10 ** digits}.{minor % 10 ** digits:0{digits}d}"
    return amount, minor


def _budget(data, digits, path):
    amount, minor = _money(data["amount"], digits, path + ".amount")
    return {"type": data["type"], "amount": amount, "minor": minor}


def _stamp(value, zone, path):
    try:
        return _schedule(value, zone, path)
    except ValueError as error:
        _fail(path, str(error))


def _unique(values, path):
    if len(values) != len(set(values)):
        _fail(path, "duplicate entries")


def _targeting(data, path):
    target = deepcopy(data)
    countries = target.get("countries", [])
    worldwide = target.get("worldwide", False)
    if bool(countries) == worldwide:
        _fail(path, "provide countries or worldwide=true, with exactly one active selection")
    for field in ("countries", "excluded_countries"):
        selected = target.get(field, [])
        _unique(selected, f"{path}.{field}")
        if set(selected) - COUNTRIES:
            _fail(f"{path}.{field}", "unrecognized ISO country code")
    if set(countries) & set(target["excluded_countries"]):
        _fail(path + ".excluded_countries", "countries cannot be both included and excluded")
    if target["age_min"] > target["age_max"]:
        _fail(path + ".age_max", "must be at least age_min")
    _unique(target["genders"], path + ".genders")
    audience = target["audience_type"]
    if audience == "broad" and (target["interests"] or target["custom_audiences"]):
        _fail(path + ".audience_type", "broad audience requires empty interests and custom_audiences")
    if audience == "interests" and (not target["interests"] or target["custom_audiences"]):
        _fail(path + ".interests", "interest audience requires resolved interest IDs and empty custom_audiences")
    if audience == "custom" and (not target["custom_audiences"] or target["interests"]):
        _fail(path + ".custom_audiences", "custom audience requires audience IDs and empty interests")
    for field in ("interests", "custom_audiences", "excluded_custom_audiences"):
        _unique([entry["id"] for entry in target[field]], f"{path}.{field}")
    included = {entry["id"] for entry in target["custom_audiences"]}
    excluded = {entry["id"] for entry in target["excluded_custom_audiences"]}
    if included & excluded:
        _fail(path + ".excluded_custom_audiences", "an audience cannot be both included and excluded")
    placement_fields = {"publisher_platforms", "facebook_positions", "instagram_positions"} & target.keys()
    if target["placements"] != "manual" and placement_fields:
        _fail(path + ".placements", "explicit publisher/position fields require manual placements")
    if target["placements"] == "manual":
        publishers = _required(target, "publisher_platforms", path)
        _unique(publishers, path + ".publisher_platforms")
        for publisher in ("facebook", "instagram"):
            positions = target.get(publisher + "_positions")
            if publisher in publishers and not positions:
                _fail(path + "." + publisher + "_positions", "provide explicit positions for this publisher", missing=True)
            if publisher not in publishers and positions:
                _fail(path + "." + publisher + "_positions", "publisher is not selected")
            if positions:
                _unique(positions, path + "." + publisher + "_positions")
    if target["device"] == "desktop" and (
        target["placements"] == "facebook_instagram" or "instagram" in target.get("publisher_platforms", [])
    ):
        _fail(path + ".device", "desktop delivery requires Facebook placements")
    if "user_os" in target:
        if target["device"] not in ("iOS", "Android"):
            _fail(path + ".user_os", "OS restrictions require an explicit iOS or Android device")
        if any(not item.startswith(target["device"]) for item in target["user_os"]):
            _fail(path + ".user_os", "OS restrictions must match the selected device")
    return target


def _store_identity(url, path):
    if not _valid_url(url):
        _fail(path, "provide an absolute app store URL")
    parsed = urlsplit(url)
    if parsed.scheme != "https":
        _fail(path, "app store URLs must use HTTPS")
    if parsed.hostname in ("apps.apple.com", "itunes.apple.com"):
        match = re.search(r"/id([0-9]+)(?:/|$)", parsed.path)
        if match:
            return "iOS", match.group(1)
    if parsed.hostname == "play.google.com" and parsed.path.rstrip("/") == "/store/apps/details":
        identifiers = parse_qs(parsed.query).get("id", [])
        if len(identifiers) == 1 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", identifiers[0]):
            return "Android", identifiers[0]
    _fail(path, "provide the app's App Store listing with numeric id or Google Play listing with package id")


def _ad(data, group, source_row, path):
    result = deepcopy(data)
    name = result.get("name")
    if "filename" in result:
        filename = result["filename"]
        if "\\" in filename or "/" in filename or filename in (".", ".."):
            _fail(path + ".filename", "provide the original filename without directories")
        stem = PurePosixPath(filename).stem
        if not stem or stem == filename:
            _fail(path + ".filename", "include the asset file extension")
        if name is not None and name != stem:
            _fail(path + ".name", "must equal the complete filename without its final extension")
        name = stem
    if name is None:
        _fail(path + ".name", "provide an ad name or original filename", missing=True)
    if "image_hash" not in result and "video_id" not in result:
        _fail(path, "ask the user to supply or select media, then provide its image_hash or video_id; "
              "a filename or ad copy alone is not a creative asset", missing=True)
    if "image_hash" in result and "video_id" in result:
        _fail(path, "supply either image_hash or video_id, not both")
    if "video_id" in result:
        _required(result, "thumbnail_hash", path)
    elif "thumbnail_hash" in result:
        _fail(path + ".thumbnail_hash", "thumbnail belongs to a video creative")
    for field in ("image_hash", "thumbnail_hash"):
        if field in result:
            result[field] = result[field].lower()
    if not _valid_url(result["destination_url"]):
        _fail(path + ".destination_url", "provide a complete HTTP(S) URL without credentials")
    if "url_tags" in result and (result["url_tags"].startswith("?") or any(ord(ch) < 32 for ch in result["url_tags"])):
        _fail(path + ".url_tags", "use URL parameters without a leading ? or control characters")
    if group["destination_type"] == "APP":
        identity = _store_identity(result["destination_url"], path + ".destination_url")
        if identity != _store_identity(group["promoted_object"]["object_store_url"], path + ".destination_url"):
            _fail(path + ".destination_url", "creative must link to the promoted app's store listing")
    result.pop("name", None)
    result.update(ad_name=name, source_row=source_row, ad_set_index=group["index"])
    return result


def _attribution(values, skan, path):
    if not values and not skan:
        _fail(path, "specify the attribution window from the reference plan or user", missing=True)
    _unique([entry["event_type"] for entry in values], path)
    for index, item in enumerate(values):
        if item["event_type"] != "CLICK_THROUGH" and item["window_days"] != 1:
            _fail(f"{path}[{index}].window_days", "view attribution supports a one-day window")
    return deepcopy(values)


def _campaign(data, digits):
    campaign = deepcopy(data)
    path = "spec.campaign"
    if campaign["budget_mode"] == "CBO":
        campaign["budget"] = _budget(_required(campaign, "budget", path), digits, path + ".budget")
    elif "budget" in campaign:
        _fail(path + ".budget", "ABO budgets belong on the ad sets")
    strategy = campaign["bid_strategy"]
    if strategy == "COST_CAP":
        amount, minor = _money(_required(campaign, "bid_amount", path), digits, path + ".bid_amount")
        campaign.update(bid_amount=amount, bid_amount_minor=minor)
    elif "bid_amount" in campaign:
        _fail(path + ".bid_amount", "bid_amount is only accepted for COST_CAP")
    if strategy == "LOWEST_COST_WITH_MIN_ROAS":
        ratio = _required(campaign, "roas_goal", path)
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,4})?", ratio):
            _fail(path + ".roas_goal", "use a ROAS multiplier with at most four decimal places")
        floor = int(Decimal(ratio) * 10000)
        if not 100 <= floor <= 10000000:
            _fail(path + ".roas_goal", "ROAS multiplier must be between 0.01 and 1000")
        campaign["roas_goal"] = format(Decimal(ratio).normalize(), "f")
        campaign["bid_constraints"] = {"roas_average_floor": floor}
    elif "roas_goal" in campaign:
        _fail(path + ".roas_goal", "roas_goal is only accepted for LOWEST_COST_WITH_MIN_ROAS")
    campaign["buying_type"] = "AUCTION"
    return campaign


def _group(data, index, campaign, digits, zone):
    group = {key: deepcopy(value) for key, value in data.items() if key != "ads"}
    path = f"spec.ad_sets[{index - 1}]"
    group["index"] = index
    if campaign["budget_mode"] == "ABO":
        group["budget"] = _budget(_required(group, "budget", path), digits, path + ".budget")
        budget = group["budget"]
    else:
        if "budget" in group:
            _fail(path + ".budget", "CBO budget is specified once on the campaign")
        budget = campaign["budget"]
    start = _stamp(group["start_time"], zone, path + ".start_time")
    if budget["type"] == "lifetime":
        _required(group, "end_time", path)
    end = _stamp(group["end_time"], zone, path + ".end_time") if "end_time" in group else None
    if end is not None and end <= start:
        _fail(path + ".end_time", "must be after start_time")
    group.update(start_time=start.isoformat(), end_time=end.isoformat() if end else None,
                 billing_event="IMPRESSIONS")
    target = _targeting(group["targeting"], path + ".targeting")
    group["targeting"] = target
    needs_dsa = bool(set(target.get("countries", [])) & EU_COUNTRIES)
    if target.get("worldwide"):
        needs_dsa = bool(EU_COUNTRIES - set(target["excluded_countries"]))
    if needs_dsa:
        _required(group, "dsa_beneficiary", path)
        _required(group, "dsa_payor", path)
    destination = group["destination_type"]
    objective = campaign["objective"]
    goal = group["optimization_goal"]
    promoted = group["promoted_object"]
    if destination == "WEBSITE":
        if objective != "OUTCOME_SALES" or goal not in ("OFFSITE_CONVERSIONS", "VALUE"):
            _fail(path + ".optimization_goal", "website purchase campaigns use OUTCOME_SALES and OFFSITE_CONVERSIONS or VALUE")
        _required(promoted, "pixel_id", path + ".promoted_object")
        _required(promoted, "custom_event_type", path + ".promoted_object")
        if {"application_id", "object_store_url"} & promoted.keys():
            _fail(path + ".promoted_object", "website conversions use the selected Pixel and event")
        if campaign.get("is_skadnetwork_attribution") or "promoted_object" in campaign:
            _fail("spec.campaign", "app attribution settings cannot be combined with website conversion ad sets")
    else:
        application_id = _required(promoted, "application_id", path + ".promoted_object")
        store_url = _required(promoted, "object_store_url", path + ".promoted_object")
        store_identity = _store_identity(store_url, path + ".promoted_object.object_store_url")
        platform = store_identity[0]
        if target["device"] != platform:
            _fail(path + ".targeting.device", f"select {platform} for this store listing; create a separate ad set for the other OS")
        if "pixel_id" in promoted:
            _fail(path + ".promoted_object.pixel_id", "native app conversion uses application_id and an app event")
        if objective == "OUTCOME_SALES" and goal != "OFFSITE_CONVERSIONS":
            _fail(path + ".optimization_goal", "OUTCOME_SALES with APP supports OFFSITE_CONVERSIONS")
        if goal != "APP_INSTALLS":
            _required(promoted, "custom_event_type", path + ".promoted_object")
        elif "custom_event_type" in promoted:
            _fail(path + ".promoted_object.custom_event_type", "APP_INSTALLS has no custom optimization event")
        if platform == "iOS":
            _required(campaign, "is_skadnetwork_attribution", "spec.campaign")
            parent_app = _required(campaign, "promoted_object", "spec.campaign")
            parent_identity = _store_identity(parent_app["object_store_url"], "spec.campaign.promoted_object.object_store_url")
            if parent_app["application_id"] != application_id or parent_identity != store_identity:
                _fail("spec.campaign.promoted_object", "must identify the same iOS app as every ad set")
        elif campaign.get("is_skadnetwork_attribution") or "promoted_object" in campaign:
            _fail("spec.campaign", "iOS attribution campaign settings require separate Android campaigns")
    if goal == "VALUE" and promoted.get("custom_event_type") != "PURCHASE":
        _fail(path + ".promoted_object.custom_event_type", "VALUE optimization requires the PURCHASE event")
    if campaign["bid_strategy"] == "LOWEST_COST_WITH_MIN_ROAS" and goal != "VALUE":
        _fail(path + ".optimization_goal", "minimum ROAS bidding requires VALUE optimization")
    group["attribution_spec"] = _attribution(group["attribution_spec"], campaign.get("is_skadnetwork_attribution", False), path + ".attribution_spec")
    return group


def prepare_campaign(spec):
    """Return one fingerprinted, fully specified campaign without contacting Meta."""
    errors = []
    _validate_schema(spec, SPEC_SCHEMA, "spec", errors)
    selection_message = ("the user must supply or select the exact creative assets before preparing a launch; "
                         "set materials_confirmed=true only after that selection")
    for error in errors:
        if error["path"] == "spec.materials_confirmed" and error["missing"]:
            error["message"] = selection_message
    if isinstance(spec, dict) and spec.get("materials_confirmed") is False:
        errors.append({"path": "spec.materials_confirmed", "message": selection_message, "missing": True})
    if errors:
        raise CampaignValidationError(errors)
    digits = CURRENCY_DIGITS[spec["currency"]]
    try:
        zone = ZoneInfo(spec["timezone"])
    except (ValueError, ZoneInfoNotFoundError):
        _fail("spec.timezone", "provide the account's IANA timezone")
    campaign = _campaign(spec["campaign"], digits)
    groups, ads = [], []
    for index, source in enumerate(spec["ad_sets"], 1):
        group = _group(source, index, campaign, digits, zone)
        groups.append(group)
        for offset, entry in enumerate(source["ads"]):
            ads.append(_ad(entry, group, len(ads) + 1, f"spec.ad_sets[{index - 1}].ads[{offset}]"))
    if len(ads) > MAX_ADS:
        _fail("spec.ad_sets", f"limit one campaign to {MAX_ADS} total ads")
    budgets = [campaign["budget"]] if campaign["budget_mode"] == "CBO" else [group["budget"] for group in groups]
    totals = {kind: sum(budget["minor"] for budget in budgets if budget["type"] == kind)
              for kind in ("daily", "lifetime")}
    periods = {budget["type"] for budget in budgets}
    budget_type = next(iter(periods)) if len(periods) == 1 else "mixed"
    endings = [group["end_time"] for group in groups]
    plan = {key: deepcopy(value) for key, value in spec.items() if key not in ("campaign", "ad_sets")}
    plan.update(schema_version=2, campaign=campaign, campaign_name=campaign["name"],
                objective=campaign["objective"], ad_sets=groups, ads=ads,
                currency_digits=digits, budget_type=budget_type, budget_totals=totals,
                budget_minor=totals[budget_type] if budget_type != "mixed" else None,
                start_time=min((group["start_time"] for group in groups), key=datetime.fromisoformat),
                end_time=max(endings, key=datetime.fromisoformat) if all(endings) else None,
                page_id=ads[0]["page_id"])
    canonical = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {"plan_id": sha256(canonical.encode("utf-8")).hexdigest(), **plan}


def validate_campaign(spec):
    """Return field-level feedback for an Agent's draft without saving or publishing."""
    try:
        plan = prepare_campaign(spec)
    except CampaignValidationError as error:
        return {"valid": False, "errors": error.errors,
                "missing_fields": [item["path"] for item in error.errors if item["missing"]]}
    return {"valid": True, "errors": [], "missing_fields": [],
            "campaign_count": 1, "ad_set_count": len(plan["ad_sets"]), "ad_count": len(plan["ads"]),
            "budget_mode": plan["campaign"]["budget_mode"], "currency": plan["currency"],
            "budget_totals_minor": plan["budget_totals"], "creation_status": plan["creation_status"]}
