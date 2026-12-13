"""Step 3 — scan with a scanner (TWAIN or WIA, feeder/duplex), drag & drop files, hot folder, live progress.

When a scanned sheet needs a check the scanner either pauses at it or keeps going and lists every
problem at the end (``scan_on_problem``); see ``live_scan.py``. Scanners are found on a worker thread
(``ScannerSearch``) because asking the TWAIN drivers takes a moment.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QThread, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
                               QHBoxLayout, QHeaderView, QProgressBar, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ...i18n import tr
from ...scanning import devices
from ...settings import SETTINGS
from .. import theme
from ..icons import icon
from ..widgets import (Card, DropZone, Segmented, ToggleSwitch, button, collect_files, confirm, guard, issue_summary,
                       label, tool_button)
from .base import ExamTab
from .live_scan import LiveScan, ScanSummaryDialog, alert_sound, problem_color

log = logging.getLogger(__name__)

MODE_HINT = {
    "pause": "The scanner stops at a sheet with an unclear mark, two answers, an unanswered question or an ID "
             "problem. Fix it on the Review tab and press Enter to scan on. Wrong answers never stop it.",
    "end": "The scanner never stops. Sheets that need a check are collected and listed when the stack is finished.",
}
DRIVER_HINT = {
    "twain": "Fast continuous scanning with the scanner's TWAIN driver. Load the sheets face-up (as your scanner "
             "expects) and press Scan.",
    "wia": "Windows WIA driver: the scanner stops after every page, so big stacks take longer. For full speed install "
           "your scanner maker's software (its TWAIN driver), then press ⟳.",
    "wia_chosen": "WIA driver (chosen in Settings → Scanning): the scanner stops after every page. “Automatic” uses "
                  "the faster TWAIN driver when your scanner has one.",
}


class ScannerSearch(QThread):
    """Finds the scanners (WIA devices and TWAIN drivers) without freezing the window."""

    found = Signal(object)  # list[devices.Scanner]

    def __init__(self, driver: str, refresh: bool, parent=None):
        super().__init__(parent)
        self.driver, self.refresh = driver, refresh

    def run(self):
        try:
            import pythoncom

            pythoncom.CoInitialize()  # WIA is COM, and this is not the GUI thread
        except Exception:
            pass
        try:
            found = devices.list_scanners(self.driver, self.refresh)
        except Exception:
            log.exception("looking for scanners failed")
            found = []
        self.found.emit(found)


class ScanTab(ExamTab):
    def __init__(self, ws):
        super().__init__(ws)
        self.scan_thread = None
        self.live = None  # the running scanner session (LiveScan)
        self._scanners_loaded = False
        self.scanners: list = []  # devices.Scanner, in the order of the scanner list
        self._search = None
        self._search_gen = 0
        self._searching = False
        SETTINGS.on_change(self._setting_changed)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 10, 20, 16)
        root.setSpacing(14)

        top = QGridLayout()
        top.setSpacing(14)
        # scanner card
        sc = Card()
        hdr = QHBoxLayout()
        ic = label()
        ic.setPixmap(icon("scanner", theme.C("primary")).pixmap(24, 24))
        hdr.addWidget(ic)
        hdr.addWidget(label(tr("Scan with your scanner"), "h3"), 1)
        hdr.addWidget(tool_button("refresh", tr("Look for scanners again"), lambda: self._load_scanners(True)))
        sc.add(hdr)
        form = QFormLayout()
        form.setSpacing(8)
        self.scanner = QComboBox()
        self.scanner.setMinimumWidth(240)
        self.scanner.currentIndexChanged.connect(self._update_scanner_hint)
        self.dpi = QComboBox()
        for d in (150, 200, 300):
            self.dpi.addItem(f"{d} dpi", d)
        self.dpi.setCurrentIndex(max(0, self.dpi.findData(SETTINGS["scan_dpi"])))
        self.feeder = ToggleSwitch(SETTINGS["scan_feeder"])
        self.duplex = ToggleSwitch(SETTINGS["scan_duplex"])
        form.addRow(tr("Scanner"), self.scanner)
        form.addRow(tr("Resolution"), self.dpi)
        form.addRow(tr("Document feeder"), self.feeder)
        form.addRow(tr("Both sides"), self.duplex)
        self.mode = Segmented([
            ("pause", tr("Pause the scanner"), "pause", tr(MODE_HINT["pause"])),
            ("end", tr("Review at the end"), "at_end", tr(MODE_HINT["end"]))], SETTINGS["scan_on_problem"])
        self.mode.changed.connect(self._mode_changed)
        form.addRow(tr("Sheet with a problem"), self.mode)
        sc.add(form)
        self.mode_hint = label(tr(MODE_HINT[self.mode.value()]), "small", wrap=True)
        sc.add(self.mode_hint)
        row = QHBoxLayout()
        self.scan_btn = button(tr("Scan"), "scanner", "primary", slot=lambda: self._scan())
        self.scan_btn.setProperty("kind", "primary")
        row.addWidget(self.scan_btn)
        self.driver_btn = button(tr("Scanner dialog…"), "settings", "ghost", tr("Use the scanner's own settings window"),
                                 lambda: self._driver_dialog())
        row.addWidget(self.driver_btn)
        row.addStretch(1)
        sc.add(row)
        self.scanner_hint = label("", "small", wrap=True)
        sc.add(self.scanner_hint)
        top.addWidget(sc, 0, 0)

        # drop card
        dc = QVBoxLayout()
        self.drop = DropZone(tr("Drag & drop scans or PDFs here"),
                             tr("…or click to choose files. Multi-page PDFs and TIFFs are split into sheets "
                                "automatically."))
        self.drop.filesDropped.connect(self._import)
        dc.addWidget(self.drop, 1)
        r2 = QHBoxLayout()
        r2.addWidget(button(tr("Import a whole folder…"), "folder_open", slot=self._import_folder))
        r2.addStretch(1)
        dc.addLayout(r2)
        holder = QWidget()
        holder.setLayout(dc)
        top.addWidget(holder, 0, 1)
        top.setColumnStretch(0, 1)
        top.setColumnStretch(1, 1)
        root.addLayout(top)

        opts = Card(soft=True, margins=(16, 10, 16, 10))
        orow = QHBoxLayout()
        self.first_key = ToggleSwitch(False)
        orow.addWidget(self.first_key)
        orow.addWidget(label(tr("The first sheet of the next batch is the answer key")))
        orow.addSpacing(24)
        self.watch = ToggleSwitch(False)
        self.watch.toggled.connect(self._toggle_watch)
        orow.addWidget(self.watch)
        orow.addWidget(label(tr("Hot folder")))
        self.watch_path = label(SETTINGS["watch_folder"] or tr("(no folder)"), "small")
        orow.addWidget(self.watch_path)
        orow.addWidget(tool_button("folder_open", tr("Choose the folder your scanner/copier saves to"),
                                   self._choose_watch))
        orow.addStretch(1)
        self.sens_btn = button("", "tune", "ghost", tr("How strictly marks are read (0-100 %)"),
                               lambda: self.ws.review_tab.open_sensitivity())
        orow.addWidget(self.sens_btn)
        opts.add(orow)
        # several versions (models): which version the next stack is (sheets without version bubbles)
        self.version_row = QWidget()
        vrow = QHBoxLayout(self.version_row)
        vrow.setContentsMargins(0, 6, 0, 0)
        vic = label()
        vic.setPixmap(icon("version", theme.C("primary")).pixmap(20, 20))
        vrow.addWidget(vic)
        vrow.addWidget(label(tr("Version (model) of the next sheets"), "h3"))
        self.batch_version = QComboBox()
        self.batch_version.setMinimumWidth(220)
        self.batch_version.activated.connect(self._batch_version_chosen)
        vrow.addWidget(self.batch_version)
        self.version_hint = label("", "small", wrap=True)
        vrow.addWidget(self.version_hint, 1)
        opts.add(self.version_row)
        root.addWidget(opts)

        prog = Card(margins=(16, 12, 16, 12))
        prow = QHBoxLayout()
        self.status = label(tr("Ready. Scan, or drop files to start."), "h3")
        prow.addWidget(self.status, 1)
        self.cancel_btn = button(tr("Stop"), "stop", "danger", slot=self._cancel)
        self.cancel_btn.setVisible(False)
        prow.addWidget(self.cancel_btn)
        prog.add(prow)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.setVisible(False)
        prog.add(self.bar)
        self.feed = QTableWidget(0, 6)
        self.feed.setHorizontalHeaderLabels([tr("#"), tr("File"), tr("Student"), tr("Score"), tr("Status"), ""])
        self.feed.verticalHeader().setVisible(False)
        self.feed.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.feed.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.feed.setShowGrid(False)
        self.feed.setAlternatingRowColors(True)
        hh = self.feed.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.feed.doubleClicked.connect(self._open_feed_row)
        prog.add(self.feed)
        root.addWidget(prog, 1)

        bottom = QHBoxLayout()
        bottom.addWidget(label(tr("Tip: grayscale 200 dpi, “blank page removal” off. Sheets can go in upside down."),
                               "small"))
        bottom.addStretch(1)
        bottom.addWidget(button(tr("Next: review"), "forward", slot=lambda: self.ws.show_tab("review")))
        root.addLayout(bottom)

    # ------------------------------------------------------------- refresh
    def activated(self):
        super().activated()
        if not self._scanners_loaded:
            self._load_scanners()
        active = self.mw.watcher.active() and self.mw.watch_exam_id == (self.session.exam_id if self.session else None)
        self.watch.blockSignals(True)
        self.watch.setChecked(active)
        self.watch.blockSignals(False)

    def _fill_batch_versions(self):
        s = self.session
        versions = s.key_versions() if s.scoring.use_versions else []
        self.version_row.setVisible(len(versions) > 1)
        if len(versions) < 2:
            return
        if s.batch_version and s.batch_version not in versions:
            s.batch_version = ""
        self.batch_version.blockSignals(True)
        self.batch_version.clear()
        if s.has_version_bubbles:
            self.batch_version.addItem(icon("eye"), tr("Read from the version bubbles"), "")
        else:
            self.batch_version.addItem(tr("— choose for each stack —"), "")
        for v in versions:
            self.batch_version.addItem(icon("version"), tr("Version {v}", v=s.version_label(v)), v)
        self.batch_version.setCurrentIndex(max(0, self.batch_version.findData(s.batch_version)))
        self.batch_version.blockSignals(False)
        if s.has_version_bubbles:
            self.version_hint.setText(tr("Each sheet's version is read from its bubbles. Choose a version only to give "
                                         "every sheet of the next stack that version."))
        else:
            self.version_hint.setText(tr("Scan one version's stack at a time and choose its version here. Sheets "
                                         "without a version are flagged on the Review tab."))

    def _batch_version_chosen(self, _i=None):
        if self.session is not None:
            self.session.batch_version = self.batch_version.currentData() or ""

    def ensure_batch_version(self) -> bool:
        """Before a stack is scanned or imported: make sure its version (model) is known, when it can't be read
        from the sheet. Returns False when the user cancels."""
        s = self.session
        if not (s.scoring.use_versions and len(s.key_versions()) > 1) or s.has_version_bubbles or s.batch_version:
            return True
        dlg = VersionAskDialog(self, s)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        s.batch_version = dlg.chosen
        self._fill_batch_versions()
        return True

    def import_files(self, files: list, first_is_key: bool = False):
        """Files dropped anywhere on the exam window."""
        if self.ensure_batch_version():
            self.mw.import_files(self.session.exam_id, files, first_is_key)

    def refresh(self):
        s = self.session
        self._fill_batch_versions()
        self.sens_btn.setText(tr("Sensitivity {s}%", s=s.reading_sensitivity))
        if self.mode.value() != SETTINGS["scan_on_problem"]:  # changed in Settings
            self.mode.set_value(SETTINGS["scan_on_problem"])
            self.mode_hint.setText(tr(MODE_HINT[self.mode.value()]))
        rows = [x for x in s.sheets][-200:][::-1]
        self.feed.setRowCount(len(rows))
        for r, sh in enumerate(rows):
            g = s.grades.get(sh["id"])
            counts = None
            if sh["is_key"]:
                status, kind = tr("Answer key"), "info"
            elif sh["status"] == "error":
                status, kind = tr("Not readable"), "error"
            elif s.needs_review(sh):
                counts = s.issue_counts(sh)
                status, kind = tr("Needs review") + "  ·  " + issue_summary(counts), "warn"
            else:
                status, kind = tr("Reviewed") if sh.get("reviewed") else tr("OK"), "ok"
            vals = [str(sh["seq"]), sh.get("source") or "", s.display_name(sh) if not sh["is_key"] else "—",
                    f"{g.score:g} / {g.possible:g}  ({g.percent:.0f}%)" if g else "—", status, ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setData(Qt.ItemDataRole.UserRole, sh["id"])
                if c == 4:
                    col = {"ok": "success", "warn": "warning", "error": "danger", "info": "primary"}[kind]
                    fg = problem_color(counts) if counts else QColor(theme.C(col))  # violet = only unanswered
                    it.setForeground(fg)
                    it.setIcon(icon({"ok": "ok", "warn": "blank" if counts and set(counts) == {"blank"} else "warn",
                                     "error": "error", "info": "key"}[kind], fg.name()))
                self.feed.setItem(r, c, it)
        if self.live_active() and self.live.exam_id == s.exam_id:
            self.status.setText(self.live.text())
        elif not self.mw.queue.busy():
            n = s.summary()
            self.status.setText(tr("{n} sheet(s) in this exam · {r} need review", n=n["sheets"], r=n["review"])
                                if n["sheets"] else tr("Ready. Scan, or drop files to start."))

    def _open_feed_row(self, index):
        sid = self.feed.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
        self.ws.show_tab("review")
        self.ws.review_tab.select_sheet(sid)

    # ------------------------------------------------------------ progress
    def on_progress(self, done, total, name):
        if self.session is None or self.live_active():
            return  # a scanner run shows its own status (scan bar)
        self.bar.setVisible(True)
        self.cancel_btn.setVisible(True)
        self.bar.setMaximum(max(1, total))
        self.bar.setValue(done)
        self.status.setText(tr("Reading page {d} of {t}  ·  {f}", d=min(done + 1, total), t=total, f=name))

    def on_error(self, name, msg):
        self.info_bar.show_message(f"{name}: {msg}", "error")

    def on_idle(self, n):
        self.bar.setVisible(False)
        self.mark_dirty()
        if self.quiet_idle():
            return  # pages arrive one by one while scanning: the summary comes when the stack is done
        self.cancel_btn.setVisible(False)
        if self.session and n:
            summ = self.session.summary()
            if summ["review"]:
                self.info_bar.show_message(tr("{n} page(s) read. {r} sheet(s) need a quick review.", n=n,
                                              r=summ["review"]), "warning", tr("Review now"),
                                           lambda: self.ws.show_tab("review"))
            else:
                self.info_bar.show_message(tr("{n} page(s) read. Everything looks good.", n=n), "success",
                                           tr("See results"), lambda: self.ws.show_tab("results"))

    def _cancel(self):
        if self.live_active():
            self.live.stop()  # pages already scanned are still read and kept
            return
        self.mw.queue.cancel()
        if self.scan_thread and self.scan_thread.isRunning():
            self.scan_thread.stop()
        self.status.setText(tr("Stopped. Pages already read are kept."))
        self.bar.setVisible(False)
        self.cancel_btn.setVisible(False)

    # -------------------------------------------------------------- import
    @guard("Importing files")
    def _import(self, files):
        if not self.session or not self.ensure_batch_version():
            return
        first_key = self.first_key.isChecked()
        self.mw.import_files(self.session.exam_id, files, first_key)
        self.first_key.setChecked(False)

    def _import_folder(self):
        d = QFileDialog.getExistingDirectory(self, tr("Choose a folder of scans"))
        if d:
            files = collect_files([d])
            if not files:
                self.info_bar.show_message(tr("No images or PDFs were found in that folder."), "warning")
                return
            self._import(files)

    # ------------------------------------------------------------- scanner
    def _load_scanners(self, refresh: bool = False):
        """Look for scanners on a worker thread; the list fills in when they are found."""
        self._scanners_loaded = True
        self._search_gen += 1
        gen = self._search_gen
        self._searching = True
        self.scanners = []
        self.scanner.blockSignals(True)
        self.scanner.clear()
        self.scanner.addItem(icon("refresh"), tr("Looking for scanners…"), None)
        self.scanner.blockSignals(False)
        self.scanner_hint.setText(tr("Looking for scanners…"))
        self.scan_btn.setEnabled(False)
        self.driver_btn.setEnabled(False)
        search = ScannerSearch(SETTINGS["scan_driver"], refresh, self)
        search.found.connect(lambda found: self._scanners_found(gen, found))
        search.finished.connect(search.deleteLater)
        self._search = search
        search.start()

    def _scanners_found(self, gen: int, found: list):
        if gen != self._search_gen:
            return  # an older search: a newer one is on its way
        self._searching = False
        self.scanners = list(found)
        self.scanner.blockSignals(True)
        self.scanner.clear()
        for s in self.scanners:
            self.scanner.addItem(icon("scanner"), s.name, s.id)
            self.scanner.setItemData(self.scanner.count() - 1, "TWAIN" if s.driver == "twain" else "WIA",
                                     Qt.ItemDataRole.ToolTipRole)
        if self.scanners:
            chosen = devices.find(self.scanners, SETTINGS["scanner_id"])
            self.scanner.setCurrentIndex(self.scanners.index(chosen) if chosen else 0)
        else:
            self.scanner.addItem(tr("No scanner found"), None)
        self.scanner.blockSignals(False)
        self._update_scanner_hint()
        self.scan_btn.setEnabled(bool(self.scanners) and not self.live_active())
        self.driver_btn.setEnabled(bool(self.scanners))

    def current_scanner(self):
        return devices.find(self.scanners, self.scanner.currentData())

    def _update_scanner_hint(self, _i=None):
        s = self.current_scanner()
        if s is None:
            if not self._searching:
                self.scanner_hint.setText(tr("No scanner was found. Connect/turn on the scanner and press ⟳ — or "
                                             "scan with your scanner's own app to a folder and use the hot folder or "
                                             "drag & drop."))
        elif s.driver == "twain":
            self.scanner_hint.setText(tr(DRIVER_HINT["twain"]))
        else:
            self.scanner_hint.setText(tr(DRIVER_HINT["wia_chosen" if SETTINGS["scan_driver"] == "wia" else "wia"]))

    def _setting_changed(self, key, _value):
        if key == "scan_driver":  # another driver: list the scanners again (now, or when the step opens)
            if self.isVisible():
                self._load_scanners(True)
            else:
                self._scanners_loaded = False

    def _mode_changed(self, mode):
        SETTINGS.set("scan_on_problem", mode)
        self.mode_hint.setText(tr(MODE_HINT[mode]))
        if self.live_active():
            self.live.set_mode(mode)
        if self.session:
            self.session.db.log_activity("settings_changed", "scan_on_problem=" + mode, self.session.exam_id)

    def live_active(self) -> bool:
        return bool(self.live and self.live.active())

    @guard("Scanning")
    def _scan(self, show_ui: bool | None = None):
        """Scan the stack in the feeder. ``show_ui``: open the scanner's own window first (TWAIN: the whole stack
        still comes straight in; WIA: its dialog scans one page)."""
        if self.live_active() or (self.scan_thread and self.scan_thread.isRunning()):
            return
        dev = self.scanner.currentData()
        if not dev:
            return
        SETTINGS.update({"scanner_id": dev, "scan_dpi": self.dpi.currentData(), "scan_feeder": self.feeder.isChecked(),
                         "scan_duplex": self.duplex.isChecked()})
        if show_ui is None:
            show_ui = bool(SETTINGS["scan_show_driver_ui"])
        if show_ui and not devices.is_twain(dev):
            self._wia_dialog()
            return
        s = self.session
        if not self.ensure_batch_version():
            return
        mode = self.mode.value()
        first_key = self.first_key.isChecked()
        no_key = not s.has_key() or (s.scoring.use_versions and s.batch_version in s.keys_missing())
        if mode == "pause" and no_key and not first_key and s.scoring.key_only and not confirm(
                self, tr("There is no answer key yet") if not s.has_key() else
                tr("Version {v} has no answer key yet", v=s.version_label(s.batch_version)),
                tr("Until the key is entered every question on the form is checked, so the scanner may stop at "
                   "many sheets for unanswered questions. Enter the key first, or put the filled key sheet on "
                   "top of the stack and switch on “The first sheet of the next batch is the answer key”."),
                tr("Scan anyway")):
            return
        self.first_key.setChecked(False)
        g = self.window().frameGeometry()  # the scanner's own window (if shown) appears over OMR Studio
        self.scan_thread = devices.make_scan_thread(dev, s.folder / "incoming", self.dpi.currentData(),
                                                    SETTINGS["scan_color"], self.feeder.isChecked(),
                                                    self.duplex.isChecked(), self, show_ui=show_ui,
                                                    parent_rect=[g.x(), g.y(), g.width(), g.height()])
        self.live = LiveScan(self.mw, s.exam_id, self.scan_thread, mode, first_is_key=first_key,
                             version=s.batch_version if s.scoring.use_versions else "")
        self.live.changed.connect(self._live_changed)
        self.live.pausedOnSheet.connect(self._live_paused)
        self.live.finished.connect(self._live_finished)
        self.ws.scan_bar.attach(self.live)
        self.scan_btn.setEnabled(False)
        self.cancel_btn.setVisible(True)
        self.status.setText(tr("Connecting to the scanner…"))
        what = tr("Scanner started ({m})", m=tr("pause at problems") if mode == "pause" else tr("review at the end"))
        driver = getattr(self.scan_thread, "driver", "")
        self.mw.db.log_activity("scan_started", f"{what} · {driver}" if driver else what, s.exam_id)
        self.live.start()

    # ------------------------------------------------- live scan events
    def _live_changed(self):
        if self.live and self.session and self.session.exam_id == self.live.exam_id:
            self.status.setText(self.live.text())

    def _live_paused(self, sid):
        alert_sound()
        self.ws.show_paused_sheet(self.live)

    def quiet_idle(self) -> bool:
        """True while a scanner run is going (or just ended): its own summary replaces the usual "read" message."""
        return self.live is not None and (self.live.active() or time.monotonic() - self.live.done_at < 3.0)

    def _live_finished(self):
        self.scan_btn.setEnabled(True)
        self.cancel_btn.setVisible(False)
        self.ws.scan_bar.attach(None)
        self.mark_dirty()
        QTimer.singleShot(0, self._show_live_summary)  # not from inside the page-stored signal chain

    def _show_live_summary(self):
        live = self.live
        if live is None:
            return
        n_students = sum(1 for sid in live.sheet_ids if sid in live.session.by_id
                         and not live.session.by_id[sid]["is_key"])
        if live.error and not live.sheet_ids:
            self.info_bar.show_message(live.error, "error")
            self.status.setText(tr("Scanner stopped: {e}", e=live.error))
            return
        if not live.sheet_ids:
            self.status.setText(tr("Nothing was scanned."))
            return
        if SETTINGS["sound_on_finish"]:
            alert_sound()
        problems = live.open_problems()
        if problems or live.error:
            dlg = ScanSummaryDialog(self, live)
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen:
                what, sid = dlg.chosen
                if what == "review":
                    self.ws.open_sheet_in_review(live.exam_id, sid)
                else:
                    self.ws.show_tab("results")
        else:
            self.mw.toast.show_text(tr("Scanning finished: {n} sheet(s), no problems.", n=n_students), "success", 4500)
            msg = tr("Scanning finished: {n} sheet(s), every sheet was read cleanly.", n=n_students)
            if live.rate():
                msg += " " + tr("Speed: {r} pages per minute.", r=f"{live.rate():.0f}")
            self.info_bar.show_message(msg, "success", tr("See results"), lambda: self.ws.show_tab("results"))

    def abandon_live(self):
        """The exam being scanned is going away: stop the scanner and forget this run."""
        if self.live is not None:
            self.live.stop()
            self.live = None
        self.ws.scan_bar.attach(None)
        self.scan_btn.setEnabled(self.scanner.currentData() is not None)
        self.cancel_btn.setVisible(False)

    def sheet_stored(self, exam_id: int, row: dict):
        if self.live and self.live.exam_id == exam_id and self.live.active():
            self.live.sheet_stored(row)

    def job_failed(self, name: str):
        if self.live_active():
            self.live.job_failed(name)

    def _driver_dialog(self):
        """"Scanner dialog…": the scanner's own settings window (TWAIN: then the stack scans in as usual)."""
        if devices.is_twain(self.scanner.currentData()):
            self._scan(show_ui=True)
        else:
            self._wia_dialog()

    @guard("Scanning")
    def _wia_dialog(self):
        from ...scanning.wia import acquire_with_driver_dialog

        if self.live_active() or not self.ensure_batch_version():
            return  # the scanner is already feeding this stack / cancelled
        files = acquire_with_driver_dialog(self.session.folder / "incoming")
        if files:
            self.mw.db.log_activity("scan", tr("{n} page(s) scanned", n=len(files)), self.session.exam_id)
            self.mw.import_files(self.session.exam_id, [str(f) for f in files], self.first_key.isChecked(),
                                 delete_source=True, quiet=True)
            self.first_key.setChecked(False)

    # ---------------------------------------------------------- hot folder
    def _choose_watch(self):
        d = QFileDialog.getExistingDirectory(self, tr("Folder your scanner or copier saves to"),
                                             SETTINGS["watch_folder"] or "")
        if d:
            SETTINGS.set("watch_folder", d)
            self.watch_path.setText(d)
            if self.watch.isChecked():
                self.mw.start_watch(self.session.exam_id, d)

    def _toggle_watch(self, on):
        if on:
            folder = SETTINGS["watch_folder"]
            if not folder or not Path(folder).is_dir():
                self._choose_watch()
                folder = SETTINGS["watch_folder"]
            if not folder or not self.mw.start_watch(self.session.exam_id, folder):
                self.watch.blockSignals(True)
                self.watch.setChecked(False)
                self.watch.blockSignals(False)
                self.info_bar.show_message(tr("Choose an existing folder for the hot folder."), "warning")
                return
            self.info_bar.show_message(tr("Watching {f}. New scans saved there are read into this exam automatically.",
                                          f=folder), "info", timeout_ms=6000)
        else:
            self.mw.stop_watch()

    def shutdown(self):
        if self.live_active():
            self.live.stop()
        if self.scan_thread and self.scan_thread.isRunning():
            self.scan_thread.stop()
            wait = getattr(self.scan_thread, "wait_or_kill", None) or self.scan_thread.wait
            wait(3000)  # a TWAIN helper that does not stop in time is ended
        try:
            if self._search is not None and self._search.isRunning():
                self._search.wait(5000)  # a QThread must not be destroyed while it runs
        except RuntimeError:
            pass  # already finished and deleted


