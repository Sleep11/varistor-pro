"""V3.1 Win11 Fluent PySide6 通用控件、带行号语义日志框与交互式 pyqtgraph 曲线视图。"""

from __future__ import annotations

from typing import Callable, Sequence

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
    QResizeEvent,
    QSyntaxHighlighter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .chart_view import ChartViewCache
from .log_highlighting import (
    LOG_BLOCK_BOTTOM_MARGIN_PX,
    LOG_LINE_HEIGHT_PERCENT,
    classify_log_line,
    find_comm_tokens,
)
from .ui_theme import get_fluent_palette

CHINESE_UI_FONT_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "SimHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "WenQuanYi Micro Hei",
)


def select_chinese_ui_font_family() -> str | None:
    available = set(QFontDatabase.families())
    for family in CHINESE_UI_FONT_CANDIDATES:
        if family in available:
            return family
    return None


def configure_qt_application_font(app: QApplication) -> QFont:
    font = QFont(app.font())
    family = select_chinese_ui_font_family()
    if family:
        font.setFamily(family)
    if font.pointSize() <= 0 or font.pointSize() > 10:
        font.setPointSize(9)
    app.setFont(font)
    return font


class QtRoundedButton(QPushButton):
    """对齐 V3.1 Fluent 颜色语义的圆角按钮。"""

    def __init__(
        self,
        text: str,
        *,
        variant: str = "secondary",
        height: int = 30,
        width: int | None = None,
        command: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self._variant = ""
        self.command = command
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(height)
        if width is not None:
            self.setFixedWidth(width)
        self.set_variant(variant)
        if command is not None:
            self.clicked.connect(self._invoke_command)

    def _invoke_command(self) -> None:
        if self.command is not None and self.isEnabled():
            self.command()

    @property
    def variant(self) -> str:
        return self._variant

    def set_variant(self, variant: str) -> None:
        if self._variant == variant:
            return
        self._variant = variant
        self.setProperty("variant", variant)
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self.update()


class QtSegmentedButton(QPushButton):
    """Fluent 蓝/橙色分段互斥按钮。"""

    def __init__(
        self,
        text: str,
        *,
        accent: str = "blue",
        height: int = 28,
        width: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.accent = accent
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(height)
        if width is not None:
            self.setFixedWidth(width)
        self.setProperty("segmentAccent", accent)


class QtStyledComboBox(QComboBox):
    """统一 Fluent 下拉框：去掉笨重系统框装饰，仅绘制带主题色的小号下箭头（▼）。"""

    def __init__(self, parent: QWidget | None = None, *, theme: str = "light") -> None:
        super().__init__(parent)
        self._theme = "light"
        self._arrow_color = QColor("#0067C0")
        self._arrow_disabled_color = QColor("#94A3B8")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_theme(theme)

    @property
    def theme(self) -> str:
        return self._theme

    @property
    def arrow_color(self) -> str:
        return self._arrow_color.name()

    def set_theme(self, theme: str) -> None:
        self._theme = "dark" if str(theme).strip().lower() == "dark" else "light"
        p = get_fluent_palette(self._theme)
        self._arrow_color = QColor(p["combo_arrow"])
        self._arrow_disabled_color = QColor(p["combo_arrow_disabled"])
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = self._arrow_color if self.isEnabled() else self._arrow_disabled_color
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        cx = self.width() - 12.5
        cy = self.height() / 2.0 + 0.5
        triangle = QPolygonF([
            QPointF(cx - 3.8, cy - 2.2),
            QPointF(cx + 3.8, cy - 2.2),
            QPointF(cx, cy + 2.6),
        ])
        painter.drawPolygon(triangle)
        painter.end()


class QtRoundedCheckBox(QCheckBox):
    """Fluent 圆角对勾复选框（适配浅色/深色对比度）。"""

    def __init__(self, text: str, parent: QWidget | None = None, *, theme: str = "light") -> None:
        super().__init__(text, parent)
        self._check_color = QColor("#FFFFFF")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_theme(theme)

    def set_theme(self, theme: str) -> None:
        self._check_color = QColor("#0F172A" if theme == "dark" else "#FFFFFF")
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self.isChecked():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cy = self.height() / 2.0
        box_left = 1.0
        box_top = cy - 8.0
        pen = QPen(
            self._check_color,
            2.0,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        painter.drawPolyline([
            QPointF(box_left + 3.5, box_top + 8.5),
            QPointF(box_left + 6.8, box_top + 11.8),
            QPointF(box_left + 12.8, box_top + 4.8),
        ])
        painter.end()


class CommPrefixHighlighter(QSyntaxHighlighter):
    """统一日志/通信语义着色器（红=严重故障、黄=警告/重试、绿=关键成功、通信页额外轻度着 Token 色）。"""

    def __init__(
        self,
        document: QTextDocument,
        *,
        theme: str = "light",
        highlight_comm: bool = True,
    ) -> None:
        super().__init__(document)
        self._highlight_comm = highlight_comm
        self._err_fmt = QTextCharFormat()
        self._warn_fmt = QTextCharFormat()
        self._ok_fmt = QTextCharFormat()
        self._section_fmt = QTextCharFormat()
        self._tx_fmt = QTextCharFormat()
        self._rx_fmt = QTextCharFormat()
        self._session_fmt = QTextCharFormat()
        self._seq_fmt = QTextCharFormat()
        self._crc_fmt = QTextCharFormat()
        self._tok_err_fmt = QTextCharFormat()
        self._tok_ok_fmt = QTextCharFormat()
        self.tx_color = "#0067C0"
        self.rx_color = "#107C41"
        self.apply_theme(theme)

    def apply_theme(self, theme: str) -> None:
        p = get_fluent_palette(theme)
        self.tx_color = p["tx_color"]
        self.rx_color = p["rx_color"]

        self._err_fmt = QTextCharFormat()
        self._err_fmt.setForeground(QColor(p["log_err_fg"]))
        self._err_fmt.setBackground(QColor(p["log_err_bg"]))
        self._err_fmt.setFontWeight(QFont.Weight.DemiBold)

        self._warn_fmt = QTextCharFormat()
        self._warn_fmt.setForeground(QColor(p["log_warn_fg"]))
        self._warn_fmt.setBackground(QColor(p["log_warn_bg"]))

        self._ok_fmt = QTextCharFormat()
        self._ok_fmt.setForeground(QColor(p["log_ok_fg"]))

        self._section_fmt = QTextCharFormat()
        self._section_fmt.setForeground(QColor(p["log_section_fg"]))
        self._section_fmt.setFontWeight(QFont.Weight.Bold)

        self._tx_fmt = QTextCharFormat()
        self._tx_fmt.setForeground(QColor(self.tx_color))
        self._tx_fmt.setFontWeight(QFont.Weight.Bold)

        self._rx_fmt = QTextCharFormat()
        self._rx_fmt.setForeground(QColor(self.rx_color))
        self._rx_fmt.setFontWeight(QFont.Weight.Bold)

        self._session_fmt = QTextCharFormat()
        self._session_fmt.setForeground(QColor(p["tok_session"]))

        self._seq_fmt = QTextCharFormat()
        self._seq_fmt.setForeground(QColor(p["tok_seq"]))

        self._crc_fmt = QTextCharFormat()
        self._crc_fmt.setForeground(QColor(p["tok_crc"]))

        self._tok_err_fmt = QTextCharFormat()
        self._tok_err_fmt.setForeground(QColor(p["log_err_fg"]))
        self._tok_err_fmt.setFontWeight(QFont.Weight.Bold)

        self._tok_ok_fmt = QTextCharFormat()
        self._tok_ok_fmt.setForeground(QColor(p["log_ok_fg"]))
        self._tok_ok_fmt.setFontWeight(QFont.Weight.Bold)

        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        if not text:
            return
        level = classify_log_line(text)
        if level == "error":
            self.setFormat(0, len(text), self._err_fmt)
        elif level == "warn":
            self.setFormat(0, len(text), self._warn_fmt)
        elif level == "section":
            self.setFormat(0, len(text), self._section_fmt)
        elif level == "success" and not self._highlight_comm:
            self.setFormat(0, len(text), self._ok_fmt)

        if self._highlight_comm:
            for start, length, kind in find_comm_tokens(text):
                if kind == "tx":
                    fmt = self._tx_fmt
                elif kind == "rx":
                    fmt = self._rx_fmt
                elif kind == "err":
                    fmt = self._tok_err_fmt
                elif kind == "ok":
                    fmt = self._tok_ok_fmt
                elif level in ("error", "warn"):
                    # 故障/警告行保持整行可读底色，仅强化 TX/RX/ERR 前缀
                    continue
                elif kind == "session":
                    fmt = self._session_fmt
                elif kind == "seq":
                    fmt = self._seq_fmt
                elif kind == "crc":
                    fmt = self._crc_fmt
                else:
                    continue
                self.setFormat(start, length, fmt)


class _LineNumberGutter(QWidget):
    def __init__(self, editor: "LineNumberPlainTextEdit") -> None:
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self._editor._paint_line_numbers(event)


class LineNumberPlainTextEdit(QTextEdit):
    """带左侧行号槽、真实加大行距/段间距、语义着色与双主题的只读信息页文本框。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        highlight_comm: bool = False,
        ui_font_family: str | None = None,
        theme: str = "light",
    ) -> None:
        super().__init__(parent)
        self.removed_line_count = 0
        self._theme = theme
        self._gutter_bg = QColor("#F8FAFC")
        self._gutter_border = QColor("#E2E8F0")
        self._gutter_fg = QColor("#94A3B8")

        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.document().setDocumentMargin(8.0)
        font = QFont()
        if ui_font_family:
            font.setFamilies(["Consolas", ui_font_family])
        else:
            font.setFamily("Consolas")
        font.setPointSize(10)
        self.setFont(font)

        self._block_top_margin = 2.0
        self._block_bottom_margin = float(LOG_BLOCK_BOTTOM_MARGIN_PX)
        self._block_fmt = QTextBlockFormat()
        self._block_fmt.setLineHeight(
            LOG_LINE_HEIGHT_PERCENT,
            QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
        )
        self._block_fmt.setTopMargin(self._block_top_margin)
        self._block_fmt.setBottomMargin(self._block_bottom_margin)

        self._gutter = _LineNumberGutter(self)
        self._highlighter = CommPrefixHighlighter(
            self.document(), theme=theme, highlight_comm=highlight_comm,
        )

        self.document().blockCountChanged.connect(self._update_line_number_area_width)
        self.verticalScrollBar().valueChanged.connect(lambda _v: self._gutter.update())
        self.textChanged.connect(self._gutter.update)
        self.apply_theme(theme)
        self._update_line_number_area_width(0)

    def blockCount(self) -> int:
        return self.document().blockCount()

    def _apply_spacing_all_blocks(self) -> None:
        cursor = self.textCursor()
        cursor.select(cursor.SelectionType.Document)
        cursor.mergeBlockFormat(self._block_fmt)

    def apply_theme(self, theme: str) -> None:
        self._theme = theme
        p = get_fluent_palette(theme)
        self._gutter_bg = QColor(p["gutter_bg"])
        self._gutter_border = QColor(p["gutter_border"])
        self._gutter_fg = QColor(p["gutter_fg"])
        if self._highlighter is not None:
            self._highlighter.apply_theme(theme)
        self._gutter.update()

    def display_number_for_text_line(self, line_number: int) -> int:
        return self.removed_line_count + max(1, int(line_number))

    def line_number_area_width(self) -> int:
        max_line = max(1, self.removed_line_count + self.blockCount())
        digits = max(3, len(str(max_line)))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_line_number_area_width(self, _new_block_count: int) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)
        self._gutter.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._gutter.setGeometry(QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height()))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hbar = self.horizontalScrollBar()
        if hbar is not None:
            hbar.setValue(0)
        self._gutter.update()

    def _paint_line_numbers(self, event: QPaintEvent) -> None:
        painter = QPainter(self._gutter)
        painter.fillRect(event.rect(), self._gutter_bg)
        painter.setPen(self._gutter_border)
        right_x = self._gutter.width() - 1
        painter.drawLine(right_x, event.rect().top(), right_x, event.rect().bottom())

        doc = self.document()
        layout = doc.documentLayout()
        if layout is None:
            return
        scroll_y = self.verticalScrollBar().value() if self.verticalScrollBar() is not None else 0
        block = self.cursorForPosition(QPoint(0, 0)).block()
        if not block.isValid():
            block = doc.firstBlock()

        painter.setFont(self.font())
        painter.setPen(self._gutter_fg)
        text_h = self.fontMetrics().height()

        while block.isValid():
            rect = layout.blockBoundingRect(block)
            top = round(rect.top() - scroll_y)
            bottom = round(rect.bottom() - scroll_y)
            if top > event.rect().bottom():
                break
            if block.isVisible() and bottom >= event.rect().top():
                number = str(self.display_number_for_text_line(block.blockNumber() + 1))
                painter.drawText(
                    0,
                    top,
                    self._gutter.width() - 6,
                    max(text_h, round(rect.height())),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    number,
                )
            block = block.next()

    def append_trimmed_line(self, text: str, *, max_lines: int) -> None:
        doc = self.document()
        was_empty = doc.isEmpty() or (doc.blockCount() == 1 and not doc.firstBlock().text())
        cursor = self.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        if was_empty:
            cursor.setBlockFormat(self._block_fmt)
            cursor.insertText(text)
        else:
            cursor.insertBlock(self._block_fmt)
            cursor.insertText(text)

        limit = max(1, int(max_lines))
        overflow = self.blockCount() - limit
        if overflow > 0:
            trim_cursor = self.textCursor()
            trim_cursor.movePosition(trim_cursor.MoveOperation.Start)
            for _ in range(overflow):
                trim_cursor.movePosition(trim_cursor.MoveOperation.NextBlock, trim_cursor.MoveMode.KeepAnchor)
            trim_cursor.removeSelectedText()
            self.removed_line_count += overflow
            self._update_line_number_area_width(self.blockCount())

        end_cursor = self.textCursor()
        end_cursor.movePosition(end_cursor.MoveOperation.End)
        end_cursor.movePosition(end_cursor.MoveOperation.StartOfLine)
        self.setTextCursor(end_cursor)
        vbar = self.verticalScrollBar()
        if vbar is not None:
            vbar.setValue(vbar.maximum())
        hbar = self.horizontalScrollBar()
        if hbar is not None:
            hbar.setValue(0)
        self._gutter.update()

    def clear_lines(self) -> None:
        self.clear()
        self.removed_line_count = 0
        self._update_line_number_area_width(0)
        self._gutter.update()

    def set_snapshot_text(self, snapshot: str) -> None:
        if self.toPlainText() == snapshot:
            return
        scrollbar = self.verticalScrollBar()
        pos = scrollbar.value() if scrollbar is not None else 0
        self.setPlainText(snapshot)
        self._apply_spacing_all_blocks()
        self.removed_line_count = 0
        self._update_line_number_area_width(self.blockCount())
        if scrollbar is not None:
            scrollbar.setValue(min(pos, scrollbar.maximum()))
        self._gutter.update()


class _InteractiveViewBox(pg.ViewBox):
    """统一直观图表交互：左键选点、右键平移、右键双击复原、滚轮指针中心缩放。"""

    MIN_SPAN_RATIO = 0.02
    MAX_SPAN_RATIO = 2.5

    def __init__(
        self,
        *,
        on_scrub: Callable[[QPointF], None],
        on_zoom_changed: Callable[[bool], None],
        on_reset_view: Callable[[], None],
    ) -> None:
        super().__init__(enableMenu=False)
        self._on_scrub = on_scrub
        self._on_zoom_changed = on_zoom_changed
        self._on_reset_view = on_reset_view
        self.base_x_range: tuple[float, float] = (0.0, 1120.0)
        self.base_y_range: tuple[float, float] = (0.0, 108.0)
        self.user_zoomed = False
        self.drag_mode = "scrub"  # 保持默认左键选点、右键平移

    def set_base_ranges(self, x_range: tuple[float, float], y_range: tuple[float, float]) -> None:
        self.base_x_range = (float(x_range[0]), max(float(x_range[1]), float(x_range[0]) + 1e-6))
        self.base_y_range = (float(y_range[0]), max(float(y_range[1]), float(y_range[0]) + 1e-6))

    def _clamp_range(
        self,
        lo: float,
        hi: float,
        base: tuple[float, float],
    ) -> tuple[float, float]:
        base_lo, base_hi = base
        base_span = max(base_hi - base_lo, 1e-6)
        min_span = base_span * self.MIN_SPAN_RATIO
        max_span = base_span * self.MAX_SPAN_RATIO
        span = max(min_span, min(max_span, hi - lo))
        center = (lo + hi) * 0.5
        lo_clamped = center - span * 0.5
        hi_clamped = center + span * 0.5
        min_edge = base_lo - base_span * 0.6
        max_edge = base_hi + base_span * 0.6
        if hi_clamped < base_lo:
            shift = base_lo - hi_clamped + span * 0.1
            lo_clamped += shift
            hi_clamped += shift
        elif lo_clamped > base_hi:
            shift = lo_clamped - base_hi + span * 0.1
            lo_clamped -= shift
            hi_clamped -= shift
        lo_clamped = max(min_edge, lo_clamped)
        hi_clamped = min(max_edge, max(lo_clamped + min_span, hi_clamped))
        return lo_clamped, hi_clamped

    def zoom_around(self, factor: float, center: tuple[float, float] | None = None) -> None:
        (x0, x1), (y0, y1) = self.viewRange()
        cx = (x0 + x1) * 0.5 if center is None else float(center[0])
        cy = (y0 + y1) * 0.5 if center is None else float(center[1])
        new_x0 = cx - (cx - x0) * factor
        new_x1 = cx + (x1 - cx) * factor
        new_y0 = cy - (cy - y0) * factor
        new_y1 = cy + (y1 - cy) * factor
        nx0, nx1 = self._clamp_range(new_x0, new_x1, self.base_x_range)
        ny0, ny1 = self._clamp_range(new_y0, new_y1, self.base_y_range)
        self.setXRange(nx0, nx1, padding=0.0)
        self.setYRange(ny0, ny1, padding=0.0)
        if not self.user_zoomed:
            self.user_zoomed = True
            self._on_zoom_changed(True)

    def wheelEvent(self, ev, axis=None) -> None:
        delta = ev.delta()
        if delta == 0:
            ev.ignore()
            return
        factor = 0.82 if delta > 0 else (1.0 / 0.82)
        view_pt = self.mapSceneToView(ev.scenePos())
        self.zoom_around(factor, (float(view_pt.x()), float(view_pt.y())))
        ev.accept()

    def mouseClickEvent(self, ev) -> None:
        btn = ev.button()
        if btn == Qt.MouseButton.RightButton and ev.double():
            self._on_reset_view()
            ev.accept()
            return
        if btn == Qt.MouseButton.LeftButton:
            self._on_scrub(ev.scenePos())
            ev.accept()
            return
        if btn == Qt.MouseButton.RightButton:
            ev.accept()
            return
        super().mouseClickEvent(ev)

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.RightButton:
            self._on_reset_view()
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)

    def mouseDragEvent(self, ev, axis=None) -> None:
        btn = ev.button()
        if btn == Qt.MouseButton.LeftButton:
            ev.accept()
            self._on_scrub(ev.scenePos())
            return
        if btn in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            ev.accept()
            p0 = self.mapSceneToView(ev.lastScenePos())
            p1 = self.mapSceneToView(ev.scenePos())
            dx = float(p0.x() - p1.x())
            dy = float(p0.y() - p1.y())
            (x0, x1), (y0, y1) = self.viewRange()
            nx0, nx1 = self._clamp_range(x0 + dx, x1 + dx, self.base_x_range)
            ny0, ny1 = self._clamp_range(y0 + dy, y1 + dy, self.base_y_range)
            self.setXRange(nx0, nx1, padding=0.0)
            self.setYRange(ny0, ny1, padding=0.0)
            if not self.user_zoomed:
                self.user_zoomed = True
                self._on_zoom_changed(True)
            return
        ev.ignore()


class QtChartWidget(QFrame):
    """V3.1 Fluent 双主题交互式 pyqtgraph V-I 曲线视图。

    支持：
    - 光标划过曲线最近点吸附 + 跟手悬浮 Tooltip（V / I / 序号 / SEQ / OUT）
    - 滚轮以指针为中心缩放（带最小/最大缩放约束）
    - 拖拽平移（Pan）与沿曲线拖动选点（Scrub）双模式 + 鼠标快捷键
    - 底部联动「本轮进度条 + 采样回放滑条」，精准定位任意采样点并高亮同步读数
    - 增量数组更新与固定图元复用，保证大数据量流畅响应
    """

    MAX_DRAW_MARKERS = 320
    zoomStateChanged = Signal(bool)

    def __init__(
        self,
        *,
        max_points: int = 1200,
        ui_font_family: str | None = None,
        theme: str = "light",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self._ui_font_family = ui_font_family or select_chinese_ui_font_family()
        self._cache = ChartViewCache(max_points=max_points)
        self._theme = theme
        self._current_axis_mode = "电流-电压"
        self._last_axis_mode: str | None = None

        # 全量样本与增量坐标缓存（用于悬停最近点吸附与滑条回放）
        self._samples: list[object] = []
        self._xs_full = np.empty(0, dtype=np.float64)
        self._ys_full = np.empty(0, dtype=np.float64)
        self._cached_first_sample: object | None = None
        self._cached_axis_mode: str | None = None
        self._pinned_index: int | None = None
        self._base_max_x = 1120.0
        self._base_max_y = 108.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(4)

        # 图例 + 交互操作提示 + 悬停读数固定在绘图区上方，绝不遮挡曲线
        self.legend_bar = QWidget(self)
        legend_layout = QHBoxLayout(self.legend_bar)
        legend_layout.setContentsMargins(2, 0, 2, 0)
        legend_layout.setSpacing(8)

        self._curve_swatch = QFrame(self.legend_bar)
        self._curve_swatch.setFixedSize(16, 3)
        self.legend_curve_label = QLabel("曲线", self.legend_bar)

        self._limit_swatch = QFrame(self.legend_bar)
        self._limit_swatch.setFixedSize(16, 3)
        self.legend_limit_label = QLabel("阈值 1000 uA", self.legend_bar)

        self.interaction_hint_label = QLabel(
            "左键选点 · 右键平移 · 右键双击复原 · 滚轮缩放",
            self.legend_bar,
        )

        self.cursor_readout_label = QLabel("", self.legend_bar)
        self.cursor_readout_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        legend_layout.addWidget(self._curve_swatch)
        legend_layout.addWidget(self.legend_curve_label)
        legend_layout.addSpacing(4)
        legend_layout.addWidget(self._limit_swatch)
        legend_layout.addWidget(self.legend_limit_label)
        legend_layout.addSpacing(10)
        legend_layout.addWidget(self.interaction_hint_label)
        legend_layout.addStretch(1)
        legend_layout.addWidget(self.cursor_readout_label)
        layout.addWidget(self.legend_bar)
        self._overlay_legend_label = QLabel("", self)
        self._overlay_legend_label.setWordWrap(True)
        self._overlay_legend_label.setVisible(False)
        layout.addWidget(self._overlay_legend_label)

        self._view_box = _InteractiveViewBox(
            on_scrub=self._on_scrub_at_scene_pos,
            on_zoom_changed=self._on_view_zoom_changed,
            on_reset_view=self.reset_view,
        )
        self.plot_widget = pg.PlotWidget(parent=self, viewBox=self._view_box)
        self.plot_widget.setAntialiasing(True)
        self.plot_widget.setMenuEnabled(False)
        self.plot_widget.setFrameShape(QFrame.Shape.NoFrame)
        self.plot_widget.setCursor(Qt.CursorShape.CrossCursor)
        layout.addWidget(self.plot_widget, 1)

        plot_item = self.plot_widget.getPlotItem()
        plot_item.showGrid(x=True, y=True, alpha=0.16)
        plot_item.enableAutoRange(x=False, y=False)
        plot_item.hideButtons()
        plot_item.showAxis("top", show=True)
        plot_item.showAxis("right", show=True)
        for axis_name in ("top", "right"):
            plot_item.getAxis(axis_name).setStyle(showValues=False)

        self._tick_font = QFont()
        if self._ui_font_family:
            self._tick_font.setFamily(self._ui_font_family)
        self._tick_font.setPointSize(9)
        for axis_name in ("bottom", "left"):
            plot_item.getAxis(axis_name).setTickFont(self._tick_font)

        # 悬停十字准星
        self.crosshair_v = pg.InfiniteLine(angle=90, movable=False)
        self.crosshair_h = pg.InfiniteLine(angle=0, movable=False)
        self.crosshair_v.setVisible(False)
        self.crosshair_h.setVisible(False)
        plot_item.addItem(self.crosshair_v, ignoreBounds=True)
        plot_item.addItem(self.crosshair_h, ignoreBounds=True)

        # 固定复用图元（不在每次刷新时清除重建）
        self.limit_line = pg.InfiniteLine(pos=1000.0, angle=90, movable=False)
        plot_item.addItem(self.limit_line)

        self.limit_text_item = pg.TextItem(text="1000 uA", anchor=(1.0, 0.0))
        self.limit_text_item.setFont(self._tick_font)
        plot_item.addItem(self.limit_text_item)

        self.curve_item = pg.PlotDataItem(fillLevel=0, antialias=True)
        self._overlay_items: list[pg.PlotDataItem] = []
        self._overlay_series_cache: list[dict] = []
        plot_item.addItem(self.curve_item)

        self.marker_item = pg.ScatterPlotItem(size=3.6, pen=pg.mkPen(None))
        plot_item.addItem(self.marker_item)

        self.last_point_ring = pg.ScatterPlotItem(size=12, brush=pg.mkBrush(None))
        plot_item.addItem(self.last_point_ring)

        # 当前悬停 / 滑条定位高亮环与跟手 Tooltip（默认隐藏，不干扰结果标注）
        self.active_point_marker = pg.ScatterPlotItem(size=13)
        self.active_point_marker.setVisible(False)
        self.active_point_marker.setZValue(25)
        plot_item.addItem(self.active_point_marker, ignoreBounds=True)

        self.hover_tooltip = pg.TextItem(text="", anchor=(0.0, 1.0))
        tooltip_font = QFont(self._tick_font)
        tooltip_font.setPointSize(8)
        self.hover_tooltip.setFont(tooltip_font)
        self.hover_tooltip.setVisible(False)
        self.hover_tooltip.setZValue(30)
        plot_item.addItem(self.hover_tooltip, ignoreBounds=True)

        self.u1ma_marker = pg.ScatterPlotItem(size=9)
        self.u1ma_marker.setVisible(False)
        plot_item.addItem(self.u1ma_marker)

        self.u1ma_text_item = pg.TextItem(text="", anchor=(1.0, 0.0))
        self.u1ma_text_item.setFont(self._tick_font)
        self.u1ma_text_item.setVisible(False)
        plot_item.addItem(self.u1ma_text_item)

        self.v75_line = pg.InfiniteLine(pos=0.0, angle=0, movable=False)
        self.v75_line.setVisible(False)
        plot_item.addItem(self.v75_line)

        self.v75_text_item = pg.TextItem(text="0.75 U1mA", anchor=(1.0, 1.0))
        self.v75_text_item.setFont(self._tick_font)
        self.v75_text_item.setVisible(False)
        plot_item.addItem(self.v75_text_item)

        self.i75_marker = pg.ScatterPlotItem(size=9)
        self.i75_marker.setVisible(False)
        plot_item.addItem(self.i75_marker)

        self.i75_text_item = pg.TextItem(text="", anchor=(0.0, 1.0))
        self.i75_text_item.setFont(self._tick_font)
        self.i75_text_item.setVisible(False)
        plot_item.addItem(self.i75_text_item)

        # 底部融合：本轮测试进度细条 + 采样点定位/回放滑条
        self.run_progress_bar = QProgressBar(self)
        self.run_progress_bar.setRange(0, 100)
        self.run_progress_bar.setValue(0)
        self.run_progress_bar.setTextVisible(False)
        self.run_progress_bar.setFixedHeight(4)
        layout.addWidget(self.run_progress_bar)

        slider_row = QHBoxLayout()
        slider_row.setContentsMargins(2, 0, 2, 0)
        slider_row.setSpacing(8)

        self.playback_status_label = QLabel("进度/回放", self)
        self.playback_status_label.setFixedWidth(74)
        self.playback_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.playback_slider.setRange(0, 0)
        self.playback_slider.setValue(0)
        self.playback_slider.setEnabled(False)
        self.playback_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.playback_slider.valueChanged.connect(self._on_slider_changed)

        self.slider_point_label = QLabel("0 / 0 点", self)
        self.slider_point_label.setMinimumWidth(168)
        self.slider_point_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        slider_row.addWidget(self.playback_status_label)
        slider_row.addWidget(self.playback_slider, 1)
        slider_row.addWidget(self.slider_point_label)
        layout.addLayout(slider_row)

        self.plot_widget.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self.apply_theme(theme)

    @property
    def theme(self) -> str:
        return self._theme

    @property
    def chart_cache(self) -> ChartViewCache:
        return self._cache

    @property
    def user_zoomed(self) -> bool:
        return self._view_box.user_zoomed

    @property
    def drag_mode(self) -> str:
        return self._view_box.drag_mode

    def set_drag_mode(self, mode: str) -> None:
        if mode not in ("scrub", "pan"):
            return
        self._view_box.drag_mode = mode
        cursor = (
            Qt.CursorShape.OpenHandCursor
            if mode == "pan"
            else Qt.CursorShape.CrossCursor
        )
        self.plot_widget.setCursor(cursor)

    def reset_view(self) -> None:
        was_zoomed = self._view_box.user_zoomed
        self._view_box.user_zoomed = False
        plot_item = self.plot_widget.getPlotItem()
        plot_item.setXRange(0.0, self._base_max_x, padding=0.02)
        plot_item.setYRange(0.0, self._base_max_y, padding=0.02)
        if was_zoomed:
            self.zoomStateChanged.emit(False)

    def zoom_at(self, factor: float, center: tuple[float, float] | None = None) -> None:
        """程序化缩放接口（与滚轮缩放共用边界约束逻辑）。"""
        self._view_box.zoom_around(factor, center)

    def set_run_progress(self, percent: int, status_text: str | None = None) -> None:
        clamped = max(0, min(100, int(percent)))
        if self.run_progress_bar.value() != clamped:
            self.run_progress_bar.setValue(clamped)
        if status_text is not None and self.playback_status_label.text() != status_text:
            self.playback_status_label.setText(status_text)

    def _on_view_zoom_changed(self, zoomed: bool) -> None:
        self.zoomStateChanged.emit(zoomed)

    def apply_theme(self, theme: str) -> None:
        self._theme = "dark" if theme == "dark" else "light"
        p = get_fluent_palette(self._theme)

        self.plot_widget.setBackground(p["chart_bg"])
        self._curve_swatch.setStyleSheet(f"background-color: {p['chart_curve']}; border: none; border-radius: 1px;")
        self._limit_swatch.setStyleSheet(f"background-color: {p['chart_limit']}; border: none; border-radius: 1px;")
        legend_style = f"color: {p['text_secondary']}; font-size: 8.5pt;"
        self.legend_curve_label.setStyleSheet(legend_style)
        self.legend_limit_label.setStyleSheet(legend_style)
        self.interaction_hint_label.setStyleSheet(
            f"color: {p['text_muted']}; font-size: 8pt;"
        )
        self.cursor_readout_label.setStyleSheet(f"color: {p['accent']}; font-family: Consolas; font-size: 8.5pt; font-weight: bold;")
        self.playback_status_label.setStyleSheet(f"color: {p['text_muted']}; font-size: 8.5pt;")
        self.slider_point_label.setStyleSheet(f"color: {p['text_secondary']}; font-family: Consolas; font-size: 8.5pt;")

        plot_item = self.plot_widget.getPlotItem()
        plot_item.showGrid(x=True, y=True, alpha=0.24 if self._theme == "dark" else 0.20)
        axis_pen = pg.mkPen(p["chart_axis"], width=1)
        sec_pen = pg.mkPen(p["chart_axis_secondary"], width=1)
        text_pen = pg.mkPen(p["chart_text"])
        for axis_name in ("bottom", "left"):
            axis = plot_item.getAxis(axis_name)
            axis.setPen(axis_pen)
            axis.setTextPen(text_pen)
        for axis_name in ("top", "right"):
            plot_item.getAxis(axis_name).setPen(sec_pen)

        self.crosshair_v.setPen(pg.mkPen(p["chart_crosshair"], width=1, style=Qt.PenStyle.DotLine))
        self.crosshair_h.setPen(pg.mkPen(p["chart_crosshair"], width=1, style=Qt.PenStyle.DotLine))

        self.limit_line.setPen(pg.mkPen(p["chart_limit"], width=1.6, style=Qt.PenStyle.DashLine))
        self.curve_item.setPen(pg.mkPen(p["chart_curve"], width=2.6))
        grad = QLinearGradient(0.0, 0.0, 0.0, 1.0)
        grad.setCoordinateMode(QLinearGradient.CoordinateMode.ObjectBoundingMode)
        r, g, b, a = p["chart_fill_rgba"]
        grad.setColorAt(0.0, QColor(r, g, b, min(72, a + 36)))
        grad.setColorAt(1.0, QColor(r, g, b, 4))
        self.curve_item.setBrush(QBrush(grad))
        dot_color = QColor(p["chart_curve"])
        dot_color.setAlpha(150)
        self.marker_item.setBrush(pg.mkBrush(dot_color))
        self.last_point_ring.setPen(pg.mkPen(p["chart_limit"], width=2.2))
        self.active_point_marker.setBrush(pg.mkBrush(p["chart_active_ring"]))
        self.active_point_marker.setPen(pg.mkPen(p["chart_bg"], width=2.0))
        self.u1ma_marker.setBrush(pg.mkBrush(p["chart_limit"]))
        self.u1ma_marker.setPen(pg.mkPen(p["chart_bg"], width=1.5))
        self.v75_line.setPen(pg.mkPen(p["chart_v75"], width=1.5, style=Qt.PenStyle.DashLine))
        self.i75_marker.setBrush(pg.mkBrush(p["chart_v75"]))
        self.i75_marker.setPen(pg.mkPen(p["chart_bg"], width=1.5))

        ann_fill = pg.mkBrush(*p["chart_annotation_bg"])
        self._style_text_item(self.limit_text_item, p["chart_limit_text"], ann_fill, p["chart_limit"])
        self._style_text_item(self.u1ma_text_item, p["chart_limit_text"], ann_fill, p["chart_limit"])
        self._style_text_item(self.v75_text_item, p["chart_v75"], ann_fill, p["chart_v75"])
        self._style_text_item(self.i75_text_item, p["chart_v75"], ann_fill, p["chart_v75"])

        tooltip_fill = pg.mkBrush(*p["chart_tooltip_bg"])
        self._style_text_item(self.hover_tooltip, p["text_primary"], tooltip_fill, p["accent"])

        # 强制更新坐标轴标题颜色并同步刷新绘图视口，消除与主窗体 QSS 的切换错拍
        self._last_axis_mode = None
        self._apply_axis_labels(self._current_axis_mode)
        if self._overlay_series_cache:
            self.set_overlay_curves(self._overlay_series_cache, axis_mode=self._current_axis_mode)
        self.plot_widget.setStyleSheet(f"background-color: {p['chart_bg']}; border: none;")
        self.plot_widget.viewport().update()
        self.update()

    @staticmethod
    def _style_text_item(item: pg.TextItem, text_color: str, fill_brush, border_color: str) -> None:
        item.setColor(text_color)
        item.fill = fill_brush
        item.border = pg.mkPen(border_color, width=0.9)
        item.update()

    def _apply_axis_labels(self, axis_mode: str) -> None:
        if self._last_axis_mode == axis_mode:
            return
        self._last_axis_mode = axis_mode
        p = get_fluent_palette(self._theme)
        swap_axes = axis_mode == "电流-电压"
        x_label, y_label = ("电流 (uA)", "电压 (V)") if swap_axes else ("电压 (V)", "电流 (uA)")
        label_style = {"color": p["chart_text"], "font-size": "9.5pt"}
        if self._ui_font_family:
            label_style["font-family"] = self._ui_font_family
        plot_item = self.plot_widget.getPlotItem()
        plot_item.setLabel("bottom", x_label, **label_style)
        plot_item.setLabel("left", y_label, **label_style)

    def _nearest_sample_index(self, vx: float, vy: float) -> int | None:
        if len(self._xs_full) == 0:
            return None
        (rx0, rx1), (ry0, ry1) = self._view_box.viewRange()
        x_span = max(abs(rx1 - rx0), 1e-6)
        y_span = max(abs(ry1 - ry0), 1e-6)
        dx = (self._xs_full - vx) / x_span
        dy = (self._ys_full - vy) / y_span
        dist2 = dx * dx + dy * dy
        return int(np.argmin(dist2))

    def _format_sample_tooltip(self, index: int) -> tuple[str, str, str]:
        sample = self._samples[index]
        v = float(getattr(sample, "voltage_v"))
        i = float(getattr(sample, "current_ua"))
        seq = getattr(sample, "seq", None)
        out = getattr(sample, "out", None)
        sid = getattr(sample, "sample_id", None)

        meta_parts = [f"#{index + 1}/{len(self._samples)}"]
        if seq is not None:
            meta_parts.append(f"SEQ {seq}")
        if out is not None:
            meta_parts.append(f"OUT {out}")
        elif sid is not None:
            meta_parts.append(f"ID {sid}")
        meta = " · ".join(meta_parts)

        tooltip_text = f"V: {v:.1f} V  |  I: {i:.1f} µA\n{meta}"
        bar_text = f"#{index + 1}  {v:.1f} V / {i:.1f} µA"
        return tooltip_text, bar_text, meta

    def _place_tooltip_avoiding_edges(self, x: float, y: float) -> None:
        (rx0, rx1), (ry0, ry1) = self._view_box.viewRange()
        x_span = max(rx1 - rx0, 1e-6)
        y_span = max(ry1 - ry0, 1e-6)
        on_right = (x - rx0) / x_span > 0.56
        on_top = (y - ry0) / y_span > 0.62
        ax = 1.0 if on_right else 0.0
        ay = 0.0 if on_top else 1.0
        ox = (-0.018 if on_right else 0.018) * x_span
        oy = (-0.032 if on_top else 0.032) * y_span
        self.hover_tooltip.setAnchor((ax, ay))
        self.hover_tooltip.setPos(x + ox, y + oy)

    def select_sample_index(
        self,
        index: int,
        *,
        show_tooltip: bool = True,
        sync_slider: bool = True,
    ) -> None:
        if not self._samples:
            self._clear_hover_indicator()
            return
        idx = max(0, min(int(index), len(self._samples) - 1))
        self._pinned_index = idx
        x = float(self._xs_full[idx])
        y = float(self._ys_full[idx])
        tooltip_text, bar_text, meta = self._format_sample_tooltip(idx)

        self.crosshair_v.setPos(x)
        self.crosshair_h.setPos(y)
        self.crosshair_v.setVisible(True)
        self.crosshair_h.setVisible(True)
        self.active_point_marker.setData([x], [y])
        self.active_point_marker.setVisible(True)
        self.cursor_readout_label.setText(bar_text)
        self.slider_point_label.setText(meta)

        if show_tooltip:
            self.hover_tooltip.setText(tooltip_text)
            self._place_tooltip_avoiding_edges(x, y)
            self.hover_tooltip.setVisible(True)
        else:
            self.hover_tooltip.setVisible(False)

        if sync_slider and self.playback_slider.value() != idx:
            self.playback_slider.blockSignals(True)
            self.playback_slider.setValue(idx)
            self.playback_slider.blockSignals(False)

    def _clear_hover_indicator(self) -> None:
        self.crosshair_v.setVisible(False)
        self.crosshair_h.setVisible(False)
        self.active_point_marker.setVisible(False)
        self.hover_tooltip.setVisible(False)
        self.cursor_readout_label.setText("")

    def _on_slider_changed(self, value: int) -> None:
        if not self._samples:
            return
        self.select_sample_index(value, show_tooltip=True, sync_slider=False)

    def _on_scrub_at_scene_pos(self, scene_pos: QPointF) -> None:
        if not self._samples:
            return
        view_pt = self._view_box.mapSceneToView(scene_pos)
        idx = self._nearest_sample_index(float(view_pt.x()), float(view_pt.y()))
        if idx is not None:
            self.select_sample_index(idx, show_tooltip=True, sync_slider=True)

    def _on_mouse_moved(self, pos) -> None:
        plot_item = self.plot_widget.getPlotItem()
        vb = plot_item.vb
        if vb is None or not plot_item.sceneBoundingRect().contains(pos):
            if self._pinned_index is None:
                self._clear_hover_indicator()
            return
        point = vb.mapSceneToView(pos)
        vx, vy = float(point.x()), float(point.y())

        if self._samples:
            idx = self._nearest_sample_index(vx, vy)
            if idx is not None:
                x = float(self._xs_full[idx])
                y = float(self._ys_full[idx])
                tooltip_text, bar_text, _meta = self._format_sample_tooltip(idx)
                self.crosshair_v.setPos(x)
                self.crosshair_h.setPos(y)
                self.crosshair_v.setVisible(True)
                self.crosshair_h.setVisible(True)
                self.active_point_marker.setData([x], [y])
                self.active_point_marker.setVisible(True)
                self.hover_tooltip.setText(tooltip_text)
                self._place_tooltip_avoiding_edges(x, y)
                self.hover_tooltip.setVisible(True)
                self.cursor_readout_label.setText(bar_text)
                return

        if vx < 0 or vy < 0:
            self._clear_hover_indicator()
            return
        self.crosshair_v.setPos(vx)
        self.crosshair_h.setPos(vy)
        self.crosshair_v.setVisible(True)
        self.crosshair_h.setVisible(True)
        self.active_point_marker.setVisible(False)
        self.hover_tooltip.setVisible(False)
        if self._current_axis_mode == "电流-电压":
            self.cursor_readout_label.setText(f"光标  V: {vy:.1f} V  |  I: {vx:.1f} µA")
        else:
            self.cursor_readout_label.setText(f"光标  V: {vx:.1f} V  |  I: {vy:.1f} µA")

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._pinned_index = None
        self._clear_hover_indicator()

    @classmethod
    def select_marker_samples(cls, samples: Sequence[object]) -> list[object]:
        values = list(samples)
        if len(values) <= cls.MAX_DRAW_MARKERS:
            return values
        last = len(values) - 1
        indices = sorted({round(i * last / (cls.MAX_DRAW_MARKERS - 1)) for i in range(cls.MAX_DRAW_MARKERS)})
        return [values[index] for index in indices]

    def _sync_full_sample_arrays(self, samples: Sequence[object], swap_axes: bool, axis_mode: str) -> None:
        count = len(samples)
        if count == 0:
            self._samples = []
            self._xs_full = np.empty(0, dtype=np.float64)
            self._ys_full = np.empty(0, dtype=np.float64)
            self._cached_first_sample = None
            self._cached_axis_mode = axis_mode
            return

        first = samples[0]
        prev_count = len(self._xs_full)
        can_append = (
            self._cached_axis_mode == axis_mode
            and self._cached_first_sample is first
            and 0 < prev_count <= count
        )
        self._samples = list(samples)
        if can_append:
            if count > prev_count:
                tail = self._samples[prev_count:]
                if swap_axes:
                    tx = np.fromiter((float(getattr(s, "current_ua")) for s in tail), dtype=np.float64, count=len(tail))
                    ty = np.fromiter((float(getattr(s, "voltage_v")) for s in tail), dtype=np.float64, count=len(tail))
                else:
                    tx = np.fromiter((float(getattr(s, "voltage_v")) for s in tail), dtype=np.float64, count=len(tail))
                    ty = np.fromiter((float(getattr(s, "current_ua")) for s in tail), dtype=np.float64, count=len(tail))
                self._xs_full = np.concatenate((self._xs_full, tx))
                self._ys_full = np.concatenate((self._ys_full, ty))
            return

        if swap_axes:
            self._xs_full = np.fromiter((float(getattr(s, "current_ua")) for s in self._samples), dtype=np.float64, count=count)
            self._ys_full = np.fromiter((float(getattr(s, "voltage_v")) for s in self._samples), dtype=np.float64, count=count)
        else:
            self._xs_full = np.fromiter((float(getattr(s, "voltage_v")) for s in self._samples), dtype=np.float64, count=count)
            self._ys_full = np.fromiter((float(getattr(s, "current_ua")) for s in self._samples), dtype=np.float64, count=count)
        self._cached_first_sample = first
        self._cached_axis_mode = axis_mode

    def update_chart(
        self,
        *,
        samples: Sequence[object],
        limit: float,
        axis_mode: str,
        standard_run: bool,
        u1ma_v: float | None,
        v75_v: float | None,
        i75_ua: float | None,
    ) -> None:
        if self._overlay_items:
            self.clear_overlay_curves()
        axis_changed = self._current_axis_mode != axis_mode
        self._current_axis_mode = axis_mode
        plot_item = self.plot_widget.getPlotItem()
        swap_axes = axis_mode == "电流-电压"
        self._sync_full_sample_arrays(samples, swap_axes, axis_mode)

        view = self._cache.get(samples, data_version=len(samples))
        draw_samples = view.samples

        if samples:
            max_v = max(view.max_voltage, u1ma_v or 0.0, 100.0)
            max_i = max(view.max_current, limit)
        else:
            max_v = 100.0
            max_i = float(limit)
        max_v *= 1.08
        max_i *= 1.12
        max_x, max_y = (max_i, max_v) if swap_axes else (max_v, max_i)
        self._base_max_x = max_x
        self._base_max_y = max_y
        self._view_box.set_base_ranges((0.0, max_x), (0.0, max_y))

        self._apply_axis_labels(axis_mode)
        if axis_changed or not samples:
            if self._view_box.user_zoomed:
                self._view_box.user_zoomed = False
                self.zoomStateChanged.emit(False)
        if not self._view_box.user_zoomed:
            plot_item.setXRange(0.0, max_x, padding=0.02)
            plot_item.setYRange(0.0, max_y, padding=0.02)

        limit_label_text = f"{limit:g} uA"
        self.legend_limit_label.setText(f"阈值 {limit_label_text}")
        self.limit_text_item.setText(limit_label_text)
        if swap_axes:
            self.limit_line.setAngle(90)
            self.limit_line.setPos(limit)
            self.limit_text_item.setAnchor((1.0, 0.0))
            self.limit_text_item.setPos(limit - max_x * 0.012, max_y * 0.99)
        else:
            self.limit_line.setAngle(0)
            self.limit_line.setPos(limit)
            self.limit_text_item.setAnchor((1.0, 1.0))
            self.limit_text_item.setPos(max_x * 0.99, limit + max_y * 0.015)

        if not samples:
            self.curve_item.setData([], [])
            self.marker_item.setData([], [])
            self.last_point_ring.setData([], [])
            self._hide_result_annotations()
            self._pinned_index = None
            self._clear_hover_indicator()
            self.playback_slider.blockSignals(True)
            self.playback_slider.setRange(0, 0)
            self.playback_slider.setValue(0)
            self.playback_slider.setEnabled(False)
            self.playback_slider.blockSignals(False)
            self.slider_point_label.setText("0 / 0 点")
            return

        # 同步底部回放滑条范围；未手动钉住历史点时自动跟踪最新点
        last_idx = len(self._samples) - 1
        self.playback_slider.blockSignals(True)
        self.playback_slider.setRange(0, last_idx)
        self.playback_slider.setEnabled(last_idx > 0)
        if self._pinned_index is None:
            self.playback_slider.setValue(last_idx)
            _, _, meta = self._format_sample_tooltip(last_idx)
            self.slider_point_label.setText(meta)
        else:
            clamped = min(self._pinned_index, last_idx)
            self.playback_slider.setValue(clamped)
        self.playback_slider.blockSignals(False)

        if len(draw_samples) >= 2:
            if len(draw_samples) == len(self._samples):
                xs, ys = self._xs_full, self._ys_full
            elif swap_axes:
                xs = np.fromiter((float(getattr(s, "current_ua")) for s in draw_samples), dtype=np.float64, count=len(draw_samples))
                ys = np.fromiter((float(getattr(s, "voltage_v")) for s in draw_samples), dtype=np.float64, count=len(draw_samples))
            else:
                xs = np.fromiter((float(getattr(s, "voltage_v")) for s in draw_samples), dtype=np.float64, count=len(draw_samples))
                ys = np.fromiter((float(getattr(s, "current_ua")) for s in draw_samples), dtype=np.float64, count=len(draw_samples))
            self.curve_item.setData(xs, ys)
        else:
            self.curve_item.setData([], [])

        marker_samples = self.select_marker_samples(draw_samples)
        if marker_samples:
            if swap_axes:
                mx = np.fromiter((float(getattr(s, "current_ua")) for s in marker_samples), dtype=np.float64, count=len(marker_samples))
                my = np.fromiter((float(getattr(s, "voltage_v")) for s in marker_samples), dtype=np.float64, count=len(marker_samples))
            else:
                mx = np.fromiter((float(getattr(s, "voltage_v")) for s in marker_samples), dtype=np.float64, count=len(marker_samples))
                my = np.fromiter((float(getattr(s, "current_ua")) for s in marker_samples), dtype=np.float64, count=len(marker_samples))
            self.marker_item.setData(mx, my)
        else:
            self.marker_item.setData([], [])

        last = draw_samples[-1]
        lx, ly = (
            (float(getattr(last, "current_ua")), float(getattr(last, "voltage_v")))
            if swap_axes
            else (float(getattr(last, "voltage_v")), float(getattr(last, "current_ua")))
        )
        self.last_point_ring.setData([lx], [ly])

        if u1ma_v is not None:
            ux, uy = (limit, u1ma_v) if swap_axes else (u1ma_v, limit)
            self.u1ma_marker.setData([ux], [uy])
            self.u1ma_marker.setVisible(True)
            u1ma_text = f"U1mA {u1ma_v:.1f} V" if standard_run else f"阈值点 {u1ma_v:.1f} V"
            self.u1ma_text_item.setText(u1ma_text)
            self.u1ma_text_item.setAnchor((1.0, 0.0))
            self.u1ma_text_item.setPos(ux - max_x * 0.018, uy - max_y * 0.04)
            self.u1ma_text_item.setVisible(True)
        else:
            self.u1ma_marker.setData([], [])
            self.u1ma_marker.setVisible(False)
            self.u1ma_text_item.setVisible(False)

        if v75_v is not None:
            v75_label_text = "0.75 U1mA" if standard_run else "75% 阈值"
            self.v75_text_item.setText(v75_label_text)
            if swap_axes:
                self.v75_line.setAngle(0)
                self.v75_line.setPos(v75_v)
                self.v75_text_item.setAnchor((1.0, 1.0))
                self.v75_text_item.setPos(min(limit, max_x) * 0.96, v75_v + max_y * 0.015)
            else:
                self.v75_line.setAngle(90)
                self.v75_line.setPos(v75_v)
                self.v75_text_item.setAnchor((0.0, 0.0))
                self.v75_text_item.setPos(v75_v + max_x * 0.015, max_y * 0.98)
            self.v75_line.setVisible(True)
            self.v75_text_item.setVisible(True)

            if i75_ua is not None:
                px, py = (i75_ua, v75_v) if swap_axes else (v75_v, i75_ua)
                self.i75_marker.setData([px], [py])
                self.i75_marker.setVisible(True)
                self.i75_text_item.setText(f"{i75_ua:.2f} uA")
                self.i75_text_item.setAnchor((0.0, 1.0))
                self.i75_text_item.setPos(px + max_x * 0.018, py + max_y * 0.018)
                self.i75_text_item.setVisible(True)
            else:
                self.i75_marker.setData([], [])
                self.i75_marker.setVisible(False)
                self.i75_text_item.setVisible(False)
        else:
            self.v75_line.setVisible(False)
            self.v75_text_item.setVisible(False)
            self.i75_marker.setData([], [])
            self.i75_marker.setVisible(False)
            self.i75_text_item.setVisible(False)

    def _hide_result_annotations(self) -> None:
        self.u1ma_marker.setData([], [])
        self.u1ma_marker.setVisible(False)
        self.u1ma_text_item.setVisible(False)
        self.v75_line.setVisible(False)
        self.v75_text_item.setVisible(False)
        self.i75_marker.setData([], [])
        self.i75_marker.setVisible(False)
        self.i75_text_item.setVisible(False)

    def visible_annotation_items(self) -> list[pg.TextItem]:
        items = [
            self.limit_text_item,
            self.u1ma_text_item,
            self.v75_text_item,
            self.i75_text_item,
        ]
        return [item for item in items if item.isVisible()]

    def clear_overlay_curves(self) -> None:
        """清除多曲线叠加对比图元，恢复单曲线模式。"""
        plot_item = self.plot_widget.getPlotItem()
        for item in self._overlay_items:
            plot_item.removeItem(item)
        self._overlay_items.clear()
        self._overlay_series_cache = []
        self._overlay_legend_label.setText("")
        self._overlay_legend_label.setVisible(False)

    def set_overlay_curves(self, series_list: list[dict], *, axis_mode: str = "电流-电压") -> None:
        """在当前画布叠加绘制最多 5 条 V-I 曲线用于批次一致性/复测对比。"""
        self.clear_overlay_curves()
        if not series_list:
            return
        self._overlay_series_cache = list(series_list[:5])
        self._current_axis_mode = axis_mode
        self._apply_axis_labels(axis_mode)
        swap_axes = axis_mode == "电流-电压"
        palette_colors = (
            ("#4CC2FF", "#34D399", "#FBBF24", "#C084FC", "#FB7185")
            if self._theme == "dark"
            else ("#0067C0", "#107C41", "#D97706", "#7C3AED", "#E11D48")
        )
        plot_item = self.plot_widget.getPlotItem()
        max_x, max_y = 10.0, 10.0
        legend_parts: list[str] = []

        # 隐藏单曲线填充与局部标记，避免多曲线对比视觉杂乱
        self.curve_item.setData([], [])
        self.marker_item.setData([], [])
        self.last_point_ring.setData([], [])
        self._hide_result_annotations()

        for idx, entry in enumerate(self._overlay_series_cache):
            pts = entry.get("samples") or []
            if not pts:
                continue
            color = palette_colors[idx % len(palette_colors)]
            xs = np.fromiter(
                (float(getattr(s, "current_ua")) if swap_axes else float(getattr(s, "voltage_v")) for s in pts),
                dtype=np.float64,
                count=len(pts),
            )
            ys = np.fromiter(
                (float(getattr(s, "voltage_v")) if swap_axes else float(getattr(s, "current_ua")) for s in pts),
                dtype=np.float64,
                count=len(pts),
            )
            if len(xs):
                max_x = max(max_x, float(np.max(xs)))
                max_y = max(max_y, float(np.max(ys)))
            item = pg.PlotDataItem(xs, ys, pen=pg.mkPen(color, width=2.4), antialias=True)
            plot_item.addItem(item)
            self._overlay_items.append(item)
            label = str(entry.get("label") or f"曲线{idx + 1}")
            legend_parts.append(f'<span style="color:{color}; font-weight:bold;">━ {label}</span>')

        self._auto_x_range = (0.0, max_x * 1.06)
        self._auto_y_range = (0.0, max_y * 1.08)
        self._view_box.base_x_range = self._auto_x_range
        self._view_box.base_y_range = self._auto_y_range
        self._view_box.user_zoomed = False
        self._on_view_zoom_changed(False)
        self.plot_widget.setXRange(*self._auto_x_range, padding=0.0)
        self.plot_widget.setYRange(*self._auto_y_range, padding=0.0)
        self.limit_line.setVisible(False)
        self.limit_text_item.setVisible(False)
        if legend_parts:
            p = get_fluent_palette(self._theme)
            self._overlay_legend_label.setText("   ".join(legend_parts))
            self._overlay_legend_label.setStyleSheet(
                f"color: {p['text_secondary']}; font-size: 8.5pt; padding: 2px 4px;"
            )
            self._overlay_legend_label.setVisible(True)
        self.plot_widget.viewport().update()
