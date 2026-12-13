"""Drive the interactive paths of the UI (offscreen, temporary data). Run: python tests/interaction_ui.py"""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
tmp = Path(tempfile.mkdtemp(prefix="omrstudio-ia-"))
os.environ["APPDATA"] = str(tmp / "appdata")
os.environ["LOCALAPPDATA"] = str(tmp / "local")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
(tmp / "appdata" / "OMR Studio").mkdir(parents=True)
(tmp / "appdata" / "OMR Studio" / "settings.json").write_text(json.dumps(
    {"data_dir": str(tmp / "data"), "sound_on_finish": False, "confirm_deletes": False}), encoding="utf-8")

from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from omrstudio.app import _setup_logging  # noqa: E402

_setup_logging()
errors = []


class Catch(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.ERROR:
            errors.append(self.format(record))


logging.getLogger().addHandler(Catch())
app = QApplication([])
from omrstudio.ui import theme  # noqa: E402

theme.use_theme("light")
app.setStyleSheet(theme.stylesheet())
from omrstudio.db import Database  # noqa: E402
from omrstudio.layouts import ensure_presets  # noqa: E402
from omrstudio.settings import SETTINGS  # noqa: E402
from omrstudio.ui.main_window import MainWindow  # noqa: E402

import omrstudio.scanning.devices as devices_mod  # noqa: E402

# The Scan step looks for scanners by itself: it gets a stand-in list (finding TWAIN drivers: tests/test_twain.py)
FAKE_SCANNERS = [devices_mod.Scanner("fake", "Fake scanner", "wia", ("fake",))]
real_list_scanners = devices_mod.list_scanners
devices_mod.list_scanners = lambda driver="auto", refresh=False: list(FAKE_SCANNERS)

db = Database(SETTINGS.data_dir() / "omrstudio.db")
ensure_presets(db, SETTINGS.data_dir())
win = MainWindow(db)
win.show()

# "Save your changes?" (Save / Discard / Cancel) is answered by the test; every question asked is recorded
from omrstudio.ui import widgets as W  # noqa: E402
import omrstudio.ui.exam.review_tab as review_tab_mod  # noqa: E402

ASKED = []
ANSWER = ["save"]


def fake_ask(parent, what, title=None):
    ASKED.append(what)
    return ANSWER[0]


W.ask_save = fake_ask
review_tab_mod.confirm = lambda *a, **k: True  # "Use sheet n as answer key A?" etc.


def pump(ms=150):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        errors.append(msg)


# ---- classes & roster import
from omrstudio.ui.classes_page import RosterImportDialog  # noqa: E402
from omrstudio.roster_io import parse_text  # noqa: E402

cid = db.insert("classes", {"name": "10-B", "created": "x"})
win.go("classes")
rows = parse_text("Student ID\tName\tSection\n1001\tNora Ali\tB\n1002\tMazen Odeh\tB\n1003\tJana Saleh\tB")
dlg = RosterImportDialog(win.classes_page, rows)
sts = dlg.students()
check(len(sts) == 3 and sts[0]["code"] == "1001" and sts[1]["name"] == "Mazen Odeh", "roster import guesses columns")
db.replace_students(cid, sts)
win.classes_page.refresh(cid)
check(win.classes_page.table.rowCount() == 3, "class page lists students")

# ---- new exam with versions layout
from omrstudio.ui.new_exam_dialog import NewExamDialog  # noqa: E402

lay = next(l for l in db.layouts() if "versions" in l["name"])
ned = NewExamDialog(win, lay["id"])
ned.name.setText("Physics quiz")
ned.klass.setCurrentIndex(ned.klass.findData(cid))
ned._save()
check(bool(ned.exam_id), "new exam created")
eid = ned.exam_id
win.open_exam(eid, "key")
pump(300)
s = win.session(eid)
kt = win.workspace.key_tab
kt.use_versions.setChecked(True)
pump(200)
check(not s.scoring.use_versions and kt.draft.scoring.use_versions and len(kt.draft.key_versions()) == 4,
      "switching versions on changes only the unsaved draft (4 keys shown)")
check(not kt.save_bar.isHidden() and "●" in win.workspace.step_buttons["key"].text(),
      "the save bar and the step-bar dot show there are unsaved changes")
kt.table.setCurrentIndex(kt.model.index(0, 1))
for i, letter in enumerate("ABCDABCD"):
    kt._typed(i, letter)
check(kt.draft.keys.get("A", [])[:8] == list("ABCDABCD") and not any(s.keys.get("A") or []),
      "typing letters fills key A on the draft — the exam's key is untouched until Save")
kt._switch_version("B")
kt.model.set_answer(0, "D")
check(kt.draft.keys["B"][0] == "D", "version B key independent")
n_act = len(db.activity(1000))
kt.save_changes()
check(s.scoring.use_versions and len(s.key_versions()) == 4 and s.keys["A"][:8] == list("ABCDABCD")
      and s.keys["B"][0] == "D", "Save writes the versions and both keys")
check(kt.save_bar.isHidden() and "●" not in win.workspace.step_buttons["key"].text(), "after Save nothing is pending")
new_acts = db.activity(1000)[:len(db.activity(1000)) - n_act]
check({a["action"] for a in new_acts} >= {"key_changed", "scoring_changed"} and
      any("8 answer" in (a["details"] or "") for a in new_acts), f"Save is logged with what changed: "
      f"{[a['details'] for a in new_acts]}")
# Discard: a slip on the pass mark is thrown away
old_pass = s.scoring.pass_percent
kt.pass_pct.setValue(old_pass + 15)
check(s.scoring.pass_percent == old_pass and "pass mark" in kt.unsaved_changes(), "an edited pass mark waits for Save")
kt.discard_changes()
check(kt.pass_pct.value() == old_pass and not kt.unsaved_changes(), "Discard puts the saved pass mark back")
# leaving the step with unsaved edits asks Save / Discard / Cancel
kt._switch_version("A")
kt.model.set_answer(9, "C")
ASKED.clear()
ANSWER[0] = "cancel"
moved = win.workspace.show_tab("scan")
check(not moved and win.workspace.current == "key" and len(ASKED) == 1 and kt.draft.keys["A"][9] == "C",
      "Cancel keeps you on the answer key with the edit")
ANSWER[0] = "discard"
win.workspace.show_tab("scan")
check(win.workspace.current == "scan" and (s.keys["A"] + [""] * 10)[9] == "" and not kt.unsaved_changes(),
      "Discard leaves without changing the key")
win.workspace.show_tab("key")
kt.model.set_answer(9, "C")
ANSWER[0] = "save"
win.workspace.show_tab("scan")
check(win.workspace.current == "scan" and s.keys["A"][9] == "C", "Save stores the edit and moves on")
win.workspace.show_tab("key")
pump(200)
from omrstudio.ui.exam.key_tab import GradeScaleDialog, PasteKeyDialog  # noqa: E402

pk = PasteKeyDialog(kt, kt.draft, "1-A, 2-B, 3-C")
check(pk.result_key[:3] == ["A", "B", "C"], "paste dialog parses numbered key")
gs = GradeScaleDialog(kt, s.scoring.grade_scale)
check(gs.scale()[0][1] == "A", "grade scale dialog round-trips")

# ---- process a few synthetic sheets for this exam (versions A/B)
import random  # noqa: E402

from omrstudio.demo import fill_sheet, qimage_to_gray, scanner_distort  # noqa: E402
from omrstudio.engine.layout import SheetSpec, build_geometry  # noqa: E402
from omrstudio.engine.loader import write_image  # noqa: E402
from omrstudio.engine.render import render_image  # noqa: E402

g = build_geometry(SheetSpec.from_dict(lay["spec"]))
base = qimage_to_gray(render_image(g, dpi=200))
rng = random.Random(3)
files = []
for i, code in enumerate(["00001001", "00001002", "00009999"]):
    ans = {f"q{j + 1}": rng.choice("ABCD") for j in range(60)}
    img = fill_sheet(base, g, 200, ans, code, "AB"[i % 2], rng)
    p = tmp / f"s{i}.jpg"
    write_image(p, scanner_distort(img, rng), 90)
    files.append(str(p))
win.import_files(eid, files)
t0 = time.time()
while (win.queue.busy() or win.queue._q.qsize()) and time.time() - t0 < 120:
    pump(200)
pump(500)
check(len(s.sheets) == 3, "3 sheets processed")
names = sorted(s.student_name(sh) for sh in s.sheets)
check(names == ["", "Mazen Odeh", "Nora Ali"], f"roster lookup with leading zeros: {names}")
unknown = [sh for sh in s.sheets if any(i.kind == "id_unknown" for i in s.issues(sh))]
check(len(unknown) == 1, "unknown ID flagged")
check(all(s.grades[sh["id"]].version in ("A", "B") for sh in s.sheets), "graded with version keys")

# ---- results grid editing & copy & modes
rt_ = win.workspace.results_tab
win.workspace.show_tab("results")
pump(300)
m = rt_.model
qcol = next(i for i, c in enumerate(m.cols) if c.kind == "q")
sid = m.rows[0]["id"]
old = s.by_id[sid]["answers"]["q1"]
new = "B" if old != "B" else "C"
m.setData(m.index(0, qcol), new)
from omrstudio.ui.exam.results_tab import PENDING_ROLE  # noqa: E402

check(s.by_id[sid]["answers"]["q1"] == old and m.data(m.index(0, qcol)) == new and
      m.data(m.index(0, qcol), PENDING_ROLE) is True and not rt_.save_bar.isHidden(),
      "a grid edit is shown (blue frame) but not saved until Save")
m.setData(m.index(0, qcol), old)
check(not m.pending and rt_.save_bar.isHidden(), "typing the saved value back leaves nothing to save")
m.setData(m.index(0, qcol), new)
rt_.discard_changes()
check(not m.pending and m.data(m.index(0, qcol)) == old, "Discard puts the saved answer back in the grid")
m.setData(m.index(0, qcol), new)
rt_.save_changes()
check(s.by_id[sid]["answers"]["q1"] == new and s.by_id[sid]["manual"].get("q1"), "Save stores the answer + manual flag")
check(m.data(m.index(0, qcol), 0x0100 + 11) is True, "grid shows change marker")
rt_.frozen.selectAll()
rt_.copy_selection()
check("Student ID" in QApplication.clipboard().text(), "copy puts a header row on the clipboard")
for mode in ("marks", "points", "answers"):
    rt_._set_mode(mode)
check(True, "view modes switch")

# ---- review edits, key toggle
rv = win.workspace.review_tab
win.workspace.show_tab("review")
rv.filter.setCurrentIndex(rv.filter.findData("all"))
pump(300)
rv.list.setCurrentRow(0)
pump(200)
rid = rv.sheet_id
q2_before = s.by_id[rid]["answers"]["q2"]
rv._typed(1, "D" if q2_before != "D" else "C")
q2_new = "D" if q2_before != "D" else "C"
check(s.by_id[rid]["answers"]["q2"] == q2_before and rv._view_sheet()["answers"]["q2"] == q2_new,
      "review typing shows the new answer but does not save it yet")
check("save" in rv.accept_btn.text().lower() and rv.discard_btn.isVisibleTo(rv),
      "the action bar offers Save & next and Discard")
rv._bubble_clicked("q3", "A")
check(rv._view_sheet()["answers"]["q3"] in ("A", ""), "clicking a bubble on the scan toggles it (pending)")
rv.id_edit.setText("1003")
rv._id_edited()
check(s.by_id[rid]["student_code"] != "1003" and "Jana Saleh" in rv.student_name.text(),
      "editing the ID shows the student at once, still unsaved")
ASKED.clear()
other = next(i for i in range(rv.list.count()) if rv.list.item(i).data(Qt.ItemDataRole.UserRole) != rid)
ANSWER[0] = "cancel"
rv.list.setCurrentRow(other)
check(len(ASKED) == 1 and rv.sheet_id == rid and rv.edits, "moving to another sheet asks first; Cancel stays")
rv._use_as_key()  # needs the saved answers: asks Save / Discard first
check(len(ASKED) == 2 and s.by_id[rid]["is_key"] == 0, "…and so does 'Use as answer key' (Cancel = nothing happens)")
ANSWER[0] = "save"
rv._use_as_key()
check(s.by_id[rid]["is_key"] == 1 and s.by_id[rid]["answers"]["q2"] == q2_new, "Save, then use as answer key")
check(s.student_name(s.by_id[rid]) == "Jana Saleh", "the saved ID re-links the student")
rv._use_as_key()
check(s.by_id[rid]["is_key"] == 0, "back to student")
rv._typed(4, "A")
rv._typed(4, "B")
rv.discard_changes()
check(not rv.edits and "save" not in rv.accept_btn.text().lower(), "Discard drops the corrections")
rv._typed(5, "C" if s.by_id[rid]["answers"]["q6"] != "C" else "D")
q6 = rv._view_sheet()["answers"]["q6"]
rv._accept_next()
check(bool(s.by_id[rid]["reviewed"]) and s.by_id[rid]["answers"]["q6"] == q6, "Enter saves the corrections and accepts")

# ---- reports for a version
rep = win.workspace.reports_tab
win.workspace.show_tab("reports")
rep.version.setCurrentIndex(rep.version.findData("A"))
rep.list.setCurrentRow(1)
pump(300)
check("Item analysis" in rep.html, "item analysis per version renders")

# ---- archive & exams page
win.exams_page._archive(eid, True)
win.go("exams")
check(win.exams_page.table.rowCount() == 0, "archived exam hidden")
win.exams_page.show_archived.setChecked(True)
pump(100)
check(win.exams_page.table.rowCount() == 1, "archived exam visible with toggle")

# ---- settings dialog save (no restart-triggering changes)
from omrstudio.ui.settings_dialog import SettingsDialog  # noqa: E402

check(SETTINGS["flag_blank"] is True and SETTINGS["settings_rev"] == 2,
      "old settings files are migrated: unanswered questions are flagged")
sd = SettingsDialog(win)
sd.w["flag_blank"].setChecked(False)
sd._save()
check(SETTINGS["flag_blank"] is False, "settings saved")
SETTINGS.set("flag_blank", True)

# ---- template editor: draw a box
from PySide6.QtCore import QRectF  # noqa: E402

from omrstudio.ui.template_editor import TemplateEditorDialog  # noqa: E402

te = TemplateEditorDialog(win)
p = tmp / "blank.png"
write_image(p, qimage_to_gray(render_image(g, dpi=150)))
te._load_reference(str(p))
te._start_draw("questions")
te._rect_drawn(QRectF(100, 900, 200, 300))
check(len(te.items) == 1 and te.items[0].block.rows == 10, "template editor adds a questions box")
te.p_rows.setValue(5)
check(te.items[0].block.rows == 5, "block properties update")

# ---- per-question points: range dialog, partial credit, typing in Points
from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402

from omrstudio.grading import grade_sheet  # noqa: E402
from omrstudio.ui.exam.key_tab import PointsDialog  # noqa: E402

win.exams_page._archive(eid, False)
win.open_exam(eid, "key")
pump(300)
kt = win.workspace.key_tab
kt._switch_version("A")
pdlg = PointsDialog(kt, kt.draft, [])
pdlg.first.setValue(21)
pdlg.last.setValue(30)
pdlg.points.setValue(2)
pdlg._apply()
kt.questions_edited()
check([q.points for q in kt.draft.questions[20:30]] == [2.0] * 10 and s.questions[25].points == 1.0,
      "Set points… changes the draft only (the weights are not saved by accident)")
check("points of 10 question(s)" in kt.unsaved_changes(), f"the save bar says what changed: {kt.unsaved_changes()}")
ASKED.clear()
ANSWER[0] = "discard"
win.go("home")
check(len(ASKED) == 1 and [q.points for q in s.questions[20:30]] == [1.0] * 10,
      "leaving the exam asks; Discard keeps the old weights")
win.open_exam(eid, "key")
pump(300)
kt._switch_version("A")
pdlg = PointsDialog(kt, kt.draft, [])
pdlg.first.setValue(21)
pdlg.last.setValue(30)
pdlg.points.setValue(2)
pdlg._apply()
kt.questions_edited()
kt.save_changes()
check([q.points for q in s.questions[20:30]] == [2.0] * 10 and s.questions[19].points == 1.0,
      "Set points… + Save changes only the chosen range")
check(abs(sum(q.points for q in s.questions if not q.dropped) - 70) < 1e-9, "total possible = 50×1 + 10×2 = 70")
check(any("Q21–30: points 1 → 2" in (a["details"] or "") for a in db.activity(20)),
      "the activity log says which questions got which points")
keyed = s.keyed(kt.version)
want = sum(q.points for q in s.questions if not q.dropped and (keyed is None or q.label in keyed))
check(abs(s.total_points(kt.version) - want) < 1e-9 and f"{want:g}" in kt.progress.text(),
      f"total points of the keyed questions shown next to the answer count ({want:g})")
kt.model.setData(kt.model.index(0, kt.model.col_of("partial")), "B=0.5")
check(kt.draft.questions[0].partial == {"B": 0.5} and not s.questions[0].partial, "partial credit typed as B=0.5 (draft)")
kt.model.setData(kt.model.index(1, kt.model.col_of("points")), 3)
check(kt.draft.questions[1].points == 3.0 and s.questions[1].points == 1.0, "points cell edits one question (draft)")
kt.save_changes()
check(s.questions[0].partial == {"B": 0.5} and s.questions[1].points == 3.0, "…both saved with Save")
pg = grade_sheet({"q1": "B"}, "A", s.questions[:1], {"A": ["A"]}, s.scoring)
check(pg.items[0].status == "partial" and pg.score == 0.5, "partial credit is scored")
kt.table.setCurrentIndex(kt.model.index(2, kt.model.col_of("points")))
before_key = list(kt.draft.keys["A"])
kt.table.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_2, Qt.KeyboardModifier.NoModifier, "2"))
check(kt.draft.keys["A"] == before_key, "typing a number in Points does not change the answer key")
kt.discard_changes()

