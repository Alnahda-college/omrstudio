"""Carry your answer-sheet layouts and settings from one computer to another (through git).

    python tools/seed.py export            # laptop: refresh the seed/ folder from this computer
    python tools/seed.py import            # college PC: add the layouts + settings from seed/
    python tools/seed.py import --dry-run  # show what would happen, change nothing

What travels:   the custom answer-sheet layouts (template, form image, ...) and your preferences.
What never does: exams, scanned sheets, results, exports, backups, the class/student lists, and the
                 settings that belong to one machine (scanner, window position, folders, last exam).

`import` only ADDS: a layout whose name already exists is skipped, a settings file that already
exists is kept (use --settings to replace it). Close OMR Studio before importing.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SEED = ROOT / "seed"
# Settings that describe one machine or one person, not "how I like the program to behave".
MACHINE_ONLY = {"scanner_id", "window_geometry", "recent_exam", "data_dir", "watch_folder",
                "watch_folder_enabled", "report_logo", "user_name"}
LAYOUT_COLS = ("name", "kind", "spec", "info", "archived")
SKIP_FILES = {"form.png.bak"}


def _data_dir() -> Path:
    from omrstudio.settings import SETTINGS

    return SETTINGS.data_dir()


def export() -> None:
    from omrstudio.paths import config_dir

    data = _data_dir()
    # read-only snapshot, so a running OMR Studio is never disturbed
    src = sqlite3.connect(f"file:{(data / 'omrstudio.db').as_posix()}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    rows = src.execute("SELECT * FROM layouts WHERE kind != 'designed' AND COALESCE(archived,0)=0 "
                       "ORDER BY id").fetchall()
    if SEED.exists():
        shutil.rmtree(SEED)
    (SEED / "layouts").mkdir(parents=True)
    out = []
    for r in rows:
        folder = data / "Layouts" / (r["folder"] or str(r["id"]))
        key = f"layout_{r['id']}"
        dst = SEED / "layouts" / key
        dst.mkdir()
        for f in folder.iterdir():
            if f.is_file() and f.name not in SKIP_FILES:
                shutil.copy2(f, dst / f.name)
        entry = {c: r[c] for c in LAYOUT_COLS}
        entry["spec"] = json.loads(r["spec"]) if r["spec"] else {}
        entry["info"] = json.loads(r["info"]) if r["info"] else {}
        entry["dir"] = key
        out.append(entry)
        print(f"  layout {r['id']:>2}  {r['name']}")
    (SEED / "layouts.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    sf = config_dir() / "settings.json"
    if sf.exists():
        s = json.loads(sf.read_text(encoding="utf-8-sig"))
        s = {k: v for k, v in s.items() if k not in MACHINE_ONLY}
        (SEED / "settings.json").write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"  settings: {len(s)} portable values (left out: {', '.join(sorted(MACHINE_ONLY))})")
    print(f"Seed written to {SEED}")


def do_import(dry: bool, replace_settings: bool) -> None:
    from omrstudio.db import Database, now
    from omrstudio.layouts import ensure_presets, layouts_dir
    from omrstudio.paths import config_dir

    manifest = SEED / "layouts.json"
    if not manifest.exists():
        sys.exit("No seed/ folder here - run this from a fresh clone of the repository.")
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    data = _data_dir()
    dbfile = data / "omrstudio.db"
    print(f"Data folder: {data}" + ("" if dbfile.exists() else "  (new - will be created)"))

    sf = config_dir() / "settings.json"
    seed_settings = SEED / "settings.json"
    if seed_settings.exists():
        if sf.exists() and not replace_settings:
            print("  settings: this computer already has its own - kept (use --settings to replace)")
        else:
            print("  settings: " + ("would copy" if dry else "copied") + " the saved preferences")
            if not dry:
                if sf.exists():
                    shutil.copy2(sf, sf.with_name("settings.before-seed.json"))
                s = json.loads(seed_settings.read_text(encoding="utf-8"))
                keep = {}
                if sf.exists():  # keep this machine's own values for the machine-only keys
                    old = json.loads(sf.read_text(encoding="utf-8-sig"))
                    keep = {k: v for k, v in old.items() if k in MACHINE_ONLY}
                sf.write_text(json.dumps({**s, **keep}, indent=2, ensure_ascii=False), encoding="utf-8")

    if dry and not dbfile.exists():
        for e in entries:
            print(f"  layout: would add  {e['name']}")
        return
    # The built-in sheets are drawn with Qt, which needs an application object (offscreen is enough).
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    _app = QGuiApplication.instance() or QGuiApplication([])
    db = Database(dbfile)
    fresh = not db.one("SELECT id FROM layouts LIMIT 1")
    ensure_presets(db, data)  # the six built-in sheets first, so ids line up with the laptop's
    built = db.one("SELECT COUNT(*) AS n FROM layouts WHERE kind = 'designed'")["n"]
    if fresh and built < 6:
        sys.exit(f"Only {built} of the 6 built-in sheets could be created - nothing imported. "
                 "Delete the new Documents\\OMR Studio folder and try again.")
    have = {r["name"] for r in db.q("SELECT name FROM layouts")}
    added = 0
    for e in entries:
        if e["name"] in have:
            print(f"  layout: already there, skipped  {e['name']}")
            continue
        if dry:
            print(f"  layout: would add  {e['name']}")
            continue
        lid = db.insert("layouts", {"name": e["name"], "kind": e["kind"], "spec": e["spec"], "info": e["info"],
                                    "folder": "", "created": now(), "updated": now(),
                                    "archived": e.get("archived") or 0})
        dst = layouts_dir(data) / str(lid)
        shutil.copytree(SEED / "layouts" / e["dir"], dst, dirs_exist_ok=True)
        db.update("layouts", lid, {"folder": str(lid)})
        db.log_activity("layout_imported", f"{e['name']} (from seed)")
        print(f"  layout: added  {e['name']}")
        added += 1
    db.conn.close()
    print(f"Done - {added} layout(s) added." if not dry else "Dry run - nothing was changed.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["export", "import"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--settings", action="store_true", help="import: replace this computer's settings too")
    a = ap.parse_args()
    export() if a.action == "export" else do_import(a.dry_run, a.settings)
