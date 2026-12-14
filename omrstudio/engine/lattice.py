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

**A page the keypoints left far off** (the ANAT210 final, 2026-12: on that form only ~16 % of the keypoint matches
are right, so RANSAC's winner is luck and half the sheets landed 10-30 px off - every answer "not answered") is out
of reach of that step-by-step search. It is then located globally (``_bootstrap``): the printed bubbles and the
template's windows are collapsed onto each axis as *grid lines* (the few dozen distinct column and row positions;
the ~500 bubbles themselves would fill the axis), and the scale and shift that make the two rulers coincide are
found by exhaustive search; a few rounds of re-pairing then take up rotation, shear and perspective. A ruler of
evenly spaced lines looks the same one line further on, so the result is accepted only when
  * almost every window of the template (``BOOT_MIN_COVER``) lands on a printed bubble - a page one row or column
    off leaves a whole edge row of each block empty, and blocks with different spacings cannot all slip together;
  * that is clearly better than leaving the page where it is (``BOOT_MIN_GAIN``), and
  * moving it one more row or column, by the spacing of any block, explains clearly less (``BOOT_AMBIGUITY``).
The usual step-by-step search then runs from that position. The global search runs only for a page the ordinary
search has given up on, so pages that were read well before are read exactly as before.

**A box printed somewhere else** (the same final: its student-ID grid was printed one row lower than on the form
the layout was made from, so every digit read one too high) cannot be fixed by moving the page. After the fit,
every block of the template is tried one row/column over (by its own spacing); a block that fits clearly better
there is reported in ``info["offgrid"]`` so the sheet can be flagged. Nothing is moved: the layout decides.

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

# the global search for a page the step-by-step search cannot reach
LOST = ("too few bubbles matched", "no fit", "too few bubbles explained", "fit too loose", "implausible fit",
        "slipped a row or column")
BOOT_SCALES = np.arange(0.88, 1.1401, 0.002)  # page scale searched (a printer's "fit to page" is ~0.94-1.06)
BOOT_SHIFT = 160  # px searched each way on each axis
BOOT_TOLS = (0.55, 0.45, 0.38, 0.32, 0.30, 0.30)  # re-pairing reach per round, in bubble diameters
BOOT_COVER_TOL = 0.30  # a window "lands on" a printed bubble within this many diameters
BOOT_MIN_COVER = 0.90  # share of the template's windows that must land on a printed bubble
BOOT_MIN_GAIN = 0.10  # ... and that much more than with the page left where it is
BOOT_AMBIGUITY = 0.03  # one row/column further must explain at least this much less
BOOT_MAX_SCALE = 0.15  # the located page may differ in scale from the template by this much at most
BOOT_MAX_PERSPECTIVE = 1e-4
BOOT_MIN_LINES = 6
SLIP_CHECK_BELOW = 0.985  # a fit that explains less of the lattice than this is checked for a slip by a row/column
SLIP_PROBES = 3  # neighbour positions re-fitted per check

# a block printed a whole row/column away from the layout
OFFGRID_MIN_COVER = 0.85  # the block one row/column over must explain at least this share of its windows
OFFGRID_GAIN = 0.6  # ... and this share of a whole row/column more than where the layout has it


def window_centres(template, names: bool = False):
    """Centres of the reading windows of every block of an OMRChecker template (one n x 2 array per block).

    With ``names`` the block names come back too, in the same order: (arrays, names)."""
    out, labels = [], []
    for block in template.field_blocks:
        bw, bh = (int(round(v)) for v in block.bubble_dimensions)
        pts = [(int(b.x + block.shift) + bw / 2.0, int(b.y) + bh / 2.0) for strip in block.traverse_bubbles for b in strip]
        if pts:
            out.append(np.array(pts, dtype=np.float64))
            labels.append(block.name)
    return (out, labels) if names else out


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


# ------------------------------------------------------------------------------------------------ global search
def grid_lines(values: np.ndarray, gap: float) -> np.ndarray:
    """The distinct positions in ``values`` (sorted), merging anything closer together than ``gap``."""
    v = np.sort(np.asarray(values, dtype=np.float64))
    if not len(v):
        return v
    cuts = np.nonzero(np.diff(v) > gap)[0]
    return np.array([g.mean() for g in np.split(v, cuts + 1)])


def _pitches(block: np.ndarray, gap: float) -> tuple[float, float]:
    """(column spacing, row spacing) of one block's windows; 0 where the block has a single column/row."""
    out = []
    for axis in (0, 1):
        lines = grid_lines(block[:, axis], gap)
        out.append(float(np.median(np.diff(lines))) if len(lines) > 1 else 0.0)
    return out[0], out[1]


