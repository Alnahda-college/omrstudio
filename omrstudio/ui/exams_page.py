"""All exams: searchable table with open / duplicate / archive / delete."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QMenu, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..i18n import tr
from ..settings import SETTINGS
from .icons import icon
from .widgets import (EmptyState, InfoBar, PageHeader, SearchBox, ToggleSwitch, button, confirm, guard, label)


class ExamsPage(QWidget):
    COLS = ["Exam", "Class", "Date", "Answer sheet", "Sheets", "Average", "Status", "Last change"]

    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.setObjectName("Page")
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(14)
        header = PageHeader(tr("Exams"), tr("Every test you have created. Double-click to open."))
        header.add_action(button(tr("New exam"), "add", "primary", slot=lambda: self.mw.new_exam()))
        v.addWidget(header)
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)
        bar = QHBoxLayout()
        self.search = SearchBox(tr("Search exams, classes…"))
        self.search.textChanged.connect(self._filter)
        bar.addWidget(self.search)
        bar.addStretch(1)
        self.show_archived = ToggleSwitch(False)
        self.show_archived.toggled.connect(lambda _: self.refresh())
        bar.addWidget(label(tr("Show archived"), "small"))
        bar.addWidget(self.show_archived)
        v.addLayout(bar)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.doubleClicked.connect(self._open_current)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        v.addWidget(self.table, 1)
        self.empty = EmptyState("exams", tr("No exams yet"), tr("Create your first exam to start grading."),
                                tr("New exam"), lambda: self.mw.new_exam())
        v.addWidget(self.empty)

    def refresh(self):
        exams = self.mw.db.exams(include_archived=self.show_archived.isChecked())
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(exams))
        for r, ex in enumerate(exams):
            summary, has_key = {}, True
            try:
                s = self.mw.session(ex["id"])
                summary, has_key = s.summary(), s.has_key()
            except Exception:
                pass
            mean = summary.get("mean")
            status = (tr("Archived") if ex.get("archived") else
                      tr("No answer key") if not has_key else
                      tr("{n} to review", n=summary.get("review")) if summary.get("review") else
                      tr("Ready") if summary.get("sheets") else tr("Waiting for scans"))
            vals = [ex["name"], ex.get("class_name") or "—", ex.get("exam_date") or "", ex.get("layout_name") or "—",
                    summary.get("sheets", ex.get("n_sheets", 0)), f"{mean:.1f}%" if mean is not None else "—", status,
                    (ex.get("updated") or "").replace("T", " ")[:16]]
            for c, val in enumerate(vals):
                it = QTableWidgetItem()
                it.setData(Qt.ItemDataRole.DisplayRole, val)
                if c == 0:
                    it.setIcon(icon("exams"))
                    it.setData(Qt.ItemDataRole.UserRole, ex["id"])
                self.table.setItem(r, c, it)
        self.table.setSortingEnabled(True)
        self.table.setVisible(bool(exams) or self.show_archived.isChecked())
        self.empty.setVisible(not exams and not self.show_archived.isChecked())
        self._filter(self.search.text())

    def _filter(self, text):
        t = (text or "").lower()
        for r in range(self.table.rowCount()):
            row_text = " ".join((self.table.item(r, c).text() if self.table.item(r, c) else "") for c in range(4))
            self.table.setRowHidden(r, bool(t) and t not in row_text.lower())

    def _current_id(self):
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _open_current(self):
        eid = self._current_id()
        if eid:
            self.mw.open_exam(eid)

    def _menu(self, pos):
        eid = self._current_id()
        if not eid:
            return
        ex = self.mw.db.exam(eid)
        m = QMenu(self)
        m.addAction(icon("forward"), tr("Open"), self._open_current)
        m.addAction(icon("duplicate"), tr("Duplicate (keep key & settings)").replace("&", "&&"), lambda: self._duplicate(eid))
        m.addAction(icon("archive"), tr("Unarchive") if ex.get("archived") else tr("Archive"),
                    lambda: self._archive(eid, not ex.get("archived")))
        m.addSeparator()
        act = QAction(icon("delete", "#D23B3B"), tr("Delete exam…"), m)
        act.triggered.connect(lambda: self._delete(eid))
        m.addAction(act)
        m.exec(self.table.viewport().mapToGlobal(pos))

    @guard("Duplicating the exam")
    def _duplicate(self, eid):
        from ..examops import duplicate_exam

        ex = self.mw.db.exam(eid)
        name, ok = QInputDialog.getText(self, tr("Duplicate exam"), tr("Name of the copy:"),
                                        text=tr("{n} (copy)", n=ex["name"]))
        if ok and name.strip():
            new_id = duplicate_exam(self.mw.db, eid, name.strip())
            self.refresh()
            self.mw.open_exam(new_id)

    def _archive(self, eid, archived: bool):
        self.mw.db.update("exams", eid, {"archived": 1 if archived else 0})
        self.mw.db.log_activity("exam_archived" if archived else "exam_unarchived", self.mw.db.exam(eid)["name"], eid)
        self.refresh()

    @guard("Deleting the exam")
    def _delete(self, eid):
        from ..examops import delete_exam

        ex = self.mw.db.exam(eid)
        if SETTINGS["confirm_deletes"] and not confirm(
                self, tr("Delete “{n}”?", n=ex["name"]),
                tr("All scanned sheets, results and images of this exam will be removed. This cannot be undone."),
                tr("Delete exam"), danger=True):
            return
        if self.mw.watch_exam_id == eid:
            self.mw.stop_watch()
        self.mw.close_exam_session(eid)
        delete_exam(self.mw.db, self.mw.data_dir, eid)
        self.mw.toast.show_text(tr("Exam deleted."), "success")
        self.refresh()
