"""Answer-sheet designer with live preview (generates the PDF and the OMRChecker template)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ..engine.layout import LayoutError, SheetSpec, build_geometry, capacity_hint
from ..i18n import tr
from ..settings import SETTINGS
from .widgets import InfoBar, ToggleSwitch, button, confirm, guard, hbox, label


class SheetDesignerDialog(QDialog):
    def __init__(self, mw, layout: dict | None = None):
        super().__init__(mw)
        self.mw = mw
        self.layout_row = layout
        self.layout_id = layout["id"] if layout else None
        self.setWindowTitle(tr("Answer sheet designer"))
        self.setMinimumSize(1080, 760)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        left = QWidget()
        left.setFixedWidth(430)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(22, 20, 14, 16)
        lv.setSpacing(10)
        lv.addWidget(label(tr("Design an answer sheet"), "title"))
        lv.addWidget(label(tr("Changes appear instantly on the right. The reading template is generated for you."),
                           "subtitle", wrap=True))
        self.info_bar = InfoBar()
        lv.addWidget(self.info_bar)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        form_host = QWidget()
        form = QFormLayout(form_host)
        form.setSpacing(9)
        form.setContentsMargins(0, 0, 8, 0)
        scroll.setWidget(form_host)
        lv.addWidget(scroll, 1)

        self.name = QLineEdit()
        self.title_edit = QLineEdit()
        self.institution = QLineEdit(SETTINGS["institution"] or "")
        self.paper = QComboBox()
        self.paper.addItem("A4", "A4")
        self.paper.addItem("Letter (US)", "Letter")
        self.lang = QComboBox()
        self.lang.addItem("English", "en")
        self.lang.addItem("العربية", "ar")
        self.rtl = ToggleSwitch(False)
        self.nq = QSpinBox()
        self.nq.setRange(1, 300)
        self.nq.setValue(50)
        self.nc = QSpinBox()
        self.nc.setRange(2, 8)
        self.nc.setValue(5)
        self.style = QComboBox()
        for text, val in ((tr("Letters  A B C D"), "letters"), (tr("Numbers  1 2 3 4"), "numbers"),
                          (tr("Arabic letters  أ ب ج د"), "arabic"), (tr("True / False"), "tf")):
            self.style.addItem(text, val)
        self.id_digits = QSpinBox()
        self.id_digits.setRange(0, 12)
        self.id_digits.setValue(8)
        self.id_digits.setSpecialValueText(tr("No student ID"))
        self.versions = QComboBox()
        self.versions.addItem(tr("No versions"), 0)
        for n in range(2, 7):
            self.versions.addItem(tr("{n} versions", n=n), n)
        self.columns = QComboBox()
        self.columns.addItem(tr("Automatic"), 0)
        for n in range(1, 7):
            self.columns.addItem(str(n), n)
        self.show_name = ToggleSwitch(True)
        self.show_class = ToggleSwitch(True)
        self.show_date = ToggleSwitch(True)
        self.instructions = QPlainTextEdit()
        self.instructions.setPlaceholderText(tr("Leave empty to use the standard marking instructions."))
        self.instructions.setFixedHeight(76)

        def section(text):
            lb = label(text, "h3")
            lb.setContentsMargins(0, 8, 0, 0)
            form.addRow(lb)

        section(tr("Sheet"))
        form.addRow(tr("Name in library"), self.name)
        form.addRow(tr("Title on sheet"), self.title_edit)
        form.addRow(tr("School / institution"), self.institution)
        form.addRow(tr("Paper size"), self.paper)
        form.addRow(tr("Sheet language"), self.lang)
        form.addRow(tr("Right-to-left order"), self.rtl)
        section(tr("Questions"))
        form.addRow(tr("Number of questions"), self.nq)
        form.addRow(tr("Choices per question"), self.nc)
        form.addRow(tr("Choice labels"), self.style)
        form.addRow(tr("Columns"), self.columns)
        self.capacity = label("", "small", wrap=True)
        form.addRow("", self.capacity)
        section(tr("Identification"))
        form.addRow(tr("Student ID digits"), self.id_digits)
        form.addRow(tr("Exam versions"), self.versions)
        form.addRow(tr("Name line"), self.show_name)
        form.addRow(tr("Class line"), self.show_class)
        form.addRow(tr("Date line"), self.show_date)
        form.addRow(tr("Instructions"), self.instructions)

        btns = QHBoxLayout()
        btns.addWidget(button(tr("Cancel"), slot=self.reject))
        btns.addStretch(1)
        btns.addWidget(button(tr("Save & print…"), "print", slot=lambda: self._save(print_after=True)))
        btns.addWidget(button(tr("Save sheet"), "check", "primary", slot=self._save))
        lv.addLayout(btns)
        root.addWidget(left)

        right = QWidget()
        right.setStyleSheet("background: #E9ECF2;")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(20, 20, 20, 20)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rv.addWidget(self.preview, 1)
        hint = label(tr("Tip: print at 100% (\"Actual size\"), not \"Fit to page\". Photocopies work too."), "small")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rv.addWidget(hint)
        root.addWidget(right, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(220)
        self._timer.timeout.connect(self._update_preview)
        for w in (self.title_edit, self.institution, self.name):
            w.textChanged.connect(self._schedule)
        self.instructions.textChanged.connect(self._schedule)
        for w in (self.paper, self.style, self.versions, self.columns):
            w.currentIndexChanged.connect(self._schedule)
        self.lang.currentIndexChanged.connect(self._lang_changed)
        for w in (self.nq, self.nc, self.id_digits):
            w.valueChanged.connect(self._schedule)
        for w in (self.rtl, self.show_name, self.show_class, self.show_date):
            w.toggled.connect(self._schedule)
        self.style.currentIndexChanged.connect(lambda _: self.nc.setEnabled(self.style.currentData() != "tf"))

        self._load(layout)
        self._initial = self._state()
        self._update_preview()

    def _state(self):
        return self.name.text().strip(), self.spec().to_dict()

    def reject(self):
        """Cancel / Esc / ✕: ask before throwing away changes to the design."""
        if self._state() != self._initial and not confirm(
                self, tr("Discard your changes?"), tr("The changes to this answer sheet design are not saved."),
                tr("Discard changes"), danger=True):
            return
        super().reject()

    def _load(self, layout):
        if layout and layout.get("spec"):
            s = SheetSpec.from_dict(layout["spec"])
            self.name.setText(layout["name"])
        else:
            s = SheetSpec(title=tr("Answer Sheet"), institution=SETTINGS["institution"] or "")
            self.name.setText(tr("My answer sheet"))
        self.title_edit.setText(s.title)
        self.institution.setText(s.institution)
        self.paper.setCurrentIndex(max(0, self.paper.findData(s.paper)))
        self.lang.blockSignals(True)
        self.lang.setCurrentIndex(max(0, self.lang.findData(s.language)))
        self.lang.blockSignals(False)
        self.rtl.setChecked(s.rtl)
        self.nq.setValue(s.num_questions)
        self.nc.setValue(s.num_choices)
        self.style.setCurrentIndex(max(0, self.style.findData(s.choice_style)))
        self.id_digits.setValue(s.id_digits)
        self.versions.setCurrentIndex(max(0, self.versions.findData(s.versions)))
        self.columns.setCurrentIndex(max(0, self.columns.findData(s.columns)))
        self.show_name.setChecked(s.show_name)
        self.show_class.setChecked(s.show_class)
        self.show_date.setChecked(s.show_date)
        self.instructions.setPlainText(s.instructions)

    def _lang_changed(self):
        ar = self.lang.currentData() == "ar"
        self.rtl.setChecked(ar)
        if ar and self.style.currentData() == "letters":
            self.style.setCurrentIndex(self.style.findData("arabic"))
        if not ar and self.style.currentData() == "arabic":
            self.style.setCurrentIndex(self.style.findData("letters"))
        self._schedule()

    def spec(self) -> SheetSpec:
        return SheetSpec(
            title=self.title_edit.text().strip() or tr("Answer Sheet"), institution=self.institution.text().strip(),
            paper=self.paper.currentData(), num_questions=self.nq.value(), num_choices=self.nc.value(),
            choice_style=self.style.currentData(), id_digits=self.id_digits.value(),
            versions=int(self.versions.currentData() or 0), show_name=self.show_name.isChecked(),
            show_class=self.show_class.isChecked(), show_date=self.show_date.isChecked(),
            instructions=self.instructions.toPlainText().strip(), language=self.lang.currentData(),
            rtl=self.rtl.isChecked(), columns=int(self.columns.currentData() or 0))

    def _schedule(self, *_):
        self._timer.start()

    def _update_preview(self):
        from ..engine.render import render_image

        spec = self.spec()
        try:
            g = build_geometry(spec)
        except LayoutError:
            cap = capacity_hint(spec)
            self.info_bar.show_message(
                tr("{n} questions don't fit on one page with these options. Maximum is {m}. "
                   "Reduce choices, ID digits or versions, or use fewer questions.", n=spec.num_questions, m=cap),
                "warning")
            self.capacity.setText("")
            return
        self.info_bar.hide()
        self.capacity.setText(tr("{c} columns × {r} rows", c=g.columns, r=g.rows_per_column))
        img = render_image(g, dpi=110, grayscale=False)
        pm = QPixmap.fromImage(img)
        avail = self.preview.size()
        if avail.width() < 50:
            avail = self.preview.sizeHint()
        self.preview.setPixmap(pm.scaled(max(200, avail.width() - 10), max(280, avail.height() - 10),
                                         Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._schedule()

    @guard("Saving the answer sheet")
    def _save(self, print_after: bool = False):
        from ..layouts import create_designed, layout_in_use, update_designed

        spec = self.spec()
        build_geometry(spec)  # raises LayoutError with a readable message if it does not fit
        name = self.name.text().strip() or spec.title
        db, data_dir = self.mw.db, self.mw.data_dir
        if self.layout_id and layout_in_use(db, self.layout_id):
            self.layout_id = create_designed(db, data_dir, tr("{n} (edited)", n=name), spec)
            self.mw.toast.show_text(tr("The original sheet is used by scanned exams, so a new copy was saved."), "info", 5000)
            db.log_activity("layout_created", name)
        elif self.layout_id:
            update_designed(db, data_dir, self.layout_id, name, spec)
            db.log_activity("layout_edited", name)
        else:
            self.layout_id = create_designed(db, data_dir, name, spec)
            db.log_activity("layout_created", name)
        if spec.institution and not SETTINGS["institution"]:
            SETTINGS.set("institution", spec.institution)
        self.accept()
        if print_after:
            from .layouts_page import PrintSheetsDialog

            PrintSheetsDialog(self.mw, db.layout(self.layout_id)).exec()
