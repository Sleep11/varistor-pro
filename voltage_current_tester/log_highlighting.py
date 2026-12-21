"""桌面信息页与导出 HTML 共用的日志分级着色与通信 Token 高亮规则。

零 Qt / 零 openpyxl 依赖，供 qt_widgets.py 与 exporting.py 共同调用，
保证桌面「操作日志 / 通信调试 / 诊断信息」与导出 HTML 报告使用同一套行距与红/黄/绿判定规则。
"""

from __future__ import annotations

import html
import re
from typing import Literal

LogLevel = Literal["error", "warn", "success", "section", "normal"]

LOG_LINE_HEIGHT_PERCENT = 155
LOG_BLOCK_BOTTOM_MARGIN_PX = 4.0

_SECTION_RE = re.compile(r"^\[[^\[\]]+\]\s*$")
_NONZERO_ERR_COUNT_RE = re.compile(
    r"(?:CRC错误|格式错误|采样/ERR/EVENT/迟到|SESSION/SEQ/OUT错误)\s*:\s*[^0\s/].*"
    r"|(?:CRC|格式|SESSION|SEQ|OUT)\s+[1-9]\d*"
)
_NONZERO_TIMEOUT_RE = re.compile(r"超时\s*[: ]\s*[1-9]\d*")

_ERROR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|[\s,\[])(?:ERR,|ERROR,|SEND_ERROR|EXPORT_ERROR|REPORT_EXPORT_ERROR)", re.IGNORECASE),
    re.compile(r"(?:紧急关断|全局紧急停止|急停|DISABLE_OUTPUT|EMERGENCY|INTERLOCK)", re.IGNORECASE),
    re.compile(r"(?:BAD_CRC|CRC_ERROR|CRC失败|CRC 失败|CRC校验失败)", re.IGNORECASE),
    re.compile(r"(?:PROTOCOL_MISMATCH|PROFILE_MISMATCH|协议拒绝|版本不兼容|不兼容)", re.IGNORECASE),
    re.compile(r"(?:HV_FEEDBACK_FAIL|HV_DISABLE_FEEDBACK=0|OUTPUT_COMMAND_DISABLED=0|HV异常|高压异常)", re.IGNORECASE),
    re.compile(r"(?:INVALID_FAULT|FAULTED|COMM_LOST|测试无效|测试异常|通信中断|通信异常|严重故障|禁止接触)", re.IGNORECASE),
    re.compile(r"通信中断标志:\s*True", re.IGNORECASE),
)

_WARN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|[\s,])(?:WARNING|WARN)\b|⚠", re.IGNORECASE),
    re.compile(r"(?:TIMEOUT|超时重试|重试|LATE_FRAME|迟到帧|迟到)", re.IGNORECASE),
    re.compile(r"(?:残压未就绪|残压未安全|DISCHARGING|DISABLE_COMMANDED|状态未知|未提供|未确认|未验证|未在超时内退出)", re.IGNORECASE),
    re.compile(r"(?:非标准阈值|参数偏离|调试模式|模拟器模式|MANUAL_TERMINATED|手动停止|BELOW_RANGE|低于测量下限)", re.IGNORECASE),
    re.compile(r"(?:服务器未连接|稍后同步|待发送队列)", re.IGNORECASE),
)

_SUCCESS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:VALID_COMPLETE|TARGET_REACHED|RESIDUAL_SAFE|已确认安全|测试完成|有效 U1mA|设备握手成功)", re.IGNORECASE),
    re.compile(r"(?:EXCEL_EXPORTED|REPORT_EXPORTED|DIAG_EXPORTED|ARM_TOKEN:\s*已取得|通信正常)", re.IGNORECASE),
)

_COMM_TOKEN_RE = re.compile(
    r"(?P<tx>^TX >>)"
    r"|(?P<rx>^RX <<)"
    r"|(?P<err>\b(?:ERR|FAULT|BAD_CRC|CRC_ERROR|COMM_LOST|HV_DISABLE_FEEDBACK=0|OUTPUT_COMMAND_DISABLED=0)\b)"
    r"|(?P<ok>\b(?:STOP=TARGET_REACHED|RESIDUAL_SAFE=1|HV_DISABLE_FEEDBACK=1|OUTPUT_COMMAND_DISABLED=1)\b)"
    r"|(?P<session>\bSESSION=[A-Za-z0-9_-]+)"
    r"|(?P<seq>\b(?:SEQ|OUT|SAMPLE_ID)=[A-Za-z0-9_.-]+)"
    r"|(?P<crc>\bCRC=[0-9A-Fa-f]+)"
)


def classify_log_line(line: str) -> LogLevel:
    """判定单行日志的语义级别（红=error、黄=warn、绿=success、节标题=section、默认=normal）。"""
    text = line.strip()
    if not text:
        return "normal"
    if _SECTION_RE.match(text):
        return "section"
    if _NONZERO_ERR_COUNT_RE.search(text):
        # 避免把全 0 的统计行误判为红（如 "0 / 0 / 0"）
        if not re.fullmatch(r"[^:]+:\s*0(?:\s*/\s*0)*", text):
            return "error"
    for pattern in _ERROR_PATTERNS:
        if pattern.search(text):
            return "error"
    if _NONZERO_TIMEOUT_RE.search(text):
        return "warn"
    for pattern in _WARN_PATTERNS:
        if pattern.search(text):
            return "warn"
    for pattern in _SUCCESS_PATTERNS:
        if pattern.search(text):
            return "success"
    return "normal"


def find_comm_tokens(line: str) -> list[tuple[int, int, str]]:
    """返回通信行中的关键 Token 区间 [(start, length, kind), ...]。"""
    spans: list[tuple[int, int, str]] = []
    for match in _COMM_TOKEN_RE.finditer(line):
        kind = match.lastgroup
        if kind:
            spans.append((match.start(), match.end() - match.start(), kind))
    return spans


def render_highlighted_log_html(text: str, *, is_comm: bool = False) -> str:
    """把多行日志渲染为与桌面端同规则、同行距的 HTML 片段。"""
    raw = text.strip() if text else ""
    if not raw:
        return "<div class='log-line log-normal'>(无)</div>"
    rendered: list[str] = []
    for line in raw.splitlines():
        level = classify_log_line(line)
        if is_comm:
            inner = _render_comm_line_inner_html(line)
        else:
            inner = html.escape(line) if line else "&nbsp;"
        rendered.append(f"<div class='log-line log-{level}'>{inner}</div>")
    return "\n".join(rendered)


def _render_comm_line_inner_html(line: str) -> str:
    if not line:
        return "&nbsp;"
    spans = find_comm_tokens(line)
    if not spans:
        return html.escape(line)
    parts: list[str] = []
    cursor = 0
    for start, length, kind in spans:
        if start > cursor:
            parts.append(html.escape(line[cursor:start]))
        token = html.escape(line[start : start + length])
        parts.append(f"<span class='tok-{kind}'>{token}</span>")
        cursor = start + length
    if cursor < len(line):
        parts.append(html.escape(line[cursor:]))
    return "".join(parts)
