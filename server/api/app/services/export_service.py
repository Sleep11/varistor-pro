"""服务端导出服务：生成单条记录 Excel（测试概要 + 采样数据）或批量 CSV（供「我的数据」下载）。"""

from __future__ import annotations

import csv
import io
from typing import Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from ..models import TestRecord


def _fmt_dec(val) -> str:
    return "-" if val is None else f"{val:.4f}"


def build_record_excel_bytes(record: TestRecord) -> bytes:
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "测试概要"

    header_fill = PatternFill(start_color="0F6CBD", end_color="0F6CBD", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws_sum.append(["字段", "数值"])
    for cell in ws_sum[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    summary_rows = [
        ("记录单号", record.record_uid),
        ("归属工程师", record.owner.display_name if record.owner else "-"),
        ("测试机台", f"{record.device.device_code} ({record.device.device_name})" if getattr(record, "device", None) else "-"),
        ("产品编号", record.product_id or "未填写"),
        ("批次号", record.batch_id or "未填写"),
        ("数据备注", record.note or ""),
        ("U1mA (V)", _fmt_dec(record.u1ma_v)),
        ("U0.1mA (V)", _fmt_dec(getattr(record, "u01ma_v", None))),
        ("非线性系数 α", _fmt_dec(getattr(record, "alpha_val", None))),
        ("0.75 U1mA (V)", _fmt_dec(record.v75_v)),
        ("漏电流 I75 (µA)", _fmt_dec(record.i75_ua)),
        ("目标阈值电流 (µA)", _fmt_dec(record.limit_ua)),
        ("是否标准 1000µA 测试", "是" if record.standard_run else "否"),
        ("结果判定", f"{record.result_display} ({record.result_state})"),
        ("停止原因", record.stop_reason or "-"),
        ("安全/残压态", record.safety_state or "-"),
        ("运行模式", record.run_mode),
        ("协议版本", record.protocol_version),
        ("软件版本", record.software_version),
        ("SESSION", record.session_code),
        ("原始采样点数", record.sample_count),
        ("总后台共享", "是" if record.uploaded_to_hub else "否"),
        ("测试时间", record.tested_at.strftime("%Y-%m-%d %H:%M:%S")),
    ]
    for row in summary_rows:
        ws_sum.append(list(row))

    ws_sum.column_dimensions["A"].width = 24
    ws_sum.column_dimensions["B"].width = 46

    ws_pts = wb.create_sheet("采样数据")
    ws_pts.append(["序号", "电压_V", "电流_uA", "OUT", "SEQ"])
    for cell in ws_pts[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    samples = record.curve.samples_json if record.curve and record.curve.samples_json else []
    for idx, pt in enumerate(samples, start=1):
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            continue
        v = pt[0]
        i = pt[1]
        out = pt[2] if len(pt) > 2 else idx
        seq = pt[3] if len(pt) > 3 else idx
        ws_pts.append([idx, v, i, out, seq])

    for col, width in (("A", 10), ("B", 16), ("C", 16), ("D", 12), ("E", 12)):
        ws_pts.column_dimensions[col].width = width

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_records_csv_bytes(records: Sequence[TestRecord]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "记录单号",
        "归属工程师",
        "测试机台",
        "测试时间",
        "产品编号",
        "批次号",
        "U1mA(V)",
        "U0.1mA(V)",
        "非线性系数α",
        "0.75U1mA(V)",
        "I75(uA)",
        "阈值(uA)",
        "结果判定",
        "结果码",
        "运行模式",
        "采样点数",
        "总后台共享",
        "数据备注",
    ])
    for r in records:
        dev = getattr(r, "device", None)
        u01 = getattr(r, "u01ma_v", None)
        alp = getattr(r, "alpha_val", None)
        writer.writerow([
            r.record_uid,
            r.owner.display_name if r.owner else "",
            dev.device_code if dev else "",
            r.tested_at.strftime("%Y-%m-%d %H:%M:%S"),
            r.product_id,
            r.batch_id,
            "" if r.u1ma_v is None else f"{r.u1ma_v:.4f}",
            "" if u01 is None else f"{u01:.4f}",
            "" if alp is None else f"{alp:.4f}",
            "" if r.v75_v is None else f"{r.v75_v:.4f}",
            "" if r.i75_ua is None else f"{r.i75_ua:.4f}",
            f"{r.limit_ua:.4f}",
            r.result_display,
            r.result_state,
            r.run_mode,
            r.sample_count,
            "是" if r.uploaded_to_hub else "否",
            r.note,
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
