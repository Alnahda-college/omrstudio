"""Exam-level operations: create, duplicate, delete, demo data."""
from __future__ import annotations

import random
import shutil
import tempfile
from datetime import date
from pathlib import Path

from .db import Database, now
from .grading import QuestionCfg, ScoringCfg
from .i18n import tr
from .settings import SETTINGS


def default_scoring() -> ScoringCfg:
    return ScoringCfg(penalty=float(SETTINGS["default_penalty"] or 0),
                      multi_policy=SETTINGS["default_multi_policy"] or "wrong",
                      pass_percent=float(SETTINGS["default_pass_percent"] or 50),
                      decimals=int(SETTINGS["decimals"] or 2),
                      key_only=bool(SETTINGS["default_key_only"]),
                      grade_scale=[list(x) for x in (SETTINGS["grade_scale"] or [])] or ScoringCfg().grade_scale)


def create_exam(db: Database, name: str, layout_id: int, class_id: int | None = None, subject: str = "",
                exam_date: str | None = None, scoring: ScoringCfg | None = None, points: float | None = None) -> int:
    layout = db.layout(layout_id)
    info = (layout or {}).get("info") or {}
    pts = float(points if points is not None else SETTINGS["default_points"] or 1)
    questions = [QuestionCfg(lbl, pts).to_dict() for lbl in info.get("questions") or []]
    sc = scoring or default_scoring()
    exam_id = db.insert("exams", {
        "name": name.strip(), "subject": subject.strip(), "class_id": class_id, "layout_id": layout_id,
        "exam_date": exam_date or date.today().isoformat(), "settings": {"scoring": sc.to_dict()},
        "keys": {}, "questions": questions, "folder": "", "created": now(), "updated": now()})
    db.update("exams", exam_id, {"folder": str(exam_id)})
    db.log_activity("exam_created", name, exam_id)
    return exam_id


def duplicate_exam(db: Database, exam_id: int, new_name: str) -> int:
    ex = db.exam(exam_id)
    new_id = db.insert("exams", {
        "name": new_name, "subject": ex.get("subject") or "", "class_id": ex.get("class_id"),
        "layout_id": ex.get("layout_id"), "exam_date": date.today().isoformat(), "settings": ex.get("settings") or {},
        "keys": ex.get("keys") or {}, "questions": ex.get("questions") or [], "folder": "",
        "created": now(), "updated": now()})
    db.update("exams", new_id, {"folder": str(new_id)})
    db.log_activity("exam_duplicated", tr("Copied from “{n}”", n=ex["name"]), new_id)
    return new_id


def delete_exam(db: Database, data_dir: Path, exam_id: int) -> None:
    ex = db.exam(exam_id)
    if not ex:
        return
    folder = Path(data_dir) / "Exams" / (ex.get("folder") or str(exam_id))
    db.delete("exams", exam_id)
    db.log_activity("exam_deleted", ex["name"], None)
    shutil.rmtree(folder, ignore_errors=True)


DEMO_NAMES = [
    "Ahmad Al-Sayed", "Sara Khalil", "Omar Haddad", "Lina Nasser", "Yousef Mansour", "Maryam Saleh",
    "Khaled Odeh", "Noor Hamdan", "Ali Rahman", "Huda Faris", "Zaid Qasem", "Rania Aziz", "Hassan Jaber",
    "Dana Yassin", "Tariq Amin", "Layla Hussein", "Fadi Karam", "Reem Darwish", "Samir Najjar", "Aya Mahmoud",
    "Emily Carter", "James Wilson", "Sofia Garcia", "Liam Brown", "Mia Johnson",
]


def build_demo(db: Database, data_dir: Path, progress=None) -> tuple[int, list]:
    """Create a demo class + exam and synthetic filled scans. Returns (exam_id, image files)."""
    from .demo import fill_sheet, qimage_to_gray, scanner_distort, student_answers
    from .engine.layout import SheetSpec, build_geometry
    from .engine.loader import write_image
    from .engine.render import render_image
    from .layouts import create_designed

    rng = random.Random(2026)
    spec = SheetSpec(title=tr("Science Midterm"), institution=SETTINGS["institution"] or tr("Demo School"),
                     num_questions=30, num_choices=4, id_digits=6, versions=0)
    layout_id = create_designed(db, data_dir, tr("Demo · 30 questions (A–D)"), spec)
    class_id = db.insert("classes", {"name": tr("Demo class 9-A"), "grade": "9", "year": str(date.today().year),
                                     "notes": tr("Created by the demo"), "created": now()})
    codes = rng.sample(range(100000, 999999), len(DEMO_NAMES))
    students = [{"code": str(c), "name": n, "section": "A"} for c, n in zip(codes, DEMO_NAMES)]
    db.replace_students(class_id, students)
    exam_id = create_exam(db, tr("Science Midterm (demo)"), layout_id, class_id, tr("Science"))
    categories = [tr("Biology"), tr("Chemistry"), tr("Physics")]
    ex = db.exam(exam_id)
    qs = ex["questions"]
    for i, q in enumerate(qs):
        q["category"] = categories[i // 10]
    db.update("exams", exam_id, {"questions": qs})

    g = build_geometry(spec)
    dpi = 200
    base = qimage_to_gray(render_image(g, dpi=dpi))
    key = [rng.choice("ABCD") for _ in range(spec.num_questions)]
    out_dir = Path(tempfile.mkdtemp(prefix="omrstudio-demo-"))
    files = []
    key_img = fill_sheet(base, g, dpi, {f"q{i + 1}": k for i, k in enumerate(key)}, "000000", "", rng, erasures=0)
    p = out_dir / "00-answer-key.jpg"
    write_image(p, scanner_distort(key_img, rng, 0.6), 90)
    files.append(str(p))
    for idx, st in enumerate(students):
        if progress:
            progress(idx + 1, len(students))
        ability = rng.uniform(0.35, 0.97)
        ans = student_answers(key, 4, ability, rng, blank_rate=0.02, multi_rate=0.004 if idx % 5 else 0.03)
        code = st["code"] if idx not in (6, 17) else st["code"][:-1] + "0"  # two mis-bubbled IDs to review
        img = fill_sheet(base, g, dpi, ans, code, "", rng, erasures=0.015, light_marks=0.003)
        scan = scanner_distort(img, rng, 1.0, upside_down=rng.random() < 0.1)
        p = out_dir / f"{idx + 1:02d}-scan.jpg"
        write_image(p, scan, 88)
        files.append(str(p))
    db.update("exams", exam_id, {"keys": {}})
    db.log_activity("demo_created", tr("Demo exam with {n} sheets", n=len(files)), exam_id)
    return exam_id, files
