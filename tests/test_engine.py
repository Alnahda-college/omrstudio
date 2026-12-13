"""End-to-end recognition accuracy on synthetic scans (run: python -m pytest tests -q, or python tests/test_engine.py)."""
from __future__ import annotations

import json
import os
import random
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QGuiApplication  # noqa: E402

from omrstudio.demo import fill_sheet, qimage_to_gray, random_key, scanner_distort, student_answers  # noqa: E402
from omrstudio.engine.layout import SheetSpec, build_geometry, build_info, build_template  # noqa: E402
from omrstudio.engine.pipeline import LayoutRuntime  # noqa: E402
from omrstudio.engine.render import render_image  # noqa: E402

APP = QGuiApplication.instance() or QGuiApplication([])


def make_layout(spec: SheetSpec, folder: Path):
    g = build_geometry(spec)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "template.json").write_text(json.dumps(build_template(g), indent=1), encoding="utf-8")
    info = build_info(g)
    return g, info


from omrstudio.engine.reader import reading_params  # noqa: E402

CONF = reading_params()["flag"]  # same default as the app's "unclear mark" review flag


def run_case(spec: SheetSpec, n: int, seed: int, dpi: int = 200, strength: float = 1.0,
             upside_rate: float = 0.15, light_marks: float = 0.0, erasures: float = 0.03,
             verbose: bool = False, multi_rate: float = 0.01):
    """Returns (silent_errors, flagged_errors, total). Silent = wrong AND not flagged for review."""
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as td:
        g, info = make_layout(spec, Path(td) / "layout")
        rt = LayoutRuntime(Path(td) / "layout", info)
        base = qimage_to_gray(render_image(g, dpi=dpi))
        nc = spec.effective_choices()
        key = random_key(spec.num_questions, nc, rng)
        errors, flagged_err, uncertain, total = [], [], 0, 0
        for s in range(n):
            code = str(rng.randint(10 ** (spec.id_digits - 1), 10 ** spec.id_digits - 1)) if spec.id_digits else ""
            version = rng.choice("AB") if spec.versions >= 2 else ""
            truth = student_answers(key, nc, rng.uniform(0.4, 0.95), rng, multi_rate=multi_rate)
            filled = fill_sheet(base, g, dpi, truth, code, version, rng, erasures=erasures, light_marks=light_marks)
            scan = scanner_distort(filled, rng, strength, upside_down=rng.random() < upside_rate)
            res = rt.process(scan, f"s{s}")
            assert res.ok, f"sheet {s}: {res.error}"
            for q, v in truth.items():
                total += 1
                got = res.answers.get(q, "")
                f = res.fields[q]
                flagged = f["c"] < CONF or len(got) != 1
                uncertain += f["c"] < CONF
                if "".join(sorted(got)) != "".join(sorted(v)):
                    (flagged_err if flagged else errors).append((s, q, v, got, f))
            if spec.id_digits:
                assert res.student_code == code, f"sheet {s}: id {res.student_code} != {code}"
            if version:
                assert res.version == version, f"sheet {s}: version {res.version} != {version}"
        if verbose:
            print(f"  {spec.num_questions}Q x{n}: {total - len(errors) - len(flagged_err)}/{total} exact, "
                  f"silent errors={len(errors)}, caught-by-review={len(flagged_err)}, low-confidence={uncertain}")
            for e in errors[:3]:
                print("    SILENT", e)
        return errors, total


def test_standard_50q():
    errors, total = run_case(SheetSpec(num_questions=50, num_choices=5, id_digits=8, versions=2), 12, 7)
    assert not errors, errors[:5]


def test_100q_4choices_rtl_arabic():
    spec = SheetSpec(num_questions=100, num_choices=4, choice_style="arabic", id_digits=6, language="ar", rtl=True)
    errors, total = run_case(spec, 8, 11)
    assert not errors, errors[:5]


def test_true_false_letter_paper():
    spec = SheetSpec(num_questions=40, choice_style="tf", id_digits=5, paper="Letter")
    errors, total = run_case(spec, 8, 3)
    assert not errors, errors[:5]


def test_low_dpi_heavy_distortion():
    errors, total = run_case(SheetSpec(num_questions=60, num_choices=5, id_digits=8), 8, 5, dpi=150, strength=1.6)
    assert not errors, errors[:5]


if __name__ == "__main__":
    for name, spec, n, seed, kw in [
        ("50Q std", SheetSpec(num_questions=50, num_choices=5, id_digits=8, versions=2), 12, 7, {}),
        ("100Q ar rtl", SheetSpec(num_questions=100, num_choices=4, choice_style="arabic", id_digits=6, language="ar", rtl=True), 8, 11, {}),
        ("40 T/F letter", SheetSpec(num_questions=40, choice_style="tf", id_digits=5, paper="Letter"), 8, 3, {}),
        ("60Q 150dpi heavy", SheetSpec(num_questions=60, num_choices=5, id_digits=8), 8, 5, {"dpi": 150, "strength": 1.6}),
        ("light marks", SheetSpec(num_questions=50, num_choices=5, id_digits=8), 6, 9,
         # a light mark next to a dark one is read as an erasure by design ("darkest mark wins"),
         # so this scenario checks light single answers only
         {"light_marks": 0.05, "multi_rate": 0.0}),
        ("heavy erasures", SheetSpec(num_questions=50, num_choices=4, id_digits=8), 10, 21, {"erasures": 0.25}),
        ("150dpi erasures+light", SheetSpec(num_questions=80, num_choices=5, id_digits=10, versions=4), 10, 33,
         {"dpi": 150, "erasures": 0.15, "light_marks": 0.03, "strength": 1.3}),
    ]:
        print(name)
        try:
            run_case(spec, n, seed, verbose=True, **kw)
        except AssertionError as e:
            print("  FAIL", e)
