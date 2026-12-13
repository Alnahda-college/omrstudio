"""Activity log: every administrative action (who, what, when) for accountability."""
from __future__ import annotations

import csv

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..i18n import tr
from .widgets import InfoBar, PageHeader, SearchBox, button, guard

ACTIONS = {
    "exam_created": "Exam created", "exam_edited": "Exam edited", "exam_deleted": "Exam deleted",
    "exam_duplicated": "Exam duplicated", "exam_archived": "Exam archived", "exam_unarchived": "Exam restored",
    "import": "Scans imported", "scan": "Scanned with scanner", "sheets_deleted": "Sheets deleted",
    "key_changed": "Answer key changed", "key_from_sheet": "Answer key read from sheet",
    "key_imported": "Answer key imported", "scoring_changed": "Scoring changed", "questions_changed": "Question settings changed",
    "answer_edited": "Answer corrected", "sheet_reviewed": "Sheet reviewed", "reread": "Sheet re-read",
    "export": "Results exported", "report": "Report exported", "sheets_printed": "Answer sheets printed",
    "layout_created": "Answer sheet created", "layout_edited": "Answer sheet edited",
    "layout_duplicated": "Answer sheet duplicated", "layout_renamed": "Answer sheet renamed",
    "layout_deleted": "Answer sheet deleted", "layout_imported": "Template imported",
    "class_created": "Class created", "class_renamed": "Class renamed", "class_deleted": "Class deleted",
    "roster_changed": "Class list changed", "settings_changed": "Settings changed", "demo_created": "Demo created",
    "watch_on": "Hot folder started", "watch_off": "Hot folder stopped", "backup": "Backup created",
    "reading_changed": "Mark sensitivity changed", "sheets_restored": "Deleted sheets restored",
    "key_scanned": "Answer key scanned", "scan_started": "Scanner started", "sheet_rescanned": "Sheet scanned again",
}


def action_text(a: str) -> str:
    return tr(ACTIONS.get(a, a.replace("_", " ").capitalize()))


class ActivityPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.setObjectName("Page")
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(12)
        header = PageHeader(tr("Activity log"),
                            tr("A record of who did what and when: imports, key changes, corrections, exports and "
                               "deletions. Answer corrections are also tracked per cell in Results."))
        header.add_action(button(tr("Export CSV"), "export", slot=self._export))
        v.addWidget(header)
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)
        bar = QHBoxLayout()
        self.search = SearchBox(tr("Search the log…"))
        self.search.textChanged.connect(self._filter)
        self.exam_filter = QComboBox()
        self.exam_filter.setMinimumWidth(240)
        self.exam_filter.currentIndexChanged.connect(lambda _: self._load())
        bar.addWidget(self.search)
        bar.addWidget(self.exam_filter)
        bar.addStretch(1)
        v.addLayout(bar)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([tr("When"), tr("User"), tr("Action"), tr("Exam"), tr("Details")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.table, 1)

    def refresh(self):
        current = self.exam_filter.currentData()
        self.exam_filter.blockSignals(True)
        self.exam_filter.clear()
        self.exam_filter.addItem(tr("All exams"), None)
        for ex in self.mw.db.exams(include_archived=True):
            self.exam_filter.addItem(ex["name"], ex["id"])
        i = self.exam_filter.findData(current)
        self.exam_filter.setCurrentIndex(max(0, i))
        self.exam_filter.blockSignals(False)
        self._load()

    def _load(self):
        rows = self.mw.db.activity(3000, self.exam_filter.currentData())
        self.rows = rows
        self.table.setRowCount(len(rows))
        for r, a in enumerate(rows):
            vals = [(a["at"] or "").replace("T", "  "), a.get("user") or "", action_text(a["action"]),
                    a.get("exam_name") or "", a.get("details") or ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == 4:
                    it.setToolTip(val)
                self.table.setItem(r, c, it)
        self._filter(self.search.text())

    def _filter(self, text):
        t = (text or "").lower()
        for r in range(self.table.rowCount()):
            txt = " ".join(self.table.item(r, c).text() for c in range(5))
            self.table.setRowHidden(r, bool(t) and t not in txt.lower())

    @guard("Exporting the log")
    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Export activity log"), "activity-log.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([tr("When"), tr("User"), tr("Action"), tr("Exam"), tr("Details")])
            for a in self.rows:
                w.writerow([a["at"], a.get("user"), action_text(a["action"]), a.get("exam_name") or "",
                            a.get("details") or ""])
        self.mw.toast.show_text(tr("Activity log exported."), "success")
