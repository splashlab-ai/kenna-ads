"""Optional local MCP adapter. The CLI and this adapter share the same operations."""

import json
import re
import secrets
from pathlib import Path
import sys

from .campaign_plan import SPEC_SCHEMA
from .media import MAX_IMAGE_BASE64


VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_MESSAGE = MAX_IMAGE_BASE64 + 64 * 1024  # One inline image plus the JSON-RPC envelope.
PLAN_ID = {"type": "string", "minLength": 1, "maxLength": 128}


def _object(properties, *, description=None, required=None):
    schema = {"type": "object", "properties": properties, "additionalProperties": False,
              "required": list(properties) if required is None else required}
    if description:
        schema["description"] = description
    return schema


def _string(description, **constraints):
    return {"type": "string", "description": description, "minLength": 1, **constraints}


ACCOUNT_ID = _string("Meta advertising account ID returned by list_ad_accounts.",
                     pattern="^act_[0-9]+$", maxLength=64)
MEDIA_PATH = _string("Absolute local path of the file the user selected for this ad account.", maxLength=4096)
CAMPAIGN = _object({
    "name": _string("Campaign name to display in Ads Manager."),
    "account_id": ACCOUNT_ID,
    "page_id": _string("Numeric Facebook Page ID returned by list_ad_assets.", pattern="^[0-9]+$"),
    "objective": _string("Meta campaign objective. This release supports website traffic.",
                         enum=["OUTCOME_TRAFFIC"]),
}, description="One campaign for the user's selected ad account and Facebook Page.")
AD_SET = _object({
    "name": _string("Ad set name to display in Ads Manager."),
    "country": _string("One ISO 3166-1 alpha-2 country code.", pattern="^[A-Za-z]{2}$"),
    "currency": _string("Ad account currency. This release supports USD.", enum=["USD"]),
    "timezone": _string("IANA timezone name of the selected account, for example America/Los_Angeles."),
    "lifetime_budget": _string("Total USD shared by every variant over the full schedule, in major "
                               "units as an exact decimal string, e.g. 350.00.", pattern="^[0-9]+([.][0-9]{1,2})?$"),
    "start_time": _string("Start date and time in ISO 8601 with offset matching the account timezone."),
    "end_time": _string("End date and time in ISO 8601 with offset matching the account timezone."),
}, description="One ad set for Facebook Feed, optimized for link clicks. Specify its budget once.")
AD = _object({
    "name": _string("Variant's ad name to display in Ads Manager."),
    "headline": _string("Final headline approved for this image."),
    "primary_text": _string("Final primary advertising copy."),
    "image_hash": _string("Existing account image hash selected from list_ad_assets.",
                          pattern="^[A-Fa-f0-9]{32}$"),
    "destination_url": _string("Absolute product landing page URL."),
})
NATIVE_PLAN = {
    "materials_confirmed": {"type": "boolean", "description": "True only after the user has selected these actual creatives."},
    "campaign": CAMPAIGN, "ad_set": AD_SET,
    "ads": {"type": "array", "items": AD, "minItems": 1, "maxItems": 100,
            "description": "One entry per single-image ad under this ad set."},
}

# Direct callers on cached v0.1 schemas can finish an in-progress launch.
# Newly discovered tools expose only the structured campaign contract.
_FIELD_MAP = {"type": "object", "maxProperties": 32, "additionalProperties": {"type": "string"}}
_LEGACY_PREPARE = _object({
    "csv_text": {"type": "string", "minLength": 1, "maxLength": 1000000},
    "mapping": _object({"columns": _FIELD_MAP, "defaults": _FIELD_MAP}, required=[]),
    "materials_confirmed": {"type": "boolean"},
}, required=["csv_text", "materials_confirmed"])


def _tool(name, description, properties, required, *, read=False, destructive=False, remote=True, idempotent=True):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object", "properties": properties,
            "required": required, "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": read, "destructiveHint": destructive,
            "idempotentHint": idempotent, "openWorldHint": remote,
        },
    }


