"""V3.1 测试数据导出：独立于 Tk 与测试状态机。"""

from __future__ import annotations

import ctypes
import html
import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable

from .calculations import MeasurementPoint, calculate_alpha, calculate_u01ma
from .log_highlighting import LOG_LINE_HEIGHT_PERCENT, render_highlighted_log_html
from .protocol import PROTOCOL_VERSION
from .sensitivity import redact_sensitive_frame, redact_sensitive_text
from .version import SOFTWARE_VERSION

if TYPE_CHECKING:
    from .coordinator import TestCoordinator
    from openpyxl import Workbook


_FONT = "Microsoft YaHei"
_FRAME_FIELD_RE = re.compile(r"(?:^|,)(SESSION|SEQ|OUT)=([^,]+)")
_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
ProgressCallback = Callable[[int, str], None]


@dataclass(frozen=True)
class _ExcelBackend:
    workbook: Any
    write_only_cell: Any
    alignment: Any
    font: Any
    get_column_letter: Any
    header_fill: Any
    alternate_fill: Any
    ok_fill: Any
    warning_fill: Any
    title_fill: Any


@lru_cache(maxsize=1)
def _excel_backend() -> _ExcelBackend:
    """仅在 Excel 公共路径首次使用时加载体积较大的 openpyxl。"""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    return _ExcelBackend(
        workbook=Workbook,
        write_only_cell=WriteOnlyCell,
        alignment=Alignment,
        font=Font,
        get_column_letter=get_column_letter,
        header_fill=PatternFill("solid", fgColor="DCEAF4"),
        alternate_fill=PatternFill("solid", fgColor="F7FAFC"),
        ok_fill=PatternFill("solid", fgColor="EAF6EE"),
        warning_fill=PatternFill("solid", fgColor="FFF4E5"),
        title_fill=PatternFill("solid", fgColor="123B5D"),
    )


def prepare_excel_backend() -> None:
    """在调用线程准备 Excel 依赖；Tk 应在主线程调用后再启动导出线程。"""
    _excel_backend()

_COORDINATOR_STATE_DISPLAY = {
    "DISCONNECTED": "未连接", "CONNECTED_UNVERIFIED": "已连接，待验证",
    "HANDSHAKING": "协议握手中", "VERIFIED_IDLE": "设备已验证，待机",
    "ARMING": "安全确认中", "READY_TO_SEND": "准备发送",
    "WAITING_DATA": "等待采样数据", "PROCESSING_DATA": "处理采样数据",
    "STOPPING": "正在停止并关断高压", "POST_TEST_MONITORING": "放电监测中",
    "POST_TEST_SAFE": "测试结束，残压安全", "FAULTED": "故障停止",
}
_RESULT_STATE_DISPLAY = {
    "NOT_STARTED": "未开始", "ACTIVE": "测试进行中",
    "VALID_COMPLETE": "测试有效完成", "MANUAL_TERMINATED": "人工停止",
    "INVALID_FAULT": "测试无效（故障）",
}
_SAFETY_DISPLAY = {
    "UNKNOWN": "状态未知", "OUTPUT_ENABLED": "高压输出中",
    "DISABLE_COMMANDED": "已命令关闭高压", "HV_DISABLE_CONFIRMED": "高压关闭反馈已确认",
    "DISCHARGING": "放电监测中", "RESIDUAL_SAFE": "残压安全",
}
_STOP_REASON_DISPLAY = {
    "TARGET_REACHED": "达到目标并完成本地关断",
}


@dataclass(frozen=True)
class ExportContext:
    product_id: str
    batch_id: str
    mode: str
    port: str
    baud: str
    parameter_mode: str
    profile_id: str
    exported_at: datetime
    events: tuple[dict[str, object], ...]
    operation_log: str = ""
    communication_log: str = ""
    axis_mode: str = "电压-电流"
    device_code: str = ""
    time_source: str = ""


def _windows_desktop_directory() -> Path | None:
    if os.name != "nt":
        return None

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

        @classmethod
        def from_uuid(cls, value: str) -> "GUID":
            raw = uuid.UUID(value)
            data = raw.bytes_le
            return cls.from_buffer_copy(data)

    # FOLDERID_Desktop
    folder_id = GUID.from_uuid("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")
    path_ptr = ctypes.c_wchar_p()
    try:
        result = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(path_ptr)
        )
        if result != 0 or not path_ptr.value:
            return None
        return Path(path_ptr.value)
    except (AttributeError, OSError):
        return None
    finally:
        if path_ptr.value:
            try:
                ctypes.windll.ole32.CoTaskMemFree(path_ptr)
            except (AttributeError, OSError):
                pass


def desktop_directory() -> Path:
    known = _windows_desktop_directory()
    if known is not None:
        return known
    fallback = Path.home() / "Desktop"
    return fallback if fallback.exists() else Path.home()


def safe_export_stem(*parts: str, fallback: str = "u1ma") -> str:
    cleaned: list[str] = []
    for part in parts:
        value = _INVALID_FILENAME.sub("_", str(part).strip()).strip(" ._")
        if value:
            cleaned.append(value[:48])
    return "_".join(cleaned) or fallback


