"""Reusable widgets: cards, headers, inline message bars, toasts, drop zones, toggles, stat tiles..."""
from __future__ import annotations

import functools
import logging
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QPoint, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer,
                            Signal, Property)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QFileDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QLayout, QLineEdit, QMessageBox, QPushButton, QSizePolicy, QToolButton, QVBoxLayout,
                               QWidget, QWidgetItem)

from ..engine.loader import SUPPORTED_EXTS
from ..i18n import is_rtl, tr
from . import theme
from .icons import icon

log = logging.getLogger(__name__)


def amp(text: str) -> str:
    """Show a literal '&' on buttons/menus (Qt treats a single '&' as a keyboard-shortcut marker)."""
    return (text or "").replace("&", "&&")


def label(text: str = "", role: str | None = None, wrap: bool = False, selectable: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    if selectable:
        lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lb


def button(text: str = "", icon_name: str | None = None, kind: str | None = None, tip: str | None = None,
           slot=None) -> QPushButton:
    b = QPushButton(amp(text))
    if kind:
        b.setProperty("kind", kind)
    if icon_name:
        color = theme.C("on_primary") if kind == "primary" else (theme.C("danger") if kind == "danger" else None)
        b.setIcon(icon(icon_name, color))
        b.setIconSize(QSize(17, 17))
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


class SplitButton(QWidget):
    """A primary action with a small ▾ part next to it for related choices (like Office's split buttons)."""

    def __init__(self, text: str, icon_name: str, kind: str = "primary", tip: str = "", slot=None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.main = button(text, icon_name, kind, tip, slot)
        self.main.setProperty("split", "main")
        self.arrow = QPushButton()
        self.arrow.setProperty("kind", kind)
        self.arrow.setProperty("split", "arrow")
        self.arrow.setIcon(icon("chevron_down", theme.C("on_primary") if kind == "primary" else None))
        self.arrow.setIconSize(QSize(16, 16))
        self.arrow.setCursor(Qt.CursorShape.PointingHandCursor)
        self.arrow.setToolTip(tr("More options"))
        from PySide6.QtWidgets import QMenu

        self.menu = QMenu(self.arrow)
        self.arrow.setMenu(self.menu)
        lay.addWidget(self.main)
        lay.addWidget(self.arrow)

    def add_action(self, icon_name: str, text: str, slot):
        return self.menu.addAction(icon(icon_name), amp(text), slot)


class Segmented(QWidget):
    """Two or more mutually exclusive choices shown side by side (a segmented switch)."""

    changed = Signal(str)

    def __init__(self, options: list, value: str | None = None, parent=None):
        """options: [(value, text, icon_name, tooltip)]"""
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._buttons = {}
        for i, (val, text, ic, tip) in enumerate(options):
            b = QPushButton(amp(text))
            b.setCheckable(True)
            b.setProperty("seg", "true")
            b.setProperty("pos", "first" if i == 0 else ("last" if i == len(options) - 1 else "mid"))
            if ic:
                b.setIcon(icon(ic))
                b.setIconSize(QSize(16, 16))
            if tip:
                b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=val: self.set_value(v, emit=True))
            lay.addWidget(b)
            self._buttons[val] = b
        self._value = None
        self.set_value(value if value in self._buttons else options[0][0])

    def value(self) -> str:
        return self._value

    def set_value(self, value: str, emit: bool = False):
        if value not in self._buttons:
            return
        changed = value != self._value
        self._value = value
        for v, b in self._buttons.items():
            b.setChecked(v == value)
        if emit and changed:
            self.changed.emit(value)


ISSUE_LOOK = {  # problem kind -> (icon, colour token or settings colour key)
    "error": ("error", "danger"), "layout": ("error", "danger"),
    "id_blank": ("id_card", "flag"), "id_partial": ("id_card", "flag"),
    "id_multi": ("id_card", "flag"), "id_unknown": ("id_card", "flag"), "id_duplicate": ("id_card", "flag"),
    "version": ("version", "flag"), "multi": ("multi", "flag"), "uncertain": ("unclear", "flag"),
    "blank": ("blank", "blank"),
}


def issue_color(kind: str) -> str:
    from ..settings import SETTINGS

    tone = ISSUE_LOOK.get(kind, ("flag", "flag"))[1]
    if tone == "flag":
        return SETTINGS["color_flag"]
    if tone == "blank":
        return SETTINGS["color_blank"]
    return theme.C(tone)


def issue_icon(kind: str):
    return icon(ISSUE_LOOK.get(kind, ("flag", "flag"))[0], issue_color(kind))


def issue_summary(counts) -> str:
    """'ID problem · 2 double answer(s) · 3 not answered' from {kind: count} (most urgent first)."""
    if counts.get("error"):
        return tr("Not readable")
    n_id = sum(n for k, n in counts.items() if k.startswith("id_"))
    parts = []
    if counts.get("layout"):
        parts.append(tr("printed differently from the answer sheet"))
    if n_id:
        parts.append(tr("ID problem"))
    if counts.get("version"):
        parts.append(tr("version not set"))
    if counts.get("multi"):
        parts.append(tr("{n} double answer(s)", n=counts["multi"]))
    if counts.get("uncertain"):
        parts.append(tr("{n} unclear", n=counts["uncertain"]))
    if counts.get("blank"):
        parts.append(tr("{n} not answered", n=counts["blank"]))
    return " · ".join(parts)


def tool_button(icon_name: str, tip: str, slot=None, checkable: bool = False) -> QToolButton:
    b = QToolButton()
    b.setIcon(icon(icon_name))
    b.setIconSize(QSize(18, 18))
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


def hbox(*items, spacing: int = 8, margins=(0, 0, 0, 0), stretch_at: int | None = None) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for i, it in enumerate(items):
        if stretch_at == i:
            lay.addStretch(1)
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, QLayout):
            lay.addLayout(it)
        else:
            lay.addWidget(it)
    return lay


def vbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QVBoxLayout:
    lay = QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, QLayout):
            lay.addLayout(it)
        else:
            lay.addWidget(it)
    return lay


class Card(QFrame):
    def __init__(self, parent=None, soft: bool = False, margins=(18, 16, 18, 16), spacing: int = 10):
        super().__init__(parent)
        self.setProperty("card", "soft" if soft else "true")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(spacing)

    def add(self, w):
        if isinstance(w, QLayout):
            self.lay.addLayout(w)
        else:
            self.lay.addWidget(w)
        return w


def separator() -> QFrame:
    f = QFrame()
    f.setProperty("sep", "true")
    return f


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = label(title, "title")
        self.subtitle = label(subtitle, "subtitle", wrap=True)
        col.addWidget(self.title)
        if subtitle:
            col.addWidget(self.subtitle)
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)

    def add_action(self, w):
        self.actions.addWidget(w)
        return w


class InfoBar(QFrame):
    """Inline, friendly message (info / success / warning / error) with optional action."""

    KINDS = {"info": ("info", "primary", "info_soft"), "success": ("ok", "success", "success_soft"),
             "warning": ("warn", "warning", "warning_soft"), "error": ("error", "danger", "danger_soft")}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 8, 9)
        lay.setSpacing(10)
        self.ic = QLabel()
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.action = QPushButton()
        self.action.setProperty("kind", "ghost")
        self.action.setVisible(False)
        self.close_btn = tool_button("close", tr("Dismiss"), self.hide)
        lay.addWidget(self.ic, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.action)
        lay.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._action_slot = None
        self.action.clicked.connect(self._run_action)

    def show_message(self, text: str, kind: str = "info", action_text: str | None = None, action=None,
                     timeout_ms: int | None = None):
        ic, fg, bg = self.KINDS.get(kind, self.KINDS["info"])
        self.setStyleSheet(f"InfoBar {{ background: {theme.C(bg)}; border: 1px solid {theme.C(fg)}40; "
                           f"border-radius: 9px; }} QLabel {{ color: {theme.C('text')}; }}")
        self.ic.setPixmap(icon(ic, theme.C(fg)).pixmap(18, 18))
        self.text.setText(text)
        self._action_slot = action
        self.action.setVisible(bool(action_text))
        if action_text:
            self.action.setText(action_text)
        self.setVisible(True)
        if timeout_ms:
            self._timer.start(timeout_ms)
        else:
            self._timer.stop()

    def _run_action(self):
        if self._action_slot:
            self._action_slot()
        self.hide()


