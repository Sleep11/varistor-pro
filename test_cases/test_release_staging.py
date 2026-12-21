import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
STAGE_SCRIPT = PROJECT_ROOT / "tools" / "stage_release.py"


class ReleaseStagingTest(unittest.TestCase):
    def test_staging_copies_manual_to_formal_and_portable_docs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dist").mkdir()
            (root / "sounds").mkdir()
            (root / "docs" / "release").mkdir(parents=True)
            (root / "dist" / "U1mATester.exe").write_bytes(b"exe")
            (root / "version.json").write_text('{"version":"3.1.0"}', encoding="utf-8")
            (root / "sounds" / "safe.wav").write_bytes(b"wav")
            (root / "docs" / "使用说明.md").write_text("manual", encoding="utf-8")
            (root / "docs" / "release" / "README.md").write_text("release", encoding="utf-8")
            (root / "docs" / "release" / "ACCEPTANCE.md").write_text("acceptance", encoding="utf-8")

            result = subprocess.run(
                [sys.executable, str(STAGE_SCRIPT), "--root", str(root)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            self.assertEqual((root / "release" / "docs" / "使用说明.md").read_text(encoding="utf-8"), "manual")
            self.assertEqual((root / "release" / "portable" / "docs" / "使用说明.md").read_text(encoding="utf-8"), "manual")
            self.assertEqual((root / "release" / "README.md").read_text(encoding="utf-8"), "release")
            self.assertEqual((root / "release" / "ACCEPTANCE.md").read_text(encoding="utf-8"), "acceptance")
            self.assertEqual((root / "release" / "U1mATester.exe").read_bytes(), b"exe")
            self.assertEqual((root / "release" / "portable" / "U1mATester.exe").read_bytes(), b"exe")
            self.assertTrue((root / "release" / "portable" / "portable.flag").is_file())

    def test_staging_prefers_varistorpro_exe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dist").mkdir()
            (root / "sounds").mkdir()
            (root / "docs" / "release").mkdir(parents=True)
            (root / "dist" / "VaristorPro.exe").write_bytes(b"vp-exe")
            (root / "version.json").write_text('{"version":"3.1.0"}', encoding="utf-8")
            (root / "sounds" / "safe.wav").write_bytes(b"wav")
            (root / "docs" / "使用说明.md").write_text("manual", encoding="utf-8")
            (root / "docs" / "release" / "README.md").write_text("release", encoding="utf-8")
            (root / "docs" / "release" / "ACCEPTANCE.md").write_text("acceptance", encoding="utf-8")

            result = subprocess.run(
                [sys.executable, str(STAGE_SCRIPT), "--root", str(root)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            self.assertEqual((root / "release" / "VaristorPro.exe").read_bytes(), b"vp-exe")
            self.assertEqual((root / "release" / "portable" / "VaristorPro.exe").read_bytes(), b"vp-exe")


if __name__ == "__main__":
    unittest.main()
