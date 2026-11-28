"""Build an immutable Meta launch plan from agent-supplied objects or a research CSV."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from datetime import datetime
from ipaddress import ip_address
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


GROUP_COLUMNS = (
    "campaign_name", "adset_name", "account_id", "page_id", "objective", "country",
    "currency", "timezone", "budget_type", "budget_amount", "start_time", "end_time",
)
AD_COLUMNS = ("ad_name", "headline", "primary_text", "image_hash", "destination_url")
COLUMNS = GROUP_COLUMNS + AD_COLUMNS
# Public tool fields and their names in the persisted plan.
CAMPAIGN_FIELDS = {
    "name": "campaign_name", "account_id": "account_id", "page_id": "page_id", "objective": "objective",
}
AD_SET_FIELDS = {
    "name": "adset_name", "country": "country", "currency": "currency", "timezone": "timezone",
    "lifetime_budget": "budget_amount", "start_time": "start_time", "end_time": "end_time",
}
AD_FIELDS = {
    "name": "ad_name", "headline": "headline", "primary_text": "primary_text",
    "image_hash": "image_hash", "destination_url": "destination_url",
}
MAX_ADS = 100

# ISO 3166-1 alpha-2 assignments from the public-domain IANA tzdb iso3166.tab.
COUNTRIES = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
""".split())
SCHEDULE_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def delivery_settings() -> dict:
    """Return the delivery settings shown at review and sent with this plan."""
    return {
        "publisher_platforms": ["facebook"],
        "facebook_positions": ["feed"],
        "optimization_goal": "LINK_CLICKS",
        "billing_event": "IMPRESSIONS",
        "bid_strategy": "LOWEST_COST_WITHOUT_CAP",
        "call_to_action_type": "LEARN_MORE",
        "special_ad_categories": [],
        "age_min": 18,
        "age_max": 65,
        "advantage_audience": 0,
        "destination_type": "WEBSITE",
        "buying_type": "AUCTION",
    }


class _FieldError(ValueError):
    """A field validation failure, before adding the caller's input location."""

    def __init__(self, field: str, reason: str):
        super().__init__(reason)
        self.field = field


def _budget(value: str) -> int:
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
        raise _FieldError("budget_amount", "enter a positive USD amount with up to 2 decimal places")
    dollars, _, cents = value.partition(".")
    amount = int(dollars) * 100 + int(cents.ljust(2, "0"))
    if not amount:
        raise _FieldError("budget_amount", "budget must be greater than zero")
    return amount


def _schedule(value: str, zone: ZoneInfo, field: str) -> datetime:
    if not SCHEDULE_PATTERN.fullmatch(value):
        raise _FieldError(field, "use YYYY-MM-DDTHH:MM:SS with a UTC offset, e.g. -08:00 or Z")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        local = stamp.astimezone(zone)
    except (ValueError, OverflowError) as exc:
        raise _FieldError(field, "invalid date, time or UTC offset") from exc
    if local.utcoffset() != stamp.utcoffset():
        raise _FieldError(field, f"UTC offset does not match {zone.key} at this time")
    return stamp


def _group(fields: dict[str, str]) -> dict:
    for field, expected in [
        ("currency", "USD"), ("budget_type", "lifetime"), ("objective", "OUTCOME_TRAFFIC"),
    ]:
        if fields[field] != expected:
            raise _FieldError(field, f"v1 supports {expected}")
    if not re.fullmatch(r"act_[1-9][0-9]*", fields["account_id"]):
        raise _FieldError("account_id", "expected act_ followed by a numeric Meta account ID")
    if not re.fullmatch(r"[1-9][0-9]*", fields["page_id"]):
        raise _FieldError("page_id", "expected a numeric Meta Page ID")
    country = fields["country"].upper()
    if country not in COUNTRIES:
        raise _FieldError("country", "enter one ISO 3166-1 alpha-2 country code")
    try:
        zone = ZoneInfo(fields["timezone"])
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise _FieldError("timezone", "expected a valid IANA time zone, e.g. America/Los_Angeles") from exc
    start = _schedule(fields["start_time"], zone, "start_time")
    end = _schedule(fields["end_time"], zone, "end_time")
    if end <= start:
        raise _FieldError("end_time", "end_time must be after start_time")
    group = {key: fields[key] for key in GROUP_COLUMNS if key != "budget_amount"}
    group.update(country=country, budget_minor=_budget(fields["budget_amount"]),
                 start_time=start.isoformat(), end_time=end.isoformat())
    return group


def _valid_url(value: str) -> bool:
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch == "\\" for ch in value):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname
        if url.scheme not in ("http", "https") or not host or url.username is not None:
            return False
        if url.port == 0:  # Accessing port also validates the port syntax and range.
            return False
        try:
            ip_address(host)
            return True
        except ValueError:
            pass
        labels = host.rstrip(".").encode("idna").decode("ascii").split(".")
    except (UnicodeError, ValueError):
        return False
    return len(labels) > 1 and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in labels
    )


def _ad(fields: dict[str, str], row: int) -> dict:
    if not re.fullmatch(r"[a-fA-F0-9]{32}", fields["image_hash"]):
        raise _FieldError("image_hash", "expected an existing 32-hex Meta ad image hash")
    if not _valid_url(fields["destination_url"]):
        raise _FieldError("destination_url", "expected an absolute HTTP(S) landing-page URL without credentials")
    ad = {key: fields[key] for key in AD_COLUMNS}
    ad.update(source_row=row, image_hash=ad["image_hash"].lower())
    return ad


