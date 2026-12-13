"""Template editor ("use my own form") end-to-end: draw boxes on a blank form, save, read filled scans.

Run: set QT_QPA_PLATFORM=offscreen && python tests/test_custom_form.py
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from omrstudio.demo import fill_sheet, qimage_to_gray, scanner_distort  # noqa: E402
from omrstudio.engine.layout import SheetSpec, build_geometry  # noqa: E402
from omrstudio.engine.loader import write_image  # noqa: E402
from omrstudio.engine.pipeline import LayoutRuntime  # noqa: E402
from omrstudio.engine.render import render_image  # noqa: E402
from omrstudio.ui.template_editor import Block, TemplateEditorDialog  # noqa: E402


from PySide6.QtWidgets import QWidget  # noqa: E402


class _MW(QWidget):  # minimal stand-in for MainWindow
    db = None
    data_dir = Path(tempfile.mkdtemp())


def blocks_from_geometry(g, dpi):
    """Boxes a user would draw: one per group of 5 questions + the ID block."""
    k = dpi / 25.4
    by = {}
    for b in g.bubbles:
        by.setdefault(b.field, []).append(b)
    out = []
    for name, fb in g.field_blocks.items():
        if not name.startswith("Q"):
            continue
        lbl = fb["fieldLabels"][0]
        first = int(lbl[1:].split("..")[0])
        last = int(lbl.split("..")[1]) if ".." in lbl else first
        cells = [b for i in range(first, last + 1) for b in by[f"q{i}"]]
        cp, rp = fb["bubblesGap"], fb["labelsGap"]
        x0 = min(b.cx for b in cells) - cp / 2
        y0 = min(b.cy for b in cells) - rp / 2
        cols = len(fb["bubbleValues"])
        rows = last - first + 1
        out.append(Block("questions", x0 * k, y0 * k, cols * cp * k, rows * rp * k, first=first, rows=rows, cols=cols))
    idb = g.field_blocks["StudentID"]
    cells = [b for b in g.bubbles if b.kind == "id"]
    x0 = min(b.cx for b in cells) - idb["labelsGap"] / 2
    y0 = min(b.cy for b in cells) - idb["bubblesGap"] / 2
    out.append(Block("id", x0 * k, y0 * k, g.spec.id_digits * idb["labelsGap"] * k, 10 * idb["bubblesGap"] * k,
                     cols=g.spec.id_digits))
    return out


def run(aligner: str, n: int = 6, seed: int = 4):
    rng = random.Random(seed)
    spec = SheetSpec(num_questions=20, num_choices=4, id_digits=5)
    g = build_geometry(spec)
    dpi = 150
    blank = qimage_to_gray(render_image(g, dpi=dpi))
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        write_image(td / "blank.png", blank)
        dlg = TemplateEditorDialog(_MW())
        dlg.aligner.setCurrentIndex(dlg.aligner.findData(aligner))
        dlg._load_reference(str(td / "blank.png"))
        for b in blocks_from_geometry(g, dpi):
            dlg._add_block(b)
        template, info = dlg._template()
        dlg._write(td / "layout", template, info)
        rt = LayoutRuntime(td / "layout", info)
        wrong, total = 0, 0
        for s in range(n):
            truth = {f"q{i + 1}": rng.choice("ABCD") for i in range(20)}
            code = str(rng.randint(10000, 99999))
            filled = fill_sheet(qimage_to_gray(render_image(g, dpi=200)), g, 200, truth, code, "", rng, erasures=0)
            scan = scanner_distort(filled, rng, 0.8, upside_down=(aligner == "features" and s % 3 == 0))
            res = rt.process(scan, "x")
            assert res.ok, res.error
            for q, v in truth.items():
                total += 1
                wrong += res.answers.get(q) != v
            assert res.student_code == code, (res.student_code, code)
        print(f"  {aligner}: {total - wrong}/{total} correct")
        assert wrong == 0


if __name__ == "__main__":
    for a in ("markers", "features"):
        run(a)
    print("custom form tests passed")
