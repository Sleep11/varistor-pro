"""V3.1 Win11 Fluent 浅色 / 深色双主题体系（PySide6 QSS + 兼容旧常量）。"""

from __future__ import annotations

import ctypes
import sys
from typing import Any


# 等宽数字避免 1/8 等字形宽度不同造成采样刷新时左右跳动。
DIGIT_FONT = ("Consolas", 32, "bold")
DIGIT_UNIT_FONT = ("Microsoft YaHei", 11)
DIGIT_TITLE_FONT = ("Microsoft YaHei", 10, "bold")
PHASE_FONT = ("Microsoft YaHei", 9)
TITLE_FONT = ("Microsoft YaHei", 12, "bold")
SECTION_FONT = ("Microsoft YaHei", 9, "bold")
EMERGENCY_FONT = ("Microsoft YaHei", 10, "bold")

# 保留浅色默认常量，兼容历史引用与测试
UI_BG = "#F3F6FA"
CARD_BG = "#FFFFFF"
CONTROL_BORDER = "#DCE3EE"
TEXT_PRIMARY = "#171C26"
TEXT_MUTED = "#5C677D"
COMBO_FOCUS = "#0067C0"
COMBO_HOVER = "#F5F8FC"
COMBO_SELECT = "#DCEBFF"
COMBO_DISABLED_BG = "#F1F4F9"
COMBO_DISABLED_FG = "#98A2B3"

CONTROL_COLORS = {
    "primary": ("#107C41", "#0C6635", "#FFFFFF", "#107C41"),
    "secondary": ("#FFFFFF", "#F4F7FB", TEXT_PRIMARY, CONTROL_BORDER),
    "connected": ("#E9F7EF", "#E1F3E9", "#116A39", "#9FD4B6"),
    "stop": ("#FFF4E5", "#FFE8C7", "#B45309", "#F2B45A"),
    "danger": ("#C42B1C", "#A4261B", "#FFFFFF", "#C42B1C"),
    "clear": ("#FDF2F2", "#FCE4E4", "#B42318", "#F5B7B1"),
}

COLOR_OK = "#0F7B0F"
COLOR_START = "#107C41"
COLOR_START_ACTIVE = "#0C6635"
COLOR_WARN = "#D97706"
COLOR_ERR = "#C42B1C"
COLOR_HV_ON = "#D13438"
COLOR_MUTED = "#5C677D"
COLOR_PHASE_ACTIVE = "#0067C0"
COLOR_PHASE_DONE = "#107C41"
COLOR_PHASE_IDLE = "#98A2B3"
COLOR_SASH = "#7a93a8"
COLOR_SASH_HOVER = "#5f7a90"


