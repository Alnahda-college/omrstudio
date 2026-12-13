"""Bubble reading on an aligned page: measure, then classify.

Measuring mirrors OMRChecker's ``ImageInstanceOps.read_omr_response`` (bubble mean
intensities, OMRChecker's global and per-question "largest gap" thresholds). The
measurements (every bubble's darkness, the page's ink levels) are stored, so the
classification can be re-run later with a different sensitivity without re-scanning.

Classification ("darkest mark wins"):
  * The darkest bubble of a question is the answer when it is clearly darker than the
    paper and than the other bubbles of the same question.
  * Another bubble counts as a second answer only if it is nearly as dark as the darkest
    one (the "double-mark ratio"); lighter leftovers are erasures, smudges, show-through.
  * Whatever is genuinely ambiguous gets a small confidence margin and is flagged for review.
Everything is driven by one 0-100 % sensitivity (lower = fewer double marks / fewer flags).
"""
from __future__ import annotations

import cv2
import numpy as np

DEFAULT_SENSITIVITY = 50
MIN_SPAN = 90.0  # minimum assumed ink contrast (grey levels) between a filled and an empty bubble


def reading_params(sensitivity: float = DEFAULT_SENSITIVITY) -> dict:
    """Map a 0-100 % sensitivity to classification parameters (fractions of the page ink contrast)."""
    s = max(0.0, min(100.0, float(sensitivity))) / 100.0
    return {
        "sensitivity": int(round(s * 100)),
        "mark": 0.50 - 0.28 * s,  # minimum darkness for a bubble to count as an answer at all
        "ratio": 0.95 - 0.55 * s,  # a 2nd bubble must be at least this dark relative to the darkest
        "second": 0.70 - 0.40 * s,  # a 2nd answer must also be at least this dark on its own
        "clear": 0.30 + 0.30 * s,  # answers lighter than this are flagged (faint marks)
        "flag": 1.0 + 13.0 * s,  # confidence margin (grey levels) under which a question is flagged
        "shift": (s - 0.5) * 30.0,  # threshold shift for imported OMRChecker templates
    }


def template_bubbles(template) -> dict:
    """{field_label: [(x, y, w, h, value), ...]} in page pixels, from the OMRChecker template."""
    out = {}
    for block in template.field_blocks:
        bw, bh = (int(round(v)) for v in block.bubble_dimensions)
        for strip in block.traverse_bubbles:
            out.setdefault(strip[0].field_label, []).extend(
                (int(b.x), int(b.y), bw, bh, b.field_value) for b in strip)
    return out


def measure(page: np.ndarray, template, inset: float = 0.0):
    """Measure every bubble. Returns ({label: {"m": [means], "t": local_thr}}, meta)."""
    ops = template.image_instance_ops
    pw, ph = template.page_dimensions
    img = page
    if img.shape[1] != pw or img.shape[0] != ph:
        img = cv2.resize(img, (int(pw), int(ph)), interpolation=cv2.INTER_AREA)
    if img.max() > img.min():
        img = cv2.normalize(img, None, 0, 255, norm_type=cv2.NORM_MINMAX)

    strips = []  # (label, means)
    all_vals, all_std = [], []
    for block in template.field_blocks:
        bw, bh = (int(round(v)) for v in block.bubble_dimensions)
        ix, iy = int(bw * inset), int(bh * inset)
        for strip in block.traverse_bubbles:
            vals = []
            for b in strip:
                x, y = int(b.x + block.shift), int(b.y)
                roi = img[max(0, y + iy):y + bh - iy, max(0, x + ix):x + bw - ix]
                vals.append(float(cv2.mean(roi)[0]) if roi.size else 255.0)
            strips.append((strip[0].field_label, vals))
            all_vals.extend(vals)
            all_std.append(round(float(np.std(vals)), 2))
    if not strips:
        return {}, {"global_thr": 0.0, "empty_level": 255.0, "filled_level": 100.0}

    # OMRChecker's own adaptive thresholds
    global_std_thresh, _, _ = ops.get_global_threshold(all_std)
    global_thr, _, _ = ops.get_global_threshold(all_vals, looseness=4)
    above = [v for v in all_vals if v >= global_thr]
    below = [v for v in all_vals if v < global_thr]
    empty_level = float(np.median(above)) if above else 255.0
    filled_level = float(np.median(below)) if below else max(0.0, empty_level - 150.0)

    fields: dict = {}
    for (label, vals), std in zip(strips, all_std):
        thr = float(ops.get_local_threshold(vals, global_thr, std < global_std_thresh))
        if label in fields:  # the same label in two blocks: OMRChecker concatenates
            fields[label]["m"] += [round(v, 1) for v in vals]
        else:
            fields[label] = {"m": [round(v, 1) for v in vals], "t": round(thr, 1)}
    meta = {"global_thr": round(float(global_thr), 1), "global_std_thr": round(float(global_std_thresh), 2),
            "empty_level": round(empty_level, 1), "filled_level": round(filled_level, 1)}
    return fields, meta


