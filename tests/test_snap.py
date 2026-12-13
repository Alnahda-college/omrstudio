"""Snap-to-bubbles on synthetic forms, including unevenly spaced columns (like real matching sections).

Run: python tests/test_snap.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from omrstudio.engine.bubble_snap import snap_grid  # noqa: E402


def form(xs, ys, r=8, filled=()):
    img = np.full((max(ys) + 80, max(xs) + 80), 238, np.uint8)
    for j, y in enumerate(ys):
        cv2.putText(img, str(j + 1), (xs[0] - 45, y + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, 60, 1)
        for i, x in enumerate(xs):
            if (j, i) in filled:
                cv2.circle(img, (x, y), r + 1, 35, -1)
            else:
                cv2.circle(img, (x, y), r, 70, 2)
    return img


def check(xs, ys, rough_offset=(9, -7), filled=((0, 1), (3, 0), (5, 7))):
    img = form(xs, ys, filled=filled)
    pitch_x = (xs[-1] - xs[0]) / (len(xs) - 1)
    pitch_y = (ys[-1] - ys[0]) / (len(ys) - 1)
    box = (xs[0] - pitch_x / 2 + rough_offset[0], ys[0] - pitch_y / 2 + rough_offset[1],
           pitch_x * len(xs), pitch_y * len(ys))
    res = snap_grid(img, box, len(ys), len(xs))
    assert res, "snap failed"
    px, py = res["w"] / len(xs), res["h"] / len(ys)
    got_x = [res["x"] + px / 2 + i * px + res["dx"][i] for i in range(len(xs))]
    got_y = [res["y"] + py / 2 + j * py + res["dy"][j] for j in range(len(ys))]
    err = max(max(abs(a - b) for a, b in zip(got_x, xs)), max(abs(a - b) for a, b in zip(got_y, ys)))
    return err, res


def test_even_grid():
    err, _ = check([100 + 40 * i for i in range(4)], [60 + 35 * j for j in range(10)])
    assert err <= 1.5, err


def test_uneven_columns_like_a_matching_section():
    # A-D 34 px apart, E-L 38 px apart (measured on a real college form)
    xs = [144, 178, 212, 246] + [286 + 38 * i for i in range(8)]
    err, res = check(xs, [60 + 38 * j for j in range(10)])
    assert err <= 1.5, err
    assert max(abs(d) for d in res["dx"]) > 3, "uneven spacing should produce per-column corrections"


def test_uneven_rows_with_group_gap():
    ys = [60 + 30 * j for j in range(5)] + [60 + 30 * 5 + 12 + 30 * j for j in range(5)]  # gap after row 5
    err, _ = check([100 + 36 * i for i in range(5)], ys)
    assert err <= 1.5, err


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