class SaveBar(QFrame):
    """Contextual save bar: shown while a screen holds edits that are not saved yet (Discard · Save).

    Important edits (answer keys, points, scoring, students' answers, class lists) wait here until the user
    presses Save, so a slip of the mouse never changes anything by itself."""

    def __init__(self, on_save, on_discard, save_text: str | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("SaveBar")
        self.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 10, 8)
        lay.setSpacing(10)
        self.ic = QLabel()
        self.ic.setPixmap(icon("edit", theme.C("primary")).pixmap(20, 20))
        lay.addWidget(self.ic, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = label(tr("Unsaved changes"), "h3")
        self.text = label("", "small", wrap=True)
        col.addWidget(self.title)
        col.addWidget(self.text)
        lay.addLayout(col, 1)
        self.discard_btn = button(tr("Discard"), "undo", None,
                                  tr("Throw these changes away and go back to what is saved"), on_discard)
        self.save_btn = button(save_text or tr("Save changes"), "check", "primary", tr("Save (Ctrl+S)"), on_save)
        lay.addWidget(self.discard_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def show_changes(self, text: str):
        """Show the bar with what is pending, or hide it when ``text`` is empty."""
        self.text.setText(text)
        self.text.setToolTip(text)
        self.setVisible(bool(text))


def ask_save(parent, what: str, title: str | None = None) -> str:
    """'Save your changes?' with Save / Discard / Cancel. Returns "save", "discard" or "cancel"."""
    title = title or tr("Save your changes?")
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(f"<b>{title}</b>")
    box.setInformativeText(what)
    save = box.addButton(tr("Save"), QMessageBox.ButtonRole.AcceptRole)
    save.setProperty("kind", "primary")
    discard = box.addButton(tr("Discard"), QMessageBox.ButtonRole.DestructiveRole)
    discard.setProperty("kind", "danger")
    cancel = box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(save)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    return "save" if clicked is save else ("discard" if clicked is discard else "cancel")


def resolve_unsaved(owner, what: str, save, discard, title: str | None = None) -> bool:
    """Before leaving a screen with unsaved edits (or running a command that needs the saved state): ask
    Save / Discard / Cancel — or simply save when edits are saved automatically. False = stay (Cancel)."""
    from ..settings import SETTINGS

    if not what:
        return True
    if SETTINGS["autosave_edits"]:
        return bool(save())
    choice = ask_save(owner, what, title)
    if choice == "save":
        return bool(save())  # False/None (e.g. a failed save shown inline): stay with the edits
    if choice == "discard":
        discard()
        return True
    return False


class Toast(QLabel):
    """Small transient notification shown at the bottom of a window."""

    BOTTOM = 84  # above the action / save bars at the bottom of a screen, never over their buttons

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setVisible(False)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # clicks go to what is underneath
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(350)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)

    def show_text(self, text: str, kind: str = "info", ms: int = 3200):
        fg = {"success": "success", "error": "danger", "warning": "warning"}.get(kind, "primary")
        self.setStyleSheet(f"QLabel {{ background: {theme.C('text')}; color: {theme.C('surface')}; "
                           f"border-radius: 10px; padding: 10px 18px; font-weight: 600; "
                           f"border-{'right' if is_rtl() else 'left'}: 5px solid {theme.C(fg)}; }}")
        self.setText(text)
        self.adjustSize()
        w = min(self.parent().width() - 80, max(260, self.sizeHint().width()))
        self.setFixedWidth(w)
        self.adjustSize()
        p = self.parent()
        self.move((p.width() - self.width()) // 2, p.height() - self.height() - self.BOTTOM)
        self.raise_()
        self.setVisible(True)
        self._anim.stop()
        self._fx.setOpacity(1.0)
        self._timer.start(ms)

    def _fade_out(self):
        self._anim.stop()
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.finished.connect(lambda: self.setVisible(False))
        self._anim.start()


class DropZone(QFrame):
    """Dashed drop target for scans/PDFs; also opens a file picker on click."""

    filesDropped = Signal(list)

    def __init__(self, title: str, hint: str = "", icon_name: str = "drop", compact: bool = False, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14 if compact else 26, 20, 14 if compact else 26)
        lay.setSpacing(6)
        self.ic = QLabel()
        self.ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ic.setPixmap(icon(icon_name, theme.C("primary")).pixmap(30 if compact else 44, 30 if compact else 44))
        self.title = label(title, "h3")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint = label(hint, "small", wrap=True)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.ic)
        lay.addWidget(self.title)
        if hint:
            lay.addWidget(self.hint)
        self._style()

    def _style(self):
        border = theme.C("primary") if self._hover else theme.C("border2")
        bg = theme.C("primary_soft") if self._hover else theme.C("surface")
        self.setStyleSheet(f"DropZone {{ border: 2px dashed {border}; border-radius: 14px; background: {bg}; }}")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hover = True
            self._style()

    def dragLeaveEvent(self, e):
        self._hover = False
        self._style()

    def dropEvent(self, e):
        self._hover = False
        self._style()
        files = collect_files([u.toLocalFile() for u in e.mimeData().urls()])
        if files:
            self.filesDropped.emit(files)
        e.acceptProposedAction()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            files = pick_scan_files(self)
            if files:
                self.filesDropped.emit(files)


def collect_files(paths: list) -> list:
    out = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            out.extend(sorted(str(f) for f in p.rglob("*") if f.suffix.lower() in SUPPORTED_EXTS))
        elif p.suffix.lower() in SUPPORTED_EXTS:
            out.append(str(p))
    return out


def pick_scan_files(parent) -> list:
    exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTS))
    files, _ = QFileDialog.getOpenFileNames(parent, tr("Choose scanned sheets"), "",
                                            f"{tr('Scans and PDFs')} ({exts});;{tr('All files')} (*.*)")
    return files


