"""Step 4 — review exceptions: only the sheets that need a human, with the problem highlighted on the scan.

Corrections (answers, student ID, version) stay pending on screen until the sheet is saved — "Save & next"
(Enter) or Ctrl+S — and Discard throws them away; moving to another sheet with pending corrections asks.
"""
from __future__ import annotations

from collections import Counter

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, Qt, QStringListModel
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QCompleter, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QScrollArea,
                               QSplitter, QVBoxLayout, QWidget)

from ...grading import BLANK, CORRECT, MULTI, WRONG
from ...i18n import tr
from ...settings import SETTINGS
from .. import theme
from ..answer_grid import CHOICE_ROLE, AnswerTable, BubbleDelegate
from ..icons import icon
from ..image_view import SheetView
from ..widgets import (Card, EmptyState, amp, button, confirm, guard, issue_color, issue_icon, issue_summary, label,
                       tool_button)
from .base import ExamTab

FILTERS = [("review", "Needs review"), ("all", "All sheets"), ("error", "Not readable"), ("reviewed", "Reviewed"),
           ("key", "Answer keys")]


def confirm_use_as_key(parent, s, sh) -> bool:
    """'Use sheet 12 as answer key A?' — asked only when it would replace a key that already has answers."""
    v = s.key_version_for(sh)
    have = sum(1 for a in (s.keys.get(v) or []) if a)
    if not have:
        return True
    return confirm(parent, tr("Use sheet {n} as answer key {v}?", n=sh["seq"], v=s.version_label(v)),
                   tr("The current answer key {v} ({k} answers) is replaced by the answers marked on this sheet, and "
                      "every score is recalculated.", v=s.version_label(v), k=have), tr("Use as answer key"))


class ReviewAnswersModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.s = None
        self.sheet = None
        self.flagged = {}  # label -> problem kind

    def setup(self, session, sheet, flagged: dict, grade=None):
        """``sheet`` may be a preview with unsaved corrections; ``grade`` is its grade (None = not graded)."""
        self.beginResetModel()
        self.s, self.sheet, self.flagged = session, sheet, flagged
        self.values = session.choice_values if session else []
        self.labels = [session.choice_labels.get(v, v) for v in self.values] if session else []
        self.mcq = session.mcq_labels if session else set()
        self.grade = grade if sheet else None
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return len(self.s.questions) if (self.s and self.sheet) else 0

    def columnCount(self, parent=QModelIndex()):
        return len(self.values) + 2 if self.s else 0

    def headerData(self, section, orient, role=Qt.ItemDataRole.DisplayRole):
        if orient == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if section == 0:
                return "#"
            if section <= len(self.values):
                return self.labels[section - 1]
            return ""
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        r, c = index.row(), index.column()
        q = self.s.questions[r]
        ans = self.sheet["answers"].get(q.label, "")
        item = self.grade.items[r] if self.grade and r < len(self.grade.items) else None
        if role == CHOICE_ROLE and 1 <= c <= len(self.values):
            if q.label not in self.mcq:
                return None
            v = self.values[c - 1]
            if v not in self.s.choices_for(q.label):
                return None
            on = v in ans
            tone = "primary"
            ring = None
            if item and item.key:
                if on:
                    tone = "correct" if item.status == CORRECT else ("wrong" if item.status in (WRONG, MULTI) else "primary")
                elif v in item.key and item.status in (WRONG, MULTI, BLANK):
                    ring = "correct"
            return {"label": self.labels[c - 1], "on": on, "tone": tone, "ring": ring}
        if role == Qt.ItemDataRole.DisplayRole:
            if c == 0:
                return str(r + 1)
            if c == len(self.values) + 1:
                if q.label not in self.mcq:
                    return ans or "—"
                if item is None or item.status in ("nokey", "dropped"):
                    return ""
                return {CORRECT: "✓", WRONG: "✗", MULTI: "✗", BLANK: "–", "bonus": "★", "partial": "½"}.get(item.status, "")
        if role == Qt.ItemDataRole.ForegroundRole and c == len(self.values) + 1 and item:
            return QColor(SETTINGS["color_correct"] if item.status == CORRECT else
                          SETTINGS["color_wrong"] if item.status in (WRONG, MULTI) else
                          SETTINGS["color_blank"] if item.status == BLANK else theme.C("text3"))
        if role == Qt.ItemDataRole.BackgroundRole and q.label in self.flagged:
            col = QColor(issue_color(self.flagged[q.label]))  # violet = not answered, amber = needs a look
            col.setAlpha(45)
            return col
        if role == Qt.ItemDataRole.ToolTipRole and self.flagged.get(q.label) == "blank":
            return tr("Not answered by the student")
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class ReviewTab(ExamTab):
    def __init__(self, ws):
        super().__init__(ws)
        self.sheet_id = None
        self.show_original = False
        self.edits = None  # unsaved corrections of the sheet on screen: {"sheet", "answers", "code", "version"}
        self._shown_path = None
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 10)
        root.setSpacing(8)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)

        # ---- left: queue
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(4, 4, 8, 4)
        lv.setSpacing(8)
        self.filter = QComboBox()
        for key, text in FILTERS:
            self.filter.addItem(tr(text), key)
        self.filter.currentIndexChanged.connect(lambda _: self.refresh())
        lv.addWidget(self.filter)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Find a student or ID…"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.refresh())
        lv.addWidget(self.search)
        self.count = label("", "small")
        lv.addWidget(self.count)
        self.list = QListWidget()
        self.list.setSpacing(1)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.currentItemChanged.connect(self._list_changed)
        lv.addWidget(self.list, 1)
        left.setMinimumWidth(230)
        left.setMaximumWidth(330)
        split.addWidget(left)

        # ---- centre: scan
        center = QWidget()
        cv = QVBoxLayout(center)
        cv.setContentsMargins(4, 4, 4, 4)
        cv.setSpacing(6)
        tb = QHBoxLayout()
        tb.setSpacing(2)
        self.view = SheetView()
        tb.addWidget(tool_button("zoom_out", tr("Zoom out (Ctrl+wheel)"), lambda: self.view.zoom(1 / 1.25)))
        tb.addWidget(tool_button("zoom_in", tr("Zoom in (Ctrl+wheel)"), lambda: self.view.zoom(1.25)))
        tb.addWidget(tool_button("fit", tr("Fit page"), self.view.fit))
        self.overlay_btn = tool_button("eye", tr("Show/hide marks overlay"), self._toggle_overlay, checkable=True)
        self.overlay_btn.setChecked(True)
        tb.addWidget(self.overlay_btn)
        self.orig_btn = tool_button("image", tr("Show the original scan"), self._toggle_original, checkable=True)
        tb.addWidget(self.orig_btn)
        tb.addSpacing(10)
        self.align_btn = button(tr("Align"), "corners", "ghost",
                                tr("Align by hand: click the four corner squares when automatic alignment failed"),
                                self._align_by_hand)
        tb.addWidget(self.align_btn)
        self.reread_btn = button(tr("Re-read"), "refresh", "ghost", tr("Read sheets again from their saved scans"))
        rmenu = QMenu(self.reread_btn)
        rmenu.addAction(icon("refresh"), tr("Re-read this sheet"), self._reread)
        rmenu.addAction(icon("refresh"), tr("Re-read all sheets of this exam"), lambda: self.ws._reread_all())
        self.reread_btn.setMenu(rmenu)
        tb.addWidget(self.reread_btn)
        self.sens_btn = button("", "tune", "ghost", tr("How strictly marks are read (0-100 %)"), self.open_sensitivity)
        tb.addWidget(self.sens_btn)
        tb.addStretch(1)
        self.pos_label = label("", "small")
        tb.addWidget(self.pos_label)
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        tb.addWidget(tool_button("next" if rtl else "prev", tr("Previous sheet (Ctrl+←)"), lambda: self._step(-1)))
        tb.addWidget(tool_button("prev" if rtl else "next", tr("Next sheet (Ctrl+→)"), lambda: self._step(1)))
        cv.addLayout(tb)
        self.toolbar = tb
        self.corner_banner = label("", "h3")
        self.corner_banner.setStyleSheet(f"background: {theme.C('warning_soft')}; border-radius: 8px; padding: 8px 12px;")
        self.corner_banner.setVisible(False)
        cv.addWidget(self.corner_banner)
        frame = QFrame()
        frame.setProperty("card", "true")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(1, 1, 1, 1)
        fl.addWidget(self.view)
        cv.addWidget(frame, 1)
        self.legend = label("", "small", wrap=True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        cv.addWidget(self.legend)
        self.view.bubbleClicked.connect(self._bubble_clicked)
        self.view.cornersPicked.connect(self._corners_picked)
        split.addWidget(center)
        self.center = center
        self._compact = 0  # toolbar level, see _toolbar_level
        split.splitterMoved.connect(lambda *_: self._fit_toolbar())

        # ---- right: details (scrolls on short screens instead of squeezing the answers under other widgets)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(8, 4, 6, 4)
        rv.setSpacing(10)
        head = QHBoxLayout()
        self.sheet_title = label("", "h2")
        head.addWidget(self.sheet_title, 1)
        self.score = label("", "h3")
        head.addWidget(self.score)
        rv.addLayout(head)
        self.source = label("", "small", wrap=True)
        rv.addWidget(self.source)

        idc = Card(margins=(12, 10, 12, 10), spacing=6)
        idc.add(label(tr("Student"), "statlabel"))
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText(tr("Student ID"))
        self.id_edit.editingFinished.connect(self._id_edited)
        self.completer_model = QStringListModel()
        comp = QCompleter(self.completer_model, self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.activated.connect(self._completer_pick)
        self.id_edit.setCompleter(comp)
        idc.add(self.id_edit)
        self.student_name = label("", "small", wrap=True)
        idc.add(self.student_name)
        self.version_combo = QComboBox()
        self.version_combo.currentIndexChanged.connect(self._version_changed)
        self.version_row = QWidget()
        vr = QHBoxLayout(self.version_row)
        vr.setContentsMargins(0, 0, 0, 0)
        vr.addWidget(label(tr("Version")))
        vr.addWidget(self.version_combo, 1)
        idc.add(self.version_row)
        rv.addWidget(idc)

        self.issues = QListWidget()
        self.issues.setMaximumHeight(118)
        self.issues.setWordWrap(True)
        self.issues.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.issues.itemClicked.connect(self._issue_clicked)
        self.issues_title = label(tr("Problems on this sheet"), "statlabel")
        rv.addWidget(self.issues_title)
        rv.addWidget(self.issues)

        rv.addWidget(label(tr("Answers"), "statlabel"))
        self.answers_model = ReviewAnswersModel()
        self.answers = AnswerTable()
        self.answers.setModel(self.answers_model)
        self.answers.setItemDelegate(BubbleDelegate(self.answers))
        self.answers.verticalHeader().setVisible(False)
        self.answers.verticalHeader().setDefaultSectionSize(28)
        self.answers.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.answers.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.answers.setMinimumHeight(170)
        self.answers.clicked.connect(self._answer_clicked)
        self.answers.answer_typed = self._typed
        self.answers.answer_cleared = lambda r: self._set_answer(r, "")
        rv.addWidget(self.answers, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(right)
        scroll.setMinimumWidth(340)
        scroll.setMaximumWidth(440)
        split.addWidget(scroll)
        split.setStretchFactor(1, 1)
        self.right_panel = scroll

        # ---- action bar: the commands for the sheet on screen, below everything (never over the answers)
        self.action_bar = QFrame()
        self.action_bar.setObjectName("ActionBar")
        ab = QHBoxLayout(self.action_bar)
        ab.setContentsMargins(12, 7, 8, 7)
        ab.setSpacing(8)
        self.bar_icon = QLabel()
        ab.addWidget(self.bar_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.bar_text = label("", "small", wrap=True)
        ab.addWidget(self.bar_text, 1)
        self.key_btn = button(tr("Use as answer key"), "key", slot=self._use_as_key)
        self.delete_btn = button(tr("Delete"), "delete", "danger", tr("Delete this sheet (you can undo it)"),
                                 self._delete)
        self.discard_btn = button(tr("Discard changes"), "undo", None,
                                  tr("Throw away the corrections you made on this sheet"), self._discard_clicked)
        self.accept_btn = button(tr("Accept & next  ⏎"), "check", "primary",
                                 tr("Accept this sheet (saving your corrections) and go to the next one (Enter)"),
                                 self._accept_next)
        self.accept_btn.setMinimumWidth(230)
        for b in (self.key_btn, self.delete_btn):
            ab.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        ab.addSpacing(10)
        for b in (self.discard_btn, self.accept_btn):
            ab.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.action_bar)

        self.empty = EmptyState("ok", tr("Nothing to review"),
                                tr("All sheets were read cleanly. Check the Results tab, or switch the filter to "
                                   "“All sheets” to look at any sheet."))
        self.empty.setVisible(False)
        root.addWidget(self.empty, 1)
        self.split = split

        for seq, slot in (("Ctrl+Right", lambda: self._step(1)), ("Ctrl+Left", lambda: self._step(-1)),
                          ("Return", self._accept_next), ("Enter", self._accept_next),
                          ("Escape", self._cancel_corners), ("Ctrl+=", lambda: self.view.zoom(1.25)),
                          ("Ctrl+-", lambda: self.view.zoom(0.8))):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)

    # ---------------------------------------------------------- session
    def session_changed(self):
        s = self.session
        self.sheet_id = None
        self.edits = None
        self.answers.label_to_value = {lbl.upper(): v for v, lbl in s.choice_labels.items()}
        self.answers.label_to_value.update({v: v for v in s.choice_values})
        self.answers.values = s.choice_values
        entries = [f"{st['code']} — {st['name']}" for st in s.roster.values()]
        self.completer_model.setStringList(entries)
        self._fill_versions()
        self.view.clear_sheet()

    def _fill_versions(self):
        """Version (model) choices: the sheet's version bubbles, or A, B… for sheets without them."""
        s = self.session
        items = [("", tr("— not marked —") if s.has_version_bubbles else tr("— choose —"))] + \
                [(v, tr("Version {v}", v=s.version_label(v))) for v in s.version_values()]
        if [(self.version_combo.itemData(i), self.version_combo.itemText(i))
                for i in range(self.version_combo.count())] == items:
            return
        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        for v, text in items:
            self.version_combo.addItem(text, v)
        self.version_combo.blockSignals(False)

    def open_sensitivity(self):
        from ..reading_dialog import ReadingDialog

        if not self.resolve_unsaved():
            return
        dlg = ReadingDialog(self, self.session)
        if dlg.exec() == ReadingDialog.DialogCode.Accepted and dlg.applied is not None:
            self.mw.toast.show_text(tr("Sensitivity set to {s}%: {n} answer(s) changed.",
                                       s=self.session.reading_sensitivity, n=dlg.applied), "success")
        self._update_sens_btn()

    def _update_sens_btn(self):
        if self.session is not None:
            s = self.session.reading_sensitivity
            text = tr("Sensitivity {s}%", s=s)
            self.sens_btn.setText(text if self._compact == 0 else (f"{s}%" if self._compact == 1 else ""))
            self.sens_btn.setToolTip(text + " — " + tr("How strictly marks are read (0-100 %)"))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_toolbar()

    def _toolbar_level(self, level: int):
        """0: words · 1: Align / Re-read as icons, sensitivity as "50%" · 2: icons only, no "1 / 16" counter."""
        self._compact = level
        self.align_btn.setText("" if level else tr("Align"))
        self.reread_btn.setText("" if level else tr("Re-read"))
        self.pos_label.setVisible(level < 2)
        self._update_sens_btn()

    def _fit_toolbar(self):
        """The scan toolbar uses the first level that fits its column (icons with tooltips, never cut words), and
        a narrow action bar drops its hint text instead of wrapping it into a tall bar."""
        avail = self.center.width() - 8
        for level in (0, 1, 2):
            self._toolbar_level(level)
            self.toolbar.invalidate()  # a nested layout caches its size until the next layout pass
            if level == 2 or self.toolbar.sizeHint().width() <= avail:
                break
        buttons = sum(b.sizeHint().width() + 8 for b in (self.key_btn, self.delete_btn, self.discard_btn,
                                                          self.accept_btn) if not b.isHidden())
        self.bar_text.setVisible(self.action_bar.width() - buttons - 60 >= 240)

    def on_sheet_updated(self, sheet_id):
        if sheet_id == self.sheet_id and self.isVisible():
            self._show_sheet(keep_view=True)
            self._update_list_item(sheet_id)
        else:
            self.mark_dirty()

    def _filtered(self):
        s = self.session
        mode = self.filter.currentData()
        text = self.search.text().strip().lower()
        out = []
        for sh in s.sheets:
            if self.edits and sh["id"] == self.edits["sheet"]:
                out.append(sh)  # the sheet being corrected stays in the list until it is saved
                continue
            if mode == "review" and not s.needs_review(sh):
                continue
            if mode == "error" and sh["status"] != "error":
                continue
            if mode == "reviewed" and not sh.get("reviewed"):
                continue
            if mode == "key" and not sh["is_key"]:
                continue
            if mode == "all" and False:
                continue
            if text and text not in (s.display_name(sh) + " " + (sh.get("student_code") or "") + " " +
                                     str(sh["seq"])).lower():
                continue
            out.append(sh)
        return out

    def _update_legend(self):
        s = self.session

        def sw(color, shape="■"):
            return f"<span style='color:{color}; font-size:11pt;'>{shape}</span>"

        parts = [f"{sw(SETTINGS['color_flag'])} {tr('needs a look')}",
                 f"{sw(SETTINGS['color_blank'])} {tr('not answered')}",
                 f"{sw(SETTINGS['color_correct'], '●')} {tr('correct')}",
                 f"{sw(SETTINGS['color_wrong'], '●')} {tr('wrong')}"]
        if s is not None and s.scope_labels() is not None:
            parts.append(f"{sw('#B9BFCC')} {tr('faded = not in the key (skipped)')}")
        self.legend.setText("&nbsp;&nbsp;·&nbsp;&nbsp;".join(parts))
        self.legend.setToolTip(tr("Amber: needs a look — two answers, an unclear mark, an ID problem.") + "\n" +
                               tr("Violet (dashed): not answered by the student.") + "\n" +
                               tr("Faded: not in the answer key, so it is skipped."))

    def refresh(self):
        s = self.session
        if s is None:
            return
        self._update_sens_btn()
        self._update_legend()
        self._fill_versions()
        sheets = self._filtered()
        keep = self.sheet_id
        self.list.blockSignals(True)
        self.list.clear()
        for sh in sheets:
            self.list.addItem(self._make_item(sh))
        self.list.blockSignals(False)
        n_review = len(s.review_queue())
        self.count.setText(tr("{n} sheet(s) shown · {r} need review", n=len(sheets), r=n_review))
        has_any = bool(s.sheets)
        nothing = self.filter.currentData() == "review" and not sheets and has_any and not self.search.text()
        self.split.setVisible(not nothing)
        self.action_bar.setVisible(not nothing)
        self.empty.setVisible(nothing)
        if not has_any:
            self.view.clear_sheet(tr("No sheets yet — scan or drop files on the Scan tab."))
            self._clear_panel()
            return
        target = 0
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == keep:
                target = i
        if self.list.count():
            self.list.setCurrentRow(target)
            if self.list.currentItem() and self.list.currentItem().data(Qt.ItemDataRole.UserRole) == keep:
                self._show_sheet(keep_view=True)
        else:
            self._clear_panel()
            self.view.clear_sheet(tr("No sheets match this filter."))

    def _make_item(self, sh) -> QListWidgetItem:
        s = self.session
        issues = s.issues(sh)
        qicon = None
        if sh["is_key"]:
            ic, col, sub = "key", "primary", tr("Answer key")
        elif sh["status"] == "error":
            ic, col, sub = "error", "danger", tr("Not readable")
        elif issues and not sh.get("reviewed"):
            qicon = issue_icon(issues[0].kind)  # the most urgent problem sets the icon (violet = only unanswered)
            ic, col = "warn", "warning"
            sub = issues[0].text if len(issues) == 1 else issue_summary(Counter(i.kind for i in issues))
        else:
            ic, col, sub = "ok", "success", tr("Reviewed") if sh.get("reviewed") else tr("OK")
        if self.edits and self.edits["sheet"] == sh["id"]:
            qicon, sub = icon("edit", theme.C("primary")), tr("Unsaved changes") + "  ·  " + sub
        title = f"#{sh['seq']}  {s.display_name(sh)}"
        it = QListWidgetItem(qicon or icon(ic, theme.C(col)), f"{title}\n{sub}")
        it.setData(Qt.ItemDataRole.UserRole, sh["id"])
        it.setToolTip("\n".join(i.text for i in issues) or sub)
        return it

    def _update_list_item(self, sid):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == sid:
                new = self._make_item(self.session.by_id[sid])
                it.setText(new.text())
                it.setIcon(new.icon())
                it.setToolTip(new.toolTip())

    def select_sheet(self, sid):
        if self.session and sid in self.session.by_id:
            sh = self.session.by_id[sid]
            if sh not in self._filtered():
                self.filter.setCurrentIndex(self.filter.findData("all"))
                self.refresh()
            for i in range(self.list.count()):
                if self.list.item(i).data(Qt.ItemDataRole.UserRole) == sid:
                    self.list.setCurrentRow(i)

    def _list_changed(self, cur, prev=None):
        if cur is None:
            return
        sid = cur.data(Qt.ItemDataRole.UserRole)
        if self.edits and self.edits["sheet"] != sid and not self.resolve_unsaved():
            self.list.blockSignals(True)  # Cancel: stay on the sheet with the corrections
            back = prev if prev is not None else next(
                (self.list.item(i) for i in range(self.list.count())
                 if self.list.item(i).data(Qt.ItemDataRole.UserRole) == self.sheet_id), None)
            if back is not None:
                self.list.setCurrentItem(back)
            self.list.blockSignals(False)
            return
        self._cancel_corners()
        self.sheet_id = sid
        self._show_sheet()

    # ------------------------------------------------- unsaved corrections
    def _view_sheet(self, sh: dict | None = None) -> dict | None:
        """The sheet on screen as it will be after saving: the saved sheet plus the pending corrections."""
        sh = sh if sh is not None else self.session.by_id.get(self.sheet_id)
        e = self.edits
        if not sh or not e or e["sheet"] != sh["id"]:
            return sh
        return self.session.preview_sheet(sh, e["answers"], e["code"], e["version"])

    def _edit(self, answers: dict | None = None, code: str | None = None, version: str | None = None):
        """Record a correction of the sheet on screen (kept pending until Save & next / Ctrl+S)."""
        s = self.session
        sh = s.by_id.get(self.sheet_id)
        if not sh:
            return
        if self.edits is None or self.edits["sheet"] != sh["id"]:
            self.edits = {"sheet": sh["id"], "answers": {}, "code": None, "version": None}
        e = self.edits
        for lbl, value in (answers or {}).items():
            if value == sh["answers"].get(lbl, ""):
                e["answers"].pop(lbl, None)  # back to what is saved: nothing to save for it
            else:
                e["answers"][lbl] = value
        if code is not None:
            e["code"] = None if code == (sh.get("student_code") or "") else code
        if version is not None:
            e["version"] = None if version == (sh.get("version") or "") else version
        if not e["answers"] and e["code"] is None and e["version"] is None:
            self.edits = None
        if self.edits and SETTINGS["autosave_edits"]:
            self.save_changes()
            return
        self._show_sheet(keep_view=True, image=False)
        self._update_list_item(sh["id"])
        self.unsaved_state_changed()

    def unsaved_changes(self) -> str:
        e, s = self.edits, self.session
        if not e or s is None:
            return ""
        sh = s.by_id.get(e["sheet"])
        if not sh:  # the sheet was deleted meanwhile
            self.edits = None
            return ""
        changed = [(lbl, sh["answers"].get(lbl, ""), v) for lbl, v in e["answers"].items()]
        if e["code"] is not None:
            changed.append(("Student ID", sh.get("student_code") or "", e["code"]))
        if e["version"] is not None:
            changed.append(("Version", sh.get("version") or "", e["version"]))
        return s.describe_edits(sh, changed)

    @guard("Saving the corrections")
    def save_changes(self) -> bool:
        e, s = self.edits, self.session
        if not e or s is None:
            return True
        sh = s.by_id.get(e["sheet"])
        if sh:
            changed = s.save_sheet_edits(sh["id"], e["answers"], e["code"], e["version"])
            if changed:
                s.db.log_activity("answer_edited", s.describe_edits(sh, changed), s.exam_id)
        self.edits = None
        if sh:
            self._update_list_item(sh["id"])
        self._update_footer()
        self.unsaved_state_changed()
        return True

    def discard_changes(self):
        if not self.edits:
            return
        sid = self.edits["sheet"]
        self.edits = None
        if self.session is not None and sid in self.session.by_id:
            if sid == self.sheet_id:
                self._show_sheet(keep_view=True, image=False)
            self._update_list_item(sid)
        self._update_footer()
        self.unsaved_state_changed()

    def drop_edits(self, sheet_id):
        """The sheet is going away (deleted / scanned again): forget its pending corrections."""
        if self.edits and self.edits["sheet"] == sheet_id:
            self.edits = None
            self._update_footer()
            self.unsaved_state_changed()

    def _discard_clicked(self):
        self.discard_changes()
        self.mw.toast.show_text(tr("Corrections discarded."))

    def _update_footer(self):
        s = self.session
        sh = s.by_id.get(self.sheet_id) if (s is not None and self.sheet_id) else None
        e = self.edits
        pending = bool(e and sh and e["sheet"] == sh["id"])
        paused = self._paused_here()
        if pending:
            n = len(e["answers"]) + (e["code"] is not None) + (e["version"] is not None)
            self.bar_text.setText(tr("{n} unsaved correction(s) on sheet {s}. Enter saves them and moves on; "
                                     "Discard throws them away.", n=n, s=sh["seq"]))
            self.bar_text.setToolTip(self.unsaved_changes())
            accept = tr("Save & continue scanning  ⏎") if paused else tr("Save & next  ⏎")
        else:
            self.bar_text.setText(tr("Click a bubble on the scan or in the answers list to correct it, then press "
                                     "Enter.") if sh else "")
            self.bar_text.setToolTip("")
            accept = tr("Accept & continue scanning  ⏎") if paused else tr("Accept & next  ⏎")
        self.bar_icon.setPixmap(icon("edit" if pending else "info",
                                     theme.C("primary") if pending else theme.C("text3")).pixmap(18, 18))
        self.accept_btn.setText(amp(accept))
        self.accept_btn.setEnabled(sh is not None)
        self.discard_btn.setVisible(pending)
        self.key_btn.setEnabled(bool(sh and sh["status"] == "ok"))
        self.delete_btn.setEnabled(sh is not None)
        if self.action_bar.property("pending") != ("true" if pending else "false"):
            self.action_bar.setProperty("pending", "true" if pending else "false")
            self.action_bar.style().unpolish(self.action_bar)
            self.action_bar.style().polish(self.action_bar)
        self._fit_toolbar()  # the Discard button came or went: room for the hint text changed

    # ------------------------------------------------------------ display
    def _clear_panel(self):
        self.sheet_id = None
        self.sheet_title.setText("")
        self.score.setText("")
        self.source.setText("")
        self.issues.clear()
        self.answers_model.setup(self.session, None, {}, None)
        self._update_footer()

    def _show_sheet(self, keep_view: bool = False, image: bool = True):
        """Show the sheet with any pending corrections. ``image=False``: only the marks changed (keep the scan)."""
        s = self.session
        saved = s.by_id.get(self.sheet_id)
        if not saved:
            self._clear_panel()
            return
        sh = self._view_sheet(saved)
        pending = sh is not saved
        issues = s.issues(sh)
        flagged = {i.label: i.kind for i in issues if i.label and not i.label.startswith("_")}
        scope = s.question_scope(sh.get("version") or "")
        skipped = {q.label for q in s.questions if scope is not None and q.label not in scope}
        self.sheet_title.setText(tr("Sheet {n}", n=sh["seq"]))
        g = s.grade_of(sh) if pending else s.grades.get(sh["id"])
        self.score.setText(f"{g.score:g}/{g.possible:g} · {g.percent:.0f}% · {g.grade}" if g else "")
        self.score.setStyleSheet(f"color: {theme.C('primary')};" if pending else "")
        self.score.setToolTip(tr("Score with your unsaved corrections") if pending else "")
        self.source.setText(f"{sh.get('source') or ''}" + (f"  ·  {tr('page')} {sh['page'] + 1}" if sh.get("page") else ""))
        idx = self.list.currentRow()
        self.pos_label.setText(f"{idx + 1} / {self.list.count()}" if idx >= 0 else "")

        self.id_edit.setText(sh.get("student_code") or "")
        st = s.student_for(sh.get("student_code"))
        if st:
            self.student_name.setText("✓ " + st["name"] + (f"  ·  {st['section']}" if st.get("section") else ""))
            self.student_name.setStyleSheet(f"color: {theme.C('success')};")
        elif s.roster and sh.get("student_code"):
            self.student_name.setText(tr("Not in the class list — type the ID or pick a name"))
            self.student_name.setStyleSheet(f"color: {theme.C('warning')};")
        else:
            self.student_name.setText("" if s.roster else tr("No class list linked to this exam"))
            self.student_name.setStyleSheet(f"color: {theme.C('text3')};")
        self.id_edit.setEnabled(sh["status"] == "ok")
        self.version_row.setVisible(bool(s.version_values()) and s.scoring.use_versions)
        self.version_combo.blockSignals(True)
        self.version_combo.setCurrentIndex(max(0, self.version_combo.findData(sh.get("version") or "")))
        self.version_combo.blockSignals(False)

        self.issues.clear()
        for iss in issues:
            it = QListWidgetItem(issue_icon(iss.kind), iss.text)
            if iss.kind == "blank":
                it.setForeground(QColor(SETTINGS["color_blank"]))
                it.setToolTip(tr("Not answered by the student. Press Enter to accept the sheet as it is, or click "
                                 "the bubble if the scan missed a light mark."))
            it.setData(Qt.ItemDataRole.UserRole, iss.label)
            self.issues.addItem(it)
        if not issues:
            ok = QListWidgetItem(icon("ok", theme.C("success")), tr("No problems found"))
            self.issues.addItem(ok)
        self.issues.setFixedHeight(min(118, 12 + 30 * max(1, len(issues))))
        self.issues_title.setText(tr("Problems on this sheet") + (f"  ({len(issues)})" if issues else ""))

        cur = self.answers.currentIndex()
        self.answers_model.setup(s, sh if sh["status"] == "ok" else None, flagged, g)
        for r, q in enumerate(s.questions):  # questions that are not in the answer key are skipped
            self.answers.setRowHidden(r, q.label in skipped)
        nc = len(s.choice_values)
        self.answers.setColumnWidth(0, 40)
        for c in range(1, nc + 1):
            self.answers.setColumnWidth(c, 34)
        self.answers.horizontalHeader().setSectionResizeMode(nc + 1, QHeaderView.ResizeMode.Stretch)
        if not image and cur.isValid():  # a correction: stay on the row being corrected
            self.answers.setCurrentIndex(self.answers_model.index(cur.row(), cur.column()))
        self.key_btn.setText(tr("Not the answer key") if sh["is_key"] else tr("Use as answer key"))
        self.align_btn.setEnabled(bool(sh.get("image")))
        self.reread_btn.setEnabled(bool(sh.get("image")))
        self._update_footer()

        # image (a correction only redraws the marks: the scan stays where it is)
        use_original = self.show_original or sh["status"] != "ok" or not sh.get("aligned")
        rel = sh.get("image") if use_original else sh.get("aligned")
        path = s.folder / rel if rel else None
        if path is None:
            self._shown_path = None
            self.view.clear_sheet(tr("The page image is not available."))
            return
        if image or path != self._shown_path or self.view._pix is None:
            if not self.view.set_image(str(path)):
                self._shown_path = None
                self.view.clear_sheet(tr("The page image is not available."))
                return
            self._shown_path = path
        if not use_original:
            rt = s.runtime()
            bubbles = {q.label: rt.bubbles.get(q.label, []) for q in s.questions} if rt else {}
            if rt:
                for lbl in rt.id_labels:
                    bubbles[lbl] = rt.bubbles.get(lbl, [])
                if rt.version_label:
                    bubbles[rt.version_label] = rt.bubbles.get(rt.version_label, [])
            answers = dict(sh["answers"])
            code = sh.get("student_code") or ""
            if rt and rt.id_labels:
                digits = code.rjust(len(rt.id_labels), "?") if len(code) <= len(rt.id_labels) else code
                for lbl, ch in zip(rt.id_labels, digits[-len(rt.id_labels):]):
                    answers[lbl] = ch if ch not in "?*" else ""
            if rt and rt.version_label:
                answers[rt.version_label] = sh.get("version") or ""
            statuses, keys = {}, {}
            if g:
                for q, it in zip(s.questions, g.items):
                    statuses[q.label] = it.status
                    keys[q.label] = it.key
            self.view.set_overlay(bubbles, answers, statuses, keys, flagged, skipped)
            self._bubbles = bubbles
        else:
            self._bubbles = {}
        self.view.set_overlay_visible(self.overlay_btn.isChecked() and not use_original)
        if not keep_view:
            first = next((i for i in issues if i.label), None)
            self._focus_label = None
            if first and SETTINGS["review_zoom_to_issue"] and not use_original:
                self._focus_issue(first.label)
            else:
                self.view.fit()
        elif getattr(self, "_focus_label", None) and not use_original:
            rect = SheetView.label_rect(self._bubbles, self._focus_label)
            if rect is not None:
                self.view.focus_on(rect, zoom=False)

    # ----------------------------------------------------------- actions
    def _focus_issue(self, lbl):
        s = self.session
        if lbl == "_id":
            rt = s.runtime()
            rects = [SheetView.label_rect(self._bubbles, l) for l in (rt.id_labels if rt else [])]
            rects = [r for r in rects if r is not None]
            if rects:
                r = rects[0]
                for x in rects[1:]:
                    r = r.united(x)
                self.view.focus_on(r)
            self.id_edit.setFocus()
            self.id_edit.selectAll()
            return
        if lbl == "_version":
            rt = s.runtime()
            rect = SheetView.label_rect(self._bubbles, rt.version_label) if rt and rt.version_label else None
            if rect is not None:
                self.view.focus_on(rect)  # the version bubbles
            else:
                self.view.fit()  # no version bubbles on this sheet: show the whole page
            self.version_combo.setFocus()
            return
        rect = SheetView.label_rect(getattr(self, "_bubbles", {}), lbl)
        self._focus_label = lbl
        self.view.focus_on(rect, zoom=True)
        for r, q in enumerate(s.questions):
            if q.label == lbl:
                self.answers.selectRow(r)
                self.answers.setCurrentIndex(self.answers_model.index(r, 1))
                self.answers.scrollTo(self.answers_model.index(r, 0))
                self.answers.setFocus()

    def _issue_clicked(self, it):
        lbl = it.data(Qt.ItemDataRole.UserRole)
        if lbl:
            self._focus_issue(lbl)
            if lbl == "_version":
                self.version_combo.showPopup()  # pick the version (model) right away

    def _toggle_overlay(self):
        self.view.set_overlay_visible(self.overlay_btn.isChecked())

    def _toggle_original(self):
        self.show_original = self.orig_btn.isChecked()
        self._show_sheet()

    def _step(self, d):
        r = self.list.currentRow() + d
        if 0 <= r < self.list.count():
            self.list.setCurrentRow(r)

    def _answer_clicked(self, index):
        s = self.session
        sh = self._view_sheet()
        c = index.column()
        if not sh or not (1 <= c <= len(s.choice_values)):
            return
        q = s.questions[index.row()]
        v = s.choice_values[c - 1]
        if v not in s.choices_for(q.label):
            return
        cur = sh["answers"].get(q.label, "")
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
            new = cur.replace(v, "") if v in cur else "".join(sorted(cur + v))
        else:
            new = "" if cur == v else v
        self._set_answer(index.row(), new)

    def _bubble_clicked(self, lbl, val):
        s = self.session
        for r, q in enumerate(s.questions):
            if q.label == lbl:
                sh = self._view_sheet()
                if not sh:
                    return
                cur = sh["answers"].get(lbl, "")
                if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
                    new = cur.replace(val, "") if val in cur else "".join(sorted(cur + val))
                else:
                    new = "" if cur == val else val
                self._set_answer(r, new)
                self.answers.selectRow(r)
                return

    def _typed(self, row, value):
        if value not in self.session.choices_for(self.session.questions[row].label):
            return
        self._set_answer(row, value)
        if SETTINGS["review_auto_advance"]:
            s = self.session
            sh = self._view_sheet()
            if not sh:
                return
            labels = [q.label for q in s.questions]
            flagged = sorted({i.label for i in s.issues(sh) if i.label in labels}, key=labels.index)  # sheet order
            nxt = next((labels.index(l) for l in flagged if labels.index(l) > row), None)
            if nxt is not None:
                self._focus_issue(labels[nxt])
            else:
                following = next((r for r in range(row + 1, len(labels)) if not self.answers.isRowHidden(r)), None)
                if following is not None:
                    self.answers.selectRow(following)

    def _set_answer(self, row, value):
        s = self.session
        sh = s.by_id.get(self.sheet_id) if self.sheet_id else None
        if not sh or sh["status"] != "ok":
            return
        q = s.questions[row]
        if q.label in s.mcq_labels:
            value = "".join(sorted(value))
        self._edit(answers={q.label: value})

    def _id_edited(self):
        if not self.sheet_id or self.session.by_id.get(self.sheet_id) is None:
            return
        text = self.id_edit.text().strip()
        if " — " in text:
            text = text.split(" — ")[0].strip()
            self.id_edit.setText(text)
        if text != (self._view_sheet().get("student_code") or ""):
            self._edit(code=text)

    def _completer_pick(self, text):
        code = text.split(" — ")[0].strip()
        self.id_edit.setText(code)
        self._id_edited()

    def _version_changed(self):
        if self.sheet_id and self.session.by_id.get(self.sheet_id) is not None:
            self._edit(version=self.version_combo.currentData() or "")

    def _paused_here(self) -> bool:
        """Is the scanner waiting for this sheet to be checked (live scan, "pause the scanner" mode)?"""
        live = getattr(self.ws.scan_tab, "live", None)
        return bool(live and live.paused_sheet and live.paused_sheet == self.sheet_id)

    def _accept_next(self):
        """Enter: save the corrections on this sheet (if any), mark it reviewed and go to the next one."""
        if not self.sheet_id or self.id_edit.hasFocus() and self.id_edit.completer().popup().isVisible():
            return
        if self.search.hasFocus() or self.filter.hasFocus():
            self.list.setFocus()  # Enter in the search box finds a sheet; it never accepts (or saves) one
            return
        if self.id_edit.hasFocus():
            self._id_edited()
        s = self.session
        sid = self.sheet_id
        if sid not in s.by_id:
            return
        resume = self._paused_here()
        row = self.list.currentRow()
        if self.edits and not self.save_changes():
            return
        if not s.by_id[sid].get("reviewed"):
            s.set_reviewed([sid], True)
            s.db.log_activity("sheet_reviewed", tr("Sheet {n} accepted", n=s.by_id[sid]["seq"]), s.exam_id)
        if self.filter.currentData() == "review":
            self.refresh()
            if self.list.count():
                self.list.setCurrentRow(min(row, self.list.count() - 1))
        else:
            self._update_list_item(sid)
            self._step(1)
        if resume:
            self.ws.scan_tab.live.resume()  # the checked sheet was holding the scanner: feed the next one
            return
        remaining = len(s.review_queue())
        if remaining == 0:
            self.mw.toast.show_text(tr("All sheets reviewed. Results are ready."), "success")

    @guard("Changing the answer key")
    def _use_as_key(self):
        s = self.session
        sh = s.by_id.get(self.sheet_id)
        if not sh or not self.resolve_unsaved(tr("Save your corrections first?")):
            return
        if sh["is_key"]:
            s.unset_key_sheet(sh["id"])
            self.mw.toast.show_text(tr("Sheet {n} is graded as a student again.", n=sh["seq"]))
        elif confirm_use_as_key(self, s, sh):
            v = s.use_as_key(sh["id"])
            self.mw.toast.show_text(tr("Sheet {n} is now answer key {v}.", n=sh["seq"], v=s.version_label(v)), "success")

    @guard("Deleting the sheet")
    def _delete(self):
        s = self.session
        sh = s.by_id.get(self.sheet_id)
        if not sh:
            return
        if SETTINGS["confirm_deletes"] and not confirm(self, tr("Delete sheet {n}?", n=sh["seq"]),
                                                       tr("The scan and its answers will be removed from this exam."),
                                                       tr("Delete"), danger=True):
            return
        self.drop_edits(sh["id"])
        row = self.list.currentRow()
        token = s.delete_sheets([sh["id"]])
        self.refresh()
        if self.list.count():
            self.list.setCurrentRow(min(row, self.list.count() - 1))
        self.ws.offer_undo_delete(s, token, tr("Sheet {n} deleted.", n=sh["seq"]))

    # ----------------------------------------------------- manual align
    def _align_by_hand(self):
        s = self.session
        sh = s.by_id.get(self.sheet_id)
        if not sh or not sh.get("image") or not self.resolve_unsaved():
            return
        self.show_original = True
        self.orig_btn.setChecked(True)
        self._show_sheet()
        self.view.start_corner_mode()
        has_markers = "markers_px" in s.info
        what = tr("the centre of each black corner square") if has_markers else tr("each corner of the page")
        self.corner_banner.setText(tr("Click {w}: top-left, top-right, bottom-right, bottom-left. Esc cancels.", w=what))
        self.corner_banner.setVisible(True)

    def _cancel_corners(self):
        if self.corner_banner.isVisible():
            self.view.cancel_corner_mode()
            self.corner_banner.setVisible(False)

    def _corners_picked(self, corners):
        self.corner_banner.setVisible(False)
        self.show_original = False
        self.orig_btn.setChecked(False)
        self.mw.reread_sheets(self.session.exam_id, [self.sheet_id], corners)
        self.session.db.log_activity("reread", tr("Sheet {n} aligned by hand", n=self.session.by_id[self.sheet_id]["seq"]),
                                     self.session.exam_id)
        self.mw.toast.show_text(tr("Re-reading the sheet with your corner points…"))

    def _reread(self):
        if self.sheet_id and self.sheet_id in self.session.by_id and self.resolve_unsaved():
            sh = self.session.by_id[self.sheet_id]
            if self.mw.reread_sheets(self.session.exam_id, [self.sheet_id], sh.get("corners") or None):
                self.session.db.log_activity("reread", tr("Sheet {n} re-read", n=sh["seq"]), self.session.exam_id)
                self.mw.toast.show_text(tr("Re-reading the sheet…"))
