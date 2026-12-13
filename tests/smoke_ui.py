"""End-to-end UI smoke test (offscreen): demo exam -> processing -> every screen -> every export.

Usage: python tests/smoke_ui.py [out_dir] [--ar] [--dark]
Uses a throw-away APPDATA / data folder, never your real data.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else Path(tempfile.mkdtemp())
OUT.mkdir(parents=True, exist_ok=True)
AR = "--ar" in sys.argv
DARK = "--dark" in sys.argv

tmp = Path(tempfile.mkdtemp(prefix="omrstudio-smoke-"))
os.environ["APPDATA"] = str(tmp / "appdata")
os.environ["LOCALAPPDATA"] = str(tmp / "local")
REAL = "--real" in sys.argv
if not REAL:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
(tmp / "appdata" / "OMR Studio").mkdir(parents=True)
(tmp / "appdata" / "OMR Studio" / "settings.json").write_text(json.dumps(
    {"data_dir": str(tmp / "data"), "language": "ar" if AR else "en", "theme": "dark" if DARK else "light",
     "sound_on_finish": False, "confirm_deletes": False}), encoding="utf-8")

from PySide6.QtCore import QEventLoop, QTimer, Qt  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from omrstudio.app import _setup_logging  # noqa: E402

_setup_logging()
from omrstudio.i18n import is_rtl, set_language  # noqa: E402
from omrstudio.settings import SETTINGS  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setFont(QFont("Segoe UI", 10))
set_language(SETTINGS["language"])
if is_rtl():
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
from omrstudio.ui import theme  # noqa: E402

theme.use_theme(SETTINGS["theme"])
app.setPalette(theme.palette())
app.setStyleSheet(theme.stylesheet(is_rtl()))

from omrstudio.db import Database  # noqa: E402
from omrstudio.layouts import ensure_presets  # noqa: E402
from omrstudio.ui.main_window import MainWindow  # noqa: E402

db = Database(SETTINGS.data_dir() / "omrstudio.db")
ensure_presets(db, SETTINGS.data_dir())
win = MainWindow(db)
win.resize(1440, 900)
if REAL:
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
win.show()

errors = []
import logging  # noqa: E402


class Catch(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.ERROR:
            errors.append(self.format(record))


logging.getLogger().addHandler(Catch())


def pump(ms=200):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def shot(name):
    pump(250)
    win.grab().save(str(OUT / f"{name}.png"))


def step(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


step("home")
win.go("home")
shot("01-home")
win.go("sheets")
shot("02-answer-sheets")

step("demo exam")
from omrstudio.examops import build_demo  # noqa: E402

exam_id, files = build_demo(db, SETTINGS.data_dir())
win.open_exam(exam_id, "scan")
win.import_files(exam_id, files, first_is_key=True)
t0 = time.time()
while (win.queue.busy() or win.queue._q.qsize()) and time.time() - t0 < 300:
    pump(300)
pump(800)
s = win.session(exam_id)
summ = s.summary()
step(f"processed: {summ}  key set: {s.has_key()}  in {time.time() - t0:.1f}s")
from collections import Counter  # noqa: E402

kinds = Counter(i.kind for sh in s.sheets for i in s.issues(sh))
step(f"issue kinds: {dict(kinds)}")
assert summ["sheets"] == 25, summ
assert s.has_key(), "answer key not detected from the first sheet"
assert summ["errors"] == 0, "some demo pages failed"
shot("03-scan-tab")

for tab, name in (("sheet", "04-sheet-tab"), ("key", "05-key-tab"), ("review", "06-review-tab"),
                  ("results", "07-results-tab"), ("reports", "08-reports-summary")):
    win.workspace.show_tab(tab)
    pump(400)
    shot(name)

step("review: fix the first flagged sheet")
rt = win.workspace.review_tab
win.workspace.show_tab("review")
pump(300)
if rt.list.count():
    rt.list.setCurrentRow(0)
    pump(300)
    shot("09-review-first")
    sid = rt.sheet_id
    sh = s.by_id[sid]
    q0 = s.questions[0]
    s.set_answer(sid, q0.label, "A" if sh["answers"].get(q0.label) != "A" else "B")
    rt._accept_next()
    pump(300)
    shot("10-review-after-accept")

step("reports")
rep = win.workspace.reports_tab
win.workspace.show_tab("reports")
for i in range(rep.list.count()):
    rep.list.setCurrentRow(i)
    pump(300)
    key = rep.current
    shot(f"11-report-{i}-{key}")
    from omrstudio.reports.pdf import html_to_pdf  # noqa: E402

    html_to_pdf(rep.html, rep.resources, OUT / f"report-{key}.pdf", title=key)

step("exports")
from omrstudio.reports.excel import export_csv, export_workbook  # noqa: E402
from omrstudio.reports.pdf import annotated_pdf, students_split  # noqa: E402
from omrstudio.reports.html import students_report  # noqa: E402

export_workbook(s, OUT / "results.xlsx")
export_csv(s, OUT / "results.csv")
export_csv(s, OUT / "gradebook.csv", gradebook=True)
n_ann = annotated_pdf(s, OUT / "annotated.pdf")
n_split = students_split(s, OUT / "students", lambda ss, res, ids: students_report(ss, res, ids, True))
step(f"annotated pages: {n_ann}, split PDFs: {n_split}")

step("print sheets PDF")
from omrstudio.engine.layout import SheetSpec, build_geometry  # noqa: E402
from omrstudio.engine.render import export_pdf  # noqa: E402

lay = db.layout(s.exam["layout_id"])
people = [{"name": st["name"], "class": s.class_name, "code": st["code"]} for st in db.students(s.exam["class_id"])]
export_pdf(OUT / "personalised.pdf", build_geometry(SheetSpec.from_dict(lay["spec"])), people)

step("other pages")
for key, name in (("exams", "12-exams"), ("classes", "13-classes"), ("activity", "14-activity"), ("help", "15-help")):
    win.go(key)
    shot(name)

step("designer dialog")
from omrstudio.ui.designer import SheetDesignerDialog  # noqa: E402

dlg = SheetDesignerDialog(win)
dlg.resize(1200, 820)
dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen) if REAL else None
dlg.show()
pump(600)
dlg.grab().save(str(OUT / "16-designer.png"))
dlg.reject()

from omrstudio.ui.settings_dialog import SettingsDialog  # noqa: E402

sd = SettingsDialog(win)
sd.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen) if REAL else None
sd.show()
pump(300)
sd.grab().save(str(OUT / "17-settings.png"))
sd.nav.setCurrentRow(3)
pump(200)
sd.grab().save(str(OUT / "18-settings-review.png"))
sd.reject()

from omrstudio.ui.template_editor import TemplateEditorDialog  # noqa: E402

te = TemplateEditorDialog(win)
te.resize(1300, 820)
te.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen) if REAL else None
te.show()
pump(300)
te.grab().save(str(OUT / "19-template-editor.png"))
te.reject()

acts = db.activity(50)
step(f"activity entries: {len(acts)}; last: {[a['action'] for a in acts[:8]]}")
step(f"logged errors: {len(errors)}")
for e in errors[:10]:
    print("ERROR:", e[:600])
print("OUTPUT:", OUT)
win.close()
pump(200)
