"""Classes & students (rosters): ID → name lookup, personalised sheets, unknown-ID checks.

Edits in the student table (typing, adding, removing students) stay pending — edited cells in blue — until
Save; Discard reloads the saved list. Leaving the page or switching class with pending edits asks first.
"""
from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QRadioButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..db import now
from ..i18n import tr
from ..roster_io import guess_mapping, parse_text, read_table, rows_to_students
from ..session import norm_code
from ..settings import SETTINGS
from . import theme, widgets
from .icons import icon
from .widgets import (Card, EmptyState, InfoBar, PageHeader, SaveBar, SearchBox, button, confirm, guard, label)

COLS = [("code", "Student ID"), ("name", "Name"), ("section", "Section"), ("email", "Email")]


class ClassesPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.setObjectName("Page")
        self.class_id = None
        self._loading = False
        self._saved = {}  # student id -> {code, name, section, email} as stored
        self._removed = set()  # student ids taken out of the table, removed from the class on Save
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(12)
        header = PageHeader(tr("Classes & students"),
                            tr("Class lists turn scanned IDs into names, catch unknown or duplicate IDs, and let you "
                               "print personalised sheets."))
        header.add_action(button(tr("New class"), "add", "primary", slot=self._new_class))
        v.addWidget(header)
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)

        split = QSplitter()
        split.setChildrenCollapsible(False)
        left = Card(margins=(10, 10, 10, 10))
        left.add(label(tr("Classes"), "h3"))
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._select)
        left.add(self.list)
        lrow = QHBoxLayout()
        lrow.addWidget(button(tr("Rename"), "edit", slot=self._rename))
        lrow.addWidget(button(tr("Delete"), "delete", "danger", slot=self._delete_class))
        left.add(lrow)
        left.setMinimumWidth(240)
        split.addWidget(left)

        right = Card(margins=(14, 12, 14, 12))
        top = QHBoxLayout()
        self.title = label("", "h2")
        top.addWidget(self.title, 1)
        self.search = SearchBox(tr("Search students…"))
        self.search.textChanged.connect(self._filter)
        top.addWidget(self.search)
        right.add(top)
        tools = QHBoxLayout()
        tools.addWidget(button(tr("Add student"), "add", slot=self._add_row))
        tools.addWidget(button(tr("Import Excel / CSV…"), "import", slot=self._import_file))
        tools.addWidget(button(tr("Paste from Excel"), "paste", slot=self._paste))
        tools.addWidget(button(tr("Export CSV"), "export", slot=self._export))
        tools.addStretch(1)
        tools.addWidget(button(tr("Delete selected"), "delete", "danger", slot=self._delete_rows))
        right.add(tools)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels([tr(c[1]) for c in COLS])
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 150)
        self.table.setColumnWidth(2, 110)
        self.table.setColumnWidth(3, 220)
        self.table.itemChanged.connect(self._cell_changed)
        right.add(self.table)
        self.save_bar = SaveBar(self.save_changes, self._discard_clicked, tr("Save class list"))
        right.add(self.save_bar)
        self.hint = label(tr("Tip: double-click a cell to edit. Changes are kept only when you press Save."), "small")
        right.add(self.hint)
        sc = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self)  # Ctrl+S
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(lambda: self.save_changes() if self.unsaved_changes() else None)
        self.empty = EmptyState("classes", tr("No class lists yet"),
                                tr("Create a class and import your students from Excel, or paste them."),
                                tr("New class"), self._new_class)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        v.addWidget(split, 1)
        v.addWidget(self.empty)
        self.split = split

    def refresh(self, select: int | None = None):
        if self.unsaved_changes():  # coming back to the page: keep the table that is being edited
            return
        classes = self.mw.db.classes()
        self.list.blockSignals(True)
        self.list.clear()
        for c in classes:
            it = QListWidgetItem(icon("school"), f"{c['name']}  ·  {c['n_students']}")
            it.setData(Qt.ItemDataRole.UserRole, c["id"])
            self.list.addItem(it)
        self.list.blockSignals(False)
        self.split.setVisible(bool(classes))
        self.empty.setVisible(not classes)
        target = select or self.class_id
        row = 0
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == target:
                row = i
        if self.list.count():
            self.list.blockSignals(True)
            self.list.setCurrentRow(row)
            self.list.blockSignals(False)
            self._load_class(self.list.currentItem().data(Qt.ItemDataRole.UserRole))
        else:
            self.class_id = None
            self._saved, self._removed = {}, set()
            self._update_save_bar()

    def _select(self, item, prev=None):
        if not item:
            return
        cid = item.data(Qt.ItemDataRole.UserRole)
        if cid != self.class_id and not self.resolve_unsaved():
            self.list.blockSignals(True)  # Cancel: stay on the class being edited
            if prev is not None:
                self.list.setCurrentItem(prev)
            self.list.blockSignals(False)
            return
        self._load_class(cid)

    def _load_class(self, cid):
        """Show the saved student list of a class (any unsaved edits are gone)."""
        self.class_id = cid
        c = self.mw.db.one("SELECT * FROM classes WHERE id = ?", (cid,))
        students = self.mw.db.students(cid)
        self.title.setText(f"{c['name']}  —  {tr('{n} students', n=len(students))}")
        self._saved = {st["id"]: {k: st.get(k) or "" for k, _ in COLS} for st in students}
        self._removed = set()
        self._loading = True
        self.table.setRowCount(len(students))
        for r, st in enumerate(students):
            for col, (key, _) in enumerate(COLS):
                it = QTableWidgetItem(st.get(key) or "")
                it.setData(Qt.ItemDataRole.UserRole, st["id"])
                self.table.setItem(r, col, it)
        self._loading = False
        self._filter(self.search.text())
        self._update_save_bar()

    def _filter(self, text):
        t = (text or "").lower()
        for r in range(self.table.rowCount()):
            txt = " ".join(self.table.item(r, c).text() for c in range(len(COLS)) if self.table.item(r, c))
            self.table.setRowHidden(r, bool(t) and t not in txt.lower())

    def _cell_changed(self, it: QTableWidgetItem):
        """A cell was typed in: kept pending (blue) until Save."""
        if self._loading:
            return
        sid = it.data(Qt.ItemDataRole.UserRole)
        key = COLS[it.column()][0]
        edited = sid is None or it.text().strip() != self._saved.get(sid, {}).get(key, "")
        self._loading = True
        it.setData(Qt.ItemDataRole.BackgroundRole, theme.qc("primary_soft") if edited else None)
        f = it.font()
        f.setBold(edited)
        it.setFont(f)
        it.setToolTip(tr("Not saved yet") if edited else "")
        self._loading = False
        self._update_save_bar()
        if SETTINGS["autosave_edits"]:
            # after the edit has finished: saving rebuilds the table, which must not happen inside the edit
            QTimer.singleShot(0, lambda: self.save_changes() if self.unsaved_changes() else None)

    # ----------------------------------------------------- Save / Discard
    def _rows(self) -> list:
        """[(student id or None for a new row, {code, name, section, email})] as the table shows them."""
        out = []
        for r in range(self.table.rowCount()):
            first = self.table.item(r, 0)
            if first is None:
                continue
            vals = {k: (self.table.item(r, c).text().strip() if self.table.item(r, c) else "")
                    for c, (k, _) in enumerate(COLS)}
            out.append((first.data(Qt.ItemDataRole.UserRole), vals))
        return out

    def _pending(self) -> tuple:
        """(changed, added, removed) student counts."""
        changed = added = 0
        for sid, vals in self._rows():
            if sid is None:
                added += 1 if any(vals.values()) else 0
            elif vals != self._saved.get(sid):
                changed += 1
        return changed, added, len(self._removed)

    def unsaved_changes(self) -> str:
        if self.class_id is None:
            return ""
        changed, added, removed = self._pending()
        parts = []
        if changed:
            parts.append(tr("{n} student(s) changed", n=changed))
        if added:
            parts.append(tr("{n} added", n=added))
        if removed:
            parts.append(tr("{n} removed", n=removed))
        if not parts:
            return ""
        c = self.mw.db.one("SELECT name FROM classes WHERE id = ?", (self.class_id,))
        return tr("Class list {c}: {what}", c=(c or {}).get("name", ""), what=tr(", ").join(parts))

    def _update_save_bar(self):
        what = self.unsaved_changes()
        self.save_bar.show_changes(what)
        self.hint.setVisible(not what)

    def resolve_unsaved(self, title: str | None = None) -> bool:
        return widgets.resolve_unsaved(self, self.unsaved_changes(), self.save_changes, self.discard_changes, title)

    @guard("Saving the class list")
    def save_changes(self) -> bool:
        what = self.unsaved_changes()
        if not what:
            return True
        db = self.mw.db
        with db.conn:
            for sid in self._removed:
                db.conn.execute("DELETE FROM students WHERE id = ?", (sid,))
            for sid, vals in self._rows():
                if sid is None:
                    if any(vals.values()):
                        db.conn.execute("INSERT INTO students(class_id, code, name, section, email, extra) "
                                        "VALUES(?,?,?,?,?,?)", (self.class_id, vals["code"], vals["name"],
                                                                vals["section"], vals["email"], "{}"))
                elif vals != self._saved.get(sid):
                    db.conn.execute("UPDATE students SET code = ?, name = ?, section = ?, email = ? WHERE id = ?",
                                    (vals["code"], vals["name"], vals["section"], vals["email"], sid))
        self._roster_changed(details=what)
        codes = [norm_code(v["code"]) for _, v in self._rows() if v["code"]]
        dup = sorted({c for c in codes if codes.count(c) > 1})
        self.refresh_list(self.class_id)
        if dup:
            self.info_bar.show_message(tr("Saved. Note: the student ID {ids} appears more than once in this class.",
                                          ids=", ".join(dup[:5])), "warning")
        else:
            self.mw.toast.show_text(tr("Class list saved."), "success")
        return True

    def discard_changes(self):
        if self.class_id is not None and self.unsaved_changes():
            self._load_class(self.class_id)

    def _discard_clicked(self):
        self.discard_changes()
        self.mw.toast.show_text(tr("Changes discarded."))

    def refresh_list(self, select=None):
        """Reload the classes and the saved student list (after Save)."""
        self._removed = set()
        self._saved = {}
        self.class_id = select
        self.table.setRowCount(0)
        self.refresh(select)

    def _roster_changed(self, log: bool = True, details: str = ""):
        for s in self.mw.sessions.values():
            if s.exam.get("class_id") == self.class_id:
                s.load_roster()
                s.sheetsChanged.emit()
        if log:
            self.mw.db.log_activity("roster_changed", details)

    def _new_class(self):
        if not self.resolve_unsaved():
            return
        name, ok = QInputDialog.getText(self, tr("New class"), tr("Class name (e.g. Grade 9-A):"))
        if ok and name.strip():
            cid = self.mw.db.insert("classes", {"name": name.strip(), "created": now()})
            self.mw.db.log_activity("class_created", name.strip())
            self.class_id = cid
            self.refresh(cid)

    def _rename(self):
        if not self.class_id or not self.resolve_unsaved():
            return
        c = self.mw.db.one("SELECT * FROM classes WHERE id = ?", (self.class_id,))
        name, ok = QInputDialog.getText(self, tr("Rename"), tr("New name:"), text=c["name"])
        if ok and name.strip():
            self.mw.db.update("classes", self.class_id, {"name": name.strip()})
            self.mw.db.log_activity("class_renamed", f"{c['name']} → {name.strip()}")
            self.refresh()

    @guard("Deleting the class")
    def _delete_class(self):
        if not self.class_id:
            return
        c = self.mw.db.one("SELECT * FROM classes WHERE id = ?", (self.class_id,))
        if SETTINGS["confirm_deletes"] and not confirm(self, tr("Delete “{n}”?", n=c["name"]),
                                                       tr("The class list will be removed. Exams keep their results "
                                                          "but will no longer show student names."),
                                                       tr("Delete class"), danger=True):
            return
        self.mw.db.conn.execute("UPDATE exams SET class_id = NULL WHERE class_id = ?", (self.class_id,))
        self.mw.db.delete("classes", self.class_id)
        self.mw.db.log_activity("class_deleted", c["name"])
        for s in self.mw.sessions.values():
            s.reload()
        self.refresh_list(None)  # its unsaved edits go with it

    def _add_row(self):
        """A new, empty student row (stored with Save)."""
        if not self.class_id:
            return
        if self.search.text():
            self.search.clear()  # the new row must be visible
        r = self.table.rowCount()
        self._loading = True
        self.table.insertRow(r)
        for c in range(len(COLS)):
            it = QTableWidgetItem("")
            it.setData(Qt.ItemDataRole.UserRole, None)
            it.setData(Qt.ItemDataRole.BackgroundRole, theme.qc("primary_soft"))
            self.table.setItem(r, c, it)
        self._loading = False
        self.table.scrollToItem(self.table.item(r, 0))
        self.table.setCurrentCell(r, 0)
        self.table.editItem(self.table.item(r, 0))
        self._update_save_bar()

    @guard("Deleting students")
    def _delete_rows(self):
        """Take the selected students out of the list (removed from the class with Save)."""
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return
        if SETTINGS["confirm_deletes"] and not confirm(self, tr("Remove {n} student(s)?", n=len(rows)),
                                                       tr("They are taken out of this class list when you press "
                                                          "Save. Discard brings them back."),
                                                       tr("Remove"), danger=True):
            return
        for r in reversed(rows):
            sid = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) if self.table.item(r, 0) else None
            if sid is not None:
                self._removed.add(sid)
            self.table.removeRow(r)
        self._update_save_bar()
        if SETTINGS["autosave_edits"]:
            self.save_changes()

    @guard("Importing the class list")
    def _import_file(self):
        if not self.class_id:
            self.info_bar.show_message(tr("Create or select a class first."), "warning")
            return
        if not self.resolve_unsaved():
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("Import class list"), "",
                                              tr("Spreadsheets") + " (*.xlsx *.xlsm *.csv *.txt)")
        if path:
            self._run_import(read_table(path), Path(path).name)

    @guard("Pasting the class list")
    def _paste(self):
        if not self.class_id:
            self.info_bar.show_message(tr("Create or select a class first."), "warning")
            return
        if not self.resolve_unsaved():
            return
        rows = parse_text(QApplication.clipboard().text())
        if not rows:
            self.info_bar.show_message(tr("The clipboard is empty. Copy the cells in Excel first (Ctrl+C)."), "info")
            return
        self._run_import(rows, tr("clipboard"))

    def _run_import(self, rows, source):
        if not rows:
            self.info_bar.show_message(tr("No rows were found in {s}.", s=source), "warning")
            return
        dlg = RosterImportDialog(self, rows)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        students = dlg.students()
        if dlg.replace.isChecked():
            self.mw.db.replace_students(self.class_id, students)
        else:
            for st in students:
                self.mw.db.insert("students", {"class_id": self.class_id, **st, "extra": {}})
        self._roster_changed(details=tr("{n} student(s) imported from {s}", n=len(students), s=source))
        self.refresh()
        self.info_bar.show_message(tr("{n} students imported.", n=len(students)), "success", timeout_ms=5000)

    @guard("Exporting the class list")
    def _export(self):
        if not self.class_id or not self.resolve_unsaved(tr("Save your changes before exporting?")):
            return
        c = self.mw.db.one("SELECT * FROM classes WHERE id = ?", (self.class_id,))
        path, _ = QFileDialog.getSaveFileName(self, tr("Export class list"), f"{c['name']}.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([tr(c[1]) for c in COLS])
            for st in self.mw.db.students(self.class_id):
                w.writerow([st.get(k) or "" for k, _ in COLS])
        self.mw.toast.show_text(tr("Class list exported."), "success")


class RosterImportDialog(QDialog):
    def __init__(self, parent, rows):
        super().__init__(parent)
        self.rows = rows
        self.setWindowTitle(tr("Import class list"))
        self.setMinimumSize(640, 470)
        mapping, has_header = guess_mapping(rows)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.addWidget(label(tr("Match the columns"), "h2"))
        v.addWidget(label(tr("We guessed which column is which. Check the preview and adjust if needed."),
                          "subtitle", wrap=True))
        ncols = max(len(r) for r in rows)
        headers = rows[0] if has_header else [tr("Column {n}", n=i + 1) for i in range(ncols)]
        form = QFormLayout()
        self.combos = {}
        for key, title in COLS:
            cb = QComboBox()
            cb.addItem(tr("— not in file —"), None)
            for i in range(ncols):
                cb.addItem(headers[i] if i < len(headers) and headers[i] else tr("Column {n}", n=i + 1), i)
            if key in mapping:
                cb.setCurrentIndex(cb.findData(mapping[key]))
            cb.currentIndexChanged.connect(self._preview)
            self.combos[key] = cb
            form.addRow(tr(title), cb)
        v.addLayout(form)
        self.header_chk = QRadioButton(tr("First row is a header"))
        self.header_chk.setAutoExclusive(False)
        self.header_chk.setChecked(has_header)
        self.header_chk.toggled.connect(self._preview)
        v.addWidget(self.header_chk)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels([tr(c[1]) for c in COLS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.replace = QRadioButton(tr("Replace the current list"))
        self.append = QRadioButton(tr("Add to the current list"))
        self.replace.setChecked(True)
        row.addWidget(self.replace)
        row.addWidget(self.append)
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        row.addWidget(button(tr("Import"), "import", "primary", slot=self.accept))
        v.addLayout(row)
        self._preview()

    def mapping(self):
        return {k: cb.currentData() for k, cb in self.combos.items() if cb.currentData() is not None}

    def students(self):
        return rows_to_students(self.rows, self.mapping(), self.header_chk.isChecked())

    def _preview(self):
        sts = self.students()
        self.table.setRowCount(min(8, len(sts)))
        for r, st in enumerate(sts[:8]):
            for c, (k, _) in enumerate(COLS):
                self.table.setItem(r, c, QTableWidgetItem(st.get(k, "")))
        self.setWindowTitle(tr("Import class list") + f" — {tr('{n} students', n=len(sts))}")
