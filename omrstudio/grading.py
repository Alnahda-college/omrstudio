"""Scoring: answer keys (multiple versions), weights, penalties, partial credit, grade scales."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

CORRECT, WRONG, BLANK, MULTI, PARTIAL, NOKEY, DROPPED, BONUS = (
    "correct", "wrong", "blank", "multi", "partial", "nokey", "dropped", "bonus")

DEFAULT_SCALE = [[90, "A"], [80, "B"], [70, "C"], [60, "D"], [50, "E"], [0, "F"]]
VERSION_LETTERS = list("ABCDEFGH")  # versions (models) of an exam whose sheet has no version bubbles


@dataclass
class QuestionCfg:
    label: str
    points: float = 1.0
    category: str = ""
    mode: str = "any"  # any: one of the key letters | all: exactly the key letters | exact: text match
    bonus: bool = False  # everyone receives full credit
    dropped: bool = False  # excluded from the score
    partial: dict = field(default_factory=dict)  # {answer: points}
    text: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "QuestionCfg":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ScoringCfg:
    penalty: float = 0.0  # points deducted per wrong answer
    multi_policy: str = "wrong"  # wrong (penalised like a wrong answer) | blank (no credit, no penalty)
    allow_negative: bool = False
    pass_percent: float = 50.0
    decimals: int = 2
    use_versions: bool = False  # several versions (models) of the exam, each with its own key
    version_count: int = 2  # how many, when the answer sheet has no version bubbles (A, B, C…)
    key_only: bool = True  # questions left empty in the key are skipped (not flagged, not shown in results)
    grade_scale: list = field(default_factory=lambda: [list(x) for x in DEFAULT_SCALE])

    @classmethod
    def from_dict(cls, d: dict | None) -> "ScoringCfg":
        d = d or {}
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ItemResult:
    status: str
    earned: float
    possible: float
    answer: str
    key: str


@dataclass
class GradeResult:
    items: list
    score: float
    possible: float
    percent: float
    grade: str
    passed: bool
    version: str
    categories: dict  # name -> [earned, possible]
    correct: int = 0
    wrong: int = 0
    blank: int = 0
    multi: int = 0


def letter_grade(percent: float, scale: list) -> str:
    for threshold, letter in sorted(scale, key=lambda x: -float(x[0])):
        if percent >= float(threshold) - 1e-9:
            return str(letter)
    return ""


def is_correct(answer: str, key: str, mode: str) -> bool:
    if not answer or not key:
        return False
    if mode == "exact":
        return answer.strip() == key.strip()
    if mode == "all":
        return "".join(sorted(answer)) == "".join(sorted(key))
    return len(answer) == 1 and answer in key  # any


def grade_item(answer: str, key: str, q: QuestionCfg, scoring: ScoringCfg, mcq: bool = True) -> ItemResult:
    answer = answer or ""
    pts = float(q.points)
    if q.dropped:
        return ItemResult(DROPPED, 0.0, 0.0, answer, key)
    if q.bonus:
        return ItemResult(BONUS, pts, pts, answer, key)
    if not key:
        return ItemResult(NOKEY, 0.0, 0.0, answer, key)
    if not answer:
        return ItemResult(BLANK, 0.0, pts, answer, key)
    mode = q.mode if mcq else "exact"
    if is_correct(answer, key, mode):
        return ItemResult(CORRECT, pts, pts, answer, key)
    if q.partial and answer in q.partial:
        return ItemResult(PARTIAL, float(q.partial[answer]), pts, answer, key)
    if mcq and len(answer) > 1 and mode != "all":
        loss = -float(scoring.penalty) if scoring.multi_policy == "wrong" else 0.0
        return ItemResult(MULTI, loss, pts, answer, key)
    return ItemResult(WRONG, -float(scoring.penalty), pts, answer, key)


def key_for(keys: dict, version: str, scoring: ScoringCfg) -> tuple[list, str]:
    """Pick the key for a sheet's version. With several versions a sheet is only ever graded with its own
    version's key: an unknown version, or a version without a key yet, gets no key (never another version's)."""
    if scoring.use_versions:
        return (list(keys.get(version) or []) if version else []), version
    if not keys:
        return [], ""
    first = sorted(keys)[0]
    return keys[first], first


def keyed_labels(questions: list, key: list) -> set | None:
    """Labels of the questions a key covers (an answer, or bonus); None when the key has no answers yet."""
    n = min(len(questions), len(key or []))
    if not any(key[i] for i in range(n)):
        return None
    return {q.label for i, q in enumerate(questions) if (i < n and key[i]) or q.bonus}


def grade_sheet(answers: dict, version: str, questions: list, keys: dict, scoring: ScoringCfg,
                mcq_labels: set | None = None) -> GradeResult:
    key, used_version = key_for(keys, version, scoring)
    items = []
    cats: dict = {}
    counts = {CORRECT: 0, WRONG: 0, BLANK: 0, MULTI: 0}
    for i, q in enumerate(questions):
        k = key[i] if i < len(key) else ""
        mcq = True if mcq_labels is None else q.label in mcq_labels
        it = grade_item(answers.get(q.label, ""), k, q, scoring, mcq)
        items.append(it)
        if it.status in counts:
            counts[it.status] += 1
        if it.possible > 0 and q.category:
            c = cats.setdefault(q.category, [0.0, 0.0])
            c[0] += it.earned
            c[1] += it.possible
    score = sum(it.earned for it in items)
    possible = sum(it.possible for it in items)
    if not scoring.allow_negative:
        score = max(0.0, score)
    score = round(score, int(scoring.decimals))
    percent = round(100.0 * score / possible, 2) if possible > 0 else 0.0
    return GradeResult(items, score, round(possible, 4), percent, letter_grade(percent, scoring.grade_scale),
                       percent >= float(scoring.pass_percent), used_version, cats,
                       counts[CORRECT], counts[WRONG], counts[BLANK], counts[MULTI])


def parse_partial(text: str, label_to_value: dict) -> dict:
    """'B=0.5, C:0.25' -> {'B': 0.5, 'C': 0.25}. Labels can be printed labels (e.g. Arabic letters)."""
    import re

    out = {}
    for lab, pts in re.findall(r"([^\s=:,;]+)\s*[=:]\s*(-?[0-9]+(?:[.,][0-9]+)?)", text or ""):
        value = "".join(sorted(label_to_value.get(ch.upper(), label_to_value.get(ch, "")) for ch in lab))
        if value:
            out[value] = float(pts.replace(",", "."))
    return out


def format_partial(partial: dict, display) -> str:
    return ", ".join(f"{display(k)}={v:g}" for k, v in sorted((partial or {}).items()))


def parse_key_text(text: str, n_questions: int, choices: list) -> list[str]:
    """Parse a pasted key: 'ABCDA…', 'A B C D', '1-A, 2-C', '1. B' or one per line.

    Accepts the printed labels too (e.g. Arabic letters or 1-5 numbering) via ``choices``
    which maps display label -> value.
    """
    import re

    text = (text or "").strip()
    out = [""] * n_questions
    label_map = {str(lbl).upper(): val for lbl, val in choices}
    pairs = re.findall(r"(\d+)\s*[\-\.\):=]\s*([^\s,;\d][^\s,;]*)", text)
    if pairs:
        for num, ans in pairs:
            i = int(num) - 1
            if 0 <= i < n_questions:
                out[i] = "".join(label_map.get(ch.upper(), "") for ch in ans)
        return out
    tokens = re.split(r"[\s,;]+", text)
    if len(tokens) == 1 and len(tokens[0]) > 1 and all(t.upper() in label_map for t in tokens[0]):
        tokens = list(tokens[0])
    vals = []
    for t in tokens:
        if not t:
            continue
        if t in ("-", "_", "?"):
            vals.append("")
            continue
        vals.append("".join(label_map.get(ch.upper(), "") for ch in t) if t.upper() not in label_map
                    else label_map[t.upper()])
    for i, v in enumerate(vals[:n_questions]):
        out[i] = v
    return out
