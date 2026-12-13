"""Step 2 — answer key(s), question weights/categories, scoring rules and grade scale.

Everything here is edited on an unsaved draft (``ExamDraft``): grades only change when the user presses
Save, and Discard puts the saved key back. (Settings → "Save edits automatically" saves as you go.)
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QSpinBox, QStyledItemDelegate, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ...grading import ScoringCfg, format_partial, parse_key_text, parse_partial
from ...i18n import tr
from ...session import ExamDraft
from ...settings import SETTINGS
from .. import theme
from ..answer_grid import CHOICE_ROLE, AnswerTable, BubbleDelegate
from ..icons import icon
from ..widgets import Card, DropZone, InfoBar, SaveBar, SplitButton, ToggleSwitch, button, guard, label
from .base import ExamTab


class KeyModel(QAbstractTableModel):
    def __init__(self, tab):
        super().__init__()
        self.tab = tab
        self.s = None
        self.version = "A"
        self.values, self.labels = [], []

    def setup(self, session, version):
        self.beginResetModel()
        self.s = session
        self.version = version
        self.values = session.choice_values
        self.labels = [session.choice_labels.get(v, v) for v in self.values]
        self.mcq = session.mcq_labels
        self.endResetModel()

    # columns: #, choices…, Answer, Points, Partial credit, Category, Rule, Bonus, Drop
    EXTRA = ["answer", "points", "partial", "category", "rule", "bonus", "drop"]

    def nc(self):
        return len(self.values)

    def col_kind(self, c):
        n = self.nc()
        if c == 0:
            return "num"
        if c <= n:
            return "choice"
        return self.EXTRA[c - n - 1]

    def col_of(self, kind):
        return self.nc() + 1 + self.EXTRA.index(kind)

    def rowCount(self, parent=QModelIndex()):
        return len(self.s.questions) if self.s else 0

    def columnCount(self, parent=QModelIndex()):
        return self.nc() + 1 + len(self.EXTRA) if self.s else 0

    def label_to_value(self):
        inv = {lbl.upper(): v for v, lbl in zip(self.values, self.labels)}
        inv.update({v: v for v in self.values})
        return inv

    def key(self):
        k = list(self.s.keys.get(self.version) or [])
        n = len(self.s.questions)
        return (k + [""] * n)[:n]

    def skipped(self, row: int, key: list | None = None) -> bool:
        """Left empty on purpose: the exam checks only questions in the key and this one has no answer."""
        key = self.key() if key is None else key
        q = self.s.questions[row]
        return bool(self.s.scoring.key_only and any(key) and not key[row] and not q.bonus)

    def headerData(self, section, orient, role=Qt.ItemDataRole.DisplayRole):
        if orient == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            kind = self.col_kind(section)
            if kind == "choice":
                return self.labels[section - 1]
            return {"num": "#", "answer": tr("Answer"), "points": tr("Points"), "partial": tr("Partial credit"),
                    "category": tr("Category / objective"), "rule": tr("Rule"), "bonus": tr("Bonus"),
                    "drop": tr("Drop")}[kind]
        if orient == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.ToolTipRole:
            kind = self.col_kind(section)
            return {"points": tr("Points for a correct answer. Click a cell to change it, or select several rows and "
                                 "use “Set points…”."),
                    "partial": tr("Points for a not-fully-correct choice, e.g. B=0.5 or B=0.5, C=0.25"),
                    "bonus": tr("Everyone gets full credit for this question"),
                    "drop": tr("Remove this question from the score"),
                    "rule": tr("Any of: one correct letter is enough. All of: must mark exactly these letters."),
                    "category": tr("Learning objective / topic, used for sub-scores in reports")}.get(kind)
        return None

    def flags(self, index):
        kind = self.col_kind(index.column())
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if kind in ("answer", "points", "partial", "category", "rule"):
            f |= Qt.ItemFlag.ItemIsEditable
        if kind in ("bonus", "drop"):
            f |= Qt.ItemFlag.ItemIsUserCheckable
        return f

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        r, kind = index.row(), self.col_kind(index.column())
        q = self.s.questions[r]
        full = self.key()
        key = full[r]
        if role == CHOICE_ROLE and kind == "choice":
            if q.label not in self.mcq:
                return None
            v = self.values[index.column() - 1]
            if v not in self.s.choices_for(q.label):
                return None
            return {"label": self.labels[index.column() - 1], "on": v in key, "tone": "correct"}
        if role == Qt.ItemDataRole.BackgroundRole:
            if r in self.tab.key_doubts:  # unclear mark on the scanned key sheet: check it
                c = QColor(SETTINGS["color_flag"])
                c.setAlpha(70)
                return c
            if q.dropped or self.skipped(r, full):
                return QColor(theme.C("surface2"))
            if not key and not q.bonus:
                c = QColor(SETTINGS["color_flag"])
                c.setAlpha(26)
                return c
        if role == Qt.ItemDataRole.ToolTipRole and kind in ("num", "answer"):
            if r in self.tab.key_doubts:
                return tr("The mark on the scanned key sheet was unclear. Check this answer.")
            if self.skipped(r, full):
                return tr("No answer in the key: this question is skipped (not graded, not checked, not shown in "
                          "results). Click a bubble to include it.")
        if role == Qt.ItemDataRole.ForegroundRole and kind == "answer" and self.skipped(r, full):
            return QColor(theme.C("text3"))
        if role == Qt.ItemDataRole.FontRole and kind == "answer" and self.skipped(r, full):
            f = QApplication.font()
            f.setItalic(True)
            return f
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            if kind == "num":
                return str(r + 1)
            if kind == "answer":
                if role == Qt.ItemDataRole.DisplayRole and self.skipped(r, full):
                    return tr("skipped")
                return self.s.display_answer(key) if role == Qt.ItemDataRole.DisplayRole else key
            if kind == "points":
                return q.points if role == Qt.ItemDataRole.EditRole else f"{q.points:g}"
            if kind == "partial":
                return format_partial(q.partial, self.s.display_answer)
            if kind == "category":
                return q.category
            if kind == "rule":
                if q.label not in self.mcq:
                    return tr("Exact")
                return tr("All of") if q.mode == "all" else tr("Any of")
        if role == Qt.ItemDataRole.CheckStateRole:
            if kind == "bonus":
                return Qt.CheckState.Checked if q.bonus else Qt.CheckState.Unchecked
            if kind == "drop":
                return Qt.CheckState.Checked if q.dropped else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.TextAlignmentRole and kind in ("num", "answer", "points", "rule"):
            return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.FontRole and kind == "points" and abs(q.points - self.tab.default_points()) > 1e-9:
            f = QApplication.font()
            f.setBold(True)  # weighted questions stand out
            return f
        if role == Qt.ItemDataRole.ForegroundRole and kind == "points" and \
                abs(q.points - self.tab.default_points()) > 1e-9:
            return QColor(theme.C("primary"))
        if role == Qt.ItemDataRole.ForegroundRole and kind == "num":
            return QColor(theme.C("text2"))
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        r, kind = index.row(), self.col_kind(index.column())
        q = self.s.questions[r]
        if kind == "answer":
            text = str(value).strip()
            if q.label in self.mcq:
                inv = {lbl.upper(): v for v, lbl in zip(self.values, self.labels)}
                inv.update({v: v for v in self.values})
                text = "".join(sorted({inv[ch.upper()] for ch in text if ch.upper() in inv}))
            self.set_answer(r, text)
            return True
        if kind == "points":
            try:
                q.points = max(0.0, float(str(value).replace(",", ".")))
            except (TypeError, ValueError):
                return False
        elif kind == "partial":
            q.partial = parse_partial(str(value), self.label_to_value())
        elif kind == "category":
            q.category = str(value).strip()
        elif kind == "rule":
            q.mode = "all" if str(value) in ("all", tr("All of")) else "any"
        elif kind == "bonus" and role == Qt.ItemDataRole.CheckStateRole:
            q.bonus = Qt.CheckState(value) == Qt.CheckState.Checked
        elif kind == "drop" and role == Qt.ItemDataRole.CheckStateRole:
            q.dropped = Qt.CheckState(value) == Qt.CheckState.Checked
        else:
            return False
        self.tab.questions_edited()
        self.dataChanged.emit(self.index(r, 0), self.index(r, self.columnCount() - 1))
        return True

    def set_answer(self, row: int, value: str):
        k = self.key()
        was_empty = not any(k)
        k[row] = value
        self.tab.key_doubts.discard(row)
        self.s.set_key(self.version, k, log_it=False)
        self.tab.key_edited()
        if was_empty != (not any(k)):  # first answer entered / last one removed: "skipped" labels change
            self.layoutChanged.emit()
        else:
            self.dataChanged.emit(self.index(row, 0), self.index(row, self.columnCount() - 1))

    def toggle(self, row: int, col: int, multi: bool):
        q = self.s.questions[row]
        if q.label not in self.mcq:
            return
        v = self.values[col - 1]
        if v not in self.s.choices_for(q.label):
            return
        cur = self.key()[row]
        if multi:
            new = cur.replace(v, "") if v in cur else "".join(sorted(cur + v))
        else:
            new = "" if cur == v else v
        self.set_answer(row, new)


class PointsDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        sb = QDoubleSpinBox(parent)
        sb.setRange(0, 1000)
        sb.setDecimals(2)
        sb.setSingleStep(0.5)
        sb.setFrame(False)
        sb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return sb

    def setEditorData(self, editor, index):
        editor.setValue(float(index.data(Qt.ItemDataRole.EditRole) or 0))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        editor.interpretText()
        model.setData(index, editor.value())


class RuleDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        cb = QComboBox(parent)
        cb.addItem(tr("Any of"), "any")
        cb.addItem(tr("All of"), "all")
        return cb

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(1 if index.data() == tr("All of") else 0)

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentData())


class KeyTab(ExamTab):
    def __init__(self, ws):
        super().__init__(ws)
        self.key_doubts = set()  # rows whose mark on a scanned key sheet was unclear
        self.draft = None  # ExamDraft: the edits on this tab, saved only with Save
        self.version = "A"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 10, 20, 12)
        outer.setSpacing(10)
        root = QHBoxLayout()
        root.setSpacing(16)
        outer.addLayout(root, 1)
        self.save_bar = SaveBar(self.save_changes, self._discard_clicked, tr("Save answer key"))
        outer.addWidget(self.save_bar)

        left = QVBoxLayout()
        left.setSpacing(10)
        top = QHBoxLayout()
        self.title = label(tr("Answer key"), "h2")
        top.addWidget(self.title)
        self.progress = label("", "small")
        top.addWidget(self.progress)
        top.addStretch(1)
        self.version_box = QWidget()
        self.version_lay = QHBoxLayout(self.version_box)
        self.version_lay.setContentsMargins(0, 0, 0, 0)
        self.version_lay.setSpacing(4)
        top.addWidget(self.version_box)
        left.addLayout(top)

        tools = QHBoxLayout()
        self.scan_key_btn = SplitButton(tr("Scan key sheet"), "scanner", "primary",
                                        tr("Put the filled answer key sheet in the scanner and read it straight into "
                                           "the key"), self._scan_key_from_scanner)
        self.scan_key_btn.add_action("scanner", tr("Scan with the scanner"), self._scan_key_from_scanner)
        self.scan_key_btn.add_action("settings", tr("Scan with the scanner's own dialog…"), self._scan_key_driver)
        self.scan_key_btn.add_action("folder_open", tr("Open a scanned key sheet (image or PDF)…"), self._scan_key)
        tools.addWidget(self.scan_key_btn)
        tools.addWidget(button(tr("Paste"), "paste", tip=tr("Paste answers such as ABCDA… or 1-A, 2-C"), slot=self._paste))
        tools.addWidget(button(tr("Import…"), "import", slot=self._import))
        tools.addStretch(1)
        tools.addWidget(button(tr("Set points…"), "points", "ghost",
                               tr("Give a range of questions different points, e.g. 21–30 = 2 points"), self._bulk_points))
        tools.addWidget(button(tr("Category…"), "objectives", "ghost", tr("Set category for the selected questions"),
                               self._bulk_category))
        tools.addWidget(button(tr("Clear"), "clear", "ghost", tr("Clear the answer key"), self._clear))
        left.addLayout(tools)

        self.model = KeyModel(self)
        self.table = AnswerTable()
        self.table.setModel(self.model)
        self.table.setItemDelegate(BubbleDelegate(self.table))
        self.rule_delegate = RuleDelegate(self.table)
        self.points_delegate = PointsDelegate(self.table)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                   QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.clicked.connect(self._clicked)
        self.table.answer_typed = self._typed
        self.table.answer_cleared = lambda r: self.model.set_answer(r, "")
        self.table.is_answer_column = lambda c: self.model.col_kind(c) in ("num", "choice", "answer")
        self.table.setEditTriggers(self.table.editTriggers() | QAbstractItemView.EditTrigger.AnyKeyPressed)
        left.addWidget(self.table, 1)
        hint = label(tr("Click a bubble (Ctrl+click for several correct answers), or select a row and type the "
                        "letters: the cursor moves to the next question."), "small", wrap=True)
        left.addWidget(hint)
        lw = QWidget()
        lw.setLayout(left)
        root.addWidget(lw, 3)

        # side panel
        side = QScrollArea()
        side.setWidgetResizable(True)
        side.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.setMaximumWidth(380)
        side.setMinimumWidth(330)
        sw = QWidget()
        sv = QVBoxLayout(sw)
        sv.setContentsMargins(0, 0, 4, 0)
        sv.setSpacing(12)
        self.drop = DropZone(tr("Drop a filled key sheet"), tr("The bubbles become the answer key."), "key", compact=True)
        self.drop.filesDropped.connect(lambda files: self._read_key_file(files[0]))
        sv.addWidget(self.drop)

        sc = Card()
        sc.add(label(tr("Scoring"), "h3"))
        form = QFormLayout()
        form.setSpacing(9)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.penalty = QDoubleSpinBox()
        self.penalty.setRange(0, 100)
        self.penalty.setSingleStep(0.25)
        self.multi = QComboBox()
        self.multi.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.multi.setMinimumContentsLength(12)
        self.multi.addItem(tr("Wrong (penalty applies)"), "wrong")
        self.multi.addItem(tr("Blank (no credit, no penalty)"), "blank")
        self.negative = ToggleSwitch()
        self.pass_pct = QDoubleSpinBox()
        self.pass_pct.setRange(0, 100)
        self.pass_pct.setSuffix(" %")
        self.decimals = QSpinBox()
        self.decimals.setRange(0, 4)
        self.use_versions = ToggleSwitch()
        self.versions_row_label = label(tr("Several versions (models)"))
        vtip = tr("The exam has several versions (models) with different answers, e.g. A and B. Each version gets "
                  "its own answer key. Sheets with version bubbles are sorted automatically; otherwise choose the "
                  "version of each stack on the Scan step, or of a sheet on the Review tab.")
        self.versions_row_label.setToolTip(vtip)
        self.use_versions.setToolTip(vtip)
        self.version_count = QSpinBox()
        self.version_count.setRange(2, 8)
        self.version_count.setSuffix(" " + tr("versions"))
        self.version_count_label = label(tr("How many versions"))
        self.key_only = ToggleSwitch()
        key_only_label = label(tr("Only questions in the key"))
        tip = tr("Questions you leave empty in the key are skipped: not graded, not flagged on the Review tab and "
                 "not shown in Results or reports. Use it when the exam uses only part of the answer sheet.")
        key_only_label.setToolTip(tip)
        self.key_only.setToolTip(tip)
        form.addRow(self.versions_row_label, self.use_versions)
        form.addRow(self.version_count_label, self.version_count)
        form.addRow(key_only_label, self.key_only)
        form.addRow(tr("Penalty per wrong answer"), self.penalty)
        form.addRow(tr("Two or more marks count as"), self.multi)
        form.addRow(tr("Allow negative totals"), self.negative)
        form.addRow(tr("Pass mark"), self.pass_pct)
        form.addRow(tr("Decimal places"), self.decimals)
        sc.add(form)
        sc.add(button(tr("Grade scale (A, B, C…)"), "grade", slot=self._grade_scale))
        self.totals = label("", "small", wrap=True)
        sc.add(self.totals)
        sv.addWidget(sc)
        sv.addStretch(1)
        nxt = button(tr("Next: scan sheets"), "forward", slot=lambda: self.ws.show_tab("scan"))
        sv.addWidget(nxt)
        side.setWidget(sw)
        root.addWidget(side, 1)

        self._loading = False
        for w in (self.penalty, self.pass_pct):
            w.valueChanged.connect(self._scoring_changed)
        self.decimals.valueChanged.connect(self._scoring_changed)
        self.multi.currentIndexChanged.connect(self._scoring_changed)
        self.negative.toggled.connect(self._scoring_changed)
        self.key_only.toggled.connect(self._key_only_toggled)
        self.use_versions.toggled.connect(self._versions_toggled)
        self.version_count.valueChanged.connect(self._version_count_changed)

        self._autosave = QTimer(self)  # Settings → "Save edits automatically": save shortly after each edit
        self._autosave.setSingleShot(True)
        self._autosave.setInterval(700)
        self._autosave.timeout.connect(lambda: self.save_changes(quiet=True))

    # ------------------------------------------------------------- session
    def session_changed(self):
        s = self.session
        self.key_doubts = set()
        self.draft = ExamDraft(s)
        self.version = self.draft.key_versions()[0]
        self._build_versions()
        self.model.setup(self.draft, self.version)
        self.table.label_to_value = {lbl.upper(): v for v, lbl in s.choice_labels.items()}
        self.table.label_to_value.update({v: v for v in s.choice_values})
        self.table.values = s.choice_values
        self._format_columns()
        self._update_save_bar()

    def _connections(self):
        return super()._connections() + [(self.session.keyChanged, self.sync_draft)]

    def sync_draft(self):
        """The saved key / questions / scoring changed elsewhere (e.g. a key sheet arrived from the scanner):
        follow it at once, keeping any edits made here on top."""
        d = self.draft
        if d is None or not d.stale():
            return
        if d.edited():
            d.rebase()
            self.info_bar.show_message(tr("The saved answer key changed while you were editing (a key sheet was "
                                          "scanned). Your edits are kept on top of it — check them and press "
                                          "Save."), "warning")
        else:
            d.reset()
        self._rebuild()
        self.mark_dirty()

    def _rebuild(self):
        """The draft's versions or questions changed shape: rebuild the version buttons and the grid."""
        if self.version not in self.draft.key_versions():
            self.version = self.draft.key_versions()[0]
        self._build_versions()
        self.model.setup(self.draft, self.version)
        self._format_columns()

    # ----------------------------------------------------- Save / Discard
    def unsaved_changes(self) -> str:
        if self.draft is None:
            return ""
        ch = self.draft.changes()
        return self.draft.summary(ch) if ch else ""

    @guard("Saving the answer key")
    def save_changes(self, quiet: bool = False) -> bool:
        self._autosave.stop()
        if self.draft is None:
            return True
        what = self.unsaved_changes()
        changes = self.draft.save()
        self._update_save_bar()
        self._update_progress()
        if changes and not quiet:
            self.mw.toast.show_text(tr("Saved: {what}", what=what), "success", 3800)
        return True

    def discard_changes(self):
        self._autosave.stop()
        if self.draft is None or not self.draft.edited():
            return
        self.draft.reset()
        self.key_doubts = set()
        self._rebuild()
        self.refresh()

    def _discard_clicked(self):
        self.discard_changes()
        self.mw.toast.show_text(tr("Changes discarded. The saved answer key is shown again."))

    def _edited(self):
        """The draft changed: totals, version marks, save bar, step marker — and autosave when it is on."""
        self.draft.touch()
        self._update_progress()
        self._mark_versions()
        self._update_save_bar()
        if SETTINGS["autosave_edits"]:
            self._autosave.start()

    def _update_save_bar(self):
        self.save_bar.show_changes(self.unsaved_changes())
        self.unsaved_state_changed()

    def _format_columns(self):
        n = self.model.nc()
        m = self.model
        hh = self.table.horizontalHeader()
        self.table.setColumnWidth(0, 46)
        for c in range(1, n + 1):
            self.table.setColumnWidth(c, 38)
        self.table.setColumnWidth(m.col_of("answer"), 70)
        self.table.setColumnWidth(m.col_of("points"), 70)
        self.table.setColumnWidth(m.col_of("partial"), 130)
        hh.setSectionResizeMode(m.col_of("category"), QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(m.col_of("rule"), 80)
        self.table.setColumnWidth(m.col_of("bonus"), 58)
        self.table.setColumnWidth(m.col_of("drop"), 52)
        self.table.setItemDelegateForColumn(m.col_of("rule"), self.rule_delegate)
        self.table.setItemDelegateForColumn(m.col_of("points"), self.points_delegate)

    def _build_versions(self):
        while self.version_lay.count():
            it = self.version_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        d = self.draft
        # the number of versions is chosen here only when the sheet has no version bubbles to define it
        many = d.scoring.use_versions and not d.has_version_bubbles
        self.version_count.setVisible(many)
        self.version_count_label.setVisible(many)
        versions = d.key_versions()
        self.version_box.setVisible(len(versions) > 1)
        if getattr(self, "vgroup", None) is not None:
            self.vgroup.deleteLater()
        self.vgroup = QButtonGroup(self)
        self.version_buttons = {}
        for v in versions:
            b = QPushButton(tr("Version {v}", v=d.version_label(v)))
            b.setCheckable(True)
            b.setChecked(v == self.version)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, vv=v: self._switch_version(vv))
            self.vgroup.addButton(b)
            self.version_lay.addWidget(b)
            self.version_buttons[v] = b
        self._mark_versions()

    def _mark_versions(self):
        """✓ on versions that have a key, ⚠ on the ones still without (their sheets are not graded yet)."""
        d = self.draft
        missing = set(d.keys_missing()) if d.scoring.use_versions else set()
        for v, b in getattr(self, "version_buttons", {}).items():
            if v in missing:
                b.setIcon(icon("warn", theme.C("warning")))
                b.setToolTip(tr("No answers in this version's key yet: its sheets are not graded."))
            else:
                b.setIcon(icon("ok", theme.C("success")))
                b.setToolTip(tr("This version has its answer key."))

    def _switch_version(self, v):
        self.version = v
        self.key_doubts = set()
        self.model.setup(self.draft, v)
        self._format_columns()
        self.refresh()

    def refresh(self):
        d = self.draft
        if d is None:
            return
        self.sync_draft()
        self._loading = True
        sc = d.scoring
        self.penalty.setValue(sc.penalty)
        self.multi.setCurrentIndex(max(0, self.multi.findData(sc.multi_policy)))
        self.negative.setChecked(sc.allow_negative)
        self.pass_pct.setValue(sc.pass_percent)
        self.decimals.setValue(sc.decimals)
        self.use_versions.setChecked(sc.use_versions)
        self.version_count.setValue(max(2, min(8, int(sc.version_count or 2))))
        self.key_only.setChecked(sc.key_only)
        self._loading = False
        self.model.layoutChanged.emit()
        self._update_progress()
        self._mark_versions()
        self._update_save_bar()

    def _update_progress(self):
        s = self.draft
        if s is None:
            return
        done, total = s.key_progress()
        pts = s.total_points(self.version)
        keyed = s.keyed(self.version)
        n_scored = sum(1 for q in s.questions if not q.dropped and (keyed is None or q.label in keyed))
        n_skipped = len(s.questions) - len(keyed) if (keyed is not None and s.scoring.key_only) else 0
        text = tr("{d} of {t} answers entered", d=done, t=total)
        if n_skipped:
            text = tr("{d} questions in the key · {k} skipped", d=len(keyed), k=n_skipped)
        self.progress.setText(text + "  ·  " + tr("total {p:g} points", p=pts))
        self.totals.setText(tr("Total possible: {p:g} points · {n} questions", p=pts, n=n_scored))

    # ------------------------------------------------------------- editing
    def default_points(self) -> float:
        return float(SETTINGS["default_points"] or 1)

    def _clicked(self, index):
        if self.model.col_kind(index.column()) in ("points", "partial", "category", "rule"):
            self.table.edit(index)  # one click is enough to change points etc.
            return
        if self.model.col_kind(index.column()) == "choice":
            multi = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier)
            self.model.toggle(index.row(), index.column(), multi)

    def _typed(self, row, value):
        q = self.draft.questions[row]
        if value not in self.session.choices_for(q.label):
            return
        cur = self.model.key()[row]
        if q.mode == "all" and value not in cur and cur:
            value = "".join(sorted(cur + value))
        self.model.set_answer(row, value)
        if SETTINGS["review_auto_advance"] and row + 1 < self.model.rowCount():
            self.table.setCurrentIndex(self.model.index(row + 1, self.table.currentIndex().column()))

    def key_edited(self):
        self._edited()

    def questions_edited(self):
        """Points, partial credit, categories, rules, bonus or drop changed on the draft."""
        self.model.layoutChanged.emit()
        self._edited()

    def _selected_rows(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedIndexes()})
        return rows or ([self.table.currentIndex().row()] if self.table.currentIndex().isValid() else [])

    def _bulk_points(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedIndexes()})
        dlg = PointsDialog(self, self.draft, rows)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.questions_edited()
            self.info_bar.show_message(dlg.summary + ("" if SETTINGS["autosave_edits"] else
                                                      "  " + tr("Press Save to keep it.")), "info", timeout_ms=6000)

    def _bulk_category(self):
        rows = self._selected_rows()
        if not rows:
            self.info_bar.show_message(tr("Select the questions first (drag or Shift+click rows)."), "info")
            return
        cats = sorted({q.category for q in self.draft.questions if q.category})
        v, ok = QInputDialog.getItem(self, tr("Category"), tr("Category for {n} question(s):", n=len(rows)),
                                     cats or [""], 0, True)
        if ok:
            for r in rows:
                self.draft.questions[r].category = v.strip()
            self.questions_edited()

    def _clear(self):
        from ..widgets import confirm

        if confirm(self, tr("Clear the answer key?"), tr("All answers of this version will be removed."),
                   tr("Clear"), danger=True):
            self.draft.set_key(self.version, [""] * len(self.draft.questions))
            self.key_doubts = set()
            self.model.layoutChanged.emit()
            self._edited()

    def _scoring_changed(self, *_):
        if self._loading:
            return
        sc = ScoringCfg.from_dict(self.draft.scoring.to_dict())
        sc.penalty = self.penalty.value()
        sc.multi_policy = self.multi.currentData()
        sc.allow_negative = self.negative.isChecked()
        sc.pass_percent = self.pass_pct.value()
        sc.decimals = self.decimals.value()
        self.draft.set_scoring(sc)
        self._edited()

    def _versions_toggled(self, on):
        if self._loading:
            return
        d = self.draft
        sc = ScoringCfg.from_dict(d.scoring.to_dict())
        sc.use_versions = on
        d.set_scoring(sc)
        self._rebuild()
        self.refresh()
        self._edited()
        if on:
            how = (tr("Each sheet's version is read from its version bubbles.") if d.has_version_bubbles else
                   tr("Choose the version of each stack on the Scan step (or of a sheet on the Review tab)."))
            self.info_bar.show_message(tr("Enter one answer key per version with the buttons above the key.") + " " +
                                       how, "info", timeout_ms=9000)

    def _version_count_changed(self, n):
        if self._loading:
            return
        d = self.draft
        sc = ScoringCfg.from_dict(d.scoring.to_dict())
        if sc.version_count == n:
            return
        sc.version_count = n
        d.set_scoring(sc)
        self._rebuild()
        self.refresh()
        self._edited()

    def _key_only_toggled(self, on):
        if self._loading:
            return
        d = self.draft
        sc = ScoringCfg.from_dict(d.scoring.to_dict())
        sc.key_only = on
        d.set_scoring(sc)
        self.refresh()
        self._edited()
        if on and d.keyed(self.version) is not None:
            n = len(d.questions) - len(d.keyed(self.version))
            if n:
                self.info_bar.show_message(tr("{n} question(s) without a key answer are now skipped in Review, "
                                              "Results and reports.", n=n), "info", timeout_ms=6000)

    def _grade_scale(self):
        dlg = GradeScaleDialog(self, self.draft.scoring.grade_scale)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            sc = ScoringCfg.from_dict(self.draft.scoring.to_dict())
            sc.grade_scale = dlg.scale()
            self.draft.set_scoring(sc)
            self._edited()

    # ---------------------------------------------------------- key input
    def _scan_key(self):
        from ..widgets import pick_scan_files

        files = pick_scan_files(self)
        if files:
            self._read_key_file(files[0])

    @guard("Scanning the answer key")
    def _scan_key_from_scanner(self):
        """Scan the filled key sheet with the scanner (the same one the Scan step uses) and read it at once."""
        from ...scanning import devices

        if self.ws.scan_tab.live_active():
            self.info_bar.show_message(tr("The scanner is busy with a stack of sheets. Let it finish (or stop it) and "
                                          "then scan the key."), "warning")
            return
        scanners = list(self.ws.scan_tab.scanners)  # already found by the Scan step
        if not scanners:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                scanners = devices.list_scanners(SETTINGS["scan_driver"])
            finally:
                QApplication.restoreOverrideCursor()
        if not scanners:
            self.info_bar.show_message(tr("No scanner was found. Connect and turn on the scanner, then try again — "
                                          "or open a scanned key sheet instead."), "warning", tr("Open a file…"),
                                       self._scan_key)
            return
        chosen = devices.find(scanners, SETTINGS["scanner_id"]) or scanners[0]
        show_ui = bool(SETTINGS["scan_show_driver_ui"])
        if show_ui and chosen.driver != "twain":
            self._scan_key_driver()  # Windows' own scan dialog
            return
        dlg = KeyScanDialog(self, self.session, chosen.id, chosen.name, show_ui=show_ui)
        ok = dlg.exec() == QDialog.DialogCode.Accepted and dlg.path
        path, want_file = dlg.path, dlg.want_file
        dlg.deleteLater()
        if ok:
            try:
                self._read_key_file(path, source=chosen.name)
            finally:
                Path(path).unlink(missing_ok=True)
        elif want_file:
            self._scan_key()

    @guard("Scanning the answer key")
    def _scan_key_driver(self):
        from ...scanning.wia import acquire_with_driver_dialog

        if self.ws.scan_tab.live_active():
            self.info_bar.show_message(tr("The scanner is busy with a stack of sheets. Let it finish (or stop it) and "
                                          "then scan the key."), "warning")
            return
        files = acquire_with_driver_dialog(self.session.folder / "incoming")
        if files:
            try:
                self._read_key_file(files[0], source=tr("scanner dialog"))
            finally:
                Path(files[0]).unlink(missing_ok=True)

    @guard("Reading the answer key")
    def _read_key_file(self, path, source: str | None = None):
        """Read a filled key sheet (scanned now or from a file) into the key; unclear marks are highlighted."""
        from ...engine.loader import iter_pages

        s = self.session
        rt = s.runtime()
        if rt is None:
            raise RuntimeError(tr("The answer sheet layout could not be loaded."))
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            _, gray = next(iter_pages(path))
            res = rt.process(gray, str(path), s.reading_params(), refine=bool(SETTINGS["refine_alignment"]))
        finally:
            QApplication.restoreOverrideCursor()
        if not res.ok:
            self.info_bar.show_message(tr("The key sheet could not be read: {e}", e=tr(res.error)), "error")
            return
        d = self.draft
        version = self.version
        if d.scoring.use_versions and res.version and res.version in d.key_versions():
            version = res.version
        answers = [res.answers.get(q.label, "") for q in d.questions]
        before = list(d.keys.get(version) or [])
        before_source = d.sources.get(version)
        flag = float(s.reading_params()["flag"])
        doubts = {i for i, q in enumerate(d.questions)
                  if float(((res.fields or {}).get(q.label) or {}).get("c", 99)) < flag}
        where = tr("scanned with {s}", s=source) if source else Path(str(path)).name
        d.set_key(version, answers, source=("key_scanned" if source else "key_imported", where))
        if version != self.version:
            self._switch_version(version)
        self.key_doubts = doubts
        self.model.layoutChanged.emit()
        self._edited()
        blanks = sum(1 for a in answers if not a)
        multi = sum(1 for a in answers if len(a) > 1)
        msg = tr("Answer key {v} read: {n} answers.", v=s.version_label(version), n=len(answers) - blanks)
        if blanks:
            msg += " " + (tr("{b} question(s) left empty in the key will be skipped.", b=blanks) if d.scoring.key_only
                          else tr("{b} question(s) were blank — click to fill them.", b=blanks))
        if multi:
            msg += " " + tr("{m} question(s) have several correct answers.", m=multi)
        if doubts:
            msg += " " + tr("Check Q{q}: the mark on the key sheet was unclear (highlighted).",
                            q=", ".join(str(i + 1) for i in sorted(doubts)[:10]))
        if not SETTINGS["autosave_edits"]:
            msg += " " + tr("Check it, then press Save.")

        def undo():
            d.set_key(version, before)
            if before_source:
                d.sources[version] = before_source
            else:
                d.sources.pop(version, None)
            self.key_doubts = set()
            self.model.layoutChanged.emit()
            self._edited()

        warn = bool(doubts) or (blanks and not d.scoring.key_only)
        self.info_bar.show_message(msg, "warning" if warn else "success", tr("Undo"), undo)

    def _paste(self):
        dlg = PasteKeyDialog(self, self.draft)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.draft.set_key(self.version, dlg.result_key, source=("key_imported", tr("pasted")))
            self.key_doubts = set()
            self.model.layoutChanged.emit()
            self._edited()

    @guard("Importing the answer key")
    def _import(self):
        from ...roster_io import read_table

        path, _ = QFileDialog.getOpenFileName(self, tr("Import answer key"), "",
                                              tr("Spreadsheets") + " (*.xlsx *.csv *.txt)")
        if not path:
            return
        rows = read_table(path)
        parts = []
        for r in rows:
            cells = [c for c in r if c]
            if len(cells) >= 2 and cells[0].isdigit():
                parts.append(f"{cells[0]}-{cells[1]}")
            elif len(cells) == 1:
                parts.append(cells[0])
        text = ", ".join(parts) if any("-" in p for p in parts) else " ".join(parts)
        dlg = PasteKeyDialog(self, self.draft, text)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.draft.set_key(self.version, dlg.result_key, source=("key_imported", Path(path).name))
            self.key_doubts = set()
            self.model.layoutChanged.emit()
            self._edited()


