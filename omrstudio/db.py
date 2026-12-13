"""SQLite storage: layouts, classes/students, exams, sheets, change tracking and the activity log."""
from __future__ import annotations

import getpass
import json
import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS layouts(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, spec TEXT, info TEXT,
    folder TEXT, created TEXT, updated TEXT, archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS classes(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, grade TEXT, year TEXT, notes TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS students(
    id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    code TEXT, name TEXT, section TEXT, email TEXT, extra TEXT);
CREATE INDEX IF NOT EXISTS ix_students_class ON students(class_id);
CREATE TABLE IF NOT EXISTS exams(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, subject TEXT, class_id INTEGER, layout_id INTEGER,
    exam_date TEXT, settings TEXT, keys TEXT, questions TEXT, folder TEXT, created TEXT, updated TEXT,
    archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sheets(
    id INTEGER PRIMARY KEY, exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    seq INTEGER, batch TEXT, source TEXT, page INTEGER, image TEXT, aligned TEXT, status TEXT,
    error TEXT, is_key INTEGER DEFAULT 0, student_code TEXT, version TEXT, answers TEXT,
    read_data TEXT, manual TEXT, reviewed INTEGER DEFAULT 0, corners TEXT, created TEXT, updated TEXT);
CREATE INDEX IF NOT EXISTS ix_sheets_exam ON sheets(exam_id);
CREATE TABLE IF NOT EXISTS changes(
    id INTEGER PRIMARY KEY, exam_id INTEGER, sheet_id INTEGER, field TEXT, old TEXT, new TEXT,
    user TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_changes_sheet ON changes(sheet_id);
CREATE TABLE IF NOT EXISTS activity(
    id INTEGER PRIMARY KEY, at TEXT, user TEXT, action TEXT, exam_id INTEGER, details TEXT);
CREATE INDEX IF NOT EXISTS ix_activity_at ON activity(at);
"""

JSON_COLS = {"spec", "info", "settings", "keys", "questions", "answers", "read_data", "manual", "corners", "extra"}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def current_user() -> str:
    from .settings import SETTINGS

    name = (SETTINGS.get("user_name") or "").strip()
    if name:
        return name
    try:
        return getpass.getuser()
    except Exception:
        return "user"


def _decode(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    for k in JSON_COLS & d.keys():
        v = d[k]
        if isinstance(v, str) and v:
            try:
                d[k] = json.loads(v)
            except ValueError:
                pass
        elif v is None:
            d[k] = None
    return d


def _enc(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":")) if isinstance(v, (dict, list)) else v


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema', ?)", (str(SCHEMA_VERSION),))
        self.conn.commit()

    # -- generic helpers --------------------------------------------------
    def q(self, sql: str, args=()) -> list[dict]:
        return [_decode(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        return _decode(self.conn.execute(sql, args).fetchone())

    def insert(self, table: str, values: dict) -> int:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cur = self.conn.execute(f"INSERT INTO {table}({cols}) VALUES({marks})", [_enc(v) for v in values.values()])
        self.conn.commit()
        return int(cur.lastrowid)

    def update(self, table: str, row_id: int, values: dict, commit: bool = True):
        if not values:
            return
        sets = ", ".join(f"{k} = ?" for k in values)
        self.conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", [_enc(v) for v in values.values()] + [row_id])
        if commit:
            self.conn.commit()

    def delete(self, table: str, row_id: int):
        self.conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
        self.conn.commit()

    def commit(self):
        self.conn.commit()

    # -- activity / change tracking -------------------------------------
    def log_activity(self, action: str, details: str = "", exam_id: int | None = None):
        try:
            self.conn.execute("INSERT INTO activity(at, user, action, exam_id, details) VALUES(?,?,?,?,?)",
                              (now(), current_user(), action, exam_id, details))
            self.conn.commit()
        except Exception:
            log.exception("activity log failed")

    def log_change(self, exam_id: int, sheet_id: int, field: str, old: str, new: str, commit: bool = True):
        self.conn.execute("INSERT INTO changes(exam_id, sheet_id, field, old, new, user, at) VALUES(?,?,?,?,?,?,?)",
                          (exam_id, sheet_id, field, old, new, current_user(), now()))
        if commit:
            self.conn.commit()

    # -- layouts ------------------------------------------------------------
    def layouts(self, include_archived: bool = False) -> list[dict]:
        sql = "SELECT * FROM layouts" + ("" if include_archived else " WHERE archived = 0") + " ORDER BY updated DESC"
        return self.q(sql)

    def layout(self, layout_id: int) -> dict | None:
        return self.one("SELECT * FROM layouts WHERE id = ?", (layout_id,))

    # -- classes & students -------------------------------------------------
    def classes(self) -> list[dict]:
        return self.q("SELECT c.*, (SELECT COUNT(*) FROM students s WHERE s.class_id = c.id) AS n_students "
                      "FROM classes c ORDER BY c.name COLLATE NOCASE")

    def students(self, class_id: int) -> list[dict]:
        return self.q("SELECT * FROM students WHERE class_id = ? ORDER BY name COLLATE NOCASE", (class_id,))

    def replace_students(self, class_id: int, rows: list[dict]):
        with self.conn:
            self.conn.execute("DELETE FROM students WHERE class_id = ?", (class_id,))
            self.conn.executemany(
                "INSERT INTO students(class_id, code, name, section, email, extra) VALUES(?,?,?,?,?,?)",
                [(class_id, r.get("code", ""), r.get("name", ""), r.get("section", ""), r.get("email", ""),
                  _enc(r.get("extra") or {})) for r in rows])

    # -- exams ----------------------------------------------------------------
    def exams(self, include_archived: bool = False) -> list[dict]:
        where = "" if include_archived else "WHERE e.archived = 0"
        return self.q(
            "SELECT e.*, c.name AS class_name, l.name AS layout_name, "
            "(SELECT COUNT(*) FROM sheets s WHERE s.exam_id = e.id AND s.is_key = 0) AS n_sheets "
            f"FROM exams e LEFT JOIN classes c ON c.id = e.class_id LEFT JOIN layouts l ON l.id = e.layout_id "
            f"{where} ORDER BY e.updated DESC")

    def exam(self, exam_id: int) -> dict | None:
        return self.one("SELECT * FROM exams WHERE id = ?", (exam_id,))

    def touch_exam(self, exam_id: int):
        self.conn.execute("UPDATE exams SET updated = ? WHERE id = ?", (now(), exam_id))
        self.conn.commit()

    # -- sheets -----------------------------------------------------------------
    def sheets(self, exam_id: int) -> list[dict]:
        return self.q("SELECT * FROM sheets WHERE exam_id = ? ORDER BY seq, id", (exam_id,))

    def next_seq(self, exam_id: int) -> int:
        r = self.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM sheets WHERE exam_id = ?", (exam_id,)).fetchone()
        return int(r[0]) + 1

    def changes_for_exam(self, exam_id: int) -> list[dict]:
        return self.q("SELECT * FROM changes WHERE exam_id = ? ORDER BY at", (exam_id,))

    def activity(self, limit: int = 2000, exam_id: int | None = None) -> list[dict]:
        if exam_id:
            return self.q("SELECT a.*, e.name AS exam_name FROM activity a LEFT JOIN exams e ON e.id = a.exam_id "
                          "WHERE a.exam_id = ? ORDER BY a.id DESC LIMIT ?", (exam_id, limit))
        return self.q("SELECT a.*, e.name AS exam_name FROM activity a LEFT JOIN exams e ON e.id = a.exam_id "
                      "ORDER BY a.id DESC LIMIT ?", (limit,))

    # -- backups ------------------------------------------------------------
    def backup(self, folder: Path, keep: int = 10) -> Path | None:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"omrstudio-{datetime.now():%Y%m%d-%H%M%S}.db"
        try:
            dst = sqlite3.connect(str(target))
            with dst:
                self.conn.backup(dst)
            dst.close()
        except Exception:
            log.exception("backup failed")
            return None
        olds = sorted(folder.glob("omrstudio-*.db"))
        for old in olds[:-max(1, keep)]:
            try:
                old.unlink()
            except OSError:
                pass
        return target

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


def copy_tree(src: Path, dst: Path):
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
