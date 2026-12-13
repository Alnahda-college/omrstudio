"""Template editor for existing paper forms: draw bubble regions on a scan of the blank form.

Produces a standard OMRChecker template.json (plus OMR Studio's info.json), so
the form can be read by the same engine as designed sheets.
"""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QKeySequence, QPainter, QPen, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QGraphicsEllipseItem,
                               QGraphicsItem, QGraphicsLineItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsSimpleTextItem, QGraphicsView, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QSpinBox, QSplitter, QStyle, QStyleOptionGraphicsItem,
                               QVBoxLayout, QWidget)

from ..db import now
from ..engine.aligner import AlignmentError, find_markers
from ..engine.loader import iter_pages, write_image
from ..engine.straighten import DEFAULT_INSET, recommend_inset, straighten_page
from ..i18n import tr
from ..layouts import layouts_dir
from ..settings import SETTINGS
from . import theme
from .widgets import InfoBar, ToggleSwitch, button, confirm, guard, label, tool_button

LETTERS = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")  # matching sections can have many choices (A-L...)
ALIGNERS = [("markers", "Corner squares on the form"), ("page", "Page edges"),
            ("features", "Match the blank form (no marks needed)"), ("none", "None — scans are already straight")]
# how much of each bubble is measured: "auto" is chosen from the blank form when the template is saved,
# a number is the fraction of the bubble trimmed on every side (info.json: bubble_inset)
READING_AREAS = [("auto", "Automatic (recommended)"), (0.12, "Most of the bubble"),
                 (0.30, "Inside the printed outline"), (0.40, "Centre only")]


@dataclass
class Block:
    kind: str  # questions | id | version
    x: float
    y: float
    w: float
    h: float
    first: int = 1
    rows: int = 10
    cols: int = 5
    rtl: bool = False
    bw: float = 0.0  # measured bubble size (snap-to-bubbles); 0 = derive from the spacing
    bh: float = 0.0
    dx: list = field(default_factory=list)  # per-column shift onto the real printed bubbles (uneven forms)
    dy: list = field(default_factory=list)  # per-row shift

    def grid(self):
        """(bubble w, h, gap along choices, gap along labels, rows, cols) for this block."""
        if self.kind == "id":
            rows, cols = 10, self.cols
        elif self.kind == "version":
            rows, cols = 1, self.cols
        else:
            rows, cols = self.rows, self.cols
        cw, ch = self.w / max(1, cols), self.h / max(1, rows)
        if self.bw > 0 and self.bh > 0:
            bw, bh = min(self.bw, cw * 0.98), min(self.bh, ch * 0.98)
        else:
            bw = bh = max(6.0, min(cw, ch) * 0.78)
        return bw, bh, cw, ch, rows, cols

    def grid_rows(self) -> int:
        return 10 if self.kind == "id" else (1 if self.kind == "version" else self.rows)

    def offsets(self):
        bw, bh, cw, ch, rows, cols = self.grid()
        dx = self.dx if len(self.dx) == cols else [0.0] * cols
        dy = self.dy if len(self.dy) == rows else [0.0] * rows
        return dx, dy

    def bubbles(self):
        bw, bh, cw, ch, rows, cols = self.grid()
        dx, dy = self.offsets()
        out = []
        for r in range(rows):
            for c in range(cols):
                cx = self.x + c * cw + cw / 2 + dx[c]
                cy = self.y + r * ch + ch / 2 + dy[r]
                out.append((cx - bw / 2, cy - bh / 2, bw, bh))
        return out

    def centers(self) -> tuple[list, list]:
        """Absolute centre of every column (x) and every row (y)."""
        bw, bh, cw, ch, rows, cols = self.grid()
        dx, dy = self.offsets()
        return ([self.x + c * cw + cw / 2 + dx[c] for c in range(cols)],
                [self.y + r * ch + ch / 2 + dy[r] for r in range(rows)])

    def set_centers(self, xs: list, ys: list):
        """Place columns / rows at these absolute centres. The first and last ones span the box (so the box always
        hugs its bubbles); the columns and rows in between keep their own offsets (unevenly printed forms)."""
        bw, bh, cw, ch, rows, cols = self.grid()
        if cols > 1:
            cw = max(2.0, (xs[-1] - xs[0]) / (cols - 1))
        if rows > 1:
            ch = max(2.0, (ys[-1] - ys[0]) / (rows - 1))
        self.x, self.y = xs[0] - cw / 2, ys[0] - ch / 2
        self.w, self.h = cw * cols, ch * rows
        dx = [round(xs[c] - (self.x + c * cw + cw / 2), 2) for c in range(cols)]
        dy = [round(ys[r] - (self.y + r * ch + ch / 2), 2) for r in range(rows)]
        self.dx = dx if any(abs(v) > 0.01 for v in dx) else []
        self.dy = dy if any(abs(v) > 0.01 for v in dy) else []

    def part_labels(self) -> tuple[list, list]:
        """What the column and row tabs say: choice letters / digit positions, question numbers / digits."""
        bw, bh, cw, ch, rows, cols = self.grid()
        if self.kind == "id":
            return [str(c + 1) for c in range(cols)], [str(r) for r in range(rows)]
        letters = LETTERS[:cols][::-1] if (self.kind == "questions" and self.rtl) else LETTERS[:cols]
        if self.kind == "version":
            return letters, ["↕"] * rows
        return letters, [str(self.first + r) for r in range(rows)]

    def title(self):
        if self.kind == "id":
            return tr("Student ID ({n} digits)", n=self.cols)
        if self.kind == "version":
            return tr("Version ({n})", n=self.cols)
        return tr("Questions {a}–{b} ({c} choices)", a=self.first, b=self.first + self.rows - 1, c=self.cols)