# ---- mark-reading sensitivity (0-100 %)
from omrstudio.ui.reading_dialog import ReadingDialog  # noqa: E402

pv = s.preview_reading(30)
check({"double", "flagged", "blank", "changed"} <= set(pv["after"]), "sensitivity preview computes")
s.apply_reading(30)
check(s.reading_sensitivity == 30 and s.exam["settings"]["reading"]["sensitivity"] == 30,
      "sensitivity is stored per exam")
check(s.by_id[rid]["answers"]["q2"] == q2_new, "manual corrections survive a sensitivity change")
rdlg = ReadingDialog(win, s)
rdlg.slider.setValue(60)
pump(450)
check(rdlg.rows["double"][1].text() != "" and rdlg.value.text() == "60%", "sensitivity dialog shows a live preview")
rdlg._apply()
check(s.reading_sensitivity == 60, "dialog applies the new sensitivity")
win.workspace.show_tab("review")
pump(200)
sb_ = win.workspace.review_tab.sens_btn
check("60%" in sb_.text() + sb_.toolTip(), "Review tab shows the exam's sensitivity (on the button or, when the "
      "scan column is narrow, in its tooltip)")

# ---- template editor: a rough box snaps onto the printed bubbles
sys.path.insert(0, str(ROOT / "tests"))
from test_custom_form import blocks_from_geometry  # noqa: E402

