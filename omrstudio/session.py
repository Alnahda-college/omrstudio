"""ExamSession: the live model of one exam shared by every screen.

Holds the exam's layout, answer keys, question settings, sheets, roster and
computed grades; every mutation is persisted, change-tracked and announced via
Qt signals so all views stay in sync.
"""
from __future__ import annotations

import copy
import logging
import re
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .db import Database, now
from .grading import VERSION_LETTERS, QuestionCfg, ScoringCfg, grade_sheet, key_for, keyed_labels
from .i18n import tr
from .layouts import layout_folder
from .settings import SETTINGS

log = logging.getLogger(__name__)

DEFAULT_KEY = "A"


@dataclass
class Issue:
    kind: str  # error | layout | id_* | version | multi | uncertain | blank
    label: str = ""
    text: str = ""
    severity: str = "warn"  # error | warn | blank (unanswered: shown in its own colour)


# most urgent first: the order of the problem list on the Review tab
ISSUE_ORDER = {"error": 0, "layout": 0, "id_blank": 1, "id_partial": 1, "id_multi": 1, "id_unknown": 2,
               "id_duplicate": 2, "version": 2, "multi": 3, "uncertain": 4, "blank": 5}


def layout_mismatch_issues(meta: dict | None) -> list:
    """Boxes printed a whole row/column away from where the answer sheet (layout) has them.

    The page itself was placed correctly, but one box of this printing sits elsewhere (e.g. a student-ID grid one
    row lower, which reads every digit one too high). Moving the page cannot fix that; the layout must match the
    printing, so the sheet is flagged (``engine.lattice._offgrid`` finds such boxes)."""
    where = {(0, 1): tr("one row lower"), (0, -1): tr("one row higher"),
             (1, 0): tr("one column further right"), (-1, 0): tr("one column further left")}
    out = []
    for box in (((meta or {}).get("lattice") or {}).get("offgrid") or []):
        w = where.get((box.get("cols"), box.get("rows")))
        if not w:
            continue
        if box.get("id"):
            out.append(Issue("layout", "_id", tr("The student-ID grid on this sheet sits {where} than in the answer "
                                                 "sheet (layout), so the ID is read wrong. Choose the answer sheet "
                                                 "that matches this printing.", where=w), "error"))
            continue
        first, last = str(box.get("first") or ""), str(box.get("last") or "")
        a = first[1:] if first[:1] in "qQ" and first[1:].isdigit() else first
        b = last[1:] if last[:1] in "qQ" and last[1:].isdigit() else last
        out.append(Issue("layout", first, tr("Questions {a}–{b} on this sheet sit {where} than in the answer sheet "
                                             "(layout), so they are read wrong. Choose the answer sheet that matches "
                                             "this printing.", a=a, b=b, where=w), "error"))
    return out


def norm_code(code) -> str:
    c = "".join(ch for ch in str(code or "") if ch.isalnum()).upper()
    s = c.lstrip("0")
    return s or ("0" if c else "")


def exam_folder(data_dir: Path, exam: dict) -> Path:
    f = Path(exam.get("folder") or str(exam["id"]))
    p = f if f.is_absolute() else Path(data_dir) / "Exams" / f
    (p / "pages").mkdir(parents=True, exist_ok=True)
    (p / "aligned").mkdir(parents=True, exist_ok=True)
    return p


