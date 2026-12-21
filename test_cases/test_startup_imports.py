from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class StartupImportTest(unittest.TestCase):
    def _run_python(self, script: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )

    def test_app_import_does_not_load_excel_backend(self) -> None:
        result = self._run_python(
            "import sys; "
            "import voltage_current_tester.app_v3; "
            "print('openpyxl' in sys.modules)"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "False")

    def test_report_only_path_does_not_load_excel_backend(self) -> None:
        result = self._run_python(
            "import sys; "
            "from voltage_current_tester.exporting import build_vi_svg; "
            "build_vi_svg([]); "
            "print('openpyxl' in sys.modules)"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "False")

    def test_excel_api_loads_backend_on_first_use(self) -> None:
        result = self._run_python(
            "import sys; "
            "from datetime import datetime, timezone; "
            "from voltage_current_tester.coordinator import CoordinatorConfig, TestCoordinator; "
            "from voltage_current_tester.exporting import ExportContext, build_excel_workbook; "
            "coordinator = TestCoordinator(CoordinatorConfig()); "
            "context = ExportContext('', '', '模拟器', '', '115200', '标准测试', '', "
            "datetime.now(timezone.utc), ()); "
            "before = 'openpyxl' in sys.modules; "
            "workbook = build_excel_workbook(coordinator, context); "
            "print(before, 'openpyxl' in sys.modules, '|'.join(workbook.sheetnames))"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            "False True 测试概要|采样数据|通信事件",
        )


if __name__ == "__main__":
    unittest.main()
