"""生成 HV-VI-Tector（氧化锌电阻片 U1mA 测试系统）多尺寸专业图标。

输出:
  - resources/app_icon.svg  (矢量主标)
  - resources/app_icon.png  (256x256 高清 PNG)
  - resources/app_icon.ico  (16/24/32/48/64/128/256 多帧 Windows EXE 图标)
  - server/web/dist/favicon.svg / favicon.png (网页总后台同源图标)
"""

from __future__ import annotations

import io
import math
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

SVG_CONTENT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0B2952"/>
      <stop offset="52%" stop-color="#0F5EA8"/>
      <stop offset="100%" stop-color="#0A8499"/>
    </linearGradient>
    <radialGradient id="glow" cx="72%" cy="28%" r="58%">
      <stop offset="0%" stop-color="#5CE1E6" stop-opacity="0.34"/>
      <stop offset="65%" stop-color="#22A7F0" stop-opacity="0.06"/>
      <stop offset="100%" stop-color="#0B2952" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="curveGrad" x1="12%" y1="84%" x2="86%" y2="14%">
      <stop offset="0%" stop-color="#7EE8FA"/>
      <stop offset="58%" stop-color="#38F2C7"/>
      <stop offset="100%" stop-color="#FFD166"/>
    </linearGradient>
    <linearGradient id="boltGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#FFE082"/>
      <stop offset="100%" stop-color="#F59E0B"/>
    </linearGradient>
  </defs>
  <rect x="10" y="10" width="236" height="236" rx="54" fill="url(#bg)"/>
  <rect x="10" y="10" width="236" height="236" rx="54" fill="url(#glow)"/>
  <rect x="14" y="14" width="228" height="228" rx="50" fill="none" stroke="#9BE7FF" stroke-opacity="0.34" stroke-width="3"/>
  <!-- 示波器精密网格 -->
  <g stroke="#FFFFFF" stroke-opacity="0.13" stroke-width="2">
    <line x1="50" y1="68" x2="206" y2="68"/>
    <line x1="50" y1="112" x2="206" y2="112"/>
    <line x1="50" y1="156" x2="206" y2="156"/>
    <line x1="94" y1="50" x2="94" y2="200"/>
    <line x1="142" y1="50" x2="142" y2="200"/>
    <line x1="190" y1="50" x2="190" y2="200"/>
  </g>
  <!-- 坐标轴 -->
  <path d="M50 52 V198 H208" fill="none" stroke="#D7F3FF" stroke-opacity="0.65" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
  <!-- 0.75 U1mA 参考虚线 -->
  <line x1="142" y1="154" x2="142" y2="198" stroke="#7EE8FA" stroke-opacity="0.55" stroke-width="3" stroke-dasharray="6 5"/>
  <!-- 氧化锌压敏电阻 V-I 非线性特性曲线 -->
  <path d="M54 190 C108 189, 138 184, 156 164 C172 146, 178 106, 188 54" fill="none" stroke="#06213F" stroke-opacity="0.45" stroke-width="18" stroke-linecap="round"/>
  <path d="M54 188 C108 187, 138 182, 156 162 C172 144, 178 104, 188 52" fill="none" stroke="url(#curveGrad)" stroke-width="13" stroke-linecap="round"/>
  <!-- U1mA 拐点精准测量靶心 -->
  <circle cx="177" cy="112" r="21" fill="#FFD166" fill-opacity="0.24"/>
  <circle cx="177" cy="112" r="12" fill="#0D3B66" stroke="#FFD166" stroke-width="5"/>
  <circle cx="177" cy="112" r="4.5" fill="#FFFFFF"/>
  <!-- 左上角高压闪电徽章 -->
  <path d="M88 58 L66 96 H84 L74 126 L108 84 H89 Z" fill="url(#boltGrad)" stroke="#0A274A" stroke-width="3" stroke-linejoin="round"/>