def _headers(header: list[str]) -> list[str]:
    names = [name.strip() for name in header]
    duplicates = [name for name, count in Counter(names).items() if count > 1]
    missing = [name for name in COLUMNS if name not in names]
    extra = sorted(set(names).difference(COLUMNS))
    errors = []
    for description, columns in [("duplicate columns", duplicates), ("missing columns", missing),
                                 ("unrecognized columns", extra)]:
        if columns:
            errors.append(f"{description}: {', '.join(columns)}")
    if errors:
        raise ValueError("CSV header: " + "; ".join(errors))
    return names


def _require_material_selection(materials_confirmed):
    if materials_confirmed is not True:
        raise ValueError("materials_confirmed: the user must supply or select the exact creative assets "
                         "before preparing a launch; set materials_confirmed=true only after that selection")


def prepare(csv_text: str, *, materials_confirmed=False) -> dict:
    """Validate canonical UTF-8 CSV text, trace each variant to a row and share one budget."""
    _require_material_selection(materials_confirmed)
    if not isinstance(csv_text, str):
        raise ValueError("Expected UTF-8 CSV text")
    if "\0" in csv_text:
        raise ValueError("Unexpected NUL in CSV text; export the sheet as UTF-8 CSV")
    reader = csv.reader(io.StringIO(csv_text.removeprefix("\ufeff"), newline=""), strict=True)
    group = None
    ads = []
    row_number = 1
    try:
        header = _headers(next(reader, []))
        for row_number, values in enumerate(reader, start=2):
            if not values:  # Skip completely empty lines, keeping spreadsheet row numbers.
                continue
            if len(values) != len(header):
                raise ValueError(f"CSV row {row_number}: expected {len(header)} fields, found {len(values)}")
            fields = {key: value.strip() for key, value in zip(header, values)}
            missing = [key for key in COLUMNS if not fields[key]]
            if missing:
                raise _FieldError(", ".join(missing), "required value missing")
            this_group = _group(fields)
            if group is None:
                group = this_group
            elif this_group != group:
                changed = [("budget_amount" if key == "budget_minor" else key)
                           for key in group if this_group[key] != group[key]]
                raise _FieldError(", ".join(changed), "must match the first variant in this ad set")
            ads.append(_ad(fields, row_number))
    except _FieldError as exc:
        raise ValueError(f"CSV row {row_number}, {exc.field}: {exc}") from exc
    except csv.Error as exc:
        raise ValueError(f"CSV row {reader.line_num}: {exc}") from exc
    if group is None:
        raise ValueError("CSV has no ad variants; add at least one data row below the header")
    return _finalize(group, ads)


def _finalize(group: dict, ads: list[dict]) -> dict:
    plan = {"schema_version": 1, **group, "delivery": delivery_settings(), "ads": ads,
            "materials_confirmed": True}
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"plan_id": hashlib.sha256(canonical.encode("utf-8")).hexdigest(), **plan}


def _fields(data: dict, names: dict[str, str], location: str) -> dict[str, str]:
    if not isinstance(data, dict):
        raise ValueError(f"{location}: expected an object")
    unknown = data.keys() - names.keys()
    if unknown:
        labels = ", ".join(sorted(map(str, unknown)))
        raise ValueError(f"{location}: unrecognized fields: {labels}")
    missing = [name for name in names if name not in data]
    if missing:
        raise ValueError(f"{location}: missing required fields: {', '.join(missing)}")
    fields = {}
    for name, internal in names.items():
        value = data[name]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{location}.{name}: expected a nonempty string")
        if "\x00" in value:
            raise ValueError(f"{location}.{name}: unexpected NUL in text")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError(f"{location}.{name}: expected valid Unicode text") from exc
        fields[internal] = value.strip()
    return fields


def prepare_structured(campaign: dict, ad_set: dict, ads: list[dict], *, materials_confirmed=False) -> dict:
    """Prepare the host agent's launch objects, with the shared budget declared exactly once."""
    _require_material_selection(materials_confirmed)
    if not isinstance(ads, list) or not 1 <= len(ads) <= MAX_ADS:
        raise ValueError(f"ads: expected an array with 1 to {MAX_ADS} ad variants")
    group_fields = _fields(campaign, CAMPAIGN_FIELDS, "campaign")
    group_fields.update(_fields(ad_set, AD_SET_FIELDS, "ad_set"))
    group_fields["budget_type"] = "lifetime"
    try:
        group = _group(group_fields)
    except _FieldError as exc:
        paths = {key: "campaign." + name for name, key in CAMPAIGN_FIELDS.items()}
        paths.update({key: "ad_set." + name for name, key in AD_SET_FIELDS.items()})
        raise ValueError(f"{paths[exc.field]}: {exc}") from exc
    variants = []
    for index, item in enumerate(ads):
        location = f"ads[{index}]"
        fields = _fields(item, AD_FIELDS, location)
        try:
            # Preserve identifiers used by existing provider receipts for the same plan.
            variants.append(_ad(fields, index + 2))
        except _FieldError as exc:
            raise ValueError(f"{location}.{exc.field}: {exc}") from exc
    return _finalize(group, variants)
