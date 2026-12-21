"""协议 0.3 版 PySide6 + pyqtgraph 界面（V3.1 彩色操作员仪表盘）。

集成 TestCoordinator 与 SimulatorV3Backend / SerialBackend：
- 顶部状态条 + 全局紧急停止 + 阶段条 + 4 页固定导航（首页/操作日志/通信调试/诊断信息）；
- 左侧控制与参数 + 测试准备卡，中央对称大数字 V/I + pyqtgraph 曲线，右侧结果 + 导出/进度 + 本轮运行与安全证据卡；
- 连接后自动 HELLO 握手 + STATUS 取得 ARM_TOKEN；
- 开始测试后由协调器 PC 主导单步轮询（SET/DATA）；
- 导出 Excel（测试概要/采样数据/通信事件）、HTML 报告与诊断包；工业提示音；安装/便携目录规范。
"""

from __future__ import annotations

import base64
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QBuffer, QIODevice, QRegularExpression, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QFont, QIcon, QRegularExpressionValidator, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .backends import BackendError, BaseBackend, SerialBackend, SimulatorV3Backend, list_serial_ports
from .calculations import MeasurementPoint, calculate_alpha, calculate_u01ma
from .cloud_client import CloudBackendClient
from .collaboration import (
    ALL_COLLEAGUES_LABEL,
    COLLEAGUE_ENGINEERS,
    DEFAULT_ENGINEERS,
    HUB_TARGET_LABEL,
    RECEIVED_SHARES_LABEL,
    SELF_PERSON_LABEL,
    SENT_SHARES_LABEL,
    SHARE_PEOPLE_ROSTER,
    CollaborationStore,
    record_samples_as_objects,
)
from .coordinator import (
    ACTIVE,
    ARMING,
    FAULTED,
    HANDSHAKING,
    INVALID_FAULT,
    MANUAL_TERMINATED,
    POST_TEST_MONITORING,
    POST_TEST_SAFE,
    PROCESSING_DATA,
    READY_TO_SEND,
    STOPPING,
    VALID_COMPLETE,
    VERIFIED_IDLE,
    WAITING_DATA,
    TestCoordinator,
)
from .diagnostics import export_diagnostics_bundle
from .exporting import (
    ExportContext,
    build_report_html as render_report_html,
    desktop_directory,
    prepare_excel_backend,
    safe_export_stem,
    save_excel_workbook,
)
from .sensitivity import redact_sensitive_frame
from .paths import ensure_runtime_dirs, resolve_paths
from .profiles import DEFAULT_SIMULATOR_PROFILE
from .protocol import PROTOCOL_VERSION
from .qt_widgets import (
    LineNumberPlainTextEdit,
    QtChartWidget,
    QtRoundedButton,
    QtRoundedCheckBox,
    QtSegmentedButton,
    QtStyledComboBox,
    configure_qt_application_font,
    select_chinese_ui_font_family,
)
from .settings import load_settings, save_settings
from .sound_service import SoundService
from .time_sync import DEFAULT_NTP_SERVERS, global_clock
from .ui_theme import (
    UI_BG,
    apply_windows_titlebar_theme,
    build_qt_stylesheet,
    get_fluent_palette,
)
from .version import APP_NAME, APP_NAME_SHORT, SOFTWARE_VERSION, about_text, version_dict

_RESULT_DONE = frozenset({VALID_COMPLETE, MANUAL_TERMINATED, INVALID_FAULT})
_ACTIVE_COORD_STATES = frozenset({
    ARMING, READY_TO_SEND, WAITING_DATA, PROCESSING_DATA, STOPPING,
})
_PARAM_LOCK_STATES = _ACTIVE_COORD_STATES | frozenset({POST_TEST_MONITORING})

_STATE_DISPLAY: dict[str, str] = {
    "DISCONNECTED": "未连接",
    "CONNECTED_UNVERIFIED": "已连接",
    "HANDSHAKING": "正在连接设备",
    "VERIFIED_IDLE": "设备就绪",
    "ARMING": "正在启动测试",
    "READY_TO_SEND": "测试中",
    "WAITING_DATA": "测试中",
    "PROCESSING_DATA": "测试中",
    "STOPPING": "正在停止",
    "POST_TEST_MONITORING": "正在确认残压",
    "POST_TEST_SAFE": "测试完成 / 设备安全",
    "FAULTED": "测试异常",
}

_SAFETY_DISPLAY: dict[str, str] = {
    "UNKNOWN": "状态未知",
    "OUTPUT_ENABLED": "高压输出中",
    "DISABLE_COMMANDED": "正在关闭输出",
    "HV_DISABLE_CONFIRMED": "高压已关闭",
    "DISCHARGING": "残压释放中",
    "RESIDUAL_SAFE": "残压安全",
}

_RESULT_DISPLAY: dict[str, str] = {
    "NOT_STARTED": "未开始",
    "ACTIVE": "测试中",
    "VALID_COMPLETE": "测试有效",
    "MANUAL_TERMINATED": "手动停止",
    "INVALID_FAULT": "测试无效",
}

_PHASES = (
    "设备检查",
    "准备",
    "升压测试",
    "达到目标",
    "关闭高压",
    "放电检测",
    "完成",
)

_SIM_FAULTS: tuple[tuple[str, str], ...] = (
    ("none", "无故障（正常完整测试）"),
    ("bad_crc", "CRC 校验失败（bad_crc）"),
    ("no_response", "设备无响应超时（no_response）"),
    ("hv_feedback_fail", "高压关断反馈失败（hv_feedback_fail）"),
    ("missing_target_confirm", "缺少达标关断确认（missing_target_confirm）"),
    ("residual_unsafe", "残压未安全（residual_unsafe）"),
    ("wrong_session", "SESSION 不匹配（wrong_session）"),
    ("wrong_seq", "SEQ 序号错乱（wrong_seq）"),
    ("wrong_out", "OUT 输出回读不匹配（wrong_out）"),
    ("sensor_fault", "电压传感器故障（sensor_fault）"),
    ("below_range", "电流低于测量下限（below_range）"),
    ("reset", "设备运行中意外复位（reset）"),
    ("event_comm_timeout", "控制板通信看门狗事件（event_comm_timeout）"),
)


class _ReaderThread(QThread):
    def __init__(self, target: Callable[[], None]) -> None:
        super().__init__()
        self._target = target

    def run(self) -> None:
        self._target()


def _make_divider(parent: QWidget | None = None) -> QFrame:
    line = QFrame(parent)
    line.setProperty("divider", True)
    line.setFrameShape(QFrame.Shape.HLine)
    return line