class KeyScanDialog(QDialog):
    """Scans one sheet — the filled answer key — with the scanner and hands back the image file."""

    def __init__(self, tab, session, device_id: str, device_name: str, show_ui: bool = False):
        super().__init__(tab)
        self.tab, self.s = tab, session
        self.device_id, self.device_name = device_id, device_name
        self.show_ui = show_ui  # TWAIN: the scanner's own window first
        self.path = None
        self.want_file = False
        self.cancelled = False
        self.thread = None
        self.setWindowTitle(tr("Scan the answer key"))
        self.setMinimumWidth(500)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 16)
        v.setSpacing(12)
        v.addWidget(label(tr("Scan the answer key"), "h2"))
        v.addWidget(label(tr("Put the filled answer key sheet in the document feeder or on the glass of {s}. The "
                             "bubbles become the key; questions left empty are skipped.", s=device_name),
                          "subtitle", wrap=True))
        self.info_bar = InfoBar()
        v.addWidget(self.info_bar)
        self.status = label(tr("Connecting to the scanner…"))
        v.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        v.addWidget(self.bar)
        row = QHBoxLayout()
        row.addWidget(button(tr("Open a file instead…"), "folder_open", "ghost", slot=self._file_instead))
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        self.retry_btn = button(tr("Try again"), "refresh", "primary", slot=self._start)
        self.retry_btn.setVisible(False)
        row.addWidget(self.retry_btn)
        v.addLayout(row)
        QTimer.singleShot(0, self._start)

    def _start(self):
        from ...scanning import devices

        if self.thread is not None and self.thread.isRunning():
            return
        self.info_bar.hide()
        self.retry_btn.setVisible(False)
        self.bar.setVisible(True)
        self.status.setText(tr("Connecting to the scanner…"))
        g = self.frameGeometry()
        # owned by the tab, so closing this dialog never destroys a thread that is still talking to the scanner
        self.thread = devices.make_scan_thread(self.device_id, self.s.folder / "incoming", SETTINGS["scan_dpi"],
                                               SETTINGS["scan_color"], SETTINGS["scan_feeder"], False, self.tab,
                                               max_pages=1, flatbed_fallback=True, show_ui=self.show_ui,
                                               parent_rect=[g.x(), g.y(), g.width(), g.height()])
        self.thread.status.connect(self._status)
        self.thread.pageScanned.connect(self._got_page)
        self.thread.finishedScan.connect(self._finished)
        self.thread.start()

    def _status(self, key, n):
        if not self.cancelled:
            self.status.setText(tr(key, n=n))

    def _got_page(self, path):
        if self.cancelled:
            Path(path).unlink(missing_ok=True)
            return
        self.path = path

    def _finished(self, pages, error):
        if self.cancelled:
            return
        if self.path:
            self.accept()
            return
        self.bar.setVisible(False)
        self.status.setText("")
        self.info_bar.show_message(tr(error) if error else tr("Nothing was scanned. Check that the key sheet is in "
                                                              "the scanner."), "error")
        self.retry_btn.setVisible(True)

    def _file_instead(self):
        self.want_file = True
        self.reject()

    def reject(self):
        self.cancelled = True
        if self.thread is not None and self.thread.isRunning():
            self.thread.stop()  # finishes after the current page; its file is removed
        super().reject()