FLUENT_PALETTES: dict[str, dict[str, Any]] = {
    "light": {
        "name": "light",
        "bg": "#EDF2F7",
        "header_bg": "#FFFFFF",
        "card_bg": "#FFFFFF",
        "card_subtle_bg": "#F5F8FC",
        "input_bg": "#FFFFFF",
        "input_hover_bg": "#F6F9FD",
        "input_disabled_bg": "#EEF2F7",
        "input_disabled_fg": "#6C7B93",
        "border": "#CFD9E6",
        "border_strong": "#B4C3D7",
        "divider": "#D8E1ED",
        "text_primary": "#0F172A",
        "text_secondary": "#2B3A52",
        "text_muted": "#4E5E76",
        "accent": "#0067C0",
        "accent_hover": "#0055A0",
        "accent_soft_bg": "#E7F2FF",
        "accent_soft_border": "#88BEF2",
        "select_bg": "#D9EAFF",
        "voltage_digit": "#0067C0",
        "current_digit": "#0F7B0F",
        "u1ma_digit": "#C42B1C",
        "ok": "#0F7B0F",
        "warn": "#C86A04",
        "err": "#C42B1C",
        "hv_on": "#D13438",
        "phase_active": "#0067C0",
        "phase_done": "#107C41",
        "phase_idle": "#7888A1",
        "pill_bg": "#E9F0F8",
        "safe_box_bg": "#E6F6EC",
        "unsafe_box_bg": "#FFF3E0",
        "tab_bg": "#E7EDF5",
        "scrollbar_bg": "#EEF3F8",
        "scrollbar_handle": "#BFCBD9",
        "scrollbar_handle_hover": "#8FA2BA",
        "gutter_bg": "#F5F8FC",
        "gutter_border": "#D5DFEB",
        "gutter_fg": "#66768E",
        "tx_color": "#0067C0",
        "rx_color": "#107C41",
        "combo_arrow": "#0067C0",
        "combo_arrow_disabled": "#7D8DA4",
        "log_err_fg": "#A81E15",
        "log_err_bg": "#FDEEEE",
        "log_warn_fg": "#9A4707",
        "log_warn_bg": "#FFF7DF",
        "log_ok_fg": "#0E6F0E",
        "log_section_fg": "#005AA8",
        "tok_session": "#3352C4",
        "tok_seq": "#0C6982",
        "tok_crc": "#6424C9",
        "chart_bg": "#FFFFFF",
        "chart_axis": "#475569",
        "chart_axis_secondary": "#CED8E6",
        "chart_text": "#1E293B",
        "chart_curve": "#0067C0",
        "chart_fill_rgba": (0, 103, 192, 26),
        "chart_limit": "#D13438",
        "chart_limit_text": "#B91C1C",
        "chart_v75": "#107C41",
        "chart_annotation_bg": (255, 255, 255, 238),
        "chart_tooltip_bg": (255, 255, 255, 248),
        "chart_active_ring": "#D97706",
        "chart_crosshair": "#7B8CA4",
        "buttons": {
            "primary": ("#107C41", "#0B6433", "#FFFFFF", "#0D6E39", "#E3E9F0", "#76869C", "#CDD6E2"),
            "accent": ("#0067C0", "#0055A0", "#FFFFFF", "#005BAC", "#E3E9F0", "#76869C", "#CDD6E2"),
            "collab": ("#EDF5FF", "#DCEBFF", "#00549E", "#99C4F2", "#EEF2F7", "#76869C", "#D2DCE8"),
            "secondary": ("#FFFFFF", "#F1F5FA", "#0F172A", "#C4D0E0", "#EEF2F7", "#76869C", "#D5DFEB"),
            "connected": ("#E5F5EC", "#D7EFE1", "#0E6234", "#86CCA4", "#E5F5EC", "#0E6234", "#86CCA4"),
            "nav_active": ("#E5F1FF", "#D5E8FF", "#005BB0", "#82B9F0", "#E5F1FF", "#005BB0", "#82B9F0"),
            "stop": ("#FFF2DF", "#FFE4BE", "#9E4707", "#EAA94B", "#EEF2F7", "#76869C", "#D5DFEB"),
            "danger": ("#C42B1C", "#A42216", "#FFFFFF", "#A82317", "#FCECEC", "#B8605B", "#E6B6B3"),
            "clear": ("#FDF0F0", "#FBE0E0", "#A82017", "#EEA8A2", "#EEF2F7", "#76869C", "#D5DFEB"),
            "ghost": ("#EDF2F8", "#E0E8F2", "#172030", "#C8D4E4", "#EEF2F7", "#76869C", "#D5DFEB"),
        },
        "segments": {
            "blue": ("#E6F2FF", "#D6E8FF", "#005BB0", "#0067C0"),
            "orange": ("#FFF1DF", "#FFE3BF", "#AE5100", "#D97706"),
        },
    },
    "dark": {
        "name": "dark",
        "bg": "#0E131D",
        "header_bg": "#151C2B",
        "card_bg": "#172030",
        "card_subtle_bg": "#1C273A",
        "input_bg": "#111826",
        "input_hover_bg": "#192437",
        "input_disabled_bg": "#131A27",
        "input_disabled_fg": "#7C8EA8",
        "border": "#2A3850",
        "border_strong": "#3E5272",
        "divider": "#253349",
        "text_primary": "#F3F6FB",
        "text_secondary": "#D4DFEE",
        "text_muted": "#9FB0C8",
        "accent": "#4CC2FF",
        "accent_hover": "#6AD0FF",
        "accent_soft_bg": "#15324E",
        "accent_soft_border": "#3E89CE",
        "select_bg": "#1D3D5E",
        "voltage_digit": "#4CC2FF",
        "current_digit": "#4ADE80",
        "u1ma_digit": "#FF6B6B",
        "ok": "#4ADE80",
        "warn": "#FBBF24",
        "err": "#F87171",
        "hv_on": "#FF5A5F",
        "phase_active": "#4CC2FF",
        "phase_done": "#4ADE80",
        "phase_idle": "#788AA4",
        "pill_bg": "#1F2B40",
        "safe_box_bg": "#103224",
        "unsafe_box_bg": "#3A2216",
        "tab_bg": "#141C2A",
        "scrollbar_bg": "#121824",
        "scrollbar_handle": "#344560",
        "scrollbar_handle_hover": "#4B6285",
        "gutter_bg": "#121926",
        "gutter_border": "#253349",
        "gutter_fg": "#7E91AD",
        "tx_color": "#4CC2FF",
        "rx_color": "#4ADE80",
        "combo_arrow": "#4CC2FF",
        "combo_arrow_disabled": "#5A6E8A",
        "log_err_fg": "#FCA5A5",
        "log_err_bg": "#3B1820",
        "log_warn_fg": "#FDE047",
        "log_warn_bg": "#362712",
        "log_ok_fg": "#4ADE80",
        "log_section_fg": "#60CDFF",
        "tok_session": "#93C5FD",
        "tok_seq": "#67E8F9",
        "tok_crc": "#C4B5FD",
        "chart_bg": "#121926",
        "chart_axis": "#7C90AD",
        "chart_axis_secondary": "#27354C",
        "chart_text": "#D4DFEE",
        "chart_curve": "#4CC2FF",
        "chart_fill_rgba": (76, 194, 255, 34),
        "chart_limit": "#F87171",
        "chart_limit_text": "#FCA5A5",
        "chart_v75": "#4ADE80",
        "chart_annotation_bg": (18, 25, 38, 236),
        "chart_tooltip_bg": (15, 21, 33, 248),
        "chart_active_ring": "#FBBF24",
        "chart_crosshair": "#7B90AE",
        "buttons": {
            "primary": ("#16A34A", "#15803D", "#FFFFFF", "#15803D", "#1B2435", "#6E809B", "#2A3850"),
            "accent": ("#0284C7", "#0369A1", "#FFFFFF", "#0369A1", "#1B2435", "#6E809B", "#2A3850"),
            "collab": ("#16304C", "#1E4064", "#86D9FF", "#326498", "#161E2C", "#6E809B", "#263449"),
            "secondary": ("#1E293B", "#27364E", "#EDF2FA", "#374A68", "#161E2C", "#6E809B", "#263449"),
            "connected": ("#113627", "#164431", "#52E88A", "#258F59", "#113627", "#52E88A", "#258F59"),
            "nav_active": ("#153352", "#1C4168", "#68D0FF", "#3F89CF", "#153352", "#68D0FF", "#3F89CF"),
            "stop": ("#3D2712", "#523518", "#FCD34D", "#D97706", "#161E2C", "#6E809B", "#263449"),
            "danger": ("#DC2626", "#B91C1C", "#FFFFFF", "#EF4444", "#2E161A", "#B76D73", "#5F2D34"),
            "clear": ("#3A1920", "#4E222B", "#FCA5A5", "#B91C1C", "#161E2C", "#6E809B", "#263449"),
            "ghost": ("#1D283A", "#26354C", "#E4ECF7", "#334663", "#161E2C", "#6E809B", "#263449"),
        },
        "segments": {
            "blue": ("#153352", "#1C4168", "#68D0FF", "#4CC2FF"),
            "orange": ("#3D2612", "#523418", "#FCD34D", "#F59E0B"),
        },
    },
}


