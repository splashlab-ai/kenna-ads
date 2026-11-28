"""Build a source ZIP from reviewed files. Run: python3 scripts/release.py"""
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

if __package__:
    from .install import SKILL_DIR, SKILL_FILES
else:
    from install import SKILL_DIR, SKILL_FILES

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ("plugin.json", ".codex-plugin/plugin.json", ".claude-plugin/plugin.json")
PUBLIC_IMAGES = (
    Path("docs/assets/kenna-ads-overview.webp"),
    Path("docs/assets/kenna-ads-campaign-launch.webp"),
)
# Add new public files explicitly. Local notes, old distributions, and new
# runtime artifacts do not become public just because they appear in the tree.
PUBLIC_FILES = {
    "": [*MANIFESTS, ".gitignore", ".mcp.json", "mcp.json", "README.md", "kenna_agent.py"],
    "docs": "campaign-parameters.md hosts.md local-auth.md recovery.md remote.md user-inputs.md".split(),
    "examples": "field-map.json launch.json research.csv".split(),
    "scripts": "install.py kenna.sh release.py".split(),
    SKILL_DIR: SKILL_FILES,
    "kenna": ["__init__.py"],
    "tests": (
        "__init__.py test_agent_workflow.py test_app.py test_asset_discovery.py test_auth_form.py "
        "test_campaign_plan.py test_campaign_provider.py test_campaign_workflow.py test_cli.py "
        "test_desktop_auth.py test_intake.py test_json_receipts.py test_launch.py test_local_questions.py "
        "test_mcp.py test_mcp_questions.py test_media.py test_multi_launch.py test_native_plan.py "
        "test_packaging.py test_plan.py test_providers.py test_release.py test_runtime_setup.py test_skill_install.py test_video_upload.py"
    ).split(),
}


def public_sources(root):
    names = [Path(folder) / name for folder, entries in PUBLIC_FILES.items() for name in entries]
    names.extend(PUBLIC_IMAGES)
    for optional in ("LICENSE", "NOTICE"):
        if os.path.lexists(root / optional):
            names.append(Path(optional))
    sources = {}
    for name in sorted(names, key=lambda path: path.as_posix()):
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing or symlinked release file: {name}")
        data = path.read_bytes()
        sources[name.as_posix()] = data
        if name in PUBLIC_IMAGES:
            continue
        text = data.decode("utf-8")
        # The public repository is English-only. Keep input handling multilingual.
        scripts = ("CJK ", "KANGXI ", "BOPOMOFO ", "IDEOGRAPHIC ", "FULLWIDTH ")
        if any(unicodedata.name(ch, "").startswith(scripts) for ch in text if not ch.isascii()):
            raise ValueError(f"Use English text and punctuation in public files: {name}")
    return sources


def release_version(sources):
    versions = [json.loads(sources[name])["version"] for name in MANIFESTS]
    version = versions[0]
    if len(set(versions)) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Plugin manifests must agree on a numeric release version.")
    mcp_versions = re.findall(
        r'"serverInfo"\s*:\s*\{\s*"name"\s*:\s*"kenna-ads"\s*,\s*"version"\s*:\s*"([^"]+)"\s*\}',
        sources[f"{SKILL_DIR}/scripts/kenna/mcp.py"].decode(),
    )
    if mcp_versions != [version]:
        raise ValueError("MCP serverInfo must advertise the plugin version.")
    archive_names = re.findall(r"kenna-ads-(\d+\.\d+\.\d+)\.zip", sources["README.md"].decode())
    if set(archive_names) != {version}:
        raise ValueError("README download instructions must match the release version.")
    if sources["examples/launch.json"] != sources[f"{SKILL_DIR}/scripts/examples/launch.json"]:
        raise ValueError("The public example must match the standalone skill's demo.")
    return version


def build(root=ROOT):
    root = Path(root).resolve()
    sources = public_sources(root)
    version = release_version(sources)
    dist = root / "dist"
    if dist.is_symlink():
        raise ValueError("Choose a release directory inside the source tree.")
    dist.mkdir(exist_ok=True)
    target = dist / f"kenna-ads-{version}.zip"
    with NamedTemporaryFile(dir=dist, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with ZipFile(temp, "w") as archive:
            for name, data in sources.items():
                # Stable timestamp, permissions and path; no local filesystem metadata.
                item = ZipInfo(f"kenna-ads/{name}", date_time=(1980, 1, 1, 0, 0, 0))
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                archive.writestr(item, data, compress_type=ZIP_DEFLATED)
        temp.chmod(0o644)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    output = build()
    print(f"{output.name}  SHA-256 {hashlib.sha256(output.read_bytes()).hexdigest()}")
