"""Exam workspace: header + step bar (Sheet → Key → Scan → Review → Results → Reports)."""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QInputDialog, QMenu, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from ...i18n import tr
from ...settings import SETTINGS
from .. import theme
from ..icons import icon
from ..widgets import InfoBar, button, confirm, label, tool_button

STEPS = [("sheet", "Answer sheet", "sheet"), ("key", "Answer key", "key"), ("scan", "Scan & import", "scanner"),
         ("review", "Review", "review"), ("results", "Results", "table"), ("reports", "Reports", "chart")]


class ExamWorkspace(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.session = None
        self.setObjectName("Page")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        header = QWidget()
        header.setObjectName("ExamHeader")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(20, 14, 24, 8)
        hl.setSpacing(10)
        back = tool_button("forward" if self.layoutDirection() == Qt.LayoutDirection.RightToLeft else "back",
                           tr("All exams"), lambda: self.mw.go("exams"))
        hl.addWidget(back)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.title = label("", "h2")
        self.meta = label("", "small")
        col.addWidget(self.title)
        col.addWidget(self.meta)
        hl.addLayout(col, 1)
        hl.addWidget(button(tr("Edit details"), "edit", slot=self._edit))
        more = button(tr("More"), "more")
        menu = QMenu(more)
        menu.addAction(icon("duplicate"), tr("Duplicate exam (keep key & settings)").replace("&", "&&"), self._duplicate)
        menu.addAction(icon("folder_open"), tr("Open exam folder"), self._open_folder)
        menu.addAction(icon("tune"), tr("Mark reading sensitivity…"), lambda: self.review_tab.open_sensitivity())
        menu.addAction(icon("refresh"), tr("Re-read all sheets"), self._reread_all)
        menu.addSeparator()
        menu.addAction(icon("archive"), tr("Archive exam"), self._archive)
        menu.addAction(icon("delete", "#D23B3B"), tr("Delete exam…"), self._delete)
        more.setMenu(menu)
        hl.addWidget(more)
        v.addWidget(header)

        bar = QWidget()
        bar.setObjectName("StepBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(16, 0, 16, 0)
        bl.setSpacing(2)
        self.group = QButtonGroup(self)
        self.step_buttons = {}
        self._badges = {}  # step -> (badge text or None, done?)
        for i, (key, text, ic) in enumerate(STEPS):
            b = QPushButton(f"{i + 1}  {tr(text)}".replace("&", "&&"))
            b.setProperty("step", "true")
            b.setCheckable(True)
            b.setIcon(icon(ic))
            b.setIconSize(QSize(17, 17))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.show_tab(k))
            self.group.addButton(b)
            self.step_buttons[key] = b
            bl.addWidget(b)
        bl.addStretch(1)
        v.addWidget(bar)

        from .live_scan import ScanControlBar

        self.scan_bar = ScanControlBar(self)  # visible while the scanner runs, on every tab
        self.info_bar = InfoBar()
        holder = QWidget()
        hv = QVBoxLayout(holder)
        hv.setContentsMargins(20, 8, 20, 0)
        hv.setSpacing(6)
        hv.addWidget(self.scan_bar)
        hv.addWidget(self.info_bar)
        v.addWidget(holder)

        from .key_tab import KeyTab
        from .reports_tab import ReportsTab
        from .results_tab import ResultsTab
        from .review_tab import ReviewTab
        from .scan_tab import ScanTab
        from .sheet_tab import SheetTab

        self.stack = QStackedWidget()
        self.sheet_tab = SheetTab(self)
        self.key_tab = KeyTab(self)
        self.scan_tab = ScanTab(self)
        self.review_tab = ReviewTab(self)
        self.results_tab = ResultsTab(self)
        self.reports_tab = ReportsTab(self)
        self.tabs = {"sheet": self.sheet_tab, "key": self.key_tab, "scan": self.scan_tab, "review": self.review_tab,
                     "results": self.results_tab, "reports": self.reports_tab}
        for t in self.tabs.values():
            self.stack.addWidget(t)
        v.addWidget(self.stack, 1)
        self.current = "sheet"

    # -------------------------------------------------------------- session
    def set_session(self, session, tab: str | None = None):
        if self.session is not session:
            if self.session is not None:
                for sig in (self.session.sheetsChanged, self.session.keyChanged, self.session.examChanged):
                    try:
                        sig.disconnect(self._update_header)
                    except (RuntimeError, TypeError):
                        pass
                try:
                    self.session.sheetUpdated.disconnect(self._update_header)
                except (RuntimeError, TypeError):
                    pass
            self.session = session
            session.sheetsChanged.connect(self._update_header)
            session.keyChanged.connect(self._update_header)
            session.examChanged.connect(self._update_header)
            session.sheetUpdated.connect(self._update_header)
            self.info_bar.hide()
            for t in self.tabs.values():
                t.set_session(session)
        if tab is None:
            tab = self._suggest_tab()
        self._update_header()
        self.show_tab(tab)
        if session._runtime_error or session.runtime() is None:
            self.info_bar.show_message(tr("The answer sheet layout could not be loaded: {e}",
                                          e=session._runtime_error or tr("unknown error")), "error")
        elif "reading" not in (session.exam.get("settings") or {}) and \
                any(sh["status"] == "ok" and not sh["is_key"] for sh in session.sheets):
            self.info_bar.show_message(
                tr("The mark reader was improved: fewer false double answers and fewer doubts. Re-check the sheets "
                   "already scanned in this exam? Your manual corrections are kept."),
                "info", tr("Re-check now"), self._recheck_reading)

    def _suggest_tab(self) -> str:
        s = self.session
        if not s.has_key():
            return "key"
        summ = s.summary()
        if summ["sheets"] == 0:
            return "scan"
        if summ["review"]:
            return "review"
        return "results"

    def show_tab(self, key: str) -> bool:
        """Switch steps. A step with unsaved edits asks Save / Discard / Cancel first; False = stayed."""
        if key not in self.tabs:
            key = "sheet"
        if key != self.current and self.session is not None and not self.tabs[self.current].resolve_unsaved():
            self.step_buttons[self.current].setChecked(True)  # Cancel: stay where the edits are
            return False
        self.current = key
        self.step_buttons[key].setChecked(True)
        tab = self.tabs[key]
        self.stack.setCurrentWidget(tab)
        if hasattr(tab, "activated"):
            tab.activated()
        return True

    # ----------------------------------------------------- unsaved edits
    def unsaved_changes(self) -> str:
        """Edits on any step that are not saved yet ("" = none)."""
        return "\n".join(t.unsaved_changes() for t in self.tabs.values() if t.unsaved_changes())

    def resolve_unsaved(self, title: str | None = None) -> bool:
        """Save / Discard / Cancel for every step holding unsaved edits. False = the user chose to stay."""
        for key, t in self.tabs.items():
            if t.unsaved_changes():
                if key != self.current:
                    self.show_tab(key)  # show the edits being asked about
                if not t.resolve_unsaved(title):
                    return False
        return True

    def update_unsaved_marks(self):
        for key in self.tabs:
            self._set_step_text(key)

    def _set_step_text(self, key: str):
        i = [k for k, *_ in STEPS].index(key) + 1
        badge, ok = self._badges.get(key, (None, False))
        text = f"{i}  " + tr(dict((k, t) for k, t, _ in STEPS)[key]) + (f"  ({badge})" if badge else "")
        unsaved = self.tabs[key].unsaved_changes() if hasattr(self, "tabs") else ""
        b = self.step_buttons[key]
        b.setText((text + ("  ●" if unsaved else "")).replace("&", "&&"))
        b.setToolTip(tr("Unsaved changes: {what}", what=unsaved) if unsaved else "")
        b.setIcon(icon("ok", theme.C("success")) if ok else icon(dict((k, ic) for k, _, ic in STEPS)[key]))

    def _recheck_reading(self):
        s = self.session
        if s is None or not self.resolve_unsaved():
            return
        n = s.apply_reading(s.reading_sensitivity)
        self.mw.toast.show_text(tr("Sheets re-checked: {n} answer(s) changed.", n=n), "success")

    def _reread_all(self):
        s = self.session
        if s is None or not self.resolve_unsaved():
            return
        n = sum(1 for sh in s.sheets if sh.get("image"))
        if not n:
            self.info_bar.show_message(tr("The original page images were not kept, so the sheets cannot be re-read."),
                                       "info")
            return
        if confirm(self, tr("Re-read all {n} sheet(s)?", n=n),
                   tr("Every sheet is read again from its saved scan. Your manual corrections are kept."),
                   tr("Re-read")):
            self.mw.reread_all(s.exam_id)

    def _update_header(self, *_):
        s = self.session
        if s is None:
            return
        self.title.setText(s.name)
        summ = s.summary()
        bits = [s.class_name or tr("No class list"), s.exam.get("exam_date") or "",
                (s.layout or {}).get("name") or ""]
        self.meta.setText("  ·  ".join(b for b in bits if b))
        done, total = s.key_progress()
        missing = s.keys_missing()  # no key at all, or a version (model) still without its key
        key_ok = not missing if s.scoring.key_only else bool(total and done == total)  # empty = skipped on purpose
        self._badges["key"] = ("!" if missing else None, key_ok)
        self._badges["scan"] = (str(summ["sheets"]) if summ["sheets"] else None, False)
        self._badges["review"] = (str(summ["review"]) if summ["review"] else None,
                                  bool(summ["sheets"] and not summ["review"]))
        self.update_unsaved_marks()

    def import_files(self, files: list, first_is_key: bool = False):
        if not self.session or not self.show_tab("scan"):  # Cancel at "Save your changes?": nothing is imported
            return
        self.scan_tab.import_files(files, first_is_key)  # asks the stack's version when it can't be read

    def open_sheet_in_review(self, exam_id: int, sheet_id: int):
        if self.session is None or self.session.exam_id != exam_id:
            if not self.mw.open_exam(exam_id, "review"):
                return
        else:
            self.mw.pages.setCurrentWidget(self)
            if not self.show_tab("review"):
                return
        self.review_tab.refresh()
        self.review_tab.select_sheet(sheet_id)

    def show_paused_sheet(self, live):
        """The scanner stopped at a sheet that needs a check: open it on the Review tab."""
        if live is not None and live.paused_sheet:
            self.open_sheet_in_review(live.exam_id, live.paused_sheet)  # focus lands on the first problem

    def offer_undo_delete(self, session, token, text: str):
        """Inline "deleted · Undo" message after sheets were removed."""
        if not token:
            return

        def undo():
            n = session.restore_sheets(token)
            self.mw.toast.show_text(tr("{n} sheet(s) restored.", n=n), "success")

        self.info_bar.show_message(text, "info", tr("Undo"), undo, timeout_ms=15000)

    # --------------------------------------------------------------- header
    def _edit(self):
        from ..new_exam_dialog import NewExamDialog

        if not self.resolve_unsaved():
            return
        dlg = NewExamDialog(self.mw, exam=self.session.exam)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.session.reload()
            for t in self.tabs.values():
                t.set_session(self.session)
            self._update_header()

    def _duplicate(self):
        from ...examops import duplicate_exam

        if not self.resolve_unsaved(tr("Save your changes before duplicating?")):
            return
        name, ok = QInputDialog.getText(self, tr("Duplicate exam"), tr("Name of the copy:"),
                                        text=tr("{n} (copy)", n=self.session.name))
        if ok and name.strip():
            self.mw.open_exam(duplicate_exam(self.mw.db, self.session.exam_id, name.strip()), "key")

    def _open_folder(self):
        try:
            os.startfile(str(self.session.folder))
        except OSError:
            pass

    def _archive(self):
        if not self.resolve_unsaved():
            return
        self.mw.db.update("exams", self.session.exam_id, {"archived": 1})
        self.mw.db.log_activity("exam_archived", self.session.name, self.session.exam_id)
        self.mw.toast.show_text(tr("Exam archived. Find it under Exams → Show archived."), "success")
        self.mw.go("exams")

    def _delete(self):
        from ...examops import delete_exam

        s = self.session
        if SETTINGS["confirm_deletes"] and not confirm(
                self, tr("Delete “{n}”?", n=s.name),
                tr("All scanned sheets, results and images of this exam will be removed. This cannot be undone."),
                tr("Delete exam"), danger=True):
            return
        if self.mw.watch_exam_id == s.exam_id:
            self.mw.stop_watch()
        live = self.scan_tab.live
        if live is not None and live.active() and live.exam_id == s.exam_id:
            self.scan_tab.abandon_live()  # nothing more may be scanned into a deleted exam
        for t in self.tabs.values():
            t.discard_changes()  # the exam is going away: its unsaved edits go with it
        self.mw.close_exam_session(s.exam_id)
        delete_exam(self.mw.db, self.mw.data_dir, s.exam_id)
        self.session = None
        self.mw.toast.show_text(tr("Exam deleted."), "success")
        self.mw.go("exams")

    def shutdown(self):
        self.scan_tab.shutdown()