</svg>
"""


def render_icon_image(size: int) -> QImage:
    """使用 QPainter 高质量矢量抗锯齿渲染指定像素尺寸的图标。"""
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    s = size / 256.0
    p.scale(s, s)

    # 1. 圆角渐变底板
    rect = QRectF(10, 10, 236, 236)
    bg = QLinearGradient(10, 10, 246, 246)
    bg.setColorAt(0.0, QColor("#0B2952"))
    bg.setColorAt(0.52, QColor("#0F5EA8"))
    bg.setColorAt(1.0, QColor("#0A8499"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(rect, 54, 54)

    # 2. 右上角柔和电光辉光
    glow = QRadialGradient(QPointF(184, 72), 148)
    glow.setColorAt(0.0, QColor(92, 225, 230, 88))
    glow.setColorAt(0.65, QColor(34, 167, 240, 18))
    glow.setColorAt(1.0, QColor(11, 41, 82, 0))
    p.setBrush(glow)
    p.drawRoundedRect(rect, 54, 54)

    # 3. 精致内描边
    border_pen = QPen(QColor(155, 231, 255, 92), max(2.8, 3.0 if size >= 32 else 5.5))
    p.setPen(border_pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(14, 14, 228, 228), 50, 50)

    # 4. 网格线（仅 >= 32px 时绘制，避免小图标发糊）
    if size >= 32:
        grid_pen = QPen(QColor(255, 255, 255, 34), 2.2)
        p.setPen(grid_pen)
        for y in (68, 112, 156):
            p.drawLine(QPointF(50, y), QPointF(206, y))
        for x in (94, 142, 190):
            p.drawLine(QPointF(x, 50), QPointF(x, 200))

    # 5. L 型坐标轴
    axis_w = 5.5 if size >= 32 else 8.5
    axis_pen = QPen(QColor(215, 243, 255, 175), axis_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(axis_pen)
    axis_path = QPainterPath()
    axis_path.moveTo(50, 52)
    axis_path.lineTo(50, 198)
    axis_path.lineTo(208, 198)
    p.drawPath(axis_path)

    # 6. 0.75U1mA 虚线参考
    if size >= 32:
        dash_pen = QPen(QColor(126, 232, 250, 145), 3.0, Qt.PenStyle.DashLine)
        p.setPen(dash_pen)
        p.drawLine(QPointF(142, 154), QPointF(142, 198))

    # 7. 氧化锌压敏电阻 V-I 非线性特性曲线（阴影 + 渐变主线）
    curve_shadow = QPainterPath()
    curve_shadow.moveTo(54, 190)
    curve_shadow.cubicTo(108, 189, 138, 184, 156, 164)
    curve_shadow.cubicTo(172, 146, 178, 106, 188, 54)
    sh_w = 18.0 if size >= 32 else 22.0
    p.setPen(QPen(QColor(6, 33, 63, 120), sh_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(curve_shadow)

    curve = QPainterPath()
    curve.moveTo(54, 188)
    curve.cubicTo(108, 187, 138, 182, 156, 162)
    curve.cubicTo(172, 144, 178, 104, 188, 52)
    cg = QLinearGradient(54, 188, 188, 52)
    cg.setColorAt(0.0, QColor("#7EE8FA"))
    cg.setColorAt(0.58, QColor("#38F2C7"))
    cg.setColorAt(1.0, QColor("#FFD166"))
    line_w = 13.5 if size >= 32 else 17.5
    p.setPen(QPen(cg, line_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(curve)

    # 8. U1mA 精准测点靶心
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 209, 102, 70))
    p.drawEllipse(QPointF(177, 112), 22, 22)
    p.setBrush(QColor("#0D3B66"))
    p.setPen(QPen(QColor("#FFD166"), 5.5 if size >= 32 else 7.5))
    p.drawEllipse(QPointF(177, 112), 12.5, 12.5)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(QPointF(177, 112), 4.8, 4.8)

    # 9. 高压闪电徽章
    bolt = QPainterPath()
    bolt.moveTo(88, 58)
    bolt.lineTo(66, 96)
    bolt.lineTo(84, 96)
    bolt.lineTo(74, 126)
    bolt.lineTo(108, 84)
    bolt.lineTo(89, 84)
    bolt.closeSubpath()
    bg_bolt = QLinearGradient(66, 58, 108, 126)
    bg_bolt.setColorAt(0.0, QColor("#FFE082"))
    bg_bolt.setColorAt(1.0, QColor("#F59E0B"))
    p.setBrush(bg_bolt)
    p.setPen(QPen(QColor("#0A274A"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPath(bolt)

    p.end()
    return img


def qimage_to_png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def build_ico_bytes(sizes: list[int]) -> bytes:
    """将多尺寸 PNG 封装为标准 Windows ICO（Vista+ PNG-in-ICO，支持全透明度与高 DPI）。"""
    png_frames = [(sz, qimage_to_png_bytes(render_icon_image(sz))) for sz in sizes]
    header = struct.pack("<HHH", 0, 1, len(png_frames))
    offset = 6 + 16 * len(png_frames)
    entries = []
    blobs = []
    for sz, data in png_frames:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    return header + b"".join(entries) + b"".join(blobs)


def main() -> int:
    app = QGuiApplication(sys.argv)
    root = Path(__file__).resolve().parent.parent
    res_dir = root / "resources"
    res_dir.mkdir(parents=True, exist_ok=True)
    web_dir = root / "server" / "web" / "dist"
    web_dir.mkdir(parents=True, exist_ok=True)

    (res_dir / "app_icon.svg").write_text(SVG_CONTENT.strip() + "\n", encoding="utf-8")
    (web_dir / "favicon.svg").write_text(SVG_CONTENT.strip() + "\n", encoding="utf-8")

    png256 = qimage_to_png_bytes(render_icon_image(256))
    (res_dir / "app_icon.png").write_bytes(png256)
    (web_dir / "favicon.png").write_bytes(qimage_to_png_bytes(render_icon_image(64)))

    ico_bytes = build_ico_bytes([16, 24, 32, 48, 64, 128, 256])
    (res_dir / "app_icon.ico").write_bytes(ico_bytes)

    print(f"Generated icons successfully: ico={len(ico_bytes)}B, png256={len(png256)}B")
    app.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
