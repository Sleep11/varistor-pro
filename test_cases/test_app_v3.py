from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# 隔离配置/静音，避免本机 data/config 与提示音干扰自动化
os.environ.setdefault("U1MA_TEST", "1")
os.environ.setdefault("U1MA_MUTE", "1")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox

from voltage_current_tester.app_v3 import AppV3
from voltage_current_tester.backends import BaseBackend, SerialBackend, SimulatorV3Backend
from voltage_current_tester.coordinator import (
    INVALID_FAULT,
    MANUAL_TERMINATED,
    VALID_COMPLETE,
)
from voltage_current_tester.protocol import build_frame
from voltage_current_tester.qt_widgets import (
    CommPrefixHighlighter,
    LineNumberPlainTextEdit,
    QtRoundedButton,
    QtRoundedCheckBox,
    QtSegmentedButton,
    QtStyledComboBox,
)
from voltage_current_tester.settings import load_settings

_DONE = frozenset({VALID_COMPLETE, MANUAL_TERMINATED, INVALID_FAULT})


def _get_qapp() -> QApplication:
    qapp = QApplication.instance()
    if qapp is None:
        qapp = QApplication([])
    assert isinstance(qapp, QApplication)
    return qapp


def _pump(duration_s: float = 0.02) -> None:
    qapp = _get_qapp()
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.004)
    qapp.processEvents()