def _display_with_code(value: object, mapping: dict[str, str]) -> str:
    code = "" if value is None else str(value).strip()
    if not code:
        return "-"
    return f"{mapping.get(code, '未识别状态')}（{code}）"


def _timezone_text(value: datetime) -> str:
    offset = value.utcoffset()
    if offset is None:
        return value.tzname() or "本地时区未提供"
    total_minutes = int(offset.total_seconds() / 60)
    sign = "+" if total_minutes >= 0 else "-"
    total_minutes = abs(total_minutes)
    offset_text = f"UTC{sign}{total_minutes // 60:02d}:{total_minutes % 60:02d}"
    name = value.tzname()
    if not name or name == offset_text or name.startswith("UTC+") or name.startswith("UTC-"):
        return offset_text
    return f"{name}（{offset_text}）"


def _header_row(sheet, columns: Iterable[str]) -> None:
    excel = _excel_backend()
    sheet.append(list(columns))
    for cell in sheet[1]:
        cell.font = excel.font(name=_FONT, bold=True, color="1F2937")
        cell.fill = excel.header_fill
        cell.alignment = excel.alignment(horizontal="center", vertical="center")


def _style_data_rows(sheet, *, start_row: int = 2) -> None:
    excel = _excel_backend()
    for row_index in range(start_row, sheet.max_row + 1):
        if row_index % 2 == 1:
            for cell in sheet[row_index]:
                cell.fill = excel.alternate_fill
        for cell in sheet[row_index]:
            cell.font = excel.font(name=_FONT, size=10)
            cell.alignment = excel.alignment(vertical="top")


def _event_fields(event: dict[str, object]) -> tuple[str, str, str]:
    line = str(event.get("line", ""))
    values = {name: value for name, value in _FRAME_FIELD_RE.findall(line)}
    return values.get("SESSION", ""), values.get("SEQ", ""), values.get("OUT", "")


def _calc_alpha_metrics(coordinator: "TestCoordinator") -> tuple[Decimal | None, Decimal | None]:
    final = coordinator.final_result
    if final is None or final.u1ma_v is None or not coordinator.samples:
        return None, None
    pts = [
        MeasurementPoint(
            voltage_v=s.voltage_v,
            current_ua=s.current_ua,
            out=s.out,
            v_status=s.v_status,
            i_status=s.i_status,
        )
        for s in coordinator.samples
    ]
    u01 = calculate_u01ma(pts)
    alpha = calculate_alpha(final.u1ma_v, u01)
    return u01, alpha


def _summary_pairs(coordinator: "TestCoordinator", context: ExportContext) -> list[tuple[str, object]]:
    final = coordinator.final_result
    counters = coordinator.counters
    u01ma_v, alpha_val = _calc_alpha_metrics(coordinator)
    limit_text = str(coordinator.config.limit)
    standard = context.parameter_mode == "标准测试" and limit_text == "1000"
    return [
        ("软件版本", SOFTWARE_VERSION),
        ("协议版本", PROTOCOL_VERSION),
        ("Hardware Profile", context.profile_id),
        ("设备型号", coordinator._device or "-"),
        ("固件版本", coordinator._firmware or "-"),
        ("BOOT_ID", coordinator._boot_id or "-"),
        ("SESSION", coordinator._session or "-"),
        ("产品编号", context.product_id or "-"),
        ("批次", context.batch_id or "-"),
        ("导出时间（本地）", context.exported_at.isoformat(sep=" ", timespec="seconds")),
        ("当前时区", _timezone_text(context.exported_at)),
        ("时间同步来源", context.time_source or "本机时钟"),
        ("连接模式", context.mode),
        ("串口", context.port or "-"),
        ("波特率", context.baud),
        ("参数模式", context.parameter_mode),
        ("LIMIT µA", str(coordinator.config.limit)),
        ("OUT_START", coordinator.config.out_start),
        ("OUT_MAX", coordinator.config.out_max),
        ("STEP", coordinator.config.step),
        ("SETTLE_MS", coordinator.config.settle_ms),
        ("SAMPLE_WAIT_MS", coordinator.config.sample_wait_ms),
        ("RESPONSE_TIMEOUT_MS", coordinator.config.response_timeout_ms),
        ("协调器状态", _display_with_code(coordinator.state, _COORDINATOR_STATE_DISPLAY)),
        ("采样点数", len(coordinator.samples)),
        (
            "U1mA V" if standard else f"阈值 {limit_text} µA 对应电压 V",
            "-" if final is None or final.u1ma_v is None else final.u1ma_v,
        ),
        ("U0.1mA V", "-" if u01ma_v is None else u01ma_v),
        ("非线性系数 α", "-" if alpha_val is None else alpha_val),
        (
            "0.75U1mA V" if standard else "75% 阈值电压 V",
            "-" if final is None or final.v75_v is None else final.v75_v,
        ),
        (
            "I75 µA" if standard else "75% 电压对应电流 µA",
            "-" if final is None or final.i75_ua is None else final.i75_ua,
        ),
        ("是否标准 U1mA 测试", "是" if standard else f"否（调试阈值 {limit_text} µA）"),
        ("测试机台", context.device_code or "-"),
        ("测试有效性", _display_with_code(coordinator.result_state, _RESULT_STATE_DISPLAY)),
        ("停止原因", _display_with_code(None if final is None else final.stop_reason, _STOP_REASON_DISPLAY)),
        ("残压状态", _display_with_code(coordinator.safety, _SAFETY_DISPLAY)),
        ("通信发送/接收", f"{counters.send_count} / {counters.recv_count}"),
        ("超时/CRC/格式错误", f"{counters.timeout_count} / {counters.crc_error_count} / {counters.format_error_count}"),
        ("SESSION/SEQ/OUT 错误", f"{counters.session_mismatch_count} / {counters.seq_mismatch_count} / {counters.out_mismatch_count}"),
        ("采样/ERR/EVENT/迟到", f"{counters.sample_error_count} / {counters.err_count} / {counters.event_count} / {counters.late_frame_count}"),
    ]