te2 = TemplateEditorDialog(win)
te2._load_reference(str(p))
blk = next(b for b in blocks_from_geometry(g, 150) if b.kind == "questions")
blk.x += 0.3 * blk.w / blk.cols
blk.y -= 0.2 * blk.h / blk.rows
true_x = blk.x - 0.3 * blk.w / blk.cols
te2._add_block(blk)
ok = te2._snap(te2.items[-1], quiet=True)
check(ok and abs(te2.items[-1].block.x - true_x) < 0.12 * blk.w / blk.cols, "snap-to-bubbles corrects a box drawn off")

# ---- template editor: drag single columns / rows of a box (by tab, by bubble, by mouse, by keys) + undo
from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402

te2.resize(1300, 860)
te2.show()
pump(300)
item = te2.items[-1]
te2.blocks.setCurrentRow(len(te2.items) - 1)
b = item.block
xs0, ys0 = b.centers()
x0, w0 = b.x, b.w
n0 = len(te2._undo)
item.begin_part("col", 2, QPointF(xs0[2], b.y))
item.drag_part(QPointF(xs0[2] + 7, b.y + 3))
item.end_part()
xs1, ys1 = b.centers()
check(abs(xs1[2] - (xs0[2] + 7)) < 0.05 and all(abs(xs1[c] - xs0[c]) < 0.05 for c in range(len(xs0)) if c != 2)
      and all(abs(p - q) < 0.05 for p, q in zip(ys1, ys0)), "dragging a column tab moves only that column (sideways)")
cw_ = b.w / len(xs1)
check(abs((b.x + cw_ / 2) - xs1[0]) < 0.05 and abs((b.x + b.w - cw_ / 2) - xs1[-1]) < 0.05,
      "the box keeps hugging its first and last column")
x1 = b.x
item.begin_part("col", 0, QPointF(xs1[0], b.y))
item.drag_part(QPointF(xs1[0] - 6, b.y))
item.end_part()
xs2, _ = b.centers()
check(abs(xs2[0] - (xs1[0] - 6)) < 0.05 and b.x < x1 - 5 and all(abs(xs2[c] - xs1[c]) < 0.05 for c in range(1, len(xs1))),
      "moving the first column stretches the box with it; the other columns stay put")
