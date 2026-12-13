"""Home dashboard: quick actions, drop zone, recent exams, getting-started guide."""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressDialog, QScrollArea,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from ..settings import SETTINGS
from . import theme
from .icons import icon
from .widgets import Card, DropZone, FlowLayout, PageHeader, Pill, button, guard, label


class ActionCard(QFrame):
    clicked = Signal()

    def __init__(self, icon_name: str, title: str, text: str, color: str = "primary"):
        super().__init__()
        self.setProperty("card", "true")
        self.setObjectName("ExamCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(14)
        ic = QLabel()
        ic.setFixedSize(44, 44)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        soft = "primary_soft" if color == "primary" else color + "_soft"
        ic.setStyleSheet(f"background: {theme.C(soft)}; border-radius: 12px;")
        ic.setPixmap(icon(icon_name, theme.C(color)).pixmap(24, 24))
        lay.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(label(title, "h3"))
        col.addWidget(label(text, "small", wrap=True))
        lay.addLayout(col, 1)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class ExamCard(QFrame):
    clicked = Signal(int)

    def __init__(self, exam: dict, summary: dict | None, has_key: bool):
        super().__init__()
        self.exam_id = exam["id"]
        self.setObjectName("ExamCard")
        self.setProperty("card", "true")
        self.setFixedSize(292, 150)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(4)
        top = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icon("exams", theme.C("primary")).pixmap(18, 18))
        top.addWidget(ic)
        name = label(exam["name"], "h3")
        name.setToolTip(exam["name"])
        name.setMaximumWidth(220)
        top.addWidget(name, 1)
        v.addLayout(top)
        meta = " · ".join(x for x in [exam.get("class_name") or "", exam.get("exam_date") or ""] if x)
        v.addWidget(label(meta or tr("No class list"), "small"))
        v.addStretch(1)
        row = QHBoxLayout()
        n = (summary or {}).get("sheets", exam.get("n_sheets", 0))
        mean = (summary or {}).get("mean")
        stats = tr("{n} sheets", n=n) + (f"  ·  {tr('avg')} {mean:.0f}%" if mean is not None else "")
        row.addWidget(label(stats, "small"), 1)
        review = (summary or {}).get("review", 0)
        if not has_key:
            pill = Pill(tr("No answer key"), "warn")
        elif review:
            pill = Pill(tr("{n} to review", n=review), "warn")
        elif n:
            pill = Pill(tr("Ready"), "ok")
        else:
            pill = Pill(tr("Waiting for scans"), "muted")
        row.addWidget(pill)
        v.addLayout(row)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.exam_id)


class HomePage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        body.setObjectName("Content")
        scroll.setWidget(body)
        v = QVBoxLayout(body)
        v.setContentsMargins(32, 26, 32, 26)
        v.setSpacing(18)

        hello = tr("Good morning") if 5 <= __import__("datetime").datetime.now().hour < 12 else tr("Welcome back")
        self.header = PageHeader(hello, tr("Grade bubble-sheet tests in minutes: print, scan, review, report."))
        self.header.add_action(button(tr("New exam"), "add", "primary", slot=lambda: self.mw.new_exam()))
        v.addWidget(self.header)

        grid = QGridLayout()
        grid.setSpacing(14)
        a1 = ActionCard("design", tr("Design an answer sheet"),
                        tr("Create a printable bubble sheet with student ID and versions."))
        a1.clicked.connect(self._design)
        a2 = ActionCard("scanner", tr("Scan & grade"), tr("Scan with your scanner or drop PDFs/images to grade."),
                        "success")
        a2.clicked.connect(self._scan)
        a3 = ActionCard("sparkle", tr("Try the demo exam"),
                        tr("See everything working with 25 sample sheets — no scanner needed."), "warning")
        a3.clicked.connect(self._demo)
        grid.addWidget(a1, 0, 0)
        grid.addWidget(a2, 0, 1)
        grid.addWidget(a3, 0, 2)
        v.addLayout(grid)

        self.drop = DropZone(tr("Drop scanned sheets or PDFs here"),
                             tr("Or click to browse. Supports PDF, TIFF (multi-page), JPG, PNG and BMP."))
        self.drop.filesDropped.connect(self.mw.handle_dropped_files)
        v.addWidget(self.drop)

        row = QHBoxLayout()
        row.addWidget(label(tr("Recent exams"), "h2"))
        row.addStretch(1)
        row.addWidget(button(tr("All exams"), "next", "ghost", slot=lambda: self.mw.go("exams")))
        v.addLayout(row)
        self.cards_host = QWidget()
        self.cards = FlowLayout(self.cards_host)
        v.addWidget(self.cards_host)
        self.empty = label(tr("No exams yet. Create one, or try the demo to see how it works."), "subtitle")
        v.addWidget(self.empty)

        self.guide = Card()
        self.guide.add(label(tr("How it works"), "h2"))
        steps = QGridLayout()
        steps.setSpacing(12)
        items = [("sheet", tr("1. Print"), tr("Design a sheet or use a ready one; print copies.")),
                 ("key", tr("2. Answer key"), tr("Click the answers, paste them, or scan a filled key.")),
                 ("scanner", tr("3. Scan"), tr("Feed the stack into your scanner, or drop PDFs.")),
                 ("review", tr("4. Review"), tr("Fix only the flagged sheets: blanks, double marks, IDs.")),
                 ("chart", tr("5. Results"), tr("Marks in a spreadsheet, item analysis, PDF & Excel."))]
        for i, (ic, t, d) in enumerate(items):
            box = QVBoxLayout()
            il = QLabel()
            il.setPixmap(icon(ic, theme.C("primary")).pixmap(26, 26))
            box.addWidget(il)
            box.addWidget(label(t, "h3"))
            box.addWidget(label(d, "small", wrap=True))
            box.addStretch(1)
            steps.addLayout(box, 0, i)
        self.guide.add(steps)
        v.addWidget(self.guide)
        v.addStretch(1)

    def refresh(self):
        self.cards.clear()
        exams = self.mw.db.exams()[:8]
        for ex in exams:
            summary, has_key = None, True
            try:
                s = self.mw.session(ex["id"])
                summary, has_key = s.summary(), s.has_key()
            except Exception:
                pass
            card = ExamCard(ex, summary, has_key)
            card.clicked.connect(lambda eid: self.mw.open_exam(eid))
            self.cards.addWidget(card)
        self.cards_host.setVisible(bool(exams))
        self.empty.setVisible(not exams)
        self.guide.setVisible(bool(SETTINGS["show_tips"]))

    def _design(self):
        self.mw.go("sheets")
        self.mw.layouts_page.design_new()

    def _scan(self):
        rid = SETTINGS["recent_exam"]
        if rid and self.mw.db.exam(rid):
            self.mw.open_exam(rid, "scan")
        else:
            self.mw.new_exam()

    @guard("Creating the demo exam")
    def _demo(self):
        from ..examops import build_demo

        dlg = QProgressDialog(tr("Preparing 25 sample scans…"), None, 0, 25, self)
        dlg.setWindowTitle(tr("Demo exam"))
        dlg.setMinimumDuration(0)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)

        def progress(i, n):
            dlg.setMaximum(n)
            dlg.setValue(i)
            QApplication.processEvents()

        exam_id, files = build_demo(self.mw.db, self.mw.data_dir, progress)
        dlg.close()
        self.mw.open_exam(exam_id, "scan")
        self.mw.import_files(exam_id, files, first_is_key=True)
