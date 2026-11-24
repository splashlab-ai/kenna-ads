import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.install import ROOT


@unittest.skipUnless(os.name == "posix", "POSIX bootstrap")
class RuntimeSetupTest(unittest.TestCase):
    def test_repair_then_reuse_private_runtime_without_installing_again(self):
        with tempfile.TemporaryDirectory(prefix="Kenna runtime ") as directory:
            root = Path(directory)
            tools_dir = root / "tools"
            tools_dir.mkdir()
            python = tools_dir / "python3"
            python.write_text("#!/bin/sh\nexit 1\n")  # Missing or too old.
            python.chmod(0o700)
            uv = tools_dir / "uv"
            uv.write_text(
                "#!" + sys.executable + "\n" +
                """import os, sys
from pathlib import Path
args = sys.argv[1:]
log = Path(os.environ["TEST_UV_LOG"])
with log.open("a") as stream:
    print(args, file=stream)
if "venv" in args:
    assert args[args.index("--python") + 1] == "3.13"
    binary = Path(args[-1]) / "bin" / "python"
    binary.parent.mkdir(parents=True)
    # The freshly installed interpreter has no tzdata until pip succeeds.
    binary.write_text("#!/bin/sh\\nexit 1\\n")
    binary.chmod(0o700)
elif args[-1] == "tzdata":
    if os.environ.get("TEST_FAIL_REPAIR"):
        sys.exit(9)
    binary = Path(args[args.index("--python") + 1])
    binary.unlink()
    binary.symlink_to(sys.executable)
else:
    sys.exit(8)
""")
            uv.chmod(0o700)
            log = root / "uv.log"
            env = {**os.environ, "PATH": str(tools_dir) + os.pathsep + os.environ["PATH"],
                   "XDG_DATA_HOME": str(root / "data"), "TEST_UV_LOG": str(log)}
            cmd = ["sh", str(ROOT / "scripts/kenna.sh"), "setup"]
            failed = subprocess.run(cmd, env={**env, "TEST_FAIL_REPAIR": "1"}, capture_output=True)
            self.assertNotEqual(failed.returncode, 0)
            directory = root / "data/kenna-ads/runtime"
            self.assertEqual(list(directory.iterdir()), [])
            first = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
            self.assertIn("runtime ready", first.stdout)
            self.assertEqual(len(log.read_text().splitlines()), 4)
            uv.unlink()
            second = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
            self.assertEqual(first.stdout, second.stdout)
            self.assertEqual(second.stderr, "")
            self.assertEqual(len(log.read_text().splitlines()), 4)