class ToggleSwitch(QAbstractButton):
    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 1.0 if checked else 0.0
        # animate our own "knob" property: animating "pos" would move the widget itself to (0, 0)
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def sizeHint(self):
        return QSize(40, 22)

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _get_pos(self):
        return self._pos

    def _set_pos(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get_pos, _set_pos)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, 38, 20)
        on = theme.qc("primary")
        off = theme.qc("border2")
        bg = QColor(int(off.red() + (on.red() - off.red()) * self._pos),
                    int(off.green() + (on.green() - off.green()) * self._pos),
                    int(off.blue() + (on.blue() - off.blue()) * self._pos))
        if not self.isEnabled():
            bg.setAlpha(110)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 10, 10)
        x = 3 + self._pos * 18
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            x = 3 + (1 - self._pos) * 18
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(x, 3, 16, 16))


class StatTile(QFrame):
    def __init__(self, caption: str, value: str = "—", sub: str = "", icon_name: str | None = None,
                 color: str = "primary", parent=None):
        super().__init__(parent)
        self.setProperty("card", "true")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)
        if icon_name:
            ic = QLabel()
            ic.setFixedSize(38, 38)
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic.setStyleSheet(f"background: {theme.C(color + '_soft') if color != 'primary' else theme.C('primary_soft')};"
                             f" border-radius: 10px;")
            ic.setPixmap(icon(icon_name, theme.C(color)).pixmap(20, 20))
            lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.caption = label(caption.upper(), "statlabel")
        self.value = label(value, "stat")
        self.sub = label(sub, "small")
        col.addWidget(self.caption)
        col.addWidget(self.value)
        col.addWidget(self.sub)
        self.sub.setVisible(bool(sub))
        lay.addLayout(col, 1)

    def set(self, value: str, sub: str | None = None):
        self.value.setText(value)
        if sub is not None:
            self.sub.setText(sub)
            self.sub.setVisible(bool(sub))


class Pill(QLabel):
    COLORS = {"ok": ("success", "success_soft"), "warn": ("warning", "warning_soft"),
              "error": ("danger", "danger_soft"), "info": ("primary", "primary_soft"),
              "muted": ("text2", "surface2")}

    def __init__(self, text: str = "", kind: str = "info", parent=None):
        super().__init__(text, parent)
        self.set_kind(kind)

    def set_kind(self, kind: str):
        fg, bg = self.COLORS.get(kind, self.COLORS["info"])
        self.setStyleSheet(f"QLabel {{ color: {theme.C(fg)}; background: {theme.C(bg)}; border-radius: 10px; "
                           f"padding: 2px 9px; font-size: 8.5pt; font-weight: 700; }}")


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, text: str = "", action_text: str | None = None,
                 action=None, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 30, 20, 30)
        lay.setSpacing(8)
        lay.addStretch(1)
        ic = QLabel()
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setPixmap(icon(icon_name, theme.C("text3")).pixmap(56, 56))
        t = label(title, "h2")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d = label(text, "subtitle", wrap=True)
        d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d.setMaximumWidth(520)
        lay.addWidget(ic)
        lay.addWidget(t)
        lay.addWidget(d, 0, Qt.AlignmentFlag.AlignHCenter)
        self.button = None
        if action_text:
            self.button = button(action_text, "add", "primary", slot=action)
            lay.addSpacing(6)
            lay.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(2)


