"""Snap a roughly drawn template box onto the printed bubbles of a blank form.

The user drags a box around a group of bubbles and says how many rows and columns it has;
this finds the printed bubbles inside (contours of rings / ovals / squares), groups their
centres into columns and rows, fits an evenly spaced grid and measures the bubble size.
"""
from __future__ import annotations

import cv2
import numpy as np


def _odd(n: int) -> int:
    n = max(3, int(n))
    return n if n % 2 else n + 1


def _clusters(values: list, gap: float) -> list:
    """Group sorted 1-D positions; a gap larger than ``gap`` starts a new group."""
    out, cur = [], []
    for v in sorted(values):
        if cur and v - cur[-1] > gap:
            out.append(cur)
            cur = []
        cur.append(v)
    if cur:
        out.append(cur)
    return out


def _fit_axis(centres: list, count: int, pitch_guess: float, box_start: float, box_len: float, min_support: int):
    """Return (first_centre, pitch, offsets) for ``count`` positions, or None.

    first/pitch is the best evenly spaced grid; ``offsets`` moves each position onto the real printed
    column/row (forms are not always evenly spaced, e.g. A-D closer together than E-L).
    """
    groups = [g for g in _clusters(centres, 0.45 * pitch_guess) if len(g) >= min_support]
    pos = [float(np.median(g)) for g in groups]
    if count == 1:
        if not pos:
            return None
        mid = box_start + box_len / 2
        best = min(pos, key=lambda p: abs(p - mid))
        return best, pitch_guess, [0.0]
    if len(pos) < count:
        return None
    best, best_score = None, None
    box_mid = box_start + box_len / 2
    for i in range(len(pos) - count + 1):
        win = pos[i:i + count]
        steps = np.diff(win)
        if steps.min() <= 0:
            continue
        uneven = float(steps.std() / steps.mean())
        off_centre = abs((win[0] + win[-1]) / 2 - box_mid) / max(box_len, 1.0)
        score = uneven + off_centre
        if best_score is None or score < best_score:
            best, best_score = win, score
    if best is None:
        return None
    idx = np.arange(count, dtype=float)
    pitch, first = np.polyfit(idx, np.array(best), 1)
    offsets = np.array(best) - (first + pitch * idx)
    if pitch <= 0 or np.abs(offsets).max() > 0.45 * pitch:
        return None
    return float(first), float(pitch), [round(float(o), 2) for o in offsets]


def snap_grid(gray: np.ndarray, box: tuple, rows: int, cols: int):
    """box = (x, y, w, h) drawn roughly around the bubbles (page pixels).

    Returns {"x", "y", "w", "h", "bw", "bh", "found"} for the snapped box, or None when the
    printed bubbles cannot be found reliably (the box is then left as drawn).
    """
    x, y, w, h = (float(v) for v in box)
    rows, cols = max(1, int(rows)), max(1, int(cols))
    cw, ch = w / cols, h / rows
    pitch = min(cw, ch) if rows > 1 and cols > 1 else (cw if rows == 1 else ch)
    pad_x, pad_y = 0.6 * cw, 0.6 * ch
    X0, Y0 = max(0, int(x - pad_x)), max(0, int(y - pad_y))
    X1, Y1 = min(gray.shape[1], int(x + w + pad_x)), min(gray.shape[0], int(y + h + pad_y))
    roi = gray[Y0:Y1, X0:X1]
    if roi.size == 0 or pitch < 6:
        return None
    blur = cv2.GaussianBlur(roi, (3, 3), 0)
    ink = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV,
                                _odd(pitch * 1.5), 12)
    contours, hierarchy = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None:
        return None
    cands = []
    for c, hrow in zip(contours, hierarchy[0]):
        if hrow[3] != -1:  # holes of rings
            continue
        bx, by, bw, bh = cv2.boundingRect(c)
        if not (0.35 * pitch <= bw <= 1.05 * max(cw, ch) and 0.35 * pitch <= bh <= 1.05 * max(cw, ch)):
            continue
        if not (0.5 <= bw / max(bh, 1) <= 2.0):
            continue
        if cv2.contourArea(c) / float(bw * bh) < 0.45:
            continue
        cands.append((X0 + bx + bw / 2, Y0 + by + bh / 2, bw, bh))
    if len(cands) < max(2, int(0.5 * rows * cols)):
        return None
    # bubbles are the most common shape here: keep candidates of the typical bubble size
    med_w = float(np.median([c[2] for c in cands]))
    med_h = float(np.median([c[3] for c in cands]))
    cands = [c for c in cands if 0.75 * med_w <= c[2] <= 1.3 * med_w and 0.75 * med_h <= c[3] <= 1.3 * med_h]
    support_x = max(1, int(0.3 * rows))
    support_y = max(1, int(0.3 * cols))
    fx = _fit_axis([c[0] for c in cands], cols, cw, x, w, support_x)
    fy = _fit_axis([c[1] for c in cands], rows, ch, y, h, support_y)
    if fx is None or fy is None:
        return None
    x0, px, dx = fx
    y0, py, dy = fy
    if cols == 1:
        px = max(px, med_w * 1.2)
    if rows == 1:
        py = max(py, med_h * 1.2)
    col_pos = [x0 + i * px + (dx[i] if i < len(dx) else 0.0) for i in range(cols)]
    row_pos = [y0 + j * py + (dy[j] if j < len(dy) else 0.0) for j in range(rows)]
    found = sum(1 for c in cands
                if min(abs(c[0] - p) for p in col_pos) < 0.3 * px and min(abs(c[1] - p) for p in row_pos) < 0.3 * py)
    if found < 0.6 * rows * cols:
        return None
    return {"x": x0 - px / 2, "y": y0 - py / 2, "w": px * cols, "h": py * rows,
            "bw": med_w * 0.96, "bh": med_h * 0.96, "found": int(found),
            "dx": dx if cols > 1 else [0.0], "dy": dy if rows > 1 else [0.0]}