def get_fluent_palette(theme: str = "light") -> dict[str, Any]:
    key = "dark" if str(theme).strip().lower() == "dark" else "light"
    return FLUENT_PALETTES[key]


def apply_windows_titlebar_theme(hwnd: int, *, dark: bool) -> None:
    """在 Windows 10/11 上同步原生标题栏深浅色并立即触发非客户区重绘，避免与客户区切换错拍。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32
        hwnd_ptr = ctypes.c_void_p(int(hwnd))
        value = ctypes.c_int(1 if dark else 0)
        applied = False
        for attr in (20, 19):
            result = dwmapi.DwmSetWindowAttribute(
                hwnd_ptr,
                ctypes.c_uint(attr),
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if result == 0:
                applied = True
                break
        if applied:
            # SWP_NOSIZE|SWP_NOMOVE|SWP_NOZORDER|SWP_NOACTIVATE|SWP_FRAMECHANGED
            user32.SetWindowPos(hwnd_ptr, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    except Exception:
        pass


def build_qt_stylesheet(theme: str = "light") -> str:
    """构建 V3.1 Win11 Fluent 浅色 / 深色 PySide6 样式表。"""
    p = get_fluent_palette(theme)
    btn_rules: list[str] = []
    for variant, (bg, hover, fg, border, d_bg, d_fg, d_border) in p["buttons"].items():
        weight = "bold" if variant in ("primary", "accent", "danger", "stop", "nav_active", "connected", "collab") else "normal"
        focus_border = p["hv_on"] if variant == "danger" else p["accent"]
        btn_rules.append(
            f"""
            QPushButton[variant="{variant}"] {{
                background-color: {bg};
                color: {fg};
                border: 1px solid {border};
                border-radius: 6px;
                padding: 2px 10px;
                font-weight: {weight};
                outline: none;
            }}
            QPushButton[variant="{variant}"]:hover {{
                background-color: {hover};
                border-color: {focus_border if variant in ("secondary", "ghost") else border};
            }}
            QPushButton[variant="{variant}"]:focus {{
                border: 2px solid {focus_border};
                padding: 1px 9px;
            }}
            QPushButton[variant="{variant}"]:pressed {{
                background-color: {hover};
            }}
            QPushButton[variant="{variant}"]:disabled {{
                background-color: {d_bg};
                color: {d_fg};
                border: 1px solid {d_border};
            }}
            """
        )

    seg_rules: list[str] = []
    for accent, (s_bg, s_hover, s_fg, s_border) in p["segments"].items():
        seg_rules.append(
            f"""
            QPushButton[segmentAccent="{accent}"] {{
                background-color: {p["input_bg"]};
                color: {p["text_secondary"]};
                border: 1px solid {p["border"]};
                border-radius: 6px;
                padding: 2px 8px;
                font-weight: normal;
            }}
            QPushButton[segmentAccent="{accent}"]:hover {{
                background-color: {p["input_hover_bg"]};
                border: 1px solid {p["border_strong"]};
            }}
            QPushButton[segmentAccent="{accent}"]:checked {{
                background-color: {s_bg};
                color: {s_fg};
                border: 1px solid {s_border};
                font-weight: bold;
            }}
            QPushButton[segmentAccent="{accent}"]:checked:hover {{
                background-color: {s_hover};
            }}
            QPushButton[segmentAccent="{accent}"]:disabled {{
                background-color: {p["input_disabled_bg"]};
                color: {p["input_disabled_fg"]};
                border: 1px solid {p["border"]};
            }}
            """
        )

    return f"""
    QMainWindow, QDialog {{
        background-color: {p["bg"]};
        color: {p["text_primary"]};
    }}
    QWidget#AppShell, QWidget#PageWidget {{
        background-color: {p["bg"]};
    }}
    QFrame[headerCard="true"] {{
        background-color: {p["header_bg"]};
        border: 1px solid {p["border"]};
        border-radius: 8px;
    }}
    QFrame[card="true"] {{
        background-color: {p["card_bg"]};
        border: 1px solid {p["border"]};
        border-radius: 8px;
    }}
    QFrame[subtleCard="true"] {{
        background-color: {p["card_subtle_bg"]};
        border: 1px solid {p["border"]};
        border-radius: 6px;
    }}
    QFrame[divider="true"] {{
        background-color: {p["divider"]};
        max-height: 1px;
        min-height: 1px;
    }}
    QMenuBar {{
        background-color: {p["bg"]};
        color: {p["text_primary"]};
        border-bottom: 1px solid {p["divider"]};
    }}
    QMenuBar::item {{
        padding: 4px 10px;
        background: transparent;
        border-radius: 4px;
    }}
    QMenuBar::item:selected {{
        background-color: {p["select_bg"]};
        color: {p["text_primary"]};
    }}
    QMenu {{
        background-color: {p["card_bg"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border_strong"]};
        border-radius: 6px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 22px;
        border-radius: 4px;
    }}
    QMenu::item:selected {{
        background-color: {p["select_bg"]};
        color: {p["text_primary"]};
    }}
    QMenu::separator {{
        height: 1px;
        background: {p["divider"]};
        margin: 4px 8px;
    }}
    QLabel {{
        color: {p["text_primary"]};
        background: transparent;
    }}
    QLabel[role="title"] {{
        font-size: 12.5pt;
        font-weight: bold;
        color: {p["text_primary"]};
    }}
    QLabel[role="section"] {{
        font-size: 9.5pt;
        font-weight: bold;
        color: {p["text_primary"]};
    }}
    QLabel[role="muted"] {{
        color: {p["text_muted"]};
    }}
    QLabel[role="pill"] {{
        background-color: {p["pill_bg"]};
        color: {p["text_secondary"]};
        border: 1px solid {p["border"]};
        border-radius: 10px;
        padding: 2px 10px;
        font-size: 8.5pt;
    }}
    QLabel[role="resultHeading"] {{
        font-size: 9.5pt;
        font-weight: bold;
        color: {p["text_muted"]};
    }}
    QLabel[role="resultBig"] {{
        font-size: 24pt;
        font-weight: bold;
        color: {p["u1ma_digit"]};
    }}
    QLineEdit {{
        background-color: {p["input_bg"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border_strong"]};
        border-radius: 6px;
        padding: 3px 8px;
        min-height: 20px;
        selection-background-color: {p["select_bg"]};
        selection-color: {p["text_primary"]};
    }}
    QLineEdit:hover {{
        background-color: {p["input_hover_bg"]};
        border: 1px solid {p["accent_soft_border"]};
    }}
    QLineEdit:focus {{
        border: 2px solid {p["accent"]};
        padding: 2px 7px;
    }}
    QLineEdit:disabled {{
        background-color: {p["input_disabled_bg"]};
        color: {p["input_disabled_fg"]};
        border: 1px solid {p["border"]};
    }}
    QComboBox {{
        background-color: {p["input_bg"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border_strong"]};
        border-radius: 6px;
        padding: 3px 24px 3px 8px;
        min-height: 20px;
    }}
    QComboBox:hover {{
        background-color: {p["input_hover_bg"]};
        border: 1px solid {p["accent"]};
    }}
    QComboBox:focus {{
        border: 2px solid {p["accent"]};
        padding: 2px 23px 2px 7px;
    }}
    QComboBox:disabled {{
        background-color: {p["input_disabled_bg"]};
        color: {p["input_disabled_fg"]};
        border: 1px solid {p["border"]};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        image: none;
        width: 0px;
        height: 0px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {p["card_bg"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border_strong"]};
        selection-background-color: {p["select_bg"]};
        selection-color: {p["text_primary"]};
        outline: 0;
        padding: 3px;
    }}
    QSlider::groove:horizontal {{
        height: 5px;
        background: {p["divider"]};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {p["accent"]};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        background: {p["accent"]};
        border: 2px solid {p["card_bg"]};
        width: 13px;
        height: 13px;
        margin: -5px 0;
        border-radius: 7px;
    }}
    QSlider::handle:horizontal:hover {{
        background: {p["accent_hover"]};
    }}
    QSlider::handle:horizontal:disabled {{
        background: {p["border_strong"]};
    }}
    QCheckBox {{
        color: {p["text_primary"]};
        spacing: 6px;
        background: transparent;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 4px;
        border: 1px solid {p["border_strong"]};
        background-color: {p["input_bg"]};
    }}
    QCheckBox::indicator:hover {{
        border: 1px solid {p["accent"]};
    }}
    QCheckBox::indicator:checked {{
        background-color: {p["accent"]};
        border: 1px solid {p["accent"]};
    }}
    QCheckBox::indicator:disabled {{
        background-color: {p["input_disabled_bg"]};
        border: 1px solid {p["border"]};
    }}
    QTabWidget::pane {{
        background-color: {p["card_bg"]};
        border: 1px solid {p["border"]};
        border-radius: 8px;
        top: -1px;
    }}
    QTabBar::tab {{
        background-color: {p["tab_bg"]};
        color: {p["text_muted"]};
        border: 1px solid {p["border"]};
        border-bottom: none;
        border-top-left-radius: 6px;
        border-top-right-radius: 6px;
        padding: 6px 14px;
        margin-right: 3px;
    }}
    QTabBar::tab:selected {{
        background-color: {p["card_bg"]};
        color: {p["text_primary"]};
        font-weight: bold;
    }}
    QTabBar::tab:hover:!selected {{
        background-color: {p["input_hover_bg"]};
        color: {p["text_primary"]};
    }}
    QProgressBar {{
        background-color: {p["divider"]};
        border: none;
        border-radius: 3px;
        height: 7px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {p["ok"]};
        border-radius: 3px;
    }}
    QPlainTextEdit, QTextEdit {{
        background-color: {p["card_bg"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border"]};
        border-radius: 8px;
        selection-background-color: {p["select_bg"]};
        selection-color: {p["text_primary"]};
    }}
    QListWidget {{
        background-color: {p["card_bg"]};
        color: {p["text_primary"]};
        border: 1px solid {p["border"]};
        border-radius: 8px;
        padding: 4px;
        outline: 0;
    }}
    QListWidget::item {{
        border-radius: 6px;
        padding: 7px 10px;
        margin: 2px 0px;
        color: {p["text_primary"]};
    }}
    QListWidget::item:hover {{
        background-color: {p["input_hover_bg"]};
    }}
    QListWidget::item:selected {{
        background-color: {p["accent_soft_bg"]};
        color: {p["accent"]};
        border: 1px solid {p["accent_soft_border"]};
        font-weight: bold;
    }}
    QScrollBar:vertical {{
        background: {p["scrollbar_bg"]};
        width: 10px;
        border-radius: 5px;
    }}
    QScrollBar::handle:vertical {{
        background: {p["scrollbar_handle"]};
        min-height: 24px;
        border-radius: 5px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p["scrollbar_handle_hover"]};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: {p["scrollbar_bg"]};
        height: 10px;
        border-radius: 5px;
    }}
    QScrollBar::handle:horizontal {{
        background: {p["scrollbar_handle"]};
        min-width: 24px;
        border-radius: 5px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {p["scrollbar_handle_hover"]};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0px;
    }}
    {"".join(btn_rules)}
    {"".join(seg_rules)}
    """


def apply_theme(style: Any = None, *, bg: str = UI_BG) -> Any:
    """保留用于兼容旧 Tk 模块测试，按需延迟导入 ttk。"""
    from tkinter import ttk

    style = style or ttk.Style()
    try:
        if style.theme_use() != "clam":
            style.theme_use("clam")
    except Exception:
        pass
    try:
        style.configure("TPanedwindow", background=bg, sashthickness=1)
    except Exception:
        pass
    for name in (
        "TFrame", "TLabelframe", "TLabelframe.Label", "TNotebook", "TNotebook.Tab",
        "TLabel", "TButton", "TCheckbutton", "TRadiobutton", "TMenubutton",
        "TPanedwindow", "TSeparator",
    ):
        try:
            style.configure(name, background=bg)
        except Exception:
            pass
    style.configure("Title.TLabel", font=TITLE_FONT, background=bg)
    style.configure("Card.TFrame", background=CARD_BG)
    style.configure("Card.TLabel", background=CARD_BG, foreground=TEXT_PRIMARY)
    style.configure("Card.TNotebook", background=CARD_BG, borderwidth=0)
    style.configure(
        "Card.TNotebook.Tab", background="#EAF0F5", foreground=TEXT_MUTED,
        padding=(14, 7), borderwidth=0,
    )
    style.map(
        "Card.TNotebook.Tab",
        background=[("selected", CARD_BG), ("active", "#F7FAFC")],
        foreground=[("selected", TEXT_PRIMARY), ("active", TEXT_PRIMARY)],
    )
    style.configure("Section.TLabel", font=SECTION_FONT, background=bg)
    style.configure(
        "Modern.TCombobox",
        font=("Microsoft YaHei", 10),
        padding=(8, 0),
        relief="flat",
        borderwidth=1,
        background=CARD_BG,
        foreground=TEXT_PRIMARY,
        fieldbackground=CARD_BG,
        bordercolor=CONTROL_BORDER,
        lightcolor=CONTROL_BORDER,
        darkcolor=CONTROL_BORDER,
        arrowcolor=TEXT_MUTED,
        arrowsize=15,
    )
    style.map(
        "Modern.TCombobox",
        fieldbackground=[
            ("disabled", COMBO_DISABLED_BG),
            ("readonly", CARD_BG),
            ("focus", CARD_BG),
            ("active", COMBO_HOVER),
        ],
        foreground=[("disabled", COMBO_DISABLED_FG), ("!disabled", TEXT_PRIMARY)],
        bordercolor=[
            ("disabled", CONTROL_BORDER),
            ("focus", COMBO_FOCUS),
            ("active", COMBO_FOCUS),
            ("!focus", CONTROL_BORDER),
        ],
        lightcolor=[("focus", COMBO_FOCUS), ("!focus", CONTROL_BORDER)],
        darkcolor=[("focus", COMBO_FOCUS), ("!focus", CONTROL_BORDER)],
        arrowcolor=[("disabled", COMBO_DISABLED_FG), ("focus", COMBO_FOCUS)],
    )
    style.configure("Primary.TButton", font=("Microsoft YaHei", 10, "bold"))
    style.configure("Danger.TButton", font=("Microsoft YaHei", 9))
    style.configure("Emergency.TButton", font=EMERGENCY_FONT, foreground=COLOR_ERR, background=bg)
    style.configure(
        "ResultBig.TLabel", font=("Microsoft YaHei", 24, "bold"),
        foreground=COLOR_ERR, background=bg,
    )
    style.configure(
        "ResultLabel.TLabel", font=("Microsoft YaHei", 10),
        foreground="#555555", background=bg,
    )
    style.configure(
        "DigitTitle.TLabel", font=DIGIT_TITLE_FONT,
        foreground="#111827", background=bg,
    )
    style.configure(
        "DigitUnit.TLabel", font=DIGIT_UNIT_FONT,
        foreground="#555555", background=bg,
    )
    style.configure(
        "SimWarn.TLabel", font=("Microsoft YaHei", 9),
        foreground=COLOR_WARN, background=bg,
    )
    style.configure("Small.TButton", font=("Microsoft YaHei", 8), padding=(2, 0))
    style.configure(
        "Export.Horizontal.TProgressbar",
        troughcolor="#E4EAF0", background=COLOR_START,
        bordercolor="#E4EAF0", lightcolor=COLOR_START, darkcolor=COLOR_START,
        thickness=6,
    )
    style.configure("StatusOk.TLabel", foreground=COLOR_OK, background=bg)
    style.configure("StatusWarn.TLabel", foreground=COLOR_WARN, background=bg)
    style.configure("StatusErr.TLabel", foreground=COLOR_ERR, background=bg)
    style.configure("CardStatusOk.TLabel", foreground=COLOR_OK, background=CARD_BG)
    style.configure("CardStatusWarn.TLabel", foreground=COLOR_WARN, background=CARD_BG)
    style.configure("CardStatusErr.TLabel", foreground=COLOR_ERR, background=CARD_BG)
    style.configure(
        "CardHvOn.TLabel", foreground=COLOR_HV_ON,
        font=("Microsoft YaHei", 9, "bold"), background=CARD_BG,
    )
    style.configure(
        "HvOn.TLabel", foreground=COLOR_HV_ON,
        font=("Microsoft YaHei", 10, "bold"), background=bg,
    )
    style.configure(
        "PhaseActive.TLabel", foreground=COLOR_PHASE_ACTIVE,
        font=PHASE_FONT, background=bg,
    )
    style.configure(
        "PhaseDone.TLabel", foreground=COLOR_PHASE_DONE,
        font=PHASE_FONT, background=bg,
    )
    style.configure(
        "PhaseIdle.TLabel", foreground=COLOR_PHASE_IDLE,
        font=PHASE_FONT, background=bg,
    )
    return style