rows_, cols_ = len(ys1), len(xs1)
r_, c_ = min(3, rows_ - 1), min(1, cols_ - 1)
te2.canvas.zoom(3.0)  # fine adjustments are made zoomed in (a drag starts after 4 screen pixels)
bub = item._cells[(r_, c_)]
start = bub.mapToScene(bub.rect().center())
item.begin_part("cell", (r_, c_), start)
item.drag_part(start + QPointF(0.4, 10.0))
item.end_part()
_, ys3 = b.centers()
check(abs(ys3[r_] - (ys1[r_] + 10.0)) < 0.05 and abs(b.centers()[0][c_] - xs2[c_]) < 0.05,
      f"dragging a circle up/down moves its whole row, not its column ({ys3[r_] - ys1[r_]:.1f} px)")
# a real mouse drag on the canvas: press a circle and drag it sideways
view = te2.canvas
bub = item._cells[(min(5, rows_ - 1), cols_ - 1)]
c_last = cols_ - 1
sp = bub.mapToScene(bub.rect().center())
vp = view.mapFromScene(sp)
before = b.centers()[0][c_last]
for typ, pos, btn, btns in ((QEvent.Type.MouseButtonPress, vp, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton),
                            (QEvent.Type.MouseMove, vp + QPointF(6, 1).toPoint(), Qt.MouseButton.NoButton,
                             Qt.MouseButton.LeftButton),
                            (QEvent.Type.MouseMove, vp + QPointF(20, 2).toPoint(), Qt.MouseButton.NoButton,
                             Qt.MouseButton.LeftButton),
                            (QEvent.Type.MouseButtonRelease, vp + QPointF(20, 2).toPoint(), Qt.MouseButton.LeftButton,
                             Qt.MouseButton.NoButton)):
    QApplication.sendEvent(view.viewport(), QMouseEvent(typ, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                                                       btn, btns, Qt.KeyboardModifier.NoModifier))
    pump(30)
moved = b.centers()[0][c_last] - before
check(abs(moved - 20 / view.transform().m11()) < 1.0, f"a mouse drag on a circle moves its column ({moved:.1f} px)")
n_undo = len(te2._undo)
item.active = {"col": 1, "row": None}
xb = b.centers()[0][1]
for _ in range(3):
    item.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
check(abs(b.centers()[0][1] - (xb + 3)) < 0.05 and len(te2._undo) == n_undo + 1,
      "arrow keys nudge the picked column 1 px at a time (one undo step)")
for _ in range(len(te2._undo) - n0):
    te2.undo()
item = te2.items[-1]
check(all(abs(a - b_) < 0.05 for a, b_ in zip(item.block.centers()[0] + item.block.centers()[1], xs0 + ys0)),
      "Undo takes every column and row back")
te2.redo()
check(len(te2._redo) >= 1 and te2.undo_btn.isEnabled(), "Redo works")
te2.blocks.setCurrentRow(len(te2.items) - 1)
te2._even_spacing()
check(not te2.items[-1].block.dx and not te2.items[-1].block.dy, "Even spacing puts columns/rows back at equal distances")
n_items = len(te2.items)
te2.items[-1].keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
pump(100)
check(len(te2.items) == n_items - 1, "the Delete key removes the selected box")
te2.undo()
check(len(te2.items) == n_items and te2.blocks.count() == n_items, "…and Undo brings it back")
tmpl, info_t = te2._template()
check("bubble_offsets" in info_t, "column/row positions are saved with the form")
te2._dirty = False
te2.reject()

# ======================================================================================================
# Only the questions in the answer key · "not answered" flags · Delete key + Undo · live scanner · key scan
# ======================================================================================================
import shutil  # noqa: E402

from PySide6.QtCore import QItemSelectionModel, QObject, Signal  # noqa: E402

import omrstudio.ui.exam.scan_tab as scan_tab_mod  # noqa: E402
from omrstudio.examops import create_exam  # noqa: E402
from omrstudio.grading import ScoringCfg  # noqa: E402
from omrstudio.reports.data import result_columns  # noqa: E402
from omrstudio.session import norm_code  # noqa: E402
from omrstudio.ui.exam.results_tab import SHEET_ROLE  # noqa: E402


def wait_until(cond, limit=90):
    t0 = time.time()
    while not cond() and time.time() - t0 < limit:
        pump(100)
    return cond()


def wait_queue():
    wait_until(lambda: not (win.queue.busy() or win.queue._q.qsize()), 120)
    pump(400)


quiz = next(l for l in db.layouts() if l["name"].startswith("Quiz"))
qg = build_geometry(SheetSpec.from_dict(quiz["spec"]))
qbase = qimage_to_gray(render_image(qg, dpi=200))
KEY10 = list("ABCDABCDAB")  # the exam uses only questions 1-10 of the 20 on the form
clean = {f"q{i + 1}": KEY10[i] for i in range(10)}
with_blank = {k: v for k, v in clean.items() if k != "q3"}  # keyed question 3 left empty


def make_sheet(name, answers, code, seed):
    r = random.Random(seed)
    path = tmp / name
    write_image(path, scanner_distort(fill_sheet(qbase, qg, 200, answers, code, "", r, erasures=0), r, 0.6), 92)
    return str(path)


eid2 = create_exam(db, "Key-only quiz", quiz["id"], None)
win.open_exam(eid2, "key")
pump(300)
s2 = win.session(eid2)
s2.set_key("A", KEY10 + [""] * 10)
check(s2.scope_labels() == {f"q{i + 1}" for i in range(10)}, "scope = the 10 questions that have a key answer")
win.import_files(eid2, [make_sheet("a1.jpg", clean, "1001", 11), make_sheet("a2.jpg", with_blank, "1002", 12)])
wait_queue()
codes = {norm_code(sh["student_code"]): sh for sh in s2.sheets}
sa, sb = codes.get("1001"), codes.get("1002")
check(sa is not None and sb is not None, "two quiz sheets read")
check(any(i.kind == "blank" and i.label == "q3" and i.severity == "blank" for i in s2.issues(sb)),
      "a keyed question the student left empty is flagged as 'not answered'")
check(not s2.issues(sa), "a fully answered sheet has no problems (questions 11-20 are not in the key)")
check(not any(i.label in {f"q{k}" for k in range(11, 21)} for sh in s2.sheets for i in s2.issues(sh)),
      "questions without a key answer are never flagged")
check(len([c for c in result_columns(s2) if c.kind == "q"]) == 10 and s2.grades[sb["id"]].possible == 10,
      "Results and scores use only the 10 keyed questions")
win.workspace.show_tab("review")
pump(300)
rv2 = win.workspace.review_tab
rv2.select_sheet(sb["id"])
pump(300)
m2 = rv2.answers_model
bg = m2.data(m2.index(2, 0), Qt.ItemDataRole.BackgroundRole)
check(m2.flagged.get("q3") == "blank" and bg is not None and bg.name().lower() == SETTINGS["color_blank"].lower(),
      "the Review panel shows 'not answered' in its own (violet) colour")
check(rv2.answers.isRowHidden(15) and not rv2.answers.isRowHidden(2), "skipped questions are hidden on the Review tab")
check(any("not answered" in rv2.issues.item(i).text() for i in range(rv2.issues.count())),
      "the problem list says 'not answered'")
