"""Fine alignment on the printed bubbles: a sheet that the keypoint aligner leaves a few pixels off is read correctly.

The case behind these tests (CMD116 final, 2026-12): sheets printed a little larger than the form the template was
made from were aligned on the logo and text only. At the far columns the reading windows (~10 px wide) sat on bare
paper, so solid marks were reported as "not answered" - up to 19 questions on one sheet - and a student ID came out
with a "?". Hand-correcting every such sheet was the only cure.

Run: set QT_QPA_PLATFORM=offscreen && python tests/test_lattice_align.py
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
sys.path.insert(0, str(ROOT / "tests"))

import test_straighten as ts  # noqa: E402  (its page() / grids() / editor helpers draw the synthetic form)
from omrstudio.engine.lattice import refine_to_lattice, window_centres  # noqa: E402
from omrstudio.engine.pipeline import LayoutRuntime  # noqa: E402
from omrstudio.engine.reader import reading_params  # noqa: E402
from omrstudio.settings import SETTINGS  # noqa: E402

W, H = 826, 1169


def stretch(sx: float = 1.0, sy: float = 1.0, dx: float = 0.0, dy: float = 0.0) -> np.ndarray:
    return np.array([[sx, 0, dx], [0, sy, dy], [0, 0, 1.0]])


def warped(img: np.ndarray, M: np.ndarray) -> np.ndarray:
    return cv2.warpPerspective(img, M, (W, H), flags=cv2.INTER_CUBIC, borderValue=ts.PAPER)


class StubAligner:
    """Stands in for the keypoint aligner: hands out a fixed (imperfect) homography."""

    def __init__(self, M: np.ndarray):
        self.M = M

    def homography(self, gray):
        return self.M

    def warp(self, gray, M):
        return warped(gray, M)


def build_runtime(td: Path, name: str = "lattice") -> LayoutRuntime:
    dlg = ts.editor_with(ts.page(), td, True, aligner="features")
    ts.add_boxes(dlg)
    template, info = dlg._template()
    dlg._write(td / name, template, info)
    rt = LayoutRuntime(td / name, info)
    assert info["aligner"] == "features"
    return rt


def blocks_of(rt: LayoutRuntime):
    return window_centres(rt.template)


def window_error(rt: LayoutRuntime, page: np.ndarray) -> float:
    """Largest distance between a template reading window and the printed bubble under it (sampled bubbles)."""
    from omrstudio.engine.straighten import find_bubbles

    pts, dia = find_bubbles(page)
    worst = 0.0
    for block in blocks_of(rt):
        for c in block[::7]:
            d = np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1])
            worst = max(worst, float(d.min()))
    return worst


def sheets():
    for truth, filled in ts.end_marks():
        yield truth, ts.page(filled=filled)


def wrong_answers(rt: LayoutRuntime, M: np.ndarray, refine: bool) -> tuple[int, int, list]:
    """(wrong answers, applied sheets, metas) over the test sheets, each scanned with the imperfect alignment ``M``."""
    rt._features = StubAligner(M)
    params = reading_params(50)
    wrong = applied = 0
    metas = []
    for truth, page in sheets():
        res = rt.process(page, "sheet", params, refine=refine)
        assert res.ok, res.error
        wrong += sum(res.answers.get(q) != v for q, v in truth.items())
        lat = res.meta.get("lattice") or {}
        applied += bool(lat.get("applied"))
        metas.append(lat)
    return wrong, applied, metas


# ------------------------------------------------------------------------------------------------ tests
def test_stretched_sheets_read_correctly_only_with_the_refinement():
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        # printed 1.2 % too wide plus a small vertical drift: ~10 px at the right edge, a window is ~5 px wide
        M = stretch(1.012, 1.004, 0.0, -3.0)
        wrong_off, _, _ = wrong_answers(rt, M, refine=False)
        assert wrong_off > 10, f"the test page must be misaligned enough to break the plain alignment ({wrong_off})"
        wrong_on, applied, metas = wrong_answers(rt, M, refine=True)
        assert wrong_on == 0, f"{wrong_on} wrong answers with the refinement"
        assert applied == 4, metas
        assert all(m["after"] < 1.6 and m["before"] > 3.0 for m in metas), metas


def test_refined_windows_sit_on_the_printed_bubbles():
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        scan = warped(ts.page(), stretch(1.012, 1.004, 0.0, -3.0))
        before = window_error(rt, scan)
        Hm, info = refine_to_lattice(scan, blocks_of(rt))
        assert Hm is not None and info["applied"], info
        fixed = cv2.warpPerspective(scan, Hm, (W, H), flags=cv2.INTER_LINEAR, borderValue=ts.PAPER)
        after = window_error(rt, fixed)
        assert before > 5.0 and after < 2.0, (before, after)


def test_a_page_that_is_already_aligned_is_left_alone():
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        Hm, info = refine_to_lattice(ts.page(), blocks_of(rt))
        assert Hm is None and not info["applied"], info
        rt._features = StubAligner(np.eye(3))
        res = rt.process(ts.page(), "sheet", reading_params(50))
        assert res.ok and not res.meta["lattice"]["applied"]


def test_a_slip_by_a_whole_column_is_never_taken_for_alignment():
    """A grid looks the same one column over: such a 'fit' would read every answer one choice off.

    Whatever the page looks like, a refinement may only nudge bubbles (never by more than about one bubble
    diameter), and a page that is a whole column off is not 'fixed' by moving it one column.
    """
    from omrstudio.engine.lattice import MAX_SHIFT_DIA
    from omrstudio.engine.straighten import find_bubbles

    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        gx, gy = ts.grids()["mcq"]
        col = gx[1] - gx[0]
        for dx in (col, -col, 2 * col):
            scan = warped(ts.page(), stretch(1.0, 1.0, dx, 0.0))
            Hm, info = refine_to_lattice(scan, blocks_of(rt))
            assert Hm is None, (dx, info)
        for dx, dy in [(a, b) for a in range(-30, 31, 7) for b in range(-30, 31, 7)]:
            scan = warped(ts.page(), stretch(1.0, 1.0, dx, dy))
            Hm, info = refine_to_lattice(scan, blocks_of(rt))
            if Hm is None:
                continue
            pts, dia = find_bubbles(scan)
            moved = cv2.perspectiveTransform(pts.reshape(-1, 1, 2).astype(np.float64), Hm).reshape(-1, 2) - pts
            assert float(np.hypot(moved[:, 0], moved[:, 1]).max()) <= MAX_SHIFT_DIA * dia + 0.5, (dx, dy, info)


def test_pages_without_bubbles_are_passed_through():
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        blank = np.full((H, W), ts.PAPER, np.uint8)
        Hm, info = refine_to_lattice(blank, blocks_of(rt))
        assert Hm is None and info["reason"], info
        other = np.full((H, W), ts.PAPER, np.uint8)  # a page with only a few unrelated circles
        for k in range(8):
            cv2.circle(other, (100 + 60 * k, 300), 6, ts.INK, 1, cv2.LINE_AA)
        Hm, info = refine_to_lattice(other, blocks_of(rt))
        assert Hm is None, info
        rt._features = StubAligner(np.eye(3))
        res = rt.process(blank, "blank", reading_params(50))
        assert res.ok and res.aligned is not None and not res.meta["lattice"]["applied"]


def test_the_refinement_can_be_switched_off():
    assert SETTINGS["refine_alignment"] is True
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        rt._features = StubAligner(stretch(1.012, 1.004, 0.0, -3.0))
        res = rt.process(ts.page(), "sheet", reading_params(50), refine=False)
        assert res.ok and res.meta["align"] == "features" and "lattice" not in res.meta


def test_one_resampling_only():
    """The refined page is warped once from the scan (not twice), so marks stay as sharp as before."""
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        M = stretch(1.012, 1.004, 0.0, -3.0)
        rt._features = StubAligner(M)
        scan = ts.page(filled={"mcq": [(j, j % 4) for j in range(10)]})
        res = rt.process(scan, "sheet", reading_params(50))
        Hm, _ = refine_to_lattice(warped(scan, M), blocks_of(rt))
        once = warped(scan, Hm @ M)
        twice = cv2.warpPerspective(warped(scan, M), Hm, (W, H), flags=cv2.INTER_LINEAR, borderValue=ts.PAPER)
        diff_once = float(np.abs(res.aligned.astype(int) - once.astype(int)).mean())
        diff_twice = float(np.abs(res.aligned.astype(int) - twice.astype(int)).mean())
        assert diff_once < 1.0 <= diff_twice or diff_once < diff_twice, (diff_once, diff_twice)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("lattice alignment tests passed")