TOOLS = {
    tool["name"]: tool for tool in [
        _tool("ask_user", "Ask one unanswered business question through the host's form and wait for "
              "the user's answer. Omit choices for free text. Never request credentials or secrets here. "
              "If status is host_question_required, use the host's own question UI or conversation.",
              {"prompt": _string("Question shown to the user.", maxLength=500),
               "choices": {"type": "array", "maxItems": 10, "items": _string("Choice label.", maxLength=120)}},
              ["prompt"], read=True, remote=False, idempotent=False),
        _tool("get_meta_connection", "Check local Meta credential status. If needed, start an in-conversation "
              "connection with start_meta_connection, then verify access with list_ad_accounts.", {}, [], read=True),
        _tool("start_meta_connection", "Open a short-lived, local Meta token form. Show the user the returned "
              "authorization_url in the conversation. After entry, call get_meta_connection and list_ad_accounts.",
              {}, [], remote=False, idempotent=False),
        _tool("connect_meta_token", "Save an existing token only when the user explicitly wants to provide it in "
              "ordinary chat or the host supplies it through protected secret input. Chat and tool history "
              "may retain ordinary messages and arguments. For private entry offer start_meta_connection.",
              {"token": _string("Existing Meta access token. Do not repeat it in any response.", maxLength=8192)},
              ["token"], remote=False, destructive=True),
        _tool("list_ad_accounts", "List advertising accounts available to the configured Meta "
              "identity, including their IDs, currencies and time zones.", {}, [], read=True),
        _tool("list_ad_assets", "List available Pages, images, Pixels and advertisable apps for the selected "
              "ad account. Present named candidates for user selection. Check discovery_errors before treating a collection as empty.",
              {"account_id": ACCOUNT_ID},
              ["account_id"], read=True),
        _tool("get_reference_campaign", "Read a reference campaign and its ad sets, ad identities, "
              "creatives, conversion assets, budgets, bids and attribution. Resolve a specific adset_id "
              "and ad_id when children have different settings. Preserve the user's explicit overrides "
              "and show inherited values before preparing the new campaign.",
              {"account_id": ACCOUNT_ID,
               "campaign_id": _string("Reference campaign ID.", pattern="^[0-9]+$"),
               "adset_id": _string("Optional reference ad set within this campaign.", pattern="^[0-9]+$"),
               "ad_id": _string("Optional reference ad within the selected campaign/ad set.", pattern="^[0-9]+$")},
              ["account_id", "campaign_id"], read=True),
        _tool("upload_ad_image", "Upload a selected single-image creative to the chosen account's "
              "asset library and return its image_hash for prepare_launch. Supply image content "
              "from the host as plain base64, or use upload_ad_image_file for a local path. This writes media to the "
              "account without activating an ad.",
              {"account_id": ACCOUNT_ID, "filename": _string("JPEG or PNG file name with its extension, without a path.", maxLength=180),
               "image_base64": _string("Base64-encoded image bytes.", maxLength=MAX_IMAGE_BASE64)},
              ["account_id", "filename", "image_base64"], idempotent=False),
        _tool("upload_ad_image_file", "Upload a selected local image to the account and return its image hash.",
              {"account_id": ACCOUNT_ID, "file_path": MEDIA_PATH}, ["account_id", "file_path"], idempotent=False),
        _tool("upload_ad_video_file", "Upload a selected local video in chunks. Keep the returned video ID "
              "while Meta processes it; use get_ad_video_status before staging.",
              {"account_id": ACCOUNT_ID, "file_path": MEDIA_PATH}, ["account_id", "file_path"], idempotent=False),
        _tool("get_ad_video_status", "Check whether the chosen video in this ad account is ready for an ad.",
              {"account_id": ACCOUNT_ID, "video_id": _string("Numeric Meta video ID.", pattern="^[0-9]+$")},
              ["account_id", "video_id"], read=True),
        _tool("prepare_launch", "Assemble campaign, ad_set and ads directly from the current "
              "conversation or the upstream research. Validate them and save a versioned plan for "
              "review. Show the shared budget, schedule, audience and creative variants to the user.",
              NATIVE_PLAN, list(NATIVE_PLAN), remote=False),
        _tool("validate_campaign", "Check an incomplete or complete sales/app campaign draft. "
              "Return missing fields and invalid combinations so the agent can ask only the unresolved "
              "questions. The draft comes from conversation context and reference campaign reads.",
              {"spec": {"type": "object", "additionalProperties": True}}, ["spec"], read=True, remote=False),
        _tool("prepare_campaign", "Prepare one reviewed Meta sales or app campaign with multiple "
              "ad sets and assigned image/video ads. Accept CBO/ABO, daily/lifetime budgets and "
              "explicit conversion/attribution settings. For multiple campaigns, call once per campaign "
              "and show aggregate budgets across the returned plans. Creates a local immutable plan.",
              {"spec": SPEC_SCHEMA}, ["spec"], remote=False),
        _tool("stage_launch", "Create paused campaign, ad set, creative and ad objects in the "
              "selected mode. Present the receipt and previews to the user.",
              {"plan_id": PLAN_ID}, ["plan_id"]),
        _tool("activate_launch", "Activate a fully staged plan. In Meta mode this can spend the "
              "approved budget. Obtain the user's explicit approval for this exact plan first, "
              "in the host conversation, then pass ACTIVATE <plan_id>. Test-only and PAUSED plans cannot activate.",
              {"plan_id": PLAN_ID, "confirmation": {"type": "string", "minLength": 1, "maxLength": 160}},
              ["plan_id", "confirmation"], destructive=True),
        _tool("get_launch_status", "Read the saved receipt, including any unresolved writes. "
              "Set refresh to true to read the latest available provider statuses.",
              {"plan_id": PLAN_ID, "refresh": {"type": "boolean", "default": False}},
              ["plan_id"], read=True),
    ]
}