class VersionAskDialog(QDialog):
    """Asked once per stack when the sheets carry no version bubbles: which version (model) are they?"""

    def __init__(self, parent, session):
        super().__init__(parent)
        self.chosen = ""
        self.setWindowTitle(tr("Which version are these sheets?"))
        self.setMinimumWidth(480)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 16)
        v.setSpacing(12)
        v.addWidget(label(tr("Which version are these sheets?"), "h2"))
        v.addWidget(label(tr("This answer sheet has no version bubbles, so tell OMR Studio which version (model) this "
                             "stack is. Every sheet of the stack is graded with that version's key; you can still "
                             "change any sheet later."), "subtitle", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(8)
        for val in session.key_versions():
            b = button(tr("Version {v}", v=session.version_label(val)), "version", "primary",
                       slot=lambda _=False, vv=val: self._pick(vv))
            b.setMinimumHeight(44)
            if val in session.keys_missing():
                b.setToolTip(tr("No answers in this version's key yet: its sheets are not graded."))
            row.addWidget(b)
        v.addLayout(row)
        foot = QHBoxLayout()
        foot.addWidget(button(tr("Decide later on the Review tab"), "review", "ghost", slot=lambda: self._pick("")))
        foot.addStretch(1)
        foot.addWidget(button(tr("Cancel"), slot=self.reject))
        v.addLayout(foot)

    def _pick(self, value: str):
        self.chosen = value
        self.accept()
