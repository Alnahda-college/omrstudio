"""Live scanning: feeds scanner pages into an exam and handles sheets that need a check in one of two ways.

* ``pause`` — the scanner is held right after a sheet with a problem (unclear mark, two answers, an
  unanswered question, an ID problem…; never a wrong answer). The sheet opens on the Review tab;
  "Accept & continue scanning" (Enter) or **Continue** feeds the next sheet. This is the "stop on
  exception" mode of dedicated OMR scanners.
* ``end`` — the scanner never stops; every problem is collected and listed when the stack is finished.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ...i18n import tr
from ...scanning.twain import STATUS_UI
from ...settings import SETTINGS
from .. import theme
from ..icons import icon
from ..widgets import StatTile, button, issue_icon, issue_summary, label

log = logging.getLogger(__name__)


class LiveScan(QObject):
    """One scanner run for one exam (the scanner thread is a TWAIN or WIA scan thread, or a stand-in in tests)."""

    changed = Signal()
    pausedOnSheet = Signal(int)  # sheet id the scanner stopped at ("pause" mode)
    finished = Signal()

    def __init__(self, mw, exam_id: int, thread, mode: str, first_is_key: bool = False, version: str = ""):
        super().__init__()
        self.mw, self.exam_id, self.thread = mw, exam_id, thread
        self.mode = mode
        self.first_is_key = first_is_key
        self.version = version  # the stack's version (model) when several versions share the exam
        self.pages = 0
        self.pending: set = set()  # scanned files waiting to be read
        self.sheet_ids: list = []
        self.problem_ids: list = []  # sheets that needed a check when they were read
        self.paused_sheet = None
        self.pause_error = ""
        self.held = False
        self.stopping = False
        self.scanner_done = False
        self.done = False
        self.done_at = 0.0
        self.error = ""
        self.feeding = False
        self.ui_open = False  # the scanner's own window is open (TWAIN "Scanner dialog…")
        self.page_times: list = []  # when each page arrived, for the speed shown while scanning
        thread.step_mode = mode == "pause"
        thread.pageScanned.connect(self._page_scanned)
        thread.status.connect(self._status)
        thread.finishedScan.connect(self._scanner_finished)

    # ------------------------------------------------------------- state
    @property
    def session(self):
        return self.mw.session(self.exam_id)

    @property
    def state(self) -> str:
        if self.done:
            return "done"
        if self.stopping:
            return "stopping"
        if self.paused_sheet is not None or self.pause_error:
            return "paused"
        if self.held:
            return "held"
        if not self.feeding:
            return "connecting"
        if self.thread.step_mode and self.pending:
            return "reading"
        return "scanning"

    def active(self) -> bool:
        return not self.done

    def open_problems(self) -> list:
        """Sheets of this run that still need a check (fixed or deleted ones drop out)."""
        try:
            s = self.session
        except LookupError:  # the exam was deleted meanwhile
            return []
        out = []
        for sid in self.sheet_ids:
            sh = s.by_id.get(sid)
            if sh and not sh["is_key"] and (sh["status"] == "error" or s.needs_review(sh)):
                out.append(sid)
        return out

    def rate(self) -> float:
        """Pages per minute (median of the recent gaps, so one pause at a problem sheet does not spoil it)."""
        recent = self.page_times[-13:]
        gaps = sorted(b - a for a, b in zip(recent, recent[1:]))
        if len(gaps) < 2:
            return 0.0
        median = gaps[len(gaps) // 2]
        return 60.0 / median if median > 0 else 0.0

    def text(self) -> str:
        st = self.state
        try:
            s = self.session
        except LookupError:
            return tr("Stopping the scanner after the current page…")
        n_sheets = len(self.sheet_ids)
        if st == "connecting":
            if self.ui_open:
                return tr("The scanner's own window is open: choose the settings there and press Scan. Sheets are "
                          "read here as they come in.")
            return tr("Connecting to the scanner…")
        if st == "stopping":
            return tr("Stopping the scanner after the current page…")
        if st == "paused":
            if self.pause_error:
                return tr("Scanner paused: {e}", e=self.pause_error)
            sh = s.by_id.get(self.paused_sheet)
            if not sh:
                return tr("Scanner paused. Press Continue to scan the next sheet.")
            counts = s.issue_counts(sh)
            what = issue_summary(counts) or tr("checked")
            return tr("Scanner paused at sheet #{n} ({who}): {what}. Fix it on the Review tab, then press "
                      "Continue or Enter.", n=sh["seq"], who=s.display_name(sh), what=what)
        if st == "held":
            return tr("Scanner paused. Press Continue to scan the next sheet.")
        problems = len(self.open_problems())
        if st == "reading":
            base = tr("Checking sheet {n}…", n=self.pages)
        else:
            base = tr("Scanning… {n} sheet(s) so far", n=n_sheets)
        if self.rate():
            base += "  ·  " + tr("{r} pages/min", r=f"{self.rate():.0f}")
        if self.version:
            base = tr("Version {v}", v=s.version_label(self.version)) + "  ·  " + base
        if problems:
            base += "  ·  " + (tr("{p} to review at the end", p=problems) if self.mode == "end"
                               else tr("{p} need a check", p=problems))
        return base

    # ----------------------------------------------------------- control
    def start(self):
        self.thread.start()
        self.changed.emit()

    def set_mode(self, mode: str):
        self.mode = mode
        self.thread.step_mode = mode == "pause"
        if mode == "end" and self.state == "reading":
            self.thread.release()
        self.changed.emit()

    def hold(self):
        self.held = True
        self.thread.hold()
        self.changed.emit()

    def resume(self):
        self.paused_sheet = None
        self.pause_error = ""
        self.held = False
        self.thread.resume()
        self.changed.emit()

    def rescan(self):
        """Delete the sheet the scanner stopped at and feed it again (it must be back on top of the stack)."""
        sid = self.paused_sheet
        s = self.session
        if sid and sid in s.by_id:
            seq = s.by_id[sid]["seq"]
            s.delete_sheets([sid], log_it=False)
            s.db.log_activity("sheet_rescanned", tr("Sheet {n} deleted to be scanned again", n=seq), self.exam_id)
        for lst in (self.sheet_ids, self.problem_ids):
            if sid in lst:
                lst.remove(sid)
        self.resume()

    def stop(self):
        if self.done:
            return
        self.stopping = True
        self.paused_sheet = None
        self.pause_error = ""
        self.held = False
        self.thread.stop()
        self.changed.emit()

    # ------------------------------------------------------------ events
    def _status(self, key: str, n: int):
        if key.startswith("Scanning page"):
            self.feeding = True
        elif key == STATUS_UI:
            self.ui_open = True
        self.changed.emit()

    def _page_scanned(self, path: str):
        self.feeding = True
        self.pages += 1
        self.page_times.append(time.monotonic())
        name = Path(path).name
        self.pending.add(name)
        first = self.first_is_key and self.pages == 1
        n = self.mw.import_files(self.exam_id, [path], first_is_key=first, delete_source=True, quiet=True)
        if not n:  # the layout could not be loaded: nothing will come back for this page
            self.pending.discard(name)
            self.error = tr("This exam's answer sheet layout could not be loaded. Check it on the Sheet tab.")
            self.stop()
        self.changed.emit()

    def sheet_stored(self, row: dict):
        """A page of this run was read and stored (called on the GUI thread)."""
        name = row.get("source") or ""
        if name not in self.pending:
            return
        self.pending.discard(name)
        s = self.session
        sid = row["id"]
        sh = s.by_id.get(sid, row)
        self.sheet_ids.append(sid)
        problem = not sh.get("is_key") and (sh.get("status") == "error" or s.needs_review(sh))
        if problem:
            self.problem_ids.append(sid)
        if problem and self.mode == "pause" and not self.stopping:
            self.paused_sheet = sid  # the scanner keeps waiting (step mode) until resume()
            self.changed.emit()
            self.pausedOnSheet.emit(sid)
        else:
            self.thread.release()
        self._check_done()
        self.changed.emit()

    def job_failed(self, name: str):
        if name not in self.pending:
            return
        self.pending.discard(name)
        if self.mode == "pause" and not self.stopping:
            self.pause_error = tr("a page could not be read ({f}).", f=name)
        else:
            self.thread.release()
        self._check_done()
        self.changed.emit()

    def _scanner_finished(self, pages: int, error: str):
        self.scanner_done = True
        if error:
            self.error = tr(error)
        if pages:
            what = tr("{n} page(s) scanned", n=pages)
            if self.version:
                what += " · " + tr("version {v}", v=self.version)
            driver = getattr(self.thread, "driver", "")
            if driver:
                what += f" · {driver}"
            if self.rate():
                what += " · " + tr("{r} pages/min", r=f"{self.rate():.0f}")
            self.mw.db.log_activity("scan", what, self.exam_id)
        self._check_done()
        self.changed.emit()

    def _check_done(self):
        if self.scanner_done and not self.pending and not self.done:
            self.done = True
            self.done_at = time.monotonic()
            self.paused_sheet = None
            self.held = False
            self.finished.emit()


class ScanControlBar(QFrame):
    """Shown under the step bar while the scanner runs: what it is doing, and Pause / Continue / Stop."""

    def __init__(self, ws):
        super().__init__()
        self.ws = ws
        self.live = None
        self.setObjectName("ScanBar")
        self.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 10, 8)
        lay.setSpacing(10)
        self.ic = QLabel()
        lay.addWidget(self.ic, 0, Qt.AlignmentFlag.AlignTop)
        self.text = label("", wrap=True)
        lay.addWidget(self.text, 1)
        self.show_btn = button(tr("Show sheet"), "review", "ghost", tr("Open the sheet the scanner stopped at"),
                               self._show_sheet)
        self.rescan_btn = button(tr("Scan it again"), "rescan", "ghost",
                                 tr("Delete this sheet and scan it again. Put it back on top of the stack first."),
                                 self._rescan)
        self.pause_btn = button(tr("Pause"), "pause", slot=self._pause_or_continue)
        self.stop_btn = button(tr("Stop"), "stop", "danger", tr("Stop the scanner. Sheets already scanned are kept."),
                               self._stop)
        for b in (self.show_btn, self.rescan_btn, self.pause_btn, self.stop_btn):
            lay.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)

    def attach(self, live: LiveScan | None):
        if self.live is not None:
            try:
                self.live.changed.disconnect(self.update_view)
            except (RuntimeError, TypeError):
                pass
        self.live = live
        if live is not None:
            live.changed.connect(self.update_view)
        self.update_view()

    def update_view(self):
        live = self.live
        if live is None or live.done:
            self.setVisible(False)
            return
        st = live.state
        paused = st in ("paused", "held")
        tone = "warning" if st == "paused" else ("primary" if not paused else "text2")
        bg = {"warning": theme.C("warning_soft"), "primary": theme.C("primary_soft")}.get(tone, theme.C("surface2"))
        self.setStyleSheet(f"QFrame#ScanBar {{ background: {bg}; border: 1px solid {theme.C(tone)}55; "
                           f"border-radius: 10px; }} QLabel {{ color: {theme.C('text')}; }}")
        self.ic.setPixmap(icon("pause" if paused else "scanner", theme.C(tone)).pixmap(20, 20))
        self.text.setText(live.text())
        self.pause_btn.setText(tr("Continue scanning") if paused else tr("Pause"))
        self.pause_btn.setIcon(icon("play" if paused else "pause",
                                    theme.C("on_primary") if paused else None))
        self.pause_btn.setProperty("kind", "primary" if paused else "")
        self.pause_btn.style().unpolish(self.pause_btn)
        self.pause_btn.style().polish(self.pause_btn)
        self.pause_btn.setEnabled(st not in ("stopping", "connecting"))
        on_sheet = st == "paused" and live.paused_sheet is not None
        self.rescan_btn.setVisible(on_sheet)
        self.show_btn.setVisible(on_sheet)
        self.stop_btn.setEnabled(st != "stopping")
        self.setVisible(True)

    def _pause_or_continue(self):
        if self.live is None:
            return
        if self.live.state in ("paused", "held"):
            if not self.ws.review_tab.resolve_unsaved():  # corrections typed on the paused sheet: save or not?
                return
            self.live.resume()
        else:
            self.live.hold()

    def _show_sheet(self):
        if self.live and self.live.paused_sheet:
            self.ws.show_paused_sheet(self.live)

    def _rescan(self):
        if self.live:
            self.ws.review_tab.drop_edits(self.live.paused_sheet)  # that sheet is deleted and scanned again
            self.live.rescan()

    def _stop(self):
        if self.live:
            self.live.stop()


class ScanSummaryDialog(QDialog):
    """Shown when a scan run ends: how many sheets were read and which ones still need a check."""

    def __init__(self, parent, live: LiveScan):
        super().__init__(parent)
        self.live = live
        self.chosen = None
        s = live.session
        self.setWindowTitle(tr("Scanning finished"))
        self.setMinimumSize(640, 460)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 16)
        v.setSpacing(12)
        problems = live.open_problems()
        students = [sid for sid in live.sheet_ids if sid in s.by_id and not s.by_id[sid]["is_key"]]
        keys = [sid for sid in live.sheet_ids if sid in s.by_id and s.by_id[sid]["is_key"]]
        v.addWidget(label(tr("Scanning finished"), "title"))
        sub = tr("{n} sheet(s) scanned.", n=len(students))
        if live.rate():
            sub += " " + tr("Speed: {r} pages per minute.", r=f"{live.rate():.0f}")
        if keys:
            sub += " " + tr("The answer key sheet was recognised.")
        if live.error:
            sub += " " + tr("The scanner stopped: {e}", e=live.error)
        v.addWidget(label(sub, "subtitle", wrap=True))
        tiles = QHBoxLayout()
        unread = [sid for sid in problems if s.by_id[sid]["status"] == "error"]
        tiles.addWidget(StatTile(tr("Scanned"), str(len(students)), icon_name="scanner"))
        tiles.addWidget(StatTile(tr("Need a check"), str(len(problems) - len(unread)), icon_name="flag",
                                 color="warning"))
        tiles.addWidget(StatTile(tr("Not readable"), str(len(unread)), icon_name="error", color="danger"))
        v.addLayout(tiles)

        self.table = QTableWidget(len(problems), 3)
        self.table.setHorizontalHeaderLabels(["#", tr("Student"), tr("Problems")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for r, sid in enumerate(problems):
            sh = s.by_id[sid]
            issues = s.issues(sh)
            cells = [str(sh["seq"]), s.display_name(sh),
                     compact_problems(s, issues) if sh["status"] == "ok" else (sh.get("error") or tr("Not readable"))]
            for c, val in enumerate(cells):
                it = QTableWidgetItem(val)
                it.setData(Qt.ItemDataRole.UserRole, sid)
                if c == 2 and issues:
                    it.setIcon(issue_icon(issues[0].kind))
                    it.setToolTip("\n".join(i.text for i in issues))
                self.table.setItem(r, c, it)
        self.table.doubleClicked.connect(self._review_selected)
        if problems:
            v.addWidget(label(tr("Sheets that need a check (double-click to open one):"), "h3"))
            v.addWidget(self.table, 1)
        else:
            self.table.setVisible(False)
            ok = label(tr("No problems: every sheet was read cleanly."), "h3")
            ok.setStyleSheet(f"color: {theme.C('success')};")
            v.addWidget(ok)
            v.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("Close"), slot=self.reject))
        if problems:
            row.addWidget(button(tr("Review now"), "review", "primary", slot=self._review_first))
        else:
            row.addWidget(button(tr("See results"), "table", "primary", slot=self._results))
        v.addLayout(row)

    def _review_first(self):
        rows = self.table.selectionModel().selectedRows()
        r = rows[0].row() if rows else 0
        self.chosen = ("review", self.table.item(r, 0).data(Qt.ItemDataRole.UserRole))
        self.accept()

    def _review_selected(self, index):
        self.chosen = ("review", self.table.item(index.row(), 0).data(Qt.ItemDataRole.UserRole))
        self.accept()

    def _results(self):
        self.chosen = ("results", None)
        self.accept()


def compact_problems(s, issues) -> str:
    """'Two answers: Q5, Q6 · Not answered: Q20, Q24 · ID 905420 is not in the class list'."""
    names = {"multi": tr("Two answers"), "uncertain": tr("Unclear"), "blank": tr("Not answered")}
    labels = [q.label for q in s.questions]
    grouped, parts = {}, []
    for i in issues:  # already sorted most urgent first
        if i.kind in names and i.label in labels:
            if i.kind not in grouped:
                grouped[i.kind] = []
                parts.append(i.kind)
            grouped[i.kind].append(tr("Q{n}", n=labels.index(i.label) + 1))
        else:
            parts.append(i.text)
    sep = tr(", ")  # Arabic uses its own comma
    return " · ".join(f"{names[p]}: {sep.join(grouped[p])}" if p in grouped else p for p in parts)


def alert_sound():
    """A short system sound so the operator looks up when the scanner stops."""
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        pass


def problem_color(sheet_counts) -> QColor:
    return QColor(SETTINGS["color_blank"] if set(sheet_counts) == {"blank"} else SETTINGS["color_flag"])
