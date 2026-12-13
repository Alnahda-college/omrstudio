"""Fine alignment on the printed bubbles themselves.

``FeatureAligner`` matches a scan to the blank form with SIFT keypoints, which sit mostly on the logo, headings and
text. Such a homography is good to a few pixels where the keypoints are and drifts elsewhere: a sheet printed a
little larger or smaller than the one the template was made from (a printer's "fit to page"), or stretched a little
by the document feeder, ends up 5-19 px off at the far columns. A reading window is only ~10 px wide, so a mark at
the edge of the page is then measured on bare paper and the question is reported as unanswered.

The sheet itself contains ~500 perfect landmarks, its bubbles. Here the printed bubbles found on the aligned page
are matched to the template's reading windows and one more homography is fitted on those pairs, which brings every
block of the page within ~2 px.

Bubbles of a block sit on a regular grid, so "the nearest printed bubble" is a trap: a page that is more than half
a bubble spacing off would be paired with the neighbouring column and fit perfectly, one column too far. Therefore
  * every search is limited to a fraction of the bubble diameter (always less than half the bubble spacing), and
  * the page is brought in step by step: blocks that are already close pull the homography toward the lattice, which
    brings the blocks that were further off into range for the next step, and
  * a fit that moves any bubble by more than about one bubble diameter is rejected as a slip by a whole column.

Coordinates are page pixels with the editor's convention (pixel ``i`` spans ``[i, i + 1)``).
"""
from __future__ import annotations

import cv2
import numpy as np

from .straighten import find_bubbles

STAGES = (0.60, 0.60, 0.45)  # search reach per stage, in bubble diameters
MIN_BUBBLES = 60  # fewer printed bubbles than this on the page: not enough to fit on
MIN_PAIRED = 0.70  # share of the template's bubbles that the final fit must explain (real sheets: 80-100 %)
MAX_RMS_DIA = 0.13  # fit error allowed, in bubble diameters (~2.8 px at 200 dpi)
MIN_ERROR_DIA = 0.07  # a page already within this (in diameters, ~1.5 px at 200 dpi) of the lattice is left alone
MIN_GAIN = 0.5  # px: refine only if it tightens the fit by at least this much (spares good pages a resampling)
MAX_SCALE_ERR = 0.08  # the refinement may only change the page scale by this much
MAX_SHIFT_DIA = 1.1  # a fit that moves a bubble further than this (in diameters) is a slip by a column
MAX_PERSPECTIVE = 2e-4


def window_centres(template) -> list[np.ndarray]:
    """Centres of the reading windows of every block of an OMRChecker template (one n x 2 array per block)."""
    out = []
    for block in template.field_blocks:
        bw, bh = (int(round(v)) for v in block.bubble_dimensions)
        pts = [(int(b.x + block.shift) + bw / 2.0, int(b.y) + bh / 2.0) for strip in block.traverse_bubbles for b in strip]
        if pts:
            out.append(np.array(pts, dtype=np.float64))
    return out


def _vote_shift(printed: np.ndarray, expected: np.ndarray, reach: float, bin_px: float):
    """The shift (dx, dy), within +-reach, that moves the block's expected centres onto most printed bubbles."""
    diffs = []
    for t in expected:
        d = printed - t
        near = (np.abs(d[:, 0]) <= reach) & (np.abs(d[:, 1]) <= reach)
        if near.any():
            diffs.append(d[near])
    if not diffs:
        return np.zeros(2), 0
    diffs = np.vstack(diffs)
    n = max(3, int(2 * reach / bin_px) + 1)
    hist, xe, ye = np.histogram2d(diffs[:, 0], diffs[:, 1], bins=n, range=[[-reach, reach]] * 2)
    hist = cv2.GaussianBlur(hist.astype(np.float32), (3, 3), 0)
    i, j = np.unravel_index(int(np.argmax(hist)), hist.shape)
    peak = np.array([(xe[i] + xe[i + 1]) / 2.0, (ye[j] + ye[j + 1]) / 2.0])
    close = diffs[(np.abs(diffs[:, 0] - peak[0]) < 2 * bin_px) & (np.abs(diffs[:, 1] - peak[1]) < 2 * bin_px)]
    return (np.median(close, axis=0) if len(close) else peak), int(len(close))


