#!/usr/bin/env python3
"""Local Meta advertising CLI; optional MCP uses the same operations over stdio."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from kenna.app import make_application, state_directory


MAX_INPUT = 2 * 1024 * 1024
DEMO_ONLY = False  # The installer pins this for packages built with --demo.


def output(value):
    text = json.dumps(value, ensure_ascii=False, indent=2)
    if sys.stdout.isatty():
        text = "".join(ch if ch in "\n\t" or ch.isprintable() else ascii(ch)[1:-1] for ch in text)
    print(text)


def parser():
    cli = argparse.ArgumentParser(description="Prepare and launch Meta ads locally using user-selected creatives.")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Offline rehearsal; never calls Meta")
    connect = commands.add_parser("connect-meta", help="Save your own Meta token privately")
    mode = connect.add_mutually_exclusive_group()
    mode.add_argument("--token", action="store_true", help="Enter an existing token in a hidden terminal prompt")
    mode.add_argument("--dialog", action="store_true", help="Open a masked token dialog on the local Mac")
    mode.add_argument("--form", action="store_true", help="Return a one-use local link for private token entry")
    mode.add_argument("--token-stdin", action="store_true", help="Accept a token via private non-interactive stdin")
    questions = commands.add_parser("ask-user", help="Ask for missing launch details on the local computer")
    questions.add_argument("--json", default="-", help="Question JSON from stdin (-) or a file")
    commands.add_parser("connection", help="Show authorization status, never the credential")
    commands.add_parser("accounts", help="List accessible accounts (read only)")
    commands.add_parser("assets", help="List Pages, media, Pixels and apps for user selection (read only)").add_argument("account_id")
    for command, help_text in (
        ("upload-image", "Upload a selected ad image from this computer"),
        ("upload-video", "Upload a selected video file in chunks"),
    ):
        upload = commands.add_parser(command, help=help_text)
        upload.add_argument("account_id")
        upload.add_argument("file", type=Path)
    video = commands.add_parser("video-status", help="Check processing for an account video")
    video.add_argument("account_id")
    video.add_argument("video_id")
    reference = commands.add_parser("reference", help="Read the user's selected reference campaign")
    reference.add_argument("account_id")
    reference.add_argument("campaign_id")
    reference.add_argument("--adset-id")
    reference.add_argument("--ad-id")
    for command in ("validate-campaign", "prepare-campaign", "prepare"):
        entry = commands.add_parser(command, help="Accept the agent's structured JSON via stdin")
        entry.add_argument("--json", default="-", help="- for stdin, or a JSON file path")
    for command in ("stage", "activate", "status", "reconcile"):
        entry = commands.add_parser(command)
        entry.add_argument("plan_id")
        if command == "activate":
            entry.add_argument("--confirm", required=True, help="ACTIVATE <plan_id>, after explicit user approval")
        elif command == "status":
            entry.add_argument("--refresh", action="store_true", help="Read current Meta statuses")
        elif command == "reconcile":
            entry.add_argument("slot", help="An unresolved creation step, such as ad:1")
            entry.add_argument("remote_id", help="Existing Meta object ID verified for that step")
    commands.add_parser("mcp", help="Optional stdio adapter; starts no HTTP server")
    return cli


def read_input(path):
    if path == "-":
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    else:
        with Path(path).open("rb") as source:
            raw = source.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("Launch JSON exceeds 2 MiB.")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("Supply one JSON object prepared from the conversation.")
    return result


def demonstration():
    from tempfile import TemporaryDirectory
    from kenna.app import Application
    from kenna.providers import DemoProvider
    sample = Path(__file__).resolve().parent / "examples" / "launch.json"
    with TemporaryDirectory() as directory:
        app = Application(directory, DemoProvider(Path(directory) / "demo.json"))
        prepared = app.prepare_launch(**json.loads(sample.read_text(encoding="utf-8")))
        plan_id = prepared["plan_id"]
        staged = app.stage(plan_id)
        submitted = app.activate(plan_id, staged["confirmation_text"])
        repeated = app.activate(plan_id, staged["confirmation_text"])
        return {"mode": "demo", "plan_id": plan_id, "summary": prepared["summary"],
                "workflow": [receipt["state"] for receipt in (prepared, staged, submitted)],
                "ads": repeated["ads"], "objects_created": len(repeated["objects"]),
                "repeat_returned_same_objects": repeated["objects"] == submitted["objects"]}


def main(argv=None):
    args = parser().parse_args(argv)
    os.umask(0o077)
    if DEMO_ONLY:
        os.environ["KENNA_MODE"] = "demo"
    try:
        if args.command == "demo":
            output(demonstration())
            return 0
        if args.command == "connect-meta":
            if os.getenv("KENNA_MODE", "meta") != "meta":
                raise ValueError("Token entry is available only in Meta mode. Offline demos do not need a token.")
            from kenna.desktop_auth import DesktopAuth, connect_interactive, connect_dialog
            if args.token_stdin:
                if sys.stdin.isatty():
                    raise ValueError("Use private non-interactive input or the masked token prompt.")
                raw = sys.stdin.buffer.read(8195)
                if len(raw) > 8194 or not raw.isascii():
                    raise ValueError("Enter a valid Meta access token.")
                result = DesktopAuth(state_directory()).save_token(raw.decode("ascii"))
            elif args.dialog:
                result = connect_dialog(state_directory())
            elif args.form:
                from kenna.auth_form import start_token_form
                result = start_token_form(state_directory())
            else:
                result = connect_interactive(state_directory(), token_only=True)
            output(result)
            return 0
        if args.command == "ask-user":
            from kenna.questions import ask_local
            output(ask_local(read_input(args.json)))
            return 0
        app = make_application()
        if args.command == "mcp":
            from kenna.mcp import run_stdio
            run_stdio(app)
            return 0
        if args.command == "connection":
            result = app.connection_status()
        elif args.command == "accounts":
            result = app.accounts()
        elif args.command == "assets":
            result = app.assets(args.account_id)
        elif args.command == "upload-image":
            result = app.upload_ad_image_file(args.account_id, args.file)
        elif args.command == "upload-video":
            result = app.upload_ad_video_file(args.account_id, args.file)
        elif args.command == "video-status":
            result = app.ad_video_status(args.account_id, args.video_id)
        elif args.command == "reference":
            result = app.reference_campaign(args.account_id, args.campaign_id, args.adset_id, args.ad_id)
        elif args.command in ("prepare-campaign", "validate-campaign", "prepare"):
            spec = read_input(args.json)
            if args.command == "prepare":
                if set(spec) != {"campaign", "ad_set", "ads", "materials_confirmed"}:
                    raise ValueError("Supply campaign, ad_set, ads and materials_confirmed:true.")
                result = app.prepare_launch(**spec)
            elif args.command == "validate-campaign":
                result = app.validate_campaign(spec)
            else:
                result = app.prepare_campaign(spec)
        elif args.command == "stage":
            result = app.stage(args.plan_id)
        elif args.command == "status":
            result = app.status(args.plan_id, refresh=args.refresh)
        elif args.command == "reconcile":
            result = app.journal.reconcile(args.plan_id, args.slot, args.remote_id)
        else:
            result = app.activate(args.plan_id, args.confirm)
        output(result)
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, EOFError) as error:
        print(f"kenna: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
