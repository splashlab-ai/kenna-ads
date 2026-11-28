"""Exercise the files a skill-only installer actually copies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts.install import ROOT, build


SKILL = Path("skills/launch-meta-ads")


@unittest.skipUnless(os.name == "posix", "POSIX skill launcher")
class StandaloneSkillTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="Kenna Skill ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.cwd = self.root / "unrelated project"
        self.cwd.mkdir()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.root),
                    "KENNA_MODE": "demo", "PYTHONDONTWRITEBYTECODE": "1"}

    def launch(self, skill, *args, stdin=None):
        result = subprocess.run(["sh", str(skill / "scripts/kenna.sh"), *args],
                                cwd=self.cwd, env=self.env, input=stdin,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout

    def test_copied_skill_works_without_repository_or_marketplace(self):
        skill = self.root / ".agents" / SKILL
        shutil.copytree(ROOT / SKILL, skill, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for path in skill.rglob("*"):
            if path.is_symlink():
                self.assertTrue(path.resolve(strict=True).is_relative_to(skill), path)
        self.assertIn("runtime ready", self.launch(skill, "setup"))
        accounts = json.loads(self.launch(skill, "accounts"))
        self.assertTrue(accounts["accounts"])
        self.assertEqual(accounts["mode"], "demo")
        demo = json.loads(self.launch(skill, "demo"))
        self.assertTrue(demo["repeat_returned_same_objects"])
        self.assertGreater(demo["objects_created"], 0)

        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                           "clientInfo": {"name": "skill-test", "version": "1"}}}
        response = json.loads(self.launch(skill, "mcp", stdin=json.dumps(init) + "\n"))
        self.assertEqual(response["result"]["serverInfo"]["name"], "kenna-ads")

    def test_legacy_demo_plugin_pins_its_skill_launcher_to_demo(self):
        package = build(ROOT, self.root / "market", demo=True)
        self.env["KENNA_MODE"] = "meta"
        connection = json.loads(self.launch(package / SKILL, "connection"))
        self.assertEqual(connection["mode"], "demo")