def build_excel_workbook(
    coordinator: "TestCoordinator", context: ExportContext,
    progress: ProgressCallback | None = None,
) -> Workbook:
    excel = _excel_backend()
    workbook = excel.workbook()
    summary = workbook.active
    summary.title = "测试概要"
    summary.merge_cells("A1:B1")
    summary["A1"] = "氧化锌电阻片 U1mA 测试概要"
    summary["A1"].font = excel.font(name=_FONT, size=15, bold=True, color="FFFFFF")
    summary["A1"].fill = excel.title_fill
    summary["A1"].alignment = excel.alignment(horizontal="center", vertical="center")
    summary.row_dimensions[1].height = 28
    summary_pairs = _summary_pairs(coordinator, context)
    result_label_suffixes = ("对应电压 V", "U1mA V", "U0.1mA V", "非线性系数 α", "0.75U1mA V", "I75 µA", "75% 阈值电压 V", "75% 电压对应电流 µA")
    conclusion_exact = {"测试有效性", "停止原因", "残压状态", "是否标准 U1mA 测试"}
    for label, value in summary_pairs:
        summary.append([label, value])
    summary.column_dimensions["A"].width = 28
    summary.column_dimensions["B"].width = 36
    summary.freeze_panes = "A2"
    for row in range(2, summary.max_row + 1):
        summary.cell(row, 1).font = excel.font(name=_FONT, bold=True, color="34495E")
        summary.cell(row, 1).fill = excel.header_fill
        summary.cell(row, 2).font = excel.font(name=_FONT)
        summary.cell(row, 2).alignment = excel.alignment(wrap_text=True, vertical="top")
        label = str(summary.cell(row, 1).value)
        if label in result_label_suffixes or label.endswith("对应电压 V") or label.endswith("对应电流 µA"):
            summary.cell(row, 2).number_format = "0.00"
        if label in conclusion_exact or label in result_label_suffixes or label.endswith("对应电压 V") or label.endswith("对应电流 µA"):
            summary.cell(row, 2).fill = (
                excel.ok_fill if coordinator.result_state == "VALID_COMPLETE" else excel.warning_fill
            )
    if progress is not None:
        progress(12, "正在整理测试概要")

    samples = workbook.create_sheet("采样数据")
    _header_row(samples, (
        "SEQ", "OUT", "电压 V", "电流 µA", "电压状态", "电流状态",
        "I_BOUND µA", "SAMPLE_ID", "停止原因",
        "OUTPUT_COMMAND_DISABLED", "HV_DISABLE_FEEDBACK", "原始帧",
    ))
    sample_total = max(1, len(coordinator.samples))
    for sample_index, sample in enumerate(coordinator.samples, start=1):
        samples.append([
            sample.seq, sample.out, sample.voltage_v, sample.current_ua,
            sample.v_status, sample.i_status, sample.i_bound_ua, sample.sample_id,
            _display_with_code(sample.stop, _STOP_REASON_DISPLAY) if sample.stop else "",
            None if sample.output_command_disabled is None else int(sample.output_command_disabled),
            None if sample.hv_disable_feedback is None else int(sample.hv_disable_feedback),
            redact_sensitive_frame(sample.raw),
        ])
        if progress is not None:
            progress(12 + int(sample_index * 66 / sample_total), "正在写入采样数据")
    samples.freeze_panes = "A2"
    samples.auto_filter.ref = f"A1:L{max(1, samples.max_row)}"
    widths = (10, 10, 14, 14, 16, 16, 14, 12, 34, 27, 24, 80)
    for index, width in enumerate(widths, start=1):
        samples.column_dimensions[excel.get_column_letter(index)].width = width
    _style_data_rows(samples)
    for row in range(2, samples.max_row + 1):
        samples.cell(row, 3).number_format = "0.00"
        samples.cell(row, 4).number_format = "0.00"
        samples.cell(row, 7).number_format = "0.00"
        samples.cell(row, 12).alignment = excel.alignment(wrap_text=True, vertical="top")

    events = workbook.create_sheet("通信事件")
    _header_row(events, ("事件时间", "方向", "类型", "SESSION", "SEQ", "OUT", "详细内容"))
    event_total = max(1, len(context.events))
    for event_index, event in enumerate(context.events, start=1):
        session, seq, out = _event_fields(event)
        event_type = str(event.get("event", "EVENT"))
        direction = "发送" if event_type == "TX" else "接收" if event_type == "RX" else "内部"
        timestamp = event.get("time") or event.get("timestamp") or ""
        detail = redact_sensitive_text(str(event.get("line") or event.get("details") or event))
        events.append([timestamp, direction, event_type, session, seq, out, detail])
        if progress is not None:
            progress(80 + int(event_index * 10 / event_total), "正在写入通信事件")
    events.freeze_panes = "A2"
    events.auto_filter.ref = f"A1:G{max(1, events.max_row)}"
    event_widths = (22, 10, 12, 20, 10, 10, 80)
    for index, width in enumerate(event_widths, start=1):
        events.column_dimensions[excel.get_column_letter(index)].width = width
    _style_data_rows(events)
    for row in range(2, events.max_row + 1):
        events.cell(row, 7).alignment = excel.alignment(wrap_text=True, vertical="top")

    return workbook