def _pair(current: np.ndarray, expected: np.ndarray, shift: np.ndarray, tol: float):
    """Index of the printed bubble (``current`` = its present estimate) nearest to every expected centre moved by
    ``shift``, if within ``tol``: (printed indices, expected indices)."""
    pi, ei = [], []
    for k, t in enumerate(expected):
        q = t + shift
        d = np.hypot(current[:, 0] - q[0], current[:, 1] - q[1])
        j = int(np.argmin(d))
        if d[j] < tol:
            pi.append(j)
            ei.append(k)
    return pi, ei


def _apply(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return cv2.perspectiveTransform(pts.reshape(-1, 1, 2).astype(np.float64), H.astype(np.float64)).reshape(-1, 2)


def _plausible(H: np.ndarray, pts: np.ndarray, dia: float) -> bool:
    if H is None or not np.all(np.isfinite(H)):
        return False
    if abs(H[2, 0]) > MAX_PERSPECTIVE or abs(H[2, 1]) > MAX_PERSPECTIVE:
        return False
    if abs(H[0, 0] - 1.0) > MAX_SCALE_ERR or abs(H[1, 1] - 1.0) > MAX_SCALE_ERR:
        return False
    moved = _apply(H, pts) - pts
    return float(np.max(np.hypot(moved[:, 0], moved[:, 1]))) <= MAX_SHIFT_DIA * dia


def refine_to_lattice(page: np.ndarray, blocks: list[np.ndarray]):
    """-> (H, info). ``H`` (3 x 3) maps coordinates of the aligned ``page`` onto the template's, or None when the page
    needs no refinement or the landmarks do not support one. ``info`` always tells what was found."""
    info = {"applied": False, "reason": "", "paired": 0, "before": 0.0, "after": 0.0}
    n_expected = sum(len(b) for b in blocks)
    if n_expected < 40:
        info["reason"] = "template too small"
        return None, info
    printed, dia = find_bubbles(page)
    if len(printed) < MIN_BUBBLES or dia <= 0:
        info["reason"] = "too few bubbles found"
        return None, info
    bin_px = max(1.0, dia / 10.0)

    H = np.eye(3)
    best = None  # (H, src, dst, inlier mask) of the last good stage
    for stage, reach_dia in enumerate(STAGES):
        current = _apply(H, printed)
        src, dst = [], []
        for expected in blocks:
            shift, votes = _vote_shift(current, expected, reach_dia * dia, bin_px)
            if votes < 0.3 * len(expected):  # no clear peak: the block is not on this page (or is badly damaged)
                continue
            pi, ei = _pair(current, expected, shift, 0.30 * dia)
            src += [printed[j] for j in pi]
            dst += [expected[k] for k in ei]
        if len(src) < max(40, MIN_PAIRED * n_expected):
            if stage == 0:
                info["reason"] = "too few bubbles matched"
                info["paired"] = len(src)
                return None, info
            break
        src_a, dst_a = np.array(src, np.float64), np.array(dst, np.float64)
        Hn, mask = cv2.findHomography(src_a, dst_a, cv2.RANSAC, max(2.0, 0.15 * dia))
        if Hn is None or mask is None or int(mask.sum()) < max(40, MIN_PAIRED * n_expected):
            if stage == 0:
                info["reason"] = "no fit"
                return None, info
            break
        H = Hn
        best = (Hn, src_a, dst_a, mask.ravel() > 0)

    Hf, src_a, dst_a, inl = best
    fitted = _apply(Hf, src_a[inl])
    after = float(np.sqrt(np.mean(np.sum((fitted - dst_a[inl]) ** 2, axis=1))))
    before = float(np.sqrt(np.mean(np.sum((src_a[inl] - dst_a[inl]) ** 2, axis=1))))
    info.update(paired=int(inl.sum()), before=round(before, 2), after=round(after, 2))
    if inl.sum() < MIN_PAIRED * n_expected:
        info["reason"] = "too few bubbles explained"
        return None, info
    if after > MAX_RMS_DIA * dia:
        info["reason"] = "fit too loose"
        return None, info
    if not _plausible(Hf, printed, dia):
        info["reason"] = "implausible fit"
        return None, info
    if before < MIN_ERROR_DIA * dia or before - after < MIN_GAIN:
        info["reason"] = "already aligned"
        return None, info
    info["applied"] = True
    return Hf, info
