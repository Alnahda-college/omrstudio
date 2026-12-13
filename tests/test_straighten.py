"""Template editor: a crooked form scan is straightened, and the reading area suits the printed bubbles.

The case behind these tests: a template was built from a page that had gone through the feeder 1.3 degrees
crooked. Its boxes drifted off the bubbles toward the ends of the 12-choice rows, and solidly filled bubbles there
were reported as "unclear mark" or not read at all.

Run: set QT_QPA_PLATFORM=offscreen && python tests/test_straighten.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from omrstudio.engine.loader import write_image  # noqa: E402
from omrstudio.engine.pipeline import LayoutRuntime  # noqa: E402
from omrstudio.engine.reader import reading_params  # noqa: E402
from omrstudio.engine.straighten import (DEFAULT_INSET, INSET_CHOICES, find_bubbles, lattice_tilt,  # noqa: E402
                                         recommend_inset, straighten_page)
from omrstudio.settings import SETTINGS  # noqa: E402
from omrstudio.ui.template_editor import Block, TemplateEditorDialog  # noqa: E402

PAPER, INK = 232, 60


class _MW(QWidget):  # minimal stand-in for MainWindow
    db = None
    data_dir = Path(tempfile.mkdtemp())


def grids(scale: int = 1):
    """Three bubble groups like a college form: 7-digit ID, a 4-choice block and a wide 12-choice block."""
    s = scale
    return {
        "id": ([80 * s + 24 * s * i for i in range(7)], [170 * s + 20 * s * j for j in range(10)]),
        "mcq": ([110 * s + 36 * s * i for i in range(4)], [440 * s + 26 * s * j for j in range(10)]),
        "match": ([90 * s + 27 * s * i for i in range(12)], [780 * s + 28 * s * j for j in range(10)]),
        "match2": ([450 * s + 27 * s * i for i in range(12)], [780 * s + 28 * s * j for j in range(10)]),
    }


def page(scale: int = 1, filled: dict | None = None, letters: bool = False) -> np.ndarray:
    """A straight form. ``filled`` = {group: [(row, col), ...]} bubbles a student filled in."""
    s = scale
    img = np.full((1169 * s, 826 * s), PAPER, np.uint8)
    cv2.putText(img, "AlNahda College", (300 * s, 60 * s), cv2.FONT_HERSHEY_SIMPLEX, 0.8 * s, INK, 2 * s)
    cv2.putText(img, "Student ID", (110 * s, 140 * s), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * s, INK, 2 * s)
    r = int(round(5.5 * s))
    for name, (xs, ys) in grids(s).items():
        marks = set((filled or {}).get(name, []))
        for j, y in enumerate(ys):
            cv2.putText(img, str(j + 1), (xs[0] - 34 * s, y + 5 * s), cv2.FONT_HERSHEY_SIMPLEX, 0.4 * s, INK, s)
            for i, x in enumerate(xs):
                if (j, i) in marks:
                    cv2.circle(img, (x, y), r, 45, -1, cv2.LINE_AA)
                else:
                    cv2.circle(img, (x, y), r, INK, max(1, int(round(1.4 * s))), cv2.LINE_AA)
                    if letters:  # forms that print the choice letter inside the bubble
                        cv2.putText(img, "ABCDEFGHIJKL"[i % 12], (x - 3 * s, y + 3 * s), cv2.FONT_HERSHEY_SIMPLEX,
                                    0.28 * s, INK, s)
    return cv2.GaussianBlur(img, (3, 3), 0)


def tilted(img: np.ndarray, deg: float, shear: float = 0.0) -> np.ndarray:
    """The page as a feeder that pulls it in crooked would scan it (rotation about the centre, optional shear)."""
    h, w = img.shape
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), deg, 1.0)
    M[0, 1] += shear
    return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=PAPER)


# ---------------------------------------------------------------------------------------------- engine
def test_tilt_is_measured_and_removed():
    for scale in (1, 2):
        blank = page(scale)
        n_expected = sum(len(xs) * len(ys) for xs, ys in grids(scale).values())
        pts, diameter = find_bubbles(blank)
        assert abs(len(pts) - n_expected) <= 6, (scale, len(pts), n_expected)
        assert 10 * scale <= diameter <= 16 * scale, diameter  # 11 px ring + outline + scanner blur
        for deg in (1.3, -0.9, 0.35, -2.5):
            scan = tilted(blank, deg)
            rows, cols, n = lattice_tilt(scan)
            assert abs(abs(rows) - abs(deg)) < 0.08 and abs(abs(cols) - abs(deg)) < 0.08, (scale, deg, rows, cols)
            out, info = straighten_page(scan)
            assert info["applied"] and abs(info["tilt"] - abs(deg)) < 0.1, info
            r2, c2, _ = lattice_tilt(out)
            assert abs(r2) < 0.05 and abs(c2) < 0.05, (scale, deg, r2, c2)
            assert out.shape == scan.shape and out.dtype == np.uint8


def test_shear_from_the_feeder_is_removed_too():
    scan = tilted(page(), 1.0, shear=0.006)
    rows, cols, _ = lattice_tilt(scan)
    assert abs(abs(rows) - abs(cols)) > 0.15, "the test page should be sheared"
    out, info = straighten_page(scan)
    r2, c2, _ = lattice_tilt(out)
    assert info["applied"] and abs(r2) < 0.05 and abs(c2) < 0.05, (r2, c2)


def test_a_straight_page_is_left_alone():
    blank = page()
    out, info = straighten_page(blank)
    assert not info["applied"] and out is blank, info


def test_pages_that_cannot_be_measured_are_left_alone():
    empty = np.full((1169, 826), PAPER, np.uint8)
    cv2.putText(empty, "No bubbles on this page at all", (60, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.0, INK, 2)
    for img in (empty, np.full((120, 90), PAPER, np.uint8)):
        out, info = straighten_page(img)
        assert not info["applied"] and out is img
    wild = tilted(page(), 11.0)  # not a feeder tilt: never "corrected" into something else
    out, info = straighten_page(wild)
    assert not info["applied"] and out is wild, info


def test_filled_sheets_measure_like_blank_ones():
    marks = {"match": [(j, 11) for j in range(10)] + [(0, 0), (5, 0)], "mcq": [(j, j % 4) for j in range(10)],
             "id": [(2, 0), (5, 1), (1, 2), (0, 3)]}
    scan = tilted(page(filled=marks), 1.3)
    rows, cols, _ = lattice_tilt(scan)
    assert abs(abs(rows) - 1.3) < 0.08, rows


def bubbles_of(name: str, scale: int = 1, size: float = 11.0):
    xs, ys = grids(scale)[name]
    d = size * scale
    return [(x + 0.5 - d / 2.0, y + 0.5 - d / 2.0, d, d) for y in ys for x in xs]


def test_reading_area_keeps_clear_of_the_printed_outline():
    for scale in (1, 2):
        blank = page(scale)
        boxes = bubbles_of("match", scale) + bubbles_of("mcq", scale)
        inset = recommend_inset(blank, boxes)
        assert inset in INSET_CHOICES and inset >= 0.24, (scale, inset)
        # a few filled bubbles on the scan used as the blank form do not change the choice
        some = page(scale, filled={"match": [(j, (3 * j) % 12) for j in range(10)]})
        assert recommend_inset(some, boxes) == inset


def empty_level(gray, boxes, inset):
    """How light the reader's window of an empty bubble is (median over the boxes), as the reader measures it."""
    vals = []
    for (x, y, bw, bh) in boxes:
        w, h = int(round(bw)), int(round(bh))
        x0, y0 = int(round(x + (bw - w) / 2.0)), int(round(y + (bh - h) / 2.0))
        ix, iy = int(w * inset), int(h * inset)
        vals.append(float(gray[y0 + iy:y0 + h - iy, x0 + ix:x0 + w - ix].mean()))
    return float(np.median(vals))


