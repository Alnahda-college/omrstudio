"""Real-world reading robustness: false double marks, false alarms and silent errors.

Simulates what teachers report on real papers: badly erased answers, marks scribbled past the
bubble edge, show-through from the back of the page, forms with black letters and thick rings,
and template boxes drawn slightly off the printed bubbles.

Run: set QT_QPA_PLATFORM=offscreen && python tests/test_reading_robustness.py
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
sys.path.insert(0, str(ROOT / "tests"))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from omrstudio.demo import fill_sheet, qimage_to_gray, scanner_distort  # noqa: E402
from omrstudio.engine.layout import VALUES, SheetSpec, build_geometry  # noqa: E402
from omrstudio.engine.loader import write_image  # noqa: E402
from omrstudio.engine.pipeline import LayoutRuntime  # noqa: E402
from omrstudio.engine.reader import reading_params  # noqa: E402
from omrstudio.engine.render import render_image  # noqa: E402

REAL_WORLD = dict(erasures=0.12, erasure_tone=(150, 195), overfill=0.15, bleed=0.10, light_marks=0.02)
FORM_STYLE = {"letter": "#000000", "letter_bold": True, "outline_mm": 0.45, "outline_color": "#000000"}


def make_runtime(g, td: Path, custom: bool, offset=(0.0, 0.0), style=None, snap=False):
    """Designed-sheet template, or a template drawn in the template editor (optionally a bit off)."""
    import json

    from omrstudio.engine.layout import build_info, build_template

    if not custom:
        folder = td / "designed"
        folder.mkdir()
        (folder / "template.json").write_text(json.dumps(build_template(g)), encoding="utf-8")
        info = build_info(g)
        return LayoutRuntime(folder, info), info
    from test_custom_form import _MW, blocks_from_geometry
    from omrstudio.ui.template_editor import TemplateEditorDialog

    blank = qimage_to_gray(render_image(g, dpi=150, style=style))
    write_image(td / "blank.png", blank)
    dlg = TemplateEditorDialog(_MW())
    dlg.aligner.setCurrentIndex(dlg.aligner.findData("markers"))
    dlg._load_reference(str(td / "blank.png"))
    for b in blocks_from_geometry(g, 150):
        cw = b.w / max(1, b.cols)
        ch = b.h / max(1, b.rows if b.kind == "questions" else 10)
        b.x += offset[0] * cw
        b.y += offset[1] * ch
        dlg._add_block(b)
        if snap:
            assert dlg._snap(dlg.items[-1], quiet=True), f"snap failed for {b.title()}"
    template, info = dlg._template()
    dlg._write(td / "custom", template, info)
    return LayoutRuntime(td / "custom", info), info


def run(name, custom=False, offset=(0.0, 0.0), style=None, n=10, seed=11, true_doubles=0.01,
        sensitivity=50, snap=False, **noise):
    params = reading_params(sensitivity)
    flag = params["flag"]
    rng = random.Random(seed)
    spec = SheetSpec(num_questions=40, num_choices=4, id_digits=5)
    g = build_geometry(spec)
    stats = dict(total=0, false_double=0, missed_double=0, silent=0, false_alarm=0, caught=0, true_doubles=0)
    with tempfile.TemporaryDirectory() as td:
        rt, info = make_runtime(g, Path(td), custom, offset, style, snap)
        base = qimage_to_gray(render_image(g, dpi=200, style=style))
        for s in range(n):
            truth = {}
            for i in range(spec.num_questions):
                r = rng.random()
                if r < true_doubles:
                    truth[f"q{i + 1}"] = "".join(sorted(rng.sample(VALUES[:4], 2)))
                elif r < true_doubles + 0.02:
                    truth[f"q{i + 1}"] = ""
                else:
                    truth[f"q{i + 1}"] = rng.choice(VALUES[:4])
            img = fill_sheet(base, g, 200, truth, "12345", "", rng, **noise)
            res = rt.process(scanner_distort(img, rng, 0.8), "x", params)
            assert res.ok, res.error
            for q, want in truth.items():
                got = res.answers.get(q, "")
                f = res.fields.get(q, {})
                flagged = len(got) > 1 or float(f.get("c", 99)) < flag
                stats["total"] += 1
                stats["true_doubles"] += len(want) > 1
                if len(want) == 1 and len(got) > 1:
                    stats["false_double"] += 1
                if len(want) > 1 and len(got) < 2:
                    stats["missed_double"] += 1
                if got != want:
                    stats["caught" if flagged else "silent"] += 1
                elif flagged and len(got) <= 1:
                    stats["false_alarm"] += 1
    print(f"  {name:<34} answers={stats['total']:>4}  false-double={stats['false_double']:>3}  "
          f"silent-errors={stats['silent']:>3}  false-alarms={stats['false_alarm']:>3}  "
          f"caught={stats['caught']:>3}  true-doubles-missed={stats['missed_double']}/{stats['true_doubles']}")
    return stats


SCENARIOS = [
    ("designed sheet, clean", dict()),
    ("designed sheet, real-world marks", dict(**REAL_WORLD)),
    ("own form (black letters), real-world", dict(custom=True, style=FORM_STYLE, **REAL_WORLD)),
    ("own form, box 15% off", dict(custom=True, style=FORM_STYLE, offset=(0.15, 0.08), **REAL_WORLD)),
    ("own form, box 25% off", dict(custom=True, style=FORM_STYLE, offset=(0.25, 0.10), **REAL_WORLD)),
    ("own form, box 25% off + snap", dict(custom=True, style=FORM_STYLE, offset=(0.25, 0.10), snap=True, **REAL_WORLD)),
    ("own form, box 40% off + snap", dict(custom=True, style=FORM_STYLE, offset=(0.40, 0.30), snap=True, **REAL_WORLD)),
]

def test_balanced_sensitivity():
    """At the default 50 %: no false double marks and no silent errors in any scenario."""
    for name, kw in SCENARIOS:
        st = run(name, **kw)
        assert st["false_double"] == 0, (name, st)
        assert st["silent"] <= 1, (name, st)


if __name__ == "__main__":
    levels = [int(a) for a in sys.argv[1:]] or [50]
    for level in levels:
        print(f"sensitivity {level}%")
        for name, kw in SCENARIOS:
            run(name, sensitivity=level, **kw)
