"""敏感字段脱敏与诊断包安全导出。"""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from voltage_current_tester.diagnostics import export_diagnostics_bundle
from voltage_current_tester.paths import AppPaths
from voltage_current_tester.sensitivity import (
    redact_sensitive_frame,
    redact_sensitive_text,
    sanitize_app_config,
)


class SensitivityTest(unittest.TestCase):
    def test_redact_arm_token_in_protocol_frame(self) -> None:
        line = (
            "STATUS,BOOT_ID=0000000000000001,ARM_TOKEN=3132333435363738393A3B3C3D3E3F40,"
            "RESIDUAL_SAFE=1,CRC=ABCD"
        )
        out = redact_sensitive_frame(line)
        self.assertIn("ARM_TOKEN=***", out)
        self.assertNotIn("3132333435363738393A3B3C3D3E3F40", out)
        self.assertIn("BOOT_ID=0000000000000001", out)

    def test_redact_bearer_and_api_key(self) -> None:
        text = 'Authorization: Bearer abc.def.ghi api_key=super-secret-key'
        out = redact_sensitive_text(text)
        self.assertIn("Bearer ***", out)
        self.assertIn("api_key=***", out)
        self.assertNotIn("super-secret-key", out)

    def test_sanitize_app_config_masks_server_secrets(self) -> None:
        cfg = sanitize_app_config(
            {
                "mode": "真实串口",
                "server": {
                    "base_url": "http://127.0.0.1:18080",
                    "auth_token": "tok-live",
                    "api_key": "key-live",
                },
            }
        )
        self.assertEqual(cfg["server"]["auth_token"], "***")
        self.assertEqual(cfg["server"]["api_key"], "***")
        self.assertEqual(cfg["server"]["base_url"], "http://127.0.0.1:18080")

    def test_diagnostics_bundle_excludes_plaintext_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config_dir = root / "config"
            logs_dir = root / "logs"
            config_dir.mkdir()
            (logs_dir / "serial").mkdir(parents=True)
            (config_dir / "app.json").write_text(
                json.dumps(
                    {
                        "server": {
                            "auth_token": "secret-token-value",
                            "api_key": "secret-api-key",
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (logs_dir / "serial" / "serial.log").write_text(
                "RX << STATUS,ARM_TOKEN=AABBCCDDEEFF00112233445566778899,CRC=0000\n",
                encoding="utf-8",
            )
            paths = AppPaths(
                portable=True,
                app_root=root,
                config_dir=config_dir,
                calibration_dir=root / "calibration",
                device_dir=root / "device",
                logs_dir=logs_dir,
                backup_dir=root / "backup",
                results_dir=root / "Results",
                csv_dir=root / "CSV",
                reports_dir=root / "Reports",
                export_dir=root / "Export",
                sounds_dir=root / "sounds",
                docs_dir=root / "docs",
            )
            for d in (
                paths.calibration_dir, paths.device_dir, paths.backup_dir,
                paths.results_dir, paths.csv_dir, paths.reports_dir,
                paths.export_dir, paths.sounds_dir, paths.docs_dir,
            ):
                d.mkdir(parents=True, exist_ok=True)
            out = export_diagnostics_bundle(
                root / "diag.zip",
                paths=paths,
                recent_comm_text="RX << STATUS,ARM_TOKEN=11223344556677889900AABBCCDDEEFF,CRC=1111",
            )
            with zipfile.ZipFile(out) as zf:
                names = set(zf.namelist())
                self.assertIn("config/app.sanitized.json", names)
                self.assertNotIn("config/app.json", names)
                sanitized = json.loads(zf.read("config/app.sanitized.json"))
                self.assertEqual(sanitized["server"]["auth_token"], "***")
                self.assertEqual(sanitized["server"]["api_key"], "***")
                comm = zf.read("logs/comm_recent.log").decode("utf-8")
                self.assertIn("ARM_TOKEN=***", comm)
                self.assertNotIn("11223344556677889900AABBCCDDEEFF", comm)
                serial = zf.read("logs/serial/serial.log").decode("utf-8")
                self.assertIn("ARM_TOKEN=***", serial)
                self.assertNotIn("AABBCCDDEEFF00112233445566778899", serial)


if __name__ == "__main__":
    unittest.main()
