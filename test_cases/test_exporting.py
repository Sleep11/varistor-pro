from __future__ import annotations

import importlib.util
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from voltage_current_tester.coordinator import (
    CoordinatorConfig,
    MeasurementResult,
    POST_TEST_SAFE,
    SAFETY_RESIDUAL_SAFE,
    TestCoordinator,
    VALID_COMPLETE,
)
from voltage_current_tester.protocol import DataSample


class ExportingModuleTest(unittest.TestCase):
    def test_exporting_module_exists(self) -> None:
        self.assertIsNotNone(
            importlib.util.find_spec("voltage_current_tester.exporting"),
            "Excel/报告导出必须位于独立模块，避免阻塞或耦合测试状态机",
        )


class ExportingTest(unittest.TestCase):
    def _coordinator(self) -> TestCoordinator:
        coordinator = TestCoordinator(CoordinatorConfig())
        coordinator.state = POST_TEST_SAFE
        coordinator.result_state = VALID_COMPLETE
        coordinator.safety = SAFETY_RESIDUAL_SAFE
        coordinator._device = "SIMULATOR"
        coordinator._firmware = "1.0.0"
        coordinator._boot_id = "0123456789ABCDEF"
        coordinator._session = "ABCDEF0123456789"
        coordinator.samples = [
            DataSample(
                session=coordinator._session, seq=1, out=995,
                voltage_v=Decimal("4995"), current_ua=Decimal("999"),
                v_status="OK", i_status="OK", sample_id=1,
                i_bound_ua=None, stop=None,
                output_command_disabled=None, hv_disable_feedback=None,
                raw="DATA,SESSION=ABCDEF0123456789,SEQ=1,OUT=995,V=4995,I=999",
            ),
            DataSample(
                session=coordinator._session, seq=2, out=1000,
                voltage_v=Decimal("5005"), current_ua=Decimal("1001"),
                v_status="OK", i_status="OK", sample_id=2,
                i_bound_ua=None, stop="TARGET_REACHED",
                output_command_disabled=True, hv_disable_feedback=True,
                raw="DATA,SESSION=ABCDEF0123456789,SEQ=2,OUT=1000,V=5005,I=1001,STOP=TARGET_REACHED",
            ),
        ]
        coordinator.final_result = MeasurementResult(
            result_state=VALID_COMPLETE,
            u1ma_v=Decimal("5000"), v75_v=Decimal("3750"),
            i75_ua=Decimal("3"), stop_reason="TARGET_REACHED",
        )
        coordinator.counters.send_count = 3
        coordinator.counters.recv_count = 3
        return coordinator

    def _context(self):
        from voltage_current_tester.exporting import ExportContext

        return ExportContext(
            product_id="ZN-001", batch_id="B-01", mode="模拟器",
            port="COM3", baud="115200", parameter_mode="标准测试",
            profile_id="SIM-DOWNSTREAM-V1",
            exported_at=datetime(2026, 8, 14, 9, 30, tzinfo=timezone(timedelta(hours=8))),
            events=(
                {"event": "TX", "line": "SET,SESSION=ABCDEF0123456789,SEQ=1,OUT=995"},
                {"event": "RX", "line": "DATA,SESSION=ABCDEF0123456789,SEQ=1,OUT=995"},
            ),
            operation_log="测试开始\n测试完成",
            communication_log="TX >> SET\nRX << DATA",
        )

    def test_workbook_has_three_formatted_sheets(self) -> None:
        from voltage_current_tester.exporting import build_excel_workbook

        workbook = build_excel_workbook(self._coordinator(), self._context())
        self.assertIsNotNone(workbook)
        self.assertEqual(workbook.sheetnames, ["测试概要", "采样数据", "通信事件"])
        sample_sheet = workbook["采样数据"]
        self.assertEqual(sample_sheet.freeze_panes, "A2")
        self.assertEqual(sample_sheet.auto_filter.ref, "A1:L3")
        self.assertEqual(sample_sheet.column_dimensions["L"].width, 80)
        self.assertEqual(sample_sheet["A1"].value, "SEQ")
        self.assertEqual(sample_sheet["C2"].value, Decimal("4995"))
        self.assertEqual(sample_sheet["C2"].number_format, "0.00")
        self.assertEqual(sample_sheet["G1"].value, "I_BOUND µA")
        self.assertEqual(sample_sheet["J1"].value, "OUTPUT_COMMAND_DISABLED")
        self.assertEqual(sample_sheet["K1"].value, "HV_DISABLE_FEEDBACK")
        self.assertEqual(sample_sheet["J3"].value, 1)
        self.assertEqual(sample_sheet["K3"].value, 1)
        self.assertTrue(sample_sheet["L2"].alignment.wrap_text)

        summary_values = [cell.value for row in workbook["测试概要"] for cell in row]
        self.assertIn("当前时区", summary_values)
        self.assertIn("通信发送/接收", summary_values)
        self.assertIn("达到目标并完成本地关断（TARGET_REACHED）", summary_values)
        self.assertIn("残压安全（RESIDUAL_SAFE）", summary_values)

    def test_workbook_saves_as_one_reopenable_file(self) -> None:
        from openpyxl import load_workbook
        from voltage_current_tester.exporting import save_excel_workbook

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "result.xlsx"
            save_excel_workbook(path, self._coordinator(), self._context())
            self.assertEqual([item.name for item in Path(tmp).iterdir()], ["result.xlsx"])
            workbook = load_workbook(path, read_only=False, data_only=False)
            self.assertEqual(workbook["测试概要"]["B2"].value, "3.1.0")
            self.assertEqual(workbook["采样数据"].max_row, 3)
            self.assertEqual(workbook["通信事件"].max_row, 3)

    def test_excel_save_reports_monotonic_progress(self) -> None:
        from voltage_current_tester.exporting import save_excel_workbook

        progress_updates: list[tuple[int, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "progress.xlsx"
            save_excel_workbook(
                path, self._coordinator(), self._context(),
                progress=lambda percent, text: progress_updates.append((percent, text)),
            )
        percentages = [percent for percent, _text in progress_updates]
        self.assertTrue(percentages)
        self.assertEqual(percentages[0], 0)
        self.assertEqual(percentages[-1], 100)
        self.assertEqual(percentages, sorted(percentages))
        self.assertTrue(any("采样" in text for _percent, text in progress_updates))

    def test_desktop_directory_prefers_windows_known_folder(self) -> None:
        from voltage_current_tester.exporting import desktop_directory

        expected = Path("D:/OperatorDesktop")
        with patch("voltage_current_tester.exporting._windows_desktop_directory", return_value=expected):
            self.assertEqual(desktop_directory(), expected)

    def test_report_is_summary_first_and_raw_logs_are_screen_only(self) -> None:
        import voltage_current_tester.exporting as exporting

        builder = getattr(exporting, "build_report_html", lambda *_args: "")
        text = builder(self._coordinator(), self._context())
        self.assertIn("<section class='result-grid'>", text)
        self.assertIn("<svg", text)
        self.assertIn("安全证据", text)
        self.assertIn("<details class='screen-only'>", text)
        self.assertIn("@page{size:A4 portrait", text)
        self.assertNotIn("<th>raw</th>", text.lower())
        self.assertLess(text.index("测试结论"), text.index("采样附录"))

    def test_report_header_uses_chinese_status_and_explicit_timezone(self) -> None:
        from voltage_current_tester.exporting import build_report_html

        text = build_report_html(self._coordinator(), self._context())
        self.assertIn("导出时间：2026-08-14 09:30:00", text)
        self.assertIn("当前时区：UTC+08:00", text)
        self.assertIn("达到目标并完成本地关断（TARGET_REACHED）", text)
        self.assertIn("残压安全（RESIDUAL_SAFE）", text)

    def test_vi_svg_handles_empty_and_constant_samples(self) -> None:
        import voltage_current_tester.exporting as exporting

        builder = getattr(exporting, "build_vi_svg", lambda *_args: "")
        self.assertIn("暂无有效曲线数据", builder([]))
        constant = [self._coordinator().samples[0], self._coordinator().samples[0]]
        svg = builder(constant)
        self.assertIn("<svg", svg)
        self.assertNotIn("nan", svg.lower())
        self.assertNotIn("inf", svg.lower())

    def test_report_curve_uses_exported_axis_mode(self) -> None:
        from voltage_current_tester.exporting import build_report_html

        current_x = replace(self._context(), axis_mode="电流-电压")
        voltage_x = replace(self._context(), axis_mode="电压-电流")
        current_x_html = build_report_html(self._coordinator(), current_x)
        voltage_x_html = build_report_html(self._coordinator(), voltage_x)
        self.assertIn(">电流 (µA)</text>", current_x_html)
        self.assertIn(">电压 (V)</text>", current_x_html)
        self.assertIn(">电压 (V)</text>", voltage_x_html)
        self.assertIn(">电流 (µA)</text>", voltage_x_html)
        self.assertIn("aria-label='电流-电压曲线'", current_x_html)
        self.assertIn("aria-label='电压-电流曲线'", voltage_x_html)

    def test_vi_svg_swaps_sample_coordinates_with_axis_mode(self) -> None:
        from voltage_current_tester.exporting import build_vi_svg

        samples = [
            SimpleNamespace(voltage_v=0, current_ua=0, v_status="OK", i_status="OK"),
            SimpleNamespace(voltage_v=100, current_ua=80, v_status="OK", i_status="OK"),
            SimpleNamespace(voltage_v=200, current_ua=100, v_status="OK", i_status="OK"),
        ]
        current_x = build_vi_svg(samples, "电流-电压")
        voltage_x = build_vi_svg(samples, "电压-电流")
        self.assertIn("62.0,272.0 604.4,148.0 740.0,24.0", current_x)
        self.assertIn("62.0,272.0 401.0,73.6 740.0,24.0", voltage_x)

    def test_report_never_calls_residual_safe_when_shutdown_evidence_is_incomplete(self) -> None:
        from voltage_current_tester.exporting import build_report_html

        coordinator = self._coordinator()
        coordinator.samples[-1] = replace(
            coordinator.samples[-1], hv_disable_feedback=False,
        )
        text = build_report_html(coordinator, self._context())
        self.assertIn("<th>软件残压结论</th><td>禁止接触</td>", text)
        self.assertNotIn("<th>软件残压结论</th><td>已确认安全</td>", text)

    def test_log_highlighting_shared_rules_and_html_report_sync(self) -> None:
        from voltage_current_tester.exporting import build_report_html
        from voltage_current_tester.log_highlighting import classify_log_line

        self.assertEqual(classify_log_line("15:00:01  ERR,CODE=BAD_CRC 校验失败"), "error")
        self.assertEqual(classify_log_line("15:00:02  紧急关断(DISABLE_OUTPUT)已发送"), "error")
        self.assertEqual(classify_log_line("15:00:03  WARNING,超时重试第 1 次"), "warn")
        self.assertEqual(classify_log_line("15:00:04  U1mA = 5000.00 V,测试完成"), "success")
        self.assertEqual(classify_log_line("CRC错误: 0"), "normal")
        self.assertEqual(classify_log_line("[连接与线程]"), "section")

        ctx = replace(
            self._context(),
            operation_log=(
                "15:00:01  设备握手成功\n"
                "15:00:02  WARNING,非标准阈值 LIMIT=500\n"
                "15:00:03  ERR,CODE=BAD_CRC 测试无效"
            ),
            communication_log=(
                "TX >> SET,SESSION=ABCDEF0123456789,SEQ=1,OUT=995,CRC=12AB\n"
                "RX << ERR,CODE=BAD_CRC"
            ),
        )
        html_text = build_report_html(self._coordinator(), ctx)
        self.assertIn("log-error", html_text)
        self.assertIn("log-warn", html_text)
        self.assertIn("log-success", html_text)
        self.assertIn("tok-tx", html_text)
        self.assertIn("tok-crc", html_text)
        self.assertIn("输出命令禁用", html_text)
        self.assertIn("HV 关断反馈", html_text)
        self.assertIn("桌面端（V3.1）支持光标悬停读数、滚轮缩放、滑条定位与拖拽平移/选点", html_text)
        self.assertIn("尚未连接网页后台服务器", html_text)


if __name__ == "__main__":
    unittest.main()