def page_span(meta: dict) -> tuple[float, float]:
    empty = float(meta.get("empty_level", 255.0))
    filled = float(meta.get("filled_level", empty - 150.0))
    return empty, max(empty - filled, MIN_SPAN)


def classify(vals: list, empty: float, span: float, p: dict) -> tuple[list, float]:
    """'Darkest mark wins' decision for one question. Returns (marked per bubble, confidence margin)."""
    n = len(vals)
    if n == 0:
        return [], 255.0
    lightest = max(vals)
    # darkness relative to the paper AND to this question's own lightest bubble (shadows, dark print)
    ref = min(lightest, empty) if lightest >= empty - 0.5 * span else empty
    d = [max(0.0, ref - v) for v in vals]
    top = max(range(n), key=d.__getitem__)
    dmax = d[top]
    t_mark = max(30.0, p["mark"] * span)
    if dmax < t_mark:  # nothing dark enough: blank (smudges, show-through, erased answers ignored)
        return [False] * n, t_mark - dmax
    # a second answer must be nearly as dark as the first AND clearly dark on its own;
    # anything lighter is an erasure / smudge / show-through next to the real answer
    line = max(t_mark, p["ratio"] * dmax, p["second"] * span)
    marked = [dj >= line for dj in d]
    marked[top] = True
    # faint answer, or one that only just counts as a mark -> small margin -> flagged
    margins = [max(0.0, min(dmax - p["clear"] * span, dmax - t_mark))]
    margins += [abs(dj - line) for j, dj in enumerate(d) if j != top]  # close to the line -> flagged
    return marked, min(margins)


def classify_local(vals: list, thr: float, p: dict) -> tuple[list, float]:
    """For imported OMRChecker templates: OMRChecker's own threshold + the double-mark ratio."""
    thr = thr + p.get("shift", 0.0)
    marked = [v < thr for v in vals]
    margin = min((abs(v - thr) for v in vals), default=255.0)
    if sum(marked) > 1:
        ref = max(vals)
        d = [ref - v for v in vals]
        dmax = max(d)
        for j, m in enumerate(marked):
            if m and d[j] < p["ratio"] * dmax:
                marked[j] = False  # much lighter than the darkest mark: an erasure, not an answer
                margin = min(margin, p["ratio"] * dmax - d[j])
    return marked, margin


def classify_fields(measured: dict, meta: dict, bubbles: dict, params: dict, page_check: bool) -> dict:
    """Turn measurements into compact field results {"v", "n", "m", "t", "c"} (re-runnable)."""
    empty, span = page_span(meta)
    out = {}
    for label, f in measured.items():
        vals = list(f.get("m") or [])
        values = [b[4] for b in bubbles.get(label, [])]
        if len(values) != len(vals):
            values = values[: len(vals)] + [""] * max(0, len(vals) - len(values))
        if page_check:
            marked, margin = classify(vals, empty, span, params)
        else:
            marked, margin = classify_local(vals, float(f.get("t", 0.0)), params)
        out[label] = {"v": "".join(v for v, m in zip(values, marked) if m), "n": int(sum(marked)),
                      "m": vals, "t": f.get("t", 0.0), "c": round(float(margin), 1)}
    return out