def _stream_cells(sheet, values: Iterable[object], *, header: bool = False, alternate: bool = False):
    excel = _excel_backend()
    cells = []
    for value in values:
        cell = excel.write_only_cell(sheet, value=value)
        cell.font = excel.font(name=_FONT, bold=header, color="1F2937")
        cell.alignment = excel.alignment(
            horizontal="center" if header else None,
            vertical="center" if header else "top",
            wrap_text=not header,
        )
        if header:
            cell.fill = excel.header_fill
        elif alternate:
            cell.fill = excel.alternate_fill
        cells.append(cell)
    return cells


def _build_streaming_excel_workbook(
    coordinator: "TestCoordinator", context: ExportContext,
    progress: ProgressCallback | None = None,
) -> Workbook:
    """大数据导出使用 write-only 工作簿，避免 10k+ 单元格对象常驻内存。"""
    excel = _excel_backend()
    workbook = excel.workbook(write_only=True)

    summary = workbook.create_sheet("测试概要")
    title = _stream_cells(summary, ("氧化锌电阻片 U1mA 测试概要", ""), header=True)
    title[0].font = excel.font(name=_FONT, size=15, bold=True, color="FFFFFF")
    title[0].fill = excel.title_fill
    summary.append(title)
    result_labels = {"U1mA V", "U0.1mA V", "非线性系数 α", "0.75U1mA V", "I75 µA"}
    conclusion_labels = result_labels | {"测试有效性", "停止原因", "残压状态"}
    for label, value in _summary_pairs(coordinator, context):
        row = _stream_cells(summary, (label, value))
        row[0].font = excel.font(name=_FONT, bold=True, color="34495E")
        row[0].fill = excel.header_fill
        if label in result_labels:
            row[1].number_format = "0.00"
        if label in conclusion_labels:
            row[1].fill = (
                excel.ok_fill if coordinator.result_state == "VALID_COMPLETE"
                else excel.warning_fill
            )
        summary.append(row)
    summary.column_dimensions["A"].width = 24
    summary.column_dimensions["B"].width = 36
    summary.freeze_panes = "A2"
    if progress is not None:
        progress(12, "正在整理测试概要")

    samples = workbook.create_sheet("采样数据")
    sample_headers = (
        "SEQ", "OUT", "电压 V", "电流 µA", "电压状态", "电流状态",
        "I_BOUND µA", "SAMPLE_ID", "停止原因",
        "OUTPUT_COMMAND_DISABLED", "HV_DISABLE_FEEDBACK", "原始帧",
    )
    samples.append(_stream_cells(samples, sample_headers, header=True))
    widths = (10, 10, 14, 14, 16, 16, 14, 12, 34, 27, 24, 80)
    for index, width in enumerate(widths, start=1):
        samples.column_dimensions[excel.get_column_letter(index)].width = width
    samples.freeze_panes = "A2"
    samples.auto_filter.ref = f"A1:L{len(coordinator.samples) + 1}"
    sample_total = max(1, len(coordinator.samples))
    for index, sample in enumerate(coordinator.samples, start=2):
        row = _stream_cells(samples, (
            sample.seq, sample.out, sample.voltage_v, sample.current_ua,
            sample.v_status, sample.i_status, sample.i_bound_ua, sample.sample_id,
            _display_with_code(sample.stop, _STOP_REASON_DISPLAY) if sample.stop else "",
            None if sample.output_command_disabled is None else int(sample.output_command_disabled),
            None if sample.hv_disable_feedback is None else int(sample.hv_disable_feedback),
            redact_sensitive_frame(sample.raw),
        ), alternate=index % 2 == 1)
        row[2].number_format = "0.00"
        row[3].number_format = "0.00"
        row[6].number_format = "0.00"
        samples.append(row)
        if progress is not None:
            progress(12 + int((index - 1) * 66 / sample_total), "正在写入采样数据")

    events = workbook.create_sheet("通信事件")
    event_headers = ("事件时间", "方向", "类型", "SESSION", "SEQ", "OUT", "详细内容")
    events.append(_stream_cells(events, event_headers, header=True))
    event_widths = (22, 10, 12, 20, 10, 10, 80)
    for index, width in enumerate(event_widths, start=1):
        events.column_dimensions[excel.get_column_letter(index)].width = width
    events.freeze_panes = "A2"
    events.auto_filter.ref = f"A1:G{len(context.events) + 1}"
    event_total = max(1, len(context.events))
    for index, event in enumerate(context.events, start=2):
        session, seq, out = _event_fields(event)
        event_type = str(event.get("event", "EVENT"))
        direction = "发送" if event_type == "TX" else "接收" if event_type == "RX" else "内部"
        timestamp = event.get("time") or event.get("timestamp") or ""
        detail = redact_sensitive_text(str(event.get("line") or event.get("details") or event))
        events.append(_stream_cells(
            events, (timestamp, direction, event_type, session, seq, out, detail),
            alternate=index % 2 == 1,
        ))
        if progress is not None:
            progress(80 + int((index - 1) * 10 / event_total), "正在写入通信事件")
    return workbook


