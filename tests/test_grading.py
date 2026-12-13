"""Scoring rules, key parsing and statistics (run: python tests/test_grading.py or pytest)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omrstudio.grading import (BLANK, BONUS, CORRECT, DROPPED, MULTI, NOKEY, PARTIAL, WRONG, QuestionCfg,  # noqa: E402
                               ScoringCfg, grade_sheet, letter_grade, parse_key_text)
from omrstudio.stats import item_analysis, reliability, similarity_pairs
from omrstudio.stats import test_summary as summarize  # noqa: E402

Q = [QuestionCfg(f"q{i}") for i in range(1, 6)]
KEY = {"A": ["A", "B", "C", "D", "A"]}


def g(ans, **kw):
    sc = ScoringCfg(**kw)
    return grade_sheet({f"q{i + 1}": a for i, a in enumerate(ans)}, "", Q, KEY, sc)


def test_basic_statuses():
    r = g(["A", "C", "", "AD", "A"])
    assert [i.status for i in r.items] == [CORRECT, WRONG, BLANK, MULTI, CORRECT]
    assert (r.score, r.possible, r.percent) == (2.0, 5.0, 40.0)
    assert (r.correct, r.wrong, r.blank, r.multi) == (2, 1, 1, 1)


def test_penalty_and_floor():
    r = g(["B", "C", "D", "A", "B"], penalty=0.25)
    assert r.score == 0.0  # 5 wrong = -1.25, floored at zero
    r = g(["B", "C", "D", "A", "B"], penalty=0.25, allow_negative=True)
    assert r.score == -1.25
    r = g(["A", "AB", "", "", ""], penalty=0.5, multi_policy="blank")
    assert r.score == 1.0  # multi treated as blank: no penalty


def test_bonus_drop_partial_weights():
    qs = [QuestionCfg("q1", points=2), QuestionCfg("q2", bonus=True), QuestionCfg("q3", dropped=True),
          QuestionCfg("q4", partial={"C": 0.5}), QuestionCfg("q5", mode="all")]
    key = {"A": ["A", "B", "C", "D", "AC"]}
    r = grade_sheet({"q1": "A", "q2": "", "q3": "", "q4": "C", "q5": "AC"}, "", qs, key, ScoringCfg())
    assert [i.status for i in r.items] == [CORRECT, BONUS, DROPPED, PARTIAL, CORRECT]
    assert r.score == 2 + 1 + 0.5 + 1 and r.possible == 5.0


def test_any_of_and_nokey():
    qs = [QuestionCfg("q1"), QuestionCfg("q2")]
    r = grade_sheet({"q1": "C", "q2": "A"}, "", qs, {"A": ["BC", ""]}, ScoringCfg())
    assert [i.status for i in r.items] == [CORRECT, NOKEY]
    assert r.possible == 1.0


def test_versions():
    keys = {"A": ["A"] * 5, "B": ["B"] * 5}
    sc = ScoringCfg(use_versions=True)
    r = grade_sheet({f"q{i}": "B" for i in range(1, 6)}, "B", Q, keys, sc)
    assert r.score == 5 and r.version == "B"
    r = grade_sheet({f"q{i}": "B" for i in range(1, 6)}, "A", Q, keys, sc)
    assert r.score == 0
    # a version without a key (or an unknown version) is never graded with another version's key
    for v in ("C", ""):
        r = grade_sheet({f"q{i}": "B" for i in range(1, 6)}, v, Q, keys, sc)
        assert r.possible == 0 and all(i.status == NOKEY for i in r.items)


def test_letter_grade():
    scale = [[90, "A"], [80, "B"], [70, "C"], [60, "D"], [50, "E"], [0, "F"]]
    assert [letter_grade(p, scale) for p in (95, 90, 89.99, 50, 49.9, 0)] == ["A", "A", "B", "E", "F", "F"]


def test_parse_key_text():
    ch = [(v, v) for v in "ABCDE"] + [("أ", "A"), ("ب", "B"), ("ج", "C"), ("د", "D")]
    assert parse_key_text("ABCDA", 5, ch) == ["A", "B", "C", "D", "A"]
    assert parse_key_text("a b c - e", 5, ch) == ["A", "B", "C", "", "E"]
    assert parse_key_text("1-A, 3-C, 5. B", 5, ch) == ["A", "", "C", "", "B"]
    assert parse_key_text("أ ب ج د", 4, ch) == ["A", "B", "C", "D"]
    assert parse_key_text("1-AC", 2, ch) == ["AC", ""]


def test_statistics():
    import numpy as np

    # perfect Guttman pattern -> high reliability, positive discrimination
    rows = [[1, 1, 1, 1], [1, 1, 1, 0], [1, 1, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0]]
    rel = reliability(np.array(rows, dtype=float))
    assert rel is not None and rel > 0.7
    qs = [QuestionCfg(f"q{i}") for i in range(1, 5)]
    key = {"A": ["A"] * 4}
    results = [grade_sheet({f"q{j + 1}": "A" if r[j] else "B" for j in range(4)}, "", qs, key, ScoringCfg())
               for r in rows]
    ia = item_analysis(results, qs, list("ABCD"))
    assert all(x["disc"] >= 0 for x in ia)
    assert abs(ia[0]["p"] - 0.8) < 1e-9
    ts = summarize(results, qs)
    assert ts["n"] == 5 and ts["items"] == 4


def test_similarity():
    rows = [(1, "a", list("ABCDDDDD"), [0, 0, 0, 0, 1, 1, 1, 1, ]),
            (2, "b", list("ABCDDDDD"), [0, 0, 0, 0, 1, 1, 1, 1]),
            (3, "c", list("ABCDABCD"), [0] * 8)]
    pairs = similarity_pairs(rows, min_shared=3, ratio=0.7)
    assert len(pairs) == 1 and {pairs[0]["a"], pairs[0]["b"]} == {1, 2} and pairs[0]["shared_wrong"] == 4


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("ok", name)
    print(f"{n} tests passed")
