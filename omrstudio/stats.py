"""Test statistics & item analysis (classical test theory), similarity screening."""
from __future__ import annotations

import math
from collections import Counter

import numpy as np

from .grading import BLANK, BONUS, CORRECT, DROPPED, MULTI, NOKEY, PARTIAL, WRONG


def describe(values: list[float]) -> dict:
    v = np.array(values, dtype=float)
    if v.size == 0:
        return {"n": 0}
    mode_val, mode_n = Counter(np.round(v, 2)).most_common(1)[0]
    return {
        "n": int(v.size), "mean": float(v.mean()), "median": float(np.median(v)),
        "mode": float(mode_val) if mode_n > 1 else None,
        "sd": float(v.std()), "sd_sample": float(v.std(ddof=1)) if v.size > 1 else 0.0,
        "min": float(v.min()), "max": float(v.max()), "range": float(v.max() - v.min()),
        "q1": float(np.percentile(v, 25)), "q3": float(np.percentile(v, 75)),
    }


def reliability(item_scores: np.ndarray) -> float | None:
    """Cronbach's alpha (= KR-20 for right/wrong items) from a students x items score matrix."""
    if item_scores.ndim != 2 or item_scores.shape[0] < 2 or item_scores.shape[1] < 2:
        return None
    k = item_scores.shape[1]
    total_var = item_scores.sum(axis=1).var()
    if total_var <= 0:
        return None
    return float(k / (k - 1) * (1 - item_scores.var(axis=0).sum() / total_var))