def _cover(printed: np.ndarray, mapped: np.ndarray, tol: float):
    """(share of ``mapped`` within ``tol`` of a printed bubble, index of the nearest bubble, its distance)."""
    d = np.hypot(printed[None, :, 0] - mapped[:, None, 0], printed[None, :, 1] - mapped[:, None, 1])
    j = np.argmin(d, axis=1)
    near = d[np.arange(len(mapped)), j]
    return float((near <= tol).mean()), j, near


def _axis_fit(p_lines: np.ndarray, t_lines: np.ndarray, tol: float, extent: int) -> tuple[float, float]:
    """(scale, shift) that puts the template's grid lines ``scale * t + shift`` on top of the printed ones."""
    if len(p_lines) < BOOT_MIN_LINES or len(t_lines) < BOOT_MIN_LINES:
        return 1.0, 0.0
    pad = BOOT_SHIFT + int(0.15 * extent) + 8
    occ = np.zeros(extent + 2 * pad, np.uint8)
    occ[np.clip(np.round(p_lines).astype(int) + pad, 0, len(occ) - 1)] = 1
    k = 2 * int(max(1, round(tol))) + 1
    occ = cv2.dilate(occ.reshape(-1, 1), np.ones((k, 1), np.uint8)).ravel()
    shifts = np.arange(-BOOT_SHIFT, BOOT_SHIFT + 1)
    best = (-1.0, 1.0, 0.0)
    for s in BOOT_SCALES:
        idx = np.clip(np.round(s * t_lines).astype(int)[None, :] + pad + shifts[:, None], 0, len(occ) - 1)
        # lines that coincide; ties go to the smaller move and the scale nearer 1
        score = occ[idx].sum(axis=1) - 1e-3 * np.abs(shifts) - 1e-2 * abs(s - 1.0)
        j = int(np.argmax(score))
        if score[j] > best[0]:
            best = (float(score[j]), float(s), float(shifts[j]))
    return best[1], best[2]


def _polish(T: np.ndarray, printed: np.ndarray, expected: np.ndarray, dia: float):
    """Re-pair and re-fit (template -> page) with a shrinking reach. -> (best coverage, its transform).

    A homography, not an affine: a wrong keypoint match leaves real perspective on the page (a few px in the
    middle, twenty at a corner), which no affine can take back out."""
    tol = BOOT_COVER_TOL * dia
    best = (-1.0, T)
    for f in BOOT_TOLS:
        mapped = _apply(T, expected)
        cover, j, near = _cover(printed, mapped, tol)
        if cover > best[0]:
            best = (cover, T)
        sel = near <= f * dia
        if sel.sum() < 40:
            break
        src, dst = expected[sel], printed[j[sel]]
        if sel.sum() >= 80:
            Tn, _ = cv2.findHomography(src, dst, cv2.RANSAC, max(2.0, 0.2 * dia))
        else:
            A, _ = cv2.estimateAffine2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=max(2.0, 0.2 * dia))
            Tn = None if A is None else np.vstack([A, [0.0, 0.0, 1.0]])
        if Tn is None or not np.all(np.isfinite(Tn)):
            break
        T = Tn
    cover = _cover(printed, _apply(T, expected), tol)[0]
    return (cover, T) if cover > best[0] else best


