"""Realistic synthetic filled sheets: used by the test-suite and the in-app "Try a demo exam".

Renders a designed sheet, fills bubbles like a student would (pencil/pen marks,
occasional erasures, light marks, blanks, double marks) and degrades the page
like a real scanner (skew, scale, offset, perspective, blur, noise, JPEG, and
sometimes an upside-down feed).
"""
from __future__ import annotations

import random

import cv2
import numpy as np

from .engine.layout import VALUES, SheetGeometry


def qimage_to_gray(img) -> np.ndarray:
    from PySide6.QtGui import QImage

    img = img.convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    arr = np.frombuffer(img.constBits(), dtype=np.uint8).reshape(h, bpl)[:, :w]
    return arr.copy()


def _mark(img, cx, cy, r, rng: random.Random, darkness: int, coverage: float = 1.0, drift: float = 0.12):
    """Pencil-like filled mark (slightly irregular ellipse with texture)."""
    rx = r * coverage * rng.uniform(0.86, 1.05)
    ry = r * coverage * rng.uniform(0.86, 1.05)
    ox, oy = rng.uniform(-drift, drift) * r, rng.uniform(-0.12, 0.12) * r
    pad = int(max(rx, ry)) + 3
    x0, y0 = max(0, int(cx + ox) - pad), max(0, int(cy + oy) - pad)
    roi = img[y0:y0 + 2 * pad, x0:x0 + 2 * pad]
    if roi.size == 0:
        return
    mask = np.zeros(roi.shape, np.uint8)
    cv2.ellipse(mask, (int(cx + ox) - x0, int(cy + oy) - y0), (max(1, int(rx)), max(1, int(ry))),
                rng.uniform(0, 180), 0, 360, 255, -1)
    noise = np.random.default_rng(rng.randrange(1 << 30)).normal(0, 14, roi.shape)
    tone = np.clip(darkness + noise, 0, 255).astype(np.uint8)
    roi[mask > 0] = np.minimum(roi[mask > 0], tone[mask > 0])


def fill_sheet(base: np.ndarray, g: SheetGeometry, dpi: int, answers: dict, code: str = "",
               version: str = "", rng: random.Random | None = None, erasures: float = 0.03,
               light_marks: float = 0.0, erasure_tone: tuple = (190, 210), overfill: float = 0.0,
               bleed: float = 0.0) -> np.ndarray:
    """erasure_tone: grey level of erased marks (lower = worse erasing).
    overfill: share of marks scribbled past the bubble edge (towards a neighbour).
    bleed: share of questions with faint show-through from the back of the page."""
    rng = rng or random.Random(1)
    k = dpi / 25.4
    img = base.copy()
    by_field = {}
    for b in g.bubbles:
        by_field.setdefault(b.field, {})[b.value] = b
    for q, val in answers.items():
        bubbles = by_field.get(q, {})
        for v in val:
            b = bubbles.get(v)
            if b:
                dark = rng.randint(130, 150) if rng.random() < light_marks else rng.randint(25, 85)
                if overfill and rng.random() < overfill:
                    _mark(img, b.cx * k, b.cy * k, b.d * k / 2, rng, dark, rng.uniform(1.15, 1.35), 0.3)
                else:
                    _mark(img, b.cx * k, b.cy * k, b.d * k / 2, rng, dark)
        if erasures and rng.random() < erasures and bubbles:
            other = [v for v in bubbles if v not in val]
            if other:
                b = bubbles[rng.choice(other)]
                _mark(img, b.cx * k, b.cy * k, b.d * k / 2, rng, rng.randint(*erasure_tone), 0.9)
        if bleed and rng.random() < bleed and bubbles:
            b = bubbles[rng.choice(list(bubbles))]
            _mark(img, b.cx * k, b.cy * k, b.d * k / 2, rng, rng.randint(185, 215), 0.7)
    if code:
        digits = code.zfill(g.spec.id_digits)[-g.spec.id_digits:]
        for i, ch in enumerate(digits):
            b = by_field.get(f"id{i + 1}", {}).get(ch)
            if b:
                _mark(img, b.cx * k, b.cy * k, b.d * k / 2, rng, rng.randint(25, 80))
    if version:
        b = by_field.get("version", {}).get(version)
        if b:
            _mark(img, b.cx * k, b.cy * k, b.d * k / 2, rng, rng.randint(25, 80))
    return img


def scanner_distort(img: np.ndarray, rng: random.Random, strength: float = 1.0,
                    upside_down: bool = False, jpeg: bool = True) -> np.ndarray:
    h, w = img.shape[:2]
    pad = int(0.04 * w)
    canvas = cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=245)
    ch, cw = canvas.shape[:2]
    ang = rng.uniform(-2.5, 2.5) * strength
    sc = 1 + rng.uniform(-0.03, 0.03) * strength
    m = cv2.getRotationMatrix2D((cw / 2, ch / 2), ang, sc)
    m[0, 2] += rng.uniform(-15, 15) * strength
    m[1, 2] += rng.uniform(-15, 15) * strength
    out = cv2.warpAffine(canvas, m, (cw, ch), borderValue=240)
    j = 0.012 * strength * cw
    src = np.float32([[0, 0], [cw, 0], [cw, ch], [0, ch]])
    dst = np.float32([[rng.uniform(-j, j), rng.uniform(-j, j)], [cw + rng.uniform(-j, j), rng.uniform(-j, j)],
                      [cw + rng.uniform(-j, j), ch + rng.uniform(-j, j)], [rng.uniform(-j, j), ch + rng.uniform(-j, j)]])
    out = cv2.warpPerspective(out, cv2.getPerspectiveTransform(src, dst), (cw, ch), borderValue=240)
    gain, bias = rng.uniform(0.85, 1.05), rng.uniform(-10, 12)
    out = np.clip(out.astype(np.float32) * gain + bias + np.random.default_rng(rng.randrange(1 << 30)).normal(0, 5, out.shape), 0, 255).astype(np.uint8)
    if rng.random() < 0.6:
        out = cv2.GaussianBlur(out, (3, 3), rng.uniform(0.3, 1.0))
    if upside_down:
        out = cv2.rotate(out, cv2.ROTATE_180)
    if jpeg:
        ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, rng.randint(70, 92)])
        out = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    return out


def random_key(nq: int, nc: int, rng: random.Random) -> list[str]:
    return [rng.choice(VALUES[:nc]) for _ in range(nq)]


def student_answers(key: list[str], nc: int, ability: float, rng: random.Random,
                    blank_rate: float = 0.02, multi_rate: float = 0.01) -> dict:
    ans = {}
    for i, k in enumerate(key):
        r = rng.random()
        if r < blank_rate:
            v = ""
        elif r < blank_rate + multi_rate:
            v = "".join(sorted(rng.sample(VALUES[:nc], 2)))
        elif rng.random() < ability:
            v = k
        else:
            v = rng.choice([c for c in VALUES[:nc] if c != k])
        ans[f"q{i + 1}"] = v
    return ans