class ExamSession(QObject):
    sheetsChanged = Signal()  # sheets added / removed / reloaded
    sheetUpdated = Signal(int)  # one sheet changed
    keyChanged = Signal()  # keys / questions / scoring changed
    examChanged = Signal()  # name, class, layout...

    def __init__(self, db: Database, data_dir: Path, exam_id: int):
        super().__init__()
        self.db, self.data_dir, self.exam_id = db, Path(data_dir), int(exam_id)
        self.grades: dict = {}
        self._scope_cache: dict = {}
        self.batch_version = ""  # version (model) given to the next scanned/imported sheets; "" = read / ask later
        self._runtime = None
        self._runtime_error = ""
        self.reload()
        self.purge_trash()  # scans of sheets deleted in an earlier run (their undo is long gone)

    # ------------------------------------------------------------------ load
    def reload(self):
        self.exam = self.db.exam(self.exam_id)
        if not self.exam:
            raise LookupError("Exam not found")
        self.layout = self.db.layout(self.exam["layout_id"]) if self.exam.get("layout_id") else None
        self.info = (self.layout or {}).get("info") or {}
        self.layout_dir = layout_folder(self.data_dir, self.layout) if self.layout else None
        self.folder = exam_folder(self.data_dir, self.exam)
        self._runtime = None
        self._choices = {}
        settings = self.exam.get("settings") or {}
        self.scoring = ScoringCfg.from_dict(settings.get("scoring"))
        self.keys = self.exam.get("keys") or {}
        self.questions = self._load_questions(self.exam.get("questions") or [])
        self.sheets = self.db.sheets(self.exam_id)
        self._normalise_sheets()
        self.load_roster()
        self.regrade()

    def _normalise_sheets(self):
        for s in self.sheets:
            s["answers"] = s.get("answers") or {}
            s["read_data"] = s.get("read_data") or {}
            s["manual"] = s.get("manual") or {}
        self.by_id = {s["id"]: s for s in self.sheets}
        self._dup = Counter(norm_code(s["student_code"]) for s in self.sheets
                            if not s["is_key"] and s["status"] == "ok" and s.get("student_code"))

    def _load_questions(self, stored: list) -> list:
        labels = self.info.get("questions") or []
        by_label = {q.get("label"): q for q in stored if isinstance(q, dict)}
        default_pts = float(SETTINGS.get("default_points") or 1)
        return [QuestionCfg.from_dict(by_label[lbl]) if lbl in by_label else QuestionCfg(lbl, default_pts)
                for lbl in labels]

    def load_roster(self):
        self.roster = {}
        self.class_name = ""
        cid = self.exam.get("class_id")
        if cid:
            c = self.db.one("SELECT name FROM classes WHERE id = ?", (cid,))
            self.class_name = c["name"] if c else ""
            for st in self.db.students(cid):
                if st.get("code"):
                    self.roster[norm_code(st["code"])] = st

    # ------------------------------------------------------------ layout info
    @property
    def name(self) -> str:
        return self.exam.get("name") or ""

    def runtime(self):
        """OMRChecker-backed layout runtime (bubble geometry) for overlays; None if broken."""
        if self._runtime is None and self.layout_dir:
            from .engine.pipeline import runtime_for

            try:
                self._runtime = runtime_for(self.layout_dir, self.info, self.layout.get("updated") or "")
                self._runtime_error = ""
            except Exception as e:
                self._runtime_error = str(e)
                log.exception("layout runtime failed")
        return self._runtime

    @property
    def choice_values(self) -> list:
        return list(self.info.get("choice_values") or list("ABCDE"))

    @property
    def choice_labels(self) -> dict:
        labels = self.info.get("choice_labels") or self.choice_values
        return dict(zip(self.choice_values, labels))

    def choices_for(self, label: str) -> list:
        """The bubble values a question really has (forms can mix A-D questions with A-L matching rows)."""
        if label not in self._choices:
            rt = self.runtime()
            vals = {b[4] for b in rt.bubbles.get(label, [])} if rt else set()
            ordered = [v for v in self.choice_values if v in vals]
            self._choices[label] = ordered or list(self.choice_values)
        return self._choices[label]

    def display_answer(self, value: str) -> str:
        lab = self.choice_labels
        return "".join(lab.get(ch, ch) for ch in (value or ""))

    @property
    def has_id(self) -> bool:
        return bool(self.info.get("id_field"))

    @property
    def has_version_bubbles(self) -> bool:
        return bool(self.info.get("version_field"))

    def version_values(self) -> list:
        """The exam's versions (models): read from the sheet's version bubbles, or — for sheets without them —
        A, B, C… as many as chosen, assigned per stack when scanning or per sheet on the Review tab."""
        vals = list(self.info.get("version_values") or [])
        if vals:
            return vals
        if self.scoring.use_versions:
            return VERSION_LETTERS[:max(2, min(len(VERSION_LETTERS), int(self.scoring.version_count or 2)))]
        return []

    def version_label(self, v: str) -> str:
        labels = dict(zip(self.version_values(), self.info.get("version_labels") or self.version_values()))
        return labels.get(v, v)

    def keys_missing(self) -> list:
        """Versions whose key has no answers yet (their sheets are not graded)."""
        return [v for v in self.key_versions() if not any(self.keys.get(v) or [])] if self.scoring.use_versions \
            else ([] if self.has_key() else self.key_versions())

    def key_versions(self) -> list:
        if self.scoring.use_versions and self.version_values():
            return self.version_values()
        return [DEFAULT_KEY]

    @property
    def mcq_labels(self) -> set:
        rt = self.runtime()
        if self.info.get("kind") == "designed" or rt is None:
            return {q.label for q in self.questions}
        out = set()
        for q in self.questions:
            vals = {b[4] for b in rt.bubbles.get(q.label, [])}
            if vals and all(len(v) == 1 and v.isalpha() for v in vals):
                out.add(q.label)
        return out

    # --------------------------------------------------------------- grading
    def regrade(self, sheet_ids=None):
        self._scope_cache = {}
        mcq = self.mcq_labels
        targets = self.sheets if sheet_ids is None else [self.by_id[i] for i in sheet_ids if i in self.by_id]
        for s in targets:
            version = s.get("version") or ""
            # no key for this sheet (none entered yet, or its version is unknown / has no key): no score at all,
            # rather than a misleading 0 % or a grade from another version's key
            if s["status"] == "ok" and not s["is_key"] and any(key_for(self.keys, version, self.scoring)[0]):
                self.grades[s["id"]] = grade_sheet(s["answers"], version, self.questions, self.keys, self.scoring, mcq)
            else:
                self.grades.pop(s["id"], None)

    def has_key(self) -> bool:
        return any(any(v for v in k) for k in self.keys.values())

    def key_progress(self) -> tuple[int, int]:
        n = len(self.questions)
        done = 0
        for v in self.key_versions():
            k = self.keys.get(v) or []
            done += sum(1 for i in range(n) if i < len(k) and k[i])
        return done, n * len(self.key_versions())

    def graded_sheets(self) -> list:
        return [s for s in self.sheets if s["id"] in self.grades]

    # --------------------------------------------------------- question scope
    def question_scope(self, version: str = "") -> set | None:
        """Labels of the questions checked on a sheet of this version; None = every question on the form.

        With "only questions in the answer key" on (the default), a question left empty in the key is
        skipped: it is not graded, not flagged for review and not shown in results or reports. Until a
        key has been entered every question counts.
        """
        if not self.scoring.key_only:
            return None
        if self.scoring.use_versions and version not in self.key_versions():
            return self.scope_labels()  # version not known yet: whatever any version's key covers
        v = version if self.scoring.use_versions else ""
        if v not in self._scope_cache:
            self._scope_cache[v] = keyed_labels(self.questions, key_for(self.keys, v, self.scoring)[0])
        return self._scope_cache[v]

    def scope_labels(self) -> set | None:
        """Questions shown in Results, exports and reports: every version's keyed questions together."""
        if not self.scoring.key_only:
            return None
        versions = self.key_versions() if self.scoring.use_versions else [""]
        out = set()
        for v in versions:
            if self.scoring.use_versions and not any(self.keys.get(v) or []):
                continue  # a version without a key yet does not hide anything
            out |= self.question_scope(v) or set()
        return out or None

    def in_scope(self, label: str, sheet: dict | None = None) -> bool:
        scope = self.question_scope((sheet or {}).get("version") or "") if sheet is not None else self.scope_labels()
        return scope is None or label in scope

    def scoped_questions(self) -> list:
        """[(index, QuestionCfg)] of the questions shown in Results/reports (question numbers stay as printed)."""
        scope = self.scope_labels()
        return [(i, q) for i, q in enumerate(self.questions) if scope is None or q.label in scope]

    def keyed(self, version: str | None = None) -> set | None:
        """Questions that have an answer (or bonus) in this version's key; None while that key is empty."""
        v = self.key_versions()[0] if version is None else version
        return keyed_labels(self.questions, key_for(self.keys, v, self.scoring)[0])

    def total_points(self, version: str | None = None, points: dict | None = None) -> float:
        """Points a student can earn: keyed (or bonus), not dropped questions; all of them while the key is empty.

        ``points`` overrides some questions' points ({label: points}) for "what if" totals."""
        keyed = self.keyed(version)
        pts = points or {}
        return sum(float(pts.get(q.label, q.points)) for q in self.questions
                   if not q.dropped and (keyed is None or q.label in keyed))

    # ------------------------------------------------------------- students
    def student_for(self, code: str):
        return self.roster.get(norm_code(code)) if code else None

    def student_name(self, sheet: dict) -> str:
        st = self.student_for(sheet.get("student_code"))
        return st["name"] if st else ""

    def display_name(self, sheet: dict) -> str:
        return self.student_name(sheet) or sheet.get("student_code") or tr("Sheet {n}", n=sheet["seq"])

    # ---------------------------------------------------------------- issues
    def issues(self, s: dict) -> list:
        if s["status"] == "error":
            return [Issue("error", "", s.get("error") or tr("The page could not be read."), "error")]
        if s["is_key"]:
            return []
        out = []
        rd, manual = s["read_data"], s["manual"]
        code = s.get("student_code") or ""
        if SETTINGS["flag_layout_mismatch"]:  # an ID typed in by hand no longer depends on the printed grid
            out += [i for i in layout_mismatch_issues(rd.get("meta")) if not (i.label == "_id" and manual.get("_id"))]
        if self.has_id and SETTINGS["flag_id_problems"] and not manual.get("_id"):
            st = rd.get("id_status")
            if not code or st == "blank":
                out.append(Issue("id_blank", "_id", tr("Student ID is blank")))
            elif st == "partial" or "?" in code:
                out.append(Issue("id_partial", "_id", tr("Student ID is incomplete")))
            elif st == "multi" or "*" in code:
                out.append(Issue("id_multi", "_id", tr("Student ID has a column with two marks")))
        if code and "?" not in code and "*" not in code:
            if self.roster and SETTINGS["flag_unknown_id"] and not self.student_for(code):
                out.append(Issue("id_unknown", "_id", tr("ID {code} is not in the class list", code=code)))
            dups = self._dup.get(norm_code(code), 0)
            saved = self.by_id.get(s.get("id"))
            if saved is not None and saved is not s and norm_code(saved.get("student_code")) != norm_code(code):
                dups += 1  # a preview with an unsaved new ID: this sheet would join the sheets that have it
            if SETTINGS["flag_duplicate_id"] and dups > 1:
                out.append(Issue("id_duplicate", "_id", tr("ID {code} appears on more than one sheet", code=code)))
        versions = self.key_versions()
        if self.scoring.use_versions and len(versions) > 1 and (s.get("version") or "") not in versions:
            if self.has_version_bubbles and not manual.get("_version"):
                vs = rd.get("version_status")
                text = tr("More than one version is marked") if vs == "multi" else tr("Version is not marked")
            else:  # sheets without version bubbles get their version per stack or here
                text = tr("Choose the version (model) of this sheet")
            out.append(Issue("version", "_version", text))
        fields = rd.get("fields") or {}
        margin = float(self.reading_params()["flag"])
        mcq = self.mcq_labels
        scope = self.question_scope(s.get("version") or "")
        for i, q in enumerate(self.questions):
            if manual.get(q.label) or (scope is not None and q.label not in scope):
                continue  # corrected by hand, or not in the answer key (skipped)
            ans = s["answers"].get(q.label, "")
            f = fields.get(q.label)
            n = i + 1
            if len(ans) > 1 and q.label in mcq and q.mode != "all":
                if SETTINGS["flag_multi"]:
                    out.append(Issue("multi", q.label, tr("Q{n}: more than one answer ({a})", n=n,
                                                          a=self.display_answer(ans))))
            elif f and SETTINGS["flag_uncertain"] and float(f.get("c", 99)) < margin:
                out.append(Issue("uncertain", q.label, tr("Q{n}: faint mark — answered or not?", n=n) if not ans
                                 else tr("Q{n}: unclear mark", n=n)))
            elif not ans and SETTINGS["flag_blank"]:
                out.append(Issue("blank", q.label, tr("Q{n}: not answered", n=n), "blank"))
        out.sort(key=lambda it: ISSUE_ORDER.get(it.kind, 9))
        return out

    def issue_counts(self, s: dict) -> Counter:
        """{kind: count} of a sheet's open problems (empty when reviewed)."""
        return Counter() if s.get("reviewed") else Counter(i.kind for i in self.issues(s))

    def needs_review(self, s: dict) -> bool:
        return not s.get("reviewed") and bool(self.issues(s))

    def review_queue(self) -> list:
        return [s for s in self.sheets if self.needs_review(s)]

    # ------------------------------------------------------------- mutations
    def _save_sheet(self, s: dict, **cols):
        cols["updated"] = now()
        s.update({k: v for k, v in cols.items()})
        self.db.update("sheets", s["id"], cols)

    def set_answer(self, sheet_id: int, label: str, value: str):
        s = self.by_id[sheet_id]
        value = "".join(sorted(value)) if label in self.mcq_labels else value
        old = s["answers"].get(label, "")
        if old == value:
            return
        s["answers"][label] = value
        s["manual"][label] = True
        self.db.log_change(self.exam_id, sheet_id, label, old, value, commit=False)
        self._save_sheet(s, answers=s["answers"], manual=s["manual"])
        self.regrade([sheet_id])
        self.sheetUpdated.emit(sheet_id)

    def set_student_code(self, sheet_id: int, code: str):
        s = self.by_id[sheet_id]
        code = (code or "").strip()
        old = s.get("student_code") or ""
        s["manual"]["_id"] = True
        if old != code:
            self.db.log_change(self.exam_id, sheet_id, "Student ID", old, code, commit=False)
        self._save_sheet(s, student_code=code, manual=s["manual"])
        self._normalise_sheets()
        self.sheetsChanged.emit()

    def set_version(self, sheet_id: int, version: str):
        s = self.by_id[sheet_id]
        old = s.get("version") or ""
        s["manual"]["_version"] = True
        if old != version:
            self.db.log_change(self.exam_id, sheet_id, "Version", old, version, commit=False)
        self._save_sheet(s, version=version, manual=s["manual"])
        self._scope_cache = {}
        self.regrade([sheet_id])
        self.sheetUpdated.emit(sheet_id)

    def set_versions(self, sheet_ids, version: str) -> int:
        """Give several sheets one version (e.g. a stack that was scanned with the wrong version)."""
        n = 0
        for sid in sheet_ids:
            s = self.by_id.get(sid)
            if not s or s["is_key"] or (s.get("version") or "") == version:
                continue
            self.db.log_change(self.exam_id, sid, "Version", s.get("version") or "", version, commit=False)
            s["manual"]["_version"] = True
            self.db.update("sheets", sid, {"version": version, "manual": s["manual"], "updated": now()}, commit=False)
            s["version"] = version
            n += 1
        self.db.commit()
        if n:
            self.regrade()
            self.db.log_activity("answer_edited", tr("Version {v} given to {n} sheet(s)", v=self.version_label(version),
                                                     n=n), self.exam_id)
            self.sheetsChanged.emit()
        return n

    # ------------------------------------------- corrections saved together
    def preview_sheet(self, sheet: dict, answers: dict | None = None, code: str | None = None,
                      version: str | None = None) -> dict:
        """The sheet as it will be once these unsaved corrections are saved (shown before Save)."""
        if not answers and code is None and version is None:
            return sheet
        p = dict(sheet)
        p["answers"] = {**sheet["answers"], **(answers or {})}
        p["manual"] = {**sheet["manual"], **{lbl: True for lbl in (answers or {})}}
        if code is not None:
            p["student_code"] = code
            p["manual"]["_id"] = True
        if version is not None:
            p["version"] = version
            p["manual"]["_version"] = True
        return p

    def grade_of(self, sheet: dict):
        """Grade a sheet (e.g. a preview with unsaved corrections) without storing anything; None = not graded."""
        version = sheet.get("version") or ""
        if sheet["status"] != "ok" or sheet["is_key"] or not any(key_for(self.keys, version, self.scoring)[0]):
            return None
        return grade_sheet(sheet["answers"], version, self.questions, self.keys, self.scoring, self.mcq_labels)

    def save_sheet_edits(self, sheet_id: int, answers: dict | None = None, code: str | None = None,
                         version: str | None = None) -> list:
        """Store a reviewer's corrections of one sheet in one go (Review tab / Results grid → Save).

        Every changed field goes into the change history. Returns [(field, old, new)] of what changed."""
        s = self.by_id.get(sheet_id)
        if not s:
            return []
        mcq = self.mcq_labels
        new_answers, manual = dict(s["answers"]), dict(s["manual"])
        changed, cols = [], {}
        for label, value in (answers or {}).items():
            value = "".join(sorted(value)) if label in mcq else (value or "")
            old = new_answers.get(label, "")
            if old == value:
                continue
            new_answers[label] = value
            manual[label] = True
            changed.append((label, old, value))
        if code is not None and code.strip() != (s.get("student_code") or ""):
            manual["_id"] = True
            changed.append(("Student ID", s.get("student_code") or "", code.strip()))
            cols["student_code"] = code.strip()
        if version is not None and version != (s.get("version") or ""):
            manual["_version"] = True
            changed.append(("Version", s.get("version") or "", version))
            cols["version"] = version
        if not changed:
            return []
        cols.update({"answers": new_answers, "manual": manual, "updated": now()})
        try:  # the database first, in one transaction: memory changes only once it is stored
            for field, old, new in changed:
                self.db.log_change(self.exam_id, sheet_id, field, old, new, commit=False)
            self.db.update("sheets", sheet_id, cols)
        except Exception:
            self.db.conn.rollback()
            raise
        s.update(cols)
        if "version" in cols:
            self._scope_cache = {}
        self.regrade([sheet_id])
        if "student_code" in cols:
            self._normalise_sheets()  # duplicate-ID counts
            self.sheetsChanged.emit()
        else:
            self.sheetUpdated.emit(sheet_id)
        return changed

    def describe_edits(self, sheet: dict, changed: list) -> str:
        """'Sheet 12 · Q3: – → B, Student ID: 1001 → 1003' for the activity log."""
        labels = [q.label for q in self.questions]
        parts = []
        order = {"Student ID": len(labels), "Version": len(labels) + 1}
        for field, old, new in sorted(changed, key=lambda c: labels.index(c[0]) if c[0] in labels else order.get(c[0], 0)):
            if field in labels:
                parts.append(tr("Q{n}", n=labels.index(field) + 1) + ": " +
                             tr("{a} → {b}", a=self.display_answer(old) or "–", b=self.display_answer(new) or "–"))
            else:
                parts.append(tr(field) + ": " + tr("{a} → {b}", a=old or "–", b=new or "–"))
        return tr("Sheet {n} · {what}", n=sheet["seq"], what=tr(", ").join(parts))

    def save_setup(self, keys: dict, questions: list, scoring: ScoringCfg):
        """Store edited answer keys, question settings and scoring rules at once (Answer key tab → Save).
        The database is written first; the exam in memory changes only once that worked."""
        keys = {v: list(k) for v, k in keys.items()}
        questions = [QuestionCfg.from_dict(q.to_dict()) for q in questions]
        scoring = ScoringCfg.from_dict(scoring.to_dict())
        settings = dict(self.exam.get("settings") or {})
        settings["scoring"] = scoring.to_dict()
        self.db.update("exams", self.exam_id, {"settings": settings, "keys": keys,
                                                "questions": [q.to_dict() for q in questions], "updated": now()})
        self.exam["settings"] = settings
        self.keys, self.questions, self.scoring = keys, questions, scoring
        self._scope_cache = {}
        self.regrade()
        self.keyChanged.emit()

    def set_reviewed(self, sheet_ids, reviewed: bool = True):
        for sid in sheet_ids:
            s = self.by_id.get(sid)
            if s and bool(s.get("reviewed")) != reviewed:
                self._save_sheet(s, reviewed=1 if reviewed else 0)
                self.sheetUpdated.emit(sid)

    def delete_sheets(self, sheet_ids, remove_files: bool = True, log_it: bool = True) -> dict | None:
        """Delete sheets. Returns an undo token for ``restore_sheets`` (their scans wait in trash/ until then)."""
        ids = [i for i in sheet_ids if i in self.by_id]
        if not ids:
            return None
        token = {"rows": [], "files": []}
        names = []
        for sid in ids:
            s = self.by_id[sid]
            token["rows"].append(copy.deepcopy(s))
            names.append(f"#{s['seq']} {self.display_name(s) if not s['is_key'] else tr('Answer key')}")
            if remove_files:
                for col in ("image", "aligned"):
                    if s.get(col):
                        src, dst = self.folder / s[col], self.folder / "trash" / s[col]
                        try:
                            if src.exists():
                                dst.parent.mkdir(parents=True, exist_ok=True)
                                shutil.move(str(src), str(dst))
                                token["files"].append(s[col])
                        except OSError:
                            log.warning("could not move %s to the trash", src)
            self.db.delete("sheets", sid)
            self.grades.pop(sid, None)
        self.sheets = [s for s in self.sheets if s["id"] not in ids]
        self._normalise_sheets()
        if log_it:
            shown = ", ".join(names[:12]) + (" …" if len(names) > 12 else "")
            self.db.log_activity("sheets_deleted", tr("{n} sheet(s) deleted", n=len(ids)) + f": {shown}",
                                 self.exam_id)
        self.sheetsChanged.emit()
        return token

    def restore_sheets(self, token: dict | None) -> int:
        """Undo ``delete_sheets``: the sheets come back with their answers, corrections, scans and change history."""
        if not token or not token.get("rows"):
            return 0
        for rel in token.get("files") or []:
            src, dst = self.folder / "trash" / rel, self.folder / rel
            try:
                if src.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dst))
            except OSError:
                log.warning("could not restore %s from the trash", src)
        restored = 0
        for row in token["rows"]:
            row = dict(row)
            old_id = row["id"]
            if self.db.one("SELECT id FROM sheets WHERE id = ?", (old_id,)):  # id taken meanwhile: give a new one
                row.pop("id")
                row["id"] = self.db.insert("sheets", row)
                self.db.conn.execute("UPDATE changes SET sheet_id = ? WHERE sheet_id = ? AND exam_id = ?",
                                     (row["id"], old_id, self.exam_id))
                self.db.commit()
            else:
                self.db.insert("sheets", row)
            self.sheets.append(row)
            restored += 1
        self.sheets.sort(key=lambda s: (s.get("seq") or 0, s["id"]))
        self._normalise_sheets()
        self.regrade()
        self.db.log_activity("sheets_restored", tr("{n} deleted sheet(s) restored", n=restored), self.exam_id)
        self.sheetsChanged.emit()
        return restored

    def purge_trash(self):
        shutil.rmtree(self.folder / "trash", ignore_errors=True)

    def key_version_for(self, sheet: dict) -> str:
        """The key a sheet becomes when it is used as the answer key (its own version, else the first)."""
        v = sheet.get("version") if self.scoring.use_versions else None
        return v if v in self.key_versions() else self.key_versions()[0]

    def use_as_key(self, sheet_id: int, version: str | None = None) -> str:
        s = self.by_id[sheet_id]
        if version is None:
            version = self.key_version_for(s)
        self.keys[version] = [s["answers"].get(q.label, "") for q in self.questions]
        self._save_sheet(s, is_key=1)
        self.save_exam()
        self.db.log_activity("key_from_sheet", tr("Answer key {v} read from sheet {n}", v=version, n=s["seq"]),
                             self.exam_id)
        self._normalise_sheets()
        self.regrade()
        self.keyChanged.emit()
        self.sheetsChanged.emit()
        return version

    def unset_key_sheet(self, sheet_id: int):
        s = self.by_id[sheet_id]
        self._save_sheet(s, is_key=0)
        self._normalise_sheets()
        self.regrade([sheet_id])
        self.sheetsChanged.emit()

    def set_key(self, version: str, answers: list, log_it: bool = True):
        old = self.keys.get(version) or []
        self.keys[version] = list(answers)
        self.save_exam()
        if log_it and old != answers:
            changed = sum(1 for i in range(max(len(old), len(answers)))
                          if (old[i] if i < len(old) else "") != (answers[i] if i < len(answers) else ""))
            self.db.log_activity("key_changed", tr("Answer key {v}: {n} answer(s) changed", v=version, n=changed),
                                 self.exam_id)
        self.regrade()
        self.keyChanged.emit()

    def set_questions(self, questions: list):
        self.questions = questions
        self.save_exam()
        self.regrade()
        self.keyChanged.emit()

    def set_scoring(self, scoring: ScoringCfg, log_it: bool = True):
        self.scoring = scoring
        self.save_exam()
        if log_it:
            self.db.log_activity("scoring_changed", tr("Scoring settings updated"), self.exam_id)
        self.regrade()
        self.keyChanged.emit()

    def save_exam(self):
        settings = dict(self.exam.get("settings") or {})
        settings["scoring"] = self.scoring.to_dict()
        self.exam["settings"] = settings
        self.db.update("exams", self.exam_id, {"settings": settings, "keys": self.keys,
                                                "questions": [q.to_dict() for q in self.questions],
                                                "updated": now()})

    def update_exam(self, **cols):
        self.db.update("exams", self.exam_id, {**cols, "updated": now()})
        self.exam.update(cols)
        if "class_id" in cols:
            self.load_roster()
            self._normalise_sheets()
        self.examChanged.emit()
        self.sheetsChanged.emit()

    # ------------------------------------------------------ mark reading
    @property
    def reading_sensitivity(self) -> int:
        """0-100 %: how readily faint marks / second marks count and how much is flagged for review."""
        reading = (self.exam.get("settings") or {}).get("reading") or {}
        try:
            return int(reading.get("sensitivity", SETTINGS["reading_sensitivity"]))
        except (TypeError, ValueError):
            return 50

    def reading_params(self, sensitivity: int | None = None) -> dict:
        from .engine.reader import reading_params

        return reading_params(self.reading_sensitivity if sensitivity is None else sensitivity)

    def _rejudge(self, sheet: dict, params: dict):
        """Re-classify one sheet's stored bubble measurements -> (fields, interpretation) or None."""
        rt = self.runtime()
        rd = sheet.get("read_data") or {}
        if rt is None or sheet["status"] != "ok" or not rd.get("fields"):
            return None
        return rt.reclassify(rd["fields"], rd.get("meta") or {}, params)

    def _reading_stats(self, params: dict, use_new: bool) -> dict:
        """Counts used by the sensitivity preview: double marks, flagged questions, blanks, changes."""
        flag = float(params["flag"])
        mcq = self.mcq_labels
        st = {"double": 0, "flagged": 0, "blank": 0, "changed": 0, "sheets_changed": 0}
        for sh in self.sheets:
            if sh["is_key"] or sh["status"] != "ok":
                continue
            manual = sh["manual"]
            if use_new:
                res = self._rejudge(sh, params)
                if res is None:
                    continue
                fields, interp = res
                answers = {q: (sh["answers"].get(q, "") if manual.get(q) else interp["answers"].get(q, ""))
                           for q in sh["answers"]}
            else:
                fields, answers = sh["read_data"].get("fields") or {}, sh["answers"]
            changed = 0
            scope = self.question_scope(sh.get("version") or "")
            for q in self.questions:
                if scope is not None and q.label not in scope:
                    continue
                a = answers.get(q.label, "")
                if use_new and a != sh["answers"].get(q.label, ""):
                    changed += 1
                if manual.get(q.label):
                    continue
                if len(a) > 1 and q.label in mcq and q.mode != "all":
                    st["double"] += 1
                elif float((fields.get(q.label) or {}).get("c", 99)) < flag:
                    st["flagged"] += 1
                elif not a:
                    st["blank"] += 1
            st["changed"] += changed
            st["sheets_changed"] += 1 if changed else 0
        return st

    def preview_reading(self, sensitivity: int) -> dict:
        """Compare the current reading with a new sensitivity, without changing anything."""
        return {"before": self._reading_stats(self.reading_params(), False),
                "after": self._reading_stats(self.reading_params(sensitivity), True)}

    def apply_reading(self, sensitivity: int) -> int:
        """Store the exam's sensitivity and re-judge every scanned sheet (manual corrections are kept)."""
        old = self.reading_sensitivity
        params = self.reading_params(sensitivity)
        settings = dict(self.exam.get("settings") or {})
        settings["reading"] = {"sensitivity": int(sensitivity)}
        self.exam["settings"] = settings
        self.save_exam()
        changed_answers = 0
        for sh in self.sheets:
            res = self._rejudge(sh, params)
            if res is None:
                continue
            fields, interp = res
            manual = sh["manual"]
            answers = dict(interp["answers"])
            for lbl, val in sh["answers"].items():
                if manual.get(lbl):
                    answers[lbl] = val
            changed_answers += sum(1 for q, a in answers.items() if a != sh["answers"].get(q, ""))
            rd = dict(sh["read_data"])
            rd.update({"fields": fields, "id_status": interp["id_status"], "version_status": interp["version_status"]})
            cols = {"answers": answers, "read_data": rd}
            if not manual.get("_id"):
                cols["student_code"] = interp["student_code"]
            if not manual.get("_version"):
                cols["version"] = interp["version"]
            sh.update(cols)
            self.db.update("sheets", sh["id"], {**cols, "updated": now()}, commit=False)
        self.db.commit()
        self._normalise_sheets()
        self.regrade()
        self.db.log_activity("reading_changed", tr("Mark sensitivity {a}% → {b}%: {n} answer(s) changed",
                                                   a=old, b=int(sensitivity), n=changed_answers), self.exam_id)
        self.sheetsChanged.emit()
        self.keyChanged.emit()
        return changed_answers

    # ------------------------------------------------------ results intake
    def processing_context(self, batch: str, first_is_key: bool = False, delete_source: bool = False) -> dict:
        return {
            "exam_id": self.exam_id, "layout_dir": str(self.layout_dir), "info": self.info,
            "stamp": self.layout.get("updated") or "", "reading": self.reading_params(),
            "folder": str(self.folder), "keep_pages": bool(SETTINGS["keep_page_images"]),
            "batch": batch, "first_is_key": first_is_key, "delete_source": delete_source,
            "auto_rotate": bool(SETTINGS["auto_rotate"]), "refine": bool(SETTINGS["refine_alignment"]),
            "batch_version": self.batch_version if self.scoring.use_versions else "",
        }

    def add_result(self, data: dict) -> dict:
        """Store one processed page coming from the processing queue."""
        is_key = 0
        code = data.get("student_code") or ""
        if data.get("ok"):
            if data.get("first_is_key") and data.get("first_in_batch"):
                is_key = 1
            elif SETTINGS["detect_key_by_zero_id"] and code and set(code) == {"0"}:
                is_key = 1
        row = {
            "exam_id": self.exam_id, "seq": self.db.next_seq(self.exam_id), "batch": data.get("batch", ""),
            "source": data.get("source", ""), "page": data.get("page", 0), "image": data.get("image", ""),
            "aligned": data.get("aligned", ""), "status": "ok" if data.get("ok") else "error",
            "error": data.get("error", ""), "is_key": 0, "student_code": code,
            "version": data.get("version", ""), "answers": data.get("answers") or {},
            "read_data": {"fields": data.get("fields") or {}, "meta": data.get("meta") or {},
                          "id_status": data.get("id_status"), "version_status": data.get("version_status")},
            "manual": {}, "reviewed": 0, "created": now(), "updated": now(),
        }
        bv = data.get("batch_version") or ""
        if bv and data.get("ok") and self.scoring.use_versions and bv in self.key_versions():
            row["version"] = bv  # the stack's version (model), chosen when scanning / importing
            row["manual"] = {"_version": "batch"}  # kept through re-reads like a hand-set version
        row["id"] = self.db.insert("sheets", row)
        self.sheets.append(row)
        self._normalise_sheets()
        if is_key:
            self.use_as_key(row["id"])
        else:
            self.regrade([row["id"]])
        self.db.touch_exam(self.exam_id)
        self.sheetsChanged.emit()
        return row

    def apply_reread(self, sheet_id: int, data: dict):
        s = self.by_id.get(sheet_id)
        if not s:
            return
        manual = s["manual"]
        answers = dict(data.get("answers") or {})
        for lbl, val in s["answers"].items():
            if manual.get(lbl):
                answers[lbl] = val
        cols = {"status": "ok" if data.get("ok") else "error", "error": data.get("error", ""),
                "answers": answers,
                "read_data": {"fields": data.get("fields") or {}, "meta": data.get("meta") or {},
                              "id_status": data.get("id_status"), "version_status": data.get("version_status")}}
        if data.get("aligned"):
            cols["aligned"] = data["aligned"]
        if not manual.get("_id"):
            cols["student_code"] = data.get("student_code", "")
        if not manual.get("_version"):
            cols["version"] = data.get("version", "")
        if data.get("corners") is not None:
            cols["corners"] = data.get("corners")
        self._save_sheet(s, **cols)
        self._normalise_sheets()
        self.regrade([sheet_id])
        self.sheetsChanged.emit()

    # ------------------------------------------------------------- summary
    def summary(self) -> dict:
        graded = [self.grades[s["id"]] for s in self.graded_sheets()]
        percents = [g.percent for g in graded]
        return {
            "sheets": sum(1 for s in self.sheets if not s["is_key"]),
            "errors": sum(1 for s in self.sheets if s["status"] == "error"),
            "review": len(self.review_queue()),
            "graded": len(graded),
            "mean": sum(percents) / len(percents) if percents else None,
            "high": max(percents) if percents else None,
            "low": min(percents) if percents else None,
            "passed": sum(1 for g in graded if g.passed),
        }

    def changes_by_cell(self) -> dict:
        """{(sheet_id, field): [change rows]} for change-tracking indicators."""
        out: dict = {}
        for c in self.db.changes_for_exam(self.exam_id):
            out.setdefault((c["sheet_id"], c["field"]), []).append(c)
        return out


