import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.install import MARKET, NAME, ROOT, build


class LocalPluginTest(unittest.TestCase):
    def test_package_and_marketplace_entrypoints(self):
        with tempfile.TemporaryDirectory(prefix="kenna plugin ") as directory:
            market = Path(directory) / "market"
            package = build(ROOT, market, with_mcp=True)
            self.assertEqual(build(ROOT, market, with_mcp=True), package)
            for catalog, key in [(".claude-plugin", None), (".agents/plugins", "path")]:
                data = json.loads((market / catalog / "marketplace.json").read_text())
                self.assertEqual(data["name"], MARKET)
                entry, = data["plugins"]
                self.assertEqual(entry["name"], NAME)
                src = entry["source"][key] if key else entry["source"]
                self.assertEqual(market / src, package)
            self.assertTrue((package / "skills/launch-meta-ads/SKILL.md").is_file())
            self.assertEqual(set(p.suffix for p in (package / "kenna").iterdir() if p.is_file()), {".py"})
            for manifest, placeholder in [("mcp.json", "${PLUGIN_ROOT}"), (".mcp.json", "${CLAUDE_PLUGIN_ROOT}")]:
                mcp = json.loads((package / manifest).read_text())["mcpServers"][NAME]
                self.assertEqual(mcp["command"], "sh" if os.name == "posix" else "python3")
                entry, mode = mcp["args"]
                transport = [mcp["command"], entry.replace(placeholder, str(package)), mode]
                init = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
                    "capabilities": {}, "protocolVersion": "2025-11-25",
                    "clientInfo": {"name": "kenna-install-test", "version": "1"},
                }}
                brief = {
                    "materials_confirmed": True,
                    "campaign": {"name": "Conversation launch", "account_id": "act_100000000001",
                                 "page_id": "200000000001", "objective": "OUTCOME_TRAFFIC"},
                    "ad_set": {"name": "US feed", "country": "US", "currency": "USD",
                               "timezone": "America/Los_Angeles", "lifetime_budget": "125.80",
                               "start_time": "2030-08-01T09:00:00-07:00", "end_time": "2030-08-08T09:00:00-07:00"},
                    "ads": [{"name": "Trail grip", "headline": "Trail season", "primary_text": "Stable footing.",
                             "image_hash": "1" * 32, "destination_url": "https://example.com/trail"}],
                }
                messages = [
                    init,
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                     "params": {"name": "get_meta_connection", "arguments": {}}},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "prepare_launch", "arguments": brief}},
                ]
                result = subprocess.run(transport, input="".join(json.dumps(m) + "\n" for m in messages),
                                        cwd=directory, env=self.demo_env(directory),
                                        capture_output=True, text=True, timeout=10, check=True)
                responses = {r["id"]: r["result"] for r in map(json.loads, result.stdout.splitlines())}
                tools = {item["name"]: item for item in responses[1]["tools"]}
                self.assertTrue({"prepare_launch", "stage_launch", "activate_launch", "get_meta_connection",
                                 "get_launch_status", "list_ad_accounts", "list_ad_assets", "upload_ad_image"} <= tools.keys())
                self.assertEqual(set(tools["prepare_launch"]["inputSchema"]["properties"]), {"campaign", "ad_set", "ads", "materials_confirmed"})
                self.assertFalse(responses[2].get("isError"), responses[2])
                self.assertFalse(responses[3].get("isError"), responses[3])
                receipt = responses[3]["structuredContent"]
                self.assertEqual(receipt["mode"], "demo")
                self.assertEqual(receipt["state"], "prepared")
                self.assertEqual(receipt["plan"]["budget_minor"], 12580)

    @staticmethod
    def demo_env(directory):
        # The entrypoint sees neither live credentials nor the operator's state.
        import os
        return {"PATH": os.environ["PATH"], "HOME": directory, "KENNA_MODE": "demo"}

    def test_default_package_is_skill_and_cli_without_an_auto_started_server(self):
        with tempfile.TemporaryDirectory() as directory:
            package = build(ROOT, Path(directory) / "market")
            self.assertTrue((package / "kenna_agent.py").is_file())
            self.assertTrue((package / "skills/launch-meta-ads/SKILL.md").is_file())
            self.assertFalse((package / "mcp.json").exists())
            self.assertFalse((package / ".mcp.json").exists())
            manifest = json.loads((package / ".codex-plugin/plugin.json").read_text())
            self.assertNotIn("mcpServers", manifest)
            result = subprocess.run([sys.executable, str(package / "kenna_agent.py"), "demo"],
                                    cwd=directory, env=self.demo_env(directory),
                                    capture_output=True, text=True, timeout=10, check=True)
            self.assertEqual(json.loads(result.stdout)["mode"], "demo")

    def test_refuses_unrelated_marketplace_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "another installation"):
                build(ROOT, Path(directory))

    def test_demo_install_pins_only_the_demo_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            market = Path(directory) / "market"
            normal = build(ROOT, market, with_mcp=True)
            demo = build(ROOT, market, demo=True, with_mcp=True)
            self.assertNotEqual(normal, demo)
            for filename in (".mcp.json", "mcp.json"):
                self.assertNotIn("env", json.loads((normal / filename).read_text())["mcpServers"][NAME])
                self.assertEqual({"KENNA_MODE": "demo"}, json.loads((demo / filename).read_text())["mcpServers"][NAME]["env"])