class PointsDialog(QDialog):
    """Give a range of questions their own points (e.g. 1-20 = 1 point, 21-30 = 2 points)."""

    def __init__(self, parent, session, rows: list):
        super().__init__(parent)
        self.s = session
        self.summary = ""
        n = len(session.questions)
        self.setWindowTitle(tr("Set points"))
        self.setMinimumWidth(420)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 16)
        v.setSpacing(12)
        v.addWidget(label(tr("Set points for a range of questions"), "h2"))
        v.addWidget(label(tr("Repeat for each range: e.g. questions 1–20 = 1 point, then 21–30 = 2 points."),
                          "subtitle", wrap=True))
        form = QFormLayout()
        self.first = QSpinBox()
        self.last = QSpinBox()
        for sb in (self.first, self.last):
            sb.setRange(1, n)
        self.first.setValue(rows[0] + 1 if rows else 1)
        self.last.setValue(rows[-1] + 1 if rows else n)
        self.points = QDoubleSpinBox()
        self.points.setRange(0, 1000)
        self.points.setDecimals(2)
        self.points.setSingleStep(0.5)
        self.points.setValue(session.questions[self.first.value() - 1].points)
        rng = QHBoxLayout()
        rng.addWidget(self.first)
        rng.addWidget(label(tr("to")))
        rng.addWidget(self.last)
        rng.addWidget(button(tr("All"), slot=lambda: (self.first.setValue(1), self.last.setValue(n))))
        form.addRow(tr("Questions"), rng)
        form.addRow(tr("Points each"), self.points)
        v.addLayout(form)
        self.total = label("", "h3")
        v.addWidget(self.total)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        row.addWidget(button(tr("Apply"), "check", "primary", slot=self._apply))
        v.addLayout(row)
        for w in (self.first, self.last, self.points):
            w.valueChanged.connect(self._update)
        self._update()

    def _range(self):
        a, b = sorted((self.first.value(), self.last.value()))
        return a, b

    def _update(self, *_):
        a, b = self._range()
        over = {q.label: self.points.value() for i, q in enumerate(self.s.questions) if a <= i + 1 <= b}
        old_total, new_total = self.s.total_points(), self.s.total_points(points=over)  # keyed questions only
        self.total.setText(tr("Total possible: {a:g} → {b:g} points", a=old_total, b=new_total))

    def _apply(self):
        a, b = self._range()
        for i in range(a - 1, b):
            self.s.questions[i].points = self.points.value()
        self.summary = tr("Questions {a}–{b} are now worth {p:g} point(s) each.", a=a, b=b, p=self.points.value())
        self.accept()