def test_reading_area_is_where_empty_bubbles_read_lightest():
    # bubbles with the choice letter printed inside: the best window avoids the outline, not the letter
    lettered = page(2, letters=True)
    boxes = bubbles_of("match", 2) + bubbles_of("mcq", 2)
    chosen = recommend_inset(lettered, boxes)
    levels = {c: empty_level(lettered, boxes, c) for c in INSET_CHOICES}
    assert levels[chosen] >= max(levels.values()) - 0.08 * (max(levels.values()) - min(levels.values())) - 4.0, levels
    assert all(levels[c] < levels[chosen] - 4.0 for c in INSET_CHOICES if c < chosen), "the largest such window wins"


def test_reading_area_falls_back_to_the_default():
    plain = np.full((1169, 826), PAPER, np.uint8)  # boxes on plain paper: the window size makes no difference
    assert recommend_inset(plain, bubbles_of("match")) == DEFAULT_INSET
    assert recommend_inset(None, bubbles_of("match")) == DEFAULT_INSET
    assert recommend_inset(page(), []) == DEFAULT_INSET


# ---------------------------------------------------------------------------------------------- editor
def editor_with(scan: np.ndarray, td: Path, straighten: bool, aligner: str = "none") -> TemplateEditorDialog:
    SETTINGS.set("straighten_form", straighten, save=False)
    write_image(td / "form_scan.png", scan)
    dlg = TemplateEditorDialog(_MW())
    dlg.aligner.setCurrentIndex(dlg.aligner.findData(aligner))
    dlg._load_reference(str(td / "form_scan.png"))
    return dlg