class _FailingReadBackend(BaseBackend):
    def __init__(self) -> None:
        self.failed_event = threading.Event()
        self.closed = False

    def open(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def send(self, command: str) -> None:
        pass

    def readline(self) -> str | None:
        self.failed_event.set()
        raise OSError("usb serial cable unplugged")


class _FailingSendBackend(BaseBackend):
    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def send(self, command: str) -> None:
        raise OSError(f"tx error: {command}")

    def readline(self) -> str | None:
        return None


class AppV3Test(unittest.TestCase):
    """协议 0.3 V3.1 PySide6 + pyqtgraph 界面：全功能回归与异常路径测试。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._qapp = _get_qapp()

    def _create_app(self, *, show: bool = False) -> AppV3:
        app = AppV3()
        if show:
            app.show()
            self._qapp.processEvents()
        self.addCleanup(self._destroy_app, app)
        return app

    @staticmethod
    def _destroy_app(app: AppV3) -> None:
        app.cleanup()
        app.close()
        app.deleteLater()
        _get_qapp().processEvents()

    def _run_until_done(self, app: AppV3, max_ticks: int = 12000) -> None:
        for _ in range(max_ticks):
            app._tick()
            coordinator = app.coordinator
            if coordinator is not None and coordinator.result_state in _DONE:
                return
            time.sleep(0.0002)
        self.fail("测试未在限定 tick 内完成")

    def _wait_handshake(self, app: AppV3, max_ticks: int = 1000) -> None:
        for _ in range(max_ticks):
            app._tick()
            coordinator = app.coordinator
            assert coordinator is not None
            if coordinator.state == "VERIFIED_IDLE" and coordinator._arm_token is not None:
                return
            time.sleep(0.0002)
        self.fail("握手未在限定 tick 内完成")

    def _wait_state(self, app: AppV3, target: str, max_sec: float = 5.0) -> None:
        t0 = time.monotonic()
        while time.monotonic() - t0 < max_sec:
            app._tick()
            if app.coordinator is not None and app.coordinator.state == target:
                return
            time.sleep(0.01)
        self.fail(f"状态未在 {max_sec}s 内达到 {target}")

    def _wait_post_test_safe(self, app: AppV3, max_ticks: int = 14000) -> None:
        for _ in range(max_ticks):
            app._tick()
            coordinator = app.coordinator
            if coordinator is not None and coordinator.state == "POST_TEST_SAFE":
                app._update_status_ui()
                return
            time.sleep(0.0002)
        self.fail("测试未在限定 tick 内进入 POST_TEST_SAFE")

    def _wait_excel_export(self, app: AppV3, timeout_s: float = 5.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            app._process_export_results()
            thread = app._export_thread
            if thread is None and not app._export_in_progress:
                return
            time.sleep(0.01)
        self.fail("Excel 导出未在限定时间内完成")

    def _record_sound_events(self, app: AppV3) -> list[tuple[str, bool]]:
        events: list[tuple[str, bool]] = []
        app.sound.play = lambda event, urgent=False: events.append((event, urgent))
        app.sound.start_fault_alarm = lambda: events.append(("fault", True))
        app.sound.stop_fault_alarm = lambda: None
        return events

    # ---------------- 窗口与布局 ----------------

    def test_safe_window_geometry_preserves_valid_size_and_enforces_minimum(self) -> None:
        self.assertEqual(
            AppV3._safe_window_geometry("1680x960+182+54"),
            "1680x960+182+54",
        )
        self.assertEqual(
            AppV3._safe_window_geometry("800x600+40+50"),
            "1280x800+40+50",
        )
        self.assertEqual(AppV3._safe_window_geometry("bad-value"), "1280x800")

    def test_main_window_allows_resize_and_maximize_with_minimum_size(self) -> None:
        app = self._create_app(show=True)
        self.assertEqual((app.width(), app.height()), (1280, 800))
        self.assertEqual((app.minimumWidth(), app.minimumHeight()), (1280, 800))
        self.assertGreater(app.maximumWidth(), 1280)
        self.assertGreater(app.maximumHeight(), 800)
        self.assertTrue(bool(app.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint))

        plot_w_before = app.chart_widget.plot_widget.width()
        plot_h_before = app.chart_widget.plot_widget.height()
        app.resize(1520, 880)
        self._qapp.processEvents()
        self.assertEqual((app.width(), app.height()), (1520, 880))
        self.assertGreater(app.chart_widget.plot_widget.width(), plot_w_before)
        self.assertGreater(app.chart_widget.plot_widget.height(), plot_h_before)

    def test_fluent_theme_toggle_switches_light_and_dark_and_persists(self) -> None:
        app = self._create_app(show=True)
        self.assertEqual(app.current_theme, "light")
        self.assertEqual(app.theme_toggle_button.text(), "🌙 深色")
        self.assertEqual(app.chart_widget.theme, "light")

        app.theme_toggle_button.click()
        self._qapp.processEvents()
        self.assertEqual(app.current_theme, "dark")
        self.assertEqual(app.theme_toggle_button.text(), "☀ 浅色")
        self.assertEqual(app.chart_widget.theme, "dark")
        self.assertIsNotNone(app.comm._highlighter)
        assert app.comm._highlighter is not None
        self.assertEqual(app.comm._highlighter.tx_color, "#4CC2FF")
        self.assertEqual(load_settings(app.paths).ui.theme, "dark")

        app.theme_toggle_button.click()
        self._qapp.processEvents()
        self.assertEqual(app.current_theme, "light")
        self.assertEqual(app.theme_toggle_button.text(), "🌙 深色")
        self.assertEqual(app.chart_widget.theme, "light")
        self.assertEqual(load_settings(app.paths).ui.theme, "light")

    def test_persisted_dark_theme_restores_on_startup_and_settings_cancel_keeps_theme(self) -> None:
        from voltage_current_tester.paths import resolve_paths

        custom_paths = resolve_paths()
        with patch("voltage_current_tester.app_v3.resolve_paths", return_value=custom_paths):
            first = self._create_app(show=True)
            first.theme_toggle_button.click()
            self._qapp.processEvents()
            self.assertEqual(first.current_theme, "dark")
            first.cleanup()
            first.close()

            second = self._create_app(show=True)
            self.assertEqual(second.current_theme, "dark")
            self.assertEqual(second.theme_toggle_button.text(), "☀ 浅色")
            self.assertEqual(second.chart_widget.theme, "dark")

            dlg = second.open_settings()
            self._qapp.processEvents()
            second._settings_theme_combo.setCurrentIndex(0)  # light
            second._settings_cancel_button.click()
            self._qapp.processEvents()
            self.assertFalse(dlg.isVisible())
            self.assertEqual(second.current_theme, "dark")

            dlg2 = second.open_settings()
            self._qapp.processEvents()
            second._settings_theme_combo.setCurrentIndex(0)  # light
            second._settings_save_button.click()
            self._qapp.processEvents()
            self.assertFalse(dlg2.isVisible())
            self.assertEqual(second.current_theme, "light")
            self.assertEqual(load_settings(custom_paths).ui.theme, "light")

    def test_default_mode_is_real_serial(self) -> None:
        app = self._create_app()
        self.assertEqual(app.current_mode, app.MODE_SERIAL)
        self.assertTrue(app.connect_button.isEnabled())
        self.assertFalse(app.disconnect_button.isEnabled())

    def test_export_context_snapshots_current_axis_mode(self) -> None:
        app = self._create_app()
        app.axis_combo.setCurrentText("电压-电流")
        self.assertEqual(app._export_context().axis_mode, "电压-电流")
        app.axis_combo.setCurrentText("电流-电压")
        self.assertEqual(app._export_context().axis_mode, "电流-电压")

    def test_parameter_mode_uses_colored_segmented_buttons(self) -> None:
        app = self._create_app()
        self.assertIsInstance(app.standard_mode_button, QtSegmentedButton)
        self.assertIsInstance(app.debug_mode_button, QtSegmentedButton)
        self.assertEqual(app.standard_mode_button.accent, "blue")
        self.assertEqual(app.debug_mode_button.accent, "orange")
        self.assertEqual(app.param_mode, app.PARAM_STANDARD)
        self.assertTrue(app.standard_mode_button.isChecked())
        self.assertFalse(app.debug_mode_button.isChecked())

        app.debug_mode_button.click()

        self.assertEqual(app.param_mode, app.PARAM_DEBUG)
        self.assertTrue(app.debug_mode_button.isChecked())
        self.assertFalse(app.standard_mode_button.isChecked())

    def test_home_safety_cards_and_buttons_visible_at_default_geometry(self) -> None:
        app = self._create_app(show=True)
        self.assertEqual(set(app._pages), {"home", "share", "log", "comm", "diagnostics"})
        self.assertEqual(app.LEFT_PANEL_WIDTH, 256)
        self.assertEqual(app.RIGHT_PANEL_DEFAULT_PX, 292)
        window_bottom = app.rect().bottom()
        for widget in (
            app.start_button,
            app.stop_button,
            app.disable_output_button,
            app._readiness_card,
            app._run_safety_card,
        ):
            self.assertTrue(widget.isVisible())
            bottom_in_window = widget.mapTo(app, widget.rect().bottomLeft()).y()
            self.assertLessEqual(bottom_in_window, window_bottom + 1)

        self.assertEqual(len(app._digit_title_labels), 2)
        for lbl in app._digit_title_labels:
            self.assertEqual(lbl.alignment(), Qt.AlignmentFlag.AlignCenter)
            self.assertTrue(lbl.font().bold())

    def test_measurement_units_do_not_shift_when_live_values_change_width(self) -> None:
        app = self._create_app(show=True)
        app.v_big_label.setText("1")
        app.i_big_label.setText("3")
        self._qapp.processEvents()
        v_x_short = app._voltage_unit_label.mapTo(app, app._voltage_unit_label.rect().topLeft()).x()
        i_x_short = app._current_unit_label.mapTo(app, app._current_unit_label.rect().topLeft()).x()

        app.v_big_label.setText("12345.6")
        app.i_big_label.setText("< 1000")
        self._qapp.processEvents()
        v_x_long = app._voltage_unit_label.mapTo(app, app._voltage_unit_label.rect().topLeft()).x()
        i_x_long = app._current_unit_label.mapTo(app, app._current_unit_label.rect().topLeft()).x()

        self.assertEqual(v_x_short, v_x_long)
        self.assertEqual(i_x_short, i_x_long)

    def test_header_status_and_summary_slots_keep_geometry_when_text_changes(self) -> None:
        app = self._create_app(show=True)
        conn_before = (app._top_conn_label.x(), app._top_conn_label.width())
        ver_before = (app._summary_labels["version"].x(), app._summary_labels["version"].width())

        app._top_conn_label.setText("● COM123456789 设备连接状态异常")
        app._summary_labels["session"].setText("SESSION 12345678901234567890")
        self._qapp.processEvents()

        self.assertEqual((app._top_conn_label.x(), app._top_conn_label.width()), conn_before)
        self.assertEqual((app._summary_labels["version"].x(), app._summary_labels["version"].width()), ver_before)

    # ---------------- 设置对话框 ----------------

    def test_settings_dialog_layout_controls_and_dropdown_selectability(self) -> None:
        app = self._create_app(show=True)
        dialog = app.open_settings()
        self._qapp.processEvents()

        self.assertIsInstance(dialog, QDialog)
        self.assertTrue(dialog.isVisible())
        self.assertEqual((dialog.width(), dialog.height()), (520, 460))
        self.assertEqual(app._settings_tabs.count(), 7)
        self.assertEqual(app._settings_tabs.tabText(6), "关于")

        # 下拉框项完整且可选中
        self.assertFalse(app._settings_mode_box.isEditable())
        items = [app._settings_mode_box.itemText(i) for i in range(app._settings_mode_box.count())]
        self.assertEqual(items, [app.MODE_SIMULATOR, app.MODE_SERIAL])
        app._settings_mode_box.setCurrentIndex(0)
        self.assertEqual(app._settings_mode_box.currentText(), app.MODE_SIMULATOR)

        self.assertIsInstance(app._settings_standard_mode_button, QtSegmentedButton)
        self.assertIsInstance(app._settings_debug_mode_button, QtSegmentedButton)
        self.assertEqual(app._settings_standard_mode_button.accent, "blue")
        self.assertEqual(app._settings_debug_mode_button.accent, "orange")
        app._settings_debug_mode_button.click()
        self.assertTrue(app._settings_debug_mode_button.isChecked())
        self.assertFalse(app._settings_standard_mode_button.isChecked())

        self.assertEqual(len(app._settings_sound_checks), 9)
        self.assertTrue(all(isinstance(w, QtRoundedCheckBox) for w in app._settings_sound_checks))
        self.assertEqual(len(app._settings_data_buttons), 3)
        self.assertEqual(len(app._settings_action_buttons), 2)
        self.assertTrue(all(isinstance(w, QtRoundedButton) for w in (*app._settings_data_buttons, *app._settings_action_buttons)))

        # 播放测试音走声音队列
        events = self._record_sound_events(app)
        app._sound_test_button.click()
        self.assertEqual(events, [("start", False)])
        dialog.reject()

    def test_settings_cancel_does_not_pollute_main_window_and_save_persists(self) -> None:
        app = self._create_app(show=True)
        self.assertEqual(app.current_mode, app.MODE_SERIAL)
        self.assertEqual(app.param_mode, app.PARAM_STANDARD)
        self.assertEqual(app.step_edit.text(), "5")

        # 修改后点取消 -> 不得污染主界面
        dialog = app.open_settings()
        app._settings_mode_box.setCurrentText(app.MODE_SIMULATOR)
        app._settings_debug_mode_button.click()
        app._settings_limit_edit.setText("500")
        app._settings_step_edit.setText("25")
        app._settings_sound_checks[0].setChecked(False)
        app._settings_cancel_button.click()
        self._qapp.processEvents()

        self.assertFalse(dialog.isVisible())
        self.assertEqual(app.current_mode, app.MODE_SERIAL)
        self.assertEqual(app.param_mode, app.PARAM_STANDARD)
        self.assertEqual(app.limit_edit.text(), "1000")
        self.assertEqual(app.step_edit.text(), "5")
        self.assertTrue(app.app_settings.sound.enabled)

        # 修改后点保存 -> 立即生效并持久化到 app.json
        dialog2 = app.open_settings()
        app._settings_mode_box.setCurrentText(app.MODE_SIMULATOR)
        app._settings_debug_mode_button.click()
        app._settings_limit_edit.setText("600")
        app._settings_step_edit.setText("15")
        app._settings_log_max_edit.setText("2500")
        app._settings_sound_checks[0].setChecked(False)
        app._settings_save_button.click()
        self._qapp.processEvents()

        self.assertFalse(dialog2.isVisible())
        self.assertEqual(app.current_mode, app.MODE_SIMULATOR)
        self.assertEqual(app.param_mode, app.PARAM_DEBUG)
        self.assertEqual(app.limit_edit.text(), "600")
        self.assertEqual(app.step_edit.text(), "15")
        self.assertEqual(app.UI_LOG_MAX_LINES, 2500)
        self.assertFalse(app.app_settings.sound.enabled)

        reloaded = load_settings(app.paths)
        self.assertEqual(reloaded.mode, app.MODE_SIMULATOR)
        self.assertEqual(reloaded.param_mode, app.PARAM_DEBUG)
        self.assertEqual(reloaded.limit, "600")
        self.assertEqual(reloaded.step, "15")
        self.assertEqual(reloaded.ui.log_max_lines, 2500)
        self.assertFalse(reloaded.sound.enabled)

    def test_settings_rejects_invalid_advanced_integer(self) -> None:
        app = self._create_app()
        dialog = app.open_settings()
        app._settings_log_max_edit.setText("not-an-int")
        with patch("voltage_current_tester.app_v3.QMessageBox.critical") as crit:
            app._settings_save_button.click()
        crit.assert_called_once()
        self.assertTrue(dialog.isVisible())
        dialog.reject()

    def test_no_engineer_or_sim_speed_checkboxes(self) -> None:
        app = self._create_app()
        self.assertTrue(app.engineer_mode_enabled)
        self.assertFalse(app.sim_speed_enabled)
        all_labels = "\n".join(lbl.text() for lbl in app.findChildren(QLabel))
        self.assertNotIn("模拟真实节奏", all_labels)
        self.assertNotIn("工程师模式", all_labels)
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        assert isinstance(app.backend, SimulatorV3Backend)
        self.assertFalse(app.backend.simulate_delay)

    # ---------------- 声音序列 ----------------

    def test_connect_click_only_plays_connect_sound(self) -> None:
        app = self._create_app()
        events = self._record_sound_events(app)
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app._update_status_ui()
        self.assertEqual(events, [("connect", False)])

    def test_normal_test_plays_start_then_safe_only(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        events = self._record_sound_events(app)
        app.start_test()
        self._wait_post_test_safe(app)
        self.assertEqual(events, [("start", False), ("safe", False)])

    def test_simulator_auto_connect_start_does_not_play_connect_sound(self) -> None:
        app = self._create_app()
        events = self._record_sound_events(app)
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.start_test()
        self._wait_post_test_safe(app)
        self.assertEqual(events, [("start", False), ("safe", False)])

    def test_emergency_stop_plays_urgent_hv_off_then_safe_once(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        events = self._record_sound_events(app)
        app.disable_output()
        app._handle_safety_sounds("HV_DISABLE_CONFIRMED")
        app._handle_safety_sounds("RESIDUAL_SAFE")
        app._handle_safety_sounds("RESIDUAL_SAFE")
        self.assertEqual(events, [("hv_off", True), ("safe", False)])

    # ---------------- 协议 0.3 全流程 ----------------

    def test_simulator_full_flow_reaches_valid_complete(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self.assertIsNotNone(app.coordinator)
        self._wait_handshake(app)
        assert app.coordinator is not None
        self.assertIsNotNone(app.coordinator._arm_token)

        app.start_test()
        self.assertTrue(app._measurement_running)
        self._run_until_done(app)

        self.assertEqual(app.coordinator.result_state, VALID_COMPLETE)
        self.assertEqual(app.u1ma_label.text(), "5000.00")
        self.assertEqual(app.v75_label.text(), "3750.00")
        self.assertEqual(app.i75_label.text(), "3.00")
        self.assertEqual(len(app.coordinator.samples), 201)

    def test_simulator_start_without_connect_auto_connects(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.start_test()
        self.assertTrue(app._pending_start)
        self._run_until_done(app)
        assert app.coordinator is not None
        self.assertEqual(app.coordinator.result_state, VALID_COMPLETE)
        self.assertEqual(app.u1ma_label.text(), "5000.00")
        self.assertNotEqual(app.out_label.text(), "-")

    def test_can_start_second_test_and_resets_panel_and_events(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._run_until_done(app)
        assert app.coordinator is not None
        first_session = app.coordinator._session
        self.assertEqual(app.u1ma_label.text(), "5000.00")

        self._wait_state(app, "POST_TEST_SAFE")
        app.start_test()
        self.assertEqual(app.u1ma_label.text(), "-")
        self.assertEqual(app.v75_label.text(), "-")
        self.assertEqual(app.i75_label.text(), "-")
        self.assertTrue(app._pending_start)
        self.assertTrue(app._chart_display_cleared)

        began = False
        for _ in range(5000):
            app._tick()
            if app.coordinator and (app._measurement_running or app.coordinator.result_state == "ACTIVE"):
                began = True
                break
        self.assertTrue(began, "第二轮未真正开始")
        self._run_until_done(app)
        self.assertEqual(app.coordinator.result_state, VALID_COMPLETE)
        self.assertEqual(len(app.coordinator.samples), 201)
        serialized = "\n".join(str(event) for event in app.events)
        assert first_session is not None
        self.assertNotIn(first_session, serialized)
        self.assertIn(app.coordinator._session or "", serialized)

    def test_step_max_matches_step_on_start(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.set_param_mode(app.PARAM_DEBUG)
        app.connect_backend()
        self._wait_handshake(app)
        app.step_edit.setText("10")
        app.start_test()
        self._run_until_done(app)
        assert app.coordinator is not None
        self.assertEqual(app.coordinator.config.step, 10)
        self.assertEqual(app.coordinator.config.step_max, 10)
        tx_lines = [e["line"] for e in app.events if e.get("event") == "TX"]
        start_line = next(line for line in tx_lines if line.startswith("START,"))
        self.assertIn("STEP_MAX=10", start_line)

    def test_non_standard_limit_starts_directly_without_blocking_dialog(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.set_param_mode(app.PARAM_DEBUG)
        app.limit_edit.setText("500")
        with patch(
            "voltage_current_tester.app_v3.QMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ) as confirm:
            app.start_test()
            confirm.assert_not_called()
        self.assertTrue(app._measurement_running)
        self._run_until_done(app)

    def test_debug_limits_show_samples_live_values_and_threshold_result(self) -> None:
        for limit in ("1", "3", "10", "100", "500", "1000"):
            with self.subTest(limit=limit):
                app = self._create_app()
                app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
                app.set_param_mode(app.PARAM_DEBUG)
                app.limit_edit.setText(limit)
                app.connect_backend()
                self._wait_handshake(app)
                with patch(
                    "voltage_current_tester.app_v3.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ):
                    app.start_test()
                self._run_until_done(app)
                app._update_status_ui()
                app._refresh_digits()
                app.draw_chart()
                assert app.coordinator is not None
                self.assertTrue(app.coordinator.samples)
                self.assertNotEqual(app.v_big_label.text(), "—")
                self.assertNotEqual(app.i_big_label.text(), "—")
                self.assertIn(limit, app.result_heading_label.text())
                if limit in ("1", "3"):
                    self.assertEqual(app.u1ma_label.text(), "-")
                else:
                    self.assertNotEqual(app.u1ma_label.text(), "-")
                report = app._build_report_html(app.coordinator)
                self.assertIn(f"调试阈值 {limit} uA 测试报告", report)
                self.assertNotIn("<h1>氧化锌电阻片 U1mA 测试报告</h1>", report)

    # ---------------- 急停 / 安全 / 异常与故障注入 ----------------

    def test_disable_output_button_sends_command_and_shares_callback(self) -> None:
        app = self._create_app()
        self.assertIsInstance(app.global_emergency_button, QtRoundedButton)
        self.assertIsInstance(app.disable_output_button, QtRoundedButton)
        self.assertEqual(app.global_emergency_button.command, app.disable_output_button.command)

        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.disable_output()
        tx_lines = [e["line"] for e in app.events if e.get("event") == "TX"]
        self.assertTrue(any(line.startswith("DISABLE_OUTPUT,") for line in tx_lines))

        assert app.coordinator is not None
        ok_line = build_frame("OK", {
            "COMMAND": "DISABLE_OUTPUT",
            "BOOT_ID": app.coordinator._boot_id or "",
            "ACTION_ID": app.coordinator._disable_action_id or "",
            "OUTPUT_COMMAND_DISABLED": "1",
            "HV_DISABLE_FEEDBACK": "1",
            "STATE": "DISCHARGING",
        })
        app.coordinator.on_line(ok_line)
        self.assertEqual(app.coordinator.safety, "HV_DISABLE_CONFIRMED")

    def test_emergency_buttons_stay_enabled_on_communication_loss(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        app._comm_lost = True
        app._refresh_button_states()
        self.assertTrue(app.global_emergency_button.isEnabled())
        self.assertTrue(app.disable_output_button.isEnabled())

    def test_unknown_safety_never_reports_confirmed_safe(self) -> None:
        app = self._create_app()
        app._update_status_ui()
        self.assertNotEqual(app.software_residual_conclusion, "已确认安全")
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._wait_post_test_safe(app)
        self.assertEqual(app.software_residual_conclusion, "已确认安全")

    def test_reader_io_exception_triggers_comm_lost_and_faults_coordinator(self) -> None:
        app = self._create_app()
        backend = _FailingReadBackend()
        app.backend = backend
        app.coordinator = app.coordinator or __import__(
            "voltage_current_tester.coordinator", fromlist=["TestCoordinator"]
        ).TestCoordinator(app.profile.default_config)
        app.coordinator.connect()
        app.reader_stop.clear()
        reader = threading.Thread(target=app._reader_loop, daemon=True)
        reader.start()
        try:
            self.assertTrue(backend.failed_event.wait(timeout=0.5))
            reader.join(timeout=0.5)
            app._tick()
            self.assertTrue(app._comm_lost)
            self.assertEqual(app.coordinator.state, "FAULTED")
            self.assertTrue(app.global_emergency_button.isEnabled())
            self.assertIn("通信中断", app.log.toPlainText())
        finally:
            app.reader_stop.set()
            reader.join(timeout=0.5)

    def test_send_exception_logs_error_and_requests_stop(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        assert app.coordinator is not None
        app.backend = _FailingSendBackend()
        app.coordinator.send_status_query()
        app._send_pending_actions()
        self.assertIn("SEND_ERROR", app.log.toPlainText())

    def test_simulator_fault_injection_bad_crc_and_missing_target_confirm_mark_invalid(self) -> None:
        for fault in ("bad_crc", "missing_target_confirm", "hv_feedback_fail"):
            with self.subTest(fault=fault):
                app = self._create_app()
                app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
                app.connect_backend()
                self._wait_handshake(app)
                assert isinstance(app.backend, SimulatorV3Backend)
                if fault != "bad_crc":
                    # 首步即达阈值 OUT=1000 (V=5000V, I=1000uA)，确保一次性故障精准落在阈值帧上
                    app.out_start_edit.setText("1000")
                app.backend.set_fault(fault)
                app.start_test()
                self._run_until_done(app)
                assert app.coordinator is not None
                self.assertEqual(app.coordinator.result_state, INVALID_FAULT)
                self.assertEqual(app.u1ma_label.text(), "-")
                self.assertNotEqual(app.software_residual_conclusion, "已确认安全")

    def test_preflight_blocks_real_serial_with_simulation_only_profile(self) -> None:
        app = self._create_app()
        app.backend = SerialBackend("COM99", 115200)
        app.coordinator = __import__(
            "voltage_current_tester.coordinator", fromlist=["TestCoordinator"]
        ).TestCoordinator(app.profile.default_config)
        app.coordinator.state = "VERIFIED_IDLE"
        app.coordinator._arm_token = "TOKEN"
        ok, message = app._preflight_check(app.coordinator)
        self.assertFalse(ok)
        self.assertIn("模拟器 Profile", message)

    # ---------------- 导出 Excel / 报告 / 诊断包 ----------------

    def test_export_excel_creates_three_sheets_with_progress_off_main_thread(self) -> None:
        from openpyxl import load_workbook

        app = self._create_app(show=True)
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._run_until_done(app)

        tmp_dir = Path(tempfile.mkdtemp(prefix="qt_v31_xlsx_"))
        excel_path = tmp_dir / "test.xlsx"
        with patch(
            "voltage_current_tester.app_v3.QFileDialog.getSaveFileName",
            return_value=(str(excel_path), "Excel 工作簿 (*.xlsx)"),
        ):
            app.export_excel()
            self._wait_excel_export(app)

        self.assertEqual([p.name for p in tmp_dir.iterdir()], ["test.xlsx"])
        workbook = load_workbook(excel_path)
        self.assertEqual(workbook.sheetnames, ["测试概要", "采样数据", "通信事件"])
        summary_values = [cell.value for row in workbook["测试概要"] for cell in row]
        self.assertIn("协议版本", summary_values)
        self.assertIn("测试有效性", summary_values)
        sample_headers = [cell.value for cell in workbook["采样数据"][1]]
        self.assertEqual(sample_headers[:4], ["SEQ", "OUT", "电压 V", "电流 µA"])
        self.assertEqual(workbook["采样数据"].max_row, 202)
        self.assertEqual(workbook["采样数据"].freeze_panes, "A2")
        event_types = [workbook["通信事件"].cell(r, 3).value for r in range(2, workbook["通信事件"].max_row + 1)]
        self.assertIn("TX", event_types)
        self.assertIn("RX", event_types)

    def test_export_excel_runs_off_main_thread_and_defers_window_close(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._run_until_done(app)

        started = threading.Event()
        release = threading.Event()
        calls: list[tuple[str, int]] = []
        main_tid = threading.get_ident()

        def prepare_backend() -> None:
            calls.append(("prepare", threading.get_ident()))

        def slow_save(*_args, progress=None) -> None:
            calls.append(("save", threading.get_ident()))
            started.set()
            if progress is not None:
                progress(45, "正在写入采样数据")
            release.wait(2.0)

        target = Path(tempfile.mkdtemp(prefix="qt_async_xlsx_")) / "async.xlsx"
        try:
            with (
                patch("voltage_current_tester.app_v3.QFileDialog.getSaveFileName", return_value=(str(target), "")),
                patch("voltage_current_tester.app_v3.prepare_excel_backend", side_effect=prepare_backend),
                patch("voltage_current_tester.app_v3.save_excel_workbook", side_effect=slow_save),
                patch("voltage_current_tester.app_v3.QMessageBox.warning") as warn,
            ):
                app.export_excel()
                self.assertTrue(started.wait(0.5))
                self.assertTrue(app._export_in_progress)
                self.assertEqual(app._export_slot.currentIndex(), 1)
                app._process_export_results()
                self.assertEqual(app.export_progress_bar.value(), 45)
                self.assertIn("正在写入采样数据", app.export_progress_label.text())

                # 导出期间关闭窗口应被阻止
                app.close()
                warn.assert_called_once()
                self.assertFalse(app._closed)

                release.set()
                assert app._export_thread is not None
                app._export_thread.join(1.0)
                app._process_export_results()

            self.assertFalse(app._export_in_progress)
            self.assertEqual(app.export_progress_bar.value(), 100)
            self.assertEqual(calls[0], ("prepare", main_tid))
            self.assertEqual(calls[1][0], "save")
            self.assertNotEqual(calls[1][1], main_tid)
        finally:
            release.set()

    def test_export_report_and_diagnostics_bundle(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._run_until_done(app)

        tmp_dir = Path(tempfile.mkdtemp(prefix="qt_report_diag_"))
        report_path = tmp_dir / "r.html"
        with patch("voltage_current_tester.app_v3.QFileDialog.getSaveFileName", return_value=(str(report_path), "")):
            app.export_report()
        text = report_path.read_text(encoding="utf-8")
        self.assertIn("测试报告", text)
        self.assertIn("U1mA", text)
        self.assertIn("5000.00", text)
        self.assertIn("采样附录", text)
        self.assertIn("通信统计", text)
        self.assertIn("<svg", text)
        self.assertIn("安全证据", text)
        self.assertIn("导出时间（本地）", text)
        self.assertRegex(text, r"[+-]\d{2}:\d{2}")

        diag_path = tmp_dir / "diag.zip"
        with (
            patch("voltage_current_tester.app_v3.QFileDialog.getSaveFileName", return_value=(str(diag_path), "")),
            patch("voltage_current_tester.app_v3.QMessageBox.information"),
        ):
            app.export_diagnostics()
        self.assertTrue(diag_path.is_file())
        with zipfile.ZipFile(diag_path) as zf:
            names = zf.namelist()
            self.assertIn("version.json", names)
            self.assertIn("config/app.sanitized.json", names)
            self.assertNotIn("config/app.json", names)

    # ---------------- pyqtgraph 曲线 ----------------

    def test_chart_default_axis_swappable_and_keeps_connect_button(self) -> None:
        app = self._create_app(show=True)
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._run_until_done(app)

        self.assertTrue(app.swap_axes)
        app.draw_chart()
        self.assertEqual(app.chart_widget.limit_line.angle, 90)
        self.assertAlmostEqual(app.chart_widget.limit_line.value(), 1000.0)
        self.assertTrue(app.connect_button.isVisible())
        self.assertEqual(app.connect_button.text(), "● 设备已连接")
        self.assertEqual(app.connect_button.variant, "connected")

        app.swap_axes = False
        app.draw_chart()
        self.assertEqual(app.chart_widget.limit_line.angle, 0)
        self.assertTrue(app.connect_button.isVisible())

    def test_chart_shows_annotations_before_connection_and_legend_stays_above_plot(self) -> None:
        app = self._create_app(show=True)
        app.draw_chart()
        self.assertTrue(app.chart_widget.limit_line.isVisible())
        self.assertIn("uA", app.chart_widget.limit_text_item.toPlainText())
        legend_bottom = app.chart_widget.legend_bar.geometry().bottom()
        plot_top = app.chart_widget.plot_widget.geometry().top()
        self.assertLessEqual(legend_bottom, plot_top)

    def test_chart_points_cover_entire_curve_and_reuses_items_for_large_dataset(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._run_until_done(app)
        app.draw_chart()

        curve_ref = app.chart_widget.curve_item
        marker_ref = app.chart_widget.marker_item
        limit_ref = app.chart_widget.limit_line

        self.assertGreaterEqual(len(app.chart_widget.marker_item.data), 150)
        xs = app.chart_widget.marker_item.data["x"]
        self.assertLess(float(xs.min()), 10.0)  # 覆盖曲线起点低电流区

        # 大数据量测试（5000 点）
        markers = app._samples_for_markers(list(range(5000)))
        self.assertLessEqual(len(markers), app.MAX_DRAW_MARKERS)
        self.assertEqual(markers[0], 0)
        self.assertEqual(markers[-1], 4999)

        app.draw_chart()
        self.assertIs(app.chart_widget.curve_item, curve_ref)
        self.assertIs(app.chart_widget.marker_item, marker_ref)
        self.assertIs(app.chart_widget.limit_line, limit_ref)

    def test_all_result_annotations_are_visible_and_non_overlapping(self) -> None:
        app = self._create_app(show=True)
        app._tick_timer.stop()
        samples = [
            SimpleNamespace(seq=1, out=710, sample_id=1, voltage_v=3550.0, current_ua=3.0, v_status="OK", i_status="OK", stop=None),
            SimpleNamespace(seq=2, out=960, sample_id=2, voltage_v=4800.0, current_ua=900.0, v_status="OK", i_status="OK", stop=None),
            SimpleNamespace(seq=3, out=1000, sample_id=3, voltage_v=5000.0, current_ua=1000.0, v_status="OK", i_status="OK", stop="TARGET_REACHED"),
        ]
        app.coordinator = SimpleNamespace(
            poll=lambda: None,
            state="POST_TEST_SAFE",
            result_state=VALID_COMPLETE,
            safety="RESIDUAL_SAFE",
            samples=samples,
            config=SimpleNamespace(limit=1000.0),
            final_result=SimpleNamespace(u1ma_v=5000.0, v75_v=3750.0, i75_ua=3.0, stop_reason="TARGET_REACHED"),
            counters=SimpleNamespace(
                send_count=0, recv_count=0, timeout_count=0, crc_error_count=0,
                format_error_count=0, session_mismatch_count=0, seq_mismatch_count=0,
                out_mismatch_count=0, late_frame_count=0,
            ),
            _session="S1", _device="SIM", _firmware="1.0.0", _boot_id="B1",
            _arm_token="T1", _in_flight=None, _expected_seq=1, _out=0, _last_sample_id=3,
            last_error=None,
        )
        for mode in ("电流-电压", "电压-电流"):
            with self.subTest(mode=mode):
                app.axis_combo.setCurrentText(mode)
                app.draw_chart()
                self._qapp.processEvents()
                items = app.chart_widget.visible_annotation_items()
                self.assertEqual(len(items), 4)
                rects = [item.sceneBoundingRect() for item in items]
                for i, first in enumerate(rects):
                    for second in rects[i + 1:]:
                        self.assertFalse(first.intersects(second), f"{mode} 标注重叠: {first} vs {second}")

    def test_clear_chart_display_keeps_data_and_discard_clears_data(self) -> None:
        app = self._create_app()
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.start_test()
        self._run_until_done(app)
        assert app.coordinator is not None

        u1ma_before = app.u1ma_label.text()
        sample_count = len(app.coordinator.samples)
        app.clear_chart_display()
        app.draw_chart()

        self.assertEqual(app.v_big_label.text(), "—")
        self.assertEqual(app.i_big_label.text(), "—")
        self.assertEqual(app.out_label.text(), "-")
        self.assertEqual(app.u1ma_label.text(), u1ma_before)
        self.assertEqual(len(app.coordinator.samples), sample_count)
        self.assertEqual(len(app.chart_widget.marker_item.data), 0)
        self.assertTrue(app.chart_widget.limit_line.isVisible())

        with patch("voltage_current_tester.app_v3.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            app.discard_test_data()
        self.assertFalse(app.coordinator.samples)
        self.assertIsNone(app.coordinator.final_result)
        self.assertEqual(app.u1ma_label.text(), "-")

    # ---------------- 信息页 / 行号 / 高亮 / 诊断 / 生命周期 ----------------

    def test_information_pages_line_numbers_highlighting_and_diagnostics(self) -> None:
        app = self._create_app(show=True)
        for editor in (app.log, app.comm, app._diagnostics_text):
            self.assertIsInstance(editor, LineNumberPlainTextEdit)
            self.assertTrue(editor.isReadOnly())
            self.assertEqual(editor.display_number_for_text_line(1), 1)

        # 日志裁剪后行号连续，清空后复位
        app._clear_log()
        app.UI_LOG_MAX_LINES = 2
        app._append_log("line-1")
        app._append_log("line-2")
        app._append_log("line-3")
        self.assertGreater(app.log.removed_line_count, 0)
        self.assertGreater(app.log.display_number_for_text_line(1), 1)
        app._clear_log()
        self.assertEqual(app.log.removed_line_count, 0)
        self.assertEqual(app.log.display_number_for_text_line(1), 1)

        # 通信页 TX/RX 着色但不污染复制纯文本
        app._clear_comm()
        app._append_comm("TX >> HELLO")
        app._append_comm("RX << DATA")
        self.assertIsInstance(app.comm._highlighter, CommPrefixHighlighter)
        app.show_page("comm")
        app._copy_comm()
        self.assertEqual(QApplication.clipboard().text(), "TX >> HELLO\nRX << DATA")

        # 诊断页：隐藏时不刷新，可见时节流，不泄露 ARM_TOKEN 原文
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        self._wait_handshake(app)
        app.show_page("home")
        app._diagnostics_text.setPlainText("sentinel")
        app._refresh_diagnostics_if_visible()
        self.assertEqual(app._diagnostics_text.toPlainText(), "sentinel")

        app.show_page("diagnostics")
        app._refresh_diagnostics_if_visible(force=True)
        diag_text = app._diagnostics_text.toPlainText()
        for expected in (
            "连接与线程", "设备与协议", "协调器与安全", "会话与采样",
            "冻结测试参数", "通信与错误计数", "UI 与声音", "最近错误",
            "ARM_TOKEN: 已取得", "CRC错误:", "SAMPLE_ID:",
        ):
            self.assertIn(expected, diag_text)
        assert app.coordinator is not None and app.coordinator._arm_token is not None
        self.assertNotIn(app.coordinator._arm_token, diag_text)

        app._last_diagnostics_refresh_at = 10.0
        with (
            patch("voltage_current_tester.app_v3.time.monotonic", return_value=10.10),
            patch.object(app, "_build_diagnostics_snapshot", wraps=app._build_diagnostics_snapshot) as spy,
        ):
            app._refresh_diagnostics_if_visible()
        spy.assert_not_called()

    def test_hidden_home_cancels_chart_draws_and_close_stops_threads(self) -> None:
        app = self._create_app(show=True)
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.connect_backend()
        reader = app.reader_thread
        assert reader is not None
        self.assertTrue(reader.isRunning())

        app._schedule_draw(force=True)
        self.assertTrue(app._chart_timer.isActive())
        app.show_page("log")
        self.assertFalse(app._chart_timer.isActive())

        app.close()
        self._qapp.processEvents()
        self.assertIsNone(app.reader_thread)
        self.assertFalse(reader.isRunning())
        self.assertIsNone(app.backend)
        self.assertFalse(app.sound._worker.is_alive())

    def test_no_tkinter_loaded_when_importing_app_v3(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; import voltage_current_tester.app_v3; print('tkinter' in sys.modules, 'openpyxl' in sys.modules)",
            ],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "False False")

    # ---------------- 顶部协作入口 / 统一下拉箭头 / 交互式图表 ----------------

    def test_top_collaboration_buttons_and_share_feedback_offline_queues(self) -> None:
        app = self._create_app(show=True)
        # 测试离线降级模式（关闭云端开关时保持纯本地队列行为）
        app.app_settings.server.enabled = False
        app._update_account_button_ui()
        for btn in (
            app.share_data_button,
            app.feedback_button,
            app.my_data_button,
            app.check_update_button,
            app.account_button,
        ):
            self.assertTrue(btn.isVisible())
        # 反馈按钮位于设置按钮右侧
        self.assertGreater(app.feedback_button.x(), app.settings_button.x())

        # 跑通两轮带不同产品/批次/备注的测试，自动归档至本机数据记录
        app.product_id_edit.setText("ZN-99")
        app.batch_id_edit.setText("B-2026")
        app.note_edit.setText("首轮样片备注")
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.start_test()
        self._wait_post_test_safe(app)

        app.product_id_edit.setText("ZN-100")
        app.batch_id_edit.setText("B-2027")
        app.note_edit.setText("复测样片，需李工确认")
        app.run_simulator_preset("fast")
        self._wait_post_test_safe(app)

        # 1) 切到内置整页「分享数据」三栏工作台（不弹窗）
        app.share_data_button.click()
        self._qapp.processEvents()
        self.assertEqual(app._current_page, "share")

        # 左侧人员列表：「我的测试」在最上面，且显示 2 条记录（不再提供易重复收录的手工按钮）
        self.assertFalse(hasattr(app, "share_import_current_button"))
        self.assertGreaterEqual(app.share_people_list.count(), 6)
        self.assertIn("我的测试", app.share_people_list.item(0).text())
        self.assertEqual(app.share_records_list.count(), 2)
        self.assertEqual(app.share_record_note_edit.text(), "复测样片，需李工确认")
        self.assertIsInstance(app.share_target_combo, QtStyledComboBox)
        self.assertIsInstance(app.share_date_combo, QtStyledComboBox)

        # 在分享页编辑并保存备注 -> 关联回记录并同步最新首页备注
        app.share_record_note_edit.setText("已更新工艺备注")
        app.share_save_note_button.click()
        self._qapp.processEvents()
        self.assertEqual(app.note_edit.text(), "已更新工艺备注")

        # 搜索：按备注 / 批次 / 产品编号 / 日期过滤
        app.share_search_edit.setText("首轮样片")
        self._qapp.processEvents()
        self.assertEqual(app.share_records_list.count(), 1)
        self.assertIn("ZN-99", app.share_records_list.item(0).text())

        app.share_search_edit.setText("B-2027")
        self._qapp.processEvents()
        self.assertEqual(app.share_records_list.count(), 1)
        self.assertIn("ZN-100", app.share_records_list.item(0).text())

        app.share_clear_filter_button.click()
        self._qapp.processEvents()
        self.assertEqual(app.share_records_list.count(), 2)

        # 分享给李工 + 总后台（使用独立分享附言，不得覆盖工艺备注）
        app.share_target_combo.setCurrentText("李工")
        app.share_message_edit.setText("请李工帮忙复核拐点")
        app.share_upload_hub_check.setChecked(True)
        app.share_send_button.click()
        self._qapp.processEvents()
        self.assertIn("服务器未连接", app.share_status_label.text())
        shares = app.collab_store.list_shares()
        self.assertEqual(len(shares), 1)
        self.assertEqual(shares[0]["recipient"], "李工")
        self.assertTrue(shares[0]["upload_to_hub"])
        self.assertEqual(shares[0]["note"], "请李工帮忙复核拐点")
        # 原记录的工艺备注未被分享附言覆盖
        self.assertEqual(app.collab_store.get_record(app._latest_record_id)["note"], "已更新工艺备注")

        # 勾选两条记录 -> 叠加对比 2 条曲线 -> 点「单图」复原
        app.share_records_list.item(0).setCheckState(Qt.CheckState.Checked)
        app.share_records_list.item(1).setCheckState(Qt.CheckState.Checked)
        app.share_compare_button.click()
        self._qapp.processEvents()
        self.assertEqual(len(app.share_chart_widget._overlay_items), 2)
        app.share_clear_compare_button.click()
        self._qapp.processEvents()
        self.assertEqual(len(app.share_chart_widget._overlay_items), 0)

        # 隐藏模拟器勾选框可即时过滤模拟器调试数据
        app.share_hide_sim_check.setChecked(True)
        self._qapp.processEvents()
        self.assertEqual(app.share_records_list.count(), 0)
        app.share_hide_sim_check.setChecked(False)
        self._qapp.processEvents()
        self.assertEqual(app.share_records_list.count(), 2)

        # 点选左侧「李工」-> 右侧只展示发给李工的 1 条记录，点「张工」-> 0 条
        def _select_person_row(name: str) -> None:
            for r in range(app.share_people_list.count()):
                if app.share_people_list.item(r).data(Qt.ItemDataRole.UserRole) == name:
                    app.share_people_list.setCurrentRow(r)
                    self._qapp.processEvents()
                    return
            self.fail(f"person {name} not found in roster")

        _select_person_row("李工")
        self.assertEqual(app.share_records_list.count(), 1)
        _select_person_row("张工")
        self.assertEqual(app.share_records_list.count(), 0)

        # 2) 反馈对话框（2 页签：提交反馈 + 我的反馈与回复，含自动抓图勾选项）
        fb_dlg = app.open_feedback_dialog()
        self._qapp.processEvents()
        self.assertTrue(fb_dlg.isVisible())
        self.assertEqual(app._feedback_tabs.count(), 2)
        self.assertEqual(app._feedback_tabs.tabText(1), "我的反馈与回复")
        self.assertTrue(hasattr(app, "_feedback_attach_check"))
        app._feedback_submit_button.click()
        self.assertIn("请先填写", app._feedback_status_label.text())

        app._feedback_software_tab_button.click()
        app._feedback_tag_checks[0].setChecked(True)
        app._feedback_content_edit.setPlainText("建议增加批量对比功能")
        app._feedback_contact_edit.setText("zhang@example.com")
        app._feedback_submit_button.click()
        self.assertIn("服务器未连接", app._feedback_status_label.text())
        drafts = app.collab_store.list_feedback_drafts()
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]["category"], "software_feedback")
        self.assertEqual(drafts[0]["contact"], "zhang@example.com")
        fb_dlg.reject()

        # 3) 我的数据 / 检查更新离线占位弹窗
        with patch("voltage_current_tester.app_v3.QMessageBox.information") as info_mock:
            app.open_my_data_placeholder()
            app.check_for_updates_placeholder()
        self.assertEqual(info_mock.call_count, 2)
        self.assertIn("网页后台下载个人数据", info_mock.call_args_list[0].args[2])
        self.assertIn("稍后连接更新服务器", info_mock.call_args_list[1].args[2])

    def test_all_comboboxes_use_styled_theme_arrow(self) -> None:
        app = self._create_app(show=True)
        for combo in (app.mode_combo, app.port_combo, app.axis_combo):
            self.assertIsInstance(combo, QtStyledComboBox)
            self.assertEqual(combo.arrow_color.lower(), "#0067c0")

        app.theme_toggle_button.click()
        self._qapp.processEvents()
        for combo in (app.mode_combo, app.port_combo, app.axis_combo):
            self.assertEqual(combo.arrow_color.lower(), "#4cc2ff")

        dlg = app.open_settings()
        self._qapp.processEvents()
        self.assertIsInstance(app._settings_mode_box, QtStyledComboBox)
        self.assertIsInstance(app._settings_theme_combo, QtStyledComboBox)
        self.assertEqual(app._settings_mode_box.arrow_color.lower(), "#4cc2ff")
        dlg.reject()

    def test_chart_hover_zoom_slider_drag_and_progress(self) -> None:
        app = self._create_app(show=True)
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.start_test()
        self._wait_post_test_safe(app)
        app.draw_chart()
        self._qapp.processEvents()

        cw = app.chart_widget
        self.assertEqual(cw.run_progress_bar.value(), 100)
        self.assertTrue(cw.playback_slider.isEnabled())
        self.assertEqual(cw.playback_slider.maximum(), 200)

        # 拖动滑条定位到采样点 -> 高亮当前点并显示完整 V/I/SEQ/OUT Tooltip
        cw.playback_slider.setValue(120)
        self._qapp.processEvents()
        self.assertTrue(cw.active_point_marker.isVisible())
        self.assertTrue(cw.hover_tooltip.isVisible())
        tip = cw.hover_tooltip.toPlainText()
        self.assertIn("V:", tip)
        self.assertIn("µA", tip)
        self.assertIn("SEQ", tip)
        self.assertIn("OUT", tip)
        self.assertIn("#121/201", cw.slider_point_label.text())

        # 滚轮/程序缩放与上下限边界约束 + 复位视图
        (x0_base, x1_base), (y0_base, y1_base) = cw.plot_widget.getPlotItem().vb.viewRange()
        cw.zoom_at(0.5)
        self._qapp.processEvents()
        self.assertTrue(cw.user_zoomed)
        self.assertEqual(app.reset_view_button.variant, "nav_active")
        (x0_z, x1_z), (y0_z, y1_z) = cw.plot_widget.getPlotItem().vb.viewRange()
        self.assertLess(x1_z - x0_z, (x1_base - x0_base) * 0.7)

        # 极端放大不得缩成 0，极端缩小受上限约束
        cw.zoom_at(1e-6)
        (x0_min, x1_min), _ = cw.plot_widget.getPlotItem().vb.viewRange()
        self.assertGreater(x1_min - x0_min, 0.0)
        cw.zoom_at(1000.0)
        (x0_max, x1_max), _ = cw.plot_widget.getPlotItem().vb.viewRange()
        self.assertLessEqual(x1_max - x0_max, (cw._base_max_x * 2.51))

        app.reset_view_button.click()
        self._qapp.processEvents()
        self.assertFalse(cw.user_zoomed)
        self.assertEqual(app.reset_view_button.variant, "secondary")

        # 图表上方明确显示统一交互提示（左键选点 / 右键平移 / 右键双击复原 / 滚轮缩放）
        hint = cw.interaction_hint_label.text()
        self.assertIn("左键选点", hint)
        self.assertIn("右键平移", hint)
        self.assertIn("右键双击复原", hint)
        self.assertIn("滚轮缩放", hint)

        # 右键双击复原视图
        cw.zoom_at(0.4)
        self.assertTrue(cw.user_zoomed)
        fake_right_dbl = SimpleNamespace(
            button=lambda: Qt.MouseButton.RightButton,
            double=lambda: True,
            accept=lambda: None,
        )
        cw._view_box.mouseClickEvent(fake_right_dbl)
        self.assertFalse(cw.user_zoomed)

    def test_simulator_one_click_start_com_disabled_and_console_presets_and_fault_recovery(self) -> None:
        app = self._create_app(show=True)
        # 默认真实串口：模拟器演练按钮隐藏，开始按钮未连接时禁用，串口控件可用
        self.assertEqual(app.current_mode, app.MODE_SERIAL)
        self.assertFalse(app.sim_console_button.isVisible())
        self.assertFalse(app.start_button.isEnabled())
        self.assertTrue(app.port_combo.isEnabled())
        self.assertTrue(app.baud_edit.isEnabled())
        self.assertTrue(app.refresh_port_button.isEnabled())

        # 切换到模拟器：无需先连设备即可直接点绿色「开始模拟测试」，无关串口控件禁用，顶部出现「模拟器演练」
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        self._qapp.processEvents()
        self.assertTrue(app.sim_console_button.isVisible())
        self.assertTrue(app.start_button.isEnabled())
        self.assertEqual(app.start_button.text(), "开始模拟测试")
        self.assertFalse(app.port_combo.isEnabled())
        self.assertFalse(app.baud_edit.isEnabled())
        self.assertFalse(app.refresh_port_button.isEnabled())

        # 一键点击按钮即可自动连接+握手+跑完
        app.start_button.click()
        self._wait_post_test_safe(app)
        assert app.coordinator is not None
        self.assertEqual(app.coordinator.result_state, VALID_COMPLETE)
        self.assertEqual(app.u1ma_label.text(), "5000.00")

        # 模拟器演练面板：快速采样预设 (STEP=20)
        sim_dlg = app.open_simulator_dialog()
        self._qapp.processEvents()
        self.assertTrue(sim_dlg.isVisible())
        self.assertIsInstance(app._sim_fault_combo, QtStyledComboBox)
        app._sim_preset_fast_button.click()
        self._wait_post_test_safe(app)
        self.assertEqual(app.step_edit.text(), "20")
        assert app.coordinator is not None
        self.assertEqual(app.coordinator.result_state, VALID_COMPLETE)
        self.assertLess(len(app.coordinator.samples), 80)

        # 演练达标帧故障注入 (hv_feedback_fail) -> 自动拦截为测试无效，再点开始可顺畅恢复正常测试
        sim_dlg2 = app.open_simulator_dialog()
        self._qapp.processEvents()
        idx = app._sim_fault_combo.findData("hv_feedback_fail")
        self.assertGreater(idx, 0)
        app._sim_fault_combo.setCurrentIndex(idx)
        app._sim_inject_run_button.click()
        self._run_until_done(app)
        assert app.coordinator is not None
        self.assertEqual(app.coordinator.result_state, INVALID_FAULT)
        self.assertEqual(app.u1ma_label.text(), "-")

        # 故障进入 FAULTED 后，直接点开始测试应自动干净恢复并完成有效测试
        self._wait_state(app, "FAULTED")
        app._refresh_button_states()
        self.assertTrue(app.start_button.isEnabled())
        app.start_button.click()
        self._wait_post_test_safe(app)
        assert app.coordinator is not None
        self.assertEqual(app.coordinator.result_state, VALID_COMPLETE)
        self.assertEqual(app.u1ma_label.text(), "5000.00")

    def test_login_dialog_cloud_settings_and_atomic_theme_sync(self) -> None:
        app = self._create_app(show=True)
        self.assertTrue(app.account_button.isVisible())
        self.assertFalse(app.app_settings.server.enabled)
        self.assertEqual(app.app_settings.server.base_url, "")

        # 打开登录对话框（含服务器地址、账号、密码输入框；默认不内置私有服务器地址）
        dlg = app.open_login_dialog()
        self._qapp.processEvents()
        self.assertTrue(dlg.isVisible())
        self.assertEqual(app._login_url_edit.text(), "")

        # 主题切换时主窗体、两张曲线图与已打开的登录对话框同步切换且保持 updatesEnabled=True
        app.toggle_theme()
        self._qapp.processEvents()
        self.assertEqual(app.current_theme, "dark")
        self.assertTrue(app.updatesEnabled())
        self.assertEqual(app.chart_widget._theme, "dark")
        self.assertEqual(app.share_chart_widget._theme, "dark")
        app.toggle_theme()
        self._qapp.processEvents()
        self.assertEqual(app.current_theme, "light")
        self.assertEqual(app.chart_widget._theme, "light")
        self.assertEqual(app.share_chart_widget._theme, "light")
        dlg.reject()

        # 设置窗口「云端」Tab：取消不污染原配置
        sdlg = app.open_settings()
        self._qapp.processEvents()
        self.assertGreaterEqual(app._settings_tabs.count(), 6)
        app._settings_cloud_url_edit.setText("http://10.0.0.99:9999")
        sdlg.reject()
        self.assertEqual(app.app_settings.server.base_url, "")


if __name__ == "__main__":
    unittest.main()
