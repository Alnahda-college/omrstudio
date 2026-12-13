"""Answer-sheet library: designed sheets, imported OMRChecker templates and custom forms."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from ..layouts import duplicate, layout_folder, layout_in_use
from ..paths import safe_filename
from ..settings import SETTINGS
from .icons import icon
from .widgets import (Card, FlowLayout, InfoBar, PageHeader, Pill, button, confirm, guard, label, tool_button)

PAPER_NAMES = {"A4": "A4 (210 × 297 mm)", "Letter": "Letter (8.5 × 11 in)"}
PAPER_TIPS = {  # what to choose in the printer window (its paper list is long and easy to get wrong)
    "A4": "This sheet is A4 (210 × 297 mm). In the printer window choose the paper size “A4 210 x 297 mm” — not "
          "“A4 Plus”, Letter or Legal — and print at 100% scale (“Actual size”). Plain white paper and photocopies "
          "are fine.",
    "Letter": "This sheet is Letter (8.5 × 11 in). In the printer window choose the paper size “Letter 8.5 x 11 "
              "inches” and print at 100% scale (“Actual size”). Plain white paper and photocopies are fine.",
}


def describe_layout(lay: dict) -> str:
    info = lay.get("info") or {}
    spec = lay.get("spec") or {}
    parts = [tr("{n} questions", n=len(info.get("questions") or []))]
    if info.get("choice_labels"):
        labels = info["choice_labels"]
        parts.append(f"⁨{labels[0]}–{labels[-1]}⁩")  # isolate: Arabic letters inside English text
    if info.get("id_digits"):
        parts.append(tr("{n}-digit ID", n=info["id_digits"]))
    if info.get("version_values"):
        parts.append(tr("{n} versions", n=len(info["version_values"])))
    if spec.get("paper"):
        parts.append(spec["paper"])
    return " · ".join(parts)


class LayoutCard(QFrame):
    def __init__(self, page, lay: dict):
        super().__init__()
        self.page, self.lay = page, lay
        self.setObjectName("ExamCard")
        self.setProperty("card", "true")
        self.setFixedSize(246, 372)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 12, 12, 10)
        v.setSpacing(6)
        thumb = QLabel()
        thumb.setFixedSize(220, 236)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setStyleSheet("background: #ffffff; border: 1px solid #dfe3ea; border-radius: 6px;")
        p = layout_folder(page.mw.data_dir, lay) / "preview.png"
        if p.exists():
            thumb.setPixmap(QPixmap(str(p)).scaled(214, 230, Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation))
        else:
            thumb.setPixmap(icon("template").pixmap(64, 64))
        v.addWidget(thumb)
        name = label(lay["name"], "h3")
        name.setToolTip(lay["name"])
        v.addWidget(name)
        v.addWidget(label(describe_layout(lay), "small", wrap=True))
        kind = {"designed": (tr("Designed"), "info"), "omrchecker": (tr("OMRChecker template"), "muted"),
                "custom": (tr("Custom form"), "muted")}.get(lay["kind"], (lay["kind"], "muted"))
        row = QHBoxLayout()
        row.addWidget(Pill(kind[0], kind[1]))
        row.addStretch(1)
        if lay["kind"] == "designed":
            row.addWidget(tool_button("print", tr("Print / save PDF"), lambda: page.print_layout(lay)))
            row.addWidget(tool_button("edit", tr("Edit design"), lambda: page.edit_layout(lay)))
        elif lay["kind"] == "custom":
            row.addWidget(tool_button("edit", tr("Edit template"), lambda: page.edit_custom(lay)))
        more = tool_button("more", tr("More"))
        more.clicked.connect(lambda: page.layout_menu(lay, more))
        row.addWidget(more)
        v.addLayout(row)

    def mouseDoubleClickEvent(self, e):
        if self.lay["kind"] == "designed":
            self.page.edit_layout(self.lay)


class LayoutsPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 26, 32, 10)
        outer.setSpacing(12)
        header = PageHeader(tr("Answer sheets"),
                            tr("Design printable bubble sheets, or bring your own form. Each sheet can be reused "
                               "by many exams."))
        header.add_action(button(tr("Import OMRChecker template…"), "import", slot=self.import_omrchecker))
        header.add_action(button(tr("Use my own form…"), "template", slot=self.new_custom))
        header.add_action(button(tr("Design new sheet"), "design", "primary", slot=self.design_new))
        outer.addWidget(header)
        self.info_bar = InfoBar()
        outer.addWidget(self.info_bar)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("Content")
        self.flow = FlowLayout(host)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

    def refresh(self):
        self.flow.clear()
        for lay in self.mw.db.layouts():
            self.flow.addWidget(LayoutCard(self, lay))

    def design_new(self):
        from .designer import SheetDesignerDialog

        dlg = SheetDesignerDialog(self.mw)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.refresh()
            self.mw.toast.show_text(tr("Answer sheet saved."), "success")

    def edit_layout(self, lay):
        from .designer import SheetDesignerDialog

        dlg = SheetDesignerDialog(self.mw, self.mw.db.layout(lay["id"]))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._invalidate_sessions(lay["id"])
            self.refresh()
            self.mw.toast.show_text(tr("Answer sheet saved."), "success")

    def _invalidate_sessions(self, layout_id):
        for eid, s in list(self.mw.sessions.items()):
            if s.exam.get("layout_id") == layout_id:
                s.reload()

    def print_layout(self, lay):
        PrintSheetsDialog(self.mw, lay).exec()

    def new_custom(self):
        from .template_editor import TemplateEditorDialog

        dlg = TemplateEditorDialog(self.mw)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.refresh()

    def edit_custom(self, lay):
        from .template_editor import TemplateEditorDialog

        used = layout_in_use(self.mw.db, lay["id"])
        if used and not confirm(self, tr("This form already has {n} scanned sheet(s)", n=used),
                                tr("You can still fix where the bubbles are. Afterwards the sheets can be re-read from "
                                   "their saved scans (your manual corrections are kept)."), tr("Edit form")):
            return
        dlg = TemplateEditorDialog(self.mw, self.mw.db.layout(lay["id"]))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._invalidate_sessions(lay["id"])
            self.refresh()
            if used:
                self._offer_reread(lay["id"])

    def _offer_reread(self, layout_id):
        exams = self.mw.db.q("SELECT DISTINCT e.id, e.name FROM exams e JOIN sheets s ON s.exam_id = e.id "
                             "WHERE e.layout_id = ?", (layout_id,))
        if not exams or not confirm(self, tr("Re-read the scanned sheets now?"),
                                    tr("The form changed. Re-read the sheets of: {e}? Manual corrections are kept.",
                                       e=", ".join(x["name"] for x in exams)), tr("Re-read now")):
            return
        n = sum(self.mw.reread_all(x["id"], quiet=True) for x in exams)
        self.mw.toast.show_text(tr("Re-reading {n} sheet(s)…", n=n))

    def layout_menu(self, lay, anchor):
        m = QMenu(self)
        m.addAction(icon("duplicate"), tr("Duplicate"), lambda: self._duplicate(lay))
        m.addAction(icon("edit"), tr("Rename"), lambda: self._rename(lay))
        m.addAction(icon("folder_open"), tr("Open template folder"),
                    lambda: os.startfile(str(layout_folder(self.mw.data_dir, lay))))
        m.addSeparator()
        m.addAction(icon("delete", "#D23B3B"), tr("Delete"), lambda: self._delete(lay))
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    @guard("Duplicating the sheet")
    def _duplicate(self, lay):
        duplicate(self.mw.db, self.mw.data_dir, lay["id"], tr("{n} (copy)", n=lay["name"]))
        self.mw.db.log_activity("layout_duplicated", lay["name"])
        self.refresh()

    def _rename(self, lay):
        name, ok = QInputDialog.getText(self, tr("Rename"), tr("New name:"), text=lay["name"])
        if ok and name.strip():
            self.mw.db.update("layouts", lay["id"], {"name": name.strip()})
            self.mw.db.log_activity("layout_renamed", f"{lay['name']} → {name.strip()}")
            self.refresh()

    def _delete(self, lay):
        used = self.mw.db.one("SELECT COUNT(*) AS n FROM exams WHERE layout_id = ?", (lay["id"],))["n"]
        if used:
            self.info_bar.show_message(tr("“{n}” is used by {k} exam(s), so it can't be deleted. Archive or delete "
                                          "those exams first.", n=lay["name"], k=used), "warning")
            return
        if SETTINGS["confirm_deletes"] and not confirm(self, tr("Delete “{n}”?", n=lay["name"]),
                                                       tr("The sheet design will be removed from the library."),
                                                       tr("Delete"), danger=True):
            return
        self.mw.db.update("layouts", lay["id"], {"archived": 1})
        self.mw.db.log_activity("layout_deleted", lay["name"])
        self.refresh()

    @guard("Importing the template")
    def import_omrchecker(self):
        folder = QFileDialog.getExistingDirectory(self, tr("Choose the folder that contains template.json"))
        if not folder:
            return
        dlg = ImportTemplateDialog(self.mw, Path(folder))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.refresh()
            self.mw.toast.show_text(tr("Template imported."), "success")


class PrintSheetsDialog(QDialog):
    """Blank copies or personalised sheets (name + pre-filled ID) for a class."""

    def __init__(self, mw, lay: dict):
        super().__init__(mw)
        self.mw, self.lay = mw, lay
        self.setWindowTitle(tr("Print answer sheets"))
        self.setMinimumWidth(480)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(12)
        v.addWidget(label(tr("Print answer sheets"), "h2"))
        v.addWidget(label(lay["name"], "subtitle"))
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem(tr("Blank sheets"), "blank")
        for c in mw.db.classes():
            if c["n_students"]:
                self.mode.addItem(tr("Personalised for {c} ({n} students)", c=c["name"], n=c["n_students"]), c["id"])
        self.copies = QSpinBox()
        self.copies.setRange(1, 1000)
        self.copies.setValue(30)
        self.mode.currentIndexChanged.connect(lambda _: self.copies.setEnabled(self.mode.currentData() == "blank"))
        form.addRow(tr("What to print"), self.mode)
        form.addRow(tr("Copies"), self.copies)
        v.addLayout(form)
        v.addWidget(label(tr("Personalised sheets print each student's name and pre-fill their ID bubbles, "
                             "so nobody mis-bubbles their ID."), "small", wrap=True))
        paper = (lay.get("spec") or {}).get("paper") or "A4"
        tip = Card(soft=True, margins=(12, 10, 12, 10))
        tip.add(label(tr(PAPER_TIPS.get(paper, PAPER_TIPS["A4"])), "small", wrap=True))
        v.addWidget(tip)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        row.addWidget(button(tr("Create PDF"), "pdf", "primary", slot=self._make))
        v.addLayout(row)

    @guard("Creating the PDF")
    def _make(self):
        from ..engine.layout import SheetSpec, build_geometry
        from ..engine.render import export_pdf

        spec = SheetSpec.from_dict(self.lay["spec"])
        g = build_geometry(spec)
        people = None
        suffix = "blank"
        if self.mode.currentData() != "blank":
            cid = self.mode.currentData()
            klass = self.mw.db.one("SELECT name FROM classes WHERE id = ?", (cid,))
            people = [{"name": s["name"], "class": klass["name"] if klass else "", "code": s["code"]}
                      for s in self.mw.db.students(cid)]
            too_long = [p for p in people if len("".join(ch for ch in str(p["code"]) if ch.isdigit())) > spec.id_digits]
            if too_long:
                self.info_bar.show_message(tr("{n} student ID(s) have more digits than the sheet ({d}). Their ID "
                                              "bubbles are left empty.", n=len(too_long), d=spec.id_digits), "warning")
            suffix = safe_filename(klass["name"] if klass else "class")
        default = str(Path(SETTINGS.data_dir()) / "Exports" / f"{safe_filename(self.lay['name'])} - {suffix}.pdf")
        Path(default).parent.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self, tr("Save PDF"), default, "PDF (*.pdf)")
        if not path:
            return
        n = export_pdf(path, g, people, self.copies.value(), title=self.lay["name"])
        self.mw.db.log_activity("sheets_printed", tr("{n} page(s): {f}", n=n, f=Path(path).name))
        self.accept()
        self.mw.toast.show_text(tr("PDF with {n} page(s) created.", n=n), "success")
        try:
            os.startfile(path)
        except OSError:
            pass


class ImportTemplateDialog(QDialog):
    """Import an existing OMRChecker template folder and tell OMR Studio which fields mean what."""

    def __init__(self, mw, folder: Path):
        super().__init__(mw)
        from ..layouts import template_labels

        self.mw, self.folder = mw, folder
        self.setWindowTitle(tr("Import OMRChecker template"))
        self.setMinimumWidth(560)
        fields, customs = template_labels(folder)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)
        v.addWidget(label(tr("Import OMRChecker template"), "h2"))
        v.addWidget(label(str(folder), "small", wrap=True))
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)
        form = QFormLayout()
        self.name = QLineEdit(folder.name)
        self.id_field = QComboBox()
        self.id_field.addItem(tr("— None —"), None)
        for c in customs + fields:
            self.id_field.addItem(c, c)
        for guess in ("Roll", "roll", "StudentID", "ID", "id"):
            i = self.id_field.findData(guess)
            if i >= 0:
                self.id_field.setCurrentIndex(i)
                break
        self.version_field = QComboBox()
        self.version_field.addItem(tr("— None —"), None)
        for c in fields:
            self.version_field.addItem(c, c)
        self.questions = QListWidget()
        self.questions.setMaximumHeight(170)
        import re

        all_labels = customs + fields
        qlike = [lbl for lbl in all_labels if re.fullmatch(r"[qQ]\d+", lbl)]
        qlike.sort(key=lambda s: int(s[1:]))
        for lbl in all_labels:
            it = QListWidgetItem(lbl)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if lbl in qlike else Qt.CheckState.Unchecked)
            self.questions.addItem(it)
        form.addRow(tr("Name"), self.name)
        form.addRow(tr("Student ID field"), self.id_field)
        form.addRow(tr("Version field"), self.version_field)
        form.addRow(tr("Graded questions"), self.questions)
        v.addLayout(form)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        row.addWidget(button(tr("Import"), "import", "primary", slot=self._import))
        v.addLayout(row)

    @guard("Importing the template")
    def _import(self):
        import re

        from ..layouts import import_omrchecker

        qs = [self.questions.item(i).text() for i in range(self.questions.count())
              if self.questions.item(i).checkState() == Qt.CheckState.Checked]

        def key(s):
            m = re.search(r"(\d+)$", s)
            return (re.sub(r"\d+$", "", s), int(m.group(1)) if m else 0)

        qs.sort(key=key)
        if not qs:
            self.info_bar.show_message(tr("Tick at least one question to grade."), "warning")
            return
        lid = import_omrchecker(self.mw.db, self.mw.data_dir, self.folder, self.name.text().strip() or self.folder.name,
                                {"id_field": self.id_field.currentData(), "version_field": self.version_field.currentData(),
                                 "questions": qs})
        self.mw.db.log_activity("layout_imported", self.name.text().strip())
        self.accept()