class PasteKeyDialog(QDialog):
    def __init__(self, parent, session, text: str = ""):
        super().__init__(parent)
        self.s = session
        self.result_key = []
        self.setWindowTitle(tr("Paste answer key"))
        self.setMinimumSize(560, 420)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.addWidget(label(tr("Paste answer key"), "h2"))
        v.addWidget(label(tr("Any of these formats work: ABCDA…  ·  A B C D  ·  1-A, 2-C, 3-B  ·  one answer per "
                             "line. Use - for a question without a key."), "subtitle", wrap=True))
        self.edit = QPlainTextEdit(text)
        v.addWidget(self.edit, 1)
        self.preview = label("", "small", wrap=True)
        v.addWidget(self.preview)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        row.addWidget(button(tr("Use this key"), "check", "primary", slot=self._ok))
        v.addLayout(row)
        self.edit.textChanged.connect(self._parse)
        self._parse()

    def _parse(self):
        choices = list(self.s.choice_labels.items())
        pairs = [(lbl, v) for v, lbl in choices] + [(v, v) for v, _ in choices]
        self.result_key = parse_key_text(self.edit.toPlainText(), len(self.s.questions), pairs)
        n = sum(1 for k in self.result_key if k)
        shown = " ".join(f"{i + 1}:{self.s.display_answer(k) or '–'}" for i, k in enumerate(self.result_key[:30]))
        self.preview.setText(tr("{n} of {t} answers recognised.", n=n, t=len(self.result_key)) + "\n" + shown +
                             (" …" if len(self.result_key) > 30 else ""))

    def _ok(self):
        if not any(self.result_key):
            self.preview.setText(tr("No answers were recognised. Check the format."))
            return
        self.accept()


