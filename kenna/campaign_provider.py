"""Translate validated campaign plans and verify Meta's persisted configuration."""
from __future__ import annotations

from datetime import datetime, timezone
import json


CAMPAIGN_FIELDS = (
    "id,account_id,name,status,objective,buying_type,special_ad_categories,"
    "daily_budget,lifetime_budget,bid_strategy,is_adset_budget_sharing_enabled,"
    "promoted_object,is_skadnetwork_attribution"
)
ADSET_FIELDS = (
    "id,account_id,campaign_id,name,status,daily_budget,lifetime_budget,"
    "billing_event,optimization_goal,bid_strategy,bid_amount,bid_constraints,"
    "destination_type,promoted_object,start_time,end_time,targeting,attribution_spec,"
    "dsa_beneficiary,dsa_payor"
)
AD_FIELDS = "id,account_id,campaign_id,adset_id,name,status,creative"
CREATIVE_FIELDS = "id,account_id,name,object_story_spec,url_tags"
ACCOUNT_FIELDS = "id,name,account_status,currency,timezone_name,default_dsa_beneficiary,default_dsa_payor"
EU_COUNTRIES = frozenset("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())


def _budget(values, budget):
    if budget:
        values[budget["type"] + "_budget"] = budget["minor"]


def targeting_payload(target):
    geography = {"country_groups": ["worldwide"]} if target.get("worldwide") else {"countries": target["countries"]}
    result = {
        "geo_locations": geography,
        "age_min": target["age_min"],
        "age_max": target["age_max"],
        "targeting_automation": {"advantage_audience": target["advantage_audience"]},
    }
    if target.get("excluded_countries"):
        result["excluded_geo_locations"] = {"countries": target["excluded_countries"]}
    if target.get("genders"):
        result["genders"] = target["genders"]
    if target["audience_type"] == "interests":
        result["flexible_spec"] = [{"interests": [{"id": item["id"]} for item in target["interests"]]}]
    for key in ("custom_audiences", "excluded_custom_audiences"):
        if target.get(key):
            result[key] = [{"id": item["id"]} for item in target[key]]
    device = target["device"]
    if device in ("Android", "iOS"):
        result["device_platforms"] = ["mobile"]
        result["user_os"] = target.get("user_os") or ["Android" if device == "Android" else "iOS"]
    elif device == "desktop":
        result["device_platforms"] = ["desktop"]
    elif target.get("user_os"):
        result["user_os"] = target["user_os"]
    placements = target["placements"]
    if placements == "facebook_instagram":
        result["publisher_platforms"] = ["facebook", "instagram"]
    elif placements == "manual":
        for key in ("publisher_platforms", "facebook_positions", "instagram_positions"):
            if target.get(key):
                result[key] = target[key]
    return result


def payload(kind, plan, entry, parents):
    campaign = plan["campaign"]
    if kind == "campaign":
        result = {"name": campaign["name"], "objective": campaign["objective"],
                  "special_ad_categories": campaign["special_ad_categories"],
                  "buying_type": "AUCTION", "status": "PAUSED"}
        if campaign["budget_mode"] == "CBO":
            _budget(result, campaign["budget"])
            result["bid_strategy"] = campaign["bid_strategy"]
        else:
            result["is_adset_budget_sharing_enabled"] = False
        for key in ("promoted_object", "is_skadnetwork_attribution"):
            if key in campaign:
                result[key] = campaign[key]
        return result
    if kind == "adset":
        result = {
            "name": entry["name"], "campaign_id": parents["campaign"], "status": "PAUSED",
            "billing_event": "IMPRESSIONS", "optimization_goal": entry["optimization_goal"],
            "destination_type": entry["destination_type"], "promoted_object": entry["promoted_object"],
            "start_time": entry["start_time"], "targeting": targeting_payload(entry["targeting"]),
            "attribution_spec": entry["attribution_spec"],
        }
        if entry.get("end_time"):
            result["end_time"] = entry["end_time"]
        if campaign["budget_mode"] == "ABO":
            _budget(result, entry["budget"])
            result["bid_strategy"] = campaign["bid_strategy"]
        if "bid_amount_minor" in campaign:
            result["bid_amount"] = campaign["bid_amount_minor"]
        if "bid_constraints" in campaign:
            result["bid_constraints"] = campaign["bid_constraints"]
        for key in ("dsa_beneficiary", "dsa_payor"):
            if entry.get(key):
                result[key] = entry[key]
        return result
    if kind == "creative":
        cta = {"type": entry["call_to_action"], "value": {"link": entry["destination_url"]}}
        story = {"page_id": entry["page_id"]}
        if entry.get("instagram_user_id"):
            story["instagram_user_id"] = entry["instagram_user_id"]
        if entry.get("video_id"):
            story["video_data"] = {
                "video_id": entry["video_id"], "image_hash": entry["thumbnail_hash"],
                "message": entry["primary_text"], "title": entry["headline"], "call_to_action": cta,
            }
        else:
            story["link_data"] = {
                "image_hash": entry["image_hash"], "link": entry["destination_url"],
                "message": entry["primary_text"], "name": entry["headline"], "call_to_action": cta,
            }
        result = {"name": entry["ad_name"], "object_story_spec": story}
        if entry.get("url_tags"):
            result["url_tags"] = entry["url_tags"]
        return result
    if kind == "ad":
        return {"name": entry["ad_name"], "adset_id": parents["adset"],
                "creative": {"creative_id": parents["creative"]}, "status": "PAUSED"}
    raise ValueError("Unsupported Meta object type.")


def preflight(provider, plan):
    from .providers import _account, _instant

    account_id = _account(plan["account_id"])
    actual = provider._call("GET", account_id, fields=ACCOUNT_FIELDS)
    if (actual.get("id"), str(actual.get("account_status")), actual.get("currency"),
            actual.get("timezone_name")) != (account_id, "1", plan["currency"], plan["timezone"]):
        raise ValueError("Meta account, active status, currency or timezone differs from the plan.")
    now = datetime.now(timezone.utc)
    for group in plan["ad_sets"]:
        if _instant(group["start_time"]) <= now:
            raise ValueError(f"ad_sets[{group['index']}]: planned start time has passed. Prepare a new schedule.")
        if group.get("end_time") and _instant(group["end_time"]) <= _instant(group["start_time"]):
            raise ValueError("The end time must follow the start time.")
        target = group["targeting"]
        eu = (EU_COUNTRIES - set(target.get("excluded_countries", []))) if target.get("worldwide") else EU_COUNTRIES.intersection(target.get("countries", []))
        if eu and any(not group.get(key) for key in ("dsa_beneficiary", "dsa_payor")):
            raise ValueError("EU targeting requires explicit dsa_beneficiary and dsa_payor in the reviewed plan. "
                             "Read account defaults with get_reference_campaign or obtain the missing names.")
    pages = {row["id"] for row in provider._pages()}
    if {ad["page_id"] for ad in plan["ads"]} - pages:
        raise ValueError("The authorized identity lacks an advertising task on a selected Page.")
    images = {ad[key].lower() for ad in plan["ads"] for key in ("image_hash", "thumbnail_hash") if ad.get(key)}
    ordered = sorted(images)
    for index in range(0, len(ordered), 25):
        wanted = ordered[index:index + 25]
        found = {row["hash"].lower() for row in provider._rows(account_id + "/adimages", "hash,status", hashes=wanted)
                 if row.get("status") != "DELETED"}
        if set(wanted) - found:
            raise ValueError("Some selected images or video thumbnails were not found in the account library.")
    associations = {
        "advideos": {ad["video_id"] for ad in plan["ads"] if ad.get("video_id")},
        "adspixels": {group["promoted_object"]["pixel_id"] for group in plan["ad_sets"] if group["promoted_object"].get("pixel_id")},
        "advertisable_applications": {group["promoted_object"]["application_id"] for group in plan["ad_sets"] if group["promoted_object"].get("application_id")},
        "instagram_accounts": {ad["instagram_user_id"] for ad in plan["ads"] if ad.get("instagram_user_id")},
        "customaudiences": {item["id"] for group in plan["ad_sets"]
                            for key in ("custom_audiences", "excluded_custom_audiences")
                            for item in group["targeting"].get(key, [])},
    }
    for edge, wanted in associations.items():
        if wanted:
            fields = "id,status" if edge == "advideos" else "id"
            rows = list(provider._rows(account_id + "/" + edge, fields))
            available = {str(row["id"]) for row in rows}
            if wanted - available:
                raise ValueError(f"Selected {edge} were not available to this advertising account.")
            if edge == "advideos" and any((row.get("status") or {}).get("video_status") != "ready"
                                         for row in rows if str(row["id"]) in wanted):
                raise ValueError("A selected video is still processing or failed processing. Check its status before retrying staging.")
    return {"mode": provider.mode, "account_id": account_id, "account_name": actual.get("name"),
            "page_ids": sorted({ad["page_id"] for ad in plan["ads"]}), "image_count": len(images),
            "video_count": len(associations["advideos"]), "ad_set_count": len(plan["ad_sets"])}


def _normalized(value):
    """Ignore ordering and the display names Meta adds to targeting identifiers."""
    if isinstance(value, dict):
        return {key: _normalized(item) for key, item in value.items() if key != "name" or "id" not in value}
    if isinstance(value, list):
        return sorted((_normalized(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True))
    return value


def _matches(actual, expected):
    if type(expected) is int:
        return type(actual) is not bool and str(actual) == str(expected)
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(key in actual and _matches(actual[key], value) for key, value in expected.items())
    return _normalized(actual) == _normalized(expected)


def verify_object(provider, kind, plan, entry, parents, remote_id, *, recover):
    from .providers import _account, _instant, _object_id

    fields = {"campaign": CAMPAIGN_FIELDS, "adset": ADSET_FIELDS, "ad": AD_FIELDS, "creative": CREATIVE_FIELDS}
    actual = provider._call("GET", _object_id(remote_id), fields=fields[kind])
    expected = payload(kind, plan, entry, parents)

    def check(condition, component):
        if not condition:
            raise ValueError(f"Staged {component} differs from the approved plan. Review in Ads Manager.")

    check(actual.get("id") == remote_id and actual.get("name") == expected["name"]
          and str(actual.get("account_id")) == _account(plan["account_id"])[4:], "identity")
    if recover and kind != "creative":
        check(actual.get("status") == "PAUSED", "object status")
    for key, value in expected.items():
        if key in ("name", "status", "targeting", "object_story_spec", "creative"):
            continue
        if key in ("start_time", "end_time"):
            check(bool(actual.get(key)) and _instant(actual[key]) == _instant(value), key)
        elif key == "special_ad_categories" and value == []:
            check(actual.get(key) in ([], ["NONE"]), key)
        else:
            check(_matches(actual.get(key), value), key)
    if kind in ("campaign", "adset"):
        for key in ("daily_budget", "lifetime_budget", "bid_amount"):
            if key not in expected:
                check(actual.get(key) in (None, "0", 0), key)
        for key in ("bid_constraints", "promoted_object"):
            if key not in expected:
                check(actual.get(key) in (None, {}), key)
            else:
                current = actual.get(key)
                check(isinstance(current, dict) and set(current) == set(expected[key])
                      and _matches(current, expected[key]), key)
    if kind == "campaign" and "is_skadnetwork_attribution" not in expected:
        check(actual.get("is_skadnetwork_attribution") in (None, False, 0), "iOS attribution")
    if kind == "adset":
        if "bid_strategy" not in expected:
            check(actual.get("bid_strategy") in (None, plan["campaign"]["bid_strategy"]), "bid_strategy")
        if "end_time" not in expected:
            check(actual.get("end_time") in (None, "", "0", 0), "end_time")
        for key in ("dsa_beneficiary", "dsa_payor"):
            if key not in expected:
                check(actual.get(key) in (None, ""), key)
        target = dict(actual.get("targeting") or {})
        geo = dict(target.get("geo_locations") or {})
        location_types = geo.pop("location_types", ["home", "recent"])
        check(set(location_types) == {"home", "recent"}, "location type")
        target["geo_locations"] = geo
        check(_normalized(target) == _normalized(expected["targeting"]), "targeting or placements")
    if kind == "ad":
        check((actual.get("creative") or {}).get("id") == parents["creative"], "creative linkage")
    if kind == "creative":
        story = actual.get("object_story_spec") or {}
        want = expected["object_story_spec"]
        check(_matches(story, want), "creative")
        media_keys = {"link_data", "video_data", "photo_data", "text_data", "template_data"}
        check(media_keys.intersection(story) == media_keys.intersection(want), "creative media")
        check(story.get("instagram_user_id") == want.get("instagram_user_id"), "Instagram identity")
        check(not (story.get("link_data") or {}).get("child_attachments"), "creative carousel")
        check((actual.get("url_tags") or "") == (expected.get("url_tags") or ""), "tracking parameters")


def verify_staged(provider, plan, objects):
    from .launch import _parents, _slots

    expected_groups = {objects[f"adset:{group['index']}"] for group in plan["ad_sets"]}
    if provider._child_ids(objects["campaign"], "adsets") != expected_groups:
        raise ValueError("Staged child inventory differs from the approved plan. Review in Ads Manager.")
    for group in plan["ad_sets"]:
        expected_ads = {objects[f"ad:{ad['source_row']}"] for ad in plan["ads"] if ad["ad_set_index"] == group["index"]}
        if provider._child_ids(objects[f"adset:{group['index']}"], "ads") != expected_ads:
            raise ValueError("Staged child inventory differs from the approved plan. Review in Ads Manager.")
    for slot, kind, entry in _slots(plan):
        verify_object(provider, kind, plan, entry, _parents(plan, kind, entry, objects), objects[slot], recover=False)


def reference_campaign(provider, account_id, campaign_id, adset_id=None, ad_id=None):
    from .providers import _account, _object_id

    account_id = _account(account_id)
    campaign_id = _object_id(campaign_id)
    if adset_id is not None:
        _object_id(adset_id)
    if ad_id is not None:
        _object_id(ad_id)
    account = provider._call("GET", account_id, fields=ACCOUNT_FIELDS)
    campaign = provider._call("GET", campaign_id, fields=CAMPAIGN_FIELDS)
    if account.get("id") != account_id or str(campaign.get("account_id")) != account_id[4:]:
        raise ValueError("The reference campaign does not belong to the selected advertising account.")
    if campaign.get("id") != campaign_id:
        raise ValueError("Meta returned an unexpected reference campaign ID.")
    groups = []
    for group in provider._rows(campaign_id + "/adsets", ADSET_FIELDS):
        if adset_id is not None and group.get("id") != adset_id:
            continue
        if str(group.get("account_id")) != account_id[4:] or group.get("campaign_id") != campaign_id:
            raise ValueError("Reference ad set ownership could not be verified.")
        groups.append({key: group[key] for key in ADSET_FIELDS.split(",") if key in group})
        if len(groups) > 100:
            raise ValueError("The reference has more than 100 ad sets. Select a reference adset_id.")
    if adset_id is not None and not groups:
        raise ValueError("The reference ad set was not found under the selected campaign.")
    selected_ads = []
    for group in groups:
        for ad in provider._rows(group["id"] + "/ads", AD_FIELDS):
            if ad_id is not None and ad.get("id") != ad_id:
                continue
            if str(ad.get("account_id")) != account_id[4:] or ad.get("adset_id") != group["id"]:
                raise ValueError("Reference ad ownership could not be verified.")
            selected = {key: ad[key] for key in AD_FIELDS.split(",") if key in ad}
            creative_id = (ad.get("creative") or {}).get("id")
            if creative_id:
                creative = provider._call("GET", _object_id(creative_id), fields=CREATIVE_FIELDS)
                if creative.get("id") != creative_id or str(creative.get("account_id")) != account_id[4:]:
                    raise ValueError("Reference creative ownership could not be verified.")
                selected["creative"] = {key: creative[key] for key in CREATIVE_FIELDS.split(",") if key in creative}
            selected_ads.append(selected)
            if len(selected_ads) > 100:
                raise ValueError("The reference has more than 100 ads. Select a reference adset_id and/or ad_id.")
    if ad_id is not None and not selected_ads:
        raise ValueError("The reference ad was not found under the selected campaign/ad set.")
    return {
        "mode": provider.mode, "account_id": account_id,
        "account": {key: account[key] for key in ACCOUNT_FIELDS.split(",") if key in account},
        "campaign": {key: campaign[key] for key in CAMPAIGN_FIELDS.split(",") if key in campaign},
        "ad_sets": groups, "ads": selected_ads,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "instruction": "Select the intended ad set and ad before inheriting settings. Omitted fields are unknown. "
                       "Resolve the new budget, schedule, creative and creation status explicitly and show the resulting plan.",
    }