QUESTION_ATTRS = {"points": "points", "partial": "partial credit", "category": "category", "mode": "rule",
                  "bonus": "bonus", "dropped": "drop"}
SCORING_NAMES = {"penalty": "penalty per wrong answer", "multi_policy": "two or more marks",
                 "allow_negative": "negative totals", "pass_percent": "pass mark", "decimals": "decimal places",
                 "use_versions": "several versions (models)", "version_count": "number of versions",
                 "key_only": "only questions in the key", "grade_scale": "grade scale"}


def number_ranges(nums) -> str:
    """[1, 2, 3, 7, 9, 10] -> '1–3, 7, 9–10'."""
    out, nums = [], sorted(set(nums))
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}–{nums[j]}")
        i = j + 1
    return tr(", ").join(out)


class ExamDraft:
    """Unsaved edits of an exam's answer keys, question settings (points, partial credit…) and scoring rules.

    The Answer key tab edits a draft: nothing reaches the database or anybody's grade until ``save()``, and
    ``reset()`` throws the edits away. Totals, versions and skipped questions are worked out by ExamSession's
    own methods running on the draft's copies (``_BORROWED``), so the screen shows exactly what Save will do.
    Everything else (layout, choices, sheets…) is read from the session.
    """

    _BORROWED = frozenset({"version_values", "key_versions", "keys_missing", "has_key", "key_progress",
                           "question_scope", "scope_labels", "in_scope", "scoped_questions", "keyed", "total_points"})

    def __init__(self, session: ExamSession):
        self.session = session
        self.reset()

    def __getattr__(self, name):
        if name == "session":
            raise AttributeError(name)
        if name in ExamDraft._BORROWED:
            return getattr(ExamSession, name).__get__(self)  # an ExamSession method, run on the draft's copies
        return getattr(self.session, name)

    # ---------------------------------------------------------------- state
    def reset(self):
        """Start again from what is saved."""
        s = self.session
        self.keys = {v: list(k) for v, k in s.keys.items()}
        self.questions = [QuestionCfg.from_dict(q.to_dict()) for q in s.questions]
        self.scoring = ScoringCfg.from_dict(s.scoring.to_dict())
        self.sources: dict = {}  # version -> (activity action, where the key came from) for the log
        self._scope_cache: dict = {}
        self._base = self._state_of(s)

    def touch(self):
        """Call after changing the draft's questions in place (points, bonus, drop…)."""
        self._scope_cache = {}

    def set_key(self, version: str, answers: list, log_it: bool = False, source: tuple | None = None):
        self.keys[version] = list(answers)
        if source:
            self.sources[version] = source
        self._scope_cache = {}

    def set_scoring(self, scoring: ScoringCfg, log_it: bool = False):
        self.scoring = scoring
        self._scope_cache = {}

    @staticmethod
    def _state_of(src) -> dict:
        n = len(src.questions)
        keys = {v: tuple((list(k) + [""] * n)[:n]) for v, k in (src.keys or {}).items() if any(k or [])}
        return {"keys": keys, "questions": [q.to_dict() for q in src.questions], "scoring": src.scoring.to_dict()}

    def edited(self) -> bool:
        """Has anything been changed here since the draft was started (or last saved)?"""
        return self._state_of(self) != self._base

    def stale(self) -> bool:
        """Did the saved exam change meanwhile (e.g. a key sheet arrived from the scanner)?"""
        return self._state_of(self.session) != self._base

    def rebase(self):
        """The saved exam changed while editing: keep the edits made here, on top of the new saved state."""
        base, mine, theirs = self._base, self._state_of(self), self._state_of(self.session)
        n = len(self.questions)
        empty = ("",) * n
        keys = {}
        for v in set(base["keys"]) | set(mine["keys"]) | set(theirs["keys"]):
            b, m, t = base["keys"].get(v, empty), mine["keys"].get(v, empty), theirs["keys"].get(v, empty)
            keys[v] = [m[i] if m[i] != b[i] else t[i] for i in range(n)]
        questions = []
        for b, m, t in zip(base["questions"], mine["questions"], theirs["questions"]):
            questions.append(QuestionCfg.from_dict({k: (m[k] if m.get(k) != b.get(k) else t.get(k)) for k in t}))
        sb, sm, st = base["scoring"], mine["scoring"], theirs["scoring"]
        self.keys = keys
        self.questions = questions
        self.scoring = ScoringCfg.from_dict({k: (sm[k] if sm.get(k) != sb.get(k) else st.get(k)) for k in st})
        self._scope_cache = {}
        self._base = theirs

    # -------------------------------------------------------------- changes
    def changes(self) -> dict:
        """What Save would change: {"keys": {version: n answers}, "questions": {attr: [question numbers]},
        "points": {(old, new): [question numbers]}, "scoring": [field names]}."""
        old, new = self._state_of(self.session), self._state_of(self)
        out = {}
        n = len(self.questions)
        empty = ("",) * n
        keys = {}
        for v in sorted(set(old["keys"]) | set(new["keys"])):
            a, b = old["keys"].get(v, empty), new["keys"].get(v, empty)
            k = sum(1 for i in range(n) if a[i] != b[i])
            if k:
                keys[v] = k
        if keys:
            out["keys"] = keys
        attrs, points = {}, {}
        for i, (qa, qb) in enumerate(zip(old["questions"], new["questions"])):
            for attr in QUESTION_ATTRS:
                if qa.get(attr) != qb.get(attr):
                    attrs.setdefault(attr, []).append(i + 1)
                    if attr == "points":
                        points.setdefault((float(qa["points"]), float(qb["points"])), []).append(i + 1)
        if attrs:
            out["questions"] = attrs
            out["points"] = points
        sc = [k for k in new["scoring"] if old["scoring"].get(k) != new["scoring"].get(k)]
        if sc:
            out["scoring"] = sc
        return out

    def _key_name(self, v: str) -> str:
        many = self.scoring.use_versions and len(self.key_versions()) > 1
        return tr("answer key {v}", v=self.session.version_label(v)) if many else tr("answer key")

    def _scoring_value(self, field: str, value) -> str:
        if field in ("allow_negative", "use_versions", "key_only"):
            return tr("on") if value else tr("off")
        if field == "multi_policy":
            return tr("Wrong (penalty applies)") if value == "wrong" else tr("Blank (no credit, no penalty)")
        if field == "pass_percent":
            return f"{float(value):g}%"
        if field == "penalty":
            return f"{float(value):g}"
        if field == "grade_scale":
            return " ".join(f"{g}≥{float(mn):g}" for mn, g in sorted(value, key=lambda x: -float(x[0])))
        return str(value)

    def summary(self, changes: dict | None = None) -> str:
        """One line for the save bar: 'answer key A: 3 answer(s) · points of 10 question(s) · pass mark 50% → 60%'."""
        ch = self.changes() if changes is None else changes
        parts = [tr("{k}: {n} answer(s)", k=self._key_name(v), n=n) for v, n in ch.get("keys", {}).items()]
        for attr, nums in ch.get("questions", {}).items():
            parts.append(tr("{what} of {n} question(s)", what=tr(QUESTION_ATTRS[attr]), n=len(nums)))
        old = self.session.scoring.to_dict()
        new = self.scoring.to_dict()
        for f in ch.get("scoring", []):
            if f == "grade_scale":
                parts.append(tr(SCORING_NAMES[f]))
            else:
                parts.append(tr(SCORING_NAMES[f]) + " " + tr("{a} → {b}", a=self._scoring_value(f, old.get(f)),
                                                              b=self._scoring_value(f, new.get(f))))
        return " · ".join(parts)

    def log_entries(self, changes: dict) -> list:
        """[(activity action, details)] describing a save, for the activity log."""
        out = []
        for v, n in changes.get("keys", {}).items():
            action, where = self.sources.get(v, ("key_changed", ""))
            many = self.scoring.use_versions and len(self.key_versions()) > 1
            text = tr("Answer key {v}: {n} answer(s) changed", v=self.session.version_label(v) if many else v, n=n)
            out.append((action, text + (f" ({where})" if where else "")))
        if changes.get("questions"):
            bits = [tr("Q{q}: points {a:g} → {b:g}", q=number_ranges(nums), a=a, b=b)
                    for (a, b), nums in sorted(changes.get("points", {}).items(), key=lambda kv: min(kv[1]))]
            for attr, nums in changes["questions"].items():
                if attr != "points":
                    bits.append(tr("Q{q}: {what}", q=number_ranges(nums), what=tr(QUESTION_ATTRS[attr])))
            out.append(("questions_changed", tr("Question settings: {what}", what=tr(", ").join(bits))))
        if changes.get("scoring"):
            old, new = self.session.scoring.to_dict(), self.scoring.to_dict()
            bits = [tr(SCORING_NAMES[f]) + " " + tr("{a} → {b}", a=self._scoring_value(f, old.get(f)),
                                                    b=self._scoring_value(f, new.get(f)))
                    for f in changes["scoring"]]
            out.append(("scoring_changed", tr("Scoring: {what}", what=tr(", ").join(bits))))
        return out

    def save(self) -> dict:
        """Write the draft to the exam (one database write, one regrade) and log what changed."""
        changes = self.changes()
        if not changes:
            self._base = self._state_of(self.session)
            return {}
        entries = self.log_entries(changes)
        old_base, self._base = self._base, self._state_of(self)  # the change signalled while saving is our own
        try:
            self.session.save_setup(self.keys, self.questions, self.scoring)
        except Exception:
            self._base = old_base
            raise
        for action, text in entries:
            self.session.db.log_activity(action, text, self.session.exam_id)
        self.sources = {}
        self._base = self._state_of(self.session)
        return changes


def question_number(label: str) -> int:
    m = re.search(r"(\d+)$", label or "")
    return int(m.group(1)) if m else 0
