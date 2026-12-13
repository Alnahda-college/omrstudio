"""Simple, crisp bar charts painted with QPainter (used on screen and in PDF reports)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen

PALETTE = {"bar": "#2F6FED", "bar2": "#7AA3F5", "good": "#178A55", "bad": "#D23B3B", "warn": "#C98A0B",
           "grid": "#E4E8EF", "axis": "#9AA3B2", "text": "#2A3242", "muted": "#6B7385"}


def bar_chart(labels: list, values: list, width: int = 680, height: int = 300, title: str = "",
              colors: list | None = None, value_fmt=lambda v: f"{v:g}", y_max: float | None = None,
              ref_lines: list | None = None, scale: float = 2.0, rtl: bool = False) -> QImage:
    """Vertical bar chart. ref_lines: [(value, label, color)]."""
    W, H = int(width * scale), int(height * scale)
    img = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor("#FFFFFF"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    f = QFont("Segoe UI", 9)
    p.setFont(f)
    top = 34 if title else 14
    left, right, bottom = 46, 14, 40
    plot = QRectF(left, top, width - left - right, height - top - bottom)
    if title:
        tf = QFont("Segoe UI", 10)
        tf.setBold(True)
        p.setFont(tf)
        p.setPen(QColor(PALETTE["text"]))
        p.drawText(QRectF(0, 4, width, 24), int(Qt.AlignmentFlag.AlignCenter), title)
        p.setFont(f)
    vmax = y_max if y_max is not None else max([v for v in values if v is not None] + [1])
    vmax = vmax or 1
    # grid
    steps = 4
    for i in range(steps + 1):
        y = plot.bottom() - plot.height() * i / steps
        p.setPen(QPen(QColor(PALETTE["grid"]), 1))
        p.drawLine(int(plot.left()), int(y), int(plot.right()), int(y))
        p.setPen(QColor(PALETTE["muted"]))
        p.drawText(QRectF(0, y - 8, left - 6, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                   value_fmt(vmax * i / steps))
    n = max(1, len(values))
    slot = plot.width() / n
    bw = max(2.0, min(48.0, slot * 0.68))
    order = list(range(n))[::-1] if rtl else list(range(n))
    show_every = max(1, int(n / 30) + (1 if n > 30 else 0))
    for pos, i in enumerate(order):
        v = values[i] or 0
        x = plot.left() + pos * slot + (slot - bw) / 2
        h = plot.height() * (v / vmax) if vmax else 0
        col = QColor(colors[i] if colors else PALETTE["bar"])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(x, plot.bottom() - h, bw, h), 2.5, 2.5)
        if n <= 30 and v:
            p.setPen(QColor(PALETTE["text"]))
            p.drawText(QRectF(x - 12, plot.bottom() - h - 16, bw + 24, 14), int(Qt.AlignmentFlag.AlignCenter),
                       value_fmt(v))
        if i % show_every == 0:
            p.setPen(QColor(PALETTE["muted"]))
            p.drawText(QRectF(x - slot / 2, plot.bottom() + 4, bw + slot, 16), int(Qt.AlignmentFlag.AlignCenter),
                       str(labels[i]))
    for (val, text, color) in ref_lines or []:
        y = plot.bottom() - plot.height() * (val / vmax)
        p.setPen(QPen(QColor(color), 1.4, Qt.PenStyle.DashLine))
        p.drawLine(int(plot.left()), int(y), int(plot.right()), int(y))
        p.setPen(QColor(color))
        p.drawText(QRectF(plot.right() - 160, y - 16, 158, 14), int(Qt.AlignmentFlag.AlignRight), text)
    p.setPen(QPen(QColor(PALETTE["axis"]), 1))
    p.drawLine(int(plot.left()), int(plot.bottom()), int(plot.right()), int(plot.bottom()))
    p.end()
    return img