sc2 = ScoringCfg.from_dict(s2.scoring.to_dict())
sc2.key_only = False
s2.set_scoring(sc2)
check(len([c for c in result_columns(s2) if c.kind == "q"]) == 20 and any(i.label == "q15" for i in s2.issues(sa)),
      "switching 'Only questions in the key' off checks every question again")
sc2.key_only = True
s2.set_scoring(sc2)

# ---- Results: select student records and press Delete; Undo brings them back
win.workspace.show_tab("results")
pump(300)
rt2 = win.workspace.results_tab
ids = [rt2.proxy.index(r, 0).data(SHEET_ROLE) for r in range(2)]
img_rel = s2.by_id[ids[0]]["image"]
rt2.frozen.selectRow(0)
rt2.frozen.selectionModel().select(rt2.proxy.index(1, 0), QItemSelectionModel.SelectionFlag.Select |
                                   QItemSelectionModel.SelectionFlag.Rows)
pump(50)
check(rt2.del_btn.isVisible() and "2" in rt2.del_btn.text(), "selecting two student rows offers 'Delete (2)'")
rt2.frozen.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
pump(200)
check(not s2.sheets, "the Delete key removes the selected student records")
check(not (s2.folder / img_rel).exists() and (s2.folder / "trash" / img_rel).exists(),
      "their scans wait in the trash until the Undo is gone")
check(win.workspace.info_bar.isVisible() and win.workspace.info_bar.action.text() == "Undo", "an Undo is offered")
win.workspace.info_bar._run_action()
pump(200)
check(set(ids) <= set(s2.by_id) and (s2.folder / img_rel).exists() and s2.grades.get(ids[0]) is not None,
      "Undo restores the records, their scans and their grades")


# ---- live scanning with a stand-in scanner (WIA is not available in tests)
class FakeScanner(QObject):
    pageScanned = Signal(str)
    status = Signal(str, int)
    finishedScan = Signal(int, str)
    feeder = []
    instances = []

    def __init__(self, device_id, out_dir, dpi=200, color="gray", feeder=True, duplex=False, parent=None,
                 max_pages=0, flatbed_fallback=False, show_ui=False, parent_rect=None):
        super().__init__(parent)
        self.out_dir, self.max_pages = Path(out_dir), max_pages
        self.files = list(FakeScanner.feeder)
        self.step_mode = False
        self.sent = 0
        self._stop = self._hold = self._waiting = self._running = False
        FakeScanner.instances.append(self)

    def isRunning(self):
        return self._running

    def wait(self, ms=0):
        return True

    def start(self):
        self._running = True
        QTimer.singleShot(0, self._next)

    def _next(self):
        if self._stop or not self.files or (self.max_pages and self.sent >= self.max_pages):
            self._running = False
            self.finishedScan.emit(self.sent, "")
            return
        if self._hold:
            self._waiting = True
            return
        self.status.emit("Scanning page {n}…", self.sent + 1)
        src = Path(self.files.pop(0))
        self.out_dir.mkdir(parents=True, exist_ok=True)
        dst = self.out_dir / f"scan-{len(FakeScanner.instances)}-{self.sent}-{src.name}"
        shutil.copy(src, dst)
        self.sent += 1
        self._waiting = self.step_mode  # like the real thread: hold after the page until release()
        self.pageScanned.emit(str(dst))
        if not self.step_mode:
            QTimer.singleShot(0, self._next)

    def release(self):
        if self._waiting and not self._hold:
            self._waiting = False
            QTimer.singleShot(0, self._next)

    def hold(self):
        self._hold = True

    def resume(self):
        self._hold = False
        if self._waiting:
            self._waiting = False
            QTimer.singleShot(0, self._next)

    def stop(self):
        self._stop = True
        self._waiting = False
        QTimer.singleShot(0, self._next)


summaries = []


class FakeSummary:
    def __init__(self, parent, live):
        summaries.append(live.open_problems())
        self.chosen = None

    def exec(self):
        return 0


real_make, real_summary = devices_mod.make_scan_thread, scan_tab_mod.ScanSummaryDialog
devices_mod.make_scan_thread = FakeScanner
scan_tab_mod.ScanSummaryDialog = FakeSummary
st = win.workspace.scan_tab
win.workspace.show_tab("scan")
check(wait_until(lambda: st.scanners and st.scan_btn.isEnabled(), 10) and st.scanner.currentData() == "fake",
      "the Scan step lists the scanners it found (on a worker thread)")
check("WIA" in st.scanner_hint.text() and "TWAIN" in st.scanner_hint.text(),
      f"a WIA-only scanner gets the tip about the faster TWAIN driver: {st.scanner_hint.text()}")

FakeScanner.feeder = [make_sheet("p1.jpg", clean, "3001", 21), make_sheet("p2.jpg", with_blank, "3002", 22),
                      make_sheet("p3.jpg", clean, "3003", 23)]
st.mode.set_value("pause", emit=True)
st._scan()
wait_until(lambda: st.live is not None and (st.live.paused_sheet is not None or st.live.done))
live = st.live
paused = s2.by_id.get(live.paused_sheet)
check(paused is not None and norm_code(paused["student_code"]) == "3002",
      "pause mode: the scanner stops at the sheet with an unanswered question")
check(FakeScanner.instances[-1].sent == 2, "…and does not feed the next sheet until that one is checked")
check(win.workspace.current == "review" and win.workspace.review_tab.sheet_id == live.paused_sheet,
      "the sheet the scanner stopped at opens on the Review tab")
check(win.workspace.scan_bar.isVisible() and "paused" in win.workspace.scan_bar.text.text().lower(),
      "the scan bar says the scanner is paused and why")
check("continue" in win.workspace.review_tab.accept_btn.text().lower(), "Accept says it continues scanning")
win.workspace.review_tab._accept_next()
wait_until(lambda: live.done)
pump(300)
check(live.done and FakeScanner.instances[-1].sent == 3 and len(live.sheet_ids) == 3,
      "Enter accepts the sheet and the scanner feeds the rest of the stack")
check(not summaries and not win.workspace.scan_bar.isVisible(), "nothing left to check: no list, scan bar hidden")

FakeScanner.feeder = [make_sheet("e1.jpg", clean, "4001", 31), make_sheet("e2.jpg", with_blank, "4002", 32),
                      make_sheet("e3.jpg", clean, "4003", 33)]
st.mode.set_value("end", emit=True)
st._scan()
wait_until(lambda: st.live is not live and st.live.done)
pump(300)
check(st.live.paused_sheet is None and FakeScanner.instances[-1].sent == 3,
      "review-at-the-end mode never stops the scanner")
check(len(summaries) == 1 and len(summaries[0]) == 1 and
      norm_code(s2.by_id[summaries[0][0]]["student_code"]) == "4002",
      "…and lists the sheet that needs a check when the stack is finished")
check(SETTINGS["scan_on_problem"] == "end", "the chosen scanner mode is remembered")

# ---- answer key straight from the scanner
win.workspace.show_tab("key")
pump(200)
kt2 = win.workspace.key_tab
s2.set_key("A", [""] * 20)
FakeScanner.feeder = [make_sheet("key.jpg", clean, "000000", 41)]
kt2._scan_key_from_scanner()
pump(300)
check(kt2.draft.keys["A"][:10] == KEY10 and not any(kt2.draft.keys["A"][10:]) and not any(s2.keys["A"]),
      "Scan key sheet reads the key into the draft; questions left empty stay out of the key")
