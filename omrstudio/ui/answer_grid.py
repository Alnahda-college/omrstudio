"""Bubble cells for answer grids (answer key editor, review panel)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QTableView

from ..settings import SETTINGS
from . import theme

CHOICE_ROLE = Qt.ItemDataRole.UserRole + 1


class BubbleDelegate(QStyledItemDelegate):
    """Paints a bubble for cells that expose CHOICE_ROLE = {"label", "on", "tone", "ring"}."""

    def paint(self, p: QPainter, opt, index):
        info = index.data(CHOICE_ROLE)
        if not info:
            return super().paint(p, opt, index)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if opt.state & QStyle.StateFlag.State_Selected:
            p.fillRect(opt.rect, theme.qc("selection"))
        bg = index.data(Qt.ItemDataRole.BackgroundRole)
        if bg is not None and not (opt.state & QStyle.StateFlag.State_Selected):
            p.fillRect(opt.rect, bg)
        d = min(opt.rect.width(), opt.rect.height()) - 8
        d = max(14, min(d, 24))
        r = QRectF(opt.rect.center().x() - d / 2 + 0.5, opt.rect.center().y() - d / 2 + 0.5, d, d)
        tone = info.get("tone", "primary")
        col = {"primary": theme.qc("primary"), "correct": QColor(SETTINGS["color_correct"]),
               "wrong": QColor(SETTINGS["color_wrong"]), "flag": QColor(SETTINGS["color_flag"])}.get(tone, theme.qc("primary"))
        f = QFont(opt.font)
        f.setPointSizeF(max(7.0, d * 0.42))
        f.setBold(True)
        p.setFont(f)
        if info.get("on"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(r)
            p.setPen(QColor("#FFFFFF"))
        else:
            ring = info.get("ring")
            if ring:
                rc = QColor(SETTINGS["color_correct"]) if ring == "correct" else col
                p.setPen(QPen(rc, 2.2, Qt.PenStyle.DashLine))
            else:
                p.setPen(QPen(theme.qc("border2"), 1.3))
            p.setBrush(theme.qc("surface"))
            p.drawEllipse(r)
            p.setPen(theme.qc("text2"))
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), info.get("label", ""))
        p.restore()


class AnswerTable(QTableView):
    """Table that understands typing an answer letter (A–H, 1–8 or the sheet's own labels)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.answer_typed = None  # callable(row, value) set by the owner
        self.answer_cleared = None
        self.label_to_value = {}
        self.values = []
        self.is_answer_column = None  # callable(column) -> bool; other columns get normal editing

    def keyPressEvent(self, e):
        idx = self.currentIndex()
        txt = (e.text() or "").strip()
        if idx.isValid() and self.is_answer_column and not self.is_answer_column(idx.column()):
            super().keyPressEvent(e)  # e.g. typing a number in the Points column edits the points
            return
        if idx.isValid() and e.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier,
                                               Qt.KeyboardModifier.KeypadModifier):
            if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.answer_cleared:
                self.answer_cleared(idx.row())
                return
            if txt:
                value = self.label_to_value.get(txt.upper()) or self.label_to_value.get(txt)
                if value is None and txt.isdigit() and 1 <= int(txt) <= len(self.values):
                    value = self.values[int(txt) - 1]
                if value is not None and self.answer_typed:
                    self.answer_typed(idx.row(), value)
                    return
        super().keyPressEvent(e)
