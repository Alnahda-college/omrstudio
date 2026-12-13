"""Draw a SheetGeometry with QPainter: vector PDF for printing, raster for preview/tests.

Requires a Q(Gui)Application instance (fonts).
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter,
                           QPen, QTextOption)

from .layout import PAPERS, SheetGeometry

FONT_FAMILY = "Segoe UI"


def _font(size_pt: float, bold: bool = False) -> QFont:
    f = QFont(FONT_FAMILY)
    f.setPointSizeF(max(1.0, size_pt))
    f.setBold(bold)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


def paint_sheet(p: QPainter, g: SheetGeometry, k: float, person: dict | None = None,
                fills: dict | None = None, style: dict | None = None) -> None:
    """Paint the whole sheet. ``k`` = device pixels per millimetre.

    person: optional {"name", "class", "code"} printed on a personalised sheet
            (the student ID bubbles are pre-filled).
    fills:  optional {field_label: set(values)} bubbles to fill (e.g. answer-key print).
    """
    opts = style or {}  # tests use this to imitate commercial forms (black letters, thick rings)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    def R(x, y, w, h):
        return QRectF(x * k, y * k, w * k, h * k)

    # rectangles
    for (x, y, w, h, kind) in g.rects:
        if kind == "marker":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#000000")))
            p.drawRect(R(x, y, w, h))
        elif kind == "box":
            p.setPen(QPen(QColor("#333333"), 0.3 * k))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(R(x, y, w, h), 1.5 * k, 1.5 * k)
        else:  # boxlight
            p.setPen(QPen(QColor("#9a9a9a"), 0.2 * k))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(R(x, y, w, h), 1.0 * k, 1.0 * k)

    for (x1, y1, x2, y2, wmm, color) in g.lines:
        p.setPen(QPen(QColor(color), wmm * k))
        p.drawLine(QPointF(x1 * k, y1 * k), QPointF(x2 * k, y2 * k))

    for t in g.texts:
        p.setPen(QColor(t.color))
        p.setFont(_font(t.size, t.bold))
        opt = QTextOption()
        h_align = {"left": Qt.AlignmentFlag.AlignLeft, "right": Qt.AlignmentFlag.AlignRight,
                   "center": Qt.AlignmentFlag.AlignHCenter}[t.align]
        v_align = Qt.AlignmentFlag.AlignTop if t.wrap else Qt.AlignmentFlag.AlignVCenter
        opt.setAlignment(h_align | v_align)
        opt.setWrapMode(QTextOption.WrapMode.WordWrap if t.wrap else QTextOption.WrapMode.NoWrap)
        if t.rtl:
            opt.setTextDirection(Qt.LayoutDirection.RightToLeft)
        p.drawText(R(t.x, t.y, t.w, t.h), t.text, opt)

    # bubbles
    pre = {}
    if person and person.get("code"):
        code = "".join(ch for ch in str(person["code"]) if ch.isdigit())
        n = g.spec.id_digits
        if code and len(code) <= n:
            code = code.zfill(n)
            pre = {f"id{i + 1}": {code[i]} for i in range(n)}
    fills = {**(fills or {}), **pre}
    if pre and g.id_rect:
        x0, y0, _w, _h = g.id_rect
        idp, pad = 6.0 * g.scale, 2.5
        p.setPen(QColor("#000000"))
        p.setFont(_font(9, True))
        for i in range(g.spec.id_digits):
            digit = next(iter(pre.get(f"id{i + 1}", {""})))
            cx = x0 + pad + i * idp + idp / 2
            p.drawText(R(cx - idp / 2, y0 + 5.5, idp, 5.5), int(Qt.AlignmentFlag.AlignCenter), digit)
    outline = QPen(QColor(opts.get("outline_color", "#2b2b2b")), float(opts.get("outline_mm", 0.28)) * k)
    letter_color = QColor(opts.get("letter", "#7d7d7d"))
    for b in g.bubbles:
        rect = R(b.cx - b.d / 2, b.cy - b.d / 2, b.d, b.d)
        filled = b.value in fills.get(b.field, ())
        p.setPen(outline)
        p.setBrush(QBrush(QColor("#000000")) if filled else Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)
        if not filled and b.label:
            p.setPen(letter_color)
            p.setFont(_font(b.d * 1.3, bool(opts.get("letter_bold"))))
            p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), b.label)

    for b, ex_style in g.examples:
        rect = R(b.cx - b.d / 2, b.cy - b.d / 2, b.d, b.d)
        p.setPen(QPen(QColor("#2b2b2b"), 0.28 * k))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if ex_style == "filled":
            p.setBrush(QBrush(QColor("#000000")))
            p.drawEllipse(rect)
            continue
        p.drawEllipse(rect)
        c = rect.center()
        r = b.d * k / 2
        p.setPen(QPen(QColor("#000000"), 0.45 * k))
        if ex_style == "check":
            p.drawPolyline([QPointF(c.x() - r * 0.55, c.y()), QPointF(c.x() - r * 0.1, c.y() + r * 0.45),
                            QPointF(c.x() + r * 0.6, c.y() - r * 0.5)])
        elif ex_style == "cross":
            p.drawLine(QPointF(c.x() - r * 0.5, c.y() - r * 0.5), QPointF(c.x() + r * 0.5, c.y() + r * 0.5))
            p.drawLine(QPointF(c.x() + r * 0.5, c.y() - r * 0.5), QPointF(c.x() - r * 0.5, c.y() + r * 0.5))
        elif ex_style == "dot":
            p.setBrush(QBrush(QColor("#000000")))
            p.drawEllipse(c, r * 0.3, r * 0.3)
        elif ex_style == "half":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#000000")))
            p.drawPie(rect, 90 * 16, 180 * 16)

    if person:
        if person.get("name") and g.name_slot:
            x, y, w, h = g.name_slot
            p.setPen(QColor("#000000"))
            p.setFont(_font(10, True))
            opt = QTextOption(Qt.AlignmentFlag.AlignVCenter |
                              (Qt.AlignmentFlag.AlignRight if g.spec.language == "ar" else Qt.AlignmentFlag.AlignLeft))
            p.drawText(R(x, y, w, h), str(person["name"]), opt)
        if person.get("class") and g.class_slot:
            x, y, w, h = g.class_slot
            p.setPen(QColor("#000000"))
            p.setFont(_font(9.5))
            p.drawText(R(x, y, w, h), str(person["class"]),
                       QTextOption(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter))
    p.restore()


def render_image(g: SheetGeometry, dpi: int = 150, person: dict | None = None,
                 fills: dict | None = None, grayscale: bool = True, style: dict | None = None) -> QImage:
    k = dpi / 25.4
    img = QImage(round(g.width * k), round(g.height * k), QImage.Format.Format_RGB32)
    dpm = round(dpi / 0.0254)
    img.setDotsPerMeterX(dpm)
    img.setDotsPerMeterY(dpm)
    img.fill(QColor("#ffffff"))
    p = QPainter(img)
    paint_sheet(p, g, k, person, fills, style)
    p.end()
    return img.convertToFormat(QImage.Format.Format_Grayscale8) if grayscale else img


def export_pdf(path: str | Path, g: SheetGeometry, people: list | None = None, copies: int = 1,
               title: str = "Answer sheets") -> int:
    """Write a print-ready PDF. One page per person (personalised) or ``copies`` blank pages."""
    writer = QPdfWriter(str(path))
    writer.setTitle(title)
    writer.setCreator("OMR Studio")
    writer.setResolution(600)
    size_id = QPageSize.PageSizeId.Letter if g.spec.paper == "Letter" else QPageSize.PageSizeId.A4
    writer.setPageLayout(QPageLayout(QPageSize(size_id), QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0)))
    k = writer.resolution() / 25.4
    pages = people if people else [None] * max(1, int(copies))
    p = QPainter(writer)
    try:
        for i, person in enumerate(pages):
            if i:
                writer.newPage()
            paint_sheet(p, g, k, person)
    finally:
        p.end()
    return len(pages)


def page_size_mm(paper: str) -> tuple[float, float]:
    return PAPERS.get(paper, PAPERS["A4"])
