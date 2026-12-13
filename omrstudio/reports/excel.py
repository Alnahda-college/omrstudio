"""Excel workbook and CSV exports."""
from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from ..grading import BLANK, CORRECT, MULTI, PARTIAL, WRONG
from ..i18n import is_rtl, tr
from ..paths import safe_filename
from ..settings import SETTINGS
from ..stats import category_summary, item_analysis, test_summary
from .data import cell_value, result_columns

FILL = {CORRECT: "E2F5EA", WRONG: "FCE7E7", MULTI: "FFF2D6", PARTIAL: "FFF2D6", BLANK: "EDE7FE"}  # blank = violet tint


def default_export_path(s, ext: str, kind: str = "results") -> Path:
    folder = Path(SETTINGS.data_dir()) / "Exports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{safe_filename(s.name)} - {tr(kind)} {date.today().isoformat()}.{ext}"


def export_csv(s, path, gradebook: bool = False) -> int:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if gradebook:
            w.writerow([tr("Student ID"), tr("Name"), tr("Score"), tr("Out of"), tr("Percent"), tr("Grade")])
            n = 0
            for sh in s.graded_sheets():
                g = s.grades[sh["id"]]
                w.writerow([sh.get("student_code") or "", s.student_name(sh), g.score, g.possible, round(g.percent, 2),
                            g.grade])
                n += 1
            return n
        cols = result_columns(s)
        w.writerow([c.title for c in cols])
        rows = [sh for sh in s.sheets if not sh["is_key"]]
        for sh in rows:
            w.writerow(["" if (v := cell_value(s, sh, c)) is None else v for c in cols])
        return len(rows)


