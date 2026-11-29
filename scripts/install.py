#!/usr/bin/env python3
"""Build an isolated local plugin marketplace and install through a host's CLI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
NAME = "kenna-ads"
MARKET = "kenna-ads-local"
MARKER = ".kenna-marketplace-v1"
SKILL_DIR = "skills/launch-meta-ads"
SKILL_FILES = [
    "LICENSE", "SKILL.md", "input.md", "references/launch-brief.md", "references/sample-campaign.md",
    "scripts/kenna.sh", "scripts/python-runtime.sh", "scripts/kenna_agent.py", "scripts/examples/launch.json",
    *("scripts/kenna/" + name for name in (
        "__init__.py app.py auth_form.py campaign_plan.py campaign_provider.py campaign_review.py cli.py "
        "desktop_auth.py intake.py launch.py mcp.py media.py plan.py providers.py questions.py video_upload.py"
    ).split()),
]


def package_files(root, demo=False, with_mcp=False):
    # Only shipped code, manifests and the shared workflow enter the host cache.
    with_mcp = with_mcp or demo
    files = [root / p for p in (
        "plugin.json", ".claude-plugin/plugin.json",
        ".codex-plugin/plugin.json", "kenna_agent.py", "scripts/kenna.sh", "kenna/__init__.py", "examples/launch.json",
    )]
    if with_mcp:
        files.extend(root / name for name in ("mcp.json", ".mcp.json"))
    files.extend(root / SKILL_DIR / name for name in SKILL_FILES)
    if (root / "LICENSE").is_file():
        files.append(root / "LICENSE")
    contents = {p.relative_to(root): p.read_bytes() for p in files}
    if not with_mcp:
        codex_manifest = json.loads(contents[Path(".codex-plugin/plugin.json")])
        codex_manifest.pop("mcpServers", None)
        contents[Path(".codex-plugin/plugin.json")] = (json.dumps(codex_manifest, indent=2) + "\n").encode()
    if demo:
        cli = Path(SKILL_DIR) / "scripts/kenna/cli.py"
        contents[cli] = contents[cli].replace(
            b"DEMO_ONLY = False", b"DEMO_ONLY = True")
    if with_mcp:
        for name in ("mcp.json", ".mcp.json"):
            manifest = json.loads(contents[Path(name)])
            server = manifest["mcpServers"][NAME]
            if os.name != "posix":
                server["command"] = "python3"
                server["args"][0] = server["args"][0].replace("/scripts/kenna.sh", "/kenna_agent.py")
            if demo:
                server["env"] = {"KENNA_MODE": "demo"}
            contents[Path(name)] = (json.dumps(manifest, indent=2) + "\n").encode()
    return contents


def write_json(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(contents, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(f.name, path)


def build(root, marketplace, demo=False, with_mcp=False):
    marketplace.parent.mkdir(parents=True, exist_ok=True)
    try:
        marketplace.mkdir(mode=0o700)
    except FileExistsError:
        if not (marketplace / MARKER).is_file():
            raise ValueError(f"Choose a fresh --marketplace-dir; {marketplace} belongs to another installation.")
    else:
        (marketplace / MARKER).touch(mode=0o600)
    files = package_files(root, demo=demo, with_mcp=with_mcp)
    digest = hashlib.sha256()
    for path, content in sorted(files.items()):
        digest.update(str(path).encode() + b"\0" + hashlib.sha256(content).digest())
    release = digest.hexdigest()[:16]
    rel = f"./packages/{release}/{NAME}"
    package = marketplace / rel
    if not package.exists():
        package.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=package.parent) as temp:
            staging = Path(temp) / NAME
            for path, content in files.items():
                dest = staging / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
            try:
                staging.rename(package)
            except OSError:
                if not package.is_dir():
                    raise
    description = json.loads(files[Path("plugin.json")])["description"]
    write_json(marketplace / ".claude-plugin/marketplace.json", {
        "name": MARKET, "owner": {"name": "Kenna Ads"}, "description": "Local Kenna Ads releases",
        "plugins": [{"name": NAME, "source": rel, "description": description}],
    })
    write_json(marketplace / ".agents/plugins/marketplace.json", {
        "name": MARKET, "plugins": [{
            "name": NAME, "source": {"source": "local", "path": rel},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Productivity",
        }],
    })
    return package


def verify_source(host, marketplace):
    raw = subprocess.check_output([host, "plugin", "marketplace", "list", "--json"], text=True)
    records = json.loads(raw)
    if host == "codex":
        records = records["marketplaces"]
    for record in records:
        if record["name"] == MARKET:
            existing = record.get("path") if host == "claude" else record.get("root")
            if not existing or Path(existing).resolve() != marketplace:
                raise ValueError(f"Marketplace {MARKET} already points elsewhere. Choose its current directory or resolve the name conflict.")
            break


def main():
    default_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=["claude", "codex", "muse"])
    parser.add_argument("--marketplace-dir", type=Path, default=default_data / NAME / "marketplace")
    parser.add_argument("--build-only", action="store_true", help="Build the local catalog without calling the host")
    parser.add_argument("--with-mcp", action="store_true", help="Also register the optional local stdio tools")
    parser.add_argument("--demo", action="store_true", help="Enable stdio tools pinned to offline demo mode")
    args = parser.parse_args()
    marketplace = args.marketplace_dir.expanduser().resolve()
    if not args.build_only and not shutil.which(args.host):
        parser.error(f"Install the {args.host} CLI or use --build-only.")
    if not args.build_only and args.host != "muse":
        verify_source(args.host, marketplace)
    package = build(ROOT, marketplace, demo=args.demo, with_mcp=args.with_mcp)
    if args.build_only:
        print(package)
        return
    if args.host == "muse":
        subprocess.run(["muse", "plugins", "install", str(package)], check=True)
        print("Inspect kenna-ads and allow local script execution; optional MCP tools need the host's approval.")
        return
    host = args.host
    subprocess.run([host, "plugin", "marketplace", "add", str(marketplace)], check=True)
    action = "install" if host == "claude" else "add"
    subprocess.run([host, "plugin", action, f"{NAME}@{MARKET}"], check=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        sys.exit(f"Kenna install: {exc}")
