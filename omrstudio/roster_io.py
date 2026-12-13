"""Read class lists from Excel / CSV / pasted text and guess which column is which."""
from __future__ import annotations

import csv
import io
from pathlib import Path

GUESS = {
    "code": ["student id", "studentid", "id", "code", "number", "no", "roll", "student number", "رقم", "الرقم",
             "رقم الطالب", "الرقم الأكاديمي", "رقم الجلوس"],
    "name": ["name", "student", "full name", "student name", "الاسم", "اسم الطالب", "الطالب"],
    "section": ["section", "class", "group", "homeroom", "الشعبة", "الصف", "الفصل"],
    "email": ["email", "e-mail", "mail", "البريد", "البريد الإلكتروني"],
}


def read_table(path: str | Path) -> list[list[str]]:
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(str(path), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = [["" if c is None else (str(int(c)) if isinstance(c, float) and c.is_integer() else str(c)).strip()
                 for c in row] for row in ws.iter_rows(values_only=True)]
        wb.close()
        return [r for r in rows if any(r)]
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1256", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return parse_text(text)


def parse_text(text: str) -> list[list[str]]:
    text = text.strip("﻿\n\r ")
    if not text:
        return []
    sample = text[:4000]
    delim = "\t" if "\t" in sample else (";" if sample.count(";") > sample.count(",") else ",")
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    return [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]


def guess_mapping(rows: list[list[str]]) -> tuple[dict, bool]:
    """Returns ({field: column index}, has_header)."""
    if not rows:
        return {}, False
    header = [h.strip().lower() for h in rows[0]]
    mapping = {}
    for field, names in GUESS.items():
        for i, h in enumerate(header):
            if h in names or any(h.startswith(n) for n in names if len(n) > 3):
                if i not in mapping.values():
                    mapping[field] = i
                    break
    has_header = bool(mapping)
    if not has_header:  # guess from content: digits column = code, longest text column = name
        first = rows[0]
        for i, c in enumerate(first):
            if c.replace(" ", "").isdigit() and "code" not in mapping:
                mapping["code"] = i
            elif not c.replace(" ", "").isdigit() and "name" not in mapping and "@" not in c:
                mapping["name"] = i
            elif "@" in c and "email" not in mapping:
                mapping["email"] = i
    return mapping, has_header


def rows_to_students(rows: list[list[str]], mapping: dict, has_header: bool) -> list[dict]:
    out = []
    for r in rows[1:] if has_header else rows:
        def col(f):
            i = mapping.get(f)
            return r[i].strip() if i is not None and i < len(r) else ""

        st = {"code": col("code"), "name": col("name"), "section": col("section"), "email": col("email")}
        if st["code"] or st["name"]:
            out.append(st)
    return out