check("skipped" in kt2.progress.text(), f"the key tab shows how many questions are skipped: {kt2.progress.text()}")
check("Save" in win.workspace.info_bar.text.text(), "the message asks to check the key and press Save")
win.workspace.info_bar._run_action()  # Undo
check(not any(kt2.draft.keys["A"]) and not kt2.unsaved_changes(), "Undo puts the previous key back")
FakeScanner.feeder = [make_sheet("key2.jpg", clean, "000000", 42)]
kt2._scan_key_from_scanner()
pump(300)
kt2.save_changes()
check(s2.keys["A"][:10] == KEY10, "Save stores the scanned key")
check(any(a["action"] == "key_scanned" and "Fake scanner" in (a["details"] or "") for a in db.activity(40)),
      "the saved scanned key is in the activity log, with the scanner")
devices_mod.make_scan_thread = real_make

# ---- the real TWAIN path: helper process + strict stand-in driver (tests/fake_twain.py) through the whole app
from omrstudio.scanning import twain as twain_mod  # noqa: E402
from omrstudio.ui.exam import live_scan as live_scan_mod  # noqa: E402

TW = devices_mod.Scanner("twain:Fake DS-870", "Fake DS-870", "twain", ("twain:Fake DS-870", "fake"))
FAKE_SCANNERS[:] = [TW]
twain_report = tmp / "twain-report.json"


def twain_driver(pages, **cfg):
    cfg.update(pages=pages, report=str(twain_report))
    os.environ["OMRSTUDIO_TWAIN_FAKE"] = str(ROOT / "tests" / "fake_twain.py")
    os.environ["OMRSTUDIO_TWAIN_FAKE_CONFIG"] = json.dumps(cfg)
    twain_report.unlink(missing_ok=True)


def twain_clean():
    rep = json.loads(twain_report.read_text(encoding="utf-8")) if twain_report.exists() else {"violations": ["none"]}
    return rep["violations"] == [], rep


win.workspace.show_tab("scan")
st._load_scanners(True)
check(wait_until(lambda: st.scanners == [TW], 10) and st.scanner.currentData() == TW.id,
      "the saved WIA scanner is now scanned through its TWAIN driver (one entry per scanner)")
check("TWAIN" in st.scanner_hint.text() and "continuous" in st.scanner_hint.text().lower(),
      f"the Scan step says it scans continuously with TWAIN: {st.scanner_hint.text()}")
s2.set_key("A", KEY10 + [""] * 10)
n_before = len(s2.sheets)
twain_driver([make_sheet("t1.jpg", clean, "5001", 51), make_sheet("t2.jpg", with_blank, "5002", 52),
              make_sheet("t3.jpg", clean, "5003", 53), make_sheet("t4.jpg", clean, "5004", 54)], page_ms=40)
st.mode.set_value("pause", emit=True)
st._scan()
check(wait_until(lambda: st.live is not None and (st.live.paused_sheet is not None or st.live.done), 60),
      "TWAIN: the stack starts scanning")
live = st.live
paused = s2.by_id.get(live.paused_sheet)
check(paused is not None and norm_code(paused["student_code"]) == "5002",
      "TWAIN pause mode: the scanner stops at the sheet with an unanswered question")
check(win.workspace.current == "review" and "paused" in win.workspace.scan_bar.text.text().lower(),
      "…it opens on the Review tab and the scan bar says why")
win.workspace.review_tab._accept_next()
check(wait_until(lambda: live.done, 60), "Enter accepts it and the TWAIN scanner feeds the rest")
pump(300)
codes_now = {norm_code(sh["student_code"]) for sh in s2.sheets}
check(len(s2.sheets) == n_before + 4 and {"5001", "5002", "5003", "5004"} <= codes_now and not live.error,
      "every sheet of the TWAIN stack was read into the exam")
ok, rep = twain_clean()
check(ok and rep["caps"].get(str(twain_mod.CAP_AUTOFEED)) is True,
      f"the driver was used by the book, with continuous feeding on: {rep.get('violations')}")
check(any(a["action"] == "scan" and "TWAIN" in (a["details"] or "") and "pages/min" in (a["details"] or "")
          for a in db.activity(20)), "the activity log says the stack went through TWAIN, and how fast")
check(any(a["action"] == "scan_started" and "TWAIN" in (a["details"] or "") for a in db.activity(20)),
      "…and that the scanner was started with TWAIN")

# review at the end: no stops; speed in the status while scanning
twain_driver([make_sheet(f"u{i}.jpg", with_blank if i == 2 else clean, f"600{i}", 60 + i) for i in range(6)],
             page_ms=60)
st.mode.set_value("end", emit=True)
summaries.clear()
scan_tab_mod.ScanSummaryDialog = FakeSummary
st._scan()
saw_rate = []
wait_until(lambda: (saw_rate.append("pages/min" in st.live.text()) or st.live.done), 60)
check(st.live.done and len(st.live.sheet_ids) == 6 and any(saw_rate), "the scan bar shows the speed in pages/min")
check(len(summaries) == 1 and len(summaries[0]) == 1, "…and the sheet with a problem is listed at the end")

# Stop: the sheets already inside the scanner still come in, nothing is lost
twain_driver([make_sheet(f"v{i}.jpg", clean, f"700{i}", 70 + i) for i in range(8)], page_ms=150, in_path=2)
st._scan()
wait_until(lambda: st.live.pages >= 2, 60)
st._cancel()
check(wait_until(lambda: st.live.done, 60), "Stop ends the TWAIN run")
n_stop = len(st.live.sheet_ids)
check(2 <= n_stop < 8 and not st.live.error and twain_clean()[0],
      f"after Stop the sheets already in the scanner were read too ({n_stop} of 8), cleanly")

# a double feed stops the scanner with a clear message
twain_driver([make_sheet(f"w{i}.jpg", clean, f"800{i}", 80 + i) for i in range(5)], fail_at={"page": 3, "cc": 21})
summaries.clear()
st._scan()
check(wait_until(lambda: st.live.done, 60) and "two sheets" in st.live.error.lower() and len(st.live.sheet_ids) == 2,
      f"a double feed stops the scanner with a clear message: {st.live.error}")

# the answer key with the TWAIN scanner (one page)
win.workspace.show_tab("key")
pump(200)
s2.set_key("A", [""] * 20)
twain_driver([make_sheet("tkey.jpg", clean, "000000", 91), make_sheet("tkey2.jpg", clean, "1234", 92)])
kt2._scan_key_from_scanner()
pump(300)
check(kt2.draft.keys["A"][:10] == KEY10, "Scan key sheet works through TWAIN too")
check(twain_clean()[1].get("sent") == 1, "…and the key scan takes exactly one sheet from the feeder")
kt2.discard_changes()
for k in ("OMRSTUDIO_TWAIN_FAKE", "OMRSTUDIO_TWAIN_FAKE_CONFIG"):
    os.environ.pop(k, None)
FAKE_SCANNERS[:] = [devices_mod.Scanner("fake", "Fake scanner", "wia", ("fake",))]
scan_tab_mod.ScanSummaryDialog = real_summary

# ---- several versions (models) on a sheet WITHOUT version bubbles
from PySide6.QtWidgets import QDialog  # noqa: E402