def export_workbook(s, path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="1F3A68")
    head_font = Font(bold=True, color="FFFFFF")
    thin = Side(style="thin", color="DDE2EA")
    border = Border(bottom=thin)
    center = Alignment(horizontal="center", vertical="center")

    def sheet(title):
        ws = wb.create_sheet(title[:31])
        ws.sheet_view.rightToLeft = is_rtl()
        return ws

    def write_header(ws, row, headers):
        for c, h in enumerate(headers, 1):
            cell = ws.cell(row=row, column=c, value=h)
            cell.fill, cell.font, cell.alignment = head_fill, head_font, center

    def title_rows(ws, title):
        ws.cell(row=1, column=1, value=f"{s.name} — {title}").font = Font(bold=True, size=14)
        meta = " · ".join(x for x in [SETTINGS["institution"], s.class_name, s.exam.get("exam_date")] if x)
        ws.cell(row=2, column=1, value=meta).font = Font(color="6B7385")

    # Results
    ws = wb.active
    ws.title = tr("Results")[:31]
    ws.sheet_view.rightToLeft = is_rtl()
    title_rows(ws, tr("Results"))
    cols = result_columns(s)
    write_header(ws, 4, [c.title for c in cols])
    sheets = [sh for sh in s.sheets if not sh["is_key"]]
    for r, sh in enumerate(sheets, 5):
        g = s.grades.get(sh["id"])
        for c, col in enumerate(cols, 1):
            v = cell_value(s, sh, col)
            cell = ws.cell(row=r, column=c, value=v)
            cell.border = border
            if col.kind in ("q", "num", "pct", "cat") or col.key in ("grade", "result"):
                cell.alignment = center
            if col.kind == "q" and g:
                st = g.items[col.index].status
                if st in FILL:
                    cell.fill = PatternFill("solid", fgColor=FILL[st])
            if col.key in ("score", "percent", "grade"):
                cell.font = Font(bold=True)
            if col.key == "percent" and v is not None:
                cell.number_format = "0.0"
    n_frozen = sum(1 for c in cols if c.frozen)
    ws.freeze_panes = ws.cell(row=5, column=n_frozen + 1)
    ws.auto_filter.ref = f"A4:{get_column_letter(len(cols))}{max(4, len(sheets) + 4)}"
    for c, col in enumerate(cols, 1):
        ws.column_dimensions[get_column_letter(c)].width = {"name": 28, "code": 14, "status": 16}.get(
            col.key, 6 if col.kind == "q" else 11)
    # key row
    kr = len(sheets) + 6
    ws.cell(row=kr, column=n_frozen, value=tr("Answer key")).font = Font(bold=True)
    for v_i, v in enumerate(s.key_versions()):
        key = s.keys.get(v) or []
        ws.cell(row=kr + v_i, column=n_frozen, value=f"{tr('Key')} {s.version_label(v)}").font = Font(bold=True)
        for c, col in enumerate(cols, 1):
            if col.kind == "q":
                ws.cell(row=kr + v_i, column=c, value=s.display_answer(key[col.index]) if col.index < len(key) else "").alignment = center

    graded = [s.grades[sh["id"]] for sh in s.graded_sheets()]
    # Item analysis
    ws = sheet(tr("Item analysis"))
    title_rows(ws, tr("Item analysis"))
    choices = s.choice_values
    heads = ["#", tr("Key"), tr("Difficulty (P)"), tr("Discrimination (D)"), tr("Point-biserial")] + \
            [f"% {s.choice_labels.get(c, c)}" for c in choices] + [tr("% Blank"), tr("% Multi"), tr("Category"), tr("Flags")]
    write_header(ws, 4, heads)
    scope = s.scope_labels()
    rows_ia = [x for x in item_analysis(graded, s.questions, choices) if scope is None or x["label"] in scope]
    for r, x in enumerate(rows_ia, 5):
        if x["excluded"]:
            ws.cell(row=r, column=1, value=x["num"])
            ws.cell(row=r, column=2, value=tr("excluded"))
            continue
        n = x["n"] or 1
        vals = [x["num"], s.display_answer(x["key"]) if not x["versions_differ"] else tr("varies"), round(x["p"], 3),
                round(x["disc"], 3), round(x["rpb"], 3) if x["rpb"] is not None else None] + \
               [round(100 * x["dist"].get(c, 0) / n, 1) for c in choices] + \
               [round(100 * x["dist"]["blank"] / n, 1), round(100 * x["dist"]["multi"] / n, 1), x["category"],
                ", ".join(x["flags"])]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.alignment = center
            cell.border = border
        if x["disc"] < 0 or "miskey" in x["flags"]:
            ws.cell(row=r, column=len(vals)).fill = PatternFill("solid", fgColor=FILL[WRONG])
    for c in range(1, len(heads) + 1):
        ws.column_dimensions[get_column_letter(c)].width = 13
    ws.freeze_panes = "B5"

    # Statistics
    ws = sheet(tr("Statistics"))
    title_rows(ws, tr("Statistics"))
    if graded:
        ts = test_summary(graded, s.questions)
        rows = [(tr("Students graded"), ts["n"]), (tr("Questions scored"), ts["items"]), (tr("Points possible"), ts["possible"]),
                (tr("Average score"), round(ts["score"]["mean"], 3)), (tr("Average %"), round(ts["percent"]["mean"], 2)),
                (tr("Median %"), round(ts["percent"]["median"], 2)), (tr("Standard deviation"), round(ts["score"]["sd"], 3)),
                (tr("Highest"), ts["score"]["max"]), (tr("Lowest"), ts["score"]["min"]),
                (tr("Reliability (KR-20)"), round(ts["reliability"], 3) if ts["reliability"] is not None else None),
                (tr("Standard error of measurement"), round(ts["sem"], 3) if ts["sem"] is not None else None),
                (tr("Pass rate %"), round(ts["pass_rate"], 1))]
        write_header(ws, 4, [tr("Statistic"), tr("Value")])
        for r, (a, b) in enumerate(rows, 5):
            ws.cell(row=r, column=1, value=a)
            ws.cell(row=r, column=2, value=b)
        cats = category_summary(graded)
        if cats:
            r0 = len(rows) + 7
            write_header(ws, r0, [tr("Objective"), tr("Class average %"), tr("Lowest %"), tr("Highest %")])
            for r, c in enumerate(cats, r0 + 1):
                for col, v in enumerate([c["category"], round(c["mean_percent"], 1), round(c["min"], 1), round(c["max"], 1)], 1):
                    ws.cell(row=r, column=col, value=v)
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 16

    # Raw responses
    ws = sheet(tr("Responses"))
    scoped = s.scoped_questions()
    write_header(ws, 1, ["#", tr("Source file"), tr("Student ID"), tr("Version")] + [f"Q{i + 1}" for i, _ in scoped])
    for r, sh in enumerate(s.sheets, 2):
        vals = [sh["seq"], sh.get("source"), sh.get("student_code"), sh.get("version")] + \
               [sh["answers"].get(q.label, "") for _, q in scoped]
        for c, v in enumerate(vals, 1):
            ws.cell(row=r, column=c, value=v)

    # Change log
    ws = sheet(tr("Change log"))
    write_header(ws, 1, [tr("When"), tr("User"), "#", tr("Student"), tr("Field"), tr("From"), tr("To")])
    r = 2
    for c in s.db.changes_for_exam(s.exam_id):
        sh = s.by_id.get(c["sheet_id"])
        if not sh:
            continue
        for col, v in enumerate([c["at"], c["user"], sh["seq"], s.display_name(sh), c["field"], c["old"], c["new"]], 1):
            ws.cell(row=r, column=col, value=v)
        r += 1
    for col in "ABCDEFG":
        ws.column_dimensions[col].width = 18
    wb.save(str(path))