def add_boxes(dlg: TemplateEditorDialog):
    """Boxes as a user draws them (roughly), then snapped onto the printed bubbles."""
    specs = [("id", "id", 1, 10, 7), ("mcq", "questions", 1, 10, 4), ("match", "questions", 11, 10, 12),
             ("match2", "questions", 21, 10, 12)]
    for name, kind, first, rows, cols in specs:
        xs, ys = grids()[name]
        px, py = (xs[-1] - xs[0]) / (cols - 1), (ys[-1] - ys[0]) / (rows - 1)
        dlg._add_block(Block(kind, xs[0] - px / 2 + 3, ys[0] - py / 2 - 2, px * cols, py * rows, first=first,
                             rows=rows, cols=cols))
        assert dlg._snap(dlg.items[-1], quiet=True, record=False), f"snap failed for {name}"


def test_editor_straightens_a_crooked_form_scan():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        crooked = tilted(page(), 1.3)
        try:
            on = editor_with(crooked, td, True)
            rows, cols, _ = lattice_tilt(on.reference)
            assert abs(rows) < 0.05 and abs(cols) < 0.05, (rows, cols)
            assert not on.info_bar.isHidden(), "the user is told that the scan was straightened"
            off = editor_with(crooked, td, False)
            assert np.array_equal(off.reference, crooked), "with the setting off the scan is used as it is"
            straight = editor_with(page(), td, True)
            assert np.array_equal(straight.reference, page()) and straight.info_bar.isHidden()
        finally:
            SETTINGS.set("straighten_form", True, save=False)


def read_ends(dlg: TemplateEditorDialog, td: Path, scans: list, name: str):
    """Save the template and read sheets whose marks sit at the two ends of the 12-choice rows."""
    template, info = dlg._template()
    dlg._write(td / name, template, info)
    rt = LayoutRuntime(td / name, info)
    flag = reading_params(50)["flag"]
    wrong = unclear = 0
    for truth, scan in scans:
        res = rt.process(scan, "sheet")
        assert res.ok, res.error
        for q, v in truth.items():
            wrong += res.answers.get(q) != v
            unclear += res.fields[q]["c"] < flag
    return info, wrong, unclear


