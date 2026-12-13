"""Main window: sidebar navigation, pages, exam workspace, processing queue, hot folder, global drag & drop."""
from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QProgressBar, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..db import Database
from ..i18n import tr
from ..scanning.watcher import FolderWatcher
from ..session import ExamSession
from ..settings import SETTINGS
from ..worker import ProcessingQueue
from . import theme
from .icons import icon
from .widgets import Toast, button, collect_files, label

log = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, db: Database):
        super().__init__()
        self.db = db
        self.data_dir = SETTINGS.data_dir()
        self.sessions: dict = {}
        self.setWindowTitle(APP_NAME)
        from ..paths import app_root

        app_icon = app_root() / "assets" / "omrstudio.png"
        self.setWindowIcon(QIcon(str(app_icon)) if app_icon.exists() else icon("logo", theme.C("primary")))
        self.setMinimumSize(1100, 700)
        self.setAcceptDrops(True)

        self.queue = ProcessingQueue(self)
        self.queue.pageDone.connect(self._on_page_done)
        self.queue.progress.connect(self._on_progress)
        self.queue.jobError.connect(self._on_job_error)
        self.queue.idle.connect(self._on_idle)
        self.watcher = FolderWatcher(self)
        self.watcher.fileReady.connect(self._on_watch_file)
        self.watch_exam_id = None

        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_sidebar())
        self.pages = QStackedWidget()
        self.pages.setObjectName("Pages")
        lay.addWidget(self.pages, 1)
        self.setCentralWidget(root)

        from .activity_page import ActivityPage
        from .classes_page import ClassesPage
        from .exam.workspace import ExamWorkspace
        from .exams_page import ExamsPage
        from .help_page import HelpPage
        from .home_page import HomePage
        from .layouts_page import LayoutsPage

        self.home = HomePage(self)
        self.exams_page = ExamsPage(self)
        self.layouts_page = LayoutsPage(self)
        self.classes_page = ClassesPage(self)
        self.activity_page = ActivityPage(self)
        self.help_page = HelpPage(self)
        self.workspace = ExamWorkspace(self)
        self._page_for_nav = {"home": self.home, "exams": self.exams_page, "sheets": self.layouts_page,
                              "classes": self.classes_page, "activity": self.activity_page, "help": self.help_page}
        for p in (self.home, self.exams_page, self.layouts_page, self.classes_page, self.activity_page,
                  self.help_page, self.workspace):
            self.pages.addWidget(p)

        self.toast = Toast(self)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.new_exam)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self.open_settings)
        QShortcut(QKeySequence("F1"), self, activated=lambda: self.go("help"))

        self._restore_geometry()
        self.go("home")
        if SETTINGS["watch_folder_enabled"] and SETTINGS["watch_folder"]:
            QTimer.singleShot(1500, self._resume_watch)

    # ------------------------------------------------------------- sidebar
    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(224)
        v = QVBoxLayout(side)
        v.setContentsMargins(12, 16, 12, 12)
        v.setSpacing(3)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(icon("logo", "#6EA0FF").pixmap(30, 30))
        brand.addWidget(logo)
        col = QVBoxLayout()
        col.setSpacing(0)
        t = QLabel(APP_NAME)
        t.setObjectName("Brand")
        s = QLabel(tr("Bubble-sheet grading"))
        s.setObjectName("BrandSub")
        col.addWidget(t)
        col.addWidget(s)
        brand.addLayout(col, 1)
        v.addLayout(brand)
        v.addSpacing(18)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = {}

        def nav(key, text, ic, slot=None):
            b = QToolButton()
            b.setProperty("nav", "true")
            b.setText("  " + text.replace("&", "&&"))
            b.setIcon(icon(ic, theme.C("sidebar_text"), "#FFFFFF"))
            b.setIconSize(QSize(19, 19))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setCheckable(slot is None)
            b.setSizePolicy(b.sizePolicy().horizontalPolicy().Expanding, b.sizePolicy().verticalPolicy())
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot or (lambda: self.go(key)))
            if slot is None:
                self.nav_group.addButton(b)
            self.nav_buttons[key] = b
            v.addWidget(b)
            return b

        sec = QLabel(tr("WORKSPACE"))
        sec.setObjectName("NavSection")
        v.addWidget(sec)
        nav("home", tr("Home"), "home")
        nav("exams", tr("Exams"), "exams")
        nav("sheets", tr("Answer sheets"), "sheet")
        nav("classes", tr("Classes & students"), "classes")
        sec2 = QLabel(tr("ADMIN"))
        sec2.setObjectName("NavSection")
        v.addWidget(sec2)
        nav("activity", tr("Activity log"), "activity")
        nav("settings", tr("Settings"), "settings", self.open_settings)
        nav("help", tr("Help & tips"), "help")
        v.addStretch(1)

        # global processing indicator
        self.proc_box = QWidget()
        pv = QVBoxLayout(self.proc_box)
        pv.setContentsMargins(6, 6, 6, 6)
        pv.setSpacing(4)
        self.proc_label = QLabel()
        self.proc_label.setStyleSheet(f"color: {theme.C('sidebar_text')}; font-size: 8.5pt;")
        self.proc_bar = QProgressBar()
        self.proc_bar.setTextVisible(False)
        self.proc_bar.setFixedHeight(6)
        pv.addWidget(self.proc_label)
        pv.addWidget(self.proc_bar)
        self.proc_box.setVisible(False)
        v.addWidget(self.proc_box)

        self.watch_label = QLabel()
        self.watch_label.setWordWrap(True)
        self.watch_label.setStyleSheet(f"color: {theme.C('sidebar_text')}; font-size: 8.5pt; padding: 4px 6px;")
        self.watch_label.setVisible(False)
        v.addWidget(self.watch_label)

        ver = QLabel(f"v{__version__} · " + tr("built on OMRChecker"))
        ver.setStyleSheet("color: #5E6A82; font-size: 8pt; padding: 4px 6px;")
        v.addWidget(ver)
        return side

    # ------------------------------------------------------------ navigation
    def resolve_unsaved(self, title: str | None = None) -> bool:
        """The page being left holds unsaved edits (exam steps, a class list): Save / Discard / Cancel.
        False = the user chose to stay."""
        page = self.pages.currentWidget()
        if page is self.workspace and self.workspace.session is not None:
            return self.workspace.resolve_unsaved(title)
        if page is self.classes_page:
            return self.classes_page.resolve_unsaved(title)
        return True

    def _highlight_nav(self):
        """Put the sidebar highlight back on the page that is showing (after a cancelled move)."""
        page = self.pages.currentWidget()
        key = "exams" if page is self.workspace else next((k for k, p in self._page_for_nav.items() if p is page), None)
        if key in self.nav_buttons:
            self.nav_buttons[key].setChecked(True)

    def go(self, key: str):
        page = self._page_for_nav.get(key)
        if page is None:
            return
        if page is not self.pages.currentWidget() and not self.resolve_unsaved():
            self._highlight_nav()
            return
        btn = self.nav_buttons.get(key)
        if btn:
            btn.setChecked(True)
        if hasattr(page, "refresh"):
            try:
                page.refresh()
            except Exception:
                log.exception("refresh failed")
        self.pages.setCurrentWidget(page)

    def session(self, exam_id: int) -> ExamSession:
        s = self.sessions.get(exam_id)
        if s is None:
            s = self.sessions[exam_id] = ExamSession(self.db, self.data_dir, exam_id)
        return s

    def open_exam(self, exam_id: int, tab: str | None = None) -> bool:
        same = self.pages.currentWidget() is self.workspace and self.workspace.session is not None \
            and self.workspace.session.exam_id == exam_id
        if not same and not self.resolve_unsaved():
            self._highlight_nav()
            return False
        try:
            s = self.session(exam_id)
        except Exception as e:
            self.toast.show_text(tr("This exam could not be opened: {e}", e=str(e)), "error", 5000)
            return False
        self.workspace.set_session(s, tab)
        self.nav_buttons["exams"].setChecked(True)
        self.pages.setCurrentWidget(self.workspace)
        SETTINGS.set("recent_exam", exam_id)
        return True

    def close_exam_session(self, exam_id: int):
        self.sessions.pop(exam_id, None)

    def new_exam(self, layout_id: int | None = None, files: list | None = None):
        from .new_exam_dialog import NewExamDialog

        if not self.resolve_unsaved():
            return
        dlg = NewExamDialog(self, layout_id)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.exam_id:
            self.open_exam(dlg.exam_id, "scan" if files else "key")
            if files:
                self.import_files(dlg.exam_id, files)

    def open_settings(self):
        from .settings_dialog import SettingsDialog

        dlg = SettingsDialog(self)
        dlg.exec()
        btn = self.nav_buttons.get("settings")
        if btn:
            btn.setChecked(False)

    def restart(self):
        from PySide6.QtCore import QProcess

        args = sys.argv[1:] if getattr(sys, "frozen", False) else ["-m", "omrstudio"]
        QProcess.startDetached(sys.executable, args, os.getcwd())
        QApplication.quit()

    # --------------------------------------------------------------- imports
    def import_files(self, exam_id: int, files: list, first_is_key: bool = False, delete_source: bool = False,
                     quiet: bool = False) -> int:
        s = self.session(exam_id)
        if s.runtime() is None:
            self.toast.show_text(tr("This exam's answer sheet layout could not be loaded. Check it on the Sheet tab."),
                                 "error", 5000)
            return 0
        batch = datetime.now().strftime("%Y%m%d-%H%M%S")
        ctx = s.processing_context(batch, first_is_key, delete_source)
        n = self.queue.enqueue_files(ctx, files)
        if not quiet:
            what = tr("{n} page(s) queued from {f} file(s)", n=n, f=len(files))
            if ctx.get("batch_version"):
                what += " · " + tr("version {v}", v=ctx["batch_version"])
            self.db.log_activity("import", what, exam_id)
            self.toast.show_text(tr("Reading {n} page(s)…", n=n))
        return n

    def reread_sheets(self, exam_id: int, sheet_ids: list, corners: dict | None = None):
        s = self.session(exam_id)
        ctx = s.processing_context("reread")
        n = 0
        for sid in sheet_ids:
            sh = s.by_id.get(sid)
            if sh and sh.get("image"):
                self.queue.enqueue_reread(ctx, sid, sh["image"], corners)
                n += 1
        if n == 0:
            self.toast.show_text(tr("The original page image was not kept, so this sheet cannot be re-read."), "warning")
        return n

    def reread_all(self, exam_id: int, quiet: bool = False) -> int:
        s = self.session(exam_id)
        ids = [sh["id"] for sh in s.sheets if sh.get("image")]
        n = self.reread_sheets(exam_id, ids) if ids else 0
        if n:
            self.db.log_activity("reread", tr("{n} sheet(s) re-read", n=n), exam_id)
            if not quiet:
                self.toast.show_text(tr("Re-reading {n} sheet(s)…", n=n))
        return n

    def _on_page_done(self, data: dict):
        try:
            s = self.session(data["exam_id"])
            if data.get("reread"):
                s.apply_reread(data["reread"], data)
            else:
                row = s.add_result(data)
                if row.get("is_key") or s.by_id.get(row["id"], {}).get("is_key"):
                    self.toast.show_text(tr("Answer key sheet detected and applied (sheet {n}).", n=row["seq"]), "success")
                self.workspace.scan_tab.sheet_stored(data["exam_id"], row)  # live scan: pause here or go on
        except Exception:
            log.exception("storing result failed")
            self.toast.show_text(tr("A page was read but could not be saved. See the log for details."), "error")
            self.workspace.scan_tab.job_failed(data.get("source") or "")

    def _on_progress(self, done: int, total: int, name: str):
        self.proc_box.setVisible(total > 0 and done < total)
        self.proc_bar.setMaximum(max(1, total))
        self.proc_bar.setValue(done)
        self.proc_label.setText(tr("Reading {d} of {t}…", d=min(done + 1, total), t=total))
        self.workspace.scan_tab.on_progress(done, total, name)

    def _on_job_error(self, name: str, msg: str):
        self.toast.show_text(f"{name}: {tr(msg)}", "error", 6000)
        self.workspace.scan_tab.on_error(name, tr(msg))
        self.workspace.scan_tab.job_failed(name)

    def _on_idle(self, n: int):
        self.proc_box.setVisible(False)
        self.workspace.scan_tab.on_idle(n)
        if n and not self.workspace.scan_tab.quiet_idle():  # a scanner run reports when the stack is done
            self.toast.show_text(tr("Finished reading {n} page(s).", n=n), "success")
            if SETTINGS["sound_on_finish"]:
                try:
                    import winsound

                    winsound.MessageBeep(winsound.MB_OK)
                except Exception:
                    QApplication.beep()

    # ------------------------------------------------------------ hot folder
    def start_watch(self, exam_id: int, folder: str) -> bool:
        ok = self.watcher.start(folder)
        if ok:
            self.watch_exam_id = exam_id
            SETTINGS.update({"watch_folder_enabled": True, "watch_folder": folder})
            name = self.session(exam_id).name
            self.watch_label.setText(tr("Watching folder for “{e}”", e=name))
            self.watch_label.setVisible(True)
            self.db.log_activity("watch_on", folder, exam_id)
        return ok

    def stop_watch(self):
        if self.watcher.active():
            self.db.log_activity("watch_off", str(self.watcher.folder or ""), self.watch_exam_id)
        self.watcher.stop()
        self.watch_exam_id = None
        SETTINGS.set("watch_folder_enabled", False)
        self.watch_label.setVisible(False)

    def _resume_watch(self):
        exam_id = SETTINGS["recent_exam"]
        if exam_id and self.db.exam(exam_id):
            self.start_watch(exam_id, SETTINGS["watch_folder"])

    def _on_watch_file(self, path: str):
        if self.watch_exam_id:
            self.import_files(self.watch_exam_id, [path], delete_source=SETTINGS["watch_delete_after_import"],
                              quiet=True)

    # ------------------------------------------------------- drag and drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = collect_files([u.toLocalFile() for u in e.mimeData().urls()])
        if not files:
            self.toast.show_text(tr("Drop scanned images (PNG, JPG, TIFF) or PDF files."), "warning")
            return
        self.handle_dropped_files(files)

    def handle_dropped_files(self, files: list):
        if self.pages.currentWidget() is self.workspace and self.workspace.session:
            self.workspace.import_files(files)
            return
        dlg = ChooseExamDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if dlg.chosen == "new":
                self.new_exam(files=files)
            elif dlg.chosen:
                self.open_exam(dlg.chosen, "scan")
                self.import_files(dlg.chosen, files)

    # ------------------------------------------------------------ lifecycle
    def _restore_geometry(self):
        geo = SETTINGS["window_geometry"]
        if geo:
            try:
                self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
                return
            except Exception:
                pass
        self.resize(1360, 860)

    def closeEvent(self, e):
        from .widgets import confirm

        if not self.resolve_unsaved(tr("Save your changes before closing?")):
            e.ignore()
            return
        if self.workspace.scan_tab.live_active():
            if not confirm(self, tr("The scanner is still running"),
                           tr("Closing now stops the scanner. Sheets already scanned are saved."),
                           tr("Close anyway")):
                e.ignore()
                return
        elif self.queue.busy():
            if not confirm(self, tr("Sheets are still being read"),
                           tr("Closing now stops the remaining pages. Already-read sheets are saved."),
                           tr("Close anyway")):
                e.ignore()
                return
        SETTINGS.set("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        self.watcher.stop()
        self.queue.stop()
        self.workspace.shutdown()
        super().closeEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.toast.isVisible():
            self.toast.move((self.width() - self.toast.width()) // 2,
                            self.height() - self.toast.height() - self.toast.BOTTOM)


class ChooseExamDialog(QDialog):
    """Asked when files are dropped outside an exam: which exam should receive them?"""

    def __init__(self, mw: MainWindow):
        super().__init__(mw)
        self.setWindowTitle(tr("Add scans to which exam?"))
        self.setMinimumSize(460, 420)
        self.chosen = None
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 18)
        v.addWidget(label(tr("Add scans to which exam?"), "h2"))
        v.addWidget(label(tr("Pick an exam, or create a new one for these sheets."), "subtitle", wrap=True))
        self.list = QListWidget()
        for ex in mw.db.exams():
            it = QListWidgetItem(icon("exams"), f"{ex['name']}   ·   {ex.get('class_name') or ''}")
            it.setData(Qt.ItemDataRole.UserRole, ex["id"])
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _: self._accept_selected())
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(button(tr("New exam…"), "add", slot=self._new))
        row.addStretch(1)
        row.addWidget(button(tr("Cancel"), slot=self.reject))
        row.addWidget(button(tr("Add to exam"), "import", "primary", slot=self._accept_selected))
        v.addLayout(row)

    def _new(self):
        self.chosen = "new"
        self.accept()

    def _accept_selected(self):
        it = self.list.currentItem()
        if it:
            self.chosen = it.data(Qt.ItemDataRole.UserRole)
            self.accept()