def build_vi_svg(samples: Iterable[object], axis_mode: str = "电压-电流") -> str:
    current_on_x = axis_mode == "电流-电压"
    if current_on_x:
        x_attr, y_attr = "current_ua", "voltage_v"
        x_label, y_label = "电流 (µA)", "电压 (V)"
        curve_label = "电流-电压曲线"
    else:
        x_attr, y_attr = "voltage_v", "current_ua"
        x_label, y_label = "电压 (V)", "电流 (µA)"
        curve_label = "电压-电流曲线"
    valid = [
        sample for sample in samples
        if getattr(sample, "v_status", "") == "OK"
        and getattr(sample, "i_status", "") == "OK"
    ]
    width, height = 760, 320
    left, right, top, bottom = 62, 20, 24, 48
    plot_w = width - left - right
    plot_h = height - top - bottom
    if not valid:
        return (
            f"<svg viewBox='0 0 {width} {height}' role='img' aria-label='{curve_label}暂无数据'>"
            "<rect width='100%' height='100%' fill='#F8FAFC'/>"
            "<text x='380' y='160' text-anchor='middle' fill='#667085' "
            "font-family='Microsoft YaHei' font-size='15'>暂无有效曲线数据</text></svg>"
        )

    x_values = [float(getattr(sample, x_attr)) for sample in valid]
    y_values = [float(getattr(sample, y_attr)) for sample in valid]
    x_min, x_max = min(x_values), max(x_values)
    y_min, y_max = min(y_values), max(y_values)
    if x_max <= x_min:
        x_min -= 0.5
        x_max += 0.5
    if y_max <= y_min:
        y_min -= 0.5
        y_max += 0.5

    def sx(value: float) -> float:
        return left + (value - x_min) / (x_max - x_min) * plot_w

    def sy(value: float) -> float:
        return top + plot_h - (value - y_min) / (y_max - y_min) * plot_h

    grid: list[str] = []
    for index in range(6):
        ratio = index / 5
        x = left + ratio * plot_w
        y = top + ratio * plot_h
        xv = x_min + ratio * (x_max - x_min)
        yv = y_max - ratio * (y_max - y_min)
        grid.extend([
            f"<line x1='{x:.1f}' y1='{top}' x2='{x:.1f}' y2='{top + plot_h}' class='grid'/>",
            f"<line x1='{left}' y1='{y:.1f}' x2='{left + plot_w}' y2='{y:.1f}' class='grid'/>",
            f"<text x='{x:.1f}' y='{height - 25}' text-anchor='middle' class='tick'>{xv:.0f}</text>",
            f"<text x='{left - 10}' y='{y + 4:.1f}' text-anchor='end' class='tick'>{yv:.0f}</text>",
        ])
    points = " ".join(
        f"{sx(float(getattr(sample, x_attr))):.1f},{sy(float(getattr(sample, y_attr))):.1f}"
        for sample in valid
    )
    markers = "".join(
        f"<circle cx='{sx(float(getattr(sample, x_attr))):.1f}' "
        f"cy='{sy(float(getattr(sample, y_attr))):.1f}' r='1.8'/>"
        for sample in valid[::max(1, len(valid) // 160)]
    )
    return "".join([
        f"<svg viewBox='0 0 {width} {height}' role='img' aria-label='{curve_label}'>",
        "<style>.grid{stroke:#E5EAF0;stroke-width:1}.tick{fill:#667085;font:11px 'Microsoft YaHei'}",
        ".curve{fill:none;stroke:#0874C9;stroke-width:2.5;stroke-linejoin:round}.dots{fill:#0874C9}</style>",
        f"<rect x='{left}' y='{top}' width='{plot_w}' height='{plot_h}' fill='#FFFFFF' stroke='#CBD5E1'/>",
        *grid,
        f"<polyline class='curve' points='{points}'/><g class='dots'>{markers}</g>",
        f"<text x='{left + plot_w / 2:.1f}' y='{height - 5}' text-anchor='middle' class='tick'>{x_label}</text>",
        f"<text x='16' y='{top + plot_h / 2:.1f}' text-anchor='middle' class='tick' "
        f"transform='rotate(-90 16 {top + plot_h / 2:.1f})'>{y_label}</text>",
        "</svg>",
    ])


def _html_table(pairs: Iterable[tuple[str, object]], css_class: str = "kv") -> str:
    rows = "".join(
        f"<tr><th>{html.escape(str(label))}</th><td>{html.escape(str(value))}</td></tr>"
        for label, value in pairs
    )
    return f"<table class='{css_class}'>{rows}</table>"


def _safe_evidence(coordinator: "TestCoordinator") -> list[tuple[str, object]]:
    final_sample = coordinator.samples[-1] if coordinator.samples else None
    complete = bool(
        coordinator.state == "POST_TEST_SAFE"
        and coordinator.safety == "RESIDUAL_SAFE"
        and coordinator.result_state == "VALID_COMPLETE"
        and getattr(final_sample, "stop", None) == "TARGET_REACHED"
        and getattr(final_sample, "output_command_disabled", None) is True
        and getattr(final_sample, "hv_disable_feedback", None) is True
    )
    return [
        ("TARGET_REACHED", "已确认" if getattr(final_sample, "stop", None) == "TARGET_REACHED" else "未确认"),
        ("输出命令", "已禁用" if getattr(final_sample, "output_command_disabled", None) is True else "未知/未确认"),
        ("HV 关闭反馈", "已确认" if getattr(final_sample, "hv_disable_feedback", None) is True else "未知/未确认"),
        ("残余电压", "设备未提供数值"),
        ("残压状态", _display_with_code(coordinator.safety, _SAFETY_DISPLAY)),
        (
            "软件残压结论",
            "已确认安全" if complete else "禁止接触",
        ),
    ]


def build_report_html(coordinator: "TestCoordinator", context: ExportContext) -> str:
    final = coordinator.final_result
    standard = context.parameter_mode == "标准测试" and str(coordinator.config.limit) == "1000"
    limit_text = str(coordinator.config.limit)
    if standard:
        title = "氧化锌电阻片 U1mA 测试报告"
        result_labels = ("U1mA", "0.75U1mA", "I75")
    else:
        title = f"氧化锌电阻片调试阈值 {limit_text} uA 测试报告"
        result_labels = (f"阈值 {limit_text} uA 对应电压", "75% 阈值电压", "75% 电压对应电流")

    def result_value(name: str) -> str:
        value = None if final is None else getattr(final, name)
        return "-" if value is None else f"{value:.2f}"

    counters = coordinator.counters
    comm_stats = [
        ("发送帧数", counters.send_count), ("接收帧数", counters.recv_count),
        ("超时", counters.timeout_count), ("CRC 错误", counters.crc_error_count),
        ("格式错误", counters.format_error_count),
        ("SESSION 错误", counters.session_mismatch_count),
        ("SEQ 错误", counters.seq_mismatch_count), ("OUT 错误", counters.out_mismatch_count),
        ("迟到帧", counters.late_frame_count),
    ]
    u01ma_v, alpha_val = _calc_alpha_metrics(coordinator)
    device_pairs = [
        ("产品编号", context.product_id or "-"), ("批次", context.batch_id or "-"),
        ("测试机台", context.device_code or "-"),
        ("U0.1mA / 非线性系数 α", f"{'-' if u01ma_v is None else f'{u01ma_v:.2f} V'} / {'-' if alpha_val is None else f'{alpha_val:.2f}'}"),
        ("导出时间（本地）", context.exported_at.isoformat(sep=" ", timespec="seconds")),
        ("当前时区", _timezone_text(context.exported_at)),
        ("时间同步来源", context.time_source or "本机时钟"),
        ("连接模式", context.mode), ("串口 / 波特率", f"{context.port or '-'} / {context.baud or '-'}"),
        ("设备型号", coordinator._device or "-"), ("固件版本", coordinator._firmware or "-"),
        ("Hardware Profile", context.profile_id), ("协议版本", PROTOCOL_VERSION),
        ("BOOT_ID", coordinator._boot_id or "-"), ("SESSION", coordinator._session or "-"),
        ("协调器状态", _display_with_code(coordinator.state, _COORDINATOR_STATE_DISPLAY)),
        ("采样点数", len(coordinator.samples)),
    ]
    parameter_pairs = [
        ("参数模式", context.parameter_mode), ("LIMIT µA", coordinator.config.limit),
        ("OUT_START", coordinator.config.out_start), ("OUT_MAX", coordinator.config.out_max),
        ("STEP", coordinator.config.step), ("SETTLE_MS", coordinator.config.settle_ms),
        ("SAMPLE_WAIT_MS", coordinator.config.sample_wait_ms),
        ("RESPONSE_TIMEOUT_MS", coordinator.config.response_timeout_ms),
    ]

    def _flag_text(flag: bool | None) -> str:
        if flag is True:
            return "1（已确认）"
        if flag is False:
            return "0（未确认）"
        return "-"

    sample_rows = "".join(
        "<tr>"
        f"<td>{sample.seq}</td><td>{sample.out}</td>"
        f"<td>{html.escape(str(sample.voltage_v))}</td><td>{html.escape(str(sample.current_ua))}</td>"
        f"<td>{html.escape(sample.v_status)}</td><td>{html.escape(sample.i_status)}</td>"
        f"<td>{html.escape('-' if sample.i_bound_ua is None else str(sample.i_bound_ua))}</td>"
        f"<td>{sample.sample_id}</td>"
        f"<td>{html.escape(_display_with_code(sample.stop, _STOP_REASON_DISPLAY) if sample.stop else '')}</td>"
        f"<td>{html.escape(_flag_text(sample.output_command_disabled))}</td>"
        f"<td>{html.escape(_flag_text(sample.hv_disable_feedback))}</td></tr>"
        for sample in coordinator.samples
    )
    raw_frames = "\n".join(redact_sensitive_frame(sample.raw) for sample in coordinator.samples)
    event_json = "\n".join(
        redact_sensitive_text(json.dumps(event, ensure_ascii=False, default=str))
        for event in context.events
    )
    raw_combined = "\n".join(part for part in (raw_frames, event_json) if part)
    raw_html = render_highlighted_log_html(raw_combined, is_comm=True)
    op_log_html = render_highlighted_log_html(redact_sensitive_text(context.operation_log), is_comm=False)
    comm_log_html = render_highlighted_log_html(redact_sensitive_text(context.communication_log), is_comm=True)
    line_height_css = f"{LOG_LINE_HEIGHT_PERCENT / 100:.2f}"
    result_state = "有效" if coordinator.result_state == "VALID_COMPLETE" else coordinator.result_state
    stop_reason = _display_with_code(
        None if final is None else final.stop_reason, _STOP_REASON_DISPLAY,
    )
    safety_text = _display_with_code(coordinator.safety, _SAFETY_DISPLAY)
    export_time_text = context.exported_at.strftime("%Y-%m-%d %H:%M:%S")
    timezone_text = _timezone_text(context.exported_at)
    return "\n".join([
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>",
        f"<title>{html.escape(title)}</title><style>",
        "@page{size:A4 portrait;margin:14mm}",
        "*{box-sizing:border-box}body{margin:0;background:#EEF2F6;color:#20262E;font-family:'Microsoft YaHei',Arial,sans-serif;line-height:1.55}",
        ".report{max-width:1040px;margin:22px auto;background:#FFF;padding:30px 34px;box-shadow:0 6px 26px rgba(17,24,39,.10)}",
        "h1{margin:0;color:#111827;font-size:24px;border-bottom:3px solid #0874C9;padding-bottom:12px}h2{font-size:16px;margin:24px 0 10px;color:#123B5D}",
        ".export-meta{display:flex;gap:20px;flex-wrap:wrap;color:#475467;font-size:12px;margin-top:8px}.report-meta{color:#667085;font-size:12px;margin-top:5px}.result-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:18px 0}",
        ".result-card{border:1px solid #D7DEE7;border-radius:8px;padding:12px;background:#F8FAFC}.result-card b{display:block;font-size:21px;color:#111827;margin-top:5px}",
        "table{border-collapse:collapse;width:100%;table-layout:fixed}th,td{border:1px solid #D7DEE7;padding:7px 9px;text-align:left;vertical-align:top;overflow-wrap:anywhere}",
        "th{background:#EAF2F8;color:#34495E}.kv th{width:32%}.samples{font-size:11px}.samples th{width:auto}.chart{border:1px solid #D7DEE7;border-radius:8px;padding:8px;break-inside:avoid}",
        ".chart-note{margin:8px 4px 2px;font-size:12px;color:#5C677D}",
        "details{margin-top:12px;border:1px solid #D7DEE7;border-radius:6px;padding:8px 10px}",
        f".log-box{{font:12px/{line_height_css} Consolas,'Microsoft YaHei',monospace;max-height:440px;overflow:auto;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;padding:8px 10px;margin-top:8px}}",
        ".log-line{white-space:pre-wrap;overflow-wrap:anywhere;padding:2px 6px;margin-bottom:4px;border-radius:4px}",
        ".log-normal{color:#1E293B}.log-error{color:#B42318;background:#FEF2F2;font-weight:600}.log-warn{color:#B45309;background:#FFFBEB}.log-success{color:#0F7B0F}.log-section{color:#0067C0;font-weight:700}",
        ".tok-tx{color:#0067C0;font-weight:700}.tok-rx{color:#107C41;font-weight:700}.tok-session{color:#3B5BDB}.tok-seq{color:#0E7490}.tok-crc{color:#6D28D9}.tok-err{color:#B42318;font-weight:700}.tok-ok{color:#0F7B0F;font-weight:700}",
        ".two-col{display:grid;grid-template-columns:1fr 1fr;gap:16px}.safety{break-inside:avoid}.badge-ok{color:#078A21}.badge-warn{color:#B42318}",
        "thead{display:table-header-group}tr{break-inside:avoid}svg{display:block;width:100%;height:auto}",
        "@media(max-width:760px){.result-grid,.two-col{grid-template-columns:1fr 1fr}.report{margin:0;padding:18px}.samples{font-size:10px}}",
        "@media print{body{background:#FFF}.report{max-width:none;margin:0;padding:0;box-shadow:none}.screen-only{display:none!important}h2,.chart,.result-grid,.safety{break-inside:avoid}.samples{font-size:8.5px}}",
        "</style></head><body><main class='report'>",
        f"<h1>{html.escape(title)}</h1>",
        f"<div class='export-meta'><span>导出时间：{html.escape(export_time_text)}</span><span>当前时区：{html.escape(timezone_text)}</span></div>",
        f"<div class='report-meta'>{html.escape(context.product_id or '未填写产品编号')} · {html.escape(context.batch_id or '未填写批次')} · SESSION {html.escape(coordinator._session or '-')}</div>",
        "<h2>测试结论</h2><section class='result-grid'>",
        f"<div class='result-card'>测试有效性<b>{html.escape(result_state)}</b></div>",
        f"<div class='result-card'>{html.escape(result_labels[0])}<b>{result_value('u1ma_v')} V</b></div>",
        f"<div class='result-card'>{html.escape(result_labels[1])}<b>{result_value('v75_v')} V</b></div>",
        f"<div class='result-card'>{html.escape(result_labels[2])}<b>{result_value('i75_ua')} µA</b></div>",
        "</section>",
        f"<p>停止原因：<strong>{html.escape(stop_reason)}</strong>　残压状态：<strong>{html.escape(safety_text)}</strong></p>",
        "<h2>V-I 曲线</h2><section class='chart'>",
        build_vi_svg(coordinator.samples, context.axis_mode),
        "<p class='chart-note'>说明：报告内嵌静态矢量曲线用于离线存档与 A4 打印；桌面端（V3.1）支持光标悬停读数、滚轮缩放、滑条定位与拖拽平移/选点。本报告由本地离线导出，尚未连接网页后台服务器。</p>",
        "</section>",
        "<section class='two-col'><div><h2>产品、设备与会话</h2>", _html_table(device_pairs),
        "</div><div><h2>测试参数</h2>", _html_table(parameter_pairs), "</div></section>",
        "<h2>安全证据</h2><section class='safety'>", _html_table(_safe_evidence(coordinator)), "</section>",
        "<h2>通信统计</h2>", _html_table(comm_stats),
        f"<h2>采样附录（{len(coordinator.samples)} 点）</h2>",
        "<table class='samples'><thead><tr><th>SEQ</th><th>OUT</th><th>电压 V</th><th>电流 µA</th><th>V 状态</th><th>I 状态</th><th>I_BOUND µA</th><th>SAMPLE_ID</th><th>停止原因</th><th>输出命令禁用</th><th>HV 关断反馈</th></tr></thead><tbody>",
        sample_rows, "</tbody></table>",
        "<details class='screen-only'><summary>原始帧与事件（屏幕附录，打印隐藏）</summary><div class='log-box'>", raw_html, "</div></details>",
        "<details class='screen-only'><summary>操作日志（屏幕附录，打印隐藏）</summary><div class='log-box'>", op_log_html, "</div></details>",
        "<details class='screen-only'><summary>通信日志（屏幕附录，打印隐藏）</summary><div class='log-box'>", comm_log_html, "</div></details>",
        "</main></body></html>",
    ])


def save_excel_workbook(
    path: Path, coordinator: "TestCoordinator", context: ExportContext,
    progress: ProgressCallback | None = None,
) -> None:
    last_progress = -1
    last_text = ""

    def _emit(percent: int, text: str) -> None:
        nonlocal last_progress, last_text
        percent = max(last_progress, min(100, int(percent)))
        if progress is not None and (percent != last_progress or text != last_text):
            progress(percent, text)
        last_progress = percent
        last_text = text

    _emit(0, "正在准备 Excel")
    if len(coordinator.samples) >= 5000:
        workbook = _build_streaming_excel_workbook(coordinator, context, _emit)
    else:
        workbook = build_excel_workbook(coordinator, context, _emit)
    temp = path.with_name(f".{path.stem}.writing{path.suffix or '.xlsx'}")
    try:
        _emit(94, "正在压缩并写入文件")
        workbook.save(temp)
        temp.replace(path)
        _emit(100, "Excel 导出完成")
    finally:
        if temp.exists():
            temp.unlink()