def _error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _json(value):
    # ASCII escaping keeps raw newlines, controls and lone Unicode surrogates off the wire.
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def _result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _tool_error(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


def _tool_result(receipt, version):
    result = {"isError": False, "content": [{"type": "text", "text": _json(receipt)}]}
    if version != "2025-03-26":
        result["structuredContent"] = receipt
    return result


def _validate_value(schema, value, path):
    if schema is True:
        return
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict):
            raise ValueError(f"{path} must be an object.")
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                raise ValueError(f"Missing {path}.{key}.")
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            raise ValueError(f"{path} contains too many fields.")
        for key, entry in value.items():
            field = properties.get(key, schema.get("additionalProperties"))
            if not field:
                raise ValueError(f"Unexpected field in {path}. Use the named fields in the tool schema.")
            _validate_value(field, entry, f"{path}.{key}")
    elif kind == "array":
        minimum, maximum = schema.get("minItems", 0), schema.get("maxItems", 10000)
        if not isinstance(value, list) or not minimum <= len(value) <= maximum:
            raise ValueError(f"{path} requires {minimum}–{maximum} entries.")
        for index, entry in enumerate(value):
            _validate_value(schema["items"], entry, f"{path}[{index}]")
    elif kind == "integer":
        if type(value) is not int:
            raise ValueError(f"{path} must be an integer.")
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            raise ValueError(f"{path} is outside the supported range.")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"Invalid {path} value.")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"{path} must be a boolean.")
    else:
        if not isinstance(value, str) or len(value) < schema.get("minLength", 0):
            raise ValueError(f"{path} must be a string with at least {schema.get('minLength', 0)} characters.")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ValueError(f"{path} exceeds its length limit.")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"{path} must be one of {', '.join(schema['enum'])}.")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise ValueError(f"Invalid {path} format.")


