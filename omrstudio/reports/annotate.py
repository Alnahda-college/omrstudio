"""Annotated scans: the student's sheet with right/wrong marks and the score drawn on it."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen

from ..engine.loader import read_gray
from ..grading import BLANK, CORRECT, MULTI, WRONG
from ..settings import SETTINGS


def annotated_image(s, sh) -> QImage:
    gray = read_gray(s.folder / sh["aligned"])
    if gray is None:
        raise FileNotFoundError(sh["aligned"])
    h, w = gray.shape
    img = QImage(gray.data, w, h, gray.strides[0], QImage.Format.Format_Grayscale8).convertToFormat(
        QImage.Format.Format_RGB32)
    g = s.grades.get(sh["id"])
    rt = s.runtime()
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    ok, bad = QColor(SETTINGS["color_correct"]), QColor(SETTINGS["color_wrong"])
    if g and rt:
        for q, it in zip(s.questions, g.items):
            for (x, y, bw, bh, val) in rt.bubbles.get(q.label, []):
                r = QRectF(x - 3, y - 3, bw + 6, bh + 6)
                marked = it.answer and val in it.answer
                if marked and it.status == CORRECT:
                    p.setPen(QPen(ok, 4))
                    p.drawEllipse(r)
                elif marked and it.status in (WRONG, MULTI):
                    p.setPen(QPen(bad, 4))
                    p.drawLine(r.topLeft(), r.bottomRight())
                    p.drawLine(r.topRight(), r.bottomLeft())
                elif it.key and val in it.key and it.status in (WRONG, MULTI, BLANK):
                    p.setPen(QPen(ok, 3, Qt.PenStyle.DashLine))
                    p.drawEllipse(r)
        band = QRectF(w * 0.52, h * 0.010, w * 0.38, h * 0.042)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 235))
        p.drawRoundedRect(band, 12, 12)
        f = QFont("Segoe UI")
        f.setPixelSize(int(h * 0.024))
        f.setBold(True)
        p.setFont(f)
        p.setPen(ok if g.passed else bad)
        p.drawText(band, int(Qt.AlignmentFlag.AlignCenter), f"{g.score:g}/{g.possible:g}  ·  {g.percent:.0f}%  ·  {g.grade}")
    p.end()
    return img