class GradeScaleDialog(QDialog):
    def __init__(self, parent, scale):
        super().__init__(parent)
        self.setWindowTitle(tr("Grade scale"))
        self.setMinimumSize(380, 420)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.addWidget(label(tr("Grade scale"), "h2"))
        v.addWidget(label(tr("A student gets the first grade whose minimum percentage they reach."), "subtitle", wrap=True))
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([tr("Minimum %"), tr("Grade")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        for mn, g in sorted(scale, key=lambda x: -float(x[0])):
            self._add(mn, g)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(button(tr("Add"), "add", slot=lambda: self._add(0, "")))
        row.addWidget(button(tr("Remove"), "delete", slot=lambda: self.table.removeRow(self.table.currentRow())))
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        row.addWidget(button(tr("Save"), "check", "primary", slot=self.accept))
        v.addLayout(row)

    def _add(self, mn, g):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(f"{float(mn):g}"))
        self.table.setItem(r, 1, QTableWidgetItem(str(g)))

    def scale(self):
        out = []
        for r in range(self.table.rowCount()):
            try:
                mn = float(self.table.item(r, 0).text())
                g = self.table.item(r, 1).text().strip()
                if g:
                    out.append([mn, g])
            except (AttributeError, ValueError):
                continue
        return sorted(out, key=lambda x: -x[0]) or [[0, "F"]]