def _invoke(service, name, arguments, version):
    try:
        legacy = name == "prepare_launch" and "csv_text" in arguments
        schema = _LEGACY_PREPARE if legacy else TOOLS[name]["inputSchema"]
        _validate_value(schema, arguments, "arguments")
        if legacy:
            receipt = service.prepare(arguments["csv_text"], mapping=arguments.get("mapping"), materials_confirmed=arguments["materials_confirmed"])
        elif name == "get_meta_connection":
            receipt = service.connection_status()
        elif name == "start_meta_connection":
            receipt = service.start_meta_connection()
        elif name == "connect_meta_token":
            receipt = service.connect_meta_token(arguments["token"])
        elif name == "list_ad_accounts":
            receipt = service.accounts()
        elif name == "list_ad_assets":
            receipt = service.assets(arguments["account_id"])
        elif name == "get_reference_campaign":
            receipt = service.reference_campaign(**arguments)
        elif name == "upload_ad_image":
            receipt = service.upload_ad_image(arguments["account_id"], arguments["filename"], arguments["image_base64"])
        elif name in ("upload_ad_image_file", "upload_ad_video_file"):
            path = Path(arguments["file_path"])
            if not path.is_absolute():
                raise ValueError("Select a local file and supply its absolute path.")
            upload = service.upload_ad_image_file if name == "upload_ad_image_file" else service.upload_ad_video_file
            try:
                receipt = upload(arguments["account_id"], path)
            except (FileNotFoundError, PermissionError, IsADirectoryError):
                return _tool_error("Select a readable media file on the computer running Kenna.")
        elif name == "get_ad_video_status":
            receipt = service.ad_video_status(arguments["account_id"], arguments["video_id"])
        elif name == "prepare_launch":
            receipt = service.prepare_launch(arguments["campaign"], arguments["ad_set"], arguments["ads"], materials_confirmed=arguments["materials_confirmed"])
        elif name == "validate_campaign":
            receipt = service.validate_campaign(arguments["spec"])
        elif name == "prepare_campaign":
            receipt = service.prepare_campaign(arguments["spec"])
        elif name == "stage_launch":
            receipt = service.stage(arguments["plan_id"])
        elif name == "activate_launch":
            receipt = service.activate(arguments["plan_id"], arguments["confirmation"])
        else:
            receipt = service.status(arguments["plan_id"], refresh=arguments.get("refresh", False))
        return _tool_result(receipt, version)
    except ValueError as exc:
        if name == "connect_meta_token":
            return _tool_error("Could not save this credential. Check connection status or use the private connection form.")
        return _tool_error(str(exc)[:4000])
    except Exception:
        # Unexpected transport/database failures may carry request URLs or local configuration.
        return _tool_error("The launch operation could not complete. Check the saved status before retrying.")