def _moved(T: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """``T`` (template -> page) applied to the template moved by (dx, dy) of its own coordinates."""
    return T @ np.array([[1.0, 0.0, dx], [0.0, 1.0, dy], [0.0, 0.0, 1.0]])


def _moves(blocks: list[np.ndarray], dia: float) -> list[tuple[float, float]]:
    """One row / one column further on, by the spacing of every block: where a slipped fit's true position is."""
    gap = 0.6 * dia
    steps = sorted({round(abs(p), 1) for b in blocks for p in _pitches(b, gap) if abs(p) > 1.2 * dia})
    return [m for s in steps for m in ((s, 0.0), (-s, 0.0), (0.0, s), (0.0, -s))]


def _neighbours(T: np.ndarray, printed: np.ndarray, expected: np.ndarray, tol: float, moves) -> list:
    """[(coverage, dx, dy)] of the template moved one row/column further on (``moves``) and mapped by ``T``."""
    return [(_cover(printed, _apply(_moved(T, mx, my), expected), tol)[0], mx, my) for mx, my in moves]


def _better_neighbour(T: np.ndarray, cover: float, printed: np.ndarray, expected: np.ndarray, dia: float, moves):
    """The best re-fitted position one row/column away from ``T``: (coverage, transform), or (cover, T).

    Blocks with different row spacings slip together through a small change of scale, so the true position is
    not exactly one spacing away: the most promising neighbours are re-fitted before they are compared."""
    tol = BOOT_COVER_TOL * dia
    best = (cover, T)
    for _c, mx, my in sorted(_neighbours(T, printed, expected, tol, moves), reverse=True)[:SLIP_PROBES]:
        c2, T2 = _polish(_moved(T, mx, my), printed, expected, dia)
        if c2 > best[0]:
            best = (c2, T2)
    return best


def _bootstrap(printed: np.ndarray, dia: float, blocks: list[np.ndarray]):
    """Locate a page that is far off. -> (B, info); ``B`` (3 x 3) maps page coordinates onto the template's."""
    expected = np.vstack(blocks)
    tol, gap = BOOT_COVER_TOL * dia, 0.6 * dia
    info = {"cover": 0.0, "base": 0.0}
    base = _cover(printed, expected, tol)[0]
    info["base"] = round(base, 3)
    extent = int(max(printed.max(), expected.max())) + 1
    sx, dx = _axis_fit(grid_lines(printed[:, 0], gap), grid_lines(expected[:, 0], gap), tol, extent)
    sy, dy = _axis_fit(grid_lines(printed[:, 1], gap), grid_lines(expected[:, 1], gap), tol, extent)
    best = (base, np.eye(3))
    for T0 in (np.array([[sx, 0.0, dx], [0.0, sy, dy], [0.0, 0.0, 1.0]]), np.eye(3)):
        cand = _polish(T0, printed, expected, dia)
        if cand[0] > best[0]:
            best = cand
    cover, T = best

    # a grid looks the same one row/column further on: step there while that explains more, then make sure that
    # no such neighbour comes close (a tie means the page cannot tell where it is)
    moves = _moves(blocks, dia)
    for _ in range(4):
        c2, T2 = _better_neighbour(T, cover, printed, expected, dia, moves)
        if c2 <= cover:
            break
        cover, T = c2, T2
    runner_up = max((c for c, _x, _y in _neighbours(T, printed, expected, tol, moves)), default=0.0)
    info.update(cover=round(cover, 3), runner_up=round(runner_up, 3))

    if cover < BOOT_MIN_COVER:
        info["reason"] = "not found"
        return None, info
    if cover < base + BOOT_MIN_GAIN:
        info["reason"] = "no better than as it is"
        return None, info
    if runner_up > cover - BOOT_AMBIGUITY:
        info["reason"] = "ambiguous"
        return None, info
    lin = np.linalg.svd(T[:2, :2], compute_uv=False)
    if (not np.all(np.isfinite(T)) or abs(T[2, 0]) > BOOT_MAX_PERSPECTIVE or abs(T[2, 1]) > BOOT_MAX_PERSPECTIVE
            or lin.max() > 1.0 + BOOT_MAX_SCALE or lin.min() < 1.0 - BOOT_MAX_SCALE):
        info["reason"] = "implausible"
        return None, info
    return np.linalg.inv(T), info


# ------------------------------------------------------------------------------------------------ the fit
def _fit(printed: np.ndarray, dia: float, blocks: list[np.ndarray], H0: np.ndarray):
    """The step-by-step search from ``H0`` (page -> template). -> (best, reason, paired); ``best`` =
    (H, printed, expected, inlier mask) of the last good stage, or None (``reason`` says why)."""
    n_expected = sum(len(b) for b in blocks)
    bin_px = max(1.0, dia / 10.0)
    H = H0
    best = None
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
                return None, "too few bubbles matched", len(src)
            break
        src_a, dst_a = np.array(src, np.float64), np.array(dst, np.float64)
        Hn, mask = cv2.findHomography(src_a, dst_a, cv2.RANSAC, max(2.0, 0.15 * dia))
        if Hn is None or mask is None or int(mask.sum()) < max(40, MIN_PAIRED * n_expected):
            if stage == 0:
                return None, "no fit", len(src)
            break
        H = Hn
        best = (Hn, src_a, dst_a, mask.ravel() > 0)
    return best, "", 0


def _judge(best, base: np.ndarray, printed: np.ndarray, dia: float, n_expected: int, info: dict):
    """Accept the fit ``best`` made from ``base``? -> its H, None for "keep ``base``", or False (rejected)."""
    Hf, src_a, dst_a, inl = best
    fitted = _apply(Hf, src_a[inl])
    after = float(np.sqrt(np.mean(np.sum((fitted - dst_a[inl]) ** 2, axis=1))))
    start = _apply(base, src_a[inl])
    before = float(np.sqrt(np.mean(np.sum((start - dst_a[inl]) ** 2, axis=1))))
    info.update(paired=int(inl.sum()), before=round(before, 2), after=round(after, 2))
    if inl.sum() < MIN_PAIRED * n_expected:
        info["reason"] = "too few bubbles explained"
        return False
    if after > MAX_RMS_DIA * dia:
        info["reason"] = "fit too loose"
        return False
    # the step-by-step search may only nudge the page from where it started
    if not _plausible(Hf @ np.linalg.inv(base), _apply(base, printed), dia):
        info["reason"] = "implausible fit"
        return False
    if before < MIN_ERROR_DIA * dia or before - after < MIN_GAIN:
        info["reason"] = "already aligned"
        return None
    return Hf


def _offgrid(printed: np.ndarray, dia: float, blocks: list[np.ndarray]) -> list:
    """Blocks whose printed grid sits a whole row/column away from the layout's: [(block, columns, rows)].

    ``printed`` must already be in template coordinates. A block that is right has every window on a bubble, so
    no neighbour can do better; a block printed one row lower leaves the layout's top row on bare paper and fits
    completely one row down."""
    tol, gap = BOOT_COVER_TOL * dia, 0.6 * dia
    out = []
    for i, block in enumerate(blocks):
        if len(block) < 8:
            continue
        own = _cover(printed, block, tol)[0]
        cp, rp = _pitches(block, gap)
        n_cols = len(grid_lines(block[:, 0], gap))
        n_rows = len(grid_lines(block[:, 1], gap))
        best = None
        neighbours = [(1, 0, cp, 0.0, n_cols), (-1, 0, -cp, 0.0, n_cols),
                      (0, 1, 0.0, rp, n_rows), (0, -1, 0.0, -rp, n_rows)]
        for dc, dr, mx, my, lines in neighbours:
            if abs(mx) + abs(my) < 1.2 * dia or lines < 2:  # (printed bubbles never sit closer than this)
                continue
            cov = _cover(printed, block + np.array([mx, my]), tol)[0]
            if cov >= OFFGRID_MIN_COVER and cov - own >= OFFGRID_GAIN / lines and (best is None or cov > best[0]):
                best = (cov, dc, dr)
        if best is not None:
            out.append((i, best[1], best[2], round(own, 3), round(best[0], 3)))
    return out


def refine_to_lattice(page: np.ndarray, blocks: list[np.ndarray], bootstrap: bool = True):
    """-> (H, info). ``H`` (3 x 3) maps coordinates of the aligned ``page`` onto the template's, or None when the page
    needs no refinement or the landmarks do not support one. ``info`` always tells what was found: ``reason`` when
    nothing is applied, ``lost`` when the page could not be placed at all, ``boot`` when the global search ran and
    ``offgrid`` = [(block index, columns, rows, ...)] for blocks printed a whole row/column away from the layout."""
    info = {"applied": False, "reason": "", "paired": 0, "before": 0.0, "after": 0.0}
    n_expected = sum(len(b) for b in blocks)
    if n_expected < 40:
        info["reason"] = "template too small"
        return None, info
    printed, dia = find_bubbles(page)
    if len(printed) < MIN_BUBBLES or dia <= 0:
        info["reason"] = "too few bubbles found"
        return None, info

    eye = np.eye(3)
    best, reason, paired = _fit(printed, dia, blocks, eye)
    H = False
    if best is None:
        info.update(reason=reason, paired=paired)
    else:
        H = _judge(best, eye, printed, dia, n_expected, info)

    if H is not False and bootstrap:
        # a page about one row off pairs every block with its neighbour row and "fits" there; the true position
        # then explains clearly more of the lattice one row/column further on
        expected = np.vstack(blocks)
        T = np.linalg.inv(eye if H is None else H)
        here = _cover(printed, _apply(T, expected), BOOT_COVER_TOL * dia)[0]
        there = here
        if here < SLIP_CHECK_BELOW:  # a slip leaves a whole edge row of every block empty
            there = _better_neighbour(T, here, printed, expected, dia, _moves(blocks, dia))[0]
        if there > here + BOOT_AMBIGUITY:
            info.update(reason="slipped a row or column", slip=[round(here, 3), round(there, 3)])
            H = False

    if H is False and bootstrap and info["reason"] in LOST:
        B, boot = _bootstrap(printed, dia, blocks)
        info["boot"] = boot
        if B is not None:
            # the global position already explains almost every window; the step-by-step search may tighten it
            best, reason, paired = _fit(printed, dia, blocks, B)
            judged = None if best is None else _judge(best, B, printed, dia, n_expected, info)
            if isinstance(judged, np.ndarray):
                H = judged
                boot["refined"] = True
            else:
                H = B
                boot["refined"] = False
                if best is None:
                    info["paired"] = paired
            boot["used"] = True

    if H is False:
        info["lost"] = info["reason"] in LOST
        H = None
    final = eye if H is None else H
    off = _offgrid(_apply(final, printed), dia, blocks)
    if off:
        info["offgrid"] = off
    if H is None:
        return None, info
    info["applied"] = True
    info["reason"] = ""
    return H, info