def end_marks():
    """(truth, filled) for sheets that answer at the first / last choice of every 12-choice row."""
    out = []
    for k in range(4):
        cols = [(0 if (j + k) % 2 else 11) for j in range(10)]
        truth = {f"q{11 + j}": "ABCDEFGHIJKL"[c] for j, c in enumerate(cols)}
        truth.update({f"q{21 + j}": "ABCDEFGHIJKL"[11 - c] for j, c in enumerate(cols)})
        truth.update({f"q{1 + j}": "ABCD"[(j + k) % 4] for j in range(10)})
        filled = {"match": [(j, c) for j, c in enumerate(cols)], "match2": [(j, 11 - c) for j, c in enumerate(cols)],
                  "mcq": [(j, (j + k) % 4) for j in range(10)]}
        out.append((truth, filled))
    return out


def window_drift(dlg: TemplateEditorDialog, M=None) -> float:
    """Largest distance (px) between a reading window's centre and its printed bubble in the 12-choice block.

    ``M`` maps the straight form onto the scan the template was built from (None = the straight form itself).
    """
    block = next(it.block for it in dlg.items if it.block.kind == "questions" and it.block.first == 11)
    xs, ys = block.centers()
    gx, gy = grids()["match"]
    worst = 0.0
    for j, y in enumerate(gy):
        for i, x in enumerate(gx):
            px, py = (x, y) if M is None else (M[0, 0] * x + M[0, 1] * y + M[0, 2], M[1, 0] * x + M[1, 1] * y + M[1, 2])
            worst = max(worst, float(np.hypot(xs[i] - (px + 0.5), ys[j] - (py + 0.5))))
    return worst


def test_template_from_a_crooked_scan_reads_the_row_ends():
    """The regression itself: solid marks at the ends of wide rows must read cleanly, without 'unclear' flags."""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        try:
            dlg = editor_with(tilted(page(), 1.3), td, True)
            add_boxes(dlg)
            scans = [(truth, page(filled=f)) for truth, f in end_marks()]  # scans arrive aligned to the reference
            info, wrong, unclear = read_ends(dlg, td, scans, "straightened")
            assert wrong == 0 and unclear == 0, (wrong, unclear)
            assert info["bubble_inset_mode"] == "auto" and info["bubble_inset"] >= 0.24, info["bubble_inset"]
            assert window_drift(dlg) < 1.0, window_drift(dlg)
            # without straightening the boxes cannot follow the tilted rows: the windows leave the bubbles
            off = editor_with(tilted(page(), 1.3), td, False)
            add_boxes(off)
            h, w = page().shape
            assert window_drift(off, cv2.getRotationMatrix2D((w / 2.0, h / 2.0), 1.3, 1.0)) > 2.5
        finally:
            SETTINGS.set("straighten_form", True, save=False)


def test_saved_templates_keep_their_own_reading_area():
    """Opening a template and saving it again must not change how its sheets are read."""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        dlg = editor_with(page(), td, True)
        add_boxes(dlg)
        template, info = dlg._template()
        for stored, mode in ((0.30, None), (0.12, None), (0.25, None), (0.36, "auto")):
            saved = dict(info, bubble_inset=stored)
            saved.pop("bubble_inset_mode", None)
            if mode:
                saved["bubble_inset_mode"] = mode
            folder = _MW.data_dir / "Layouts" / "77"
            dlg._write(folder, template, saved)
            again = TemplateEditorDialog(_MW(), {"id": 77, "name": "My form", "folder": "77", "info": saved})
            assert len(again.items) == len(dlg.items)
            _, info2 = again._template()
            if mode == "auto":
                assert info2["bubble_inset_mode"] == "auto" and again.reading_area.currentData() == "auto"
            else:
                assert info2["bubble_inset_mode"] == "manual", info2["bubble_inset_mode"]
                assert abs(info2["bubble_inset"] - stored) < 1e-9, (stored, info2["bubble_inset"])
            assert not again._dirty, "showing a template's reading area is not a change"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("straighten tests passed")