class _Grip(QGraphicsItem):
    """A small tab that keeps its on-screen size at any zoom: drag it to move a column (tabs above the box), a row
    (tabs left of the box), the whole box (title tab) or to resize the box (corner square)."""

    def __init__(self, region, kind: str, index: int = -1, text: str = ""):
        super().__init__(region)
        self.region, self.kind, self.index, self.text = region, kind, index, text
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setZValue(5)
        self.hot = False
        self._rect = QRectF()
        self.setCursor({"col": Qt.CursorShape.SizeHorCursor, "row": Qt.CursorShape.SizeVerCursor,
                        "size": Qt.CursorShape.SizeFDiagCursor, "move": Qt.CursorShape.SizeAllCursor}[kind])
        self.setToolTip({"col": tr("Drag sideways to move this column of bubbles"),
                         "row": tr("Drag up or down to move this row of bubbles"),
                         "size": tr("Drag to resize the box"),
                         "move": tr("Drag to move the whole box")}[kind])
        self._rect = self._make_rect()

    def _font(self) -> QFont:
        f = QFont(QApplication.font())
        f.setPointSizeF(8.5 if self.kind == "move" else 7.5)
        f.setBold(True)
        return f

    def _make_rect(self) -> QRectF:
        fm = QFontMetricsF(self._font())
        if self.kind == "col":
            w = max(18.0, fm.horizontalAdvance(self.text) + 8)
            return QRectF(-w / 2, -19, w, 15)  # just above the box
        if self.kind == "row":
            w = max(20.0, fm.horizontalAdvance(self.text) + 8)
            return QRectF(-w - 4, -7.5, w, 15)  # just left of the box
        if self.kind == "size":
            return QRectF(2, 2, 13, 13)  # just outside the bottom-right corner
        if self.compact:  # selected box: a small move handle in the corner, clear of the column/row tabs
            return QRectF(-27, -27, 22, 22)
        return QRectF(0, -22, fm.horizontalAdvance(self.text) + 28, 20)  # name tab just above the box

    @property
    def compact(self) -> bool:
        return self.kind == "move" and self.region.isSelected()

    def refresh_shape(self):
        self.prepareGeometryChange()
        self._rect = self._make_rect()
        self.setOpacity(1.0 if (self.kind != "move" or self.compact) else 0.88)
        self.update()

    def set_text(self, text: str):
        if text != self.text:
            self.text = text
            self.refresh_shape()

    def boundingRect(self) -> QRectF:
        return self._rect.adjusted(-1, -1, 1, 1)

    def paint(self, p, opt, w=None):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = QColor(self.region.color)
        lit = self.hot or self.region.is_dragging(self.kind, self.index)
        if self.kind == "size":
            p.setPen(QPen(QColor("#FFFFFF"), 1.2))
            p.setBrush(col if lit else col.lighter(115))
            p.drawRoundedRect(self._rect, 3, 3)
            r = self._rect.adjusted(4, 4, -4, -4)
            p.drawLine(r.bottomLeft(), r.topRight())
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col if lit else (col.lighter(130) if self.kind != "move" else col))
        p.drawRoundedRect(self._rect, 4, 4)
        p.setPen(QColor("#FFFFFF"))
        p.setFont(self._font())
        if self.compact:
            f = self._font()
            f.setPointSizeF(11)
            p.setFont(f)
            p.drawText(self._rect, int(Qt.AlignmentFlag.AlignCenter), "⠿")
        elif self.kind == "move":
            p.drawText(self._rect.adjusted(8, 0, -4, 0), int(Qt.AlignmentFlag.AlignVCenter), "⠿  " + self.text)
        else:
            p.drawText(self._rect, int(Qt.AlignmentFlag.AlignCenter), self.text)

    def hoverEnterEvent(self, e):
        self.hot = True
        self.update()
        if self.kind in ("col", "row"):
            self.region.hover_line(self.kind, self.index)

    def hoverLeaveEvent(self, e):
        self.hot = False
        self.update()
        if self.kind in ("col", "row"):
            self.region.hover_line(None, None)

    def mousePressEvent(self, e):
        self.region.begin_part(self.kind, self.index, e.scenePos())
        e.accept()

    def mouseMoveEvent(self, e):
        self.region.drag_part(e.scenePos())

    def mouseReleaseEvent(self, e):
        self.region.end_part()


class _Tip(QGraphicsItem):
    """Live read-out while dragging, e.g. "C  +4.5 px" (a small white label that keeps its size at any zoom)."""

    def __init__(self, region, color: QColor):
        super().__init__(region)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(7)
        self.color = QColor(color)
        self.text = ""
        self._rect = QRectF()

    def _font(self) -> QFont:
        f = QFont(QApplication.font())
        f.setBold(True)
        f.setPointSizeF(9)
        return f

    def set_text(self, text: str):
        self.prepareGeometryChange()
        self.text = text
        fm = QFontMetricsF(self._font())
        self._rect = QRectF(10, 10, fm.horizontalAdvance(text) + 16, fm.height() + 8)
        self.update()

    def boundingRect(self) -> QRectF:
        return self._rect.adjusted(-1, -1, 1, 1)

    def paint(self, p, opt, w=None):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self.color, 1.2))
        p.setBrush(QColor(255, 255, 255, 242))
        p.drawRoundedRect(self._rect, 5, 5)
        p.setPen(self.color)
        p.setFont(self._font())
        p.drawText(self._rect, int(Qt.AlignmentFlag.AlignCenter), self.text)


class _Bubble(QGraphicsEllipseItem):
    """One bubble of a box. Drag it sideways to move its whole column, or up/down to move its whole row."""

    def __init__(self, region, r: int, c: int):
        super().__init__(region)
        self.region, self.r, self.c = region, r, c
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setZValue(2)

    def hoverEnterEvent(self, e):
        self.region.hover_cell(self.r, self.c)

    def hoverLeaveEvent(self, e):
        self.region.hover_cell(None, None)

    def mousePressEvent(self, e):
        self.region.begin_part("cell", (self.r, self.c), e.scenePos())
        e.accept()

    def mouseMoveEvent(self, e):
        self.region.drag_part(e.scenePos())

    def mouseReleaseEvent(self, e):
        self.region.end_part()


