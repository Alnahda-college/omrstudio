"""Answer-sheet layout library: designed sheets, imported OMRChecker templates, custom forms."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .db import Database, now
from .engine.layout import SheetSpec, build_geometry, build_info, build_template

PRESETS = [
    ("Quiz · 20 questions (A–D)", dict(title="Quiz", num_questions=20, num_choices=4, id_digits=6)),
    ("Exam · 50 questions (A–E)", dict(title="Exam", num_questions=50, num_choices=5, id_digits=8)),
    ("Exam · 100 questions (A–E)", dict(title="Exam", num_questions=100, num_choices=5, id_digits=8)),
    ("Exam · 60 questions, 4 versions", dict(title="Exam", num_questions=60, num_choices=4, id_digits=8, versions=4)),
    ("True / False · 40 questions", dict(title="True / False", num_questions=40, choice_style="tf", id_digits=6)),
    ("اختبار · 40 سؤالًا (أ–د)", dict(title="ورقة الإجابة", num_questions=40, num_choices=4, choice_style="arabic",
                                     id_digits=6, language="ar", rtl=True)),
]


def layouts_dir(data_dir: Path) -> Path:
    d = Path(data_dir) / "Layouts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def layout_folder(data_dir: Path, layout: dict) -> Path:
    folder = layout.get("folder") or str(layout["id"])
    p = Path(folder)
    return p if p.is_absolute() else layouts_dir(data_dir) / folder


def _write_designed(folder: Path, spec: SheetSpec) -> dict:
    g = build_geometry(spec)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "template.json").write_text(json.dumps(build_template(g), indent=1), encoding="utf-8")
    info = build_info(g)
    (folder / "info.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
    render_preview(folder, g)
    return info


def render_preview(folder: Path, g) -> None:
    try:
        from .engine.render import render_image

        img = render_image(g, dpi=60, grayscale=False)
        img.save(str(folder / "preview.png"))
    except Exception:
        pass


def create_designed(db: Database, data_dir: Path, name: str, spec: SheetSpec) -> int:
    lid = db.insert("layouts", {"name": name, "kind": "designed", "spec": spec.to_dict(), "info": {},
                                "folder": "", "created": now(), "updated": now()})
    folder = layouts_dir(data_dir) / str(lid)
    info = _write_designed(folder, spec)
    db.update("layouts", lid, {"info": info, "folder": str(lid)})
    return lid


def update_designed(db: Database, data_dir: Path, layout_id: int, name: str, spec: SheetSpec) -> None:
    layout = db.layout(layout_id)
    folder = layout_folder(data_dir, layout)
    info = _write_designed(folder, spec)
    db.update("layouts", layout_id, {"name": name, "spec": spec.to_dict(), "info": info, "updated": now()})


def layout_in_use(db: Database, layout_id: int) -> int:
    r = db.one("SELECT COUNT(*) AS n FROM sheets s JOIN exams e ON e.id = s.exam_id WHERE e.layout_id = ?",
               (layout_id,))
    return int(r["n"]) if r else 0


def duplicate(db: Database, data_dir: Path, layout_id: int, new_name: str) -> int:
    src = db.layout(layout_id)
    lid = db.insert("layouts", {"name": new_name, "kind": src["kind"], "spec": src["spec"] or {},
                                "info": src["info"] or {}, "folder": "", "created": now(), "updated": now()})
    shutil.copytree(layout_folder(data_dir, src), layouts_dir(data_dir) / str(lid), dirs_exist_ok=True)
    db.update("layouts", lid, {"folder": str(lid)})
    return lid


def import_omrchecker(db: Database, data_dir: Path, src_folder: Path, name: str, info_extra: dict) -> int:
    """Copy an OMRChecker template folder (template.json + config.json + marker/reference images)."""
    src_folder = Path(src_folder)
    if not (src_folder / "template.json").exists():
        raise FileNotFoundError("The selected folder has no template.json")
    lid = db.insert("layouts", {"name": name, "kind": "omrchecker", "spec": {}, "info": {},
                                "folder": "", "created": now(), "updated": now()})
    dst = layouts_dir(data_dir) / str(lid)
    dst.mkdir(parents=True, exist_ok=True)
    for f in src_folder.iterdir():
        if f.is_file() and f.suffix.lower() in (".json", ".jpg", ".jpeg", ".png", ".csv"):
            shutil.copy2(f, dst / f.name)
    info = validate_imported(dst, info_extra)
    db.update("layouts", lid, {"info": info, "folder": str(lid)})
    return lid


def validate_imported(folder: Path, info_extra: dict) -> dict:
    """Load the template once (raises a readable error if invalid) and describe it."""
    from .engine.pipeline import LayoutRuntime

    info = {"kind": "omrchecker", "aligner": info_extra.get("aligner", "template"), "bubble_inset": 0.0,
            "page_check": False, **info_extra}
    rt = LayoutRuntime(folder, info)
    info["questions"] = info_extra.get("questions") or rt.questions
    info["page_px"] = [rt.page_w, rt.page_h]
    values = set()
    for q in info["questions"]:
        for (_x, _y, _w, _h, v) in rt.bubbles.get(q, []):
            values.add(v)
    letters = [v for v in "ABCDEFGH" if v in values]
    info["choice_values"] = letters or sorted(values)
    info["choice_labels"] = list(info["choice_values"])
    vf = info.get("version_field")
    if vf and vf in rt.bubbles:
        info["version_values"] = [b[4] for b in rt.bubbles[vf]]
        info["version_labels"] = list(info["version_values"])
    (folder / "info.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
    return info


def template_labels(folder: Path) -> tuple[list, list]:
    """(field labels, custom labels) of a template folder, for the import dialog."""
    from .engine.omr_bridge import load_template

    t = load_template(folder)
    fields = []
    for block in t.field_blocks:
        fields.extend(block.parsed_field_labels)
    return fields, list(t.custom_labels.keys())


def ensure_presets(db: Database, data_dir: Path) -> None:
    if db.one("SELECT id FROM layouts LIMIT 1"):
        return
    for name, kw in PRESETS:
        try:
            create_designed(db, data_dir, name, SheetSpec(**kw))
        except Exception:
            pass
