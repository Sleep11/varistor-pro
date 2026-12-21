"""V3.1 路径 / 设置 / 诊断包基础测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from voltage_current_tester.diagnostics import export_diagnostics_bundle
from voltage_current_tester.paths import AppPaths, ensure_runtime_dirs, resource_dir
from voltage_current_tester.settings import AppSettings, UiSettings, load_settings, save_settings
from voltage_current_tester.version import SOFTWARE_VERSION


class PathsSettingsTest(unittest.TestCase):
    @staticmethod
    def _paths(root: Path) -> AppPaths:
        return AppPaths(
            portable=True, app_root=root, config_dir=root / "config",
            calibration_dir=root / "calibration", device_dir=root / "device",
            logs_dir=root / "logs", backup_dir=root / "backup",
            results_dir=root / "Results", csv_dir=root / "CSV",
            reports_dir=root / "Reports", export_dir=root / "Export",
            sounds_dir=root / "sounds", docs_dir=root / "docs",
        )

    def test_software_version_is_310(self) -> None:
        self.assertEqual(SOFTWARE_VERSION, "3.1.0")

    def test_frozen_onefile_resources_resolve_from_meipass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(sys, "_MEIPASS", tmp, create=True):
                self.assertEqual(resource_dir(), Path(tmp).resolve())

    def test_load_settings_creates_default_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                portable=True,
                app_root=root,
                config_dir=root / "config",
                calibration_dir=root / "calibration",
                device_dir=root / "device",
                logs_dir=root / "logs",
                backup_dir=root / "backup",
                results_dir=root / "Results",
                csv_dir=root / "CSV",
                reports_dir=root / "Reports",
                export_dir=root / "Export",
                sounds_dir=root / "sounds",
                docs_dir=root / "docs",
            )
            settings = load_settings(paths)
            self.assertTrue(paths.app_config_path.is_file())
            self.assertEqual(settings.limit, "1000")
            settings.product_id = "P-001"
            save_settings(settings, paths)
            again = load_settings(paths)
            self.assertEqual(again.product_id, "P-001")

    def test_corrupt_settings_are_quarantined_before_safe_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = ensure_runtime_dirs(self._paths(Path(tmp)))
            paths.app_config_path.write_text("{broken", encoding="utf-8")

            settings = load_settings(paths)

            self.assertEqual(settings.limit, "1000")
            quarantined = list(paths.config_dir.glob("app.json.corrupt-*"))
            self.assertEqual(len(quarantined), 1)
            self.assertEqual(quarantined[0].read_text(encoding="utf-8"), "{broken")

    def test_invalid_ui_values_fall_back_to_bounded_defaults(self) -> None:
        settings = AppSettings.from_dict({
            "ui": {
                "log_max_lines": "invalid", "comm_max_lines": -5,
                "digit_refresh_ms": 0, "chart_refresh_ms": 999999,
            }
        })

        self.assertEqual(settings.ui.log_max_lines, 2000)
        self.assertEqual(settings.ui.comm_max_lines, 1000)
        self.assertEqual(settings.ui.digit_refresh_ms, 40)
        self.assertEqual(settings.ui.chart_refresh_ms, 60)

    def test_ui_default_log_height_is_220(self) -> None:
        self.assertEqual(UiSettings().log_height, 220)

    def test_diagnostics_zip_contains_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = ensure_runtime_dirs(
                AppPaths(
                    portable=True,
                    app_root=root,
                    config_dir=root / "config",
                    calibration_dir=root / "calibration",
                    device_dir=root / "device",
                    logs_dir=root / "logs",
                    backup_dir=root / "backup",
                    results_dir=root / "Results",
                    csv_dir=root / "CSV",
                    reports_dir=root / "Reports",
                    export_dir=root / "Export",
                    sounds_dir=root / "sounds",
                    docs_dir=root / "docs",
                )
            )
            save_settings(AppSettings(), paths)
            out = Path(tmp) / "diag.zip"
            export_diagnostics_bundle(
                out,
                paths=paths,
                recent_log_text="hello",
                recent_comm_text="TX >> SET",
            )
            self.assertTrue(out.is_file())
            with zipfile.ZipFile(out) as zf:
                names = zf.namelist()
                self.assertIn("version.json", names)
                self.assertIn("config/app.sanitized.json", names)
                self.assertNotIn("config/app.json", names)
                ver = json.loads(zf.read("version.json"))
                self.assertEqual(ver["software_version"], "3.1.0")
                sanitized = json.loads(zf.read("config/app.sanitized.json"))
                server = sanitized.get("server") or {}
                for key in ("auth_token", "api_key"):
                    if server.get(key):
                        self.assertEqual(server[key], "***")



if __name__ == "__main__":
    unittest.main()
