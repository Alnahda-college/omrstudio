"""Step 5 — results in an Excel-like grid (frozen columns, colour-coded answers, change tracking, copy/export).

Cells edited in the grid (answers, student IDs) stay pending — outlined in blue, scores updated as a
preview — until Save (Ctrl+S); Discard puts the saved values back.
"""
from __future__ import annotations

from PySide6.QtCore import (QAbstractTableModel, QItemSelectionModel, QModelIndex, QPointF, QRectF,
                            QSortFilterProxyModel, Qt, QTimer)
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QPolygonF, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QMenu, QPushButton, QStyledItemDelegate, QTableView, QVBoxLayout, QWidget)

from ...grading import BLANK, BONUS, CORRECT, MULTI, PARTIAL, WRONG
from ...i18n import tr
from ...reports.data import cell_value, result_columns, sheet_status
from ...settings import SETTINGS
from .. import theme
from ..icons import icon
from ..widgets import EmptyState, SaveBar, SearchBox, StatTile, button, confirm, guard, label
from .base import ExamTab

SORT_ROLE = Qt.ItemDataRole.UserRole + 10
CHANGED_ROLE = Qt.ItemDataRole.UserRole + 11
SHEET_ROLE = Qt.ItemDataRole.UserRole + 12
PENDING_ROLE = Qt.ItemDataRole.UserRole + 13


class ResultsModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.s = None
        self.rows = []
        self.cols = []
        self.mode = "answers"
        self.changes = {}
        self.pending = {}  # sheet id -> {"answers": {label: value}, "code": str | None}: edits not saved yet
        self.on_pending = None  # callable: the pending edits changed
        self._views = {}

    def load(self, s, mode):
        self.beginResetModel()
        self.s, self.mode = s, mode
        self.cols = result_columns(s)
        self.rows = [sh for sh in s.sheets if not sh["is_key"]]
        self.changes = s.changes_by_cell()
        for sid in [i for i in self.pending if i not in s.by_id]:
            del self.pending[sid]  # deleted meanwhile
        self._views = {}
        self.endResetModel()

    def view(self, sh):
        """(sheet, grade) as they will be after saving: the saved sheet plus this grid's pending edits."""
        p = self.pending.get(sh["id"])
        if not p:
            return sh, self.s.grades.get(sh["id"])
        if sh["id"] not in self._views:
            pv = self.s.preview_sheet(sh, p["answers"], p["code"])
            self._views[sh["id"]] = (pv, self.s.grade_of(pv))
        return self._views[sh["id"]]

    def pending_field(self, sh, col):
        """The pending new value of this cell, or None."""
        p = self.pending.get(sh["id"])
        if not p:
            return None
        if col.key == "code":
            return p["code"]
        if col.kind == "q":
            return p["answers"].get(self.s.questions[col.index].label)
        return None

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.cols)

    def headerData(self, section, orient, role=Qt.ItemDataRole.DisplayRole):
        if orient == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.cols[section].title
            if role == Qt.ItemDataRole.ToolTipRole and self.cols[section].kind == "q":
                qi = self.cols[section].index
                q = self.s.questions[qi]
                keys = []
                for v in self.s.key_versions():
                    key = self.s.keys.get(v) or []
                    keys.append(self.s.display_answer(key[qi]) if qi < len(key) and key[qi] else "–")
                return tr("Key: {k}", k=" / ".join(keys)) + (f"\n{q.category}" if q.category else "")
        return None

    def flags(self, index):
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        col = self.cols[index.column()]
        sh = self.rows[index.row()]
        if sh["status"] == "ok" and (col.key == "code" or (col.kind == "q" and self.mode == "answers")):
            f |= Qt.ItemFlag.ItemIsEditable
        return f

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        saved = self.rows[index.row()]
        col = self.cols[index.column()]
        s = self.s
        if role == SHEET_ROLE:
            return saved["id"]
        sh, g = self.view(saved)
        pend = self.pending_field(saved, col)
        if role == PENDING_ROLE:
            return pend is not None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole, SORT_ROLE):
            v = cell_value(s, sh, col, self.mode, g)
            if role == SORT_ROLE:
                return v if v is not None else (-1e9 if col.kind in ("num", "pct", "cat") else "")
            if role == Qt.ItemDataRole.EditRole and col.kind == "q":
                return sh["answers"].get(s.questions[col.index].label, "")
            if v is None:
                return ""
            if col.kind == "pct" or col.kind == "cat":
                return f"{v:.1f}"
            if isinstance(v, float):
                return f"{v:g}"
            return str(v)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col.kind in ("num", "pct", "q", "cat") or col.key in ("grade", "result", "version", "seq"):
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeading)
        if role == Qt.ItemDataRole.BackgroundRole:
            if pend is not None:  # edited here, not saved yet
                return theme.qc("primary_soft")
            if col.kind == "q":
                if g:
                    st = g.items[col.index].status
                    base = {CORRECT: SETTINGS["color_correct"], WRONG: SETTINGS["color_wrong"],
                            MULTI: SETTINGS["color_flag"], PARTIAL: SETTINGS["color_flag"]}.get(st)
                    if base:
                        c = QColor(base)
                        c.setAlpha(38 if st == CORRECT else 46)
                        return c
                    if st == BLANK:  # not answered: same violet as on the Review tab
                        c = QColor(SETTINGS["color_blank"])
                        c.setAlpha(40)
                        return c
            if col.key == "result":
                if g:
                    c = QColor(SETTINGS["color_correct"] if g.passed else SETTINGS["color_wrong"])
                    c.setAlpha(30)
                    return c
            if col.key == "status" and (sh["status"] == "error" or s.needs_review(sh)):
                c = QColor(SETTINGS["color_flag"])
                c.setAlpha(40)
                return c
        if role == Qt.ItemDataRole.ForegroundRole:
            if col.key == "name" and not cell_value(s, sh, col, self.mode, g):
                return QColor(theme.C("text3"))
            if saved["id"] in self.pending and col.key in ("score", "percent", "grade", "result"):
                return theme.qc("primary")  # a preview: changes when the edits are saved
        if role == Qt.ItemDataRole.FontRole and (col.key in ("score", "percent", "grade") or pend is not None):
            f = QApplication.font()
            f.setBold(True)
            return f
        if role == Qt.ItemDataRole.ToolTipRole and pend is not None:
            old = (saved.get("student_code") or "") if col.key == "code" else \
                saved["answers"].get(s.questions[col.index].label, "")
            shown = (lambda x: x or "–") if col.key == "code" else (lambda x: s.display_answer(x) or "–")
            return tr("Not saved yet: {a} → {b}", a=shown(old), b=shown(pend)) + "\n" + \
                tr("Press Save (Ctrl+S) to keep it, or Discard.")
        if role in (CHANGED_ROLE, Qt.ItemDataRole.ToolTipRole):
            field = None
            if col.kind == "q":
                field = s.questions[col.index].label
            elif col.key == "code":
                field = "Student ID"
            elif col.key == "version":
                field = "Version"
            ch = self.changes.get((sh["id"], field)) if field else None
            if role == CHANGED_ROLE:
                return bool(ch)
            if ch:
                lines = [tr("Changed by {u} on {d}: {a} → {b}", u=c["user"], d=(c["at"] or "").replace("T", " ")[:16],
                            a=s.display_answer(c["old"]) if col.kind == "q" else (c["old"] or "–"),
                            b=s.display_answer(c["new"]) if col.kind == "q" else (c["new"] or "–")) for c in ch[-5:]]
                return "\n".join(lines)
            if col.key == "name" and not s.student_name(sh) and sh.get("student_code") and s.roster:
                return tr("ID not found in the class list")
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        """An edit in the grid: kept pending (blue) until Save — or saved at once when autosave is on."""
        sh = self.rows[index.row()]
        col = self.cols[index.column()]
        s = self.s
        text = str(value).strip()
        p = self.pending.setdefault(sh["id"], {"answers": {}, "code": None})
        if col.key == "code":
            p["code"] = None if text == (sh.get("student_code") or "") else text
        elif col.kind == "q":
            q = s.questions[col.index]
            if q.label in s.mcq_labels:
                inv = {lbl.upper(): v for v, lbl in s.choice_labels.items()}
                inv.update({v: v for v in s.choice_values})
                allowed = set(s.choices_for(q.label))
                text = "".join(sorted({inv[ch.upper()] for ch in text if ch.upper() in inv} & allowed))
            if text == sh["answers"].get(q.label, ""):
                p["answers"].pop(q.label, None)  # back to the saved answer
            else:
                p["answers"][q.label] = text
        else:
            return False
        if not p["answers"] and p["code"] is None:
            self.pending.pop(sh["id"], None)
        self._views.pop(sh["id"], None)
        r = index.row()
        self.dataChanged.emit(self.index(r, 0), self.index(r, self.columnCount() - 1))
        if self.on_pending:
            self.on_pending()
        return True


class ResultsProxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.mode = "all"
        self.text = ""
        self.setSortRole(SORT_ROLE)

    def set_filter(self, mode=None, text=None):
        if mode is not None:
            self.mode = mode
        if text is not None:
            self.text = text.lower().strip()
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        m = self.sourceModel()
        sh, g = m.view(m.rows[row])
        s = m.s
        if self.mode == "pass" and not (g and g.passed):
            return False
        if self.mode == "fail" and not (g and not g.passed):
            return False
        if self.mode == "review" and not (sh["status"] == "error" or s.needs_review(sh)):
            return False
        if self.text:
            hay = f"{sh.get('student_code') or ''} {s.student_name(sh)} {sh['seq']}".lower()
            if self.text not in hay:
                return False
        return True


class ChangeDelegate(QStyledItemDelegate):
    """Draws an Excel-style corner triangle on cells that were corrected by hand, and a blue frame on cells
    edited here but not saved yet."""

    def paint(self, p: QPainter, opt, index):
        super().paint(p, opt, index)
        if index.data(PENDING_ROLE):
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(theme.qc("primary"), 1.6, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(opt.rect).adjusted(1.5, 1.5, -1.5, -1.5), 3, 3)
            p.restore()
        if index.data(CHANGED_ROLE):
            r = opt.rect
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(SETTINGS["color_flag"]))
            x = r.left() if opt.direction == Qt.LayoutDirection.RightToLeft else r.right()
            dx = 7 if opt.direction == Qt.LayoutDirection.RightToLeft else -7
            p.drawPolygon(QPolygonF([QPointF(x, r.top()), QPointF(x + dx, r.top()), QPointF(x, r.top() + 7)]))
            p.restore()


class GridView(QTableView):
    def __init__(self, owner, whole_rows: bool = False):
        super().__init__()
        self.owner = owner
        self.setItemDelegate(ChangeDelegate(self))
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(30)
        self.setSortingEnabled(True)
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        if whole_rows:  # #, ID and name pick whole student records (Ctrl/Shift+click for several)
            self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed |
                             QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: owner.context_menu(self, pos))
        self.horizontalHeader().setHighlightSections(False)

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.StandardKey.Copy):
            self.owner.copy_selection()
            return
        if e.key() == Qt.Key.Key_Delete and self.state() != QAbstractItemView.State.EditingState:
            self.owner.delete_selected()  # Delete removes the highlighted student records (with Undo)
            return
        super().keyPressEvent(e)


