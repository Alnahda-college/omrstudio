"""Results → Export → PDF: a results table (one row per student) or one report page per student."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QVBoxLayout

from ...i18n import tr
from ...paths import safe_filename
from ...settings import SETTINGS
from ..widgets import Card, InfoBar, Segmented, ToggleSwitch, button, guard, label


class ResultsPdfDialog(QDialog):
    """Choose what goes into the PDF, then save it. ``path`` is set when a file was written."""

    def __init__(self, tab, session, kind: str, all_ids: list, shown_ids: list, selected_ids: list,
                 prefer_selected: bool = False):
        super().__init__(tab)
        self.tab, self.s = tab, session
        self.all_ids, self.shown_ids, self.selected_ids = all_ids, shown_ids, selected_ids
        self.path = None
        self.what = ""
        self.setWindowTitle(tr("Export results as PDF"))
        self.setMinimumWidth(600)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 16)
        v.setSpacing(12)
        v.addWidget(label(tr("Export results as PDF"), "title"))
        v.addWidget(label(tr("A ready-to-print PDF of this exam's results (A4). Choose what goes in it."),
                          "subtitle", wrap=True))
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)

        form = QFormLayout()
        form.setSpacing(10)
        self.kind = Segmented([
            ("table", tr("Results table"), "table",
             tr("One row per student: ID, name, score, %, grade and pass/fail — optionally every answer, "
                "colour-coded.")),
            ("students", tr("Student reports"), "student",
             tr("One page per student with their answers next to the key — ready to hand out."))], kind)
        self.kind.changed.connect(lambda _: self._update())
        form.addRow(tr("Layout"), self.kind)
        self.who = QComboBox()
        self.who.addItem(tr("All students ({n})", n=len(all_ids)), "all")
        if len(shown_ids) != len(all_ids):
            self.who.addItem(tr("The students shown — current search / filter ({n})", n=len(shown_ids)), "shown")
        if selected_ids:
            self.who.addItem(tr("The selected students ({n})", n=len(selected_ids)), "selected")
        if prefer_selected and selected_ids:
            self.who.setCurrentIndex(self.who.findData("selected"))
        form.addRow(tr("Students"), self.who)
        self.order = QComboBox()
        for key, text in (("screen", tr("As sorted on screen")), ("name", tr("By name")),
                          ("code", tr("By student ID")), ("score", tr("By score (highest first)")),
                          ("seq", tr("By sheet number"))):
            self.order.addItem(text, key)
        form.addRow(tr("Order"), self.order)
        v.addLayout(form)

        self.table_opts = Card(soft=True, margins=(14, 10, 14, 10), spacing=8)
        self.with_summary = self._toggle(self.table_opts, tr("Class summary at the top (average, highest, lowest, "
                                                             "pass rate)"), True)
        self.with_answers = self._toggle(self.table_opts, tr("Every answer, colour-coded (green right, red wrong, "
                                                             "violet not answered) — printed landscape"), True)
        self.with_key = self._toggle(self.table_opts, tr("The answer key above the answers"), True)
        self.with_answers.toggled.connect(lambda on: self.with_key.setEnabled(on))
        v.addWidget(self.table_opts)
        self.student_opts = Card(soft=True, margins=(14, 10, 14, 10), spacing=8)
        self.with_scan = self._toggle(self.student_opts, tr("Include the marked scan of each sheet"),
                                      bool(SETTINGS["report_include_images"]))
        self.student_opts.add(label(tr("Sheets without a score (not readable, no key yet) are left out."), "small",
                                    wrap=True))
        v.addWidget(self.student_opts)

        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        self.ok = button(tr("Export PDF…"), "pdf", "primary", slot=self._export)
        row.addWidget(self.ok)
        v.addLayout(row)
        self._update()

    @staticmethod
    def _toggle(card, text, on):
        r = QHBoxLayout()
        t = ToggleSwitch(on)
        r.addWidget(t)
        r.addWidget(label(text, wrap=True), 1)
        card.add(r)
        return t

    def _update(self):
        table = self.kind.value() == "table"
        self.table_opts.setVisible(table)
        self.student_opts.setVisible(not table)
        self.adjustSize()

    def sheet_ids(self) -> list:
        who = self.who.currentData()
        ids = {"all": self.all_ids, "shown": self.shown_ids, "selected": self.selected_ids}[who]
        s = self.s
        how = self.order.currentData()
        if how == "screen":
            return self.tab.screen_order(ids)
        if how == "name":
            return sorted(ids, key=lambda i: (s.display_name(s.by_id[i]).lower(), s.by_id[i]["seq"]))
        if how == "code":
            return sorted(ids, key=lambda i: (s.by_id[i].get("student_code") or "", s.by_id[i]["seq"]))
        if how == "score":
            return sorted(ids, key=lambda i: (-(s.grades[i].score if i in s.grades else -1e9), s.by_id[i]["seq"]))
        return sorted(ids, key=lambda i: s.by_id[i]["seq"])

    def _ask_path(self, default: Path) -> str:
        path, _ = QFileDialog.getSaveFileName(self, tr("Save PDF"), str(default), "PDF (*.pdf)")
        return path

    @guard("Exporting the PDF")
    def _export(self):
        from ...reports.html import results_table_report, students_report
        from ...reports.pdf import html_to_pdf

        s = self.s
        ids = [i for i in self.sheet_ids() if i in s.by_id]
        table = self.kind.value() == "table"
        if not ids:
            self.info_bar.show_message(tr("No students to export."), "info")
            return
        if not table and not any(i in s.grades for i in ids):
            self.info_bar.show_message(tr("None of these sheets has a score yet, so there is nothing to put in "
                                          "student reports."), "warning")
            return
        name = tr("Results") if table else tr("Student reports")
        folder = Path(SETTINGS.data_dir()) / "Exports"
        folder.mkdir(parents=True, exist_ok=True)
        path = self._ask_path(folder / f"{safe_filename(s.name)} - {safe_filename(name)}.pdf")
        if not path:
            return
        resources = {}
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if table:
                html = results_table_report(s, resources, ids, self.with_answers.isChecked(),
                                            self.with_summary.isChecked(), self.with_key.isChecked())
            else:
                html = students_report(s, resources, ids, self.with_scan.isChecked(), keep_order=True)
            html_to_pdf(html, resources, path, title=f"{s.name} — {name}",
                        landscape=table and self.with_answers.isChecked())
        finally:
            QApplication.restoreOverrideCursor()
        self.path = path
        self.what = tr("results table") if table else tr("student reports")
        s.db.log_activity("export", tr("PDF ({what}, {n} student(s)): {f}", what=self.what, n=len(ids), f=path),
                          s.exam_id)
        self.accept()
