"""Template-editor helpers that make a scanned form a sound base for a template.

``straighten_page``
    A page that went through the feeder crooked keeps its tilt when it becomes a template's reference image.
    The boxes of a template are axis-aligned (a grid of rows x columns), so on a tilted reference the reading
    windows drift off the printed bubbles toward the ends of every row: 1 degree is 6 px across a 330 px wide
    block. Solid marks at the row ends then measure as faint ("unclear mark") or are missed. The page is
    straightened by its own bubbles: their rows are made horizontal and their columns vertical (an affine
    transform, so a slight shear from the feeder is removed too).

``recommend_inset``
    How much of each bubble is measured. Printed bubbles are outlines; a window that includes the outline makes
    every empty bubble look partly filled, which costs contrast and at low scan resolutions swallows it
    completely. The recommended window is the largest one in which an empty bubble of the blank form reads as
    light as it can (clear of the outline; a letter printed inside the bubble is weighed the same way).

Coordinates use the template editor's convention: pixel ``i`` spans ``[i, i + 1)``.
"""
from __future__ import annotations

import cv2
import numpy as np

MIN_TILT_DEG = 0.05  # below this a page counts as straight (0.05 deg = 0.3 px across a 330 px block)
MAX_TILT_DEG = 6.0  # more than this is not a feeder tilt: leave the page alone
INSET_CHOICES = (0.12, 0.18, 0.24, 0.30, 0.36)  # fraction of the bubble trimmed on every side
DEFAULT_INSET = 0.12


def _odd(n: float) -> int:
    n = max(3, int(round(n)))
    return n if n % 2 else n + 1


def find_bubbles(gray: np.ndarray) -> tuple[np.ndarray, float]:
    """Centres (n x 2, sub-pixel) of the printed bubbles on a page and their typical diameter in pixels.

    Bubbles are the most common round-ish shape of one size on an answer form; letters and digits of the same
    height are far fewer and do not line up in long chains, so they do not disturb the tilt measurement.
    """
    if gray is None or gray.ndim != 2 or min(gray.shape) < 200:
        return np.zeros((0, 2)), 0.0
    h, w = gray.shape
    d_lo, d_hi = max(5.0, 0.008 * w), 0.045 * w
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    ink = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, _odd(0.02 * w), 12)
    contours, hierarchy = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if hierarchy is None:
        return np.zeros((0, 2)), 0.0
    cands = []
    for c, hrow in zip(contours, hierarchy[0]):
        if hrow[3] != -1:  # the hole of a ring
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        if not (d_lo <= bw <= d_hi and d_lo <= bh <= d_hi and 0.75 <= bw / bh <= 1.33):
            continue
        if cv2.contourArea(c) / float(bw * bh) < 0.55:  # a disc fills pi/4 of its box, a thin stroke far less
            continue
        m = cv2.moments(c)
        if m["m00"] <= 0:
            continue
        # contour moments are in pixel-centre coordinates: + 0.5 gives the editor's pixel-edge convention
        cands.append((m["m10"] / m["m00"] + 0.5, m["m01"] / m["m00"] + 0.5, (bw + bh) / 2.0))
    if len(cands) < 12:
        return np.zeros((0, 2)), 0.0
    arr = np.array(cands, dtype=np.float64)
    sizes = arr[:, 2]
    # the dominant size: the 30 %-wide size band holding the most shapes
    best_n, best_d = 0, float(np.median(sizes))
    for d in np.unique(np.round(sizes)):
        n = int(((sizes >= 0.85 * d) & (sizes <= 1.15 * d)).sum())
        if n > best_n:
            best_n, best_d = n, float(d)
    keep = (sizes >= 0.8 * best_d) & (sizes <= 1.25 * best_d)
    return arr[keep, :2], float(np.median(sizes[keep]))


def _chain_slopes(pts: np.ndarray, along: int, reach: float, min_gap: float, min_pts: int = 6):
    """Slopes (drift across / distance along) of the chains of neighbouring bubbles that run along one axis."""
    across = 1 - along
    used = np.zeros(len(pts), bool)
    slopes, weights = [], []
    for seed in np.argsort(pts[:, across]):
        if used[seed]:
            continue
        chain = [int(seed)]
        used[seed] = True
        grown = True
        while grown:  # extend both ends by the nearest neighbour that continues the line
            grown = False
            for end, sign in ((chain[-1], 1), (chain[0], -1)):
                d_al = (pts[:, along] - pts[end, along]) * sign
                d_ac = np.abs(pts[:, across] - pts[end, across])
                ok = (~used) & (d_al > min_gap) & (d_al < reach) & (d_ac < 0.22 * np.maximum(d_al, 1.0))
                if ok.any():
                    j = int(np.where(ok)[0][np.argmin(d_al[ok])])
                    used[j] = True
                    if sign == 1:
                        chain.append(j)
                    else:
                        chain.insert(0, j)
                    grown = True
        if len(chain) >= min_pts:
            p = pts[chain]
            slopes.append(float(np.polyfit(p[:, along], p[:, across], 1)[0]))
            weights.append(float(np.ptp(p[:, along])))
    return np.array(slopes), np.array(weights)


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    order = np.argsort(values)
    cum = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(cum, cum[-1] / 2.0)])


