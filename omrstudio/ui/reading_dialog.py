"""Mark-reading sensitivity (0-100 %) for one exam, with a live preview on the sheets already scanned."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QGridLayout, QHBoxLayout, QLabel, QSlider, QSpinBox,
                               QVBoxLayout)

from ..engine.reader import reading_params
from ..i18n import tr
from . import theme
from .widgets import Card, InfoBar, button, guard, label


class ReadingDialog(QDialog):
    def __init__(self, parent, session):
        super().__init__(parent)
        self.s = session
        self.applied = None
        self.setWindowTitle(tr("Mark reading sensitivity"))
        self.setMinimumWidth(640)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(label(tr("Mark reading sensitivity"), "title"))
        v.addWidget(label(tr("Lower it if the program sees two answers or doubts where students marked only one. "
                             "Raise it if faint marks or real double answers are missed."), "subtitle", wrap=True))
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)

        row = QHBoxLayout()
        self.value = QLabel()
        self.value.setStyleSheet(f"font-size: 30pt; font-weight: 700; color: {theme.C('primary')};")
        self.value.setMinimumWidth(110)
        row.addWidget(self.value)
        col = QVBoxLayout()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(10)
        self.slider.setTickInterval(10)
        self.slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.slider.setMinimumWidth(380)
        col.addWidget(self.slider)
        ends = QHBoxLayout()
        ends.addWidget(label(tr("0% — least sensitive"), "small"))
        ends.addStretch(1)
        ends.addWidget(label(tr("100% — most sensitive"), "small"))
        col.addLayout(ends)
        row.addLayout(col, 1)
        self.spin = QSpinBox()
        self.spin.setRange(0, 100)
        self.spin.setSuffix(" %")
        row.addWidget(self.spin)
        v.addLayout(row)

        self.explain = label("", "small", wrap=True)
        v.addWidget(self.explain)

        self.preview = Card(soft=True)
        self.preview.add(label(tr("Effect on the sheets already scanned in this exam"), "h3"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)
        self.rows = {}
        for r, (key, text) in enumerate((("double", tr("Questions read as two answers")),
                                         ("flagged", tr("Questions flagged as unclear")),
                                         ("blank", tr("Unanswered questions")))):
            grid.addWidget(label(text), r, 0)
            now_l, new_l = label("", "h3"), label("", "h3")
            grid.addWidget(now_l, r, 1)
            grid.addWidget(label("→", "muted"), r, 2)
            grid.addWidget(new_l, r, 3)
            self.rows[key] = (now_l, new_l)
        grid.setColumnStretch(0, 1)
        self.preview.add(grid)
        self.changes = label("", "small", wrap=True)
        self.preview.add(self.changes)
        v.addWidget(self.preview)
        v.addWidget(label(tr("Your manual corrections are always kept. Nothing is re-scanned: the bubbles measured "
                             "when the sheets were read are judged again."), "small", wrap=True))

        btns = QHBoxLayout()
        btns.addWidget(button(tr("Reset to 50%"), "refresh", "ghost", slot=lambda: self.slider.setValue(50)))
        btns.addStretch(1)
        btns.addWidget(button(tr("Cancel"), slot=self.reject))
        self.apply_btn = button(tr("Apply to this exam"), "check", "primary", slot=self._apply)
        btns.addWidget(self.apply_btn)
        v.addLayout(btns)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._update_preview)
        self.slider.valueChanged.connect(self._changed)
        self.spin.valueChanged.connect(self.slider.setValue)
        self.has_sheets = any(sh["status"] == "ok" and not sh["is_key"] for sh in session.sheets)
        self.preview.setVisible(self.has_sheets)
        self.slider.setValue(session.reading_sensitivity)
        self._changed(session.reading_sensitivity)
        self._update_preview()

    def _changed(self, value):
        self.spin.blockSignals(True)
        self.spin.setValue(value)
        self.spin.blockSignals(False)
        self.value.setText(f"{value}%")
        p = reading_params(value)
        word = (tr("very relaxed") if value < 20 else tr("relaxed") if value < 40 else
                tr("balanced (recommended)") if value <= 60 else tr("sensitive") if value <= 80 else
                tr("very sensitive"))
        self.explain.setText(
            tr("{w}: a second mark counts as another answer only if it is at least {r}% as dark as the darkest mark "
               "in the question. Lighter marks are treated as erasures.", w=word.capitalize(), r=round(p["ratio"] * 100))
            + " " + (tr("Few marks are sent to review.") if value < 40 else
                     tr("Faint and borderline marks are sent to review.") if value > 60 else
                     tr("Only borderline marks are sent to review.")))
        if self.has_sheets:
            self._timer.start()

    @guard("Previewing the sensitivity")
    def _update_preview(self):
        if not self.has_sheets:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            pv = self.s.preview_reading(self.slider.value())
        finally:
            QApplication.restoreOverrideCursor()
        for key, (now_l, new_l) in self.rows.items():
            a, b = pv["before"][key], pv["after"][key]
            now_l.setText(str(a))
            new_l.setText(str(b))
            color = theme.C("success") if b < a else (theme.C("warning") if b > a else theme.C("text"))
            new_l.setStyleSheet(f"color: {color};")
        ch = pv["after"]["changed"]
        self.changes.setText(tr("{n} answer(s) would change on {m} sheet(s).", n=ch, m=pv["after"]["sheets_changed"])
                             if ch else tr("No answers would change."))

    @guard("Applying the sensitivity")
    def _apply(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.applied = self.s.apply_reading(self.slider.value())
        finally:
            QApplication.restoreOverrideCursor()
        self.accept()