class ResultsTab(ExamTab):
    def __init__(self, ws):
        super().__init__(ws)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 10, 20, 14)
        root.setSpacing(12)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.t_n = StatTile(tr("Graded"), icon_name="list")
        self.t_avg = StatTile(tr("Average"), icon_name="chart", color="primary")
        self.t_med = StatTile(tr("Median"), icon_name="stats", color="primary")
        self.t_hl = StatTile(tr("Highest / lowest"), icon_name="grade", color="success")
        self.t_pass = StatTile(tr("Pass rate"), icon_name="ok", color="success")
        self.t_rev = StatTile(tr("Needs review"), icon_name="flag", color="warning")
        for t in (self.t_n, self.t_avg, self.t_med, self.t_hl, self.t_pass, self.t_rev):
            tiles.addWidget(t)
        root.addLayout(tiles)

        bar = QHBoxLayout()
        self.search = SearchBox(tr("Search name or ID…  (Ctrl+F)"))
        self.search.textChanged.connect(lambda t: self.proxy.set_filter(text=t))
        bar.addWidget(self.search)
        self.filter = QComboBox()
        for k, t in (("all", tr("All students")), ("pass", tr("Passed")), ("fail", tr("Failed")),
                     ("review", tr("Needs review"))):
            self.filter.addItem(t, k)
        self.filter.currentIndexChanged.connect(lambda _: self.proxy.set_filter(mode=self.filter.currentData()))
        bar.addWidget(self.filter)
        bar.addSpacing(10)
        self.mode_group = QButtonGroup(self)
        for k, t, tip in (("answers", tr("Answers"), tr("Show what each student marked")),
                          ("marks", "✓ ✗", tr("Show right / wrong")), ("points", tr("Points"), tr("Show points earned"))):
            b = QPushButton(t)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setChecked(k == "answers")
            b.clicked.connect(lambda _=False, kk=k: self._set_mode(kk))
            self.mode_group.addButton(b)
            bar.addWidget(b)
        bar.addStretch(1)
        self.del_btn = button(tr("Delete"), "delete", "danger", tr("Delete the selected student records (Delete key)"),
                              self.delete_selected)
        self.del_btn.setVisible(False)
        bar.addWidget(self.del_btn)
        exp = button(tr("Export"), "export", "primary")
        m = QMenu(exp)
        m.addAction(icon("pdf"), tr("PDF — results table…"), lambda: self.export_pdf("table"))
        m.addAction(icon("student"), tr("PDF — one page per student…"), lambda: self.export_pdf("students"))
        m.addSeparator()
        m.addAction(icon("excel"), tr("Excel workbook (.xlsx)…"), self._export_xlsx)
        m.addAction(icon("table"), tr("CSV (all columns)…"), lambda: self._export_csv(False))
        m.addAction(icon("school"), tr("Gradebook CSV (ID, name, score)…"), lambda: self._export_csv(True))
        m.addSeparator()
        m.addAction(icon("copy"), tr("Copy everything to clipboard"), self._copy_all)
        exp.setMenu(m)
        bar.addWidget(exp)
        root.addLayout(bar)

        self.model = ResultsModel()
        self.model.on_pending = self._pending_changed
        self.proxy = ResultsProxy()
        self.proxy.setSourceModel(self.model)
        grid = QHBoxLayout()
        grid.setSpacing(0)
        self.frozen = GridView(self, whole_rows=True)
        self.main = GridView(self)
        for v in (self.frozen, self.main):
            v.setModel(self.proxy)
        self.main.setSelectionModel(self.frozen.selectionModel())
        self.frozen.selectionModel().selectionChanged.connect(self._selection_changed)
        self.frozen.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.frozen.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.frozen.setStyleSheet("QTableView { border-top-right-radius: 0; border-bottom-right-radius: 0; }")
        self.main.verticalScrollBar().valueChanged.connect(self.frozen.verticalScrollBar().setValue)
        self.frozen.verticalScrollBar().valueChanged.connect(self.main.verticalScrollBar().setValue)
        self.frozen.horizontalHeader().sortIndicatorChanged.connect(self._sync_sort_from_frozen)
        self.main.horizontalHeader().sortIndicatorChanged.connect(self._sync_sort_from_main)
        self.main.doubleClicked.connect(self._double_clicked)
        self.frozen.doubleClicked.connect(self._double_clicked)
        grid.addWidget(self.frozen)
        grid.addWidget(self.main, 1)
        self.grid_host = QWidget()
        self.grid_host.setLayout(grid)
        root.addWidget(self.grid_host, 1)
        self.empty = EmptyState("table", tr("No results yet"), tr("Scan or import sheets to see marks here."),
                                tr("Go to scanning"), lambda: self.ws.show_tab("scan"))
        root.addWidget(self.empty)
        self.save_bar = SaveBar(self.save_changes, self._discard_clicked, tr("Save corrections"))
        root.addWidget(self.save_bar)
        self.legend = label(tr("Green = correct · Red = wrong · Amber = several marks · Violet = not answered · "
                               "▲ corner = corrected by hand (hover for details) · blue frame = edited, not saved yet. "
                               "Double-click to edit, Ctrl+C to copy. Click #, ID or name to select students "
                               "(Ctrl/Shift for several) and press Delete to remove them."), "small", wrap=True)
        root.addWidget(self.legend)
        sc = QShortcut(QKeySequence("Ctrl+F"), self)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(lambda: (self.search.setFocus(), self.search.selectAll()))
        self._syncing = False

    # ----------------------------------------------------- Save / Discard
    def session_changed(self):
        self.model.pending.clear()
        self.save_bar.show_changes("")

    def unsaved_changes(self) -> str:
        s, pending = self.session, self.model.pending
        if s is None or not pending:
            return ""
        lines = []
        for sid, p in pending.items():
            sh = s.by_id.get(sid)
            if not sh:
                continue
            changed = [(lbl, sh["answers"].get(lbl, ""), v) for lbl, v in p["answers"].items()]
            if p["code"] is not None:
                changed.append(("Student ID", sh.get("student_code") or "", p["code"]))
            name = s.student_name(sh)
            lines.append(s.describe_edits(sh, changed) + (f" ({name})" if name else ""))
        if len(lines) > 4:
            lines = lines[:4] + [tr("…and {n} more", n=len(lines) - 4)]
        return "\n".join(lines)

    def _pending_changed(self):
        n_cells = sum(len(p["answers"]) + (p["code"] is not None) for p in self.model.pending.values())
        if n_cells and SETTINGS["autosave_edits"]:
            # after the cell edit has finished: saving reloads the grid, which must not happen inside the edit
            QTimer.singleShot(0, self.save_changes)
            return
        self.save_bar.show_changes(tr("{n} cell(s) changed on {m} sheet(s). Scores in blue show the result after "
                                      "saving.", n=n_cells, m=len(self.model.pending)) if n_cells else "")
        self.save_bar.text.setToolTip(self.unsaved_changes())
        self.unsaved_state_changed()

    @guard("Saving the corrections")
    def save_changes(self) -> bool:
        s, pending = self.session, self.model.pending
        if s is None or not pending:
            return True
        n = 0
        for sid, p in list(pending.items()):
            sh = s.by_id.get(sid)
            if sh:
                changed = s.save_sheet_edits(sid, p["answers"], p["code"])
                if changed:
                    n += len(changed)
                    s.db.log_activity("answer_edited", s.describe_edits(sh, changed), s.exam_id)
            pending.pop(sid, None)
        self._pending_changed()
        self.refresh()
        if n:
            self.mw.toast.show_text(tr("{n} correction(s) saved.", n=n), "success")
        return True

    def discard_changes(self):
        if not self.model.pending:
            return
        self.model.pending.clear()
        self._pending_changed()
        self.refresh()

    def _discard_clicked(self):
        self.discard_changes()
        self.mw.toast.show_text(tr("Changes discarded."))

    # ------------------------------------------------------------ refresh
    def refresh(self):
        s = self.session
        vpos = self.main.verticalScrollBar().value()
        hpos = self.main.horizontalScrollBar().value()
        self.model.load(s, self.model.mode)
        self._layout_columns()
        self.main.verticalScrollBar().setValue(vpos)
        self.main.horizontalScrollBar().setValue(hpos)
        summ = s.summary()
        graded = [s.grades[sh["id"]] for sh in s.graded_sheets()]
        import statistics

        self.t_n.set(str(summ["graded"]), tr("of {n} sheets", n=summ["sheets"]))
        self.t_avg.set(f"{summ['mean']:.1f}%" if summ["mean"] is not None else "—",
                       tr("{p:g} points", p=round(statistics.mean(g.score for g in graded), 2)) if graded else "")
        self.t_med.set(f"{statistics.median(g.percent for g in graded):.1f}%" if graded else "—")
        self.t_hl.set(f"{summ['high']:.0f}% / {summ['low']:.0f}%" if graded else "—")
        self.t_pass.set(f"{100 * summ['passed'] / len(graded):.0f}%" if graded else "—",
                        tr("{n} passed", n=summ["passed"]) if graded else "")
        self.t_rev.set(str(summ["review"]), tr("open the Review tab") if summ["review"] else tr("all clear"))
        has = bool(self.model.rows)
        self.grid_host.setVisible(has)
        self.legend.setVisible(has)
        self.empty.setVisible(not has)
        if not s.has_key() and has:
            self.info_bar.show_message(tr("No answer key yet, so scores are empty. Enter the key on the Answer key tab."),
                                       "warning", tr("Enter key"), lambda: self.ws.show_tab("key"))
        elif has and s.keys_missing():
            self.info_bar.show_message(tr("Version {v} has no answer key yet, so its sheets have no score.",
                                          v=", ".join(s.version_label(v) for v in s.keys_missing())),
                                       "warning", tr("Enter key"), lambda: self.ws.show_tab("key"))
        self._selection_changed()

    def on_sheet_updated(self, sheet_id):
        if self.isVisible() and self.model.s is self.session:
            for r, sh in enumerate(self.model.rows):
                if sh["id"] == sheet_id:
                    self.model.changes = self.session.changes_by_cell()
                    self.model._views.pop(sheet_id, None)
                    self.model.dataChanged.emit(self.model.index(r, 0),
                                                self.model.index(r, self.model.columnCount() - 1))
                    return
        self.mark_dirty()

    def _layout_columns(self):
        cols = self.model.cols
        n_frozen = sum(1 for c in cols if c.frozen)
        for i, c in enumerate(cols):
            self.frozen.setColumnHidden(i, not c.frozen)
            self.main.setColumnHidden(i, c.frozen)
            w = {"seq": 46, "code": 110, "name": 190, "section": 80, "version": 70, "status": 128}.get(c.key)
            if w is None:
                w = 46 if c.kind == "q" else (78 if c.kind in ("num", "pct", "cat") else 84)
            self.frozen.setColumnWidth(i, w)
            self.main.setColumnWidth(i, w)
        fw = sum(self.frozen.columnWidth(i) for i in range(n_frozen)) + 2 * self.frozen.frameWidth() + 2
        self.frozen.setFixedWidth(fw)

    def _set_mode(self, mode):
        self.model.mode = mode
        self.model.load(self.session, mode)
        self._layout_columns()

    def _sync_sort_from_frozen(self, col, order):
        if not self._syncing:
            self._syncing = True
            self.main.horizontalHeader().setSortIndicator(col, order)
            self._syncing = False

    def _sync_sort_from_main(self, col, order):
        if not self._syncing:
            self._syncing = True
            self.frozen.horizontalHeader().setSortIndicator(col, order)
            self._syncing = False

    # ---------------------------------------------------------- actions
    def _selected_sheet_ids(self):
        rows = {i.row() for i in self.frozen.selectionModel().selectedIndexes()}
        return [self.proxy.index(r, 0).data(SHEET_ROLE) for r in sorted(rows)]

    def _selection_changed(self, *_):
        n = len({i.row() for i in self.frozen.selectionModel().selectedIndexes()})
        self.del_btn.setVisible(n > 0)
        self.del_btn.setText(tr("Delete ({n})", n=n) if n > 1 else tr("Delete"))

    def delete_selected(self):
        """Delete key / Delete button: remove the student records of the highlighted rows."""
        ids = [i for i in self._selected_sheet_ids() if i is not None]
        if not ids:
            return
        sm = self.frozen.selectionModel()
        for r in sorted({i.row() for i in sm.selectedIndexes()}):  # show exactly which rows will go
            sm.select(self.proxy.index(r, 0), QItemSelectionModel.SelectionFlag.Select |
                      QItemSelectionModel.SelectionFlag.Rows)
        self._delete(ids)

    def _double_clicked(self, index):
        col = self.model.cols[self.proxy.mapToSource(index).column()]
        if col.key in ("code",) or col.kind == "q":
            return  # editing handles it
        self._open_in_review(index.data(SHEET_ROLE))

    def _open_in_review(self, sid):
        if self.ws.show_tab("review"):  # asks first about unsaved edits in the grid
            self.ws.review_tab.select_sheet(sid)

    def context_menu(self, view, pos):
        ids = self._selected_sheet_ids()
        if not ids:
            return
        s = self.session
        m = QMenu(self)
        if len(ids) == 1:
            m.addAction(icon("review"), tr("Open in Review"), lambda: self._open_in_review(ids[0]))
            m.addAction(icon("key"), tr("Use as answer key"), lambda: self._use_key(ids[0]))
        m.addAction(icon("check"), tr("Mark as reviewed"), lambda: self._mark_reviewed(ids))
        if s.scoring.use_versions and len(s.key_versions()) > 1:
            vm = m.addMenu(icon("version"), tr("Set version (model)"))
            for v in s.key_versions():
                vm.addAction(tr("Version {v}", v=s.version_label(v)), lambda vv=v: self._set_version(ids, vv))
        m.addAction(icon("refresh"), tr("Re-read from scan"), lambda: self._reread(ids))
        m.addAction(icon("copy"), tr("Copy"), self.copy_selection)
        m.addAction(icon("pdf"), tr("Export as PDF…"), lambda: self.export_pdf("table", selected=True))
        m.addSeparator()
        m.addAction(icon("delete", "#D23B3B"), tr("Delete {n} sheet(s)…", n=len(ids)), lambda: self._delete(ids))
        m.exec(view.viewport().mapToGlobal(pos))

    def _mark_reviewed(self, ids):
        s = self.session
        todo = [i for i in ids if i in s.by_id and not s.by_id[i].get("reviewed")]
        s.set_reviewed(todo, True)
        if todo:
            s.db.log_activity("sheet_reviewed", tr("{n} sheet(s) marked as reviewed", n=len(todo)), s.exam_id)

    def _reread(self, ids):
        s = self.session
        n = self.mw.reread_sheets(s.exam_id, ids)
        if n:
            s.db.log_activity("reread", tr("{n} sheet(s) re-read", n=n), s.exam_id)
            self.mw.toast.show_text(tr("Re-reading {n} sheet(s)…", n=n))

    @guard("Changing the version")
    def _set_version(self, ids, version):
        n = self.session.set_versions(ids, version)
        self.mw.toast.show_text(tr("Version {v} given to {n} sheet(s)", v=self.session.version_label(version), n=n),
                                "success")

    @guard("Changing the answer key")
    def _use_key(self, sid):
        from .review_tab import confirm_use_as_key

        s = self.session
        sh = s.by_id.get(sid)
        if not sh or (sid in self.model.pending and not self.resolve_unsaved(tr("Save your corrections first?"))):
            return
        if not confirm_use_as_key(self, s, sh):
            return
        v = s.use_as_key(sid)
        self.mw.toast.show_text(tr("Sheet {n} is now answer key {v}.", n=sh["seq"], v=s.version_label(v)), "success")

    @guard("Deleting sheets")
    def _delete(self, ids):
        s = self.session
        names = [f"#{s.by_id[i]['seq']}  {s.display_name(s.by_id[i])}" for i in ids if i in s.by_id]
        shown = "\n".join(names[:8]) + (("\n" + tr("…and {n} more", n=len(names) - 8)) if len(names) > 8 else "")
        if SETTINGS["confirm_deletes"] and not confirm(
                self, tr("Delete {n} student record(s)?", n=len(ids)),
                shown + "\n\n" + tr("Their scans and answers are removed from this exam. You can undo this right "
                                    "after."), tr("Delete"), danger=True):
            return
        vpos = self.main.verticalScrollBar().value()
        for sid in ids:
            self.model.pending.pop(sid, None)  # their unsaved edits go with them
            self.ws.review_tab.drop_edits(sid)
        token = s.delete_sheets(ids)
        self.frozen.clearSelection()
        self._pending_changed()
        self.refresh()
        self.main.verticalScrollBar().setValue(vpos)
        self.ws.offer_undo_delete(s, token, tr("{n} student record(s) deleted.", n=len(ids)))

    def _table_text(self, rows, cols, header=True) -> str:
        lines = []
        if header:
            lines.append("\t".join(self.model.cols[c].title for c in cols))
        for r in rows:
            lines.append("\t".join(str(self.proxy.index(r, c).data() or "") for c in cols))
        return "\n".join(lines)

    def copy_selection(self):
        idx = self.frozen.selectionModel().selectedIndexes()
        if not idx:
            return
        rows = sorted({i.row() for i in idx})
        cols = sorted({i.column() for i in idx})
        whole_rows = all(len([i for i in idx if i.row() == r]) >= self.model.columnCount() - 1 for r in rows)
        QApplication.clipboard().setText(self._table_text(rows, cols, header=whole_rows or len(rows) > 1))
        self.mw.toast.show_text(tr("Copied {n} row(s) — paste into Excel with Ctrl+V.", n=len(rows)))

    def _copy_all(self):
        rows = list(range(self.proxy.rowCount()))
        QApplication.clipboard().setText(self._table_text(rows, list(range(self.model.columnCount()))))
        self.mw.toast.show_text(tr("Copied {n} row(s) — paste into Excel with Ctrl+V.", n=len(rows)))

    def _ready_to_export(self) -> bool:
        """Exports use the saved results: unsaved corrections are saved (or discarded) first."""
        return self.resolve_unsaved(tr("Save your corrections before exporting?"))

    def _rows_in_view(self) -> list:
        """Sheet ids in the order shown on screen (current sort, filter and search)."""
        return [self.proxy.index(r, 0).data(SHEET_ROLE) for r in range(self.proxy.rowCount())]

    def screen_order(self, ids: list) -> list:
        """``ids`` sorted the way the grid is sorted now (also students hidden by the search or filter)."""
        col, order = self.proxy.sortColumn(), self.proxy.sortOrder()
        row_of = {sh["id"]: r for r, sh in enumerate(self.model.rows)}
        ids = [i for i in ids if i in row_of]
        if col < 0:
            return sorted(ids, key=lambda i: row_of[i])

        def key(i):
            v = self.model.data(self.model.index(row_of[i], col), SORT_ROLE)
            return (0, v, row_of[i]) if isinstance(v, (int, float)) else (1, str(v).lower(), row_of[i])

        return sorted(ids, key=key, reverse=order == Qt.SortOrder.DescendingOrder)

    @guard("Exporting the PDF")
    def export_pdf(self, kind: str = "table", selected: bool = False):
        """Results as PDF: a results table (one row per student) or one report page per student."""
        from .export_pdf import ResultsPdfDialog

        if not self.model.rows:
            self.info_bar.show_message(tr("No results to export yet."), "info")
            return
        if not self._ready_to_export():
            return
        all_ids = [sh["id"] for sh in sorted(self.model.rows, key=lambda x: (x.get("seq") or 0))]
        dlg = ResultsPdfDialog(self, self.session, kind, all_ids, self._rows_in_view(),
                               [i for i in self._selected_sheet_ids() if i is not None], selected)
        if dlg.exec() == ResultsPdfDialog.DialogCode.Accepted and dlg.path:
            path = dlg.path
            self.info_bar.show_message(tr("Exported to {f}", f=path), "success", tr("Open"),
                                       lambda: __import__("os").startfile(path))

    @guard("Exporting to Excel")
    def _export_xlsx(self):
        from ...reports.excel import export_workbook, default_export_path

        if not self._ready_to_export():
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Export to Excel"), str(default_export_path(self.session, "xlsx")),
                                              tr("Excel workbook") + " (*.xlsx)")
        if not path:
            return
        export_workbook(self.session, path)
        self.session.db.log_activity("export", tr("Excel workbook: {f}", f=path), self.session.exam_id)
        self.info_bar.show_message(tr("Exported to {f}", f=path), "success", tr("Open"),
                                   lambda: __import__("os").startfile(path))

    @guard("Exporting CSV")
    def _export_csv(self, gradebook: bool):
        from ...reports.excel import default_export_path, export_csv

        if not self._ready_to_export():
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Export CSV"),
                                              str(default_export_path(self.session, "csv", "gradebook" if gradebook else "results")),
                                              "CSV (*.csv)")
        if not path:
            return
        export_csv(self.session, path, gradebook)
        self.session.db.log_activity("export", tr("CSV: {f}", f=path), self.session.exam_id)
        self.info_bar.show_message(tr("Exported to {f}", f=path), "success", tr("Open"),
                                   lambda: __import__("os").startfile(path))