def lattice_tilt(gray: np.ndarray) -> tuple[float, float, int] | None:
    """(tilt of the bubble rows, tilt of the bubble columns, bubbles found) in degrees; None if not measurable.

    Rows: positive when the right end is lower. Columns: positive when the bottom end is further right. A purely
    rotated page has ``rows == -columns``; any difference is shear.
    """
    pts, diameter = find_bubbles(gray)
    if len(pts) < 40 or diameter <= 0:
        return None
    rows, rows_w = _chain_slopes(pts, 0, 6.0 * diameter, 0.4 * diameter)
    cols, cols_w = _chain_slopes(pts, 1, 6.0 * diameter, 0.4 * diameter)
    if len(rows) < 4 or len(cols) < 4:
        return None
    return (float(np.degrees(np.arctan(_weighted_median(rows, rows_w)))),
            float(np.degrees(np.arctan(_weighted_median(cols, cols_w)))), int(len(pts)))


def _tilt_matrix(rows: float, cols: float, w: int, h: int) -> np.ndarray:
    """3 x 3 affine that makes rows tilted by ``rows`` and columns tilted by ``cols`` (degrees) straight."""
    a, b = np.radians(rows), np.radians(cols)
    u = np.array([np.cos(a), np.sin(a)])  # direction of the printed rows
    v = np.array([np.sin(b), np.cos(b)])  # direction of the printed columns
    A = np.linalg.inv(np.column_stack([u, v]))  # rows -> horizontal, columns -> vertical, lengths kept
    c = np.array([w / 2.0, h / 2.0])
    M = np.eye(3)
    M[:2, :2] = A
    M[:2, 2] = c - A @ c  # the page centre stays where it is
    return M


def straighten_page(gray: np.ndarray, min_deg: float = MIN_TILT_DEG, max_deg: float = MAX_TILT_DEG):
    """-> (page, info). ``info`` = {"applied": bool, "rows": deg, "cols": deg, "tilt": deg, "bubbles": n}.

    The page is returned unchanged (``applied`` False) when it is already straight, when its tilt cannot be
    measured (too few bubbles) or when the tilt is too large to be a feeder tilt. What is left after the first
    correction is measured again and folded into the same transform, so the page is resampled only once.
    """
    info = {"applied": False, "rows": 0.0, "cols": 0.0, "tilt": 0.0, "bubbles": 0}
    try:
        t = lattice_tilt(gray)
    except cv2.error:  # an unusual image must never stop the form from loading
        t = None
    if t is None:
        return gray, info
    rows, cols, n = t
    tilt = max(abs(rows), abs(cols))
    info.update(rows=round(rows, 3), cols=round(cols, 3), tilt=round(tilt, 2), bubbles=n)
    if tilt < min_deg or tilt > max_deg:
        return gray, info
    h, w = gray.shape
    total = _tilt_matrix(rows, cols, w, h)
    out = gray
    for _ in range(3):
        out = cv2.warpAffine(gray, total[:2], (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        try:
            left = lattice_tilt(out)
        except cv2.error:
            left = None
        if left is None or max(abs(left[0]), abs(left[1])) < 0.02:
            break
        total = _tilt_matrix(left[0], left[1], w, h) @ total
    info["applied"] = True
    return out, info


def recommend_inset(gray: np.ndarray, bubbles: list, choices: tuple = INSET_CHOICES) -> float:
    """The reading window for a form: the largest one that stays clear of the printed bubble outline.

    ``bubbles`` = [(x, y, w, h), ...] of the template on the blank (aligned) form. For every candidate inset the
    window of each bubble is measured exactly as the reader does; the median over the bubbles is how light an
    empty bubble reads (a few filled bubbles on the scan do not move a median). The window is trimmed until
    empty bubbles read as paper; trimming more gains nothing and only makes small marks easier to miss.
    """
    if gray is None or not bubbles:
        return DEFAULT_INSET
    h, w = gray.shape
    levels = []
    for inset in choices:
        vals = []
        for (x, y, bw, bh) in bubbles:
            bw_i, bh_i = int(round(bw)), int(round(bh))
            x_i, y_i = int(round(x + (bw - bw_i) / 2.0)), int(round(y + (bh - bh_i) / 2.0))
            ix, iy = int(bw_i * inset), int(bh_i * inset)
            x0, x1, y0, y1 = x_i + ix, x_i + bw_i - ix, y_i + iy, y_i + bh_i - iy
            if x1 - x0 < 3 or y1 - y0 < 3 or x0 < 0 or y0 < 0 or x1 > w or y1 > h:
                continue  # a window under 3 x 3 px is too small to trust
            vals.append(float(gray[y0:y1, x0:x1].mean()))
        levels.append(float(np.median(vals)) if len(vals) >= max(4, len(bubbles) // 2) else None)
    usable = [(c, v) for c, v in zip(choices, levels) if v is not None]
    if not usable:
        return DEFAULT_INSET
    lightest = max(v for _, v in usable)
    darkest = min(v for _, v in usable)
    if lightest - darkest < 8.0:  # the window size makes no difference: keep the standard window
        return usable[0][0]
    for c, v in usable:  # the first (largest) window that reads within a few grey levels of the lightest one
        if v >= lightest - max(4.0, 0.08 * (lightest - darkest)):
            return c
    return usable[-1][0]
