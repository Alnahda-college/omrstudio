"""Zoomable scan viewer with bubble overlay, click-to-edit bubbles and manual corner alignment."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QGraphicsEllipseItem, QGraphicsPixmapItem, QGraphicsRectItem,
                               QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView)

from ..i18n import tr
from ..settings import SETTINGS
from . import theme

CORNER_ORDER = ["tl", "tr", "br", "bl"]


class SheetView(QGraphicsView):
    bubbleClicked = Signal(str, str)  # field label, bubble value
    cornersPicked = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(theme.qc("surface2")))
        self.setStyleSheet("QGraphicsView { border: none; }")
        self._pix = None
        self._overlay = []
        self._focus = None
        self._bubble_items = {}
        self._corner_mode = False
        self._corners = {}
        self._corner_items = []
        self._press = None  # (position, label, value) of a press on a bubble, until it turns out to be a click
        self.overlay_visible = True
        self.empty_text = None
        self._show_empty(tr("Select a sheet"))

    # ------------------------------------------------------------- content
    def _show_empty(self, text):
        sc = self.scene()
        sc.clear()
        self._pix = None
        self._overlay, self._bubble_items, self._focus = [], {}, None
        t = QGraphicsSimpleTextItem(text)
        t.setBrush(QBrush(theme.qc("text3")))
        f = t.font()
        f.setPointSize(13)
        t.setFont(f)
        sc.addItem(t)
        sc.setSceneRect(t.boundingRect().adjusted(-200, -200, 200, 200))

    def clear_sheet(self, text: str | None = None):
        self._show_empty(text or tr("Select a sheet"))

    def set_image(self, path_or_img) -> bool:
        if isinstance(path_or_img, QImage):
            pm = QPixmap.fromImage(path_or_img)
        else:
            from ..engine.loader import read_gray

            gray = read_gray(path_or_img) if path_or_img else None
            if gray is None:
                self._show_empty(tr("The image file is missing."))
                return False
            h, w = gray.shape
            img = QImage(gray.data, w, h, gray.strides[0], QImage.Format.Format_Grayscale8).copy()
            pm = QPixmap.fromImage(img)
        sc = self.scene()
        sc.clear()
        self._overlay, self._bubble_items, self._focus, self._corner_items = [], {}, None, []
        self._pix = QGraphicsPixmapItem(pm)
        self._pix.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        sc.addItem(self._pix)
        sc.setSceneRect(QRectF(pm.rect()).adjusted(-30, -30, 30, 30))
        return True

    def set_overlay(self, bubbles: dict, answers: dict, statuses: dict, keys: dict, flagged, skipped=None):
        """bubbles: {label: [(x,y,w,h,value)]}; statuses: {label: correct|wrong|...}; keys: {label: 'B'};
        flagged: {label: problem kind} (unanswered = violet dashed frame, others amber); skipped: labels that
        are not in the answer key (dimmed, not clickable)."""
        for it in self._overlay:
            self.scene().removeItem(it)
        self._overlay, self._bubble_items = [], {}
        if self._pix is None:
            return
        if not isinstance(flagged, dict):
            flagged = {lbl: "flag" for lbl in (flagged or ())}
        skipped = set(skipped or ())
        c_ok = QColor(SETTINGS["color_correct"])
        c_bad = QColor(SETTINGS["color_wrong"])
        c_flag = QColor(SETTINGS["color_flag"])
        c_blank = QColor(SETTINGS["color_blank"])
        c_mark = theme.qc("primary")
        for lbl, bl in bubbles.items():
            if lbl in skipped:
                continue
            ans = answers.get(lbl, "")
            key = keys.get(lbl, "")
            st = statuses.get(lbl)
            for (x, y, w, h, val) in bl:
                r = QRectF(x - 2, y - 2, w + 4, h + 4)
                item = QGraphicsEllipseItem(r)
                item.setData(0, lbl)
                item.setData(1, val)
                item.setCursor(Qt.CursorShape.PointingHandCursor)
                marked = bool(ans) and val in ans and (len(val) == 1 or ans == val)
                is_key = bool(key) and val in key
                if marked:
                    col = c_ok if st == "correct" else (c_bad if st in ("wrong", "multi") else c_mark)
                    fill = QColor(col)
                    fill.setAlpha(70)
                    item.setBrush(QBrush(fill))
                    item.setPen(QPen(col, 3))
                elif is_key and st in ("wrong", "multi", "blank"):
                    item.setBrush(Qt.BrushStyle.NoBrush)
                    item.setPen(QPen(c_ok, 2.5, Qt.PenStyle.DashLine))
                else:
                    item.setBrush(QBrush(QColor(0, 0, 0, 1)))  # clickable but invisible
                    item.setPen(QPen(Qt.PenStyle.NoPen))
                item.setVisible(self.overlay_visible)
                item.setZValue(1)
                self.scene().addItem(item)
                self._overlay.append(item)
                self._bubble_items.setdefault(lbl, []).append(item)
        for lbl, kind in flagged.items():
            rect = self.label_rect(bubbles, lbl)
            if rect is None:
                continue
            col = c_blank if kind == "blank" else c_flag
            ri = QGraphicsRectItem(rect.adjusted(-6, -5, 6, 5))
            ri.setPen(QPen(col, 3, Qt.PenStyle.DashLine if kind == "blank" else Qt.PenStyle.SolidLine))
            fill = QColor(col)
            fill.setAlpha(30)
            ri.setBrush(QBrush(fill))
            ri.setToolTip(tr("Not answered by the student") if kind == "blank" else tr("Needs a look"))
            ri.setZValue(0.5)
            ri.setVisible(self.overlay_visible)
            self.scene().addItem(ri)
            self._overlay.append(ri)
        for lbl in skipped:
            rect = self.label_rect(bubbles, lbl)
            if rect is None:
                continue
            veil = QGraphicsRectItem(rect.adjusted(-6, -4, 6, 4))
            veil.setPen(QPen(Qt.PenStyle.NoPen))
            veil.setBrush(QBrush(QColor(255, 255, 255, 175)))  # faded: not part of this exam's key
            veil.setToolTip(tr("Not in the answer key — skipped"))
            veil.setZValue(0.4)
            veil.setVisible(self.overlay_visible)
            self.scene().addItem(veil)
            self._overlay.append(veil)

    @staticmethod
    def label_rect(bubbles: dict, lbl: str):
        bl = bubbles.get(lbl)
        if not bl:
            return None
        xs = [b[0] for b in bl] + [b[0] + b[2] for b in bl]
        ys = [b[1] for b in bl] + [b[1] + b[3] for b in bl]
        return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def focus_on(self, rect: QRectF | None, zoom: bool = True):
        if self._focus is not None:
            self.scene().removeItem(self._focus)
            self._focus = None
        if rect is None or self._pix is None:
            return
        self._focus = QGraphicsRectItem(rect.adjusted(-9, -8, 9, 8))
        self._focus.setPen(QPen(theme.qc("primary"), 4))
        self._focus.setZValue(5)
        self.scene().addItem(self._focus)
        if zoom:
            area = rect.adjusted(-rect.width() * 1.2 - 120, -260, rect.width() * 1.2 + 120, 260)
            self.fitInView(area, Qt.AspectRatioMode.KeepAspectRatio)
        else:
            self.ensureVisible(rect, 80, 80)

    def set_overlay_visible(self, on: bool):
        self.overlay_visible = on
        for it in self._overlay:
            it.setVisible(on)

    # --------------------------------------------------------------- zoom
    def fit(self):
        if self._pix is not None:
            self.fitInView(self._pix, Qt.AspectRatioMode.KeepAspectRatio)

    def zoom(self, factor: float):
        self.scale(factor, factor)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
        else:
            super().wheelEvent(e)

    # ------------------------------------------------------- interaction
    def mousePressEvent(self, e):
        if self._corner_mode and e.button() == Qt.MouseButton.LeftButton and self._pix is not None:
            p = self.mapToScene(e.position().toPoint())
            self._add_corner(p)
            return
        self._press = None
        if e.button() == Qt.MouseButton.LeftButton and not self._corner_mode:
            # the bubble under the mouse, even below the blue focus frame or a problem's coloured box
            item = next((it for it in self.items(e.position().toPoint())
                         if isinstance(it, QGraphicsEllipseItem) and it.data(0) and it.isVisible()), None)
            if item is not None:
                # a bubble changes only on a real click (press + release in place): pressing on a bubble to drag
                # the page around must never change an answer
                self._press = (e.position(), item.data(0), item.data(1))
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        press, self._press = getattr(self, "_press", None), None
        super().mouseReleaseEvent(e)
        if press and e.button() == Qt.MouseButton.LeftButton and \
                (e.position() - press[0]).manhattanLength() <= QApplication.startDragDistance():
            self.bubbleClicked.emit(press[1], press[2])

    def start_corner_mode(self):
        self._corner_mode = True
        self._corners = {}
        for it in self._corner_items:
            self.scene().removeItem(it)
        self._corner_items = []
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        self.set_overlay_visible(False)
        self.fit()

    def cancel_corner_mode(self):
        self._corner_mode = False
        for it in self._corner_items:
            self.scene().removeItem(it)
        self._corner_items = []
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.viewport().unsetCursor()

    def next_corner_name(self) -> str:
        names = {"tl": tr("top-left"), "tr": tr("top-right"), "br": tr("bottom-right"), "bl": tr("bottom-left")}
        for k in CORNER_ORDER:
            if k not in self._corners:
                return names[k]
        return ""

    def _add_corner(self, p: QPointF):
        key = next((k for k in CORNER_ORDER if k not in self._corners), None)
        if key is None:
            return
        self._corners[key] = [p.x(), p.y()]
        r = 22
        mark = QGraphicsEllipseItem(p.x() - r, p.y() - r, 2 * r, 2 * r)
        mark.setPen(QPen(theme.qc("danger"), 5))
        mark.setZValue(10)
        self.scene().addItem(mark)
        t = QGraphicsSimpleTextItem(str(len(self._corners)))
        f = t.font()
        f.setPointSize(28)
        f.setBold(True)
        t.setFont(f)
        t.setBrush(QBrush(theme.qc("danger")))
        t.setPos(p.x() + r, p.y() - 2 * r)
        t.setZValue(10)
        self.scene().addItem(t)
        self._corner_items += [mark, t]
        if len(self._corners) == 4:
            corners = dict(self._corners)
            self.cancel_corner_mode()
            self.cornersPicked.emit(corners)
        else:
            self.viewport().setToolTip(tr("Click the {c} corner square", c=self.next_corner_name()))