def histogram(percents: list[float], bins: int = 10) -> list[tuple[str, int]]:
    edges = [i * 100 / bins for i in range(bins + 1)]
    counts = [0] * bins
    for p in percents:
        i = min(bins - 1, int(p // (100 / bins)))
        counts[max(0, i)] += 1
    return [(f"{int(edges[i])}–{int(edges[i + 1])}", counts[i]) for i in range(bins)]


def grade_distribution(grades: list[str], scale: list) -> list[tuple[str, int]]:
    c = Counter(grades)
    letters = [str(x[1]) for x in sorted(scale, key=lambda x: -float(x[0]))]
    return [(g, c.get(g, 0)) for g in letters]


def item_analysis(results: list, questions: list, choices: list[str]) -> list[dict]:
    """results: list of GradeResult (one per graded student). Returns one dict per question."""
    n = len(results)
    if n == 0:
        return []
    totals = np.array([r.score for r in results], dtype=float)
    order = np.argsort(-totals, kind="stable")
    g = max(1, int(round(0.27 * n)))
    upper, lower = set(order[:g].tolist()), set(order[-g:].tolist())
    out = []
    for qi, q in enumerate(questions):
        items = [r.items[qi] for r in results]
        statuses = [it.status for it in items]
        if all(s in (DROPPED, NOKEY) for s in statuses):
            out.append({"label": q.label, "num": qi + 1, "excluded": True, "reason": statuses[0] if statuses else NOKEY})
            continue
        correct = np.array([1.0 if s in (CORRECT, BONUS) else (0.5 if s == PARTIAL else 0.0) for s in statuses])
        earned = np.array([it.earned for it in items], dtype=float)
        p = float(correct.mean())
        pu = float(np.mean([correct[i] for i in upper])) if upper else 0.0
        pl = float(np.mean([correct[i] for i in lower])) if lower else 0.0
        rest = totals - earned
        rpb = None
        if correct.std() > 0 and rest.std() > 0:
            rpb = float(np.corrcoef(correct, rest)[0, 1])
        dist = Counter()
        for it in items:
            a = it.answer or ""
            if not a:
                dist["blank"] += 1
            elif len(a) > 1 and it.status != CORRECT:
                dist["multi"] += 1
            else:
                dist[a] += 1
        keys = Counter(it.key for it in items if it.key)
        key = keys.most_common(1)[0][0] if keys else ""
        upper_choice = Counter(items[i].answer for i in upper if items[i].answer)
        flags = []
        if statuses[0] == BONUS:
            flags.append("bonus")
        else:
            if p < 0.30:
                flags.append("hard")
            if p > 0.90:
                flags.append("easy")
            disc = pu - pl
            if disc < 0:
                flags.append("negative")
            elif disc < 0.20 and n >= 10:
                flags.append("low_disc")
            if key and len(keys) == 1 and upper_choice:
                top, top_n = upper_choice.most_common(1)[0]
                if top not in key and top_n > upper_choice.get(key, 0):
                    flags.append("miskey")
            unused = [c for c in choices if c not in key and dist.get(c, 0) == 0]
            if unused and n >= 10:
                flags.append("nonfunctional")
        out.append({
            "label": q.label, "num": qi + 1, "excluded": False, "key": key, "versions_differ": len(keys) > 1,
            "p": p, "p_upper": pu, "p_lower": pl, "disc": pu - pl, "rpb": rpb,
            "dist": {c: dist.get(c, 0) for c in choices} | {"blank": dist.get("blank", 0), "multi": dist.get("multi", 0)},
            "n": n, "flags": flags, "category": q.category, "points": q.points,
            "correct_n": int(sum(1 for s in statuses if s in (CORRECT, BONUS))),
            "wrong_n": int(sum(1 for s in statuses if s == WRONG)),
            "blank_n": int(sum(1 for s in statuses if s == BLANK)),
            "multi_n": int(sum(1 for s in statuses if s == MULTI)),
        })
    return out


def test_summary(results: list, questions: list) -> dict:
    scores = [r.score for r in results]
    percents = [r.percent for r in results]
    d = describe(percents)
    ds = describe(scores)
    graded_idx = [i for i, q in enumerate(questions)
                  if results and results[0].items[i].status not in (DROPPED, NOKEY)]
    matrix = np.array([[r.items[i].earned for i in graded_idx] for r in results], dtype=float) if results else np.zeros((0, 0))
    rel = reliability(matrix) if matrix.size else None
    sem = ds.get("sd", 0) * math.sqrt(1 - rel) if rel is not None and 0 <= rel <= 1 else None
    possible = results[0].possible if results else 0
    return {
        "n": len(results), "items": len(graded_idx), "possible": possible,
        "score": ds, "percent": d, "reliability": rel, "sem": sem,
        "pass_n": sum(1 for r in results if r.passed),
        "pass_rate": (100.0 * sum(1 for r in results if r.passed) / len(results)) if results else 0.0,
    }


def category_summary(results: list) -> list[dict]:
    agg: dict = {}
    for r in results:
        for name, (e, p) in r.categories.items():
            a = agg.setdefault(name, {"earned": 0.0, "possible": 0.0, "percents": []})
            a["earned"] += e
            a["possible"] += p
            a["percents"].append(100.0 * e / p if p else 0.0)
    out = []
    for name, a in sorted(agg.items()):
        out.append({"category": name, "mean_percent": float(np.mean(a["percents"])) if a["percents"] else 0.0,
                    "min": float(np.min(a["percents"])) if a["percents"] else 0.0,
                    "max": float(np.max(a["percents"])) if a["percents"] else 0.0})
    return out


def similarity_pairs(rows: list[tuple], min_shared: int = 5, ratio: float = 0.75) -> list[dict]:
    """Screen for unusually similar answer patterns.

    rows: [(sheet_id, display_name, [answers...], [is_wrong...])]. A pair is reported when the
    two students share at least ``min_shared`` identical *wrong* answers and those make up at
    least ``ratio`` of the smaller student's wrong answers.
    """
    if len(rows) < 2:
        return []
    k = max(len(r[2]) for r in rows)
    codes: dict = {}
    A = np.zeros((len(rows), k), dtype=np.int32)
    Wm = np.zeros((len(rows), k), dtype=bool)
    for i, (_, _, ans, wrong) in enumerate(rows):
        for j, a in enumerate(ans):
            A[i, j] = codes.setdefault(a, len(codes) + 1) if a else 0
            Wm[i, j] = bool(wrong[j]) and bool(a)
    n_wrong = Wm.sum(axis=1)
    out = []
    for i in range(len(rows) - 1):
        same = (A[i + 1:] == A[i]) & Wm[i + 1:] & Wm[i]
        shared = same.sum(axis=1)
        for off in np.nonzero(shared >= min_shared)[0]:
            j = i + 1 + int(off)
            denom = max(1, min(n_wrong[i], n_wrong[j]))
            r = shared[off] / denom
            if r >= ratio:
                same_all = int(((A[i] == A[j]) & (A[i] > 0)).sum())
                out.append({"a": rows[i][0], "a_name": rows[i][1], "b": rows[j][0], "b_name": rows[j][1],
                            "shared_wrong": int(shared[off]), "ratio": float(r), "same_answers": same_all})
    return sorted(out, key=lambda d: (-d["shared_wrong"], -d["ratio"]))