class RegionItem(QGraphicsRectItem):
    """A box drawn over a group of bubbles. The whole box moves and resizes; every column and every row of its
    bubbles can be dragged (or nudged with the arrow keys) onto the printed bubbles."""

    def __init__(self, editor, block: Block):
        super().__init__()
        self.editor, self.block = editor, block
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                      QGraphicsItem.GraphicsItemFlag.ItemIsFocusable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        col = {"questions": theme.qc("primary"), "id": QColor("#178A55"), "version": QColor("#B76E00")}[block.kind]
        self.color = col
        fill = QColor(col)
        fill.setAlpha(22)
        self.setBrush(QBrush(fill))
        self._cells: dict = {}
        self._col_grips: list = []
        self._row_grips: list = []
        self._shape = None
        self._drag = None
        self._hover = (None, None)  # (kind, index) highlighted by the mouse
        self.active = {"col": None, "row": None}  # what the arrow keys move
        self._syncing = False
        self._title = _Grip(self, "move", text=block.title())
        self._size = _Grip(self, "size")
        self._guide = QGraphicsLineItem(self)
        self._guide.setPen(QPen(col, 1.5, Qt.PenStyle.DashLine))
        self._guide.setZValue(4)
        self._guide.setVisible(False)
        self._tip = _Tip(self, col)
        self._tip.setVisible(False)
        self.apply_block(rebuild=True)

    # ------------------------------------------------------------ geometry
    def apply_block(self, rebuild: bool = False):
        """Show the block: box position and size, then every bubble and tab (recreated when rows/columns change)."""
        b = self.block
        self._syncing = True
        self.setPos(b.x, b.y)
        self._syncing = False
        self.setRect(QRectF(0, 0, b.w, b.h))
        bw, bh, cw, ch, rows, cols = b.grid()
        if rebuild or self._shape != (rows, cols, b.kind):
            self._recreate(rows, cols)
        xs, ys = b.centers()
        col_text, row_text = b.part_labels()
        for (r, c), e in self._cells.items():
            e.setRect(QRectF(xs[c] - b.x - bw / 2, ys[r] - b.y - bh / 2, bw, bh))
        for c, g in enumerate(self._col_grips):
            g.setPos(xs[c] - b.x, 0)
            g.set_text(col_text[c])
        for r, g in enumerate(self._row_grips):
            g.setPos(0, ys[r] - b.y)
            g.set_text(row_text[r])
        self._size.setPos(b.w, b.h)
        self._title.set_text(b.title())
        self._apply_pen()
        self.update_grips()
        self._restyle()

    def _recreate(self, rows: int, cols: int):
        for e in list(self._cells.values()) + self._col_grips + self._row_grips:
            e.setParentItem(None)
            if e.scene():
                e.scene().removeItem(e)
        b = self.block
        col_text, row_text = b.part_labels()
        self._cells = {}
        for r in range(rows):
            for c in range(cols):
                e = _Bubble(self, r, c)
                e.setToolTip(tr("Drag sideways to move column {c}, up or down to move row {r}. Click it, then use the "
                                "arrow keys to nudge (Shift = 5 px).", c=col_text[c], r=row_text[r]))
                self._cells[(r, c)] = e
        self._col_grips = [_Grip(self, "col", c, col_text[c]) for c in range(cols)]
        self._row_grips = [_Grip(self, "row", r, row_text[r]) for r in range(rows)]
        self._shape = (rows, cols, b.kind)
        self.active = {"col": None, "row": None}

    def update_grips(self):
        """Column/row tabs show on the selected box only, and thin out when zoomed far out (no overlapping tabs)."""
        sel = self.isSelected()
        scale = self._view_scale()
        bw, bh, cw, ch, rows, cols = self.block.grid()
        col_step = max(1, int(np.ceil(22 / max(1e-6, cw * scale))))
        row_step = max(1, int(np.ceil(17 / max(1e-6, ch * scale))))
        for c, g in enumerate(self._col_grips):
            g.setVisible(sel and (c % col_step == 0 or c == cols - 1 or self.active["col"] == c))
        for r, g in enumerate(self._row_grips):
            g.setVisible(sel and (r % row_step == 0 or r == rows - 1 or self.active["row"] == r))
        self._size.setVisible(sel)
        self._title.refresh_shape()
        self.setZValue(1 if sel else 0)  # the box being edited is always on top of its neighbours

    def _view_scale(self) -> float:
        views = self.scene().views() if self.scene() else []
        return views[0].transform().m11() if views else 1.0

    # ------------------------------------------------------------- styling
    def hover_cell(self, r, c):
        self._hover = ("cell", (r, c)) if r is not None else (None, None)
        self._restyle()

    def hover_line(self, kind, index):
        self._hover = (kind, index) if kind else (None, None)
        self._restyle()

    def is_dragging(self, kind, index) -> bool:
        d = self._drag
        return bool(d and d.get("axis") == kind and d.get("index") == index)

    def _restyle(self):
        hk, hi = self._hover
        d = self._drag or {}
        axis, index = d.get("axis"), d.get("index")
        pen = QPen(self.color, 1.6)
        strong, light, active = QColor(self.color), QColor(self.color), QColor(self.color)
        strong.setAlpha(120)
        light.setAlpha(45)
        active.setAlpha(75)
        for (r, c), e in self._cells.items():
            if (axis == "col" and index == c) or (axis == "row" and index == r):
                e.setBrush(QBrush(strong))
                e.setPen(QPen(self.color, 2.4))
                continue
            e.setPen(pen)
            hovered = (hk == "cell" and hi is not None and (hi[0] == r or hi[1] == c)) or \
                      (hk == "col" and hi == c) or (hk == "row" and hi == r)
            on = self.isSelected() and (self.active["col"] == c or self.active["row"] == r)
            e.setBrush(QBrush(active) if on else (QBrush(light) if hovered else Qt.BrushStyle.NoBrush))

    def _apply_pen(self):
        sel = self.isSelected()  # selected: solid frame + tabs; others: dashed
        self.setPen(QPen(self.color, 2.6 if sel else 2.0, Qt.PenStyle.SolidLine if sel else Qt.PenStyle.DashLine))

    def paint(self, p, opt, w=None):
        opt = QStyleOptionGraphicsItem(opt)
        opt.state &= ~QStyle.StateFlag.State_Selected  # our own selected look instead of Qt's dotted frame
        super().paint(p, opt, w)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and not self._syncing:
            self.block.x, self.block.y = self.pos().x(), self.pos().y()
            self.editor.block_moved(self)
        elif change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self._apply_pen()
            self.update_grips()
            self._restyle()
        return super().itemChange(change, value)

    # ------------------------------------------------------- dragging parts
    def begin_part(self, kind, index, scene_pos):
        """A bubble, a column/row tab, the title tab or the size corner was pressed."""
        self.editor.remember()
        self.editor.focus_region(self)
        xs, ys = self.block.centers()
        self._drag = {"kind": kind, "index": index, "start": QPointF(scene_pos), "xs": xs, "ys": ys,
                      "pos": QPointF(self.pos()), "w": self.block.w, "h": self.block.h,
                      "axis": kind if kind in ("col", "row") else None}
        if kind == "cell":
            self.active = {"col": index[1], "row": index[0]}
        elif kind in ("col", "row"):
            self.active = {"col": index if kind == "col" else None, "row": index if kind == "row" else None}
        self.update_grips()
        self._restyle()

    def drag_part(self, scene_pos):
        d = self._drag
        if d is None:
            return
        delta = QPointF(scene_pos) - d["start"]
        b = self.block
        if d["kind"] == "move":
            self.setPos(d["pos"] + delta)
            return
        if d["kind"] == "size":
            b.w, b.h = max(20.0, d["w"] + delta.x()), max(14.0, d["h"] + delta.y())
            self.apply_block()
            self._show_tip(QPointF(b.w, b.h), f"{b.w:.0f} × {b.h:.0f}")
            return
        if d["axis"] is None:  # a bubble: the first clear movement decides column (sideways) or row (up/down)
            if max(abs(delta.x()), abs(delta.y())) * self._view_scale() < 4:
                return
            r, c = d["index"]
            d["axis"] = "col" if abs(delta.x()) >= abs(delta.y()) else "row"
            d["index"] = c if d["axis"] == "col" else r
            self.active = {"col": c if d["axis"] == "col" else None, "row": r if d["axis"] == "row" else None}
        xs, ys = list(d["xs"]), list(d["ys"])
        i = d["index"]
        if d["axis"] == "col":
            xs[i] = self._clamp(d["xs"], i, d["xs"][i] + delta.x(), self.scene().sceneRect().width() if self.scene() else 1e9)
            moved = xs[i] - d["xs"][i]
        else:
            ys[i] = self._clamp(d["ys"], i, d["ys"][i] + delta.y(), self.scene().sceneRect().height() if self.scene() else 1e9)
            moved = ys[i] - d["ys"][i]
        b.set_centers(xs, ys)
        self.apply_block()
        self._show_guide(d["axis"], xs[i] - b.x if d["axis"] == "col" else ys[i] - b.y)
        col_text, row_text = b.part_labels()
        name = col_text[i] if d["axis"] == "col" else (tr("Q{n}", n=row_text[i]) if b.kind == "questions" else row_text[i])
        where = QPointF(xs[i] - b.x, 0) if d["axis"] == "col" else QPointF(0, ys[i] - b.y)
        self._show_tip(where, f"{name}  {moved:+.1f} px")

    def _clamp(self, centres: list, i: int, value: float, limit: float) -> float:
        """Keep a column/row between its neighbours (they never cross) and on the page."""
        bw, bh, cw, ch, rows, cols = self.block.grid()
        gap = max(3.0, 0.6 * min(bw, bh))
        lo = centres[i - 1] + gap if i > 0 else gap
        hi = centres[i + 1] - gap if i + 1 < len(centres) else limit - gap
        return min(max(value, lo), hi)

    def end_part(self):
        d, self._drag = self._drag, None
        self._guide.setVisible(False)
        self._tip.setVisible(False)
        self._restyle()
        self.update_grips()
        if d is not None:
            self.editor.settle()  # a click without a real change leaves no undo step
            self.editor.block_moved(self)

    def _show_guide(self, axis: str, at: float):
        m = 18.0
        if axis == "col":
            self._guide.setLine(at, -m, at, self.block.h + m)
        else:
            self._guide.setLine(-m, at, self.block.w + m, at)
        self._guide.setVisible(True)

    def _show_tip(self, where: QPointF, text: str):
        self._tip.set_text(text)
        self._tip.setPos(where)
        self._tip.setVisible(True)

    # -------------------------------------------------------- mouse & keys
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:  # the box itself: move it (Qt does the dragging)
            self.editor.remember()
            self.editor.focus_region(self)
            self.active = {"col": None, "row": None}
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._restyle()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.editor.settle()

    def keyPressEvent(self, e):
        key = e.key()
        step = 5.0 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
        arrows = {Qt.Key.Key_Left: (-step, 0.0), Qt.Key.Key_Right: (step, 0.0),
                  Qt.Key.Key_Up: (0.0, -step), Qt.Key.Key_Down: (0.0, step)}
        if key in arrows:
            ddx, ddy = arrows[key]
            self.editor.remember(tag=("nudge", id(self)))  # a run of key presses is one undo step
            b = self.block
            xs, ys = b.centers()
            size = self.scene().sceneRect() if self.scene() else QRectF(0, 0, 1e9, 1e9)
            if ddx and self.active["col"] is not None:
                i = self.active["col"]
                xs[i] = self._clamp(xs, i, xs[i] + ddx, size.width())
                b.set_centers(xs, ys)
            elif ddy and self.active["row"] is not None:
                i = self.active["row"]
                ys[i] = self._clamp(ys, i, ys[i] + ddy, size.height())
                b.set_centers(xs, ys)
            else:  # nothing picked: the whole box moves
                b.x, b.y = b.x + ddx, b.y + ddy
            self.apply_block()
            self.editor.block_moved(self)
            e.accept()
            return
        if key == Qt.Key.Key_Escape and (self.active["col"] is not None or self.active["row"] is not None):
            self.active = {"col": None, "row": None}
            self.update_grips()
            self._restyle()
            e.accept()
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            QTimer.singleShot(0, lambda: self.editor.remove_item(self))  # not while Qt still delivers this key
            e.accept()
            return
        super().keyPressEvent(e)


