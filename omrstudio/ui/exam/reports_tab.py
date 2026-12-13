"""Step 6 — reports: preview, PDF, print, Excel, per-student split files and annotated scans."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem,
                               QMenu, QTextBrowser, QVBoxLayout, QWidget)

from ...i18n import tr
from ...paths import safe_filename
from ...reports.html import BUILDERS, REPORTS
from ...settings import SETTINGS
from .. import theme
from ..icons import icon
from ..widgets import ToggleSwitch, button, guard, label
from .base import ExamTab


class ReportsTab(ExamTab):
    def __init__(self, ws):
        super().__init__(ws)
        self.current = "summary"
        self.resources = {}
        self.html = ""
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 10, 20, 14)
        root.setSpacing(14)

        left = QVBoxLayout()
        left.addWidget(label(tr("Reports"), "h3"))
        self.list = QListWidget()
        self.list.setIconSize(QSize(20, 20))
        self.list.setMinimumWidth(270)
        self.list.setMaximumWidth(320)
        for key, title, ic, desc in REPORTS:
            it = QListWidgetItem(icon(ic, theme.C("primary")), f"{tr(title)}\n{tr(desc)}")
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setSizeHint(QSize(260, 58))
            self.list.addItem(it)
        self.list.currentItemChanged.connect(self._pick)
        left.addWidget(self.list, 1)
        extra = QVBoxLayout()
        extra.addWidget(label(tr("More exports"), "h3"))
        extra.addWidget(button(tr("Annotated scans (PDF)…"), "annotate", slot=self._annotated))
        extra.addWidget(button(tr("One PDF per student…"), "student", slot=self._split))
        extra.addWidget(button(tr("Full Excel workbook…"), "excel", slot=self._excel))
        left.addLayout(extra)
        lw = QWidget()
        lw.setLayout(left)
        lw.setMaximumWidth(330)
        root.addWidget(lw)

        right = QVBoxLayout()
        bar = QHBoxLayout()
        self.title = label("", "h2")
        bar.addWidget(self.title, 1)
        self.version = QComboBox()
        self.version.currentIndexChanged.connect(lambda _: self._render())
        bar.addWidget(self.version)
        self.with_images_lbl = label(tr("Include scans"), "small")
        self.with_images = ToggleSwitch(SETTINGS["report_include_images"])
        self.with_images.toggled.connect(lambda _: self._render())
        bar.addWidget(self.with_images_lbl)
        bar.addWidget(self.with_images)
        bar.addWidget(button(tr("Print…"), "print", slot=self._print))
        bar.addWidget(button(tr("Save PDF…"), "pdf", "primary", slot=self._pdf))
        right.addLayout(bar)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setStyleSheet("QTextBrowser { background: #FFFFFF; color: #1d2433; padding: 18px; }")
        right.addWidget(self.browser, 1)
        rw = QWidget()
        rw.setLayout(right)
        root.addWidget(rw, 1)
        self.list.setCurrentRow(0)

    def session_changed(self):
        s = self.session
        self.version.blockSignals(True)
        self.version.clear()
        self.version.addItem(tr("All versions"), None)
        if s.scoring.use_versions:
            for v in s.version_values():
                self.version.addItem(tr("Version {v}", v=s.version_label(v)), v)
        self.version.blockSignals(False)

    def _pick(self, it, _prev=None):
        if it:
            self.current = it.data(Qt.ItemDataRole.UserRole)
            self._render()

    def refresh(self):
        self.session_changed()
        self._render()

    def _build(self, key=None, **kw):
        key = key or self.current
        resources = {}
        if key == "items":
            html = BUILDERS[key](self.session, resources, self.version.currentData())
        elif key == "students":
            html = BUILDERS[key](self.session, resources, None, self.with_images.isChecked())
        else:
            html = BUILDERS[key](self.session, resources)
        return html, resources

    @guard("Building the report")
    def _render(self):
        if not self.session:
            return
        titles = {k: t for k, t, *_ in REPORTS}
        self.title.setText(tr(titles.get(self.current, "")))
        self.version.setVisible(self.current == "items" and self.version.count() > 1)
        self.with_images.setVisible(self.current == "students")
        self.with_images_lbl.setVisible(self.current == "students")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.html, self.resources = self._build()
            doc = self.browser.document()
            for url, img in self.resources.items():
                doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(url), img)
            from ...reports.pdf import sized

            self.browser.setHtml(sized(self.html, for_print=False))
        finally:
            QApplication.restoreOverrideCursor()

    def _default_path(self, suffix, ext="pdf"):
        folder = Path(SETTINGS.data_dir()) / "Exports"
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder / f"{safe_filename(self.session.name)} - {safe_filename(suffix)}.{ext}")

    def _done(self, path, what):
        self.session.db.log_activity("report", f"{what}: {path}", self.session.exam_id)
        self.info_bar.show_message(tr("Saved {f}", f=path), "success", tr("Open"), lambda: os.startfile(path))

    @guard("Saving the PDF")
    def _pdf(self):
        from ...reports.pdf import html_to_pdf

        titles = {k: t for k, t, *_ in REPORTS}
        name = tr(titles[self.current])
        path, _ = QFileDialog.getSaveFileName(self, tr("Save PDF"), self._default_path(name), "PDF (*.pdf)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            html_to_pdf(self.html, self.resources, path, title=f"{self.session.name} — {name}",
                        landscape=self.current == "items" and len(self.session.choice_values) > 5)
        finally:
            QApplication.restoreOverrideCursor()
        self._done(path, name)

    @guard("Printing")
    def _print(self):
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        from ...reports.pdf import make_document

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            make_document(self.html, self.resources).print_(printer)
            self.session.db.log_activity("report", tr("Printed: {r}", r=self.title.text()), self.session.exam_id)

    @guard("Creating student PDFs")
    def _split(self):
        from ...reports.html import students_report
        from ...reports.pdf import students_split

        if not self.session.graded_sheets():
            self.info_bar.show_message(tr("No graded sheets yet."), "info")
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Folder for the student PDFs"),
                                                  str(Path(SETTINGS.data_dir()) / "Exports"))
        if not folder:
            return
        target = Path(folder) / safe_filename(f"{self.session.name} - {tr('student reports')}")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            with_img = self.with_images.isChecked()
            n = students_split(self.session, target,
                               lambda s, res, ids: students_report(s, res, ids, with_img))
        finally:
            QApplication.restoreOverrideCursor()
        self.session.db.log_activity("report", tr("{n} student PDFs: {f}", n=n, f=str(target)), self.session.exam_id)
        self.info_bar.show_message(tr("{n} PDF files saved in {f}", n=n, f=str(target)), "success", tr("Open folder"),
                                   lambda: os.startfile(str(target)))

    @guard("Creating annotated scans")
    def _annotated(self):
        from ...reports.pdf import annotated_pdf

        path, _ = QFileDialog.getSaveFileName(self, tr("Save annotated scans"), self._default_path(tr("annotated scans")),
                                              "PDF (*.pdf)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            n = annotated_pdf(self.session, path)
        finally:
            QApplication.restoreOverrideCursor()
        if n == 0:
            self.info_bar.show_message(tr("No graded sheets with scans to annotate."), "info")
            return
        self._done(path, tr("Annotated scans"))

    @guard("Exporting to Excel")
    def _excel(self):
        from ...reports.excel import default_export_path, export_workbook

        path, _ = QFileDialog.getSaveFileName(self, tr("Export to Excel"), str(default_export_path(self.session, "xlsx")),
                                              tr("Excel workbook") + " (*.xlsx)")
        if not path:
            return
        export_workbook(self.session, path)
        self._done(path, tr("Excel workbook"))
