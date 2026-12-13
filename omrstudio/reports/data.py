"""Tabular views of an exam shared by the results grid, exports and reports."""
from __future__ import annotations

from dataclasses import dataclass

from ..grading import BLANK, BONUS, CORRECT, DROPPED, MULTI, NOKEY, PARTIAL, WRONG
from ..i18n import tr


@dataclass
class Col:
    key: str
    title: str
    kind: str = "text"  # text | num | pct | q | cat
    frozen: bool = False
    index: int = -1  # question index / category name for q/cat


def result_columns(s, include_questions: bool = True) -> list:
    cols = [Col("seq", "#", "num", True), Col("code", tr("Student ID"), "text", True),
            Col("name", tr("Name"), "text", True)]
    if s.roster and any(st.get("section") for st in s.roster.values()):
        cols.append(Col("section", tr("Section")))
    if s.scoring.use_versions and s.version_values():
        cols.append(Col("version", tr("Version")))
    cols += [Col("score", tr("Score"), "num"), Col("possible", tr("Out of"), "num"), Col("percent", "%", "pct"),
             Col("grade", tr("Grade")), Col("result", tr("Result")), Col("correct", tr("Correct"), "num"),
             Col("wrong", tr("Wrong"), "num"), Col("blank", tr("Blank"), "num"), Col("status", tr("Status"))]
    cats = sorted({q.category for q in s.questions if q.category})
    for c in cats:
        cols.append(Col(f"cat:{c}", f"{c} %", "cat", index=c))
    if include_questions:
        for i, q in s.scoped_questions():  # questions left empty in the key are skipped (exam setting)
            cols.append(Col(f"q:{i}", f"Q{i + 1}", "q", index=i))
    return cols


def ranked(s) -> dict:
    """{sheet_id: rank} (1 = best, ties share a rank)."""
    graded = sorted(s.graded_sheets(), key=lambda sh: -s.grades[sh["id"]].score)
    ranks, last, last_rank = {}, None, 0
    for i, sh in enumerate(graded):
        sc = s.grades[sh["id"]].score
        if sc != last:
            last_rank, last = i + 1, sc
        ranks[sh["id"]] = last_rank
    return ranks


def sheet_status(s, sh) -> str:
    if sh["status"] == "error":
        return tr("Not readable")
    if s.needs_review(sh):
        return tr("Needs review")
    if sh.get("reviewed"):
        return tr("Reviewed")
    return tr("OK")


_SAVED = object()


def cell_value(s, sh, col: Col, mode: str = "answers", grade=_SAVED):
    """Python value for exports (numbers stay numbers). ``sh``/``grade`` may be a preview with unsaved edits."""
    g = s.grades.get(sh["id"]) if grade is _SAVED else grade
    k = col.key
    if k == "seq":
        return sh["seq"]
    if k == "code":
        return sh.get("student_code") or ""
    if k == "name":
        return s.student_name(sh)
    if k == "section":
        st = s.student_for(sh.get("student_code"))
        return (st or {}).get("section", "")
    if k == "version":
        return s.version_label(sh.get("version") or "")
    if k == "status":
        return sheet_status(s, sh)
    if g is None:
        return None
    if k == "score":
        return g.score
    if k == "possible":
        return g.possible
    if k == "percent":
        return round(g.percent, 2)
    if k == "grade":
        return g.grade
    if k == "result":
        return tr("Pass") if g.passed else tr("Fail")
    if k == "correct":
        return g.correct
    if k == "wrong":
        return g.wrong + g.multi
    if k == "blank":
        return g.blank
    if col.kind == "cat":
        e, p = g.categories.get(col.index, (0, 0))
        return round(100 * e / p, 1) if p else None
    if col.kind == "q":
        it = g.items[col.index]
        if mode == "marks":
            return {CORRECT: "✓", WRONG: "✗", MULTI: "✗", BLANK: "–", BONUS: "★", PARTIAL: "½"}.get(it.status, "")
        if mode == "points":
            return it.earned if it.status not in (NOKEY, DROPPED) else None
        return s.display_answer(it.answer) if it.answer else ""
    return None


def item_status(s, sh, qi: int) -> str | None:
    g = s.grades.get(sh["id"])
    if g is None:
        return None
    return g.items[qi].status