class SearchBox(QLineEdit):
    def __init__(self, placeholder: str = "", parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder or tr("Search…"))
        self.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(220)


class FlowLayout(QLayout):
    """Wrapping layout for card grids."""

    def __init__(self, parent=None, spacing: int = 14):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()  # re-run the layout: without this, cards added later all stay at (0, 0) on top of each other

    def addWidget(self, w):
        self.addChildWidget(w)
        self.addItem(QWidgetItem(w))

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        if not 0 <= i < len(self._items):
            return None
        item = self._items.pop(i)
        self.invalidate()
        return item

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def clear(self):
        while self._items:
            it = self._items.pop()
            if it.widget():
                it.widget().hide()  # gone at once, not only when the deferred delete runs
                it.widget().deleteLater()
        self.invalidate()

    def _do_layout(self, rect, test):
        x, y, line_h = rect.x(), rect.y(), 0
        rtl = self.parentWidget() is not None and self.parentWidget().layoutDirection() == Qt.LayoutDirection.RightToLeft
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() + 1 and line_h > 0:
                x = rect.x()
                y += line_h + self._spacing
                line_h = 0
            if not test:
                gx = rect.right() - (x - rect.x()) - hint.width() + 1 if rtl else x
                it.setGeometry(QRect(QPoint(gx, y), hint))
            x += hint.width() + self._spacing
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


def confirm(parent, title: str, text: str, ok_text: str | None = None, danger: bool = False) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(f"<b>{title}</b>")
    box.setInformativeText(text)
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    ok = box.addButton(ok_text or tr("OK"), QMessageBox.ButtonRole.AcceptRole)
    if danger:
        ok.setProperty("kind", "danger")
    else:
        ok.setProperty("kind", "primary")
    box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(ok)
    box.exec()
    return box.clickedButton() is ok


def find_info_bar(w: QWidget | None):
    while w is not None:
        bar = getattr(w, "info_bar", None)
        if isinstance(bar, InfoBar):
            return bar
        w = w.parentWidget()
    return None


def show_error(widget: QWidget | None, message: str):
    """Friendly inline error: the nearest InfoBar, else a toast, else a small dialog."""
    bar = find_info_bar(widget)
    if bar is not None:
        bar.show_message(message, "error")
        return
    win = widget.window() if widget is not None else None
    toast = getattr(win, "toast", None)
    if toast is not None:
        toast.show_text(message, "error", 5000)
        return
    QMessageBox.warning(widget, tr("Something went wrong"), message)


def guard(what: str = ""):
    """Decorator for slots: log unexpected errors and show a friendly inline message instead of crashing."""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            try:
                return fn(self, *args, **kwargs)
            except Exception as e:
                log.exception("Error in %s", fn.__qualname__)
                prefix = tr(what) + ": " if what else ""
                show_error(self if isinstance(self, QWidget) else None, prefix + friendly(e))
                return None

        return wrapper

    return deco


def friendly(e: Exception) -> str:
    if isinstance(e, PermissionError):
        return tr("The file is open in another program or you don't have permission. Close it and try again.")
    if isinstance(e, FileNotFoundError):
        return tr("A file could not be found. It may have been moved or deleted.")
    if isinstance(e, MemoryError):
        return tr("Not enough memory to finish this operation.")
    msg = str(e).strip()
    return tr(msg) if msg else tr("An unexpected problem occurred. Details were saved to the log file.")


def set_expanding(w: QWidget):
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    return w


def pen(color: str, width: float = 1.0) -> QPen:
    return QPen(QColor(color), width)