class AppV3(QMainWindow):
    MODE_SIMULATOR = "模拟器"
    MODE_SERIAL = "真实串口"
    PARAM_STANDARD = "标准测试"
    PARAM_DEBUG = "调试模式"
    MAX_LINES_PER_TICK = 40
    POLL_INTERVAL_MS = 20
    READER_IDLE_WAIT_SECONDS = 0.005
    DATA_LOG_INTERVAL = 20
    MAX_DRAW_POINTS = 1200
    MAX_DRAW_MARKERS = 320
    SAFE_SHUTDOWN_TIMEOUT_S = 8.0
    LEFT_PANEL_WIDTH = 256
    RIGHT_PANEL_DEFAULT_PX = 292
    DEFAULT_WINDOW_WIDTH = 1280
    DEFAULT_WINDOW_HEIGHT = 800
    UI_LOG_MAX_LINES = 2000
    COMM_LOG_MAX_LINES = 1000
    DIGIT_REFRESH_MS = 40
    CHART_REFRESH_MS = 60
    DIAGNOSTICS_REFRESH_S = 0.25
    UI_BG = UI_BG
    FOOTER_SESSION_MAX = 12

    _lines_available = Signal()
    _export_event_available = Signal()
    _cloud_callback = Signal(object)

    @classmethod
    def _safe_window_geometry(cls, saved: str) -> str:
        """恢复上次窗口尺寸与位置，并确保不小于默认最小尺寸 1280x800。"""
        base = f"{cls.DEFAULT_WINDOW_WIDTH}x{cls.DEFAULT_WINDOW_HEIGHT}"
        match = re.fullmatch(r"(\d+)x(\d+)(?:([+-]\d+)([+-]\d+))?", str(saved).strip())
        if match is None:
            return base
        width = max(cls.DEFAULT_WINDOW_WIDTH, int(match.group(1)))
        height = max(cls.DEFAULT_WINDOW_HEIGHT, int(match.group(2)))
        if match.group(3) is not None and match.group(4) is not None:
            return f"{width}x{height}{match.group(3)}{match.group(4)}"
        return f"{width}x{height}"

    @classmethod
    def _fixed_window_geometry(cls, saved: str) -> str:
        """兼容方法名：委托到可缩放窗口几何规范化逻辑。"""
        return cls._safe_window_geometry(saved)

    def __init__(self) -> None:
        super().__init__()
        self._ui_font_family = select_chinese_ui_font_family()
        qapp = QApplication.instance()
        if isinstance(qapp, QApplication):
            configure_qt_application_font(qapp)

        self.paths = ensure_runtime_dirs(resolve_paths())
        self.app_settings = load_settings(self.paths)
        self.collab_store = CollaborationStore(self.paths)
        self.sound = SoundService(self.app_settings.sound, self.paths)
        self.UI_LOG_MAX_LINES = int(self.app_settings.ui.log_max_lines)
        self.COMM_LOG_MAX_LINES = int(self.app_settings.ui.comm_max_lines)
        self.DIGIT_REFRESH_MS = int(self.app_settings.ui.digit_refresh_ms)
        self.CHART_REFRESH_MS = int(self.app_settings.ui.chart_refresh_ms)
        self.current_theme: str = (
            "dark" if str(self.app_settings.ui.theme).strip().lower() == "dark" else "light"
        )

        self.setWindowTitle(f"{APP_NAME} V{SOFTWARE_VERSION}")
        icon_path = self.paths.app_icon_path
        if icon_path.is_file():
            app_icon = QIcon(str(icon_path))
            self.setWindowIcon(app_icon)
            qapp = QApplication.instance()
            if qapp is not None:
                qapp.setWindowIcon(app_icon)
        self.setMinimumSize(self.DEFAULT_WINDOW_WIDTH, self.DEFAULT_WINDOW_HEIGHT)
        self._apply_saved_geometry(self.app_settings.ui.window_geometry)

        self.backend: BaseBackend | None = None
        self.reader_thread: QThread | None = None
        self.reader_stop = threading.Event()
        self.backend_io_lock = threading.Lock()
        self.lines: queue.Queue[str] = queue.Queue()
        self.coordinator: TestCoordinator | None = None
        self.profile = DEFAULT_SIMULATOR_PROFILE
        self.events: list[dict] = []
        self._measurement_running = False
        self._status_requested = False
        self._pending_start = False
        self._data_log_counter = 0
        self._round_start_ns: int | None = None
        self._last_round_ms: float | None = None
        self._chart_display_cleared = False
        self._cleared_sample_len = 0
        self._start_sound_armed = False
        self._comm_lost = False
        self._current_page = "home"
        self._last_safety: str | None = None
        self._safe_sound_armed = False
        self._last_diagnostics_refresh_at = 0.0
        self._last_button_state_signature: tuple | None = None
        self._last_status_ui_signature: tuple | None = None
        self._target_announced = False
        self._i_status: str = "OK"
        self._phase_index = 0
        self._last_phase_style_index: int | None = None
        self._closed = False
        self._chart_dirty = True
        self._last_drawn_chart_signature: tuple | None = None
        self._export_in_progress = False
        self._export_results: queue.Queue[tuple[str, object, str]] = queue.Queue()
        self._export_thread: threading.Thread | None = None
        self._test_started_ns: int | None = None
        self._test_elapsed_s: float | None = None
        self._frozen_samples: list | None = None
        self._settings_dialog: QDialog | None = None
        self._feedback_dialog: QDialog | None = None
        self._simulator_dialog: QDialog | None = None
        self._login_dialog: QDialog | None = None
        self._pending_sim_fault: str | None = None
        self._latest_record_id: str | None = None
        self._share_selected_person: str = SELF_PERSON_LABEL
        self._share_colleague_dir: str = "all"
        self._share_selected_record_id: str | None = None
        self._styled_combos: list[QtStyledComboBox] = []
        self._cloud_user: dict | None = None
        self._session_token: str = ""
        self._cloud_online: bool = False
        self._cloud_colleagues: list[str] = list(COLLEAGUE_ENGINEERS)
        self._unread_share_count: int = 0
        self._share_recipient_checks: list[QtRoundedCheckBox] = []
        self._share_status_tone: str = "muted"

        # 状态文本快照（方便外部读取和避免无意义重设）
        self.status_text = "未连接"
        self.coord_state_text = "-"
        self.hv_banner_text = "HV：状态未知"
        self.phase_status_text = "当前状态：待机 | 残余电压：未知"
        self.footer_text = f"V{SOFTWARE_VERSION}  |  协议 {PROTOCOL_VERSION}"
        self.counters_text = "-"
        self.top_safety_text = "● HV：状态未知"
        self.software_residual_conclusion = "禁止接触"
        self._live_v_text = "-"
        self._live_i_text = "-"
        self._param_mode = (
            self.app_settings.param_mode
            if self.app_settings.param_mode in (self.PARAM_STANDARD, self.PARAM_DEBUG)
            else self.PARAM_STANDARD
        )
        self.sim_speed_enabled = False
        self.engineer_mode_enabled = True

        self._readiness_value_labels: dict[str, QLabel] = {}
        self._run_value_labels: dict[str, QLabel] = {}
        self._summary_labels: dict[str, QLabel] = {}
        self._page_buttons: dict[str, QtRoundedButton] = {}
        self._pages: dict[str, QWidget] = {}
        self._phase_labels: list[QLabel] = []
        self._phase_arrows: list[QLabel] = []
        self._card_header_labels: list[QLabel] = []
        self._card_caption_labels: list[QLabel] = []
        self._meta_caption_labels: list[QLabel] = []
        self._param_entries: list[QLineEdit] = []

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(self.POLL_INTERVAL_MS)
        self._tick_timer.timeout.connect(self._tick)

        self._digit_timer = QTimer(self)
        self._digit_timer.setSingleShot(True)
        self._digit_timer.timeout.connect(self._refresh_digits)

        self._chart_timer = QTimer(self)
        self._chart_timer.setSingleShot(True)
        self._chart_timer.timeout.connect(self._draw_scheduled)

        self._export_progress_hide_timer = QTimer(self)
        self._export_progress_hide_timer.setSingleShot(True)
        self._export_progress_hide_timer.timeout.connect(self._hide_export_progress)

        self._unread_poll_timer = QTimer(self)
        self._unread_poll_timer.setInterval(60_000)
        self._unread_poll_timer.timeout.connect(self._poll_unread_shares_async)

        self._clock_ui_timer = QTimer(self)
        self._clock_ui_timer.setInterval(1_000)
        self._clock_ui_timer.timeout.connect(self._refresh_clock_badge)

        self._ntp_resync_timer = QTimer(self)
        self._ntp_resync_timer.setInterval(1_800_000)  # 每 30 分钟向阿里/腾讯 14 台 NTP 自动重对时
        self._ntp_resync_timer.timeout.connect(lambda: self._sync_ntp_async(manual=False))

        self._lines_available.connect(self._on_lines_available)
        self._export_event_available.connect(self._process_export_results)
        self._cloud_callback.connect(self._run_cloud_callback)

        self._build_ui()
        self._load_initial_values()
        self.apply_theme(self.current_theme, persist=False)
        self._update_account_button_ui()
        self._refresh_clock_badge()
        self.refresh_ports()
        self._on_param_mode_changed()
        self._on_mode_changed()
        self.draw_chart()
        self._tick_timer.start()
        self._clock_ui_timer.start()
        is_test_env = os.environ.get("U1MA_TEST", "").strip() in ("1", "true", "TRUE", "yes", "YES")
        if not is_test_env:
            QTimer.singleShot(180, lambda: self._sync_ntp_async(manual=False))
            self._ntp_resync_timer.start()
        if self.app_settings.server.enabled and self.app_settings.server.base_url and not is_test_env:
            QTimer.singleShot(280, self._init_cloud_session_async)

    def _apply_saved_geometry(self, saved: str) -> None:
        normalized = self._safe_window_geometry(saved)
        match = re.fullmatch(r"(\d+)x(\d+)(?:([+-]\d+)([+-]\d+))?", normalized)
        width = self.DEFAULT_WINDOW_WIDTH
        height = self.DEFAULT_WINDOW_HEIGHT
        x: int | None = None
        y: int | None = None
        if match is not None:
            width = max(self.DEFAULT_WINDOW_WIDTH, int(match.group(1)))
            height = max(self.DEFAULT_WINDOW_HEIGHT, int(match.group(2)))
            if match.group(3) is not None and match.group(4) is not None:
                x = max(0, int(match.group(3)))
                y = max(0, int(match.group(4)))
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            max_w = max(self.DEFAULT_WINDOW_WIDTH, avail.width())
            max_h = max(self.DEFAULT_WINDOW_HEIGHT, avail.height())
            width = min(width, max_w)
            height = min(height, max_h)
            if x is not None and y is not None:
                x = min(x, max(0, avail.right() - 120))
                y = min(y, max(0, avail.bottom() - 120))
        self.resize(width, height)
        if x is not None and y is not None:
            self.move(x, y)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        apply_windows_titlebar_theme(int(self.winId()), dark=(self.current_theme == "dark"))

    def _palette(self) -> dict[str, object]:
        return get_fluent_palette(self.current_theme)

    def toggle_theme(self) -> None:
        self.apply_theme("light" if self.current_theme == "dark" else "dark", persist=True)

    def apply_theme(self, theme: str, *, persist: bool = False) -> None:
        normalized = "dark" if str(theme).strip().lower() == "dark" else "light"
        self.current_theme = normalized
        self.app_settings.ui.theme = normalized
        p = get_fluent_palette(normalized)
        qss = build_qt_stylesheet(normalized)

        # 原子冻结重绘：将主窗 QSS、全部内联样式、自定义控件、pyqtgraph 绘图视口、
        # 日志高亮与 Win11 原生标题栏合并在同一帧提交，彻底消除分两段闪烁/切换错拍。
        self.setUpdatesEnabled(False)
        try:
            self.setStyleSheet(qss)

            if normalized == "dark":
                self.theme_toggle_button.setText("☀ 浅色")
                self.theme_toggle_button.setToolTip("切换到 Fluent 浅色主题")
            else:
                self.theme_toggle_button.setText("🌙 深色")
                self.theme_toggle_button.setToolTip("切换到 Fluent 深色主题")

            self._header_accent_bar.setStyleSheet(
                f"background-color: {p['accent']}; border-radius: 2px;"
            )
            self._v_accent_bar.setStyleSheet(
                f"background-color: {p['voltage_digit']}; border-radius: 2px;"
            )
            self._i_accent_bar.setStyleSheet(
                f"background-color: {p['current_digit']}; border-radius: 2px;"
            )
            self._result_accent_bar.setStyleSheet(
                f"background-color: {p['u1ma_digit']}; border-radius: 2px;"
            )

            self.v_big_label.setStyleSheet(f"color: {p['voltage_digit']};")
            self.i_big_label.setStyleSheet(f"color: {p['current_digit']};")
            self._voltage_unit_label.setStyleSheet(f"color: {p['text_muted']}; padding-bottom: 5px;")
            self._current_unit_label.setStyleSheet(f"color: {p['text_muted']}; padding-bottom: 5px;")
            self.i_hint_label.setStyleSheet(f"color: {p['warn']}; font-size: 8.5pt;")
            for lbl in self._digit_title_labels:
                lbl.setStyleSheet(f"color: {p['text_secondary']};")

            self.sim_warn_label.setStyleSheet(f"color: {p['warn']}; font-size: 9pt; font-weight: bold;")
            self.subheader_label.setStyleSheet(f"color: {p['text_muted']}; font-size: 9pt;")
            self.export_progress_label.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
            for arrow in self._phase_arrows:
                arrow.setStyleSheet(f"color: {p['phase_idle']}; font-size: 9pt;")
            for hdr in self._card_header_labels:
                hdr.setStyleSheet(f"color: {p['text_primary']}; font-weight: bold; font-size: 9pt;")
            for cap in self._card_caption_labels:
                cap.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
            for meta_lbl in self._meta_caption_labels:
                meta_lbl.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
            self._conclusion_caption_label.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")

            tone_color = {
                "ok": p["ok"],
                "warn": p["warn"],
                "err": p["err"],
            }.get(self._share_status_tone, p["text_muted"])
            weight_css = "font-weight: bold; " if self._share_status_tone in ("ok", "warn", "err") else ""
            self.share_status_label.setStyleSheet(f"color: {tone_color}; {weight_css}font-size: 8.5pt;")

            self.live_checkbox.set_theme(normalized)
            self.share_upload_hub_check.set_theme(normalized)
            if hasattr(self, "share_hide_sim_check"):
                self.share_hide_sim_check.set_theme(normalized)
            for cb in self._share_recipient_checks:
                cb.set_theme(normalized)
            for combo in self._styled_combos:
                combo.set_theme(normalized)
            self.chart_widget.apply_theme(normalized)
            self.share_chart_widget.apply_theme(normalized)
            for editor in (self.log, self.comm, self._diagnostics_text):
                editor.apply_theme(normalized)

            if self._comm_lost:
                self._top_conn_label.setStyleSheet(f"color: {p['err']}; font-weight: bold; font-size: 9.5pt;")
                self._top_test_label.setStyleSheet(f"color: {p['err']}; font-weight: bold; font-size: 9.5pt;")

            self._last_status_ui_signature = None
            self._last_phase_style_index = None
            self._last_drawn_chart_signature = None
            self._update_status_ui()
            self.draw_chart()

            # 与客户区解除冻结同拍同步 Win11 原生标题栏，避免标题栏先变、窗体后变
            apply_windows_titlebar_theme(int(self.winId()), dark=(normalized == "dark"))
        finally:
            self.setUpdatesEnabled(True)
            if self.isVisible():
                self.chart_widget.plot_widget.viewport().repaint()
                self.share_chart_widget.plot_widget.viewport().repaint()
                self.repaint()

        for dlg in (self._settings_dialog, self._feedback_dialog, self._simulator_dialog, self._login_dialog):
            if dlg is not None and dlg.isVisible():
                dlg.setUpdatesEnabled(False)
                try:
                    dlg.setStyleSheet(qss)
                    for cb in dlg.findChildren(QtRoundedCheckBox):
                        cb.set_theme(normalized)
                    for combo in dlg.findChildren(QtStyledComboBox):
                        combo.set_theme(normalized)
                    apply_windows_titlebar_theme(int(dlg.winId()), dark=(normalized == "dark"))
                finally:
                    dlg.setUpdatesEnabled(True)
                    dlg.repaint()

        if persist:
            self._persist_settings()

    # ---------------- UI 构建 ----------------

    def _build_ui(self) -> None:
        self._build_menubar()

        shell = QWidget(self)
        shell.setObjectName("AppShell")
        self.setCentralWidget(shell)
        self._content_shell = shell

        root_layout = QVBoxLayout(shell)
        root_layout.setContentsMargins(10, 6, 10, 8)
        root_layout.setSpacing(6)

        # 顶部 Fluent 卡片区
        top_card = QFrame(shell)
        top_card.setProperty("headerCard", True)
        top_layout = QVBoxLayout(top_card)
        top_layout.setContentsMargins(12, 6, 12, 6)
        top_layout.setSpacing(3)

        # Row 0: Fluent 左侧色条 + 标题 + 状态指示 + 全局紧急停止 / 深浅主题切换 / 设置 / 反馈 / 登录账号
        row0 = QHBoxLayout()
        row0.setSpacing(6)
        self._header_accent_bar = QFrame(top_card)
        self._header_accent_bar.setFixedSize(4, 20)
        row0.addWidget(self._header_accent_bar)

        title_label = QLabel(f"{APP_NAME_SHORT} · 氧化锌 U1mA 测试系统 V{SOFTWARE_VERSION}", top_card)
        title_label.setProperty("role", "title")
        row0.addWidget(title_label)
        row0.addStretch(1)

        self._top_conn_label = QLabel("● 未连接", top_card)
        self._top_conn_label.setFixedWidth(124)
        self._top_conn_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row0.addWidget(self._top_conn_label)

        self._top_test_label = QLabel("● 测试就绪", top_card)
        self._top_test_label.setFixedWidth(90)
        self._top_test_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row0.addWidget(self._top_test_label)

        self.global_emergency_button = QtRoundedButton(
            "全局紧急停止",
            variant="danger",
            width=112,
            height=29,
            command=self.disable_output,
            parent=top_card,
        )
        self.global_emergency_button.setEnabled(False)
        row0.addWidget(self.global_emergency_button)

        self.theme_toggle_button = QtRoundedButton(
            "🌙 深色",
            variant="ghost",
            width=82,
            height=29,
            command=self.toggle_theme,
            parent=top_card,
        )
        row0.addWidget(self.theme_toggle_button)

        self.settings_button = QtRoundedButton(
            "设置",
            variant="secondary",
            width=58,
            height=29,
            command=self.open_settings,
            parent=top_card,
        )
        row0.addWidget(self.settings_button)

        self.feedback_button = QtRoundedButton(
            "反馈",
            variant="collab",
            width=58,
            height=29,
            command=self.open_feedback_dialog,
            parent=top_card,
        )
        self.feedback_button.setToolTip("提交反馈（支持附带截图）或查看历史反馈与处理回复")
        row0.addWidget(self.feedback_button)

        self.account_button = QtRoundedButton(
            "登录后台",
            variant="accent",
            width=120,
            height=29,
            command=self.open_login_dialog,
            parent=top_card,
        )
        self.account_button.setToolTip("登录协作总后台以同步测试记录、分享数据与提交反馈")
        row0.addWidget(self.account_button)
        top_layout.addLayout(row0)

        # Row 1: 顶部摘要信息（右对齐固定宽度槽位）+ 模拟器模式固定占位紧凑槽位（切换模式零抖动）
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.sim_warn_label = QLabel("", top_card)
        self.sim_warn_label.setFixedWidth(156)
        self.sim_warn_label.setToolTip("模拟器模式不产生真实高压，仅用于软件调试与故障演练")
        sp_warn = self.sim_warn_label.sizePolicy()
        sp_warn.setRetainSizeWhenHidden(True)
        self.sim_warn_label.setSizePolicy(sp_warn)
        self.sim_warn_label.setVisible(False)
        row1.addWidget(self.sim_warn_label)
        self.sim_console_button = QtRoundedButton(
            "演练",
            variant="stop",
            width=60,
            height=22,
            command=self.open_simulator_dialog,
            parent=top_card,
        )
        self.sim_console_button.setToolTip("一键运行模拟器场景或演练 12 种故障注入（仅软件调试，不产生真实高压）")
        sp_btn = self.sim_console_button.sizePolicy()
        sp_btn.setRetainSizeWhenHidden(True)
        self.sim_console_button.setSizePolicy(sp_btn)
        self.sim_console_button.setVisible(False)
        row1.addWidget(self.sim_console_button)
        row1.addStretch(1)

        summary_defs = (
            ("version", f"V{SOFTWARE_VERSION}", 56),
            ("protocol", f"协议 {PROTOCOL_VERSION}", 68),
            ("device", "设备 —", 112),
            ("firmware", "Firmware —", 104),
            ("session", "SESSION —", 158),
            ("samples", "采样 0 点", 82),
            ("latency", "延迟 — ms", 96),
        )
        for key, initial, width in summary_defs:
            lbl = QLabel(initial, top_card)
            lbl.setProperty("role", "muted")
            lbl.setFixedWidth(width)
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row1.addWidget(lbl)
            self._summary_labels[key] = lbl
        top_layout.addLayout(row1)

        # Row 2: 副标题（左） + 7 步测试阶段条（右）
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.subheader_label = QLabel("未连接 | — | —", top_card)
        row2.addWidget(self.subheader_label)
        row2.addStretch(1)

        self._phase_steps_widget = QWidget(top_card)
        phase_layout = QHBoxLayout(self._phase_steps_widget)
        phase_layout.setContentsMargins(0, 0, 0, 0)
        phase_layout.setSpacing(3)
        self._phase_labels = []
        self._phase_arrows = []
        for idx, name in enumerate(_PHASES):
            if idx > 0:
                arrow = QLabel("→", self._phase_steps_widget)
                phase_layout.addWidget(arrow)
                self._phase_arrows.append(arrow)
            step_lbl = QLabel(f"{idx + 1}.{name}", self._phase_steps_widget)
            phase_layout.addWidget(step_lbl)
            self._phase_labels.append(step_lbl)
        row2.addWidget(self._phase_steps_widget)
        top_layout.addLayout(row2)

        # Row 3: 5 页 Fluent 导航栏（首页 / 分享数据 / 操作日志 / 通信调试 / 诊断信息）+ 右侧轻量占位入口
        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(0, 2, 0, 0)
        nav_row.setSpacing(6)
        for name, text, btn_w in (
            ("home", "首页", 84),
            ("share", "分享数据", 108),
            ("log", "操作日志", 88),
            ("comm", "通信调试", 88),
            ("diagnostics", "诊断信息", 88),
        ):
            btn = QtRoundedButton(
                text,
                variant="secondary",
                width=btn_w,
                height=26,
                command=lambda page=name: self.show_page(page),
                parent=top_card,
            )
            nav_row.addWidget(btn)
            self._page_buttons[name] = btn

        self.share_data_button = self._page_buttons["share"]
        self.share_data_button.setToolTip("查看本人与同事的数据记录、回放曲线、编辑备注并分享给指定工程师")

        nav_row.addStretch(1)

        self.ntp_clock_button = QtRoundedButton(
            "对时中…",
            variant="ghost",
            width=226,
            height=26,
            command=lambda: self._sync_ntp_async(manual=True),
            parent=top_card,
        )
        _ntp_font = QFont("Consolas")
        _ntp_font.setPointSizeF(8.5)
        self.ntp_clock_button.setFont(_ntp_font)
        self.ntp_clock_button.setToolTip(
            "实时权威时间戳（自动向阿里云/腾讯云 14 台 NTP 服务器对时；点击立即重对时）"
        )
        nav_row.addWidget(self.ntp_clock_button)

        self.my_data_button = QtRoundedButton(
            "我的数据",
            variant="ghost",
            width=78,
            height=26,
            command=self.open_my_data_placeholder,
            parent=top_card,
        )
        self.my_data_button.setToolTip("网页后台下载个人数据与总后台查看（稍后连接）")
        nav_row.addWidget(self.my_data_button)

        self.check_update_button = QtRoundedButton(
            "检查更新",
            variant="ghost",
            width=78,
            height=26,
            command=self.check_for_updates_placeholder,
            parent=top_card,
        )
        self.check_update_button.setToolTip("检查软件更新（稍后连接更新服务器）")
        nav_row.addWidget(self.check_update_button)
        top_layout.addLayout(nav_row)

        root_layout.addWidget(top_card, 0)

        # 主页面栈（无分隔条）
        self._page_stack = QStackedWidget(shell)
        root_layout.addWidget(self._page_stack, 1)

        home_page = QWidget(self._page_stack)
        home_page.setObjectName("PageWidget")
        share_page = QWidget(self._page_stack)
        share_page.setObjectName("PageWidget")
        log_page = QWidget(self._page_stack)
        log_page.setObjectName("PageWidget")
        comm_page = QWidget(self._page_stack)
        comm_page.setObjectName("PageWidget")
        diag_page = QWidget(self._page_stack)
        diag_page.setObjectName("PageWidget")

        for key, widget in (
            ("home", home_page),
            ("share", share_page),
            ("log", log_page),
            ("comm", comm_page),
            ("diagnostics", diag_page),
        ):
            self._pages[key] = widget
            self._page_stack.addWidget(widget)

        self._build_home_page(home_page)
        self._build_share_page(share_page)
        self._build_information_pages(log_page, comm_page, diag_page)
        self.show_page("home")

    def _build_menubar(self) -> None:
        menubar = self.menuBar()
        tools_menu = menubar.addMenu("工具")

        act_settings = QAction("设置…", self)
        act_settings.triggered.connect(self.open_settings)
        tools_menu.addAction(act_settings)

        act_diag = QAction("导出诊断包…", self)
        act_diag.triggered.connect(self.export_diagnostics)
        tools_menu.addAction(act_diag)

        act_results = QAction("打开结果目录", self)
        act_results.triggered.connect(self.open_results_dir)
        tools_menu.addAction(act_results)

        act_logs = QAction("打开日志目录", self)
        act_logs.triggered.connect(self.open_logs_dir)
        tools_menu.addAction(act_logs)

        act_sim = QAction("模拟器演练面板…", self)
        act_sim.triggered.connect(self.open_simulator_dialog)
        tools_menu.addAction(act_sim)

        tools_menu.addSeparator()

        act_share = QAction("分享数据", self)
        act_share.triggered.connect(lambda: self.show_page("share"))
        tools_menu.addAction(act_share)

        act_feedback = QAction("反馈与建议…", self)
        act_feedback.triggered.connect(self.open_feedback_dialog)
        tools_menu.addAction(act_feedback)

        act_my_data = QAction("我的数据（网页后台）…", self)
        act_my_data.triggered.connect(self.open_my_data_placeholder)
        tools_menu.addAction(act_my_data)

        act_update = QAction("检查更新…", self)
        act_update.triggered.connect(self.check_for_updates_placeholder)
        tools_menu.addAction(act_update)

        tools_menu.addSeparator()

        act_about = QAction("关于…", self)
        act_about.triggered.connect(self.show_about)
        tools_menu.addAction(act_about)

    def _build_home_page(self, parent: QWidget) -> None:
        layout = QHBoxLayout(parent)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(8)

        left_col = QWidget(parent)
        left_col.setFixedWidth(self.LEFT_PANEL_WIDTH)
        self._build_left_panel(left_col)
        layout.addWidget(left_col, 0)

        center_col = QWidget(parent)
        self._build_center_panel(center_col)
        layout.addWidget(center_col, 1)

        right_col = QWidget(parent)
        right_col.setFixedWidth(self.RIGHT_PANEL_DEFAULT_PX)
        self._build_right_panel(right_col)
        layout.addWidget(right_col, 0)

    def _build_left_panel(self, parent: QWidget) -> None:
        outer = QVBoxLayout(parent)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        control_card = QFrame(parent)
        control_card.setProperty("card", True)
        layout = QVBoxLayout(control_card)
        layout.setContentsMargins(10, 5, 10, 6)
        layout.setSpacing(3)

        sec_title = QLabel("测试控制", control_card)
        sec_title.setProperty("role", "section")
        layout.addWidget(sec_title)
        layout.addWidget(_make_divider(control_card))

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(2)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.product_id_edit = QLineEdit(control_card)
        self.batch_id_edit = QLineEdit(control_card)
        self.note_edit = QLineEdit(control_card)
        self.note_edit.setPlaceholderText("可选：样品/工艺备注")
        self.note_edit.editingFinished.connect(self._sync_home_note_to_latest_record)
        self.mode_combo = QtStyledComboBox(control_card, theme=self.current_theme)
        self.mode_combo.addItems([self.MODE_SIMULATOR, self.MODE_SERIAL])
        self.mode_combo.currentTextChanged.connect(self._on_mode_changed)

        self.port_combo = QtStyledComboBox(control_card, theme=self.current_theme)
        self.port_combo.setEditable(True)
        self.port_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._styled_combos.extend([self.mode_combo, self.port_combo])

        self.baud_edit = QLineEdit(control_card)

        form.addRow("产品编号", self.product_id_edit)
        form.addRow("批次", self.batch_id_edit)
        form.addRow("备注", self.note_edit)
        form.addRow("模式", self.mode_combo)
        form.addRow("串口", self.port_combo)
        form.addRow("波特率", self.baud_edit)
        layout.addLayout(form)

        conn_grid = QGridLayout()
        conn_grid.setContentsMargins(0, 1, 0, 0)
        conn_grid.setSpacing(4)
        self.refresh_port_button = QtRoundedButton(
            "刷新串口", variant="secondary", height=25, command=self.refresh_ports, parent=control_card,
        )
        self.connect_button = QtRoundedButton(
            "连接设备", variant="secondary", height=25, command=self.connect_backend, parent=control_card,
        )
        self.disconnect_button = QtRoundedButton(
            "断开", variant="secondary", height=25, command=self.disconnect_backend, parent=control_card,
        )
        self.disconnect_button.setEnabled(False)
        conn_grid.addWidget(self.refresh_port_button, 0, 0)
        conn_grid.addWidget(self.connect_button, 0, 1)
        conn_grid.addWidget(self.disconnect_button, 1, 0, 1, 2)
        layout.addLayout(conn_grid)

        layout.addWidget(_make_divider(control_card))

        # 参数模式分段按钮（蓝=标准测试 / 橙=调试模式）
        seg_row = QHBoxLayout()
        seg_row.setContentsMargins(0, 0, 0, 0)
        seg_row.setSpacing(6)
        self._param_mode_group = QButtonGroup(self)
        self._param_mode_group.setExclusive(True)
        self.standard_mode_button = QtSegmentedButton("标准测试", accent="blue", height=25, parent=control_card)
        self.debug_mode_button = QtSegmentedButton("调试模式", accent="orange", height=25, parent=control_card)
        self._param_mode_group.addButton(self.standard_mode_button)
        self._param_mode_group.addButton(self.debug_mode_button)
        self.standard_mode_button.clicked.connect(lambda: self.set_param_mode(self.PARAM_STANDARD))
        self.debug_mode_button.clicked.connect(lambda: self.set_param_mode(self.PARAM_DEBUG))
        seg_row.addWidget(self.standard_mode_button, 1)
        seg_row.addWidget(self.debug_mode_button, 1)
        layout.addLayout(seg_row)

        int_validator = QRegularExpressionValidator(QRegularExpression(r"^\d*$"), self)
        dec_validator = QRegularExpressionValidator(QRegularExpression(r"^\d*\.?\d*$"), self)

        param_form = QFormLayout()
        param_form.setContentsMargins(0, 0, 0, 0)
        param_form.setHorizontalSpacing(8)
        param_form.setVerticalSpacing(2)
        param_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.limit_edit = QLineEdit(control_card)
        self.limit_edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.limit_edit.setValidator(dec_validator)
        self.limit_edit.textChanged.connect(self._update_result_heading)

        limit_row = QWidget(control_card)
        limit_row_layout = QHBoxLayout(limit_row)
        limit_row_layout.setContentsMargins(0, 0, 0, 0)
        limit_row_layout.setSpacing(4)
        limit_row_layout.addWidget(self.limit_edit, 1)
        limit_row_layout.addWidget(QLabel("uA", limit_row))

        self.out_start_edit = QLineEdit(control_card)
        self.out_start_edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.out_start_edit.setValidator(int_validator)

        self.out_max_edit = QLineEdit(control_card)
        self.out_max_edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.out_max_edit.setValidator(int_validator)

        self.step_edit = QLineEdit(control_card)
        self.step_edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.step_edit.setValidator(int_validator)

        self._param_entries = [self.limit_edit, self.out_start_edit, self.out_max_edit, self.step_edit]
        param_form.addRow("电流阈值", limit_row)
        param_form.addRow("OUT 起始", self.out_start_edit)
        param_form.addRow("OUT 上限", self.out_max_edit)
        param_form.addRow("步进值", self.step_edit)
        layout.addLayout(param_form)

        layout.addWidget(_make_divider(control_card))

        self.start_button = QtRoundedButton(
            "开始测试", variant="primary", height=30, command=self.start_test, parent=control_card,
        )
        self.stop_button = QtRoundedButton(
            "停止测试", variant="stop", height=26, command=self.stop_test, parent=control_card,
        )
        self.stop_button.setEnabled(False)
        self.disable_output_button = QtRoundedButton(
            "紧急关断", variant="danger", height=30, command=self.disable_output, parent=control_card,
        )
        self.disable_output_button.setEnabled(False)

        layout.addWidget(self.start_button)
        layout.addWidget(self.stop_button)
        layout.addWidget(self.disable_output_button)
        outer.addWidget(control_card)

        outer.addStretch(1)

        # 底部测试准备卡片
        self._readiness_card = QFrame(parent)
        self._readiness_card.setProperty("card", True)
        self._build_status_card_rows(
            self._readiness_card,
            "测试准备",
            (
                ("device", "设备连接", "未连接"),
                ("protocol", "协议握手", "未验证"),
                ("parameters", "参数 / 模式", "待检查"),
                ("safety", "高压 / 残压", "状态未知 / 未知"),
            ),
            self._readiness_value_labels,
        )
        outer.addWidget(self._readiness_card)

    def _build_center_panel(self, parent: QWidget) -> None:
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # 区域 1：等宽双大数字 Fluent KPI 卡片（实际电压 / 实际电流）
        digits_row = QHBoxLayout()
        digits_row.setContentsMargins(0, 0, 0, 0)
        digits_row.setSpacing(8)

        digit_font = QFont("Consolas", 30, QFont.Weight.Bold)
        unit_font = QFont(self._ui_font_family or "Microsoft YaHei", 11)
        title_font = QFont(self._ui_font_family or "Microsoft YaHei", 10, QFont.Weight.Bold)

        v_card = QFrame(parent)
        v_card.setProperty("card", True)
        v_outer = QHBoxLayout(v_card)
        v_outer.setContentsMargins(8, 6, 10, 6)
        v_outer.setSpacing(8)
        self._v_accent_bar = QFrame(v_card)
        self._v_accent_bar.setFixedWidth(4)
        v_outer.addWidget(self._v_accent_bar)

        v_layout = QVBoxLayout()
        v_layout.setContentsMargins(0, 0, 0, 0)
        v_layout.setSpacing(2)
        v_title = QLabel("实际电压", v_card)
        v_title.setFont(title_font)
        v_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v_layout.addWidget(v_title)

        v_val_row = QHBoxLayout()
        v_val_row.addStretch(1)
        self.v_big_label = QLabel("—", v_card)
        self.v_big_label.setFont(digit_font)
        self.v_big_label.setFixedWidth(185)
        self.v_big_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._voltage_unit_label = QLabel(" V", v_card)
        self._voltage_unit_label.setFont(unit_font)
        self._voltage_unit_label.setFixedWidth(34)
        self._voltage_unit_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        v_val_row.addWidget(self.v_big_label)
        v_val_row.addWidget(self._voltage_unit_label)
        v_val_row.addStretch(1)
        v_layout.addLayout(v_val_row)
        v_spacer = QLabel("", v_card)
        v_spacer.setFixedHeight(14)
        v_layout.addWidget(v_spacer)
        v_outer.addLayout(v_layout, 1)

        i_card = QFrame(parent)
        i_card.setProperty("card", True)
        i_outer = QHBoxLayout(i_card)
        i_outer.setContentsMargins(8, 6, 10, 6)
        i_outer.setSpacing(8)
        self._i_accent_bar = QFrame(i_card)
        self._i_accent_bar.setFixedWidth(4)
        i_outer.addWidget(self._i_accent_bar)

        i_layout = QVBoxLayout()
        i_layout.setContentsMargins(0, 0, 0, 0)
        i_layout.setSpacing(2)
        i_title = QLabel("实际电流", i_card)
        i_title.setFont(title_font)
        i_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        i_layout.addWidget(i_title)

        i_val_row = QHBoxLayout()
        i_val_row.addStretch(1)
        self.i_big_label = QLabel("—", i_card)
        self.i_big_label.setFont(digit_font)
        self.i_big_label.setFixedWidth(185)
        self.i_big_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._current_unit_label = QLabel(" µA", i_card)
        self._current_unit_label.setFont(unit_font)
        self._current_unit_label.setFixedWidth(38)
        self._current_unit_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        i_val_row.addWidget(self.i_big_label)
        i_val_row.addWidget(self._current_unit_label)
        i_val_row.addStretch(1)
        i_layout.addLayout(i_val_row)

        self.i_hint_label = QLabel("", i_card)
        self.i_hint_label.setFixedHeight(14)
        self.i_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        i_layout.addWidget(self.i_hint_label)
        i_outer.addLayout(i_layout, 1)

        self._digit_title_labels = [v_title, i_title]
        digits_row.addWidget(v_card, 1)
        digits_row.addWidget(i_card, 1)
        layout.addLayout(digits_row)

        # 精简舒展的曲线工具栏 + 实时遥测（交互已统一为左键选点 / 右键平移 / 右键双击复原）
        tb_card = QFrame(parent)
        tb_card.setProperty("subtleCard", True)
        tb_row = QHBoxLayout(tb_card)
        tb_row.setContentsMargins(10, 5, 10, 5)
        tb_row.setSpacing(8)
        tb_row.addWidget(QLabel("曲线坐标:", tb_card))
        self.axis_combo = QtStyledComboBox(tb_card, theme=self.current_theme)
        self.axis_combo.addItems(["电流-电压", "电压-电流"])
        self.axis_combo.setFixedWidth(114)
        self.axis_combo.currentTextChanged.connect(self._on_axis_mode_selected)
        self._styled_combos.append(self.axis_combo)
        tb_row.addWidget(self.axis_combo)

        self.reset_view_button = QtRoundedButton(
            "复位视图", variant="secondary", width=74, height=26,
            command=self._reset_chart_view, parent=tb_card,
        )
        self.reset_view_button.setToolTip("恢复默认全览视图（也可在曲线区双击右键）")
        tb_row.addWidget(self.reset_view_button)

        self.clear_display_button = QtRoundedButton(
            "清除显示", variant="secondary", width=74, height=26,
            command=self.clear_chart_display, parent=tb_card,
        )
        tb_row.addWidget(self.clear_display_button)

        self.live_checkbox = QtRoundedCheckBox("实时刷新", tb_card)
        self.live_checkbox.setChecked(True)
        self.live_checkbox.toggled.connect(self._on_live_toggled)
        tb_row.addWidget(self.live_checkbox)
        tb_row.addStretch(1)

        mono_meta_font = QFont("Consolas", 9, QFont.Weight.DemiBold)
        out_cap = QLabel("OUT", tb_card)
        self.out_label = QLabel("-", tb_card)
        self.out_label.setFont(mono_meta_font)
        self.out_label.setMinimumWidth(44)
        self.out_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        seq_cap = QLabel("SEQ", tb_card)
        self.seq_label = QLabel("-", tb_card)
        self.seq_label.setFont(mono_meta_font)
        self.seq_label.setMinimumWidth(36)
        self.seq_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        ms_cap = QLabel("延迟", tb_card)
        self.round_ms_label = QLabel("-", tb_card)
        self.round_ms_label.setFont(mono_meta_font)
        self.round_ms_label.setMinimumWidth(36)
        self.round_ms_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        ms_unit = QLabel("ms", tb_card)
        self._meta_caption_labels.extend([out_cap, seq_cap, ms_cap, ms_unit])

        tb_row.addWidget(out_cap)
        tb_row.addWidget(self.out_label)
        tb_row.addSpacing(8)
        tb_row.addWidget(seq_cap)
        tb_row.addWidget(self.seq_label)
        tb_row.addSpacing(8)
        tb_row.addWidget(ms_cap)
        tb_row.addWidget(self.round_ms_label)
        tb_row.addWidget(ms_unit)
        layout.addWidget(tb_card)

        # pyqtgraph 曲线视图
        self.chart_widget = QtChartWidget(
            max_points=self.MAX_DRAW_POINTS,
            ui_font_family=self._ui_font_family,
            theme=self.current_theme,
            parent=parent,
        )
        self.chart_widget.zoomStateChanged.connect(self._on_chart_zoom_changed)
        self._chart_cache = self.chart_widget.chart_cache
        layout.addWidget(self.chart_widget, 1)

    def _build_right_panel(self, parent: QWidget) -> None:
        outer = QVBoxLayout(parent)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        # 结果卡片（含顶部语义色条）
        result_card = QFrame(parent)
        result_card.setProperty("card", True)
        res_layout = QVBoxLayout(result_card)
        res_layout.setContentsMargins(10, 6, 10, 8)
        res_layout.setSpacing(4)

        self._result_accent_bar = QFrame(result_card)
        self._result_accent_bar.setFixedHeight(3)
        res_layout.addWidget(self._result_accent_bar)

        res_title = QLabel("测试结果", result_card)
        res_title.setProperty("role", "section")
        res_layout.addWidget(res_title)
        res_layout.addWidget(_make_divider(result_card))

        self.result_heading_label = QLabel("U1mA 电压", result_card)
        self.result_heading_label.setProperty("role", "resultHeading")
        self.result_heading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        res_layout.addWidget(self.result_heading_label)

        self.u1ma_label = QLabel("-", result_card)
        self.u1ma_label.setProperty("role", "resultBig")
        self.u1ma_label.setFont(QFont("Consolas", 24, QFont.Weight.Bold))
        self.u1ma_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        res_layout.addWidget(self.u1ma_label)

        res_grid = QGridLayout()
        res_grid.setContentsMargins(4, 2, 4, 2)
        res_grid.setHorizontalSpacing(8)
        res_grid.setVerticalSpacing(4)
        mono_res_font = QFont("Consolas", 10, QFont.Weight.DemiBold)
        self.result_v75_caption = QLabel("0.75U1mA", result_card)
        self.v75_label = QLabel("-", result_card)
        self.v75_label.setFont(mono_res_font)
        self.v75_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.result_i75_caption = QLabel("漏电流 I75", result_card)
        self.i75_label = QLabel("-", result_card)
        self.i75_label.setFont(mono_res_font)
        self.i75_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        res_grid.addWidget(self.result_v75_caption, 0, 0)
        res_grid.addWidget(self.v75_label, 0, 1)
        res_grid.addWidget(QLabel("V", result_card), 0, 2)
        res_grid.addWidget(self.result_i75_caption, 1, 0)
        res_grid.addWidget(self.i75_label, 1, 1)
        res_grid.addWidget(QLabel("uA", result_card), 1, 2)
        res_grid.setColumnStretch(1, 1)
        res_layout.addLayout(res_grid)

        self.result_status_label = QLabel("-", result_card)
        self.safety_status_label = QLabel("-", result_card)
        res_layout.addWidget(self.result_status_label)
        res_layout.addWidget(self.safety_status_label)
        outer.addWidget(result_card)

        # 数据操作卡片
        ops_card = QFrame(parent)
        ops_card.setProperty("card", True)
        ops_layout = QVBoxLayout(ops_card)
        ops_layout.setContentsMargins(10, 7, 10, 8)
        ops_layout.setSpacing(5)

        ops_title = QLabel("数据操作", ops_card)
        ops_title.setProperty("role", "section")
        ops_layout.addWidget(ops_title)
        ops_layout.addWidget(_make_divider(ops_card))

        # 导出 Excel 按钮与后台进度条共享同一 34px 槽位，不改变右栏高度
        self._export_slot = QStackedWidget(ops_card)
        self._export_slot.setFixedHeight(34)

        self.export_csv_button = QtRoundedButton(
            "导出 Excel", variant="secondary", height=32, command=self.export_excel, parent=self._export_slot,
        )
        self.export_csv_button.setEnabled(False)
        self._export_slot.addWidget(self.export_csv_button)

        self._export_progress_widget = QWidget(self._export_slot)
        prog_layout = QVBoxLayout(self._export_progress_widget)
        prog_layout.setContentsMargins(4, 1, 4, 1)
        prog_layout.setSpacing(2)
        self.export_progress_label = QLabel("正在准备 Excel · 0%", self._export_progress_widget)
        self.export_progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.export_progress_bar = QProgressBar(self._export_progress_widget)
        self.export_progress_bar.setRange(0, 100)
        self.export_progress_bar.setValue(0)
        self.export_progress_bar.setTextVisible(False)
        prog_layout.addWidget(self.export_progress_label)
        prog_layout.addWidget(self.export_progress_bar)
        self._export_slot.addWidget(self._export_progress_widget)
        self._export_slot.setCurrentIndex(0)

        ops_layout.addWidget(self._export_slot)

        report_share_row = QHBoxLayout()
        report_share_row.setSpacing(6)
        self.export_report_button = QtRoundedButton(
            "导出测试报告", variant="secondary", height=32, command=self.export_report, parent=ops_card,
        )
        self.export_report_button.setEnabled(False)
        self.quick_share_button = QtRoundedButton(
            "快捷分享", variant="accent", width=92, height=32, command=self._quick_share_current_session, parent=ops_card,
        )
        self.quick_share_button.setToolTip("一键归档本轮测试数据并跳转至「分享数据」工作台发送给同事或总后台")
        self.quick_share_button.setEnabled(False)
        report_share_row.addWidget(self.export_report_button, 1)
        report_share_row.addWidget(self.quick_share_button, 0)
        ops_layout.addLayout(report_share_row)

        self.discard_data_button = QtRoundedButton(
            "丢弃当前测试数据", variant="clear", height=32, command=self.discard_test_data, parent=ops_card,
        )
        self.discard_data_button.setEnabled(False)
        ops_layout.addWidget(self.discard_data_button)
        outer.addWidget(ops_card)

        outer.addStretch(1)

        # 本轮运行与安全证据卡片
        self._run_safety_card = QFrame(parent)
        self._run_safety_card.setProperty("card", True)
        card_layout = self._build_status_card_rows(
            self._run_safety_card,
            "本轮运行",
            (
                ("stage_samples", "阶段 / 采样", "待机 / 0 点"),
                ("timing", "耗时 / 延迟", "- / -"),
                ("session", "SESSION", "-"),
                ("stop", "停止原因", "-"),
                ("shutdown", "关断证据", "输出未知 / 反馈未知"),
                ("residual_comm", "残压 / 通信", "未提供 / 未连接"),
            ),
            self._run_value_labels,
        )
        self._hv_banner_label = QLabel("HV：状态未知", self._run_safety_card)
        card_layout.addWidget(self._hv_banner_label)

        self._conclusion_box = QFrame(self._run_safety_card)
        conc_layout = QHBoxLayout(self._conclusion_box)
        conc_layout.setContentsMargins(6, 4, 6, 4)
        self._conclusion_caption_label = QLabel("软件残压结论", self._conclusion_box)
        self._software_residual_label = QLabel("禁止接触", self._conclusion_box)
        conc_layout.addWidget(self._conclusion_caption_label)
        conc_layout.addStretch(1)
        conc_layout.addWidget(self._software_residual_label)
        card_layout.addWidget(self._conclusion_box)

        outer.addWidget(self._run_safety_card)

    def _build_status_card_rows(
        self,
        card: QFrame,
        title: str,
        rows: tuple[tuple[str, str, str], ...],
        store: dict[str, QLabel],
    ) -> QVBoxLayout:
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(10, 6, 10, 6)
        card_layout.setSpacing(3)

        header = QLabel(title, card)
        self._card_header_labels.append(header)
        card_layout.addWidget(header)

        for key, caption, initial in rows:
            row_layout = QHBoxLayout()
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(4)
            cap_lbl = QLabel(caption, card)
            self._card_caption_labels.append(cap_lbl)
            val_lbl = QLabel(initial, card)
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row_layout.addWidget(cap_lbl)
            row_layout.addStretch(1)
            row_layout.addWidget(val_lbl)
            card_layout.addLayout(row_layout)
            store[key] = val_lbl
        return card_layout

    def _build_information_pages(
        self, log_page: QWidget, comm_page: QWidget, diag_page: QWidget,
    ) -> None:
        self.log = self._populate_info_page(
            log_page,
            "操作日志",
            "测试操作、结果与重要异常",
            copy_command=self._copy_log,
            clear_command=self._clear_log,
        )
        self.comm = self._populate_info_page(
            comm_page,
            "通信调试",
            "SESSION / SEQ / TX / RX / CRC 原始帧",
            copy_command=self._copy_comm,
            clear_command=self._clear_comm,
            highlight_comm=True,
        )
        self._diagnostics_text = self._populate_info_page(
            diag_page,
            "诊断信息",
            "运行状态快照，仅当前页面可见时刷新",
            copy_command=self._copy_diagnostics,
            extra_command=self.export_diagnostics,
            extra_text="导出诊断包",
        )

    def _populate_info_page(
        self,
        parent: QWidget,
        title: str,
        description: str,
        *,
        copy_command: Callable[[], None],
        clear_command: Callable[[], None] | None = None,
        extra_command: Callable[[], None] | None = None,
        extra_text: str = "",
        highlight_comm: bool = False,
    ) -> LineNumberPlainTextEdit:
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(6)

        header_card = QFrame(parent)
        header_card.setProperty("subtleCard", True)
        header = QHBoxLayout(header_card)
        header.setContentsMargins(10, 6, 10, 6)
        header.setSpacing(8)
        t_lbl = QLabel(title, header_card)
        t_lbl.setProperty("role", "section")
        d_lbl = QLabel(description, header_card)
        d_lbl.setProperty("role", "muted")
        header.addWidget(t_lbl)
        header.addWidget(d_lbl)
        header.addStretch(1)

        copy_btn = QtRoundedButton("复制", variant="secondary", width=68, height=28, command=copy_command, parent=header_card)
        header.addWidget(copy_btn)
        if clear_command is not None:
            clear_btn = QtRoundedButton("清空", variant="clear", width=68, height=28, command=clear_command, parent=header_card)
            header.addWidget(clear_btn)
        if extra_command is not None:
            extra_btn = QtRoundedButton(
                extra_text, variant="secondary", width=108, height=28, command=extra_command, parent=header_card,
            )
            header.addWidget(extra_btn)
        layout.addWidget(header_card)

        editor = LineNumberPlainTextEdit(
            parent,
            highlight_comm=highlight_comm,
            ui_font_family=self._ui_font_family,
            theme=self.current_theme,
        )
        layout.addWidget(editor, 1)
        return editor

    def _load_initial_values(self) -> None:
        s = self.app_settings
        self.product_id_edit.setText(s.product_id)
        self.batch_id_edit.setText(s.batch_id)

        mode = s.mode if s.mode in (self.MODE_SIMULATOR, self.MODE_SERIAL) else self.MODE_SERIAL
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentText(mode)
        self.mode_combo.blockSignals(False)

        self.port_combo.setCurrentText(s.port)
        self.baud_edit.setText(s.baud or "115200")

        self.limit_edit.setText(s.limit or "1000")
        self.out_start_edit.setText(s.out_start or "0")
        self.out_max_edit.setText(s.out_max or "10000")
        self.step_edit.setText(s.step or "5")

        axis = s.axis_mode if s.axis_mode in ("电流-电压", "电压-电流") else "电流-电压"
        self.axis_combo.blockSignals(True)
        self.axis_combo.setCurrentText(axis)
        self.axis_combo.blockSignals(False)

        self.standard_mode_button.setChecked(self._param_mode == self.PARAM_STANDARD)
        self.debug_mode_button.setChecked(self._param_mode == self.PARAM_DEBUG)

    # ---------------- 便捷状态读写 ----------------

    @property
    def current_mode(self) -> str:
        return self.mode_combo.currentText()

    @property
    def param_mode(self) -> str:
        return self._param_mode

    def set_param_mode(self, mode: str) -> None:
        if mode not in (self.PARAM_STANDARD, self.PARAM_DEBUG):
            return
        self._param_mode = mode
        self.standard_mode_button.setChecked(mode == self.PARAM_STANDARD)
        self.debug_mode_button.setChecked(mode == self.PARAM_DEBUG)
        self._on_param_mode_changed()

    @property
    def axis_mode(self) -> str:
        return self.axis_combo.currentText()

    @property
    def swap_axes(self) -> bool:
        return self.axis_combo.currentText() == "电流-电压"

    @swap_axes.setter
    def swap_axes(self, value: bool) -> None:
        self.axis_combo.setCurrentText("电流-电压" if value else "电压-电流")

    # ---------------- 页面切换 ----------------

    def show_page(self, name: str) -> None:
        page = self._pages.get(name)
        if page is None:
            return
        previous = self._current_page
        self._current_page = name
        self._page_stack.setCurrentWidget(page)
        for key, btn in self._page_buttons.items():
            btn.set_variant("nav_active" if key == name else "secondary")
        if previous == "home" and name != "home":
            self._cancel_pending_chart_draws()
        if name == "diagnostics":
            self._refresh_diagnostics_if_visible(force=True)
        elif name == "share":
            # 进入分享页默认选中最近一次本机归档记录，避免落在列表第一条旧数据
            self._refresh_share_page(select_record_id=self._latest_record_id)
        elif name == "home":
            self._schedule_digit_refresh()
            if self._chart_dirty:
                self.draw_chart()

    # ---------------- 模式与参数 ----------------

    def _on_mode_changed(self, _text: str | None = None) -> None:
        if self.backend is not None:
            self.disconnect_backend()
        self._update_mode_ui()

    def _on_axis_mode_selected(self, _text: str | None = None) -> None:
        self._schedule_draw(force=True)

    def _update_mode_ui(self) -> None:
        is_sim = self.current_mode == self.MODE_SIMULATOR
        if is_sim:
            self.sim_warn_label.setText("◆ 模拟调试 (无高压)")
        else:
            self.sim_warn_label.setText("")
            self._pending_sim_fault = None
        self.sim_warn_label.setVisible(is_sim)
        self.sim_console_button.setVisible(is_sim)
        if not self.backend:
            self._update_top_status_disconnected()
        self._last_button_state_signature = None
        self._refresh_button_states()

    def _on_param_mode_changed(self) -> None:
        if self._param_mode == self.PARAM_STANDARD:
            self.limit_edit.setText("1000")
            self.limit_edit.setEnabled(False)
        else:
            self.limit_edit.setEnabled(not self._params_locked())
        self._update_result_heading()
        self._refresh_button_states()

    def _update_result_heading(self) -> None:
        if self._param_mode == self.PARAM_STANDARD:
            self.result_heading_label.setText("U1mA 电压")
            self.result_v75_caption.setText("0.75U1mA")
            self.result_i75_caption.setText("漏电流 I75")
            return
        limit = self.limit_edit.text().strip() or "-"
        self.result_heading_label.setText(f"调试阈值 {limit} uA 对应电压")
        self.result_v75_caption.setText("75% 阈值电压")
        self.result_i75_caption.setText("75% 电压对应电流")

    def _params_locked(self) -> bool:
        if self._export_in_progress:
            return True
        if self._measurement_running:
            return True
        if self.coordinator is not None and self.coordinator.state in _PARAM_LOCK_STATES:
            return True
        return False

    def _refresh_button_states(self) -> None:
        coordinator = self.coordinator
        is_sim = self.current_mode == self.MODE_SIMULATOR
        connected = self.backend is not None and coordinator is not None
        locked = self._params_locked()
        testing = self._measurement_running or (
            coordinator is not None and coordinator.state in _ACTIVE_COORD_STATES
        )
        # 模拟器模式未连接时允许一键点击「开始模拟测试」（自动连接+握手+开始）
        if is_sim and not connected:
            can_start = not testing and not self._comm_lost and not self._export_in_progress
        else:
            can_start = connected and not testing and not self._comm_lost and not self._export_in_progress
            if coordinator is not None:
                can_start = can_start and coordinator.state in (VERIFIED_IDLE, POST_TEST_SAFE, FAULTED)
                if coordinator.state != FAULTED and not self._residual_allows_start(coordinator):
                    can_start = False

        conn_enabled = not connected
        disc_enabled = connected and not self._export_in_progress
        emergency_enabled = self.backend is not None
        exportable = (
            coordinator is not None
            and bool(coordinator.samples)
            and coordinator.result_state in _RESULT_DONE
        )
        export_enabled = exportable and not self._export_in_progress
        has_data = coordinator is not None and bool(coordinator.samples or coordinator.final_result)
        discard_enabled = has_data and not testing and not self._export_in_progress

        serial_editable = (not connected) and (not is_sim)
        start_text = "开始模拟测试" if (is_sim and not connected) else "开始测试"

        signature = (
            conn_enabled, disc_enabled, can_start, testing, emergency_enabled,
            export_enabled, discard_enabled, locked, self._param_mode, connected,
            is_sim, start_text,
        )
        if signature == self._last_button_state_signature:
            return
        self._last_button_state_signature = signature

        self.connect_button.setEnabled(conn_enabled)
        self.connect_button.setText("● 设备已连接" if connected else ("连接模拟器" if is_sim else "连接设备"))
        self.connect_button.set_variant("connected" if connected else "secondary")
        self.disconnect_button.setEnabled(disc_enabled)
        self.start_button.setText(start_text)
        self.start_button.setEnabled(can_start)
        self.stop_button.setEnabled(testing)
        self.global_emergency_button.setEnabled(emergency_enabled)
        self.disable_output_button.setEnabled(emergency_enabled)

        for idx, entry in enumerate(self._param_entries):
            if idx == 0 and self._param_mode == self.PARAM_STANDARD:
                entry.setEnabled(False)
            else:
                entry.setEnabled(not locked)

        self.port_combo.setEnabled(serial_editable)
        self.baud_edit.setEnabled(serial_editable)
        self.refresh_port_button.setEnabled(serial_editable)
        serial_tip = "模拟器模式无需物理串口" if is_sim else ""
        self.port_combo.setToolTip(serial_tip)
        self.baud_edit.setToolTip(serial_tip)
        self.refresh_port_button.setToolTip(serial_tip)
        self.export_csv_button.setEnabled(export_enabled)
        self.export_report_button.setEnabled(export_enabled)
        self.quick_share_button.setEnabled(export_enabled)
        self.discard_data_button.setEnabled(discard_enabled)

    @staticmethod
    def _residual_allows_start(coordinator: TestCoordinator) -> bool:
        if coordinator.state == VERIFIED_IDLE and coordinator._arm_token is not None:
            return True
        if coordinator.state == POST_TEST_SAFE:
            return coordinator.safety == "RESIDUAL_SAFE"
        return coordinator.safety == "RESIDUAL_SAFE"

    # ---------------- 连接与读线程 ----------------

    def refresh_ports(self) -> None:
        current = self.port_combo.currentText().strip()
        values = [port.device for port in list_serial_ports()]
        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        self.port_combo.addItems(values)
        if current:
            self.port_combo.setCurrentText(current)
        elif values:
            self.port_combo.setCurrentText(values[0])
        self.port_combo.blockSignals(False)

    def connect_backend(self, *, play_sound: bool = True) -> None:
        if self.backend is not None:
            return
        try:
            if self.current_mode == self.MODE_SERIAL:
                port = self.port_combo.currentText().strip()
                if not port:
                    raise BackendError("请选择串口")
                baud = int(self.baud_edit.text().strip())
                if baud <= 0:
                    raise ValueError("波特率必须大于 0")
                backend: BaseBackend = SerialBackend(port, baud)
            else:
                sim = SimulatorV3Backend()
                sim.simulate_delay = False
                backend = sim
            backend.open()
            self.backend = backend
        except Exception as exc:
            self.backend = None
            self._pending_start = False
            QMessageBox.critical(self, "连接失败", str(exc))
            return

        self._comm_lost = False
        self._drain_line_queue()
        self.coordinator = TestCoordinator(self.profile.default_config)
        self.coordinator.connect()
        self.coordinator.send_hello()
        self.events = []
        self._status_requested = False
        self._measurement_running = False
        self._last_round_ms = None
        self._chart_display_cleared = False
        self._cleared_sample_len = 0
        self._target_announced = False
        self._last_safety = None
        self._safe_sound_armed = False
        self._append_log(f"{self._timestamp()}  已连接,发送 HELLO 握手")
        self._send_pending_actions()

        self.reader_stop.clear()
        self.reader_thread = _ReaderThread(self._reader_loop)
        self.reader_thread.start()
        self.status_text = "已连接,握手中"
        if play_sound:
            self.sound.play("connect")
        self._persist_settings()
        self._refresh_button_states()

    def disconnect_backend(self, *, safe: bool = True) -> None:
        if self.backend is None and self.reader_thread is None:
            return
        if safe and isinstance(self.backend, SerialBackend):
            self._run_safe_shutdown(blocking=True)

        self.reader_stop.set()
        if self.reader_thread is not None:
            self.reader_thread.wait(1000)
            if self.reader_thread.isRunning():
                self._append_log(f"{self._timestamp()}  WARNING,读线程未在超时内退出")
            self.reader_thread = None
        with self.backend_io_lock:
            if self.backend is not None:
                try:
                    self.backend.close()
                finally:
                    self.backend = None
        self._drain_line_queue()
        if self.coordinator is not None:
            self.coordinator.disconnect()
            self.coordinator = None
        self._measurement_running = False
        self._pending_start = False
        self._safe_sound_armed = False
        self._comm_lost = False
        self.status_text = "已断开"
        self._last_status_ui_signature = None
        self._refresh_button_states()
        self._update_status_ui()

    def _drain_line_queue(self) -> None:
        while True:
            try:
                self.lines.get_nowait()
            except queue.Empty:
                break

    def _reader_loop(self) -> None:
        while not self.reader_stop.is_set():
            line: str | None = None
            with self.backend_io_lock:
                if self.backend is None:
                    break
                try:
                    line = self.backend.readline()
                except Exception as exc:
                    self.lines.put(f"ERR,CODE=BAD_FRAME,MSG={exc}")
                    self._lines_available.emit()
                    break
                if line:
                    self.lines.put(line)
                    self._lines_available.emit()
                    continue
            self.reader_stop.wait(self.READER_IDLE_WAIT_SECONDS)
        if not self.reader_stop.is_set():
            self.lines.put("__COMM_LOST__")
            self._lines_available.emit()

    def _on_lines_available(self) -> None:
        if self._closed or not self._tick_timer.isActive():
            return
        # 有新帧到达时尽快调度消费，同时仍受主循环节流保护
        if self._tick_timer.remainingTime() > 5:
            QTimer.singleShot(1, self._tick_once_if_open)

    def _tick_once_if_open(self) -> None:
        if not self._closed:
            self._tick()

    # ---------------- 测试操作 ----------------

    def start_test(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or self.backend is None:
            if self.current_mode == self.MODE_SIMULATOR:
                self._append_log(f"{self._timestamp()}  > 模拟器模式:自动连接,握手完成后自动开始测试")
                self.connect_backend(play_sound=False)
                self._pending_start = True
                return
            QMessageBox.warning(self, "未连接", "请先连接设备")
            return
        if coordinator.state == VERIFIED_IDLE and coordinator._arm_token is not None:
            self._do_start(coordinator)
            return
        if coordinator.state in (POST_TEST_SAFE, FAULTED):
            # 模拟器故障态若未手动武装下一次故障，直接干净重连复位以防 BOOT_ID/残压锁死
            if (
                coordinator.state == FAULTED
                and isinstance(self.backend, SimulatorV3Backend)
                and self.backend.fault is None
            ):
                self._reset_run_display()
                self._append_log(f"{self._timestamp()}  > 模拟器故障恢复:重新连接并自动开始新一轮测试")
                self.disconnect_backend(safe=False)
                self.connect_backend(play_sound=False)
                self._pending_start = True
                return
            self.sound.play("start")
            self._start_sound_armed = True
            self._reset_run_display()
            self._status_requested = False
            coordinator.request_new_test()
            self._pending_start = True
            self._append_log(f"{self._timestamp()}  > 新一轮测试:重新握手({coordinator.state})")
            self._send_pending_actions()
            self._refresh_button_states()
            return
        if self.current_mode == self.MODE_SIMULATOR:
            self._append_log(f"{self._timestamp()}  > 模拟器模式:等待握手完成,将自动开始测试")
            self._pending_start = True
            return
        QMessageBox.warning(
            self, "未就绪",
            f"当前状态 {_STATE_DISPLAY.get(coordinator.state, coordinator.state)},需要先完成握手",
        )

    def _reset_run_display(self) -> None:
        self._chart_display_cleared = True
        self._cleared_sample_len = 0
        self._last_round_ms = None
        self._target_announced = False
        self.u1ma_label.setText("-")
        self.v75_label.setText("-")
        self.i75_label.setText("-")
        self.result_status_label.setText(_RESULT_DISPLAY.get("NOT_STARTED", "未开始"))
        self.out_label.setText("-")
        self.seq_label.setText("-")
        self._live_v_text = "-"
        self._live_i_text = "-"
        self.round_ms_label.setText("-")
        self.v_big_label.setText("—")
        self.i_big_label.setText("—")
        self.i_hint_label.setText("")
        self._schedule_draw(force=True)

    def _do_start(self, coordinator: TestCoordinator) -> None:
        ok, message = self._preflight_check(coordinator)
        if not ok:
            self._show_structured_error("测试前自检未通过", message)
            return
        try:
            limit = Decimal("1000") if self._param_mode == self.PARAM_STANDARD else Decimal(self.limit_edit.text().strip())
            out_start = int(self.out_start_edit.text().strip())
            out_max = int(self.out_max_edit.text().strip())
            step = int(self.step_edit.text().strip())
        except (ValueError, InvalidOperation):
            QMessageBox.critical(self, "参数错误", "参数必须是数字")
            return
        if not (limit > 0 and 0 <= out_start <= out_max and step > 0):
            QMessageBox.critical(self, "参数错误", "参数不合法:limit>0 且 0<=out_start<=out_max 且 step>0")
            return
        if limit != 1000 and self._param_mode == self.PARAM_DEBUG:
            self._append_log(f"{self._timestamp()}  INFO,调试模式自定义阈值 LIMIT={limit} µA（结果按实际阈值标注）")

        coordinator.config = replace(
            coordinator.config,
            limit=limit, out_start=out_start, out_max=out_max, step=step, step_max=step,
        )
        if (
            self._pending_sim_fault
            and self._pending_sim_fault not in ("missing_target_confirm", "hv_feedback_fail")
            and isinstance(self.backend, SimulatorV3Backend)
        ):
            fault_name = self._pending_sim_fault
            self._pending_sim_fault = None
            self.backend.set_fault(fault_name)
            self._append_log(f"{self._timestamp()}  WARNING,模拟器演练注入故障: {fault_name}")
        self._reset_run_display()
        self.events = []
        assert coordinator._arm_token is not None
        coordinator.request_start(coordinator._arm_token)
        self._measurement_running = True
        self._test_started_ns = time.monotonic_ns()
        self._test_elapsed_s = None
        self._safe_sound_armed = True
        self._chart_display_cleared = False
        self._cleared_sample_len = 0
        self._target_announced = False
        self._record_event(
            "USER",
            action="START",
            limit=str(limit),
            product_id=self.product_id_edit.text(),
            batch_id=self.batch_id_edit.text(),
        )
        self._append_log(
            f"{self._timestamp()}  开始测试"
            f" 产品={self.product_id_edit.text() or '-'} 批次={self.batch_id_edit.text() or '-'}"
        )
        if self._start_sound_armed:
            self._start_sound_armed = False
        else:
            self.sound.play("start")
        self._persist_settings()
        self._send_pending_actions()
        self._refresh_button_states()

    def _preflight_check(self, coordinator: TestCoordinator) -> tuple[bool, str]:
        if self.backend is None:
            return False, (
                "发生什么：设备未连接\n"
                "软件做了什么：已阻止开始测试\n"
                "建议检查：1. USB 连接 2. 选择正确模式 3. 点击连接设备"
            )
        if self._comm_lost:
            return False, (
                "发生什么：通信已中断\n"
                "软件做了什么：禁止升压并保持紧急关断可用\n"
                "建议检查：1. USB 线 2. MCU 电源 3. 重新连接"
            )
        if isinstance(self.backend, SerialBackend) and self.profile.simulation_only:
            return False, (
                "发生什么：当前只有模拟器 Profile，尚无获批的真实硬件 Profile\n"
                "软件做了什么：允许连接诊断，但禁止发送 START/升压\n"
                "建议检查：完成低压台架验证并加载 LOW_VOLTAGE_ONLY 或正式批准 Profile"
            )
        if coordinator.state != VERIFIED_IDLE or coordinator._arm_token is None:
            return False, (
                f"发生什么：设备未就绪(状态 {_STATE_DISPLAY.get(coordinator.state, coordinator.state)})\n"
                "软件做了什么：等待 HELLO/STATUS 完成\n"
                "建议检查：1. 协议版本 2. Profile 匹配 3. 残压 STATUS"
            )
        if not self._residual_allows_start(coordinator):
            return False, (
                "发生什么：残压尚未确认安全\n"
                "软件做了什么：禁止开始新测试\n"
                "建议检查：1. 等待放电完成 2. 确认门盖/接地 3. 查看 HV 状态"
            )
        try:
            limit = Decimal("1000") if self._param_mode == self.PARAM_STANDARD else Decimal(self.limit_edit.text().strip())
            out_start = int(self.out_start_edit.text().strip())
            out_max = int(self.out_max_edit.text().strip())
            step = int(self.step_edit.text().strip())
        except (ValueError, InvalidOperation):
            return False, (
                "发生什么：测试参数不是合法数字\n"
                "软件做了什么：已阻止开始\n"
                "建议检查：在左侧参数区检查 LIMIT/OUT/STEP"
            )
        if not (
            Decimal("0") < limit <= Decimal("100000")
            and 0 <= out_start <= out_max <= 0xFFFFFFFF
            and 0 < step <= 0xFFFFFFFF
        ):
            return False, (
                "发生什么：测试参数不合法\n"
                "软件做了什么：已阻止开始\n"
                "建议检查：limit>0 且 0<=out_start<=out_max 且 step>0"
            )
        return True, ""

    def _show_structured_error(self, title: str, body: str) -> None:
        self.sound.play("warning")
        QMessageBox.critical(self, title, body)
        self._append_log(f"{self._timestamp()}  ERROR,{title}: {body.replace(chr(10), ' | ')}")

    def stop_test(self) -> None:
        if self.coordinator is None:
            return
        self.coordinator.request_stop()
        self._append_log(f"{self._timestamp()}  手动停止请求已发送")
        self._send_pending_actions()

    def disable_output(self) -> None:
        if self.coordinator is None or self.backend is None:
            QMessageBox.warning(self, "未连接", "请先连接设备")
            return
        self.coordinator.request_disable_output()
        self._safe_sound_armed = True
        self._append_log(f"{self._timestamp()}  紧急关断(DISABLE_OUTPUT)已发送")
        self.sound.play("hv_off", urgent=True)
        self._send_pending_actions()

    def clear_chart_display(self) -> None:
        """清除区域 1 实时显示与曲线；保留右侧最终结果与采样数据。"""
        self._chart_display_cleared = True
        coordinator = self.coordinator
        self._cleared_sample_len = len(coordinator.samples) if coordinator is not None else 0
        self.out_label.setText("-")
        self.seq_label.setText("-")
        self._live_v_text = "-"
        self._live_i_text = "-"
        self.round_ms_label.setText("-")
        self.v_big_label.setText("—")
        self.i_big_label.setText("—")
        self.i_hint_label.setText("")
        self._last_round_ms = None
        self._append_log(
            f"{self._timestamp()}  > 实时显示与曲线已清除(最终结果 U1mA/I75 保留)"
        )
        self._schedule_draw(force=True)

    def clear_chart(self) -> None:
        self.clear_chart_display()

    def discard_test_data(self) -> None:
        if self._export_in_progress:
            QMessageBox.warning(self, "导出进行中", "请等待 Excel/报告导出完成后再丢弃数据")
            return
        coordinator = self.coordinator
        if coordinator is not None and coordinator.state in _ACTIVE_COORD_STATES:
            QMessageBox.warning(self, "测试进行中", "请先停止测试并完成安全关断，再丢弃数据")
            return
        if coordinator is None or (not coordinator.samples and coordinator.final_result is None):
            QMessageBox.information(self, "无数据", "当前没有可丢弃的测试数据")
            return
        reply = QMessageBox.question(
            self,
            "确认丢弃",
            "将删除当前采样数据与测试结果,此操作不可恢复。\n确定继续?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        coordinator.samples.clear()
        coordinator.final_result = None
        coordinator.result_state = "NOT_STARTED"
        self._chart_display_cleared = False
        self.out_label.setText("-")
        self.seq_label.setText("-")
        self._live_v_text = "-"
        self._live_i_text = "-"
        self.round_ms_label.setText("-")
        self.u1ma_label.setText("-")
        self.v75_label.setText("-")
        self.i75_label.setText("-")
        self.v_big_label.setText("—")
        self.i_big_label.setText("—")
        self.i_hint_label.setText("")
        self.result_status_label.setText("-")
        self._append_log(f"{self._timestamp()}  > 当前测试数据已丢弃")
        self._refresh_button_states()
        self._schedule_draw(force=True)

    # ---------------- 导出 Excel / 报告 / 诊断包 ----------------

    def _export_context(self) -> ExportContext:
        return ExportContext(
            product_id=self.product_id_edit.text().strip(),
            batch_id=self.batch_id_edit.text().strip(),
            mode=self.current_mode,
            port=self.port_combo.currentText().strip(),
            baud=self.baud_edit.text().strip(),
            parameter_mode=self._param_mode,
            profile_id=self.profile.profile_id,
            exported_at=self._local_export_time(),
            events=tuple(dict(event) for event in self.events),
            operation_log=self.log.toPlainText().strip(),
            communication_log=self.comm.toPlainText().strip(),
            axis_mode=self.axis_mode,
            device_code=(self.app_settings.server.device_code or "").strip(),
            time_source=global_clock.status().label_short(),
        )

    def export_excel(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or not coordinator.samples:
            QMessageBox.information(self, "无数据", "当前没有可导出的采样数据")
            return
        if self._export_in_progress:
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        standard_run = (
            self.param_mode == "标准测试"
            and str(getattr(coordinator.config, "limit", "")) == "1000"
        )
        data_prefix = "U1mA测试数据" if standard_run else f"调试阈值{coordinator.config.limit}uA测试数据"
        stem = safe_export_stem(
            data_prefix, self.product_id_edit.text(), self.batch_id_edit.text(), stamp,
            fallback=f"{data_prefix}_{stamp}",
        )
        default_path = str(desktop_directory() / f"{stem}.xlsx")
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "导出 Excel",
            default_path,
            "Excel 工作簿 (*.xlsx);;All files (*.*)",
        )
        if not path:
            return
        try:
            prepare_excel_backend()
        except Exception as exc:
            self._append_log(f"{self._timestamp()}  EXPORT_ERROR {exc}")
            QMessageBox.critical(self, "导出失败", f"Excel 组件加载失败:\n{exc}")
            return

        self._export_in_progress = True
        self._show_export_progress()
        self._last_button_state_signature = None
        self._refresh_button_states()
        context = self._export_context()

        def _worker() -> None:
            try:
                save_excel_workbook(
                    Path(path),
                    coordinator,
                    context,
                    progress=lambda percent, text: self._push_export_event("progress", percent, text),
                )
            except Exception as exc:
                self._push_export_event("error", str(path), str(exc))
            else:
                self._push_export_event("done", str(path), "")

        self._export_thread = threading.Thread(
            target=_worker, name="u1ma-excel-export", daemon=True,
        )
        self._export_thread.start()
        self._append_log(f"{self._timestamp()}  EXCEL_EXPORT_STARTED {path}")

    def _push_export_event(self, kind: str, value: object, detail: str) -> None:
        self._export_results.put((kind, value, detail))
        self._export_event_available.emit()

    def _show_export_progress(self) -> None:
        self._export_progress_hide_timer.stop()
        self.export_progress_bar.setValue(0)
        self.export_progress_label.setText("正在准备 Excel · 0%")
        self._export_slot.setCurrentIndex(1)

    def _hide_export_progress(self) -> None:
        if not self._export_in_progress:
            self._export_slot.setCurrentIndex(0)

    def _process_export_results(self) -> None:
        while True:
            try:
                kind, value, detail = self._export_results.get_nowait()
            except queue.Empty:
                return
            if kind == "progress":
                percent = max(0, min(100, int(value)))
                self.export_progress_bar.setValue(percent)
                self.export_progress_label.setText(f"{detail} · {percent}%")
                continue

            self._export_in_progress = False
            self._export_thread = None
            self._last_button_state_signature = None
            self._refresh_button_states()
            if kind == "done":
                self.export_progress_bar.setValue(100)
                self.export_progress_label.setText("Excel 导出完成 · 100%")
                self._append_log(f"{self._timestamp()}  EXCEL_EXPORTED {value}")
            else:
                self.export_progress_label.setText("Excel 导出失败")
                self._append_log(f"{self._timestamp()}  EXPORT_ERROR {detail}")
                QMessageBox.critical(self, "导出失败", f"Excel 导出失败:\n{detail}")
            self._export_progress_hide_timer.start(900)

    def export_csv(self) -> None:
        """兼容快捷调用；V3.1 统一导出 Excel。"""
        self.export_excel()

    def export_report(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or not coordinator.samples:
            QMessageBox.information(self, "无数据", "当前没有可导出的采样数据")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = safe_export_stem(
            "U1mA测试报告", self.product_id_edit.text(), self.batch_id_edit.text(), stamp,
            fallback=f"U1mA测试报告_{stamp}",
        )
        default_path = str(desktop_directory() / f"{stem}.html")
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "导出报告",
            default_path,
            "HTML (*.html);;All files (*.*)",
        )
        if not path:
            return
        try:
            Path(path).write_text(self._build_report_html(coordinator), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", f"测试报告导出失败:\n{exc}")
            self._append_log(f"{self._timestamp()}  REPORT_EXPORT_ERROR {exc}")
            return
        self._append_log(f"{self._timestamp()}  REPORT_EXPORTED {path}")

    def _build_report_html(self, coordinator: TestCoordinator) -> str:
        return render_report_html(coordinator, self._export_context())

    def export_diagnostics(self) -> None:
        default_path = str(
            self.paths.export_dir / f"u1ma_diag_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        )
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "导出诊断包",
            default_path,
            "ZIP (*.zip);;All files (*.*)",
        )
        if not path:
            return
        coordinator = self.coordinator
        extra = {
            "mode": self.current_mode,
            "product_id": self.product_id_edit.text(),
            "batch_id": self.batch_id_edit.text(),
            "coord_state": coordinator.state if coordinator else None,
            "safety": coordinator.safety if coordinator else None,
            "result": coordinator.result_state if coordinator else None,
            "version": version_dict(),
        }
        out = export_diagnostics_bundle(
            path,
            paths=self.paths,
            extra=extra,
            recent_log_text=self.log.toPlainText(),
            recent_comm_text=self.comm.toPlainText(),
            last_error=(coordinator.last_error if coordinator else "") or "",
        )
        self._append_log(f"{self._timestamp()}  DIAG_EXPORTED {out}")
        QMessageBox.information(self, "诊断包", f"已导出:\n{out}")

    @staticmethod
    def _local_export_time() -> datetime:
        return global_clock.now_local()

    # ---------------- 主循环与协议调度 ----------------

    def _tick(self) -> None:
        if self._closed:
            return
        self._process_export_results()
        self._process_lines()
        self._send_pending_actions()
        if self.coordinator is not None:
            self.coordinator.poll()
            self._auto_handshake()
            self._auto_start_when_ready()
            self._auto_step()
            self._check_done()
        self._update_status_ui()

    def _process_lines(self) -> None:
        handled = 0
        coordinator = self.coordinator
        while handled < self.MAX_LINES_PER_TICK:
            try:
                line = self.lines.get_nowait()
            except queue.Empty:
                break
            handled += 1
            if line == "__COMM_LOST__":
                self._on_comm_lost()
                continue
            self._record_event("RX", line=line)
            self._append_comm(f"RX << {line}")
            if (
                line.startswith("DATA,")
                and coordinator is not None
                and coordinator.state == WAITING_DATA
                and self._round_start_ns is not None
            ):
                self._last_round_ms = (time.monotonic_ns() - self._round_start_ns) / 1_000_000
            if coordinator is not None:
                coordinator.on_line(line)
            if line.startswith("DATA,"):
                self._data_log_counter += 1
                if "STOP=TARGET_REACHED" in line or self._data_log_counter % self.DATA_LOG_INTERVAL == 0:
                    self._append_log(f"{self._timestamp()}  < {redact_sensitive_frame(line)}")

    def _on_comm_lost(self) -> None:
        p = self._palette()
        self._comm_lost = True
        self.status_text = "通信中断"
        self._top_conn_label.setText("● 通信异常")
        self._top_conn_label.setStyleSheet(f"color: {p['err']}; font-weight: bold; font-size: 9.5pt;")
        self.top_safety_text = "● 无法确认高压输出状态"
        self._top_test_label.setText("● 通信中断")
        self._top_test_label.setStyleSheet(f"color: {p['err']}; font-weight: bold; font-size: 9.5pt;")
        self._append_log(
            f"{self._timestamp()}  ⚠ 通信中断,无法确认高压输出状态,请按设备急停/硬件断电流程处理"
        )
        if self.coordinator is not None:
            self.coordinator._fault("COMM_LOST")
            self._send_pending_actions()
        self._refresh_button_states()

    def _send_pending_actions(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or self.backend is None:
            return
        for command in coordinator.take_actions():
            self._record_event("TX", line=command)
            self._append_comm(f"TX >> {command}")
            if command.startswith("SET,"):
                self._round_start_ns = time.monotonic_ns()
            try:
                with self.backend_io_lock:
                    if self.backend is None:
                        return
                    self.backend.send(command)
            except Exception as exc:
                self._append_log(f"{self._timestamp()}  SEND_ERROR {exc}")
                coordinator.request_stop()

    def _auto_handshake(self) -> None:
        coordinator = self.coordinator
        if coordinator is None:
            return
        if coordinator.state == VERIFIED_IDLE and not self._status_requested:
            coordinator.send_status_query()
            self._status_requested = True
            self._send_pending_actions()
            self._append_log(f"{self._timestamp()}  设备握手成功,STATUS 查询已发送")

    def _auto_start_when_ready(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or not self._pending_start:
            return
        if coordinator.state == VERIFIED_IDLE and coordinator._arm_token is not None:
            self._pending_start = False
            self._do_start(coordinator)

    def _auto_step(self) -> None:
        coordinator = self.coordinator
        if coordinator is None:
            return
        if self._measurement_running and coordinator.state == READY_TO_SEND:
            if (
                self._pending_sim_fault in ("missing_target_confirm", "hv_feedback_fail")
                and isinstance(self.backend, SimulatorV3Backend)
            ):
                next_out = (
                    coordinator.config.out_start
                    if coordinator._expected_seq == 1
                    else coordinator._out + coordinator.config.step
                )
                est_v = next_out * SimulatorV3Backend.VOLTAGE_PER_OUTPUT
                est_i = SimulatorV3Backend._simulate_current(est_v)
                if est_i >= float(coordinator.config.limit):
                    fault_name = self._pending_sim_fault
                    self._pending_sim_fault = None
                    self.backend.set_fault(fault_name)
                    self._append_log(f"{self._timestamp()}  WARNING,模拟器演练在达标帧注入故障: {fault_name}")
            coordinator.send_next_set()
            self._send_pending_actions()

    def _check_done(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or not self._measurement_running:
            return
        if coordinator.result_state in _RESULT_DONE:
            self._measurement_running = False
            if self._test_started_ns is not None:
                self._test_elapsed_s = max(
                    0.0, (time.monotonic_ns() - self._test_started_ns) / 1_000_000_000
                )
            if coordinator.result_state == VALID_COMPLETE and coordinator.final_result is not None:
                result = coordinator.final_result
                self.u1ma_label.setText(f"{result.u1ma_v:.2f}" if result.u1ma_v is not None else "-")
                self.v75_label.setText(f"{result.v75_v:.2f}" if result.v75_v is not None else "-")
                self.i75_label.setText(f"{result.i75_ua:.2f}" if result.i75_ua is not None else "-")
                if self._is_standard_run(coordinator):
                    self.status_text = "测试完成:有效 U1mA"
                    result_name = "U1mA"
                else:
                    self.status_text = f"调试阈值 {coordinator.config.limit} uA 测试完成"
                    result_name = f"阈值 {coordinator.config.limit} uA 对应电压"
                self._append_log(
                    f"{self._timestamp()}  {result_name} = {self.u1ma_label.text()} V,测试完成"
                )
                self._target_announced = True
            elif coordinator.result_state == MANUAL_TERMINATED:
                self.status_text = "已手动停止"
                self._append_log(f"{self._timestamp()}  测试已手动停止")
            else:
                self.status_text = f"测试无效:{coordinator.last_error or 'FAULT'}"
                self._append_log(
                    f"{self._timestamp()}  测试无效:{coordinator.last_error or 'FAULT'} | "
                    "软件已停止升压并进入安全确认;请检查 USB/MCU/波特率/控制板"
                )
                self.sound.start_fault_alarm()
            self._record_event("RESULT", state=coordinator.result_state)
            self._archive_completed_run(coordinator)
            self._refresh_button_states()

    # ---------------- 状态与仪表刷新 ----------------

    def _update_status_ui(self) -> None:
        coordinator = self.coordinator
        signature = self._status_ui_signature(coordinator)
        if signature == self._last_status_ui_signature:
            self._refresh_diagnostics_if_visible()
            return
        self._last_status_ui_signature = signature

        if coordinator is None:
            self._update_top_status_disconnected()
            self._update_summary_slots(None)
            self.subheader_label.setText(f"{self.current_mode} | 未连接")
            self.hv_banner_text = "HV：状态未知"
            self._hv_banner_label.setText(self.hv_banner_text)
            self._hv_banner_label.setStyleSheet(
                f"color: {self._palette()['warn']}; font-weight: bold; font-size: 9pt;"
            )
            self._set_phase_index(0)
            self.phase_status_text = "当前状态：待机 | 残余电压：未知"
            self._update_readiness_card(None)
            self._update_run_safety_card(None)
            self._refresh_button_states()
            self._schedule_digit_refresh()
            self._schedule_draw()
            self._refresh_diagnostics_if_visible()
            return

        self.coord_state_text = coordinator.state
        if self._pending_start and not self._measurement_running:
            has_display_data = False
            self.u1ma_label.setText("-")
            self.v75_label.setText("-")
            self.i75_label.setText("-")
        else:
            has_display_data = bool(coordinator.samples) or self._measurement_running
        result_key = coordinator.result_state if has_display_data else "NOT_STARTED"
        self.result_status_label.setText(_RESULT_DISPLAY.get(result_key, result_key))
        safety_text = _SAFETY_DISPLAY.get(coordinator.safety, coordinator.safety)
        self.safety_status_label.setText(f"● {safety_text}")

        if self._chart_display_cleared:
            if len(coordinator.samples) > self._cleared_sample_len and self.live_checkbox.isChecked():
                self._chart_display_cleared = False
                self._cleared_sample_len = 0

        live_ok = self.live_checkbox.isChecked() and not self._chart_display_cleared
        if live_ok and coordinator.samples:
            sample = coordinator.samples[-1]
            self.out_label.setText(str(sample.out))
            self.seq_label.setText(str(sample.seq))
            self._live_v_text = f"{float(sample.voltage_v):.2f}"
            self._i_status = getattr(sample, "i_status", "OK") or "OK"
            self._live_i_text = self._format_current_display(
                sample.current_ua, self._i_status, getattr(sample, "i_bound_ua", None)
            )
        if live_ok and self._last_round_ms is not None:
            self.round_ms_label.setText(f"{self._last_round_ms:.1f}")

        counter = coordinator.counters
        total_errors = (
            counter.timeout_count + counter.crc_error_count + counter.format_error_count
            + counter.session_mismatch_count + counter.seq_mismatch_count
            + counter.out_mismatch_count + counter.late_frame_count
        )
        if total_errors == 0:
            self.counters_text = f"通信正常\n发送 {counter.send_count}  接收 {counter.recv_count}\n0 个错误"
        else:
            self.counters_text = (
                f"发送 {counter.send_count}  接收 {counter.recv_count}\n"
                f"超时 {counter.timeout_count}  CRC {counter.crc_error_count}  格式 {counter.format_error_count}\n"
                f"SESSION {counter.session_mismatch_count}  SEQ {counter.seq_mismatch_count}  "
                f"OUT {counter.out_mismatch_count}  迟到 {counter.late_frame_count}"
            )

        session = coordinator._session or "-"
        if session != "-" and len(session) > self.FOOTER_SESSION_MAX:
            session = session[: self.FOOTER_SESSION_MAX - 1] + "…"
        device = coordinator._device or self.profile.profile_id
        firmware = coordinator._firmware or "-"
        self.footer_text = (
            f"V{SOFTWARE_VERSION}  |  协议 {PROTOCOL_VERSION}  |  设备 {device}  |  "
            f"Firmware {firmware}  |  SESSION {session}  |  采样 {len(coordinator.samples)} 点  |  "
            f"通信延迟 {self.round_ms_label.text()} ms"
        )
        self._update_summary_slots(coordinator)

        port = self.port_combo.currentText().strip() or "-"
        baud = self.baud_edit.text().strip() or "-"
        mode = self.current_mode
        self.subheader_label.setText(
            f"{port if mode == self.MODE_SERIAL else '模拟器'} | {baud} | "
            f"MCU {firmware} | 模式：{mode}"
        )

        self._update_top_status(coordinator)
        self._update_hv_banner(coordinator.safety)
        self._update_phase_ui(coordinator)
        self._update_readiness_card(coordinator)
        self._update_run_safety_card(coordinator)
        self._handle_safety_sounds(coordinator.safety)
        self._refresh_button_states()
        self._schedule_digit_refresh()
        self._schedule_draw()
        self._refresh_diagnostics_if_visible()

    def _status_ui_signature(self, coordinator: TestCoordinator | None) -> tuple:
        common = (
            self.current_mode, self._param_mode, self.port_combo.currentText(),
            self.baud_edit.text(), self.live_checkbox.isChecked(), self._chart_display_cleared,
            self._pending_start, self._measurement_running, self._comm_lost,
            self._last_round_ms,
        )
        if coordinator is None:
            return (None,) + common
        sample = coordinator.samples[-1] if coordinator.samples else None
        sample_signature = None if sample is None else (
            sample.seq, sample.out, sample.sample_id, str(sample.voltage_v),
            str(sample.current_ua), sample.v_status, sample.i_status,
            str(getattr(sample, "i_bound_ua", "")), sample.stop,
        )
        counter_signature = tuple(
            (name, value) for name, value in vars(coordinator.counters).items()
        )
        final = coordinator.final_result
        final_signature = None if final is None else (
            str(final.u1ma_v), str(final.v75_v), str(final.i75_ua), final.stop_reason,
        )
        return (
            coordinator.state, coordinator.result_state, coordinator.safety,
            coordinator.last_error, coordinator._session, coordinator._device,
            coordinator._firmware, len(coordinator.samples), sample_signature,
            counter_signature, final_signature,
        ) + common

    @staticmethod
    def _compact_summary_value(value: object, max_chars: int) -> str:
        text = str(value or "-")
        if len(text) <= max_chars:
            return text
        return text[: max(1, max_chars - 1)] + "…"

    def _update_summary_slots(self, coordinator: TestCoordinator | None) -> None:
        if coordinator is None:
            values = {
                "version": f"V{SOFTWARE_VERSION}",
                "protocol": f"协议 {PROTOCOL_VERSION}",
                "device": "设备 —",
                "firmware": "Firmware —",
                "session": "SESSION —",
                "samples": "采样 0 点",
                "latency": "延迟 — ms",
            }
        else:
            device = self._compact_summary_value(coordinator._device or self.profile.profile_id, 10)
            firmware = self._compact_summary_value(coordinator._firmware or "-", 9)
            session = self._compact_summary_value(coordinator._session or "-", 11)
            latency = "—" if self._last_round_ms is None else f"{self._last_round_ms:.1f}"
            values = {
                "version": f"V{SOFTWARE_VERSION}",
                "protocol": f"协议 {PROTOCOL_VERSION}",
                "device": f"设备 {device}",
                "firmware": f"Firmware {firmware}",
                "session": f"SESSION {session}",
                "samples": f"采样 {len(coordinator.samples)} 点",
                "latency": f"延迟 {latency} ms",
            }
        for key, text in values.items():
            lbl = self._summary_labels[key]
            if lbl.text() != text:
                lbl.setText(text)

    def _card_color(self, tone: str) -> str:
        p = self._palette()
        return str({
            "ok": p["ok"],
            "warn": p["warn"],
            "err": p["err"],
            "muted": p["text_muted"],
        }.get(tone, p["text_primary"]))

    def _set_card_value(self, labels: dict[str, QLabel], key: str, text: str, tone: str) -> None:
        lbl = labels[key]
        if lbl.text() != text:
            lbl.setText(text)
        color = self._card_color(tone)
        style = f"color: {color}; font-weight: bold; font-size: 8.5pt;"
        if lbl.styleSheet() != style:
            lbl.setStyleSheet(style)

    def _display_parameters_valid(self) -> bool:
        try:
            limit = Decimal("1000") if self._param_mode == self.PARAM_STANDARD else Decimal(self.limit_edit.text().strip())
            out_start = int(self.out_start_edit.text().strip())
            out_max = int(self.out_max_edit.text().strip())
            step = int(self.step_edit.text().strip())
        except (ValueError, InvalidOperation):
            return False
        return limit > 0 and 0 <= out_start <= out_max and step > 0

    def _update_readiness_card(self, coordinator: TestCoordinator | None) -> None:
        connected = self.backend is not None and coordinator is not None
        self._set_card_value(
            self._readiness_value_labels, "device",
            "已连接" if connected else "未连接", "ok" if connected else "err",
        )
        verified = bool(
            coordinator is not None and coordinator._device
            and coordinator.state not in ("DISCONNECTED", "CONNECTED_UNVERIFIED", HANDSHAKING)
        )
        self._set_card_value(
            self._readiness_value_labels, "protocol",
            f"{PROTOCOL_VERSION} 已验证" if verified else "未验证",
            "ok" if verified else "err",
        )
        params_ok = self._display_parameters_valid()
        debug = self._param_mode == self.PARAM_DEBUG
        self._set_card_value(
            self._readiness_value_labels, "parameters",
            f"{'有效' if params_ok else '无效'} / {self._param_mode}",
            "err" if not params_ok else ("warn" if debug else "ok"),
        )
        safety = "UNKNOWN" if coordinator is None else coordinator.safety
        hv_text, hv_tone = {
            "RESIDUAL_SAFE": ("已关闭", "ok"),
            "HV_DISABLE_CONFIRMED": ("已关闭", "ok"),
            "OUTPUT_ENABLED": ("输出中", "err"),
            "DISABLE_COMMANDED": ("正在关闭", "warn"),
            "DISCHARGING": ("放电中", "warn"),
        }.get(safety, ("状态未知", "err"))
        residual_text, residual_tone = {
            "RESIDUAL_SAFE": ("安全", "ok"),
            "DISCHARGING": ("监测中", "warn"),
            "HV_DISABLE_CONFIRMED": ("监测中", "warn"),
            "DISABLE_COMMANDED": ("监测中", "warn"),
            "OUTPUT_ENABLED": ("仍危险", "err"),
        }.get(safety, ("未知", "err"))
        self._set_card_value(
            self._readiness_value_labels, "safety",
            f"{hv_text} / {residual_text}",
            "err" if "err" in (hv_tone, residual_tone)
            else ("warn" if "warn" in (hv_tone, residual_tone) else "ok"),
        )

    def _update_run_safety_card(self, coordinator: TestCoordinator | None) -> None:
        if coordinator is None:
            defaults = {
                "stage_samples": ("待机 / 0 点", "muted"),
                "timing": ("- / -", "muted"),
                "session": ("-", "muted"),
                "stop": ("-", "muted"),
                "shutdown": ("输出未知 / 反馈未知", "err"),
                "residual_comm": ("未提供 / 未连接", "err"),
            }
            for key, (text, tone) in defaults.items():
                self._set_card_value(self._run_value_labels, key, text, tone)
            self._set_residual_conclusion(False)
            return

        final = coordinator.final_result
        last = coordinator.samples[-1] if coordinator.samples else None
        session = coordinator._session or "-"
        if len(session) > 14:
            session = session[:13] + "…"
        if self._test_elapsed_s is not None:
            elapsed = self._test_elapsed_s
        elif self._test_started_ns is not None:
            elapsed = max(0.0, (time.monotonic_ns() - self._test_started_ns) / 1_000_000_000)
        else:
            elapsed = None
        stop_reason = "-" if final is None or not final.stop_reason else final.stop_reason
        total_errors = sum((
            coordinator.counters.timeout_count, coordinator.counters.crc_error_count,
            coordinator.counters.format_error_count, coordinator.counters.session_mismatch_count,
            coordinator.counters.seq_mismatch_count, coordinator.counters.out_mismatch_count,
            coordinator.counters.late_frame_count,
        ))
        elapsed_text = "-" if elapsed is None else f"{elapsed:.1f} s"
        latency_text = "-" if self._last_round_ms is None else f"{self._last_round_ms:.1f} ms"
        comm_text = "正常" if total_errors == 0 else f"{total_errors} 个错误"
        values = {
            "stage_samples": (
                f"{_STATE_DISPLAY.get(coordinator.state, coordinator.state)} / {len(coordinator.samples)} 点",
                "ok" if coordinator.state == POST_TEST_SAFE else "warn",
            ),
            "timing": (f"{elapsed_text} / {latency_text}", "muted"),
            "session": (session, "muted"),
            "stop": (stop_reason, "ok" if stop_reason == "TARGET_REACHED" else "warn"),
            "shutdown": (
                f"输出{'已禁用' if getattr(last, 'output_command_disabled', None) is True else '未确认'} / "
                f"反馈{'已确认' if getattr(last, 'hv_disable_feedback', None) is True else '未确认'}",
                "ok" if (
                    getattr(last, "output_command_disabled", None) is True
                    and getattr(last, "hv_disable_feedback", None) is True
                ) else "err",
            ),
            "residual_comm": (
                f"未提供 / {comm_text}",
                "ok" if total_errors == 0 else "err",
            ),
        }
        for key, (text, tone) in values.items():
            self._set_card_value(self._run_value_labels, key, text, tone)

        safe = bool(
            coordinator.state == POST_TEST_SAFE
            and coordinator.safety == "RESIDUAL_SAFE"
            and coordinator.result_state == VALID_COMPLETE
            and getattr(last, "stop", None) == "TARGET_REACHED"
            and getattr(last, "output_command_disabled", None) is True
            and getattr(last, "hv_disable_feedback", None) is True
        )
        self._set_residual_conclusion(safe)

    def _set_residual_conclusion(self, safe: bool) -> None:
        p = self._palette()
        conclusion = "已确认安全" if safe else "禁止接触"
        self.software_residual_conclusion = conclusion
        if self._software_residual_label.text() != conclusion:
            self._software_residual_label.setText(conclusion)
        color = p["ok"] if safe else p["err"]
        bg = p["safe_box_bg"] if safe else p["unsafe_box_bg"]
        box_style = f"background-color: {bg}; border-radius: 5px;"
        lbl_style = f"color: {color}; font-weight: bold; font-size: 8.5pt;"
        if self._conclusion_box.styleSheet() != box_style:
            self._conclusion_box.setStyleSheet(box_style)
        if self._software_residual_label.styleSheet() != lbl_style:
            self._software_residual_label.setStyleSheet(lbl_style)

    def _is_standard_run(self, coordinator: TestCoordinator) -> bool:
        return (
            self._param_mode == self.PARAM_STANDARD
            and coordinator.config.limit == Decimal("1000")
        )

    @staticmethod
    def _format_current_display(
        current_ua: object, i_status: str, i_bound_ua: object | None = None
    ) -> str:
        if i_status == "BELOW_RANGE":
            try:
                return f"< {float(i_bound_ua):g}"
            except (TypeError, ValueError):
                return "< 下限"
        try:
            return f"{float(current_ua):.2f}"
        except (TypeError, ValueError):
            return "-"

    def _schedule_digit_refresh(self) -> None:
        if self._closed or self._current_page != "home":
            return
        if not self._digit_timer.isActive():
            self._digit_timer.start(self.DIGIT_REFRESH_MS)

    def _refresh_digits(self) -> None:
        if self._closed:
            return
        if self._chart_display_cleared or not self.live_checkbox.isChecked():
            return
        coordinator = self.coordinator
        if coordinator is None or not coordinator.samples:
            if self.v_big_label.text() != "—":
                self.v_big_label.setText("—")
            if self.i_big_label.text() != "—":
                self.i_big_label.setText("—")
            if self.i_hint_label.text() != "":
                self.i_hint_label.setText("")
            return
        sample = coordinator.samples[-1]
        voltage_text = f"{float(sample.voltage_v):.1f}"
        if self.v_big_label.text() != voltage_text:
            self.v_big_label.setText(voltage_text)
        i_status = getattr(sample, "i_status", "OK") or "OK"
        if i_status == "BELOW_RANGE":
            current_text = self._format_current_display(
                sample.current_ua, i_status, getattr(sample, "i_bound_ua", None)
            )
            hint_text = "低于测量下限"
        else:
            current_text = f"{float(sample.current_ua):.1f}"
            hint_text = ""
        if self.i_big_label.text() != current_text:
            self.i_big_label.setText(current_text)
        if self.i_hint_label.text() != hint_text:
            self.i_hint_label.setText(hint_text)

    @staticmethod
    def _hv_text(safety: str) -> str:
        mapping = {
            "UNKNOWN": "HV：状态未知",
            "OUTPUT_ENABLED": "HV：输出中",
            "DISABLE_COMMANDED": "HV：正在关闭",
            "HV_DISABLE_CONFIRMED": "HV：已关闭",
            "DISCHARGING": "HV：正在放电",
            "RESIDUAL_SAFE": "HV：残压安全",
        }
        return mapping.get(safety, f"HV：{safety}")

    def _update_hv_banner(self, safety: str) -> None:
        p = self._palette()
        text = self._hv_text(safety)
        self.hv_banner_text = text
        if self._hv_banner_label.text() != text:
            self._hv_banner_label.setText(text)
        if safety == "RESIDUAL_SAFE":
            style = f"color: {p['ok']}; font-weight: bold; font-size: 9pt;"
        elif safety in ("OUTPUT_ENABLED", "DISCHARGING", "DISABLE_COMMANDED"):
            style = f"color: {p['hv_on']}; font-weight: bold; font-size: 9pt;"
        else:
            style = f"color: {p['warn']}; font-weight: bold; font-size: 9pt;"
        if self._hv_banner_label.styleSheet() != style:
            self._hv_banner_label.setStyleSheet(style)

    def _set_phase_index(self, index: int) -> None:
        self._phase_index = max(0, min(index, len(_PHASES) - 1))
        if self._last_phase_style_index == self._phase_index:
            return
        p = self._palette()
        for i, lbl in enumerate(self._phase_labels):
            if i < self._phase_index:
                lbl.setStyleSheet(f"color: {p['phase_done']}; font-size: 9pt;")
            elif i == self._phase_index:
                lbl.setStyleSheet(f"color: {p['phase_active']}; font-size: 9pt; font-weight: bold;")
            else:
                lbl.setStyleSheet(f"color: {p['phase_idle']}; font-size: 9pt;")
        self._last_phase_style_index = self._phase_index

    def _update_phase_ui(self, coordinator: TestCoordinator) -> None:
        state = coordinator.state
        safety = coordinator.safety
        result = coordinator.result_state
        if state in (HANDSHAKING, "CONNECTED_UNVERIFIED", VERIFIED_IDLE):
            idx = 0
        elif state == ARMING:
            idx = 1
        elif state in (READY_TO_SEND, WAITING_DATA, PROCESSING_DATA):
            idx = 2
        elif result == VALID_COMPLETE and state == STOPPING:
            idx = 3
        elif state == STOPPING or safety in ("DISABLE_COMMANDED", "HV_DISABLE_CONFIRMED"):
            idx = 4
        elif state == POST_TEST_MONITORING or safety == "DISCHARGING":
            idx = 5
        elif state == POST_TEST_SAFE and safety == "RESIDUAL_SAFE":
            idx = 6
        elif result == VALID_COMPLETE:
            idx = 3
        else:
            idx = self._phase_index
        if result == VALID_COMPLETE and state == STOPPING:
            idx = max(idx, 3)
        self._set_phase_index(idx)
        residual = {
            "UNKNOWN": "未知",
            "OUTPUT_ENABLED": "仍危险",
            "DISABLE_COMMANDED": "监测中",
            "HV_DISABLE_CONFIRMED": "监测中",
            "DISCHARGING": "仍危险",
            "RESIDUAL_SAFE": "安全",
        }.get(safety, safety)
        self.phase_status_text = f"当前状态：{_STATE_DISPLAY.get(state, state)} | 残余电压：{residual}"

    def _handle_safety_sounds(self, safety: str) -> None:
        prev = self._last_safety
        self._last_safety = safety
        if prev == safety:
            return
        if safety == "RESIDUAL_SAFE" and prev != "RESIDUAL_SAFE":
            if self._safe_sound_armed:
                self._safe_sound_armed = False
                self.sound.play("safe")
            self.sound.stop_fault_alarm()

    def _update_top_status_disconnected(self) -> None:
        if self._comm_lost:
            return
        p = self._palette()
        if self.current_mode == self.MODE_SIMULATOR:
            self._set_top_label(self._top_conn_label, "● 模拟器模式", str(p["warn"]))
        else:
            self._set_top_label(self._top_conn_label, "● 未连接", str(p["text_primary"]))
        self.top_safety_text = "● HV：状态未知"
        self._set_top_label(self._top_test_label, "● 测试就绪", str(p["text_primary"]))

    def _update_top_status(self, coordinator: TestCoordinator) -> None:
        if self._comm_lost:
            return
        p = self._palette()
        port = self.port_combo.currentText().strip() or "设备"
        if self.current_mode == self.MODE_SIMULATOR:
            self._set_top_label(self._top_conn_label, "● 模拟器模式", str(p["warn"]))
        else:
            self._set_top_label(self._top_conn_label, f"● {port} 已连接", str(p["ok"]))

        safety = coordinator.safety
        if safety == "RESIDUAL_SAFE":
            self.top_safety_text = "● HV：残压安全"
        elif safety == "OUTPUT_ENABLED":
            self.top_safety_text = "● HV：输出中"
        elif safety == "DISCHARGING":
            self.top_safety_text = "● HV：正在放电"
        elif safety == "UNKNOWN":
            self.top_safety_text = "● HV：状态未知"
        else:
            self.top_safety_text = f"● {self._hv_text(safety)}"

        if self._measurement_running or coordinator.state in _ACTIVE_COORD_STATES:
            self._set_top_label(self._top_test_label, "● 正在测试", str(p["warn"]))
        elif coordinator.result_state == VALID_COMPLETE and coordinator.state == POST_TEST_SAFE:
            self._set_top_label(self._top_test_label, "● 测试完成", str(p["ok"]))
        elif coordinator.result_state == INVALID_FAULT or coordinator.state == FAULTED:
            self._set_top_label(self._top_test_label, "● 测试异常", str(p["err"]))
        elif coordinator.state == VERIFIED_IDLE:
            self._set_top_label(self._top_test_label, "● 测试就绪", str(p["ok"]))
        elif coordinator.state == HANDSHAKING:
            self._set_top_label(self._top_test_label, "● 正在连接", str(p["text_primary"]))
        else:
            self._set_top_label(
                self._top_test_label,
                f"● {_STATE_DISPLAY.get(coordinator.state, coordinator.state)}",
                str(p["text_primary"]),
            )

    @staticmethod
    def _set_top_label(label: QLabel, text: str, color: str) -> None:
        if label.text() != text:
            label.setText(text)
        style = f"color: {color}; font-size: 9.5pt;"
        if label.styleSheet() != style:
            label.setStyleSheet(style)

    # ---------------- 曲线刷新 ----------------

    def _chart_signature(self) -> tuple:
        coordinator = self.coordinator
        samples = coordinator.samples if coordinator is not None else []
        last_sample = samples[-1] if samples else None
        final = coordinator.final_result if coordinator is not None else None
        return (
            len(samples),
            getattr(last_sample, "sample_id", None),
            getattr(final, "u1ma_v", None),
            getattr(final, "v75_v", None),
            getattr(final, "i75_ua", None),
            self.axis_mode,
            bool(self._chart_display_cleared),
            bool(self.live_checkbox.isChecked()),
        )

    def _cancel_pending_chart_draws(self) -> None:
        self._chart_timer.stop()

    def _schedule_draw(self, *, force: bool = False) -> None:
        if self._closed:
            return
        if force or self._chart_signature() != self._last_drawn_chart_signature:
            self._chart_dirty = True
        if self._current_page != "home" or not self._chart_dirty:
            return
        if not self._chart_timer.isActive():
            self._chart_timer.start(self.CHART_REFRESH_MS)

    def _draw_scheduled(self) -> None:
        if self._closed or self._current_page != "home":
            return
        self.draw_chart()

    def _on_live_toggled(self, checked: bool) -> None:
        if checked:
            self._chart_display_cleared = False
            self._frozen_samples = None
            self._schedule_digit_refresh()
            self._schedule_draw(force=True)
        else:
            coordinator = self.coordinator
            self._frozen_samples = list(coordinator.samples) if coordinator is not None else []

    def _reset_chart_view(self) -> None:
        self.chart_widget.reset_view()

    def _on_chart_zoom_changed(self, zoomed: bool) -> None:
        self.reset_view_button.set_variant("nav_active" if zoomed else "secondary")

    def _update_chart_run_progress(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or not coordinator.samples or self._chart_display_cleared:
            self.chart_widget.set_run_progress(0, "进度/回放")
            return
        if coordinator.result_state == VALID_COMPLETE or coordinator.state == POST_TEST_SAFE:
            self.chart_widget.set_run_progress(100, "完成 100%")
            return
        last = coordinator.samples[-1]
        limit_val = max(float(coordinator.config.limit), 1e-6)
        i_ratio = max(0.0, min(1.0, float(last.current_ua) / limit_val))
        out_span = max(1, int(coordinator.config.out_max) - int(coordinator.config.out_start))
        out_ratio = max(0.0, min(1.0, (int(last.out) - int(coordinator.config.out_start)) / out_span))
        pct = max(1, min(99, int(round(max(i_ratio, out_ratio) * 100))))
        if coordinator.result_state == MANUAL_TERMINATED:
            self.chart_widget.set_run_progress(pct, f"已停止 {pct}%")
        elif coordinator.result_state == INVALID_FAULT or coordinator.state == FAULTED:
            self.chart_widget.set_run_progress(pct, f"异常 {pct}%")
        else:
            self.chart_widget.set_run_progress(pct, f"进度 {pct}%")

    def draw_chart(self) -> None:
        coordinator = self.coordinator
        self._last_drawn_chart_signature = self._chart_signature()
        self._chart_dirty = False

        freeze_live = not self.live_checkbox.isChecked()
        samples = [] if self._chart_display_cleared else (
            coordinator.samples if coordinator is not None else []
        )
        if freeze_live and self._frozen_samples is not None:
            samples = self._frozen_samples

        limit = float(coordinator.config.limit) if coordinator is not None else 1000.0
        standard_run = coordinator is None or self._is_standard_run(coordinator)
        final = coordinator.final_result if coordinator is not None and not self._chart_display_cleared else None
        u1ma_v = float(final.u1ma_v) if final is not None and final.u1ma_v is not None else None
        v75_v = float(final.v75_v) if final is not None and final.v75_v is not None else None
        i75_ua = float(final.i75_ua) if final is not None and final.i75_ua is not None else None

        self.chart_widget.update_chart(
            samples=samples,
            limit=limit,
            axis_mode=self.axis_mode,
            standard_run=standard_run,
            u1ma_v=u1ma_v,
            v75_v=v75_v,
            i75_ua=i75_ua,
        )
        self._update_chart_run_progress()

    def _samples_for_markers(self, samples) -> list:
        return self.chart_widget.select_marker_samples(samples)

    # ---------------- 日志 / 诊断 / 剪贴板 ----------------

    @staticmethod
    def _timestamp() -> str:
        return global_clock.now_str("%H:%M:%S")

    def _record_event(self, event_type: str, **fields: object) -> None:
        record: dict[str, object] = {
            "timestamp": self._local_export_time().isoformat(timespec="milliseconds"),
            "event": event_type,
        }
        record.update(fields)
        line = record.get("line")
        if isinstance(line, str):
            record["line"] = redact_sensitive_frame(line)
        self.events.append(record)

    def _append_log(self, text: str) -> None:
        self.log.append_trimmed_line(text, max_lines=self.UI_LOG_MAX_LINES)

    def _append_comm(self, text: str) -> None:
        self.comm.append_trimmed_line(
            redact_sensitive_frame(text), max_lines=self.COMM_LOG_MAX_LINES,
        )

    def _copy_log(self) -> None:
        text = self.log.toPlainText().strip()
        if text:
            QApplication.clipboard().setText(text)

    def _copy_comm(self) -> None:
        text = self.comm.toPlainText().strip()
        if text:
            QApplication.clipboard().setText(text)
            self._append_log(f"{self._timestamp()}  > 通信内容已复制到剪贴板")

    def _copy_diagnostics(self) -> None:
        text = self._diagnostics_text.toPlainText().strip()
        if text:
            QApplication.clipboard().setText(text)

    def _clear_log(self) -> None:
        self.log.clear_lines()

    def _clear_comm(self) -> None:
        self.comm.clear_lines()

    def _refresh_diagnostics_if_visible(self, *, force: bool = False) -> None:
        if not force and self._current_page != "diagnostics":
            return
        now = time.monotonic()
        if not force and now - self._last_diagnostics_refresh_at < self.DIAGNOSTICS_REFRESH_S:
            return
        self._last_diagnostics_refresh_at = now
        snapshot = self._build_diagnostics_snapshot()
        self._diagnostics_text.set_snapshot_text(snapshot)

    def _build_diagnostics_snapshot(self) -> str:
        coordinator = self.coordinator
        backend = self.backend
        reader_alive = bool(self.reader_thread and self.reader_thread.isRunning())
        sound_worker = getattr(self.sound, "_worker", None)
        sound_alive = bool(sound_worker and sound_worker.is_alive())
        fault_thread = getattr(self.sound, "_fault_thread", None)
        fault_alive = bool(fault_thread and fault_thread.is_alive())

        def value(obj: object | None, name: str, default: object = "-") -> object:
            return getattr(obj, name, default) if obj is not None else default

        config = coordinator.config if coordinator is not None else None
        counters = coordinator.counters if coordinator is not None else None
        in_flight = value(coordinator, "_in_flight")
        pending_seq, pending_out = in_flight if isinstance(in_flight, tuple) else ("-", "-")
        last_sample = coordinator.samples[-1] if coordinator is not None and coordinator.samples else None
        arm_ready = bool(value(coordinator, "_arm_token", None))
        queue_depth = len(getattr(self.sound, "_queue", ()))

        lines = [
            "[连接与线程]",
            f"模式: {self.current_mode}",
            f"Backend: {type(backend).__name__ if backend is not None else '-'}",
            f"串口/波特率: {self.port_combo.currentText().strip() or '-'} / {self.baud_edit.text().strip() or '-'}",
            f"通信中断标志: {self._comm_lost}",
            f"串口读取线程: {'运行中' if reader_alive else '未运行'}",
            "",
            "[设备与协议]",
            f"协议版本: {PROTOCOL_VERSION}",
            f"软件版本: {SOFTWARE_VERSION}",
            f"设备: {value(coordinator, '_device', self.profile.profile_id)}",
            f"Firmware: {value(coordinator, '_firmware')}",
            f"BOOT_ID: {value(coordinator, '_boot_id')}",
            "",
            "[协调器与安全]",
            f"状态: {value(coordinator, 'state')}",
            f"结果状态: {value(coordinator, 'result_state')}",
            f"安全状态: {value(coordinator, 'safety')}",
            f"测量运行中: {self._measurement_running}",
            f"等待自动开始: {self._pending_start}",
            f"ARM_TOKEN: {'已取得' if arm_ready else '未取得'}",
            "",
            "[会话与采样]",
            f"SESSION: {value(coordinator, '_session')}",
            f"SEQ(期望): {value(coordinator, '_expected_seq')}",
            f"OUT(当前): {value(coordinator, '_out')}",
            f"SAMPLE_ID: {value(coordinator, '_last_sample_id')}",
            f"待响应 SET: SEQ={pending_seq}, OUT={pending_out}",
            f"采样点数: {len(coordinator.samples) if coordinator is not None else 0}",
            f"最近样本: V={value(last_sample, 'voltage_v')}, I={value(last_sample, 'current_ua')}",
            "",
            "[冻结测试参数]",
            f"LIMIT: {value(config, 'limit')}",
            f"OUT_START / OUT_MAX: {value(config, 'out_start')} / {value(config, 'out_max')}",
            f"STEP / STEP_MAX: {value(config, 'step')} / {value(config, 'step_max')}",
            f"SETTLE_MS / SAMPLE_WAIT_MS: {value(config, 'settle_ms')} / {value(config, 'sample_wait_ms')}",
            f"响应超时: {value(config, 'response_timeout_ms')} ms",
            "",
            "[通信与错误计数]",
            f"发送/接收: {value(counters, 'send_count', 0)} / {value(counters, 'recv_count', 0)}",
            f"超时: {value(counters, 'timeout_count', 0)}",
            f"CRC错误: {value(counters, 'crc_error_count', 0)}",
            f"格式错误: {value(counters, 'format_error_count', 0)}",
            f"SESSION/SEQ/OUT错误: {value(counters, 'session_mismatch_count', 0)} / {value(counters, 'seq_mismatch_count', 0)} / {value(counters, 'out_mismatch_count', 0)}",
            f"采样/ERR/EVENT/迟到: {value(counters, 'sample_error_count', 0)} / {value(counters, 'err_count', 0)} / {value(counters, 'event_count', 0)} / {value(counters, 'late_frame_count', 0)}",
            "",
            "[UI 与声音]",
            f"窗口/绘图区: {self.width()}x{self.height()} / {self.chart_widget.plot_widget.width()}x{self.chart_widget.plot_widget.height()}",
            f"当前页面/主题: {self._current_page} / {self.current_theme}",
            f"绘图等待: active={self._chart_timer.isActive()}",
            f"声音: enabled={self.app_settings.sound.enabled}, worker={'运行中' if sound_alive else '未运行'}, fault={'运行中' if fault_alive else '未运行'}, queue={queue_depth}",
            "",
            "[最近错误]",
            str(value(coordinator, "last_error", "-") or "-"),
        ]
        return "\n".join(str(line) for line in lines)

    # ---------------- 设置对话框与持久化 ----------------

    def _persist_settings(self) -> None:
        settings = self.app_settings
        settings.mode = self.current_mode
        settings.port = self.port_combo.currentText()
        settings.baud = self.baud_edit.text()
        settings.param_mode = self._param_mode
        settings.limit = self.limit_edit.text()
        settings.out_start = self.out_start_edit.text()
        settings.out_max = self.out_max_edit.text()
        settings.step = self.step_edit.text()
        settings.axis_mode = self.axis_mode
        settings.sim_speed = False
        settings.engineer_mode = True
        settings.product_id = self.product_id_edit.text()
        settings.batch_id = self.batch_id_edit.text()
        settings.ui.theme = self.current_theme
        geo = self.normalGeometry() if self.isMaximized() else self.geometry()
        if geo.isValid():
            save_w = max(self.DEFAULT_WINDOW_WIDTH, geo.width())
            save_h = max(self.DEFAULT_WINDOW_HEIGHT, geo.height())
            save_x = max(0, geo.x())
            save_y = max(0, geo.y())
        else:
            pos = self.pos()
            save_w = max(self.DEFAULT_WINDOW_WIDTH, self.width())
            save_h = max(self.DEFAULT_WINDOW_HEIGHT, self.height())
            save_x = max(0, pos.x())
            save_y = max(0, pos.y())
        settings.ui.window_geometry = f"{save_w}x{save_h}+{save_x}+{save_y}"
        save_settings(settings, self.paths)

    def show_about(self) -> None:
        QMessageBox.information(self, "关于", about_text())

    def open_results_dir(self) -> None:
        path = self.paths.results_dir
        path.mkdir(parents=True, exist_ok=True)
        self._open_path(path)

    def open_logs_dir(self) -> None:
        path = self.paths.logs_dir
        path.mkdir(parents=True, exist_ok=True)
        self._open_path(path)

    def _open_path(self, path: Path) -> None:
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))

    def open_settings(self) -> QDialog:
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.raise_()
            self._settings_dialog.activateWindow()
            return self._settings_dialog

        dialog = QDialog(self)
        dialog.setWindowTitle("设置")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setFixedSize(520, 460)
        dialog.setStyleSheet(build_qt_stylesheet(self.current_theme))

        main_layout = QVBoxLayout(dialog)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)

        tabs = QTabWidget(dialog)
        main_layout.addWidget(tabs, 1)
        self._settings_tabs = tabs

        sound = self.app_settings.sound
        ui = self.app_settings.ui

        # Tab 1: 串口
        tab_serial = QWidget(tabs)
        serial_form = QFormLayout(tab_serial)
        serial_form.setContentsMargins(16, 16, 16, 16)
        serial_form.setVerticalSpacing(10)
        serial_form.setHorizontalSpacing(14)

        settings_port_edit = QLineEdit(self.port_combo.currentText(), tab_serial)
        settings_port_edit.setFixedWidth(210)
        settings_baud_edit = QLineEdit(self.baud_edit.text(), tab_serial)
        settings_baud_edit.setFixedWidth(210)
        settings_mode_combo = QtStyledComboBox(tab_serial, theme=self.current_theme)
        settings_mode_combo.addItems([self.MODE_SIMULATOR, self.MODE_SERIAL])
        settings_mode_combo.setCurrentText(self.current_mode)
        settings_mode_combo.setFixedWidth(210)

        serial_form.addRow("默认串口", settings_port_edit)
        serial_form.addRow("波特率", settings_baud_edit)
        serial_form.addRow("工作模式", settings_mode_combo)
        tabs.addTab(tab_serial, "串口")
        self._settings_port_edit = settings_port_edit
        self._settings_baud_edit = settings_baud_edit
        self._settings_mode_box = settings_mode_combo

        # Tab 2: 测试
        tab_test = QWidget(tabs)
        test_form = QFormLayout(tab_test)
        test_form.setContentsMargins(16, 16, 16, 16)
        test_form.setVerticalSpacing(10)
        test_form.setHorizontalSpacing(14)

        seg_box = QWidget(tab_test)
        seg_layout = QHBoxLayout(seg_box)
        seg_layout.setContentsMargins(0, 0, 0, 0)
        seg_layout.setSpacing(6)
        seg_group = QButtonGroup(dialog)
        seg_group.setExclusive(True)
        std_btn = QtSegmentedButton("标准测试", accent="blue", width=104, height=30, parent=seg_box)
        dbg_btn = QtSegmentedButton("调试模式", accent="orange", width=104, height=30, parent=seg_box)
        seg_group.addButton(std_btn)
        seg_group.addButton(dbg_btn)
        std_btn.setChecked(self._param_mode == self.PARAM_STANDARD)
        dbg_btn.setChecked(self._param_mode == self.PARAM_DEBUG)
        seg_layout.addWidget(std_btn)
        seg_layout.addWidget(dbg_btn)
        seg_layout.addStretch(1)

        self._settings_standard_mode_button = std_btn
        self._settings_debug_mode_button = dbg_btn

        settings_limit_edit = QLineEdit(self.limit_edit.text(), tab_test)
        settings_out_start_edit = QLineEdit(self.out_start_edit.text(), tab_test)
        settings_out_max_edit = QLineEdit(self.out_max_edit.text(), tab_test)
        settings_step_edit = QLineEdit(self.step_edit.text(), tab_test)
        for edit in (settings_limit_edit, settings_out_start_edit, settings_out_max_edit, settings_step_edit):
            edit.setFixedWidth(210)
        self._settings_limit_edit = settings_limit_edit
        self._settings_out_start_edit = settings_out_start_edit
        self._settings_out_max_edit = settings_out_max_edit
        self._settings_step_edit = settings_step_edit

        test_form.addRow("参数模式", seg_box)
        test_form.addRow("LIMIT uA", settings_limit_edit)
        test_form.addRow("OUT 起始", settings_out_start_edit)
        test_form.addRow("OUT 上限", settings_out_max_edit)
        test_form.addRow("STEP", settings_step_edit)

        hint_lbl = QLabel("上述参数可在主界面左侧直接编辑。", tab_test)
        hint_lbl.setProperty("role", "muted")
        test_form.addRow("", hint_lbl)
        tabs.addTab(tab_test, "测试")

        # Tab 3: 声音
        tab_sound = QWidget(tabs)
        sound_layout = QVBoxLayout(tab_sound)
        sound_layout.setContentsMargins(16, 14, 16, 14)
        sound_layout.setSpacing(6)
        sound_defs = (
            ("enabled", "声音提醒总开关"),
            ("connect", "连接提示"),
            ("start", "测试开始"),
            ("target", "目标达到"),
            ("hv_off", "高压关闭"),
            ("safe", "残压安全"),
            ("warning", "一般警告"),
            ("fault", "故障警报"),
            ("fault_independent", "故障警报独立于总开关"),
        )
        sound_checks: dict[str, QCheckBox] = {}
        for key, label_text in sound_defs:
            cb = QtRoundedCheckBox(label_text, tab_sound, theme=self.current_theme)
            cb.setChecked(bool(getattr(sound, key, True)))
            sound_layout.addWidget(cb)
            sound_checks[key] = cb
        self._settings_sound_checks = list(sound_checks.values())
        self._sound_test_button = QtRoundedButton(
            "播放测试音",
            variant="secondary",
            width=116,
            height=32,
            command=lambda: self.sound.play("start"),
            parent=tab_sound,
        )
        sound_layout.addSpacing(6)
        sound_layout.addWidget(self._sound_test_button, 0, Qt.AlignmentFlag.AlignLeft)
        sound_layout.addStretch(1)
        tabs.addTab(tab_sound, "声音")

        # Tab 4: 数据
        tab_data = QWidget(tabs)
        data_layout = QVBoxLayout(tab_data)
        data_layout.setContentsMargins(16, 16, 16, 16)
        data_layout.setSpacing(6)
        for info in (
            f"配置目录: {self.paths.config_dir}",
            f"日志目录: {self.paths.logs_dir}",
            f"结果目录: {self.paths.results_dir}",
            f"运行模式: {'便携版' if self.paths.portable else '安装版'}",
        ):
            lbl = QLabel(info, tab_data)
            lbl.setWordWrap(True)
            data_layout.addWidget(lbl)
        data_layout.addSpacing(8)
        self._settings_data_buttons: list[QtRoundedButton] = []
        for text, cmd in (
            ("打开结果目录", self.open_results_dir),
            ("打开日志目录", self.open_logs_dir),
            ("导出诊断包", self.export_diagnostics),
        ):
            btn = QtRoundedButton(text, variant="secondary", width=132, height=32, command=cmd, parent=tab_data)
            data_layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)
            self._settings_data_buttons.append(btn)
        data_layout.addStretch(1)
        tabs.addTab(tab_data, "数据")

        # Tab 5: 高级
        tab_adv = QWidget(tabs)
        adv_form = QFormLayout(tab_adv)
        adv_form.setContentsMargins(16, 16, 16, 16)
        adv_form.setVerticalSpacing(10)
        adv_form.setHorizontalSpacing(14)

        theme_combo = QtStyledComboBox(tab_adv, theme=self.current_theme)
        theme_combo.addItem("Fluent 浅色", "light")
        theme_combo.addItem("Fluent 深色", "dark")
        theme_combo.setCurrentIndex(1 if self.current_theme == "dark" else 0)
        theme_combo.setFixedWidth(140)
        self._settings_theme_combo = theme_combo

        log_max_edit = QLineEdit(str(ui.log_max_lines), tab_adv)
        comm_max_edit = QLineEdit(str(ui.comm_max_lines), tab_adv)
        digit_ms_edit = QLineEdit(str(ui.digit_refresh_ms), tab_adv)
        chart_ms_edit = QLineEdit(str(ui.chart_refresh_ms), tab_adv)
        for edit in (log_max_edit, comm_max_edit, digit_ms_edit, chart_ms_edit):
            edit.setFixedWidth(140)
        self._settings_log_max_edit = log_max_edit
        self._settings_comm_max_edit = comm_max_edit
        self._settings_digit_ms_edit = digit_ms_edit
        self._settings_chart_ms_edit = chart_ms_edit

        adv_form.addRow("界面主题", theme_combo)
        adv_form.addRow("界面日志最大行数", log_max_edit)
        adv_form.addRow("通信日志最大行数", comm_max_edit)
        adv_form.addRow("数字刷新 ms", digit_ms_edit)
        adv_form.addRow("曲线刷新 ms", chart_ms_edit)
        tabs.addTab(tab_adv, "高级")

        # Tab 6: 云端后台
        srv = self.app_settings.server
        tab_cloud = QWidget(tabs)
        cloud_form = QFormLayout(tab_cloud)
        cloud_form.setContentsMargins(16, 16, 16, 16)
        cloud_form.setVerticalSpacing(10)
        cloud_form.setHorizontalSpacing(14)

        cloud_enabled_check = QtRoundedCheckBox("启用协作总后台连接（数据归档 / 分享 / 反馈 / 检查更新）", tab_cloud, theme=self.current_theme)
        cloud_enabled_check.setChecked(bool(srv.enabled))
        cloud_auto_sim_check = QtRoundedCheckBox("允许模拟器调试数据自动上传总后台（默认关闭，防污染产线库）", tab_cloud, theme=self.current_theme)
        cloud_auto_sim_check.setChecked(bool(srv.auto_upload_simulator))
        cloud_url_edit = QLineEdit(srv.base_url, tab_cloud)
        cloud_url_edit.setPlaceholderText("例如：http://127.0.0.1:18080（填写自建总后台地址）")
        cloud_url_edit.setFixedWidth(290)
        cloud_device_edit = QLineEdit(srv.device_code or "DEV-01", tab_cloud)
        cloud_device_edit.setPlaceholderText("如 DEV-01 / 实验室1号台（自动绑定总后台设备台账）")
        cloud_device_edit.setFixedWidth(290)
        cloud_account_lbl = QLabel(
            f"{self._cloud_user['display_name']}（{self._cloud_user['username']} / {self._cloud_user['role']}）"
            if self._cloud_user
            else "未登录（点击右上角「登录后台」或下方按钮登录）",
            tab_cloud,
        )
        cloud_account_lbl.setWordWrap(True)
        cloud_test_status = QLabel("点击「测试连接」检查 MySQL 与 Redis 状态。", tab_cloud)
        cloud_test_status.setProperty("role", "muted")
        cloud_test_status.setWordWrap(True)

        cloud_btn_row = QWidget(tab_cloud)
        cb_layout = QHBoxLayout(cloud_btn_row)
        cb_layout.setContentsMargins(0, 0, 0, 0)
        cb_layout.setSpacing(8)

        def _test_conn() -> None:
            url = cloud_url_edit.text().strip().rstrip("/")
            cloud_test_status.setText("正在探测总后台连接…")
            cloud_test_status.setStyleSheet(f"color: {self._palette()['text_muted']}; font-size: 8.5pt;")

            def _work():
                return CloudBackendClient(base_url=url, timeout=3.0).health()

            def _done(res) -> None:
                if not dialog.isVisible():
                    return
                pal = self._palette()
                if res.ok and res.data:
                    mysql_ok = bool((res.data.get("mysql") or {}).get("ok"))
                    redis_ok = bool((res.data.get("redis") or {}).get("ok"))
                    if mysql_ok and redis_ok:
                        cloud_test_status.setText(f"● 连接成功：MySQL 正常 · Redis 正常（{res.latency_ms} ms）")
                        cloud_test_status.setStyleSheet(f"color: {pal['ok']}; font-weight: bold; font-size: 8.5pt;")
                    else:
                        cloud_test_status.setText(f"● 后台可达但组件异常（MySQL={mysql_ok}, Redis={redis_ok}）")
                        cloud_test_status.setStyleSheet(f"color: {pal['warn']}; font-weight: bold; font-size: 8.5pt;")
                else:
                    cloud_test_status.setText(f"● 连接失败：{res.error}")
                    cloud_test_status.setStyleSheet(f"color: {pal['err']}; font-weight: bold; font-size: 8.5pt;")

            self._run_cloud_async(_work, _done)

        test_conn_btn = QtRoundedButton("测试连接", variant="secondary", width=92, height=30, command=_test_conn, parent=cloud_btn_row)
        open_login_btn = QtRoundedButton(
            "账号登录 / 管理",
            variant="accent",
            width=124,
            height=30,
            command=self.open_login_dialog,
            parent=cloud_btn_row,
        )

        ntp_status_lbl = QLabel(
            f"{global_clock.status().label_short()}（内置 {len(DEFAULT_NTP_SERVERS)} 台阿里/腾讯 NTP 节点）",
            tab_cloud,
        )
        ntp_status_lbl.setWordWrap(True)

        def _sync_ntp_in_dialog() -> None:
            ntp_status_lbl.setText("正在向阿里云 / 腾讯云 14 台 NTP 服务器对时…")
            url = cloud_url_edit.text().strip().rstrip("/")

            def _w():
                return global_clock.sync_now(hub_base_url=url)

            def _d(st) -> None:
                self._refresh_clock_badge()
                if dialog.isVisible():
                    ntp_status_lbl.setText(
                        f"{st.label_short()} · 延迟 {st.rtt_ms:.0f}ms · 最近对时 {st.synced_at or '-'}"
                        if st.synced
                        else f"对时未成功：{st.last_error}"
                    )

            self._run_cloud_async(_w, _d)

        sync_ntp_btn = QtRoundedButton(
            "立即对时", variant="secondary", width=86, height=30, command=_sync_ntp_in_dialog, parent=cloud_btn_row
        )
        cb_layout.addWidget(test_conn_btn)
        cb_layout.addWidget(open_login_btn)
        cb_layout.addWidget(sync_ntp_btn)
        cb_layout.addStretch(1)

        cloud_form.addRow("连接开关", cloud_enabled_check)
        cloud_form.addRow("模拟隔离", cloud_auto_sim_check)
        cloud_form.addRow("总后台地址", cloud_url_edit)
        cloud_form.addRow("本机机台编号", cloud_device_edit)
        cloud_form.addRow("当前账号", cloud_account_lbl)
        cloud_form.addRow("NTP 对时", ntp_status_lbl)
        cloud_form.addRow("快捷操作", cloud_btn_row)
        cloud_form.addRow("连通状态", cloud_test_status)
        tabs.addTab(tab_cloud, "云端")

        # Tab 7: 关于（从主窗口顶栏收纳至此，保持顶栏清爽）
        tab_about = QWidget(tabs)
        about_layout = QVBoxLayout(tab_about)
        about_layout.setContentsMargins(18, 16, 18, 16)
        about_layout.setSpacing(10)
        about_head = QLabel(f"{APP_NAME} V{SOFTWARE_VERSION}", tab_about)
        about_head.setProperty("role", "section")
        about_layout.addWidget(about_head)
        about_info = QLabel(
            f"{about_text()}\n"
            f"本地存储：SQLite3 WAL ({self.collab_store.db_path.name})\n"
            f"时间同步：{global_clock.status().label_short()}（内置阿里云/腾讯云 14 节点）\n"
            f"协作总后台：{srv.base_url or '未配置'}",
            tab_about,
        )
        about_info.setWordWrap(True)
        about_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        about_layout.addWidget(about_info)
        about_btn_row = QHBoxLayout()
        about_copy_btn = QtRoundedButton(
            "复制版本信息",
            variant="secondary",
            width=116,
            height=30,
            command=lambda: QApplication.clipboard().setText(about_info.text()),
            parent=tab_about,
        )
        about_btn_row.addWidget(about_copy_btn)
        about_btn_row.addStretch(1)
        about_layout.addLayout(about_btn_row)
        about_layout.addStretch(1)
        tabs.addTab(tab_about, "关于")

        self._settings_cloud_enabled_check = cloud_enabled_check
        self._settings_cloud_auto_sim_check = cloud_auto_sim_check
        self._settings_cloud_url_edit = cloud_url_edit
        self._settings_cloud_device_edit = cloud_device_edit

        def _save() -> None:
            try:
                new_log_max = max(200, int(log_max_edit.text().strip()))
                new_comm_max = max(100, int(comm_max_edit.text().strip()))
                new_digit_ms = max(20, int(digit_ms_edit.text().strip()))
                new_chart_ms = max(40, int(chart_ms_edit.text().strip()))
            except ValueError:
                QMessageBox.critical(dialog, "参数错误", "刷新间隔与日志行数必须是整数")
                return

            for key, cb in sound_checks.items():
                setattr(self.app_settings.sound, key, bool(cb.isChecked()))
            self.sound.update_settings(self.app_settings.sound)

            self.app_settings.ui.log_max_lines = new_log_max
            self.app_settings.ui.comm_max_lines = new_comm_max
            self.app_settings.ui.digit_refresh_ms = new_digit_ms
            self.app_settings.ui.chart_refresh_ms = new_chart_ms
            self.UI_LOG_MAX_LINES = new_log_max
            self.COMM_LOG_MAX_LINES = new_comm_max
            self.DIGIT_REFRESH_MS = new_digit_ms
            self.CHART_REFRESH_MS = new_chart_ms

            chosen_theme = str(theme_combo.currentData() or "light")
            if chosen_theme != self.current_theme:
                self.apply_theme(chosen_theme, persist=False)

            chosen_mode = settings_mode_combo.currentText()
            mode_changed = self.current_mode != chosen_mode
            self.port_combo.setCurrentText(settings_port_edit.text().strip())
            self.baud_edit.setText(settings_baud_edit.text().strip())
            if mode_changed:
                self.mode_combo.setCurrentText(chosen_mode)

            chosen_param_mode = self.PARAM_STANDARD if std_btn.isChecked() else self.PARAM_DEBUG
            self._param_mode = chosen_param_mode
            self.standard_mode_button.setChecked(chosen_param_mode == self.PARAM_STANDARD)
            self.debug_mode_button.setChecked(chosen_param_mode == self.PARAM_DEBUG)
            self.limit_edit.setText(settings_limit_edit.text().strip())
            self.out_start_edit.setText(settings_out_start_edit.text().strip())
            self.out_max_edit.setText(settings_out_max_edit.text().strip())
            self.step_edit.setText(settings_step_edit.text().strip())
            self._on_param_mode_changed()

            new_cloud_enabled = bool(cloud_enabled_check.isChecked())
            new_cloud_url = cloud_url_edit.text().strip().rstrip("/")
            cloud_url_changed = new_cloud_url != self.app_settings.server.base_url
            self.app_settings.server.enabled = new_cloud_enabled
            self.app_settings.server.auto_upload_simulator = bool(cloud_auto_sim_check.isChecked())
            self.app_settings.server.base_url = new_cloud_url
            self.app_settings.server.device_code = cloud_device_edit.text().strip() or "DEV-01"
            if cloud_url_changed and self._cloud_user is not None:
                self._cloud_user = None
                self._session_token = ""
                self.app_settings.server.auth_token = ""
            self._update_account_button_ui()
            if new_cloud_enabled:
                self._init_cloud_session_async()

            self._persist_settings()
            dialog.accept()

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QtRoundedButton(
            "取消", variant="secondary", width=88, height=34, command=dialog.reject, parent=dialog,
        )
        save_btn = QtRoundedButton(
            "保存", variant="primary", width=88, height=34, command=_save, parent=dialog,
        )
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        main_layout.addLayout(btn_row)
        self._settings_action_buttons = [save_btn, cancel_btn]
        self._settings_save_button = save_btn
        self._settings_cancel_button = cancel_btn

        # 相对主窗口居中
        parent_geo = self.frameGeometry()
        cx = parent_geo.x() + max(0, (parent_geo.width() - dialog.width()) // 2)
        cy = parent_geo.y() + max(0, (parent_geo.height() - dialog.height()) // 2)
        dialog.move(cx, cy)

        self._settings_dialog = dialog
        dialog.show()
        apply_windows_titlebar_theme(int(dialog.winId()), dark=(self.current_theme == "dark"))
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    # ---------------- 整页「分享数据」工作台 + 备注关联 + 反馈/占位 ----------------

    def _build_share_page(self, parent: QWidget) -> None:
        layout = QHBoxLayout(parent)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(8)

        # 左侧：人员列表（「我自己」固定最上方，点击不同人即时刷新右侧数据记录）
        left_card = QFrame(parent)
        left_card.setProperty("card", True)
        left_card.setFixedWidth(188)
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(10, 8, 10, 8)
        left_layout.setSpacing(6)

        people_title = QLabel("人员列表", left_card)
        people_title.setProperty("role", "section")
        people_hint = QLabel("点击切换右侧数据记录", left_card)
        people_hint.setProperty("role", "muted")
        left_layout.addWidget(people_title)
        left_layout.addWidget(people_hint)

        self.share_people_list = QListWidget(left_card)
        self.share_people_list.currentItemChanged.connect(self._on_share_person_changed)
        left_layout.addWidget(self.share_people_list, 1)

        auto_hint = QLabel("测试结束自动入库总后台", left_card)
        auto_hint.setProperty("role", "muted")
        auto_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_layout.addWidget(auto_hint)

        cloud_sync_row = QHBoxLayout()
        cloud_sync_row.setSpacing(6)
        self.share_refresh_cloud_button = QtRoundedButton(
            "刷新云端",
            variant="secondary",
            height=26,
            command=lambda: self._sync_cloud_records_async(manual=True),
            parent=left_card,
        )
        self.share_flush_queue_button = QtRoundedButton(
            "同步队列",
            variant="secondary",
            height=26,
            command=lambda: self._flush_pending_queues_async(manual=True),
            parent=left_card,
        )
        cloud_sync_row.addWidget(self.share_refresh_cloud_button, 1)
        cloud_sync_row.addWidget(self.share_flush_queue_button, 1)
        left_layout.addLayout(cloud_sync_row)

        self.share_queue_badge_label = QLabel("待同步队列：0 条", left_card)
        self.share_queue_badge_label.setProperty("role", "muted")
        self.share_queue_badge_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_layout.addWidget(self.share_queue_badge_label)
        layout.addWidget(left_card, 0)

        # 中间：选中数据记录摘要 + 交互式曲线 + 备注编辑 + 分享操作
        center_col = QWidget(parent)
        center_layout = QVBoxLayout(center_col)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(6)

        summary_card = QFrame(center_col)
        summary_card.setProperty("subtleCard", True)
        sum_layout = QHBoxLayout(summary_card)
        sum_layout.setContentsMargins(10, 6, 10, 6)
        sum_layout.setSpacing(8)
        self.share_summary_label = QLabel(
            "请选择右侧数据记录，或在首页运行测试后自动归档。",
            summary_card,
        )
        self.share_summary_label.setWordWrap(True)
        sum_layout.addWidget(self.share_summary_label, 1)

        self.share_ack_button = QtRoundedButton(
            "已阅确认",
            variant="connected",
            width=74,
            height=26,
            command=self._acknowledge_selected_share,
            parent=summary_card,
        )
        self.share_ack_button.setVisible(False)
        sum_layout.addWidget(self.share_ack_button)

        self.share_feedback_button = QtRoundedButton(
            "提反馈",
            variant="secondary",
            width=60,
            height=26,
            command=self._open_feedback_for_selected_record,
            parent=summary_card,
        )
        self.share_feedback_button.setToolTip("针对当前选中的测试记录提交数据工程反馈")
        sum_layout.addWidget(self.share_feedback_button)

        self.share_export_excel_button = QtRoundedButton(
            "导出Excel",
            variant="secondary",
            width=72,
            height=26,
            command=self._export_selected_share_record_excel,
            parent=summary_card,
        )
        self.share_export_excel_button.setToolTip("将当前选中的测试记录与曲线导出为 Excel 文件")
        sum_layout.addWidget(self.share_export_excel_button)

        self.share_reset_view_button = QtRoundedButton(
            "复位视图",
            variant="secondary",
            width=72,
            height=26,
            command=lambda: self.share_chart_widget.reset_view(),
            parent=summary_card,
        )
        sum_layout.addWidget(self.share_reset_view_button)
        center_layout.addWidget(summary_card, 0)

        self.share_chart_widget = QtChartWidget(
            max_points=self.MAX_DRAW_POINTS,
            ui_font_family=self._ui_font_family,
            theme=self.current_theme,
            parent=center_col,
        )
        self.share_chart_widget.zoomStateChanged.connect(
            lambda zoomed: self.share_reset_view_button.set_variant("nav_active" if zoomed else "secondary")
        )
        center_layout.addWidget(self.share_chart_widget, 1)

        action_card = QFrame(center_col)
        action_card.setProperty("card", True)
        act_layout = QVBoxLayout(action_card)
        act_layout.setContentsMargins(10, 8, 10, 8)
        act_layout.setSpacing(6)

        # Row A：工艺备注（仅归属当前测试记录，分享附言绝不覆盖它）
        note_row = QHBoxLayout()
        note_row.setSpacing(8)
        note_cap = QLabel("工艺备注", action_card)
        note_cap.setProperty("role", "section")
        self.share_record_note_edit = QLineEdit(action_card)
        self.share_record_note_edit.setPlaceholderText("为当前数据记录填写工艺备注（如炉号、批次说明，与分享附言独立）…")
        self.share_save_note_button = QtRoundedButton(
            "保存备注",
            variant="secondary",
            width=78,
            height=28,
            command=self._save_selected_record_note,
            parent=action_card,
        )
        note_row.addWidget(note_cap)
        note_row.addWidget(self.share_record_note_edit, 1)
        note_row.addWidget(self.share_save_note_button)
        act_layout.addLayout(note_row)

        # Row B：多选接收人胶囊（支持同时发给多名同事 + 上传总后台，兼容下拉快选）
        recip_row = QHBoxLayout()
        recip_row.setSpacing(8)
        target_cap = QLabel("分享给", action_card)
        target_cap.setProperty("role", "muted")
        self.share_target_combo = QtStyledComboBox(action_card, theme=self.current_theme)
        self.share_target_combo.addItems(list(DEFAULT_ENGINEERS))
        self.share_target_combo.setFixedWidth(104)
        self.share_target_combo.currentTextChanged.connect(self._on_share_target_combo_changed)
        self._styled_combos.append(self.share_target_combo)

        self._share_recip_box = QWidget(action_card)
        self._share_recip_layout = QHBoxLayout(self._share_recip_box)
        self._share_recip_layout.setContentsMargins(0, 0, 0, 0)
        self._share_recip_layout.setSpacing(8)

        self.share_upload_hub_check = QtRoundedCheckBox(
            "公开到团队共享库",
            action_card,
            theme=self.current_theme,
        )
        self.share_upload_hub_check.setToolTip("所有测试默认已自动存入总后台数据库；勾选后将对全员公开展示在「团队共享库」")
        recip_row.addWidget(target_cap)
        recip_row.addWidget(self.share_target_combo)
        recip_row.addWidget(self._share_recip_box, 1)
        recip_row.addWidget(self.share_upload_hub_check)
        act_layout.addLayout(recip_row)

        # Row C：独立分享附言（仅写入分享流转，不污染记录备注）+ 发送/批量发送按钮
        send_row = QHBoxLayout()
        send_row.setSpacing(8)
        msg_cap = QLabel("分享附言", action_card)
        msg_cap.setProperty("role", "muted")
        self.share_message_edit = QLineEdit(action_card)
        self.share_message_edit.setPlaceholderText("给同事的附言（可选，如：这片 I75 偏高请复核，不会覆盖原工艺备注）…")
        self.share_send_button = QtRoundedButton(
            "发送分享",
            variant="accent",
            width=96,
            height=28,
            command=self._send_selected_record_share,
            parent=action_card,
        )
        send_row.addWidget(msg_cap)
        send_row.addWidget(self.share_message_edit, 1)
        send_row.addWidget(self.share_send_button)
        act_layout.addLayout(send_row)

        self.share_status_label = QLabel(
            "提示：勾选右侧多条记录可「叠加对比」曲线或「批量发送分享」给多位同事。",
            action_card,
        )
        self.share_status_label.setProperty("role", "muted")
        self.share_status_label.setWordWrap(True)
        act_layout.addWidget(self.share_status_label)
        center_layout.addWidget(action_card, 0)
        layout.addWidget(center_col, 1)

        # 右侧：搜索栏（日期 / 备注 / 批次 / 产品编号 / 隐藏模拟器）+ 批量勾选与叠加对比 + 数据记录列表
        right_card = QFrame(parent)
        right_card.setProperty("card", True)
        right_card.setFixedWidth(322)
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(10, 8, 10, 8)
        right_layout.setSpacing(6)

        rec_head = QHBoxLayout()
        rec_title = QLabel("数据记录", right_card)
        rec_title.setProperty("role", "section")
        self.share_records_count_label = QLabel("0 条", right_card)
        self.share_records_count_label.setProperty("role", "muted")
        rec_head.addWidget(rec_title)
        rec_head.addStretch(1)
        rec_head.addWidget(self.share_records_count_label)
        right_layout.addLayout(rec_head)

        # 同事视角方向切换条（点击具体同事时显示：清晰区分「TA发给我的」与「我发给TA的」）
        self._share_dir_bar = QWidget(right_card)
        dir_layout = QHBoxLayout(self._share_dir_bar)
        dir_layout.setContentsMargins(0, 0, 0, 0)
        dir_layout.setSpacing(4)
        self._share_dir_buttons: dict[str, QtRoundedButton] = {}
        for d_key, d_lbl in (("all", "全部互动"), ("from_them", "TA发给我"), ("sent_to_them", "我发给TA")):
            btn = QtRoundedButton(
                d_lbl,
                variant="nav_active" if d_key == "all" else "secondary",
                height=24,
                command=lambda k=d_key: self._set_colleague_direction(k),
                parent=self._share_dir_bar,
            )
            dir_layout.addWidget(btn, 1)
            self._share_dir_buttons[d_key] = btn
        self._share_dir_bar.setVisible(False)
        right_layout.addWidget(self._share_dir_bar)

        self.share_search_edit = QLineEdit(right_card)
        self.share_search_edit.setPlaceholderText("搜索 产品编号 / 批次 / 备注 / 日期…")
        self.share_search_edit.textChanged.connect(lambda _t: self._refresh_share_records())
        right_layout.addWidget(self.share_search_edit)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.share_date_combo = QtStyledComboBox(right_card, theme=self.current_theme)
        self.share_date_combo.setEditable(True)
        self.share_date_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.share_date_combo.addItems(["全部日期", "今天", "近7天", "近30天"])
        self.share_date_combo.currentTextChanged.connect(lambda _t: self._refresh_share_records())
        self._styled_combos.append(self.share_date_combo)

        self.share_hide_sim_check = QtRoundedCheckBox("隐藏模拟", right_card, theme=self.current_theme)
        self.share_hide_sim_check.setChecked(bool(self.app_settings.server.hide_simulator_in_share))
        self.share_hide_sim_check.setToolTip("隐藏模拟器调试产生的记录，仅显示真实串口高压测试")
        self.share_hide_sim_check.toggled.connect(self._on_share_hide_sim_toggled)

        self.share_clear_filter_button = QtRoundedButton(
            "清空",
            variant="secondary",
            width=48,
            height=26,
            command=self._clear_share_filters,
            parent=right_card,
        )
        filter_row.addWidget(self.share_date_combo, 1)
        filter_row.addWidget(self.share_hide_sim_check)
        filter_row.addWidget(self.share_clear_filter_button)
        right_layout.addLayout(filter_row)

        batch_row = QHBoxLayout()
        batch_row.setSpacing(6)
        self.share_compare_button = QtRoundedButton(
            "叠加对比 (0)",
            variant="secondary",
            height=25,
            command=self._compare_checked_records,
            parent=right_card,
        )
        self.share_compare_button.setToolTip("勾选下方 2~5 条测试记录，在同一张曲线图上叠画对比批次一致性")
        self.share_clear_compare_button = QtRoundedButton(
            "单图",
            variant="secondary",
            width=50,
            height=25,
            command=self._clear_compare_overlay,
            parent=right_card,
        )
        self.share_select_all_button = QtRoundedButton(
            "全选",
            variant="secondary",
            width=50,
            height=25,
            command=self._toggle_select_all_share_records,
            parent=right_card,
        )
        batch_row.addWidget(self.share_compare_button, 1)
        batch_row.addWidget(self.share_clear_compare_button)
        batch_row.addWidget(self.share_select_all_button)
        right_layout.addLayout(batch_row)

        self.share_records_list = QListWidget(right_card)
        self.share_records_list.setWordWrap(True)
        self.share_records_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.share_records_list.currentItemChanged.connect(self._on_share_record_selected)
        self.share_records_list.itemChanged.connect(self._on_share_record_check_changed)
        right_layout.addWidget(self.share_records_list, 1)
        layout.addWidget(right_card, 0)

        self._refresh_share_page()

    def _quick_share_current_session(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or not coordinator.samples:
            self.show_page("share")
            return
        if not self._latest_record_id or self.collab_store.get_record(self._latest_record_id) is None:
            self._archive_completed_run(coordinator)
        self._share_selected_person = SELF_PERSON_LABEL
        self.show_page("share")
        self._refresh_share_page(select_record_id=self._latest_record_id)
        self._set_share_status("已定位至本轮测试记录：勾选目标同事后点「发送分享」即可一键发出。", "ok")

    def _archive_completed_run(self, coordinator: TestCoordinator) -> None:
        if not coordinator.samples:
            return
        # 按 SESSION + 采样点数防重，彻底杜绝同一轮测试被重复收录
        sess_code = coordinator._session or "-"
        dup = self.collab_store.find_record_by_session(sess_code, len(coordinator.samples))
        if dup is not None:
            self._latest_record_id = str(dup.get("record_id") or "")
            if self._current_page == "share":
                self._refresh_share_page(select_record_id=self._latest_record_id)
            return
        final = coordinator.final_result
        calc_pts = [
            MeasurementPoint(
                voltage_v=s.voltage_v,
                current_ua=s.current_ua,
                out=s.out,
                v_status=s.v_status,
                i_status=s.i_status,
            )
            for s in coordinator.samples
        ]
        u01_dec = calculate_u01ma(calc_pts)
        alpha_dec = calculate_alpha(final.u1ma_v if final is not None else None, u01_dec)
        device_code = (self.app_settings.server.device_code or "").strip()
        record = self.collab_store.save_test_record(
            product_id=self.product_id_edit.text().strip(),
            batch_id=self.batch_id_edit.text().strip(),
            note=self.note_edit.text().strip(),
            u1ma_v=None if final is None or final.u1ma_v is None else float(final.u1ma_v),
            u01ma_v=None if u01_dec is None else float(u01_dec),
            alpha_val=None if alpha_dec is None else float(alpha_dec),
            v75_v=None if final is None or final.v75_v is None else float(final.v75_v),
            i75_ua=None if final is None or final.i75_ua is None else float(final.i75_ua),
            limit_ua=float(coordinator.config.limit),
            standard_run=self._is_standard_run(coordinator),
            result_state=coordinator.result_state,
            result_display=_RESULT_DISPLAY.get(coordinator.result_state, coordinator.result_state),
            stop_reason="" if final is None else (final.stop_reason or ""),
            safety=coordinator.safety,
            session=coordinator._session or "-",
            axis_mode=self.axis_mode,
            samples=coordinator.samples,
            run_mode=self.current_mode,
            device_code=device_code,
        )
        self._latest_record_id = record["record_id"]
        if self._current_page == "share":
            self._refresh_share_page(select_record_id=self._latest_record_id)
        # 模拟器隔离守卫：默认不自动上传模拟器调试数据至产线总后台（手动分享/勾选上传仍允许）
        if self.current_mode == self.MODE_SIMULATOR and not self.app_settings.server.auto_upload_simulator:
            return
        client = self._cloud_client(require_auth=True)
        if client is not None:
            rec_copy = dict(record)
            mode_copy = self.current_mode
            self._run_cloud_async(
                lambda: client.upsert_record(rec_copy, run_mode=mode_copy),
                lambda res: self._on_auto_archive_uploaded(rec_copy["record_id"], res),
            )

    def _sync_home_note_to_latest_record(self) -> None:
        if not self._latest_record_id:
            return
        self.collab_store.update_record_note(self._latest_record_id, self.note_edit.text())
        if self._current_page == "share":
            self._refresh_share_records(keep_record_id=self._share_selected_record_id)

    def _archive_current_home_session_manual(self) -> None:
        coordinator = self.coordinator
        if coordinator is None or not coordinator.samples:
            self.share_status_label.setText("当前首页暂无已采集样本，请先在首页运行一轮测试。")
            self.share_status_label.setStyleSheet(f"color: {self._palette()['warn']}; font-size: 8.5pt;")
            return
        self._archive_completed_run(coordinator)
        self._share_selected_person = SELF_PERSON_LABEL
        self._refresh_share_page(select_record_id=self._latest_record_id)
        self.share_status_label.setText("已收录当前首页测试数据到「我自己」记录列表。")
        self.share_status_label.setStyleSheet(f"color: {self._palette()['ok']}; font-weight: bold; font-size: 8.5pt;")

    def _clear_share_filters(self) -> None:
        self.share_search_edit.blockSignals(True)
        self.share_search_edit.clear()
        self.share_search_edit.blockSignals(False)
        self.share_date_combo.blockSignals(True)
        self.share_date_combo.setCurrentText("全部日期")
        self.share_date_combo.blockSignals(False)
        self._refresh_share_records()

    def _share_people_roster(self) -> list[str]:
        me_name = str((self._cloud_user or {}).get("display_name") or "").strip()
        cols = [
            n
            for n in self._cloud_colleagues
            if n and n not in (
                SELF_PERSON_LABEL, "我自己", RECEIVED_SHARES_LABEL, SENT_SHARES_LABEL,
                ALL_COLLEAGUES_LABEL, HUB_TARGET_LABEL, "总后台", me_name,
            )
        ]
        if not cols:
            cols = [n for n in COLLEAGUE_ENGINEERS if n != me_name]
        return [SELF_PERSON_LABEL, RECEIVED_SHARES_LABEL, SENT_SHARES_LABEL, HUB_TARGET_LABEL, *cols]

    def _set_colleague_direction(self, direction: str) -> None:
        self._share_colleague_dir = direction
        for k, btn in self._share_dir_buttons.items():
            btn.set_variant("nav_active" if k == direction else "secondary")
        self._refresh_share_records()

    def _rebuild_share_recipient_checks(self, eng_targets: list[str]) -> None:
        prev_checked = {cb.text() for cb in self._share_recipient_checks if cb.isChecked()}
        if not prev_checked and self.app_settings.server.last_share_recipients:
            prev_checked = set(self.app_settings.server.last_share_recipients)
        while self._share_recip_layout.count():
            item = self._share_recip_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._share_recipient_checks.clear()
        for name in eng_targets[:5]:
            cb = QtRoundedCheckBox(name, self._share_recip_box, theme=self.current_theme)
            cb.setChecked(name in prev_checked)
            self._share_recip_layout.addWidget(cb)
            self._share_recipient_checks.append(cb)
        self._share_recip_layout.addStretch(1)

    def _on_share_target_combo_changed(self, text: str) -> None:
        chosen = str(text or "").strip()
        if not chosen:
            return
        for cb in self._share_recipient_checks:
            if cb.text() == chosen:
                cb.setChecked(True)

    def _on_share_hide_sim_toggled(self, checked: bool) -> None:
        self.app_settings.server.hide_simulator_in_share = bool(checked)
        self._persist_settings()
        self._refresh_share_page()

    def _selected_share_recipients(self) -> list[str]:
        picked = [cb.text().strip() for cb in self._share_recipient_checks if cb.isChecked() and cb.text().strip()]
        if not picked:
            combo_val = self.share_target_combo.currentText().strip()
            if combo_val:
                picked = [combo_val]
        return picked

    def _checked_share_record_ids(self) -> list[str]:
        ids: list[str] = []
        for idx in range(self.share_records_list.count()):
            item = self.share_records_list.item(idx)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                rid = str(item.data(Qt.ItemDataRole.UserRole) or "")
                if rid:
                    ids.append(rid)
        return ids

    def _on_share_record_check_changed(self, _item: QListWidgetItem) -> None:
        cnt = len(self._checked_share_record_ids())
        self.share_compare_button.setText(f"叠加对比 ({cnt})")
        self.share_send_button.setText(f"批量分享 ({cnt})" if cnt > 1 else "发送分享")

    def _toggle_select_all_share_records(self) -> None:
        total = self.share_records_list.count()
        if total == 0:
            return
        checked_now = len(self._checked_share_record_ids())
        target_state = Qt.CheckState.Unchecked if checked_now == total else Qt.CheckState.Checked
        self.share_records_list.blockSignals(True)
        for i in range(total):
            it = self.share_records_list.item(i)
            if it is not None:
                it.setCheckState(target_state)
        self.share_records_list.blockSignals(False)
        self._on_share_record_check_changed(self.share_records_list.item(0))

    def _compare_checked_records(self) -> None:
        checked_ids = self._checked_share_record_ids()
        if len(checked_ids) < 2:
            self._set_share_status("请至少在右侧勾选 2 条测试记录（最多 5 条）再进行曲线叠加对比。", "warn")
            return
        target_ids = checked_ids[:5]
        series: list[dict] = []
        missing_uids: list[str] = []
        for rid in target_ids:
            rec = self.collab_store.get_record(rid)
            if rec is None:
                continue
            pts = record_samples_as_objects(rec)
            if not pts and int(rec.get("sample_count") or 0) > 0:
                missing_uids.append(rid)
                continue
            pid = rec.get("product_id") or rid[:6]
            u1 = f"{rec['u1ma_v']:.1f}V" if rec.get("u1ma_v") is not None else "-"
            i75 = f"{rec['i75_ua']:.1f}µA" if rec.get("i75_ua") is not None else "-"
            series.append({"label": f"{pid} ({u1} / {i75})", "samples": pts})

        if missing_uids and self._cloud_client(require_auth=True) is not None:
            client = self._cloud_client(require_auth=True)
            assert client is not None
            self._set_share_status(f"正在补拉 {len(missing_uids)} 条云端记录的完整曲线用于对比…", "muted")

            def _work():
                fetched = 0
                for uid in missing_uids:
                    res = client.get_record_detail(uid)
                    if res.ok and res.data:
                        item = res.data.get("item") or {}
                        pts = item.get("samples") or []
                        if pts:
                            self.collab_store.update_record_samples(uid, pts, sample_count=int(item.get("sample_count") or len(pts)))
                            fetched += 1
                return fetched

            self._run_cloud_async(_work, lambda _n: self._compare_checked_records())
            return

        if len(series) < 2:
            self._set_share_status("勾选记录中不足 2 条包含有效采样曲线，无法叠加对比。", "warn")
            return
        self.share_chart_widget.set_overlay_curves(series, axis_mode=self.axis_mode)
        self.share_summary_label.setText(f"多曲线叠加对比模式：当前同屏对比 {len(series)} 条氧化锌电阻片 V-I 曲线（点「单图」返回单条视图）。")
        self._set_share_status(f"已叠画 {len(series)} 条曲线进行一致性/漂移对比。", "ok")

    def _clear_compare_overlay(self) -> None:
        self.share_chart_widget.clear_overlay_curves()
        if self._share_selected_record_id:
            self._load_share_record_into_center(self.collab_store.get_record(self._share_selected_record_id))

    def _acknowledge_selected_share(self) -> None:
        if not self._share_selected_record_id:
            return
        sh = self.collab_store.get_received_share_for_record(self._share_selected_record_id)
        if sh is None:
            return
        share_id = int(sh.get("id") or 0)
        self.collab_store.mark_received_share_read(share_id)
        self.share_ack_button.setVisible(False)
        self._unread_share_count = max(0, self._unread_share_count - 1)
        self._update_unread_badge_ui()
        client = self._cloud_client(require_auth=True)
        if client is not None and share_id > 0:
            self._run_cloud_async(lambda: client.acknowledge_share(share_id), None)
        self._refresh_share_page(select_record_id=self._share_selected_record_id)
        self._set_share_status("已标记该分享记录为「已阅确认」。", "ok")

    def _open_feedback_for_selected_record(self) -> None:
        rec = self.collab_store.get_record(self._share_selected_record_id) if self._share_selected_record_id else None
        self.open_feedback_dialog(record_override=rec)

    def _export_selected_share_record_excel(self) -> None:
        if not self._share_selected_record_id:
            self._set_share_status("请先选择一条测试记录后再导出 Excel。", "warn")
            return
        rec = self.collab_store.get_record(self._share_selected_record_id)
        if rec is None:
            return
        pid = (rec.get("product_id") or rec.get("record_id") or "record").replace("/", "_")
        default_dir = Path.home() / "Desktop"
        if not default_dir.is_dir():
            default_dir = self.paths.results_dir
        default_name = f"U1mA测试数据_{pid}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出测试记录 Excel",
            str(default_dir / default_name),
            "Excel 工作簿 (*.xlsx)",
        )
        if not file_path:
            return
        try:
            from openpyxl import Workbook
            wb = Workbook()
            ws1 = wb.active
            ws1.title = "测试概要"
            ws1.append(["字段", "数值"])
            for k, v in (
                ("记录单号", rec.get("record_id", "")),
                ("归属人", rec.get("owner_display") or rec.get("owner", "")),
                ("产品编号", rec.get("product_id", "")),
                ("批次号", rec.get("batch_id", "")),
                ("工艺备注", rec.get("note", "")),
                ("U1mA (V)", rec.get("u1ma_v") if rec.get("u1ma_v") is not None else "-"),
                ("0.75 U1mA (V)", rec.get("v75_v") if rec.get("v75_v") is not None else "-"),
                ("I75 (µA)", rec.get("i75_ua") if rec.get("i75_ua") is not None else "-"),
                ("结果判定", rec.get("result_display", "")),
                ("运行模式", rec.get("run_mode", "真实串口")),
                ("测试时间", rec.get("created_at", "")),
            ):
                ws1.append([k, v])
            ws2 = wb.create_sheet("采样数据")
            ws2.append(["序号", "电压_V", "电流_uA", "OUT", "SEQ"])
            for idx, row in enumerate(rec.get("samples") or [], start=1):
                if isinstance(row, (list, tuple)) and len(row) >= 2:
                    ws2.append([idx, row[0], row[1], row[2] if len(row) > 2 else idx, row[3] if len(row) > 3 else idx])
            wb.save(file_path)
            self._set_share_status(f"已导出 Excel：{Path(file_path).name}", "ok")
        except Exception as exc:
            self._set_share_status(f"导出 Excel 失败：{exc}", "err")

    def _update_unread_badge_ui(self) -> None:
        if self._unread_share_count > 0:
            self.share_data_button.setText(f"分享数据({self._unread_share_count})")
        else:
            self.share_data_button.setText("分享数据")

    def _poll_unread_shares_async(self) -> None:
        client = self._cloud_client(require_auth=True)
        if client is None:
            return

        def _work():
            cnt_res = client.get_unread_share_count()
            sh_res = client.list_shares(direction="received", page_size=50)
            return (cnt_res, sh_res)

        def _done(payload) -> None:
            if not isinstance(payload, tuple):
                return
            cnt_res, sh_res = payload
            if getattr(sh_res, "ok", False) and sh_res.data:
                self.collab_store.save_received_shares(sh_res.data.get("items") or [])
            if getattr(cnt_res, "ok", False) and cnt_res.data:
                new_cnt = int(cnt_res.data.get("unread_count") or 0)
                if new_cnt != self._unread_share_count:
                    self._unread_share_count = new_cnt
                    self._update_unread_badge_ui()
                    if self._current_page == "share":
                        self._refresh_share_page()

        self._run_cloud_async(_work, _done)

    def _refresh_share_page(self, *, select_record_id: str | None = None) -> None:
        roster = self._share_people_roster()
        hide_sim = bool(self.share_hide_sim_check.isChecked()) if hasattr(self, "share_hide_sim_check") else False
        self.share_people_list.blockSignals(True)
        self.share_people_list.clear()
        selected_row = 0
        special_items = (SELF_PERSON_LABEL, RECEIVED_SHARES_LABEL, SENT_SHARES_LABEL, HUB_TARGET_LABEL, ALL_COLLEAGUES_LABEL)
        for idx, person in enumerate(roster):
            if person == SELF_PERSON_LABEL:
                cnt = len(self.collab_store.query_records(person=person, exclude_simulator=hide_sim))
                label = f"★ 我的测试 ({cnt})"
            elif person == RECEIVED_SHARES_LABEL:
                cnt = len(self.collab_store.query_records(person=person, exclude_simulator=hide_sim))
                unread_tag = f" · {self._unread_share_count}未读" if self._unread_share_count > 0 else ""
                label = f"📥 收到分享 ({cnt}{unread_tag})"
            elif person == SENT_SHARES_LABEL:
                cnt = len(self.collab_store.query_records(person=person, exclude_simulator=hide_sim))
                label = f"📤 我发出的 ({cnt})"
            elif person == HUB_TARGET_LABEL:
                cnt = len(self.collab_store.query_records(person=person, exclude_simulator=hide_sim))
                label = f"☁ 团队共享库 ({cnt})"
            else:
                recv_c, sent_c = self.collab_store.get_colleague_share_counts(person, exclude_simulator=hide_sim)
                label = f"● {person} (收{recv_c} / 发{sent_c})"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, person)
            if person not in special_items:
                item.setToolTip(f"收{recv_c}：TA 分享给我的记录数；发{sent_c}：我分享给 TA 的记录数")
            self.share_people_list.addItem(item)
            if person == self._share_selected_person:
                selected_row = idx
        self.share_people_list.setCurrentRow(selected_row)
        self.share_people_list.blockSignals(False)

        # 同步更新「分享给」工程师下拉框与多选接收人胶囊
        current_target = self.share_target_combo.currentText()
        eng_targets = [n for n in roster if n not in special_items] + [ALL_COLLEAGUES_LABEL]
        self.share_target_combo.blockSignals(True)
        self.share_target_combo.clear()
        self.share_target_combo.addItems(eng_targets)
        if current_target in eng_targets:
            self.share_target_combo.setCurrentText(current_target)
        self.share_target_combo.blockSignals(False)
        self._rebuild_share_recipient_checks(eng_targets)

        pending_cnt = len(self.collab_store.pending_shares())
        self.share_queue_badge_label.setText(f"待同步队列：{pending_cnt} 条")
        self._refresh_share_records(keep_record_id=select_record_id or self._share_selected_record_id)

    def _on_share_person_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        person = str(current.data(Qt.ItemDataRole.UserRole) or SELF_PERSON_LABEL)
        self._share_selected_person = person
        is_colleague = person not in (SELF_PERSON_LABEL, RECEIVED_SHARES_LABEL, SENT_SHARES_LABEL, HUB_TARGET_LABEL, ALL_COLLEAGUES_LABEL)
        self._share_dir_bar.setVisible(is_colleague)
        if not is_colleague:
            self._share_colleague_dir = "all"
        if is_colleague:
            self.share_target_combo.setCurrentText(person)
        self._refresh_share_records()

    def _refresh_share_records(self, *, keep_record_id: str | None = None) -> None:
        hide_sim = bool(self.share_hide_sim_check.isChecked()) if hasattr(self, "share_hide_sim_check") else False
        is_colleague = self._share_selected_person not in (
            SELF_PERSON_LABEL, RECEIVED_SHARES_LABEL, SENT_SHARES_LABEL, HUB_TARGET_LABEL, ALL_COLLEAGUES_LABEL
        )
        self._share_dir_bar.setVisible(is_colleague)
        records = self.collab_store.query_records(
            person=self._share_selected_person,
            keyword=self.share_search_edit.text(),
            date_filter=self.share_date_combo.currentText(),
            exclude_simulator=hide_sim,
            colleague_direction=self._share_colleague_dir if is_colleague else "all",
        )
        received_map = {str(s.get("record_uid") or ""): s for s in self.collab_store.list_received_shares()}
        self.share_records_count_label.setText(f"{self._share_selected_person} · {len(records)} 条")
        self.share_records_list.blockSignals(True)
        self.share_records_list.clear()
        target_row = 0 if records else -1
        for idx, rec in enumerate(records):
            rid = str(rec.get("record_id") or "")
            pid = rec.get("product_id") or "未填产品"
            bid = rec.get("batch_id") or "-"
            u1 = f"{rec['u1ma_v']:.1f}V" if rec.get("u1ma_v") is not None else "-"
            dt = rec.get("created_at") or ""
            res = rec.get("result_display") or "-"
            mode_tag = " [模拟]" if str(rec.get("run_mode") or "") == "模拟器" else ""
            shared = list(rec.get("shared_to") or [])
            if rec.get("uploaded_to_hub"):
                shared.append("团队共享")
            recv_info = received_map.get(rid)
            if recv_info is not None and (
                self._share_selected_person == RECEIVED_SHARES_LABEL
                or (is_colleague and recv_info.get("sender_name") == self._share_selected_person)
            ):
                unread_s = "·未读" if recv_info.get("read_status") == "UNREAD" else "·已阅"
                share_tag = f"  ← {recv_info.get('sender_name', '同事')}{unread_s}"
                extra_msg = str(recv_info.get("share_note") or "").strip()
            else:
                share_tag = f"  → {'/'.join(shared)}" if shared else ""
                extra_msg = ""
            note = (rec.get("note") or "").strip()
            line1 = f"{pid} · 批次 {bid}   [{u1}]{mode_tag}"
            line2 = f"{dt} · {res}{share_tag}"
            text = f"{line1}\n{line2}"
            if note:
                text += f"\n备注：{note}"
            if extra_msg and extra_msg != note:
                text += f"\n附言：{extra_msg}"
            item = QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, rid)
            self.share_records_list.addItem(item)
            if keep_record_id and rid == keep_record_id:
                target_row = idx
        self.share_compare_button.setText("叠加对比 (0)")
        self.share_send_button.setText("发送分享")
        if target_row >= 0:
            self.share_records_list.setCurrentRow(target_row)
            self.share_records_list.blockSignals(False)
            self._load_share_record_into_center(records[target_row])
        else:
            self.share_records_list.blockSignals(False)
            self._load_share_record_into_center(None)

    def _on_share_record_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            self._load_share_record_into_center(None)
            return
        record_id = str(current.data(Qt.ItemDataRole.UserRole) or "")
        self._load_share_record_into_center(self.collab_store.get_record(record_id))

    def _load_share_record_into_center(self, record: dict | None) -> None:
        if record is None:
            self._share_selected_record_id = None
            self.share_summary_label.setText(
                f"「{self._share_selected_person}」下暂无匹配的数据记录（可在首页运行测试或清空搜索条件）。"
            )
            self.share_record_note_edit.clear()
            self.share_record_note_edit.setEnabled(False)
            self.share_save_note_button.setEnabled(False)
            self.share_send_button.setEnabled(False)
            self.share_ack_button.setVisible(False)
            self.share_feedback_button.setEnabled(False)
            self.share_export_excel_button.setEnabled(False)
            self.share_chart_widget.update_chart(
                samples=[],
                limit=1000.0,
                axis_mode=self.axis_mode,
                standard_run=True,
                u1ma_v=None,
                v75_v=None,
                i75_ua=None,
            )
            self.share_chart_widget.set_run_progress(0, "无数据")
            return

        self._share_selected_record_id = str(record.get("record_id") or "")
        pid = record.get("product_id") or "未填产品"
        bid = record.get("batch_id") or "未填批次"
        u1 = f"{record['u1ma_v']:.2f} V" if record.get("u1ma_v") is not None else "-"
        i75 = f"{record['i75_ua']:.2f} µA" if record.get("i75_ua") is not None else "-"
        alpha_txt = f" · α {record['alpha_val']:.1f}" if record.get("alpha_val") is not None else ""
        dev_txt = f" · 机台 {record['device_code']}" if record.get("device_code") else ""
        dt = record.get("created_at") or "-"
        res = record.get("result_display") or "-"
        shared = list(record.get("shared_to") or [])
        if record.get("uploaded_to_hub"):
            shared.append("总后台")
        shared_txt = f" | 已分享：{'、'.join(shared)}" if shared else ""
        self.share_summary_label.setText(
            f"产品 {pid} · 批次 {bid}{dev_txt}  |  U1mA {u1} · I75 {i75}{alpha_txt}  |  {res}  |  {dt}{shared_txt}"
        )
        self.share_record_note_edit.setEnabled(True)
        self.share_save_note_button.setEnabled(True)
        self.share_send_button.setEnabled(True)
        self.share_feedback_button.setEnabled(True)
        self.share_export_excel_button.setEnabled(True)
        recv_sh = self.collab_store.get_received_share_for_record(self._share_selected_record_id)
        self.share_ack_button.setVisible(bool(recv_sh and recv_sh.get("read_status") == "UNREAD"))
        self.share_record_note_edit.setText(str(record.get("note") or ""))

        samples = record_samples_as_objects(record)
        self.share_chart_widget.update_chart(
            samples=samples,
            limit=float(record.get("limit_ua") or 1000.0),
            axis_mode=str(record.get("axis_mode") or "电流-电压"),
            standard_run=bool(record.get("standard_run", True)),
            u1ma_v=record.get("u1ma_v"),
            v75_v=record.get("v75_v"),
            i75_ua=record.get("i75_ua"),
        )
        self.share_chart_widget.set_run_progress(100 if samples else 0, f"共 {record.get('sample_count', len(samples))} 点")

        # 若为云端拉取的摘要记录且本地尚无采样点，异步按主键拉取完整曲线并回填展示
        if not samples and int(record.get("sample_count") or 0) > 0:
            client = self._cloud_client(require_auth=True)
            rec_uid = self._share_selected_record_id
            if client is not None and rec_uid:
                self._set_share_status("正在从总后台加载该记录 V-I 曲线…", "muted")

                def _fetch():
                    return client.get_record_detail(rec_uid)

                def _done(res) -> None:
                    if not res.ok or not res.data:
                        return
                    item = res.data.get("item") or {}
                    pts = item.get("samples") or []
                    if pts:
                        updated_rec = self.collab_store.update_record_samples(
                            rec_uid, pts, sample_count=int(item.get("sample_count") or len(pts))
                        )
                        if updated_rec is not None and self._share_selected_record_id == rec_uid:
                            self._load_share_record_into_center(updated_rec)
                            self._set_share_status(f"已从总后台加载完整曲线（{len(pts)} 点）。", "ok")

                self._run_cloud_async(_fetch, _done)

    def _set_share_status(self, text: str, tone: str = "muted") -> None:
        self._share_status_tone = tone
        p = self._palette()
        color = {"ok": p["ok"], "warn": p["warn"], "err": p["err"]}.get(tone, p["text_muted"])
        weight = "font-weight: bold; " if tone in ("ok", "warn", "err") else ""
        self.share_status_label.setText(text)
        self.share_status_label.setStyleSheet(f"color: {color}; {weight}font-size: 8.5pt;")

    def _run_cloud_callback(self, fn: object) -> None:
        if self._closed or not callable(fn):
            return
        try:
            fn()
        except Exception:
            pass

    def _run_cloud_async(self, work: Callable[[], object], on_done: Callable[[object], None] | None = None) -> None:
        def _runner() -> None:
            try:
                result = work()
            except Exception as exc:
                result = exc
            if on_done is not None and not self._closed:
                self._cloud_callback.emit(lambda r=result: on_done(r))

        threading.Thread(target=_runner, name="hv-cloud-worker", daemon=True).start()

    def _cloud_client(self, *, require_auth: bool = False) -> CloudBackendClient | None:
        srv = getattr(self.app_settings, "server", None)
        if srv is None or not srv.enabled or not srv.base_url:
            return None
        token = self._session_token or srv.auth_token.strip()
        api_key = srv.api_key.strip()
        if require_auth and not (token or api_key):
            return None
        eng_name = (
            (self._cloud_user or {}).get("display_name")
            or srv.display_name
            or srv.engineer_name
        )
        return CloudBackendClient(
            base_url=srv.base_url,
            api_key=api_key,
            engineer_name=eng_name,
            bearer_token=token,
        )

    def _update_account_button_ui(self) -> None:
        srv = self.app_settings.server
        if not srv.enabled:
            self.account_button.setText("离线模式")
            self.account_button.set_variant("secondary")
            self.account_button.setToolTip("当前为离线模式（点击配置并登录自建协作总后台）")
            self.my_data_button.setToolTip("网页后台下载个人数据（当前离线模式）")
            self.check_update_button.setToolTip("检查软件更新（当前离线模式）")
            return
        if not srv.base_url:
            self.account_button.setText("登录后台")
            self.account_button.set_variant("accent")
            self.account_button.setToolTip("尚未配置协作总后台地址（点击配置并登录）")
            self.my_data_button.setToolTip("请先配置协作总后台地址")
            self.check_update_button.setToolTip("请先配置更新服务器地址")
            return
        self.my_data_button.setToolTip(f"打开协作总后台网页下载个人数据（{srv.base_url}）")
        self.check_update_button.setToolTip(f"连接更新服务器检查新版本（{srv.base_url}）")
        if self._cloud_user is not None:
            name = str(self._cloud_user.get("display_name") or self._cloud_user.get("username") or "已登录")
            role = str(self._cloud_user.get("role") or "")
            self.account_button.setText(f"● {name[:6]}")
            self.account_button.set_variant("connected")
            self.account_button.setToolTip(f"已登录：{name}（{role}）· {srv.base_url}\n点击查看账号、修改密码或退出")
        else:
            self.account_button.setText("登录后台")
            self.account_button.set_variant("accent")
            status_hint = "服务器已连通" if self._cloud_online else "点击登录或配置服务器"
            self.account_button.setToolTip(f"登录协作总后台（{srv.base_url}）· {status_hint}")

    def _init_cloud_session_async(self) -> None:
        client = self._cloud_client(require_auth=False)
        if client is None:
            return

        def _work():
            health = client.health()
            user = None
            token_expired = False
            engineers: list[str] = []
            if health.ok:
                eng_res = client.list_engineers()
                if eng_res.ok and eng_res.data:
                    engineers = [
                        str(e.get("display_name") or "").strip()
                        for e in (eng_res.data.get("items") or [])
                        if e.get("display_name") and e.get("role") != "ADMIN"
                    ]
                if client.bearer_token:
                    me_res = client.me()
                    if me_res.ok and me_res.data and me_res.data.get("user"):
                        user = me_res.data["user"]
                    elif me_res.status_code == 401:
                        token_expired = True
            return (health.ok, user, token_expired, engineers)

        def _done(payload) -> None:
            if not isinstance(payload, tuple):
                return
            online, user, token_expired, engineers = payload
            self._cloud_online = bool(online)
            if online:
                self._check_updates_silently()
            if engineers:
                self._cloud_colleagues = engineers
            if user is not None:
                self._cloud_user = user
                self.app_settings.server.username = str(user.get("username") or "")
                self.app_settings.server.display_name = str(user.get("display_name") or "")
                self.app_settings.server.role = str(user.get("role") or "")
                self._append_log(
                    f"{self._timestamp()}  INFO,已自动恢复协作总后台会话：{user.get('display_name')} ({self.app_settings.server.base_url})"
                )
                self._sync_cloud_records_async(manual=False)
                self._flush_pending_queues_async(manual=False)
                self._poll_unread_shares_async()
                if not self._unread_poll_timer.isActive():
                    self._unread_poll_timer.start()
            elif token_expired:
                self._cloud_user = None
                self._session_token = ""
                self.app_settings.server.auth_token = ""
                self._unread_poll_timer.stop()
                self._unread_share_count = 0
                self._update_unread_badge_ui()
                self._persist_settings()
                self._append_log(f"{self._timestamp()}  WARNING,总后台登录会话已过期，请点击右上角「登录后台」重新登录")
            self._update_account_button_ui()
            self._refresh_share_page()

        self._run_cloud_async(_work, _done)

    def _refresh_clock_badge(self) -> None:
        if not hasattr(self, "ntp_clock_button") or self.ntp_clock_button is None:
            return
        st = global_clock.status()
        now_txt = global_clock.now_str("%Y-%m-%d %H:%M:%S")
        tag = "NTP" if (st.synced and not st.source.startswith("HUB")) else ("总后台" if st.synced else "本地")
        self.ntp_clock_button.setText(f"{now_txt} · {tag}")
        if st.synced:
            self.ntp_clock_button.setToolTip(
                f"权威时间来源：{st.source}\n"
                f"本机时钟偏差：{st.offset_ms:+.1f} ms（往返延迟 {st.rtt_ms:.0f} ms）\n"
                f"最近对时：{st.synced_at}（有效节点 {st.server_count} 台）\n"
                "内置阿里云 + 腾讯云 14 台 NTP 时间服务器，每 30 分钟自动校准；点击立即重对时"
            )
        else:
            self.ntp_clock_button.setToolTip(
                f"当前使用本机系统时钟（{st.last_error or '尚未完成对时'}）\n"
                "点击立即向阿里云 / 腾讯云 14 台 NTP 服务器对时"
            )

    def _sync_ntp_async(self, *, manual: bool = False) -> None:
        hub_url = self.app_settings.server.base_url if self.app_settings.server.enabled else ""
        if manual and hasattr(self, "ntp_clock_button"):
            self.ntp_clock_button.setText("正在向阿里/腾讯对时…")

        def _work():
            return global_clock.sync_now(hub_base_url=hub_url)

        def _done(st) -> None:
            self._refresh_clock_badge()
            if st is None:
                return
            if st.synced:
                self._append_log(
                    f"{self._timestamp()}  INFO,NTP 自动对时成功：{st.source}（偏差 {st.offset_ms:+.1f}ms，延迟 {st.rtt_ms:.0f}ms）"
                )
            elif manual:
                self._append_log(f"{self._timestamp()}  WARNING,NTP 对时失败：{st.last_error}")

        self._run_cloud_async(_work, _done)

    def _check_updates_silently(self) -> None:
        client = self._cloud_client(require_auth=False)
        if client is None:
            return

        def _work():
            return client.check_updates(current_version=SOFTWARE_VERSION, protocol_version=PROTOCOL_VERSION)

        def _done(res) -> None:
            if not getattr(res, "ok", False) or not res.data:
                return
            if res.data.get("has_update") and res.data.get("latest"):
                latest = res.data["latest"]
                ver = str(latest.get("version") or "")
                self.check_update_button.setText(f"● V{ver}")
                self.check_update_button.set_variant("accent")
                self.check_update_button.setToolTip(f"发现新版本 V{ver}，点击查看更新日志并一键下载")
                self._append_log(f"{self._timestamp()}  INFO,检测到新版本 V{ver}，可点击右上角「● V{ver}」下载更新")

        self._run_cloud_async(_work, _done)

    def _on_auto_archive_uploaded(self, record_uid: str, res: object) -> None:
        if getattr(res, "ok", False):
            self.collab_store.mark_record_synced(record_uid)
            self._append_log(f"{self._timestamp()}  INFO,测试记录已自动归档至总后台(#{record_uid})")

    def _sync_cloud_records_async(self, *, manual: bool = False) -> None:
        client = self._cloud_client(require_auth=True)
        if client is None:
            if manual:
                if self.app_settings.server.enabled:
                    self._set_share_status("请先点击右上角「登录后台」后再刷新云端数据。", "warn")
                    self.open_login_dialog()
                else:
                    self._set_share_status("当前为离线模式，请在「设置 → 云端」中开启总后台连接。", "warn")
            return
        if manual:
            self._set_share_status("正在从协作总后台同步工程师名单与测试记录…", "muted")

        def _work():
            eng_res = client.list_engineers()
            rec_res = client.list_records(scope="all", page=1, page_size=100)
            sh_res = client.list_shares(direction="received", page_size=50)
            cnt_res = client.get_unread_share_count()
            return (eng_res, rec_res, sh_res, cnt_res)

        def _done(payload) -> None:
            if not isinstance(payload, tuple):
                return
            eng_res, rec_res, sh_res, cnt_res = payload
            if getattr(sh_res, "ok", False) and sh_res.data:
                self.collab_store.save_received_shares(sh_res.data.get("items") or [])
            if getattr(cnt_res, "ok", False) and cnt_res.data:
                self._unread_share_count = int(cnt_res.data.get("unread_count") or 0)
                self._update_unread_badge_ui()
            if eng_res.ok and eng_res.data:
                names = [
                    str(e.get("display_name") or "").strip()
                    for e in (eng_res.data.get("items") or [])
                    if e.get("display_name") and e.get("role") != "ADMIN"
                ]
                if names:
                    self._cloud_colleagues = names
            if rec_res.ok and rec_res.data:
                items = rec_res.data.get("items") or []
                cur_name = str((self._cloud_user or {}).get("display_name") or "")
                cnt = self.collab_store.merge_remote_records(items, current_user_name=cur_name)
                self._refresh_share_page()
                if manual:
                    self._set_share_status(f"云端同步完成：已拉取 {cnt} 条记录。", "ok")
            elif manual:
                err = getattr(rec_res, "error", "网络异常")
                self._set_share_status(f"拉取云端数据失败：{err}", "warn")

        self._run_cloud_async(_work, _done)

    def _flush_pending_queues_async(self, *, manual: bool = False) -> None:
        client = self._cloud_client(require_auth=True)
        if client is None:
            if manual:
                self._set_share_status("请先登录协作总后台后再同步待发送队列。", "warn")
            return
        pending_recs = self.collab_store.unsynced_records(
            include_simulator=bool(self.app_settings.server.auto_upload_simulator),
            limit=20,
        )
        pending_shares = self.collab_store.pending_shares()
        pending_fbs = self.collab_store.pending_feedbacks()
        if not pending_recs and not pending_shares and not pending_fbs:
            if manual:
                self._set_share_status("当前待发送队列为空，无需同步。", "ok")
            return
        if manual:
            self._set_share_status(
                f"正在同步 {len(pending_recs)} 条离线记录、{len(pending_shares)} 条分享与 {len(pending_fbs)} 条反馈…",
                "muted",
            )

        records_by_id = {str(r.get("record_id") or ""): r for r in self.collab_store.list_records()}

        def _work():
            ok_r, ok_s, ok_f = 0, 0, 0
            for rec in pending_recs:
                up = client.upsert_record(rec, run_mode=str(rec.get("run_mode") or "真实串口"))
                if up.ok:
                    self.collab_store.mark_record_synced(str(rec.get("record_id") or ""))
                    ok_r += 1
            for sh in pending_shares:
                src_id = str(sh.get("source_record_id") or "")
                rec = records_by_id.get(src_id)
                if rec is not None and not rec.get("synced"):
                    up = client.upsert_record(rec, run_mode=str(rec.get("run_mode") or "真实串口"))
                    if not up.ok:
                        continue
                    self.collab_store.mark_record_synced(src_id)
                res = client.create_share(
                    record_uid=src_id,
                    share_uid=str(sh.get("record_id") or ""),
                    share_to_engineer=bool(sh.get("share_to_engineer", True)),
                    recipient=str(sh.get("recipient") or ""),
                    upload_to_hub=bool(sh.get("upload_to_hub", False)),
                    share_note=str(sh.get("note") or ""),
                )
                if res.ok:
                    self.collab_store.mark_share_synced(str(sh.get("record_id") or ""))
                    ok_s += 1
            for fb in pending_fbs:
                res = client.submit_feedback(
                    feedback_uid=str(fb.get("record_id") or ""),
                    category=str(fb.get("category") or "software_feedback"),
                    tags=fb.get("tags") or [],
                    content=str(fb.get("content") or ""),
                    contact=str(fb.get("contact") or ""),
                    session_summary=fb.get("session_summary"),
                )
                if res.ok:
                    self.collab_store.mark_feedback_synced(str(fb.get("record_id") or ""))
                    ok_f += 1
            return (ok_r, ok_s, ok_f)

        def _done(payload) -> None:
            if not isinstance(payload, tuple):
                return
            ok_r, ok_s, ok_f = payload
            self._refresh_share_page()
            if ok_r or ok_s or ok_f:
                msg = f"队列同步完成：离线记录 {ok_r} 条、分享 {ok_s} 条、反馈 {ok_f} 条已上传总后台。"
                self._set_share_status(msg, "ok")
                self._append_log(f"{self._timestamp()}  INFO,{msg}")
            elif manual:
                self._set_share_status("队列同步未成功，请检查网络连接或登录状态。", "warn")

        self._run_cloud_async(_work, _done)

    def open_login_dialog(self) -> QDialog:
        if self._login_dialog is not None and self._login_dialog.isVisible():
            self._login_dialog.raise_()
            self._login_dialog.activateWindow()
            return self._login_dialog

        dialog = QDialog(self)
        dialog.setWindowTitle("协作总后台账号" if self._cloud_user else "登录协作总后台")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setFixedWidth(440)
        dialog.setStyleSheet(build_qt_stylesheet(self.current_theme))
        p = self._palette()

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        srv = self.app_settings.server
        if self._cloud_user is not None:
            # 已登录状态：账号信息 + 快捷操作 + 修改密码 + 退出登录
            u = self._cloud_user
            title = QLabel(f"当前登录：{u.get('display_name', '-')}（{u.get('role', '-')}）", dialog)
            title.setProperty("role", "title")
            layout.addWidget(title)

            info_card = QFrame(dialog)
            info_card.setProperty("subtleCard", True)
            info_form = QFormLayout(info_card)
            info_form.setContentsMargins(12, 10, 12, 10)
            info_form.setVerticalSpacing(6)
            info_form.addRow("登录账号", QLabel(f"{u.get('username', '-')}  /  工号 {u.get('emp_code', '-')}", info_card))
            info_form.addRow("所属部门", QLabel(str(u.get("department") or "-"), info_card))
            info_form.addRow("总后台地址", QLabel(srv.base_url, info_card))
            pending_total = len(self.collab_store.pending_shares()) + len(self.collab_store.pending_feedbacks())
            info_form.addRow("待同步队列", QLabel(f"{pending_total} 条", info_card))
            layout.addWidget(info_card)

            pwd_box = QFrame(dialog)
            pwd_box.setProperty("card", True)
            pwd_form = QFormLayout(pwd_box)
            pwd_form.setContentsMargins(12, 10, 12, 10)
            pwd_form.setVerticalSpacing(8)
            old_pwd_edit = QLineEdit(pwd_box)
            old_pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
            old_pwd_edit.setPlaceholderText("输入原密码")
            new_pwd_edit = QLineEdit(pwd_box)
            new_pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
            new_pwd_edit.setPlaceholderText("新密码（至少 6 位）")
            pwd_form.addRow("原密码", old_pwd_edit)
            pwd_form.addRow("新密码", new_pwd_edit)
            layout.addWidget(pwd_box)

            acct_status = QLabel("会话由 Redis 托管，退出后令牌立即失效。", dialog)
            acct_status.setWordWrap(True)
            acct_status.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
            layout.addWidget(acct_status)

            def _do_change_pwd() -> None:
                op = old_pwd_edit.text()
                np = new_pwd_edit.text()
                if not op or len(np) < 6:
                    acct_status.setText("请填写原密码及至少 6 位的新密码。")
                    acct_status.setStyleSheet(f"color: {self._palette()['warn']}; font-weight: bold; font-size: 8.5pt;")
                    return
                client = self._cloud_client(require_auth=True)
                if client is None:
                    return
                res = client.change_password(op, np)
                if res.ok:
                    old_pwd_edit.clear()
                    new_pwd_edit.clear()
                    acct_status.setText("密码修改成功，下次登录请使用新密码。")
                    acct_status.setStyleSheet(f"color: {self._palette()['ok']}; font-weight: bold; font-size: 8.5pt;")
                else:
                    acct_status.setText(f"修改失败：{res.error}")
                    acct_status.setStyleSheet(f"color: {self._palette()['err']}; font-weight: bold; font-size: 8.5pt;")

            def _do_logout() -> None:
                client = self._cloud_client(require_auth=True)
                if client is not None and client.bearer_token:
                    self._run_cloud_async(client.logout, None)
                self._cloud_user = None
                self._session_token = ""
                self.app_settings.server.auth_token = ""
                self.app_settings.server.display_name = ""
                self.app_settings.server.role = ""
                self._unread_poll_timer.stop()
                self._unread_share_count = 0
                self._update_unread_badge_ui()
                self._persist_settings()
                self._update_account_button_ui()
                self._append_log(f"{self._timestamp()}  INFO,已退出协作总后台登录")
                dialog.accept()

            action_row = QHBoxLayout()
            action_row.setSpacing(8)
            web_btn = QtRoundedButton(
                "打开网页后台",
                variant="secondary",
                width=102,
                height=30,
                command=lambda: QDesktopServices.openUrl(QUrl(srv.base_url)),
                parent=dialog,
            )
            pwd_btn = QtRoundedButton("修改密码", variant="secondary", width=84, height=30, command=_do_change_pwd, parent=dialog)
            logout_btn = QtRoundedButton("退出登录", variant="danger", width=84, height=30, command=_do_logout, parent=dialog)
            close_btn = QtRoundedButton("关闭", variant="secondary", width=70, height=30, command=dialog.accept, parent=dialog)
            action_row.addWidget(web_btn)
            action_row.addWidget(pwd_btn)
            action_row.addStretch(1)
            action_row.addWidget(logout_btn)
            action_row.addWidget(close_btn)
            layout.addLayout(action_row)
            self._login_logout_button = logout_btn
        else:
            # 未登录状态：登录表单
            title = QLabel("登录 VaristorPro 协作总后台", dialog)
            title.setProperty("role", "title")
            sub = QLabel("登录后自动同步测试记录、同事分享曲线、工程反馈与版本更新（不登录仍可离线测控）", dialog)
            sub.setProperty("role", "muted")
            sub.setWordWrap(True)
            layout.addWidget(title)
            layout.addWidget(sub)

            form = QFormLayout()
            form.setVerticalSpacing(10)
            form.setHorizontalSpacing(12)

            url_edit = QLineEdit(srv.base_url, dialog)
            url_edit.setPlaceholderText("例如：http://127.0.0.1:18080")
            user_edit = QLineEdit(srv.username or "", dialog)
            user_edit.setPlaceholderText("账号或工号，如 zhanggong / ENG001 / admin")
            pwd_edit = QLineEdit(dialog)
            pwd_edit.setEchoMode(QLineEdit.EchoMode.Password)
            pwd_edit.setPlaceholderText("请输入登录密码")
            show_pwd_check = QtRoundedCheckBox("显示密码", dialog, theme=self.current_theme)
            show_pwd_check.toggled.connect(
                lambda checked: pwd_edit.setEchoMode(QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password)
            )
            remember_check = QtRoundedCheckBox("记住登录状态（下次自动恢复）", dialog, theme=self.current_theme)
            remember_check.setChecked(bool(srv.remember_login))

            form.addRow("服务器地址", url_edit)
            form.addRow("账号 / 工号", user_edit)
            form.addRow("登录密码", pwd_edit)
            form.addRow("", show_pwd_check)
            form.addRow("", remember_check)
            layout.addLayout(form)

            login_status = QLabel("正在检测服务器连通性…", dialog)
            login_status.setWordWrap(True)
            login_status.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
            layout.addWidget(login_status)

            def _probe() -> None:
                u = url_edit.text().strip().rstrip("/")
                if not u:
                    self._cloud_online = False
                    login_status.setText("请填写您自建的协作总后台地址（例如 http://127.0.0.1:18080），或点击「离线继续」。")
                    login_status.setStyleSheet(f"color: {self._palette()['text_muted']}; font-size: 8.5pt;")
                    return
                self._run_cloud_async(
                    lambda: CloudBackendClient(base_url=u, timeout=2.5).health(),
                    lambda res: _on_probe(res),
                )

            def _on_probe(res) -> None:
                if not dialog.isVisible():
                    return
                pal = self._palette()
                if getattr(res, "ok", False) and res.data:
                    self._cloud_online = True
                    login_status.setText(f"● 服务器已连通（MySQL + Redis 正常，{res.latency_ms} ms）")
                    login_status.setStyleSheet(f"color: {pal['ok']}; font-size: 8.5pt;")
                else:
                    self._cloud_online = False
                    login_status.setText(f"● 暂未连通服务器：{getattr(res, 'error', '超时')}（可先离线继续测试）")
                    login_status.setStyleSheet(f"color: {pal['warn']}; font-size: 8.5pt;")

            _probe()

            def _do_login() -> None:
                base_url = url_edit.text().strip().rstrip("/")
                username = user_edit.text().strip()
                password = pwd_edit.text()
                pal = self._palette()
                if not base_url or not username or not password:
                    login_status.setText("请完整填写服务器地址、账号与密码。")
                    login_status.setStyleSheet(f"color: {pal['warn']}; font-weight: bold; font-size: 8.5pt;")
                    return
                login_btn.setEnabled(False)
                login_status.setText("正在验证账号并建立 Redis 会话…")
                login_status.setStyleSheet(f"color: {pal['text_muted']}; font-size: 8.5pt;")

                def _work():
                    return CloudBackendClient(base_url=base_url, timeout=4.0).login(username, password)

                def _done(res) -> None:
                    if not dialog.isVisible():
                        return
                    login_btn.setEnabled(True)
                    pal2 = self._palette()
                    if getattr(res, "ok", False) and res.data and res.data.get("token"):
                        token = str(res.data["token"])
                        user = res.data.get("user") or {}
                        self._cloud_user = user
                        self._cloud_online = True
                        self.app_settings.server.enabled = True
                        self.app_settings.server.base_url = base_url
                        self.app_settings.server.username = str(user.get("username") or username)
                        self.app_settings.server.display_name = str(user.get("display_name") or username)
                        self.app_settings.server.role = str(user.get("role") or "")
                        self._session_token = token
                        self.app_settings.server.remember_login = bool(remember_check.isChecked())
                        self.app_settings.server.auth_token = token if remember_check.isChecked() else ""
                        self._persist_settings()
                        self._update_account_button_ui()
                        self._append_log(
                            f"{self._timestamp()}  INFO,登录协作总后台成功：{self.app_settings.server.display_name} ({base_url})"
                        )
                        self._sync_cloud_records_async(manual=False)
                        self._flush_pending_queues_async(manual=False)
                        self._poll_unread_shares_async()
                        if not self._unread_poll_timer.isActive():
                            self._unread_poll_timer.start()
                        dialog.accept()
                    else:
                        err = getattr(res, "error", "登录失败")
                        login_status.setText(f"登录失败：{err}")
                        login_status.setStyleSheet(f"color: {pal2['err']}; font-weight: bold; font-size: 8.5pt;")

                self._run_cloud_async(_work, _done)

            pwd_edit.returnPressed.connect(_do_login)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(8)
            offline_btn = QtRoundedButton("离线继续", variant="secondary", width=88, height=32, command=dialog.reject, parent=dialog)
            login_btn = QtRoundedButton("登录总后台", variant="primary", width=112, height=32, command=_do_login, parent=dialog)
            btn_row.addStretch(1)
            btn_row.addWidget(offline_btn)
            btn_row.addWidget(login_btn)
            layout.addLayout(btn_row)

            self._login_url_edit = url_edit
            self._login_user_edit = user_edit
            self._login_pwd_edit = pwd_edit
            self._login_submit_button = login_btn
            self._login_status_label = login_status

        dialog.adjustSize()
        parent_geo = self.frameGeometry()
        dialog.move(
            parent_geo.x() + max(0, (parent_geo.width() - dialog.width()) // 2),
            parent_geo.y() + max(0, (parent_geo.height() - dialog.height()) // 2),
        )
        self._login_dialog = dialog
        dialog.show()
        apply_windows_titlebar_theme(int(dialog.winId()), dark=(self.current_theme == "dark"))
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _save_selected_record_note(self) -> None:
        if not self._share_selected_record_id:
            return
        new_note = self.share_record_note_edit.text().strip()
        updated = self.collab_store.update_record_note(self._share_selected_record_id, new_note)
        if updated is not None:
            if self._share_selected_record_id == self._latest_record_id:
                self.note_edit.setText(new_note)
            self._refresh_share_records(keep_record_id=self._share_selected_record_id)
            client = self._cloud_client(require_auth=True)
            if client is not None:
                rec_uid = self._share_selected_record_id
                rec_copy = dict(updated)
                mode_copy = self.current_mode

                def _work():
                    res = client.update_record_note(rec_uid, new_note)
                    if not res.ok and res.status_code == 404:
                        res = client.upsert_record(rec_copy, run_mode=mode_copy)
                    return res

                def _done(res) -> None:
                    if getattr(res, "ok", False):
                        self._set_share_status("记录备注已保存并同步至协作总后台。", "ok")
                    else:
                        self._set_share_status("记录备注已本地保存（云端同步稍后重试）。", "ok")

                self._set_share_status("记录备注已保存，正在同步至总后台…", "ok")
                self._run_cloud_async(_work, _done)
            else:
                self._set_share_status("记录备注已保存并关联至当前测试数据。", "ok")

    def _send_selected_record_share(self) -> None:
        checked_ids = self._checked_share_record_ids()
        target_record_ids = checked_ids if checked_ids else ([self._share_selected_record_id] if self._share_selected_record_id else [])
        if not target_record_ids:
            self._set_share_status("请先在右侧选择或勾选至少一条数据记录后再发送分享。", "warn")
            return
        recipients = self._selected_share_recipients()
        upload_hub = bool(self.share_upload_hub_check.isChecked())
        if not recipients and not upload_hub:
            self._set_share_status("请至少勾选一位同事或「上传总后台」。", "warn")
            return

        # 记忆常用接收人
        if recipients:
            self.app_settings.server.last_share_recipients = list(recipients[:10])
            self._persist_settings()

        share_msg = self.share_message_edit.text().strip() if hasattr(self, "share_message_edit") else ""
        created_local_shares: list[tuple[dict, object]] = []
        last_share_rec = None
        total = 0
        for rid in target_record_ids:
            if recipients:
                for idx_r, recip in enumerate(recipients):
                    updated, share_rec, total = self.collab_store.share_record(
                        record_id=rid,
                        share_to_engineer=True,
                        recipient=recip,
                        upload_to_hub=(upload_hub and idx_r == 0),
                        share_note=share_msg,
                    )
                    if updated is not None:
                        created_local_shares.append((updated, share_rec))
                    last_share_rec = share_rec
            else:
                updated, share_rec, total = self.collab_store.share_record(
                    record_id=rid,
                    share_to_engineer=False,
                    recipient="",
                    upload_to_hub=upload_hub,
                    share_note=share_msg,
                )
                if updated is not None:
                    created_local_shares.append((updated, share_rec))
                last_share_rec = share_rec

        if hasattr(self, "share_message_edit"):
            self.share_message_edit.clear()

        targets = [f"工程师:{'、'.join(recipients)}"] if recipients else []
        if upload_hub:
            targets.append("总后台")
        target_desc = " + ".join(targets)
        rec_count = len(target_record_ids)
        keep_id = target_record_ids[0]
        self._refresh_share_page(select_record_id=keep_id)

        client = self._cloud_client(require_auth=True)
        if client is not None and created_local_shares:
            mode_copy = self.current_mode
            unique_recs: dict[str, dict] = {}
            for rec_obj, _sh in created_local_shares:
                unique_recs[str(rec_obj.get("record_id") or "")] = dict(rec_obj)
            local_share_ids = [str(sh.record_id) for _r, sh in created_local_shares]
            self._set_share_status(f"正在向协作总后台发送 {rec_count} 条记录（目标：{target_desc}）…", "muted")

            def _work():
                for rec_copy in unique_recs.values():
                    up_res = client.upsert_record(rec_copy, run_mode=str(rec_copy.get("run_mode") or mode_copy))
                    if not up_res.ok:
                        return up_res
                return client.create_batch_shares(
                    record_uids=list(unique_recs.keys()),
                    recipients=recipients,
                    upload_to_hub=upload_hub,
                    share_note=share_msg,
                )

            def _done(sh_res) -> None:
                if getattr(sh_res, "ok", False):
                    for sid in local_share_ids:
                        self.collab_store.mark_share_synced(sid)
                    self._refresh_share_page(select_record_id=keep_id)
                    self._set_share_status(
                        f"已同步至协作总后台（共 {rec_count} 条记录，目标：{target_desc}；工艺备注已完整保留）。",
                        "ok",
                    )
                    self._append_log(
                        f"{self._timestamp()}  INFO,分享数据已同步总后台({rec_count}条) | 目标={target_desc}"
                    )
                else:
                    err = getattr(sh_res, "error", "网络异常")
                    self._set_share_status(
                        f"服务器同步失败（{err}）：已暂存本地队列（共 {total} 条）。",
                        "warn",
                    )
                    self._append_log(
                        f"{self._timestamp()}  WARNING,分享数据同步失败({err})，已暂存本地队列"
                    )

            self._run_cloud_async(_work, _done)
            return

        tag_id = last_share_rec.record_id if last_share_rec is not None else "-"
        if self.app_settings.server.enabled:
            self._set_share_status(
                f"未登录总后台：已写入本地待发送队列（单号 #{tag_id}，{rec_count} 条，目标：{target_desc}，共 {total} 条），点击右上角「登录后台」即可自动同步。",
                "warn",
            )
            self._append_log(
                f"{self._timestamp()}  WARNING,分享数据暂存本地待发送队列(#{tag_id}) | 目标={target_desc} | 尚未登录"
            )
            return

        self._set_share_status(
            f"服务器未连接：已写入本地待发送队列（单号 #{tag_id}，目标：{target_desc}，队列共 {total} 条），点击左侧对应人员即可查看。",
            "warn",
        )
        self._append_log(
            f"{self._timestamp()}  WARNING,分享数据暂存本地待发送队列(#{tag_id}) | 目标={target_desc} | 服务器未连接"
        )

    def build_session_summary(self) -> dict[str, str]:
        coordinator = self.coordinator
        final = coordinator.final_result if coordinator is not None else None
        result_state = coordinator.result_state if coordinator is not None else "NOT_STARTED"
        return {
            "product_id": self.product_id_edit.text().strip() or "未填写",
            "batch_id": self.batch_id_edit.text().strip() or "未填写",
            "note": self.note_edit.text().strip(),
            "u1ma_v": "-" if final is None or final.u1ma_v is None else f"{final.u1ma_v:.2f} V",
            "v75_v": "-" if final is None or final.v75_v is None else f"{final.v75_v:.2f} V",
            "i75_ua": "-" if final is None or final.i75_ua is None else f"{final.i75_ua:.2f} µA",
            "samples": str(len(coordinator.samples) if coordinator is not None else 0),
            "result_state": result_state,
            "result_display": _RESULT_DISPLAY.get(result_state, result_state),
            "session": (coordinator._session if coordinator is not None else None) or "-",
            "time": self._local_export_time().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def open_share_dialog(self) -> QWidget:
        """兼容入口：直接切换至内置整页「分享数据」工作台。"""
        self.show_page("share")
        return self._pages["share"]

    def _capture_window_screenshot_data_url(self) -> tuple[str | None, int]:
        """抓取当前主窗口界面/曲线截图并编码为 data:image/png;base64,...（自动缩放控体积）。"""
        try:
            pixmap = self.grab()
            if pixmap.isNull():
                return None, 0
            if pixmap.width() > 1280:
                pixmap = pixmap.scaledToWidth(1280, Qt.TransformationMode.SmoothTransformation)
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            ok = pixmap.save(buf, "PNG")
            raw = bytes(buf.data())
            buf.close()
            if not ok or not raw:
                return None, 0
            mime = "image/png"
            if len(raw) > 1_200_000:
                buf2 = QBuffer()
                buf2.open(QIODevice.OpenModeFlag.WriteOnly)
                if pixmap.save(buf2, "JPEG", 82):
                    raw2 = bytes(buf2.data())
                    if raw2 and len(raw2) < len(raw):
                        raw = raw2
                        mime = "image/jpeg"
                buf2.close()
            if len(raw) > 2_000_000:
                return None, 0
            encoded = base64.b64encode(raw).decode("ascii")
            return f"data:{mime};base64,{encoded}", len(raw)
        except Exception:
            return None, 0

    def open_feedback_dialog(self, *, record_override: dict | None = None) -> QDialog:
        if self._feedback_dialog is not None and self._feedback_dialog.isVisible():
            self._feedback_dialog.close()

        # 在弹出反馈弹窗前先截取当前主窗口，避免弹窗遮挡曲线与读数
        captured_data_url, captured_bytes = self._capture_window_screenshot_data_url()

        dialog = QDialog(self)
        dialog.setWindowTitle("反馈与建议")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setFixedSize(560, 520)
        dialog.setStyleSheet(build_qt_stylesheet(self.current_theme))
        p = self._palette()

        root_layout = QVBoxLayout(dialog)
        root_layout.setContentsMargins(14, 12, 14, 12)
        root_layout.setSpacing(10)

        tabs = QTabWidget(dialog)
        root_layout.addWidget(tabs, 1)
        self._feedback_tabs = tabs

        # ---------- Tab 1：提交反馈 ----------
        submit_tab = QWidget(tabs)
        layout = QVBoxLayout(submit_tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(9)

        # 顶部分段：A. 数据工程反馈 / B. 软件意见与建议
        seg_row = QHBoxLayout()
        seg_row.setSpacing(8)
        seg_group = QButtonGroup(submit_tab)
        seg_group.setExclusive(True)
        data_btn = QtSegmentedButton("数据工程反馈", accent="blue", height=30, parent=submit_tab)
        soft_btn = QtSegmentedButton("软件意见与建议", accent="orange", height=30, parent=submit_tab)
        data_btn.setChecked(True)
        seg_group.addButton(data_btn)
        seg_group.addButton(soft_btn)
        seg_row.addWidget(data_btn, 1)
        seg_row.addWidget(soft_btn, 1)
        layout.addLayout(seg_row)
        self._feedback_data_tab_button = data_btn
        self._feedback_software_tab_button = soft_btn

        if record_override is not None:
            summary = {
                "product_id": str(record_override.get("product_id") or "未填写"),
                "batch_id": str(record_override.get("batch_id") or "未填写"),
                "note": str(record_override.get("note") or ""),
                "u1ma_v": f"{record_override['u1ma_v']:.2f} V" if record_override.get("u1ma_v") is not None else "-",
                "v75_v": f"{record_override['v75_v']:.2f} V" if record_override.get("v75_v") is not None else "-",
                "i75_ua": f"{record_override['i75_ua']:.2f} µA" if record_override.get("i75_ua") is not None else "-",
                "samples": str(record_override.get("sample_count", 0)),
                "result_state": str(record_override.get("result_state") or ""),
                "result_display": str(record_override.get("result_display") or "-"),
                "session": str(record_override.get("session") or "-"),
                "time": str(record_override.get("created_at") or ""),
            }
            linked_record_uid = str(record_override.get("record_id") or "")
        else:
            summary = self.build_session_summary()
            linked_record_uid = self._latest_record_id or ""
        context_banner = QLabel(
            f"关联测试记录{f' #{linked_record_uid}' if linked_record_uid else ''}：{summary['product_id']} / {summary['batch_id']} | "
            f"U1mA {summary['u1ma_v']} | I75 {summary['i75_ua']} | {summary['result_display']}",
            submit_tab,
        )
        context_banner.setProperty("role", "pill")
        context_banner.setWordWrap(True)
        layout.addWidget(context_banner)

        tags_container = QWidget(submit_tab)
        tags_layout = QHBoxLayout(tags_container)
        tags_layout.setContentsMargins(0, 0, 0, 0)
        tags_layout.setSpacing(10)
        tag_checks: list[QtRoundedCheckBox] = []
        data_tag_names = ("需复测", "数据异常", "曲线存疑", "工艺确认")
        soft_tag_names = ("功能建议", "Bug 反馈", "界面体验", "性能优化")
        for label_text in data_tag_names:
            cb = QtRoundedCheckBox(label_text, tags_container, theme=self.current_theme)
            tags_layout.addWidget(cb)
            tag_checks.append(cb)
        tags_layout.addStretch(1)
        layout.addWidget(tags_container)
        self._feedback_tag_checks = tag_checks

        content_lbl = QLabel("反馈正文", submit_tab)
        content_lbl.setProperty("role", "section")
        layout.addWidget(content_lbl)

        content_edit = QPlainTextEdit(submit_tab)
        content_edit.setPlaceholderText("请描述该次测试数据的工程意见、需复测原因或异常现象…")
        content_edit.setMinimumHeight(125)
        layout.addWidget(content_edit, 1)
        self._feedback_content_edit = content_edit

        attach_kb = max(1, captured_bytes // 1024) if captured_bytes else 0
        attach_label = (
            f"附带当前软件界面/曲线截图（已抓取 {attach_kb} KB，方便管理员定位）"
            if captured_data_url
            else "附带当前软件界面/曲线截图（当前环境无法抓图）"
        )
        attach_check = QtRoundedCheckBox(attach_label, submit_tab, theme=self.current_theme)
        attach_check.setChecked(bool(captured_data_url))
        attach_check.setEnabled(bool(captured_data_url))
        layout.addWidget(attach_check)
        self._feedback_attach_check = attach_check

        contact_row = QHBoxLayout()
        contact_row.setSpacing(8)
        contact_lbl = QLabel("联系方式（可选）", submit_tab)
        contact_lbl.setProperty("role", "muted")
        contact_edit = QLineEdit(submit_tab)
        contact_edit.setPlaceholderText("姓名 / 工号 / 邮箱或微信")
        contact_row.addWidget(contact_lbl)
        contact_row.addWidget(contact_edit, 1)
        layout.addLayout(contact_row)
        self._feedback_contact_edit = contact_edit

        existing_drafts = len(self.collab_store.pending_feedbacks())
        if self._cloud_client(require_auth=True) is not None and self._cloud_user is not None:
            init_fb_msg = f"已登录：{self._cloud_user.get('display_name', '')}，提交后将实时发送至协作总后台（待同步草稿 {existing_drafts} 条）。"
        elif self.app_settings.server.enabled:
            init_fb_msg = f"尚未登录总后台：提交后将先存为本地草稿（当前 {existing_drafts} 条），登录后自动同步。"
        else:
            init_fb_msg = f"当前未连接服务器：提交后将保存为本地草稿（当前草稿 {existing_drafts} 条），稍后自动同步。"
        status_label = QLabel(init_fb_msg, submit_tab)
        status_label.setWordWrap(True)
        status_label.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
        layout.addWidget(status_label)
        self._feedback_status_label = status_label

        tabs.addTab(submit_tab, "提交反馈")

        # ---------- Tab 2：我的反馈与回复 ----------
        history_tab = QWidget(tabs)
        hist_layout = QVBoxLayout(history_tab)
        hist_layout.setContentsMargins(10, 10, 10, 10)
        hist_layout.setSpacing(8)

        hist_top = QHBoxLayout()
        hist_status = QLabel("点击「刷新」查看您提交的反馈处理状态与管理员回复。", history_tab)
        hist_status.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
        hist_status.setWordWrap(True)
        hist_refresh_btn = QtRoundedButton("刷新", variant="secondary", width=68, height=28, parent=history_tab)
        hist_top.addWidget(hist_status, 1)
        hist_top.addWidget(hist_refresh_btn)
        hist_layout.addLayout(hist_top)

        history_list = QListWidget(history_tab)
        history_list.setWordWrap(True)
        history_list.setSpacing(4)
        hist_layout.addWidget(history_list, 1)
        self._feedback_history_list = history_list

        tabs.addTab(history_tab, "我的反馈与回复")

        _fb_status_cn = {
            "OPEN": "待处理",
            "IN_REVIEW": "处理中",
            "IN_PROGRESS": "处理中",
            "RESOLVED": "已解决",
            "CLOSED": "已关闭",
        }

        def _load_my_feedback_history() -> None:
            history_list.clear()
            client = self._cloud_client(require_auth=True)
            if client is None:
                local_drafts = self.collab_store.list_feedback_drafts()
                hist_status.setText(
                    f"未登录或离线模式：展示本机反馈草稿共 {len(local_drafts)} 条（登录后可查看管理员回复）。"
                )
                if not local_drafts:
                    history_list.addItem("暂无反馈记录。")
                    return
                for item in local_drafts:
                    cat = "数据工程" if item.get("category") == "data_feedback" else "软件建议"
                    tags_s = "、".join(item.get("tags") or []) or "无标签"
                    sync_s = "已同步" if item.get("synced") else "待同步草稿"
                    txt = (
                        f"[{sync_s}] #{item.get('record_id', '-')} | {cat} | {tags_s} | {item.get('created_at', '')}\n"
                        f"{item.get('content', '')}"
                    )
                    history_list.addItem(txt)
                return

            hist_status.setText("正在加载我的反馈与回复…")

            def _done_hist(res) -> None:
                if not dialog.isVisible():
                    return
                history_list.clear()
                if not getattr(res, "ok", False) or not isinstance(getattr(res, "data", None), dict):
                    err = getattr(res, "error", "网络异常")
                    hist_status.setText(f"加载失败：{err}")
                    return
                items = res.data.get("items") or []
                hist_status.setText(f"共 {len(items)} 条已提交反馈（含管理员处理进度与回复）。")
                if not items:
                    history_list.addItem("您暂未向总后台提交过反馈。")
                    return
                for it in items:
                    st = _fb_status_cn.get(str(it.get("status") or ""), str(it.get("status") or ""))
                    cat = "数据工程" if it.get("category") == "data_feedback" else "软件建议"
                    tags_s = "、".join(it.get("tags") or []) or "无标签"
                    att_s = " [含截图]" if it.get("has_attachment") else ""
                    created_s = str(it.get("created_at") or "").replace("T", " ")[:19]
                    lines = [
                        f"[{st}] #{it.get('feedback_uid', it.get('id', '-'))} | {cat} | {tags_s}{att_s} | {created_s}",
                        f"内容：{it.get('content', '')}",
                    ]
                    reply = str(it.get("reply_note") or "").strip()
                    if reply:
                        lines.append(f"↳ 管理员回复：{reply}")
                    history_list.addItem("\n".join(lines))

            self._run_cloud_async(lambda: client.list_my_feedback(page_size=30), _done_hist)

        hist_refresh_btn.clicked.connect(_load_my_feedback_history)
        tabs.currentChanged.connect(lambda idx: _load_my_feedback_history() if idx == 1 else None)

        def _sync_category_ui() -> None:
            is_data = data_btn.isChecked()
            context_banner.setVisible(is_data)
            names = data_tag_names if is_data else soft_tag_names
            for cb, name in zip(tag_checks, names):
                cb.setText(name)
                cb.setChecked(False)
            if is_data:
                content_edit.setPlaceholderText("请描述该次测试数据的工程意见、需复测原因或异常现象…")
            else:
                content_edit.setPlaceholderText("欢迎提出功能吐槽、Bug 复现步骤或操作体验改进建议…")

        data_btn.clicked.connect(_sync_category_ui)
        soft_btn.clicked.connect(_sync_category_ui)

        def _submit() -> None:
            pal = self._palette()
            body = content_edit.toPlainText().strip()
            if not body:
                status_label.setText("请先填写反馈正文后再提交。")
                status_label.setStyleSheet(f"color: {pal['warn']}; font-weight: bold; font-size: 8.5pt;")
                return
            category = "data_feedback" if data_btn.isChecked() else "software_feedback"
            selected_tags = tuple(cb.text() for cb in tag_checks if cb.isChecked())
            contact_text = contact_edit.text().strip()
            attach_payload = captured_data_url if (attach_check.isChecked() and captured_data_url) else None
            record, total = self.collab_store.save_feedback_draft(
                category=category,
                tags=selected_tags,
                content=body,
                contact=contact_text,
                session_summary=summary if category == "data_feedback" else None,
            )
            content_edit.clear()
            cat_cn = "数据工程反馈" if category == "data_feedback" else "软件意见与建议"
            client = self._cloud_client(require_auth=True)
            if client is not None:
                status_label.setText(f"正在提交{cat_cn}至协作总后台…")
                status_label.setStyleSheet(f"color: {pal['text_muted']}; font-size: 8.5pt;")
                rec_uid_link = (linked_record_uid or None) if category == "data_feedback" else None
                sess_sum = summary if category == "data_feedback" else None

                def _work():
                    return client.submit_feedback(
                        feedback_uid=record.record_id,
                        category=category,
                        tags=selected_tags,
                        content=body,
                        contact=contact_text,
                        record_uid=rec_uid_link,
                        session_summary=sess_sum,
                        attachment_data=attach_payload,
                    )

                def _done(fb_res) -> None:
                    pal2 = self._palette()
                    if getattr(fb_res, "ok", False):
                        self.collab_store.mark_feedback_synced(record.record_id)
                        if dialog.isVisible():
                            att_hint = "（含界面截图）" if attach_payload else ""
                            status_label.setText(f"{cat_cn}已提交至协作总后台{att_hint}（单号 #{record.record_id}）。")
                            status_label.setStyleSheet(f"color: {pal2['ok']}; font-weight: bold; font-size: 8.5pt;")
                        self._append_log(f"{self._timestamp()}  INFO,{cat_cn}已提交至协作总后台(#{record.record_id})")
                    else:
                        err = getattr(fb_res, "error", "网络异常")
                        if dialog.isVisible():
                            status_label.setText(
                                f"提交失败（{err}）：{cat_cn}已暂存本地草稿（单号 #{record.record_id}，共 {total} 条）。"
                            )
                            status_label.setStyleSheet(f"color: {pal2['warn']}; font-weight: bold; font-size: 8.5pt;")
                        self._append_log(f"{self._timestamp()}  WARNING,{cat_cn}提交失败({err})，已存本地草稿")

                self._run_cloud_async(_work, _done)
                return
            if self.app_settings.server.enabled:
                status_label.setText(
                    f"未登录总后台：{cat_cn}草稿已保存至本地队列（单号 #{record.record_id}，共 {total} 条），登录后自动同步。"
                )
                status_label.setStyleSheet(f"color: {pal['warn']}; font-weight: bold; font-size: 8.5pt;")
                self._append_log(
                    f"{self._timestamp()}  WARNING,{cat_cn}已保存本地草稿(#{record.record_id}) | 尚未登录"
                )
                return
            status_label.setText(
                f"服务器未连接：{cat_cn}草稿已保存至本地队列（单号 #{record.record_id}，共 {total} 条），稍后同步。"
            )
            status_label.setStyleSheet(f"color: {pal['warn']}; font-weight: bold; font-size: 8.5pt;")
            self._append_log(
                f"{self._timestamp()}  WARNING,{cat_cn}已保存本地草稿(#{record.record_id}) | 服务器未连接，稍后同步"
            )

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QtRoundedButton("关闭", variant="secondary", width=84, height=32, command=dialog.reject, parent=dialog)
        submit_btn = QtRoundedButton("提交反馈", variant="accent", width=96, height=32, command=_submit, parent=dialog)
        btn_row.addWidget(close_btn)
        btn_row.addWidget(submit_btn)
        root_layout.addLayout(btn_row)
        self._feedback_submit_button = submit_btn
        self._feedback_close_button = close_btn

        parent_geo = self.frameGeometry()
        dialog.move(
            parent_geo.x() + max(0, (parent_geo.width() - dialog.width()) // 2),
            parent_geo.y() + max(0, (parent_geo.height() - dialog.height()) // 2),
        )
        self._feedback_dialog = dialog
        dialog.show()
        apply_windows_titlebar_theme(int(dialog.winId()), dark=(self.current_theme == "dark"))
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def open_my_data_placeholder(self) -> None:
        auth_client = self._cloud_client(require_auth=True)
        if auth_client is not None:
            self._append_log(f"{self._timestamp()}  INFO,正在申请免登票据以打开个人数据网页后台…")

            def _done_sso(res) -> None:
                if getattr(res, "ok", False) and isinstance(getattr(res, "data", None), dict):
                    ticket = str(res.data.get("ticket") or "").strip()
                    if ticket:
                        url = f"{auth_client.base_url}/?ticket={ticket}&page=records&scope=mine"
                        QDesktopServices.openUrl(QUrl(url))
                        self._append_log(f"{self._timestamp()}  INFO,已免登直达网页总后台「我的数据」")
                        return
                # 票据申请失败时优雅降级为直接打开网页
                QDesktopServices.openUrl(QUrl(auth_client.base_url))
                err = getattr(res, "error", "")
                self._append_log(f"{self._timestamp()}  WARNING,免登票据申请失败({err})，已直接打开网页后台：{auth_client.base_url}")

            self._run_cloud_async(auth_client.create_sso_ticket, _done_sso)
            return

        client = self._cloud_client()
        if client is not None:
            QDesktopServices.openUrl(QUrl(client.base_url))
            self._append_log(f"{self._timestamp()}  INFO,已打开协作总后台网页（未登录客户端）：{client.base_url}")
            return
        share_cnt = len(self.collab_store.list_shares())
        fb_cnt = len(self.collab_store.list_feedback_drafts())
        QMessageBox.information(
            self,
            "我的数据（服务器未连接）",
            "网页后台下载个人数据（稍后连接）。\n\n"
            "规划能力预留：\n"
            "• 个人数据下载与历史曲线进度回放\n"
            "• 查看「发给别人 / 收到分享」的测试记录\n"
            "• 总后台全员检索（本机 SQLite 队列 + 服务端 MySQL）\n\n"
            f"当前本地待同步记录：分享队列 {share_cnt} 条，反馈草稿 {fb_cnt} 条。",
        )

    def _launch_self_update_and_exit(self, downloaded_path: Path) -> bool:
        """在原安装路径执行覆盖安装并在完成后自动重启（支持单文件 EXE 与 Inno Setup 安装包）。"""
        if not getattr(sys, "frozen", False):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(downloaded_path.parent)))
            self._append_log(f"{self._timestamp()}  INFO,源码模式已打开更新包目录：{downloaded_path}")
            return False

        current_exe = Path(sys.executable).resolve()
        install_dir = current_exe.parent
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

        if "setup" in downloaded_path.name.lower():
            cmd = [
                str(downloaded_path),
                "/SILENT",
                "/CLOSEAPPLICATIONS",
                "/RESTARTAPPLICATIONS",
                f"/DIR={install_dir}",
            ]
            subprocess.Popen(cmd, creationflags=flags)
        else:
            pid = os.getpid()
            script_path = downloaded_path.parent / f"varistorpro_update_{pid}.cmd"
            backup_exe = current_exe.with_suffix(current_exe.suffix + ".bak")
            script_body = (
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"
                f"set PID={pid}\r\n"
                "set /a TRIES=0\r\n"
                ":wait_loop\r\n"
                "tasklist /FI \"PID eq %PID%\" 2>nul | find \"%PID%\" >nul\r\n"
                "if %ERRORLEVEL%==0 (\r\n"
                "  set /a TRIES+=1\r\n"
                "  if %TRIES% LSS 40 (\r\n"
                "    ping 127.0.0.1 -n 2 >nul\r\n"
                "    goto wait_loop\r\n"
                "  )\r\n"
                ")\r\n"
                f"copy /Y \"{current_exe}\" \"{backup_exe}\" >nul\r\n"
                f"copy /Y \"{downloaded_path}\" \"{current_exe}\" >nul\r\n"
                "if errorlevel 1 (\r\n"
                f"  if exist \"{backup_exe}\" copy /Y \"{backup_exe}\" \"{current_exe}\" >nul\r\n"
                "  exit /b 1\r\n"
                ")\r\n"
                f"start \"\" \"{current_exe}\"\r\n"
                f"del /F /Q \"{downloaded_path}\" >nul 2>&1\r\n"
                "del /F /Q \"%~f0\" >nul 2>&1\r\n"
            )
            script_path.write_text(script_body, encoding="utf-8")
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(["cmd.exe", "/c", str(script_path)], creationflags=flags | no_win)

        self._append_log(f"{self._timestamp()}  INFO,已启动原路径覆盖安装程序，当前客户端即将退出：{current_exe}")
        self.cleanup(safe=True)
        app_inst = QApplication.instance()
        if app_inst is not None:
            QTimer.singleShot(120, app_inst.quit)
        return True

    def check_for_updates_placeholder(self) -> None:
        client = self._cloud_client()
        if client is not None:
            res = client.check_updates(current_version=SOFTWARE_VERSION, protocol_version=PROTOCOL_VERSION)
            if not res.ok or not res.data:
                QMessageBox.warning(
                    self,
                    "检查更新失败",
                    f"无法连接更新服务器（{client.base_url}）：\n{res.error}",
                )
                return

            latest = res.data.get("latest") or {}
            has_update = bool(res.data.get("has_update"))
            latest_ver = str(latest.get("version") or SOFTWARE_VERSION)
            msg = str(res.data.get("message") or "")
            changelog = str(latest.get("changelog") or "无更新说明")
            dl_url = str(latest.get("download_url") or "").strip()
            sha256 = str(latest.get("sha256") or "").strip()

            dialog = QDialog(self)
            dialog.setWindowTitle("检查更新")
            dialog.setWindowModality(Qt.WindowModality.WindowModal)
            dialog.setFixedSize(520, 400)
            dialog.setStyleSheet(build_qt_stylesheet(self.current_theme))
            p = self._palette()

            lay = QVBoxLayout(dialog)
            lay.setContentsMargins(16, 14, 16, 14)
            lay.setSpacing(10)

            head = QLabel(
                f"当前版本：{APP_NAME_SHORT} V{SOFTWARE_VERSION}（协议 {PROTOCOL_VERSION}）\n"
                f"服务器最新版本：V{latest_ver}  |  {msg}",
                dialog,
            )
            head.setWordWrap(True)
            head.setStyleSheet(f"font-weight: bold; color: {p['accent'] if has_update else p['ok']};")
            lay.addWidget(head)

            notes_edit = QPlainTextEdit(dialog)
            notes_edit.setReadOnly(True)
            notes_text = f"版本说明（V{latest_ver}）：\n{changelog}"
            if sha256:
                notes_text += f"\n\n官方 SHA-256 校验值：\n{sha256}"
            notes_edit.setPlainText(notes_text)
            lay.addWidget(notes_edit, 1)

            prog_bar = QProgressBar(dialog)
            prog_bar.setRange(0, 100)
            prog_bar.setValue(0)
            prog_bar.setVisible(False)
            lay.addWidget(prog_bar)

            dl_status = QLabel("点击「下载并覆盖安装」将在软件内完成下载、SHA-256 校验并按原路径更新。" if dl_url else "当前版本暂无可下载安装包。", dialog)
            dl_status.setWordWrap(True)
            dl_status.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
            lay.addWidget(dl_status)

            btn_row = QHBoxLayout()
            btn_row.addStretch(1)
            close_btn = QtRoundedButton("关闭", variant="secondary", width=84, height=32, command=dialog.reject, parent=dialog)
            dl_btn = QtRoundedButton(
                "下载并覆盖安装" if has_update else "重新下载此版本",
                variant="accent",
                width=128,
                height=32,
                parent=dialog,
            )
            dl_btn.setEnabled(bool(dl_url))
            btn_row.addWidget(close_btn)
            btn_row.addWidget(dl_btn)
            lay.addLayout(btn_row)

            dl_state = {"done": 0, "total": 0}
            poll_timer = QTimer(dialog)
            poll_timer.setInterval(80)

            def _tick_progress() -> None:
                done = dl_state["done"]
                total = dl_state["total"]
                if total > 0:
                    pct = min(100, int(done * 100 / total))
                    prog_bar.setRange(0, 100)
                    prog_bar.setValue(pct)
                    dl_status.setText(f"正在下载更新包：{done / 1048576:.2f} MB / {total / 1048576:.2f} MB（{pct}%）…")
                elif done > 0:
                    prog_bar.setRange(0, 0)
                    dl_status.setText(f"正在下载更新包：{done / 1048576:.2f} MB…")

            poll_timer.timeout.connect(_tick_progress)
            dialog.finished.connect(lambda _code: poll_timer.stop())

            def _start_download() -> None:
                if not dl_url:
                    return
                dl_btn.setEnabled(False)
                close_btn.setEnabled(False)
                prog_bar.setVisible(True)
                prog_bar.setRange(0, 100)
                prog_bar.setValue(0)
                dl_state["done"] = 0
                dl_state["total"] = 0
                dl_status.setText("正在连接下载服务器…")
                dl_status.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")

                url_name = Path(dl_url.split("?", 1)[0]).name or f"VaristorPro-{latest_ver}.exe"
                target_path = Path(tempfile.gettempdir()) / "VaristorPro_updates" / url_name
                poll_timer.start()

                def _on_prog(got: int, tot: int) -> None:
                    dl_state["done"] = got
                    dl_state["total"] = tot

                def _work():
                    return client.download_file_with_progress(
                        dl_url,
                        target_path,
                        expected_sha256=sha256,
                        on_progress=_on_prog,
                        timeout=60.0,
                    )

                def _done(dl_res) -> None:
                    poll_timer.stop()
                    if not dialog.isVisible():
                        return
                    close_btn.setEnabled(True)
                    if not getattr(dl_res, "ok", False):
                        dl_btn.setEnabled(True)
                        err = getattr(dl_res, "error", "下载失败")
                        dl_status.setText(f"更新下载失败：{err}")
                        dl_status.setStyleSheet(f"color: {p['danger']}; font-weight: bold; font-size: 8.5pt;")
                        return

                    prog_bar.setRange(0, 100)
                    prog_bar.setValue(100)
                    saved_path = Path(dl_res.data["path"])
                    dl_status.setText(f"下载完成且 SHA-256 校验通过：{saved_path.name}")
                    dl_status.setStyleSheet(f"color: {p['ok']}; font-weight: bold; font-size: 8.5pt;")

                    if getattr(sys, "frozen", False):
                        exe_path = Path(sys.executable).resolve()
                        prompt = (
                            f"新版本 V{latest_ver} 已下载完成并通过 SHA-256 完整性校验。\n\n"
                            f"更新包：{saved_path}\n"
                            f"原安装路径：{exe_path}\n\n"
                            "是否立即关闭当前软件，在原路径覆盖安装并自动重新启动？"
                        )
                    else:
                        prompt = (
                            f"新版本 V{latest_ver} 已下载完成并通过 SHA-256 完整性校验。\n\n"
                            f"更新包：{saved_path}\n\n"
                            "当前为源码运行模式，是否立即打开更新包所在目录？"
                        )

                    ans = QMessageBox.question(
                        dialog,
                        "下载完成 — 立即安装",
                        prompt,
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.Yes,
                    )
                    if ans == QMessageBox.StandardButton.Yes:
                        dialog.accept()
                        self._launch_self_update_and_exit(saved_path)
                    else:
                        dl_btn.setEnabled(True)
                        dl_status.setText(f"已取消立即重启。安装包已保留在：{saved_path}")

                self._run_cloud_async(_work, _done)

            dl_btn.clicked.connect(_start_download)

            parent_geo = self.frameGeometry()
            dialog.move(
                parent_geo.x() + max(0, (parent_geo.width() - dialog.width()) // 2),
                parent_geo.y() + max(0, (parent_geo.height() - dialog.height()) // 2),
            )
            dialog.show()
            apply_windows_titlebar_theme(int(dialog.winId()), dark=(self.current_theme == "dark"))
            dialog.exec()
            return

        QMessageBox.information(
            self,
            "检查更新（服务器未连接）",
            f"当前版本：{APP_NAME} V{SOFTWARE_VERSION}（协议 {PROTOCOL_VERSION}）\n\n"
            "稍后连接更新服务器。\n"
            "当前为纯本地离线运行，未发起任何网络请求。",
        )

    # ---------------- 模拟器快捷演练与故障注入面板 ----------------

    def reset_simulator(self) -> None:
        self._pending_sim_fault = None
        if self.current_mode != self.MODE_SIMULATOR:
            self.mode_combo.setCurrentText(self.MODE_SIMULATOR)
        if self.backend is not None:
            self.disconnect_backend(safe=False)
        self._reset_run_display()
        self._append_log(f"{self._timestamp()}  > 模拟器已复位并清除故障注入状态")

    def run_simulator_preset(self, preset: str) -> None:
        """一键运行模拟器场景预设（不改变协议 0.3 与插值计算语义）。"""
        self._pending_sim_fault = None
        if self.current_mode != self.MODE_SIMULATOR:
            self.mode_combo.setCurrentText(self.MODE_SIMULATOR)
        if self.backend is not None:
            self.disconnect_backend(safe=False)

        if preset == "standard":
            self.set_param_mode(self.PARAM_STANDARD)
            self.out_start_edit.setText("0")
            self.out_max_edit.setText("10000")
            self.step_edit.setText("5")
        elif preset == "fast":
            self.set_param_mode(self.PARAM_STANDARD)
            self.out_start_edit.setText("0")
            self.out_max_edit.setText("10000")
            self.step_edit.setText("20")
        elif preset == "debug_500":
            self.set_param_mode(self.PARAM_DEBUG)
            self.limit_edit.setText("500")
            self.out_start_edit.setText("0")
            self.out_max_edit.setText("10000")
            self.step_edit.setText("10")
        else:
            return
        self.start_test()

    def open_simulator_dialog(self) -> QDialog:
        if self._simulator_dialog is not None and self._simulator_dialog.isVisible():
            self._simulator_dialog.raise_()
            self._simulator_dialog.activateWindow()
            return self._simulator_dialog

        dialog = QDialog(self)
        dialog.setWindowTitle("模拟器演练面板")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setFixedSize(520, 420)
        dialog.setStyleSheet(build_qt_stylesheet(self.current_theme))
        p = self._palette()

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        warn_lbl = QLabel("◆ 仅用于协议 0.3 软件调试与异常保护演练，不产生任何真实高压。", dialog)
        warn_lbl.setStyleSheet(f"color: {p['warn']}; font-weight: bold; font-size: 9pt;")
        warn_lbl.setWordWrap(True)
        layout.addWidget(warn_lbl)

        # 区域 1：快捷测试预设（一键自动切换模拟器、配参并运行）
        preset_card = QFrame(dialog)
        preset_card.setProperty("card", True)
        preset_layout = QVBoxLayout(preset_card)
        preset_layout.setContentsMargins(12, 10, 12, 10)
        preset_layout.setSpacing(8)
        preset_title = QLabel("快捷测试场景（自动连接并开始）", preset_card)
        preset_title.setProperty("role", "section")
        preset_layout.addWidget(preset_title)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)

        def _launch_preset(key: str) -> None:
            dialog.accept()
            self.run_simulator_preset(key)

        btn_std = QtRoundedButton(
            "标准 U1mA (201点)", variant="primary", height=32,
            command=lambda: _launch_preset("standard"), parent=preset_card,
        )
        btn_fast = QtRoundedButton(
            "快速采样 (STEP=20)", variant="collab", height=32,
            command=lambda: _launch_preset("fast"), parent=preset_card,
        )
        btn_dbg = QtRoundedButton(
            "低压调试 (500uA)", variant="secondary", height=32,
            command=lambda: _launch_preset("debug_500"), parent=preset_card,
        )
        preset_row.addWidget(btn_std, 1)
        preset_row.addWidget(btn_fast, 1)
        preset_row.addWidget(btn_dbg, 1)
        preset_layout.addLayout(preset_row)
        layout.addWidget(preset_card)
        self._sim_preset_standard_button = btn_std
        self._sim_preset_fast_button = btn_fast
        self._sim_preset_debug_button = btn_dbg

        # 区域 2：内置 12 种故障注入演练
        fault_card = QFrame(dialog)
        fault_card.setProperty("card", True)
        fault_layout = QVBoxLayout(fault_card)
        fault_layout.setContentsMargins(12, 10, 12, 10)
        fault_layout.setSpacing(8)
        fault_title = QLabel("故障注入演练（验证协议保护、红/黄故障日志与无效结果拦截）", fault_card)
        fault_title.setProperty("role", "section")
        fault_layout.addWidget(fault_title)

        fault_row = QHBoxLayout()
        fault_row.setSpacing(8)
        fault_lbl = QLabel("故障场景", fault_card)
        fault_lbl.setProperty("role", "muted")
        fault_combo = QtStyledComboBox(fault_card, theme=self.current_theme)
        for code, text in _SIM_FAULTS:
            fault_combo.addItem(text, code)
        if self._pending_sim_fault:
            idx = fault_combo.findData(self._pending_sim_fault)
            if idx >= 0:
                fault_combo.setCurrentIndex(idx)
        fault_row.addWidget(fault_lbl)
        fault_row.addWidget(fault_combo, 1)
        fault_layout.addLayout(fault_row)
        self._sim_fault_combo = fault_combo

        status_lbl = QLabel(
            "提示：选择故障后点击「注入并运行本轮」，可在「操作日志 / 通信调试」查看自动红/黄着色与安全拦截。",
            fault_card,
        )
        status_lbl.setWordWrap(True)
        status_lbl.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
        fault_layout.addWidget(status_lbl)
        self._sim_status_label = status_lbl

        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        def _inject_and_run() -> None:
            fault_code = str(fault_combo.currentData() or "none")
            if self.current_mode != self.MODE_SIMULATOR:
                self.mode_combo.setCurrentText(self.MODE_SIMULATOR)
            if self.backend is not None:
                self.disconnect_backend(safe=False)
            self._pending_sim_fault = None if fault_code == "none" else fault_code
            dialog.accept()
            self.start_test()

        def _clear_and_reset() -> None:
            self.reset_simulator()
            fault_combo.setCurrentIndex(0)
            status_lbl.setText("已清除所有注入故障并复位模拟器。")
            status_lbl.setStyleSheet(f"color: {self._palette()['ok']}; font-weight: bold; font-size: 8.5pt;")

        btn_inject = QtRoundedButton(
            "注入并运行本轮", variant="stop", height=32, command=_inject_and_run, parent=fault_card,
        )
        btn_reset = QtRoundedButton(
            "清除故障并复位", variant="secondary", height=32, command=_clear_and_reset, parent=fault_card,
        )
        action_row.addWidget(btn_inject, 1)
        action_row.addWidget(btn_reset, 1)
        fault_layout.addLayout(action_row)
        layout.addWidget(fault_card)
        self._sim_inject_run_button = btn_inject
        self._sim_reset_button = btn_reset

        layout.addStretch(1)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_btn = QtRoundedButton("关闭", variant="secondary", width=84, height=30, command=dialog.reject, parent=dialog)
        close_row.addWidget(close_btn)
        layout.addLayout(close_row)

        parent_geo = self.frameGeometry()
        dialog.move(
            parent_geo.x() + max(0, (parent_geo.width() - dialog.width()) // 2),
            parent_geo.y() + max(0, (parent_geo.height() - dialog.height()) // 2),
        )
        self._simulator_dialog = dialog
        dialog.show()
        apply_windows_titlebar_theme(int(dialog.winId()), dark=(self.current_theme == "dark"))
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    # ---------------- 安全退出与资源释放 ----------------

    def _run_safe_shutdown(self, *, blocking: bool) -> None:
        coordinator = self.coordinator
        if coordinator is None or self.backend is None:
            return
        if self._measurement_running or coordinator.state in _ACTIVE_COORD_STATES:
            coordinator.request_stop()
            self._append_log(f"{self._timestamp()}  安全退出:发送 STOP")
            self._send_pending_actions()
        coordinator.request_disable_output()
        self._append_log(f"{self._timestamp()}  安全退出:发送 DISABLE_OUTPUT")
        self._send_pending_actions()
        coordinator.send_status_query()
        self._send_pending_actions()

        deadline = time.monotonic() + self.SAFE_SHUTDOWN_TIMEOUT_S
        while time.monotonic() < deadline:
            if blocking:
                self._process_lines()
                self._send_pending_actions()
                coordinator.poll()
                qapp = QApplication.instance()
                if qapp is not None:
                    qapp.processEvents()
            if coordinator.safety == "RESIDUAL_SAFE" or coordinator.state == POST_TEST_SAFE:
                self._append_log(f"{self._timestamp()}  安全退出:残压已确认安全")
                return
            if coordinator.result_state in _RESULT_DONE and coordinator.state == POST_TEST_MONITORING:
                coordinator.send_status_query()
                self._send_pending_actions()
            time.sleep(0.02 if blocking else 0)

    def cleanup(self, *, safe: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        self._tick_timer.stop()
        self._digit_timer.stop()
        self._chart_timer.stop()
        self._export_progress_hide_timer.stop()
        if hasattr(self, "_unread_poll_timer") and self._unread_poll_timer is not None:
            self._unread_poll_timer.stop()
        if hasattr(self, "_clock_ui_timer") and self._clock_ui_timer is not None:
            self._clock_ui_timer.stop()
        if hasattr(self, "_ntp_resync_timer") and self._ntp_resync_timer is not None:
            self._ntp_resync_timer.stop()
        for dlg_attr in ("_settings_dialog", "_feedback_dialog", "_simulator_dialog", "_login_dialog"):
            dlg = getattr(self, dlg_attr, None)
            if dlg is not None:
                try:
                    dlg.close()
                except Exception:
                    pass
                setattr(self, dlg_attr, None)
        try:
            self._persist_settings()
        except Exception:
            pass
        try:
            self.sound.stop_fault_alarm()
            self.sound.shutdown()
        except Exception:
            pass
        self.disconnect_backend(safe=safe)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._export_in_progress:
            QMessageBox.warning(
                self,
                "正在导出 Excel",
                "Excel 文件仍在写入，请等待进度完成后再关闭软件。",
            )
            event.ignore()
            return
        if self.backend is not None:
            if self.current_mode == self.MODE_SERIAL and (
                self._measurement_running
                or (self.coordinator is not None and self.coordinator.state in _ACTIVE_COORD_STATES)
            ):
                reply = QMessageBox.question(
                    self,
                    "确认退出",
                    "测试正在进行中,退出前将尝试停止升压并关闭高压输出。\n确定退出?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
        self.cleanup(safe=True)
        event.accept()


def main() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HV.VI.Tector.U1mATester.31")
        except Exception:
            pass
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(sys.argv)
    assert isinstance(app, QApplication)
    configure_qt_application_font(app)
    window = AppV3()
    window.show()
    if owns_app:
        sys.exit(app.exec())


if __name__ == "__main__":
    main()
