"""Render the app icon (assets/omrstudio.png + .ico): a blue rounded square with a bubble-sheet check mark."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]


def render(size: int):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen

    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(size * 0.04, size * 0.04, size * 0.92, size * 0.92)
    grad = QLinearGradient(r.topLeft(), r.bottomRight())
    grad.setColorAt(0, QColor("#3D7BF7"))
    grad.setColorAt(1, QColor("#1F4FC9"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(r, size * 0.22, size * 0.22)
    # three bubbles, the middle one filled
    d = size * 0.17
    y = size * 0.30
    for i, x in enumerate((0.22, 0.415, 0.61)):
        rect = QRectF(size * x, y, d, d)
        if i == 1:
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.PenStyle.NoPen)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 200), max(1.0, size * 0.035)))
        p.drawEllipse(rect)
    # check mark
    pen = QPen(QColor("#FFFFFF"), max(1.5, size * 0.085))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    from PySide6.QtCore import QPointF

    p.drawPolyline([QPointF(size * 0.27, size * 0.66), QPointF(size * 0.43, size * 0.79), QPointF(size * 0.74, size * 0.55)])
    p.end()
    return img


def main():
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    out = ROOT / "assets"
    out.mkdir(exist_ok=True)
    big = render(256)
    big.save(str(out / "omrstudio.png"))
    from PIL import Image

    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = []
    for s in sizes:
        im = render(s)
        tmp = out / f"_icon{s}.png"
        im.save(str(tmp))
        frames.append(Image.open(tmp).convert("RGBA"))
    frames[-1].save(out / "omrstudio.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    for s in sizes:
        (out / f"_icon{s}.png").unlink(missing_ok=True)
    print("icon written to", out)


if __name__ == "__main__":
    main()