ned2 = NewExamDialog(win, quiz["id"])
ned2.name.setText("Quiz with models")
check([ned2.versions.itemData(i) for i in range(ned2.versions.count())] == [1, 2, 3, 4, 5, 6, 7, 8],
      "the new-exam dialog offers 1–8 versions for a sheet without version bubbles")
ned2.versions.setCurrentIndex(ned2.versions.findData(2))
ned2._save()
s3 = win.session(ned2.exam_id)
check(s3.scoring.use_versions and s3.key_versions() == ["A", "B"], "an exam can have 2 versions (models) A and B")
KEY_B = list("DCBADCBADC")
s3.set_key("A", KEY10 + [""] * 10)
s3.set_key("B", KEY_B + [""] * 10)
win.open_exam(ned2.exam_id, "scan")
pump(300)
st = win.workspace.scan_tab
check(st.version_row.isVisible() and st.batch_version.count() == 3, "the Scan step asks for the stack's version")
st.batch_version.setCurrentIndex(st.batch_version.findData("A"))
st._batch_version_chosen()
win.import_files(ned2.exam_id, [make_sheet("vA.jpg", clean, "5001", 51)])
wait_queue()
asked = []


class FakeAsk:
    answer = "B"

    def __init__(self, parent, session):
        asked.append(1)
        self.chosen = FakeAsk.answer

    def exec(self):
        return QDialog.DialogCode.Accepted


real_ask = scan_tab_mod.VersionAskDialog
scan_tab_mod.VersionAskDialog = FakeAsk
s3.batch_version = ""
st.import_files([make_sheet("vB.jpg", {f"q{i + 1}": KEY_B[i] for i in range(10)}, "5002", 52)])
wait_queue()
FakeAsk.answer = ""  # "Decide later on the Review tab"
s3.batch_version = ""
st.import_files([make_sheet("vX.jpg", clean, "5003", 53)])
wait_queue()
scan_tab_mod.VersionAskDialog = real_ask
by3 = {norm_code(sh["student_code"]): sh for sh in s3.sheets}
a3, b3, x3 = by3.get("5001"), by3.get("5002"), by3.get("5003")
check(a3 and a3["version"] == "A" and s3.grades[a3["id"]].score == 10, "a stack scanned as version A uses key A")
check(len(asked) == 2 and b3 and b3["version"] == "B" and s3.grades[b3["id"]].score == 10,
      "importing without a version asks once; version B sheets use key B")
check(x3 and not x3["version"] and x3["id"] not in s3.grades and
      any(i.kind == "version" for i in s3.issues(x3)), "a sheet without a version is flagged and not graded")
check(not any(i.label in {f"q{k}" for k in range(11, 21)} for i in s3.issues(x3)),
      "…and only the questions in the keys are checked on it")
s3.set_versions([x3["id"]], "A")
check(s3.by_id[x3["id"]]["version"] == "A" and s3.grades[x3["id"]].score == 10,
      "setting its version (Results -> Set version) grades it with that key")
s3.set_key("B", [""] * 20)
check(s3.keys_missing() == ["B"] and b3["id"] not in s3.grades,
      "a version without a key is never graded with another version's key")
win.workspace._update_header()
check("!" in win.workspace.step_buttons["key"].text(), "the Answer key step warns that version B has no key")
s3.set_key("B", KEY_B + [""] * 10)
check(s3.grades[b3["id"]].score == 10, "entering key B grades its sheets")
ned3 = NewExamDialog(win, lay["id"])
check([ned3.versions.itemData(i) for i in range(ned3.versions.count())] == [1, 4],
      "a sheet with version bubbles offers 'read from the version bubbles'")

# ======================================================================================================
# Save / Discard everywhere · class list · PDF export · Review layout · click vs drag · autosave
# ======================================================================================================
from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtPdf import QPdfDocument  # noqa: E402

from omrstudio.ui.image_view import SheetView  # noqa: E402

# ---- class list: typing, adding and removing students wait for Save
win.go("classes")
cp = win.classes_page
cp.refresh(cid)
pump(100)
row_of = {cp.table.item(r, 1).text(): r for r in range(cp.table.rowCount())}
nora = cp.table.item(row_of["Nora Ali"], 1)
nora_id = nora.data(Qt.ItemDataRole.UserRole)
nora.setText("Nora A. Ali")
check(db.one("SELECT name FROM students WHERE id = ?", (nora_id,))["name"] == "Nora Ali" and
      not cp.save_bar.isHidden() and "1 student(s) changed" in cp.unsaved_changes(),
      "editing a student's name waits for Save (save bar shown)")
cp._add_row()
r_new = cp.table.rowCount() - 1
cp.table.item(r_new, 0).setText("1004")
cp.table.item(r_new, 1).setText("Omar Haddad")
cp.table.clearSelection()
cp.table.selectRow(row_of["Mazen Odeh"])
cp._delete_rows()
check(len(db.students(cid)) == 3 and "1 added" in cp.unsaved_changes() and "1 removed" in cp.unsaved_changes(),
      f"adding and removing students are pending too: {cp.unsaved_changes()}")
ASKED.clear()
ANSWER[0] = "cancel"
win.go("home")
check(win.pages.currentWidget() is cp and len(ASKED) == 1, "leaving the class list with unsaved edits asks first")
cp.save_changes()
names = sorted(st["name"] for st in db.students(cid))
check(names == ["Jana Saleh", "Nora A. Ali", "Omar Haddad"], f"Save stores the edits, the new and the removed student: "
      f"{names}")
check(win.session(eid).student_for("1004")["name"] == "Omar Haddad", "open exams see the saved class list")
check(any(a["action"] == "roster_changed" for a in db.activity(10)), "the class-list change is in the activity log")
cp.table.item(0, 1).setText("Someone else")
cp.discard_changes()
check(cp.table.item(0, 1).text() != "Someone else" and not cp.unsaved_changes(), "Discard reloads the saved class list")
ANSWER[0] = "save"

# ---- results as PDF (results table with colour-coded answers; one page per student)
from omrstudio.ui.exam.export_pdf import ResultsPdfDialog  # noqa: E402

win.open_exam(eid, "results")
pump(300)
rt3 = win.workspace.results_tab
all_ids = [sh["id"] for sh in rt3.model.rows]
pdf1 = tmp / "results-table.pdf"
dlg = ResultsPdfDialog(rt3, s, "table", all_ids, rt3._rows_in_view(), [], False)
dlg._ask_path = lambda default: str(pdf1)
dlg._export()
doc = QPdfDocument()
doc.load(str(pdf1))
text = " ".join(doc.getAllText(i).text() for i in range(doc.pageCount()))
size = doc.pagePointSize(0)
check(dlg.path == str(pdf1) and doc.pageCount() >= 1 and size.width() > size.height(),
      f"results table PDF written ({doc.pageCount()} page(s), landscape with the answers)")
low = text.lower()
check("jana saleh" in low and "00009999" in low and "answers" in low and "key" in low,
      "the PDF lists the students, their answers and the key")
check(any(a["action"] == "export" and "PDF" in (a["details"] or "") for a in db.activity(5)),
      "the PDF export is in the activity log")
