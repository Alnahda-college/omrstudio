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


def landing_error(rt: LayoutRuntime, Hm: np.ndarray, M: np.ndarray) -> float:
    """Largest distance (px) between where the refined page puts a reading window and where it really belongs.

    The scan is the form moved by ``M``; a correct refinement ``Hm`` undoes it, so ``Hm @ M`` is the identity on
    every window. Unlike "the nearest printed bubble", this cannot be fooled by a slip onto the neighbour."""
    pts = np.vstack(blocks_of(rt))
    back = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), Hm @ M).reshape(-1, 2)
    return float(np.hypot(*(back - pts).T).max())


def test_a_page_a_whole_row_or_column_off_is_put_back_exactly():
    """A grid looks the same one column over: a 'fit' there would read every answer one choice off.

    The step-by-step search never takes such a slip (it may only nudge a page by about a bubble). A page it cannot
    reach is located by the global search, which uses every box at once - boxes with different spacings cannot all
    slip together - and it must put the page back exactly where the form is."""
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        gx, gy = ts.grids()["mcq"]
        col, row = gx[1] - gx[0], gy[1] - gy[0]
        shifts = [(col, 0), (-col, 0), (2 * col, 0), (0, row), (0, -row), (col, row), (-col, -2 * row)]
        shifts += [(a, b) for a in range(-30, 31, 10) for b in range(-30, 31, 10)]
        for dx, dy in shifts:
            M = stretch(1.0, 1.0, dx, dy)
            Hm, info = refine_to_lattice(warped(ts.page(), M), blocks_of(rt))
            if (dx, dy) == (0, 0):
                assert Hm is None, info
                continue
            assert Hm is not None, (dx, dy, info)
            assert landing_error(rt, Hm, M) < 1.5, (dx, dy, info, landing_error(rt, Hm, M))


def test_a_page_far_off_is_found_again_and_read_correctly():
    """The ANAT210 final (2026-12): the keypoints placed half the sheets 10-30 px off, with a wrong scale and some
    perspective. Every mark was then measured on bare paper ('not answered'); the bubbles place the page again."""
    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        far = stretch(1.05, 0.96, 24.0, -28.0)
        far[2, 0] = 1.5e-5  # a little perspective, as a wrong homography leaves it
        wrong_off, _, _ = wrong_answers(rt, far, refine=False)
        assert wrong_off > 40, f"the test page must be far enough off to break the reading ({wrong_off})"
        wrong_on, applied, metas = wrong_answers(rt, far, refine=True)
        assert wrong_on == 0, (wrong_on, metas)
        assert applied == 4 and all(m.get("boot", {}).get("used") for m in metas), metas


def test_when_the_keypoints_fail_the_bubbles_place_the_page():
    """A scan the keypoint matcher refuses is placed by its printed bubbles alone (scaled, straightened, located)."""
    from omrstudio.engine.aligner import AlignmentError

    class FailingAligner(StubAligner):
        def homography(self, gray):
            raise AlignmentError("features", "The scan could not be matched reliably with the blank form.")

    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        rt._features = FailingAligner(np.eye(3))
        params = reading_params(50)
        for truth, page in sheets():
            scan = cv2.resize(ts.tilted(page, 0.4), (850, 1190), interpolation=cv2.INTER_AREA)  # another size, crooked
            res = rt.process(scan, "sheet", params)
            assert res.ok and res.meta["align"] == "lattice", (res.error, res.meta)
            wrong = [q for q, v in truth.items() if res.answers.get(q) != v]
            assert not wrong, (wrong, res.meta)
            off = rt.process(scan, "sheet", params, refine=False)
            assert not off.ok and off.error_code == "features", "with the fine-tuning off the old message stays"


def test_a_box_printed_one_row_lower_is_reported_not_moved():
    """The same final: its student-ID grid was printed one row lower than on the form the layout was made from, so
    every digit read one too high. Moving the page cannot fix one box; the sheet is flagged instead."""
    from omrstudio.session import layout_mismatch_issues

    with tempfile.TemporaryDirectory() as td:
        rt = build_runtime(Path(td))
        rt._features = StubAligner(np.eye(3))
        params = reading_params(50)
        filled = {"id": [(3, i) for i in range(7)]}  # ID 3333333
        normal = rt.process(ts.page(filled=filled), "sheet", params)
        assert normal.ok and normal.student_code == "3333333", normal.student_code
        assert not normal.meta["lattice"].get("offgrid"), normal.meta["lattice"]
        assert layout_mismatch_issues(normal.meta) == []

        rt2 = build_runtime(Path(td), "id_higher")  # the layout expects the ID grid one row higher than printed
        pitch = ts.grids()["id"][1][1] - ts.grids()["id"][1][0]
        for block in rt2.template.field_blocks:
            if block.name == "StudentID":
                for strip in block.traverse_bubbles:
                    for b in strip:
                        b.y -= pitch
        rt2._features = StubAligner(np.eye(3))
        res = rt2.process(ts.page(filled=filled), "sheet", params)
        assert res.ok and res.student_code == "4444444", res.student_code  # read one too high, as on that final
        off = res.meta["lattice"].get("offgrid") or []
        assert [(o["block"], o["id"], o["cols"], o["rows"]) for o in off] == [("StudentID", True, 0, 1)], off
        issues = layout_mismatch_issues(res.meta)
        assert len(issues) == 1 and issues[0].kind == "layout" and issues[0].label == "_id", issues
        assert "one row lower" in issues[0].text, issues[0].text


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