class Canvas(QGraphicsView):
    rectDrawn = Signal(QRectF)
    zoomChanged = Signal()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setBackgroundBrush(QBrush(theme.qc("surface2")))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # arrow keys reach the selected box
        self.draw_mode = False
        self._start = None
        self._rubber = None
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

    def set_draw(self, on):
        self.draw_mode = on
        self.setDragMode(QGraphicsView.DragMode.NoDrag if on else QGraphicsView.DragMode.ScrollHandDrag)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.OpenHandCursor)

    def zoom(self, f: float):
        self.scale(f, f)
        self.zoomChanged.emit()

    def fit(self):
        if not self.scene().sceneRect().isEmpty():
            self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            self.zoomChanged.emit()

    def wheelEvent(self, e):
        self.zoom(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)

    def mousePressEvent(self, e):
        if self.draw_mode and e.button() == Qt.MouseButton.LeftButton:
            self._start = self.mapToScene(e.position().toPoint())
            self._rubber = QGraphicsRectItem(QRectF(self._start, self._start))
            self._rubber.setPen(QPen(theme.qc("primary"), 2, Qt.PenStyle.DashLine))
            self.scene().addItem(self._rubber)
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._rubber is not None:
            self._rubber.setRect(QRectF(self._start, self.mapToScene(e.position().toPoint())).normalized())
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._rubber is not None:
            r = self._rubber.rect()
            self.scene().removeItem(self._rubber)
            self._rubber = None
            self.set_draw(False)
            if r.width() > 12 and r.height() > 8:
                self.rectDrawn.emit(r)
            return
        super().mouseReleaseEvent(e)


def _gray_to_pixmap(gray):
    h, w = gray.shape
    return QPixmap.fromImage(QImage(gray.data, w, h, gray.strides[0], QImage.Format.Format_Grayscale8).copy())


