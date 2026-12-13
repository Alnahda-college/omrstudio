"""New / edit exam dialog."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QComboBox, QDateEdit, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QVBoxLayout)

from ..i18n import tr
from ..layouts import layout_folder
from ..settings import SETTINGS
from .widgets import InfoBar, button, guard, label


class NewExamDialog(QDialog):
    def __init__(self, mw, layout_id: int | None = None, exam: dict | None = None):
        super().__init__(mw)
        self.mw = mw
        self.exam = exam
        self.exam_id = exam["id"] if exam else None
        self.setWindowTitle(tr("Edit exam") if exam else tr("New exam"))
        self.setMinimumWidth(760)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(12)
        v.addWidget(label(tr("Edit exam") if exam else tr("Create a new exam"), "title"))
        v.addWidget(label(tr("Give it a name, choose the answer sheet and (optionally) the class list."), "subtitle"))
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)

        row = QHBoxLayout()
        row.setSpacing(18)
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.name = QLineEdit()
        self.name.setPlaceholderText(tr("e.g. Grade 9 Science – Midterm"))
        self.subject = QLineEdit()
        self.subject.setPlaceholderText(tr("Optional"))
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        self.klass = QComboBox()
        self.layout_combo = QComboBox()
        self.layout_combo.currentIndexChanged.connect(self._preview)
        self.points = QDoubleSpinBox()
        self.points.setRange(0, 1000)
        self.points.setDecimals(2)
        self.points.setValue(float(SETTINGS["default_points"] or 1))
        self.versions = QComboBox()  # several versions (models) of the exam, each with its own key
        self.versions.setToolTip(tr("Exams printed in several versions (models) with different answers. Each "
                                    "version gets its own answer key."))
        form.addRow(tr("Exam name"), self.name)
        form.addRow(tr("Subject"), self.subject)
        form.addRow(tr("Date"), self.date)
        form.addRow(tr("Class list"), self.klass)
        lay_row = QHBoxLayout()
        lay_row.addWidget(self.layout_combo, 1)
        lay_row.addWidget(button(tr("Design new…"), "design", slot=self._design))
        form.addRow(tr("Answer sheet"), lay_row)
        form.addRow(tr("Versions (models)"), self.versions)
        if not exam:
            form.addRow(tr("Points per question"), self.points)
        row.addLayout(form, 3)
        self.preview = QLabel()
        self.preview.setFixedSize(210, 297)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("border: 1px solid #c9cfda; border-radius: 6px; background: white;")
        row.addWidget(self.preview)
        v.addLayout(row)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btns.addWidget(button(tr("Cancel"), slot=self.reject))
        self.ok = button(tr("Save changes") if exam else tr("Create exam"), "check", "primary", slot=self._save)
        btns.addWidget(self.ok)
        v.addLayout(btns)
        self._fill(layout_id)

    def _fill(self, layout_id):
        db = self.mw.db
        self.klass.clear()
        self.klass.addItem(tr("— No class list —"), None)
        for c in db.classes():
            self.klass.addItem(f"{c['name']}  ({c['n_students']})", c["id"])
        self.layout_combo.blockSignals(True)
        self.layout_combo.clear()
        for lay in db.layouts():
            self.layout_combo.addItem(lay["name"], lay["id"])
        self.layout_combo.blockSignals(False)
        if self.exam:
            self.name.setText(self.exam["name"])
            self.subject.setText(self.exam.get("subject") or "")
            if self.exam.get("exam_date"):
                self.date.setDate(QDate.fromString(self.exam["exam_date"], "yyyy-MM-dd"))
            i = self.klass.findData(self.exam.get("class_id"))
            self.klass.setCurrentIndex(max(0, i))
            layout_id = self.exam.get("layout_id")
        if layout_id:
            i = self.layout_combo.findData(layout_id)
            if i >= 0:
                self.layout_combo.setCurrentIndex(i)
        self._preview()

    def _fill_versions(self, lay):
        """One version, or 2–8 versions (A, B…). A sheet with version bubbles defines its own versions."""
        keep = self.versions.currentData()
        if keep is None and self.exam:
            sc = (self.exam.get("settings") or {}).get("scoring") or {}
            keep = int(sc.get("version_count") or 2) if sc.get("use_versions") else 1
        bubbles = list(((lay or {}).get("info") or {}).get("version_values") or [])
        self.versions.blockSignals(True)
        self.versions.clear()
        self.versions.addItem(tr("One version"), 1)
        if bubbles:
            self.versions.addItem(tr("{n} versions — read from the version bubbles", n=len(bubbles)), len(bubbles))
            want = len(bubbles) if (keep or 1) > 1 else 1
        else:
            for n in range(2, 9):
                self.versions.addItem(tr("{n} versions ({a}–{b})", n=n, a="A", b="ABCDEFGH"[n - 1]), n)
            want = keep or 1
        self.versions.setCurrentIndex(max(0, self.versions.findData(want)))
        self.versions.blockSignals(False)

    def _preview(self):
        lid = self.layout_combo.currentData()
        lay = self.mw.db.layout(lid) if lid else None
        self._fill_versions(lay)
        pm = QPixmap()
        if lay:
            p = Path(layout_folder(self.mw.data_dir, lay)) / "preview.png"
            if p.exists():
                pm = QPixmap(str(p))
        if not pm.isNull():
            self.preview.setPixmap(pm.scaled(self.preview.size() * 0.97, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
        else:
            self.preview.setText(tr("No preview"))

    def _design(self):
        from .designer import SheetDesignerDialog

        dlg = SheetDesignerDialog(self.mw)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.layout_id:
            self._fill(dlg.layout_id)

    @guard("Saving the exam")
    def _save(self):
        name = self.name.text().strip()
        if not name:
            self.info_bar.show_message(tr("Please enter a name for the exam."), "warning")
            self.name.setFocus()
            return
        layout_id = self.layout_combo.currentData()
        if not layout_id:
            self.info_bar.show_message(tr("Choose an answer sheet (or design a new one)."), "warning")
            return
        db = self.mw.db
        if self.exam:
            changes = {"name": name, "subject": self.subject.text().strip(),
                       "exam_date": self.date.date().toString("yyyy-MM-dd"), "class_id": self.klass.currentData()}
            if layout_id != self.exam.get("layout_id"):
                n = db.one("SELECT COUNT(*) AS n FROM sheets WHERE exam_id = ?", (self.exam["id"],))["n"]
                if n:
                    self.info_bar.show_message(
                        tr("The answer sheet can't be changed after sheets were scanned. Duplicate the exam instead."),
                        "warning")
                    return
                changes["layout_id"] = layout_id
                lay = db.layout(layout_id)
                from ..grading import QuestionCfg

                pts = float(SETTINGS["default_points"] or 1)
                changes["questions"] = [QuestionCfg(q, pts).to_dict() for q in (lay["info"] or {}).get("questions", [])]
                changes["keys"] = {}
            session = self.mw.session(self.exam["id"])
            session.update_exam(**changes)
            if "layout_id" in changes:
                session.reload()
                session.sheetsChanged.emit()
                session.keyChanged.emit()
            n = int(self.versions.currentData() or 1)
            sc = session.scoring
            if (sc.use_versions, sc.version_count if sc.use_versions else 0) != (n > 1, n if n > 1 else 0):
                from ..grading import ScoringCfg

                sc = ScoringCfg.from_dict(sc.to_dict())
                sc.use_versions = n > 1
                if n > 1:
                    sc.version_count = n
                session.set_scoring(sc, log_it=False)
            db.log_activity("exam_edited", name + (f" · {tr('{n} versions', n=n)}" if n > 1 else ""), self.exam["id"])
        else:
            from ..examops import create_exam, default_scoring

            sc = default_scoring()
            n = int(self.versions.currentData() or 1)
            sc.use_versions = n > 1
            sc.version_count = max(2, n)
            self.exam_id = create_exam(db, name, layout_id, self.klass.currentData(), self.subject.text(),
                                       self.date.date().toString("yyyy-MM-dd"), scoring=sc, points=self.points.value())
        self.accept()
