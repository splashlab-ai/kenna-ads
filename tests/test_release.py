import shutil
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from scripts.release import ROOT, build, public_sources


class SourceReleaseTests(unittest.TestCase):
    def test_only_public_files_ship_and_rebuilds_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in public_sources(ROOT):
                dest = root / relative
                dest.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(ROOT / relative, dest)
            (root / "docs" / "private-note.md").write_text("not for redistribution")
            (root / "LICENSE").write_text("example license supplied by caller")
            first = build(root).read_bytes()
            second = build(root)
            self.assertEqual(second.read_bytes(), first)
            with ZipFile(second) as archive:
                self.assertIn("kenna-ads/LICENSE", archive.namelist())
                self.assertNotIn("kenna-ads/docs/private-note.md", archive.namelist())
                self.assertIsNone(archive.testzip())
            (root / "docs" / "hosts.md").write_text(chr(0x4E00), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "English"):
                build(root)
            shutil.copyfile(ROOT / "docs" / "hosts.md", root / "docs" / "hosts.md")
            (root / "README.md").write_text("Download kenna-ads-0.0.1.zip")
            with self.assertRaisesRegex(ValueError, "README"):
                build(root)
            self.assertEqual(second.read_bytes(), first)


if __name__ == "__main__":
    unittest.main()