class _Questions:
    """Correlate a nested client form with the tool call that requested it."""

    def __init__(self):
        self.supported = False
        self.pending = None

    def configure(self, capabilities, version):
        feature = capabilities.get("elicitation") if isinstance(capabilities, dict) else None
        self.supported = (version != "2025-03-26" and isinstance(feature, dict)
                          and (not feature or isinstance(feature.get("form"), dict)))

    def ask(self, request_id, arguments, version):
        from .questions import validate_question
        try:
            question = validate_question(arguments)
        except ValueError as exc:
            return _result(request_id, _tool_error(str(exc)))
        if not self.supported:
            return _result(request_id, _tool_result({"status": "host_question_required", **question}, version))
        if self.pending is not None:
            return _result(request_id, _tool_error("Wait for the open question before asking the next one."))
        # Form mode is implicit in both supported elicitation protocol versions.
        choices = question.get("choices", [])
        properties = {"answer": {"type": "string", "minLength": 1, "maxLength": 4096}}
        schema = {"type": "object", "properties": properties}
        if choices:
            properties["answer"] = {"type": "string", "enum": choices}
            properties["other"] = {"type": "string", "title": "Or enter another answer", "maxLength": 4096}
        else:
            schema["required"] = ["answer"]
        form_id = "kenna-question-" + secrets.token_hex(16)
        self.pending = (form_id, request_id, question)
        return {"jsonrpc": "2.0", "id": form_id, "method": "elicitation/create",
                "params": {"message": question["prompt"], "requestedSchema": schema}}

    def cancel(self, params):
        if not self.pending or not isinstance(params, dict) or params.get("requestId") != self.pending[1]:
            return None
        form_id = self.pending[0]
        self.pending = None
        return {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": form_id}}

    def receive(self, message, version):
        if not self.pending or self.pending[0] != message["id"]:
            return None
        _, request_id, question = self.pending
        self.pending = None
        if "error" in message:
            outcome = {"status": "host_question_required", **question}
        else:
            result = message.get("result")
            action = result.get("action") if isinstance(result, dict) else None
            if action in ("decline", "cancel"):
                outcome = {"status": "cancelled"}
            elif action == "accept":
                content = result.get("content")
                if not isinstance(content, dict):
                    return _result(request_id, _tool_error("The host did not return a form answer."))
                answer = content.get("answer", "")
                other = content.get("other", "")
                choices = question.get("choices", [])
                if (not isinstance(answer, str) or not isinstance(other, str)
                        or (other and not choices) or (answer and choices and answer not in choices)):
                    return _result(request_id, _tool_error("The host returned an invalid form answer."))
                # The free-text field overrides a selection, including automatic dropdown defaults.
                answer = other.strip() or answer.strip()
                if not 1 <= len(answer) <= 4096:
                    return _result(request_id, _tool_error("An answer of 1 to 4096 characters is required."))
                outcome = {"status": "answered", "answer": answer}
            else:
                return _result(request_id, _tool_error("The host returned an invalid form action."))
        return _result(request_id, _tool_result(outcome, version))


def _dispatch(service, message, version, questions=None):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid JSON-RPC message.")
    request_id = message.get("id")
    method = message.get("method")
    if "id" not in message:
        if not isinstance(method, str):
            return _error(None, -32600, "Invalid JSON-RPC notification.")
        if method == "notifications/cancelled" and questions:
            return questions.cancel(message.get("params"))
        return None
    if type(request_id) not in (int, str):
        return _error(None, -32600, "Invalid request id.")
    if method is None and ("result" in message or "error" in message):
        return questions.receive(message, version) if questions else None
    if not isinstance(method, str):
        return _error(request_id, -32600, "Invalid method.")
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _error(request_id, -32602, "Expected an object for params.")
    if method == "initialize":
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            return _error(request_id, -32602, "Missing protocolVersion.")
        negotiated = requested if requested in VERSIONS else VERSIONS[0]
        if questions:
            questions.configure(params.get("capabilities", {}), negotiated)
        return _result(request_id, {
            "protocolVersion": negotiated,
            "serverInfo": {"name": "kenna-ads", "version": "1.0.0"},
            "capabilities": {"tools": {"listChanged": False}},
        })
    if method == "ping":
        return _result(request_id, {})
    if not version:
        return _error(request_id, -32002, "Initialize this connection first.")
    if method == "tools/list":
        if params.get("cursor"):
            return _error(request_id, -32602, "Unknown cursor.")
        return _result(request_id, {"tools": list(TOOLS.values())})
    if method != "tools/call":
        return _error(request_id, -32601, "Unknown method.")
    name = params.get("name")
    if not isinstance(name, str) or name not in TOOLS:
        return _error(request_id, -32602, "Unknown tool.")
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        return _error(request_id, -32602, "Expected an object for arguments.")
    if name == "ask_user":
        return (questions or _Questions()).ask(request_id, arguments, version)
    return _result(request_id, _invoke(service, name, arguments, version))


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field.")
    return fields


def _reject_constant(_constant):
    raise ValueError("Expected a JSON number.")


def handle(service, raw, version=None, *, questions=None):
    try:
        message = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return _error(None, -32700, "Invalid UTF-8 JSON.")
    return _dispatch(service, message, version, questions)


def run_stdio(service, *, source=None, sink=None):
    """Run until stdin closes. Optional binary streams support embedding and tests."""
    source = sys.stdin.buffer if source is None else source
    sink = sys.stdout.buffer if sink is None else sink
    version = None
    questions = _Questions()
    while raw := source.readline(MAX_MESSAGE + 1):
        if len(raw) > MAX_MESSAGE:
            while raw and not raw.endswith(b"\n"):
                raw = source.readline(MAX_MESSAGE)
            response = _error(None, -32600, "Message exceeds the size limit.")
        else:
            response = handle(service, raw, version, questions=questions)
        if response is not None:
            result = response.get("result", {})
            if "protocolVersion" in result:
                version = result["protocolVersion"]
            sink.write(_json(response).encode("ascii") + b"\n")
            sink.flush()