class TemplateEditorDialog(QDialog):
    def __init__(self, mw, layout: dict | None = None):
        super().__init__(mw)
        self.mw = mw
        self.layout_row = layout
        self.reference = None  # original gray
        self.aligned = None  # gray in template page space
        self.markers = None
        self.items: list[RegionItem] = []
        self._undo: list = []  # snapshots of every box, for Undo (Ctrl+Z) / Redo (Ctrl+Y)
        self._redo: list = []
        self._last_tag, self._last_t = None, 0.0
        self._dirty = False
        self.setWindowTitle(tr("Template editor — use my own form"))
        self.setMinimumSize(1200, 780)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        root.addWidget(split)

        side = QWidget()
        side.setMinimumWidth(340)
        side.setMaximumWidth(400)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(18, 16, 12, 14)
        sv.setSpacing(10)
        sv.addWidget(label(tr("Use my own form"), "title"))
        sv.addWidget(label(tr("1. Load a scan of the blank form.  2. Choose how scans are straightened.  3. Draw a box "
                              "around each group of bubbles.  4. Test with a filled sheet and save."), "subtitle", wrap=True))
        self.info_bar = InfoBar()
        sv.addWidget(self.info_bar)
        form = QFormLayout()
        self.name = QLineEdit(layout["name"] if layout else tr("My form"))
        self.aligner = QComboBox()
        self.aligner.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.aligner.setMinimumContentsLength(14)  # long choices must not squeeze the label next to it
        for k, t in ALIGNERS:
            self.aligner.addItem(tr(t), k)
        self.aligner.currentIndexChanged.connect(self._realign)
        self.reading_area = QComboBox()
        self.reading_area.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.reading_area.setMinimumContentsLength(14)
        for k, t in READING_AREAS:
            self.reading_area.addItem(tr(t), k)
        self.reading_area.setToolTip(tr("How much of each bubble is measured. Automatic keeps clear of the printed "
                                        "circle, so an empty bubble reads as empty."))
        self.reading_area.currentIndexChanged.connect(self._reading_area_changed)
        form.addRow(tr("Name"), self.name)
        form.addRow(tr("Straighten scans by"), self.aligner)
        form.addRow(tr("Reading area"), self.reading_area)
        sv.addLayout(form)
        sv.addWidget(button(tr("Load blank form scan…"), "image", "primary", slot=self._load_reference))
        tools = QHBoxLayout()
        tools.addWidget(button(tr("+ Questions"), slot=lambda: self._start_draw("questions")))
        tools.addWidget(button(tr("+ Student ID"), slot=lambda: self._start_draw("id")))
        tools.addWidget(button(tr("+ Version"), slot=lambda: self._start_draw("version")))
        sv.addLayout(tools)
        self.blocks = QListWidget()
        self.blocks.currentRowChanged.connect(self._select_block)
        sv.addWidget(self.blocks, 1)
        props = QFormLayout()
        self.p_first = QSpinBox()
        self.p_first.setRange(1, 999)
        self.p_rows = QSpinBox()
        self.p_rows.setRange(1, 200)
        self.p_cols = QSpinBox()
        self.p_cols.setRange(1, 26)
        self.p_rtl = ToggleSwitch()
        for w in (self.p_first, self.p_rows, self.p_cols):
            w.valueChanged.connect(self._props_changed)
        self.p_rtl.toggled.connect(self._props_changed)
        props.addRow(tr("First question number"), self.p_first)
        props.addRow(tr("Questions (rows)"), self.p_rows)
        props.addRow(tr("Choices / digits (columns)"), self.p_cols)
        props.addRow(tr("Choices right-to-left"), self.p_rtl)
        sv.addLayout(props)
        brow = QHBoxLayout()
        brow.addWidget(button(tr("Snap to bubbles"), "snap", slot=lambda: self._snap_selected()), 1)
        brow.addWidget(button(tr("Snap all boxes"), "snap", tip=tr("Fit every box exactly onto the printed bubbles"),
                              slot=lambda: self._snap_all()), 1)
        sv.addLayout(brow)
        brow2 = QHBoxLayout()
        brow2.addWidget(button(tr("Remove selected box"), "delete", "danger", tr("Delete key on the canvas"),
                               self._remove_block))
        brow2.addStretch(1)
        sv.addLayout(brow2)
        sv.addWidget(label(tr("Boxes snap onto the printed bubbles automatically. Drag a box (or its name tab) to move "
                              "it and its corner square to resize. Drag a circle sideways to move its whole column, or "
                              "up/down to move its whole row — or use the tabs above and beside the selected box. The "
                              "circles must sit on the printed bubbles."), "small", wrap=True))
        row = QHBoxLayout()
        row.addWidget(button(tr("Test with a filled sheet…"), "review", slot=self._test))
        sv.addLayout(row)
        foot = QHBoxLayout()
        foot.addWidget(button(tr("Cancel"), slot=self.reject))
        foot.addStretch(1)
        foot.addWidget(button(tr("Save form"), "check", "primary", slot=self._save))
        sv.addLayout(foot)
        split.addWidget(side)

        self.canvas = Canvas()
        self.canvas.rectDrawn.connect(self._rect_drawn)
        self.canvas.zoomChanged.connect(self._zoom_changed)
        self.canvas.scene().selectionChanged.connect(self._scene_selection_changed)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(8, 8, 8, 8)
        rv.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.undo_btn = button(tr("Undo"), "undo", "ghost", tr("Undo the last change (Ctrl+Z)"), self.undo)
        self.redo_btn = button(tr("Redo"), "redo", "ghost", tr("Redo (Ctrl+Y)"), self.redo)
        bar.addWidget(self.undo_btn)
        bar.addWidget(self.redo_btn)
        bar.addSpacing(8)
        bar.addWidget(button(tr("Even spacing"), "columns", "ghost",
                             tr("Put the columns and rows of the selected box back at equal distances"),
                             self._even_spacing))
        bar.addSpacing(8)
        bar.addWidget(tool_button("zoom_out", tr("Zoom out (mouse wheel)"), lambda: self.canvas.zoom(1 / 1.25)))
        bar.addWidget(tool_button("zoom_in", tr("Zoom in (mouse wheel)"), lambda: self.canvas.zoom(1.25)))
        bar.addWidget(tool_button("fit", tr("Fit page"), self.canvas.fit))
        bar.addSpacing(10)
        hint = label(tr("Drag a circle sideways to move its column, up or down to move its row. Click a circle and use "
                        "the arrow keys to nudge (Shift = 5 px)."), "small", wrap=True)
        bar.addWidget(hint, 1)
        rv.addLayout(bar)
        rv.addWidget(self.canvas, 1)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        for seq, slot in ((QKeySequence.StandardKey.Undo, self.undo), (QKeySequence.StandardKey.Redo, self.redo),
                          (QKeySequence("Ctrl+Shift+Z"), self.redo)):
            QShortcut(seq, self, activated=slot)
        self._pending_kind = None
        self._update_history_buttons()
        if layout:
            self._load_existing(layout)

    # ------------------------------------------------------------ reference
    @guard("Loading the form")
    def _load_reference(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, tr("Scan of the blank form"), "",
                                                  tr("Images and PDFs") + " (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.pdf)")
        if not path:
            return
        _, gray = next(iter_pages(path))
        h, w = gray.shape
        if w > 1700:
            gray = cv2.resize(gray, (1700, int(h * 1700 / w)), interpolation=cv2.INTER_AREA)
        note = None
        if SETTINGS["straighten_form"]:
            # a page fed crooked would stay crooked in the template: the boxes are axis-aligned, so the reading
            # windows drift off the bubbles toward the ends of every row
            gray, tilt = straighten_page(gray)
            if tilt["applied"] and tilt["tilt"] >= 0.15:
                note = tr("The scan was tilted by {d}° and has been straightened, so the boxes sit squarely on the "
                          "bubbles.", d=f"{tilt['tilt']:.1f}")
        self.reference = gray
        self._realign()
        if note and self.info_bar.isHidden():  # never cover a warning from the step above
            self.info_bar.show_message(note, "success", timeout_ms=9000)

    def _realign(self):
        if self.reference is None:
            return
        kind = self.aligner.currentData()
        gray = self.reference
        self.markers = None
        if kind == "markers":
            found = {}
            for frac in (0.03, 0.02, 0.045, 0.06, 0.015):
                found = find_markers(gray, gray.shape[1], gray.shape[0], gray.shape[1] * frac)
                if len(found) == 4:
                    break
            if len(found) < 4:
                self.info_bar.show_message(tr("Only {n} of 4 corner squares were found on this form. Choose another "
                                              "way to straighten scans.", n=len(found)), "warning")
                self.aligner.setCurrentIndex(self.aligner.findData("features"))
                return
            self.markers = {k: [float(v[0]), float(v[1])] for k, v in found.items()}
            self.marker_px = gray.shape[1] * frac
            self.aligned = gray
        elif kind == "page":
            from ..engine.aligner import warp_to_page

            from ..processors_bridge import crop_page

            out = crop_page(gray)
            if out is None:
                self.info_bar.show_message(tr("The page edges were not found. Scan the form on a dark background, or "
                                              "choose another method."), "warning")
                out = gray
            self.aligned = out
        else:
            self.aligned = gray
        self.info_bar.hide()
        self._show_aligned()

    def _show_aligned(self):
        sc = self.canvas.scene()
        blocks = [it.block for it in self.items]
        for it in self.items:
            sc.removeItem(it)
        self.items = []
        self.blocks.blockSignals(True)
        self.blocks.clear()  # the boxes are added again below
        self.blocks.blockSignals(False)
        sc.clear()
        sc.addItem(QGraphicsPixmapItem(_gray_to_pixmap(self.aligned)))
        sc.setSceneRect(QRectF(0, 0, self.aligned.shape[1], self.aligned.shape[0]))
        for b in blocks:
            self._add_block(b)
        self.canvas.fit()

    # --------------------------------------------------------------- blocks
    def _start_draw(self, kind):
        if self.aligned is None:
            self.info_bar.show_message(tr("Load a scan of the blank form first."), "info")
            return
        self._pending_kind = kind
        self.canvas.set_draw(True)
        self.info_bar.show_message(tr("Drag a box tightly around the bubbles."), "info", timeout_ms=4000)

    def _rect_drawn(self, r: QRectF):
        kind = self._pending_kind or "questions"
        nxt = 1 + sum(b.block.rows for b in self.items if b.block.kind == "questions")
        if kind == "id":
            b = Block("id", r.x(), r.y(), r.width(), r.height(), cols=8)
        elif kind == "version":
            b = Block("version", r.x(), r.y(), r.width(), r.height(), cols=4)
        else:
            b = Block("questions", r.x(), r.y(), r.width(), r.height(), first=nxt, rows=10, cols=4)
        self.remember()
        self._add_block(b)
        self.blocks.setCurrentRow(len(self.items) - 1)
        self._snap(self.items[-1], record=False)

    def _snap_selected(self):
        i = self.blocks.currentRow()
        if 0 <= i < len(self.items):
            self._snap(self.items[i])
        else:
            self.info_bar.show_message(tr("Select a box in the list first."), "info", timeout_ms=4000)

    def _snap_all(self):
        if not self.items:
            self.info_bar.show_message(tr("Draw a box around a group of bubbles first."), "info", timeout_ms=4000)
            return
        self.remember()
        results = [(it, self._snap(it, quiet=True, record=False)) for it in self.items]
        self.settle()
        bad = [it.block.title() for it, ok in results if not ok]
        if not bad:
            self.info_bar.show_message(tr("All {n} boxes now sit exactly on the printed bubbles.", n=len(results)),
                                       "success", timeout_ms=5000)
        else:
            self.info_bar.show_message(tr("{ok} of {n} boxes snapped. Check rows/columns of: {b}",
                                          ok=len(results) - len(bad), n=len(results), b=", ".join(bad)), "warning")

    def _snap(self, item, quiet: bool = False, record: bool = True) -> bool:
        """Fit the box onto the printed bubbles (exact spacing and bubble size)."""
        from ..engine.bubble_snap import snap_grid

        if self.aligned is None:
            return False
        b = item.block
        res = snap_grid(self.aligned, (b.x, b.y, b.w, b.h), b.grid_rows(), b.cols)
        if not res:
            if not quiet:
                self.info_bar.show_message(tr("The bubbles in this box could not be found automatically. Check the "
                                              "number of rows and columns, or place the box by hand."), "warning")
            return False
        if record:
            self.remember()
        b.x, b.y, b.w, b.h, b.bw, b.bh = res["x"], res["y"], res["w"], res["h"], res["bw"], res["bh"]
        b.dx, b.dy = list(res["dx"]), list(res["dy"])
        item.apply_block(rebuild=True)
        self.block_moved(item)
        if not quiet:
            self.info_bar.show_message(tr("Snapped onto {n} printed bubbles.", n=res["found"]), "success",
                                       timeout_ms=3500)
        return True

    def _add_block(self, b: Block):
        item = RegionItem(self, b)
        self.canvas.scene().addItem(item)
        item.apply_block(rebuild=True)
        self.items.append(item)
        self.blocks.addItem(QListWidgetItem(b.title()))

    def block_moved(self, item):
        i = self.items.index(item) if item in self.items else -1
        if i >= 0:
            self.blocks.item(i).setText(item.block.title())

    # ------------------------------------------------------- undo / redo
    def _snapshot(self) -> list:
        return [asdict(it.block) for it in self.items]

    def remember(self, tag=None):
        """Checkpoint before a change. Changes with the same tag in quick succession (arrow-key nudges, spin
        boxes) share one undo step."""
        t = time.monotonic()
        if tag is not None and tag == self._last_tag and t - self._last_t < 1.5:
            self._last_t = t
            return
        self._last_tag, self._last_t = tag, t
        self._undo.append(self._snapshot())
        del self._undo[:-100]
        self._redo.clear()
        self._dirty = True
        self._update_history_buttons()

    def settle(self):
        """Drop the last checkpoint if nothing changed after all (e.g. a click on a box without dragging)."""
        if self._undo and self._undo[-1] == self._snapshot():
            self._undo.pop()
            self._last_tag = None
            self._update_history_buttons()

    def undo(self):
        if self.canvas.scene().mouseGrabberItem() is not None or not self._undo:
            return
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())

    def redo(self):
        if self.canvas.scene().mouseGrabberItem() is not None or not self._redo:
            return
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())

    def _restore(self, snap: list):
        row = self.blocks.currentRow()
        for it in self.items:
            self.canvas.scene().removeItem(it)
        self.items = []
        self.blocks.blockSignals(True)
        self.blocks.clear()
        self.blocks.blockSignals(False)
        for d in snap:
            self._add_block(Block(**d))
        if self.items:
            self.blocks.setCurrentRow(max(0, min(row, len(self.items) - 1)))
        self._last_tag = None
        self._dirty = True
        self._update_history_buttons()

    def _update_history_buttons(self):
        self.undo_btn.setEnabled(bool(self._undo))
        self.redo_btn.setEnabled(bool(self._redo))

    # ------------------------------------------------------ selection etc.
    def focus_region(self, item):
        """A box was clicked on the canvas: select it in the list and give it the keyboard (arrow keys)."""
        if item in self.items:
            i = self.items.index(item)
            if self.blocks.currentRow() != i:
                self.blocks.setCurrentRow(i)
            else:
                item.setSelected(True)
        item.setFocus()

    def _scene_selection_changed(self):
        sel = [it for it in self.items if it.isSelected()]
        if len(sel) == 1:
            i = self.items.index(sel[0])
            if self.blocks.currentRow() != i:
                self.blocks.setCurrentRow(i)

    def _zoom_changed(self):
        for it in self.items:
            it.update_grips()  # fewer column/row tabs when zoomed far out

    def _even_spacing(self):
        i = self.blocks.currentRow()
        if not (0 <= i < len(self.items)):
            self.info_bar.show_message(tr("Select a box in the list first."), "info", timeout_ms=4000)
            return
        it = self.items[i]
        if not it.block.dx and not it.block.dy:
            return
        self.remember()
        it.block.dx, it.block.dy = [], []
        it.apply_block()
        self.info_bar.show_message(tr("Columns and rows are evenly spaced again. Undo (Ctrl+Z) brings your "
                                      "adjustments back."), "info", timeout_ms=5000)

    def remove_item(self, item):
        if item not in self.items:
            return
        self.remember()
        i = self.items.index(item)
        self.canvas.scene().removeItem(self.items.pop(i))
        self.blocks.takeItem(i)

    def reject(self):
        if self._dirty and self.items and not confirm(
                self, tr("Close without saving?"), tr("Your changes to this form will be lost."), tr("Discard changes"),
                danger=True):
            return
        super().reject()

    def _select_block(self, i):
        if not (0 <= i < len(self.items)):
            return
        b = self.items[i].block
        for w in (self.p_first, self.p_rows, self.p_cols, self.p_rtl):
            w.blockSignals(True)
        self.p_first.setValue(b.first)
        self.p_rows.setValue(b.rows)
        self.p_cols.setValue(b.cols)
        self.p_rtl.setChecked(b.rtl)
        for w in (self.p_first, self.p_rows, self.p_cols, self.p_rtl):
            w.blockSignals(False)
        self.p_first.setEnabled(b.kind == "questions")
        self.p_rows.setEnabled(b.kind == "questions")
        self.p_rtl.setEnabled(b.kind == "questions")
        for it in self.items:
            it.setSelected(it is self.items[i])

    def _props_changed(self):
        i = self.blocks.currentRow()
        if not (0 <= i < len(self.items)):
            return
        it = self.items[i]
        b = it.block
        self.remember(tag=("props", i))  # one undo step for a run of spin-box clicks
        if (b.rows, b.cols) != (self.p_rows.value(), self.p_cols.value()):
            b.dx, b.dy = [], []  # the grid changed: old per-column corrections no longer apply
        b.first, b.rows, b.cols, b.rtl = self.p_first.value(), self.p_rows.value(), self.p_cols.value(), self.p_rtl.isChecked()
        it.apply_block(rebuild=True)
        self.blocks.item(i).setText(b.title())

    def _remove_block(self):
        i = self.blocks.currentRow()
        if 0 <= i < len(self.items):
            self.remove_item(self.items[i])

    # --------------------------------------------------------- reading area
    def _reading_mode(self) -> str:
        return "auto" if self.reading_area.currentData() == "auto" else "manual"

    def _reading_inset(self) -> float:
        """Fraction of each bubble trimmed on every side before it is measured (info.json: bubble_inset)."""
        value = self.reading_area.currentData()
        if value != "auto":
            return float(value)
        if self.aligned is None or not self.items:
            return DEFAULT_INSET
        return recommend_inset(self.aligned, [b for it in self.items for b in it.block.bubbles()])

    def _set_reading_area(self, info: dict):
        """Show a saved template's own reading area. Templates saved before this choice existed keep their value."""
        self.reading_area.blockSignals(True)
        try:
            if info.get("bubble_inset_mode") == "auto":
                self.reading_area.setCurrentIndex(self.reading_area.findData("auto"))
                return
            value = float(info.get("bubble_inset", DEFAULT_INSET))
            for i in range(self.reading_area.count()):
                d = self.reading_area.itemData(i)
                if d != "auto" and abs(float(d) - value) < 0.005:
                    self.reading_area.setCurrentIndex(i)
                    return
            self.reading_area.addItem(tr("Custom ({p} %)", p=int(round(value * 100))), value)
            self.reading_area.setCurrentIndex(self.reading_area.count() - 1)
        finally:
            self.reading_area.blockSignals(False)

    def _reading_area_changed(self, *_):
        self._dirty = True

    # ----------------------------------------------------------- building
    def _template(self):
        h, w = self.aligned.shape
        blocks, custom, questions, offsets = {}, {}, [], {}
        id_field = version_field = None
        labels_used = set()
        for n, it in enumerate(self.items):
            b = it.block
            bw, bh, cw, ch, rows, cols = b.grid()
            ox, oy = b.x + (cw - bw) / 2, b.y + (ch - bh) / 2
            base = {"origin": [max(0, round(ox)), max(0, round(oy))], "bubbleDimensions": [round(bw), round(bh)]}
            if b.kind == "questions":
                labs = [f"q{b.first + r}" for r in range(rows)]
                if labels_used & set(labs):
                    raise ValueError(tr("Two boxes use the same question numbers ({q}). Change “First question number”.",
                                        q=", ".join(sorted(labels_used & set(labs))[:5])))
                labels_used |= set(labs)
                questions += labs
                vals = LETTERS[:cols][::-1] if b.rtl else LETTERS[:cols]
                offsets[f"Q{b.first}"] = {"dx": b.offsets()[0], "dy": b.offsets()[1], "dir": "horizontal"}
                blocks[f"Q{b.first}"] = {**base, "direction": "horizontal", "bubbleValues": vals, "bubblesGap": round(cw, 2),
                                         "labelsGap": round(ch, 2),
                                         "fieldLabels": [f"q{b.first}..{b.first + rows - 1}" if rows > 1 else f"q{b.first}"]}
            elif b.kind == "id":
                id_field = "StudentID"
                offsets["StudentID"] = {"dx": b.offsets()[0], "dy": b.offsets()[1], "dir": "vertical"}
                blocks["StudentID"] = {**base, "direction": "vertical", "bubbleValues": [str(d) for d in range(10)],
                                       "bubblesGap": round(ch, 2), "labelsGap": round(cw, 2),
                                       "fieldLabels": [f"id1..{cols}" if cols > 1 else "id1"]}
                custom["StudentID"] = blocks["StudentID"]["fieldLabels"]
            else:
                version_field = "version"
                offsets["Version"] = {"dx": b.offsets()[0], "dy": b.offsets()[1], "dir": "horizontal"}
                blocks["Version"] = {**base, "direction": "horizontal", "bubbleValues": LETTERS[:cols],
                                     "bubblesGap": round(cw, 2), "labelsGap": round(ch, 2), "fieldLabels": ["version"]}
        if not questions:
            raise ValueError(tr("Add at least one questions box."))
        kind = self.aligner.currentData()
        pre = []
        if kind == "page":
            pre = [{"name": "CropPage", "options": {"morphKernel": [10, 10]}}]
        template = {"pageDimensions": [w, h], "bubbleDimensions": [20, 20], "preProcessors": pre, "fieldBlocks": blocks,
                    "emptyValue": ""}
        if custom:
            template["customLabels"] = custom
        questions.sort(key=lambda s: int(s[1:]))
        n_choices = max((it.block.cols for it in self.items if it.block.kind == "questions"), default=4)
        info = {"kind": "custom", "aligner": {"markers": "markers", "none": "none", "features": "features"}.get(kind, "template"),
                "page_px": [w, h], "questions": questions, "choice_values": LETTERS[:n_choices],
                "choice_labels": LETTERS[:n_choices], "id_field": id_field,
                "id_digits": next((it.block.cols for it in self.items if it.block.kind == "id"), 0),
                "version_field": version_field,
                "version_values": LETTERS[:next((it.block.cols for it in self.items if it.block.kind == "version"), 0)],
                "bubble_inset": self._reading_inset(), "bubble_inset_mode": self._reading_mode(),
                "page_check": True, "editor_blocks": [asdict(it.block) for it in self.items],
                "bubble_offsets": offsets,
                "editor_aligner": kind}
        info["version_labels"] = list(info["version_values"])
        if kind == "markers" and self.markers:
            info["markers_px"] = self.markers
            info["marker_size_px"] = round(self.marker_px, 2)
        return template, info

    def _write(self, folder: Path, template, info):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "template.json").write_text(json.dumps(template, indent=1), encoding="utf-8")
        (folder / "info.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
        h, w = self.aligned.shape
        (folder / "config.json").write_text(json.dumps({"dimensions": {"processing_width": w, "processing_height": h}}),
                                            encoding="utf-8")
        write_image(folder / "reference.png", self.aligned if info["editor_aligner"] != "page" else self.reference)
        write_image(folder / "form.png", self.reference)
        prev = cv2.cvtColor(self.aligned, cv2.COLOR_GRAY2BGR)
        for it in self.items:
            for (x, y, bw, bh) in it.block.bubbles():
                cv2.ellipse(prev, (int(x + bw / 2), int(y + bh / 2)), (int(bw / 2), int(bh / 2)), 0, 0, 360, (237, 111, 47), 2)
        small = cv2.resize(prev, (500, int(prev.shape[0] * 500 / prev.shape[1])), interpolation=cv2.INTER_AREA)
        write_image(folder / "preview.png", small)

    @guard("Testing the form")
    def _test(self):
        if self.aligned is None:
            self.info_bar.show_message(tr("Load a scan of the blank form first."), "info")
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("A filled sheet to test"), "",
                                              tr("Images and PDFs") + " (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.pdf)")
        if not path:
            return
        import tempfile

        from ..engine.pipeline import LayoutRuntime

        template, info = self._template()
        with tempfile.TemporaryDirectory() as td:
            self._write(Path(td), template, info)
            rt = LayoutRuntime(Path(td), info)
            _, gray = next(iter_pages(path))
            res = rt.process(gray, path)
        if not res.ok:
            self.info_bar.show_message(tr("Test failed: {e}", e=tr(res.error)), "error")
            return
        answers = " ".join(f"{q[1:]}:{res.answers.get(q) or '–'}" for q in info["questions"][:40])
        extra = f"\n{tr('Student ID')}: {res.student_code or '—'}" if info["id_field"] else ""
        QMessageBox.information(self, tr("Test result"), tr("Read successfully.") + extra + "\n\n" + answers +
                                (" …" if len(info["questions"]) > 40 else ""))

    @guard("Saving the form")
    def _save(self):
        if self.aligned is None:
            self.info_bar.show_message(tr("Load a scan of the blank form first."), "info")
            return
        template, info = self._template()
        db, data_dir = self.mw.db, self.mw.data_dir
        name = self.name.text().strip() or tr("My form")
        if self.layout_row:
            lid = self.layout_row["id"]
        else:
            lid = db.insert("layouts", {"name": name, "kind": "custom", "spec": {}, "info": {}, "folder": "",
                                        "created": now(), "updated": now()})
        folder = layouts_dir(data_dir) / str(lid)
        self._write(folder, template, info)
        from ..engine.pipeline import LayoutRuntime

        LayoutRuntime(folder, info)  # validates the template with OMRChecker
        db.update("layouts", lid, {"name": name, "info": info, "folder": str(lid), "updated": now()})
        db.log_activity("layout_edited" if self.layout_row else "layout_created", name)
        self.accept()

    def _load_existing(self, layout):
        from ..layouts import layout_folder
        from ..engine.loader import read_gray

        folder = layout_folder(self.mw.data_dir, layout)
        info = layout.get("info") or {}
        self._set_reading_area(info)
        form = folder / "form.png"
        if not form.exists():
            return
        self.reference = read_gray(form)
        self.aligner.blockSignals(True)
        self.aligner.setCurrentIndex(max(0, self.aligner.findData(info.get("editor_aligner", "features"))))
        self.aligner.blockSignals(False)
        self._realign()
        for b in info.get("editor_blocks") or []:
            self._add_block(Block(**b))