pdf2 = tmp / "results-short.pdf"
dlg = ResultsPdfDialog(rt3, s, "table", all_ids, rt3._rows_in_view(), all_ids[:1], True)
dlg.with_answers.setChecked(False)
dlg._ask_path = lambda default: str(pdf2)
check(dlg.who.currentData() == "selected", "right-click → Export as PDF starts with the selected students")
dlg._export()
doc2 = QPdfDocument()
doc2.load(str(pdf2))
t2 = doc2.getAllText(0).text()
size2 = doc2.pagePointSize(0)
check(size2.height() > size2.width() and t2.count("Nora A. Ali") + t2.count("Jana Saleh") <= 1,
      "a scores-only table of the selected student is portrait")
pdf3 = tmp / "students.pdf"
dlg = ResultsPdfDialog(rt3, s, "students", all_ids, rt3._rows_in_view(), [], False)
dlg._ask_path = lambda default: str(pdf3)
dlg._export()
doc3 = QPdfDocument()
doc3.load(str(pdf3))
n_graded = sum(1 for i in all_ids if i in s.grades)
check(doc3.pageCount() >= n_graded >= 1, f"student reports: one page per graded student ({doc3.pageCount()} pages)")
order = ResultsPdfDialog(rt3, s, "table", all_ids, all_ids, [], False)
order.order.setCurrentIndex(order.order.findData("score"))
ids_sorted = order.sheet_ids()
scores = [s.grades[i].score for i in ids_sorted if i in s.grades]
check(scores == sorted(scores, reverse=True), "'By score' puts the highest score first")
rt3.model.setData(rt3.model.index(0, next(i for i, c in enumerate(rt3.model.cols) if c.kind == "q")), "D")
ASKED.clear()
ANSWER[0] = "cancel"
rt3.export_pdf("table")
check(len(ASKED) == 1 and rt3.model.pending, "exporting with unsaved grid edits asks to save them first")
rt3.discard_changes()
ANSWER[0] = "save"

# ---- Review: the action bar is below everything — never over the answer list — even in a small window
win.resize(1100, 700)
win.open_exam(eid, "review")
rv = win.workspace.review_tab
rv.filter.setCurrentIndex(rv.filter.findData("all"))
pump(400)
rv.list.setCurrentRow(0)
win.workspace.info_bar.show_message("A long message to take vertical room, as during a scan", "info")
pump(300)


def visible_global(w):
    r = w.visibleRegion().boundingRect()
    return QRect(w.mapToGlobal(r.topLeft()), r.size())


check(not rv.right_panel.isAncestorOf(rv.accept_btn) and rv.action_bar.isAncestorOf(rv.accept_btn),
      "Accept & next lives in its own action bar, outside the answers panel")
ans_rect, btn_rect = visible_global(rv.answers), visible_global(rv.accept_btn)
check(ans_rect.height() > 0 and not ans_rect.intersects(btn_rect),
      f"the button never covers the answer list (answers {ans_rect}, button {btn_rect})")
check(not visible_global(rv.answers).intersects(visible_global(rv.key_btn)), "nor do the other sheet buttons")
win.workspace.info_bar.hide()
win.resize(1360, 860)
pump(200)

# ---- the scan: a click on a bubble changes it, dragging the page from a bubble does not
rv._show_sheet()
pump(200)
view = rv.view
flagged_q = next((i.label for i in s.issues(s.by_id[rv.sheet_id]) if i.label.startswith("q")), None)
lbl, items = next((k, v) for k, v in view._bubble_items.items() if k.startswith("q") and v and
                  (flagged_q is None or k == flagged_q))  # inside the blue focus frame when there is one
view.focus_on(SheetView.label_rect(rv._bubbles, lbl), zoom=True)
pump(100)
got = []
view.bubbleClicked.connect(lambda l, v: got.append((l, v)))
vp = view.mapFromScene(items[0].sceneBoundingRect().center())


def mouse(typ, pos, btn, btns):
    QApplication.sendEvent(view.viewport(), QMouseEvent(typ, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                                                        btn, btns, Qt.KeyboardModifier.NoModifier))


mouse(QEvent.Type.MouseButtonPress, vp, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
mouse(QEvent.Type.MouseMove, vp + QPoint(40, 25), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
mouse(QEvent.Type.MouseButtonRelease, vp + QPoint(40, 25), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
check(not got, "dragging the page from a bubble does not change the answer")
vp = view.mapFromScene(items[0].sceneBoundingRect().center())
mouse(QEvent.Type.MouseButtonPress, vp, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
mouse(QEvent.Type.MouseButtonRelease, vp, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
check(got == [(lbl, items[0].data(1))], "a click on a bubble changes it")
rv.discard_changes()

# ---- closing the app with unsaved edits asks first
win.workspace.show_tab("key")
pump(200)
kt.model.set_answer(12, "C" if (kt.draft.keys["A"] + [""] * 20)[12] != "C" else "D")
ASKED.clear()
ANSWER[0] = "cancel"
ev = QCloseEvent()
win.closeEvent(ev)
check(not ev.isAccepted() and len(ASKED) == 1, "closing the window with unsaved edits asks; Cancel keeps it open")
kt.discard_changes()
ANSWER[0] = "save"

# ---- Settings → "Save edits automatically": the old behaviour for those who want it
SETTINGS.set("autosave_edits", True)
k12 = (s.keys["A"] + [""] * 20)[13]
kt.model.set_answer(13, "B" if k12 != "B" else "A")
check(wait_until(lambda: (s.keys["A"] + [""] * 20)[13] == ("B" if k12 != "B" else "A"), 5),
      "with autosave on, a key edit is saved by itself a moment later")
win.workspace.show_tab("review")
pump(300)
rsid = rv.sheet_id
q7 = s.by_id[rsid]["answers"].get("q7", "")
rv._typed(6, "A" if q7 != "A" else "B")
check(s.by_id[rsid]["answers"]["q7"] == ("A" if q7 != "A" else "B") and not rv.edits,
      "…a Review correction is saved at once")
SETTINGS.set("autosave_edits", False)

# ---- the sheet designer asks before throwing changes away
import omrstudio.ui.designer as designer_mod  # noqa: E402
from omrstudio.ui.designer import SheetDesignerDialog  # noqa: E402

asked_design = []
designer_mod.confirm = lambda *a, **k: (asked_design.append(a[1]), False)[1]
dz = SheetDesignerDialog(win)
dz.show()
pump(100)
dz.reject()
check(not asked_design and dz.isHidden(), "closing the designer without changes asks nothing")
dz = SheetDesignerDialog(win)
dz.show()
pump(100)
dz.nq.setValue(dz.nq.value() + 5)
dz.reject()
check(asked_design and dz.isVisible(), "closing it with changes asks; 'No' keeps it open")
designer_mod.confirm = lambda *a, **k: True
dz.reject()
check(dz.isHidden(), "…and 'Discard changes' closes it")

acts = [a["action"] for a in db.activity(400)]
check({"key_changed", "answer_edited", "sheet_reviewed", "exam_archived", "settings_changed", "reading_changed",
       "questions_changed", "sheets_deleted", "sheets_restored", "scan_started", "scan", "key_scanned",
       "roster_changed", "export"} <= set(acts),
      "admin actions are in the activity log")
print(f"\n{len(errors)} problem(s)")
for e in errors[:10]:
    print("  ", e[:400])
win.close()
pump(100)
sys.exit(1 if errors else 0)
