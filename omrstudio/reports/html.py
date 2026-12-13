"""HTML report builders (rendered by QTextDocument for preview, printing and PDF)."""
from __future__ import annotations

import html
from datetime import date

from ..grading import BLANK, BONUS, CORRECT, MULTI, PARTIAL, WRONG
from ..i18n import is_rtl, tr
from ..settings import SETTINGS
from ..stats import category_summary, grade_distribution, histogram, item_analysis, similarity_pairs, test_summary
from .charts import PALETTE, bar_chart
from .data import ranked

GOOD, BAD, WARN = "#E2F5EA", "#FCE7E7", "#FFF2D6"
BLANK_BG = "#EDE7FE"  # unanswered (violet tint, as on the Review tab and in Results)
REPORTS = [
    ("summary", "Test summary", "stats", "Scores, averages, reliability, grade distribution and histogram"),
    ("items", "Item analysis", "chart", "Difficulty, discrimination and how often each option was chosen"),
    ("scores", "Student scores", "list", "Every student with score, percentage, grade and rank"),
    ("students", "Student reports", "student", "One page per student with their answers vs. the key"),
    ("objectives", "Learning objectives", "objectives", "Results by category / topic"),
    ("similarity", "Response similarity", "similar", "Pairs of students with unusually similar wrong answers"),
    ("changes", "Change log", "activity", "Every answer corrected by hand: who, when, from → to"),
]


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


def _dir() -> str:
    return "rtl" if is_rtl() else "ltr"


def _align() -> str:
    return "right" if is_rtl() else "left"


def page(title: str, body: str) -> str:
    return f"""<html><head><meta charset="utf-8"><style>
    body {{ font-family: 'Segoe UI', Tahoma, sans-serif; font-size: 9.5pt; color: #1d2433; }}
    h1 {{ font-size: 17pt; margin: 0 0 2px 0; }}
    h2 {{ font-size: 12.5pt; margin: 16px 0 6px 0; color: #1d2433; }}
    .muted {{ color: #6b7385; }}
    th {{ background-color: #EEF2F8; color: #3a4357; font-weight: 600; text-align: center; padding: 5px;
          border-bottom: 1px solid #c9d1df; }}
    td {{ padding: 4px 6px; border-bottom: 1px solid #e7eaf0; }}
    .num {{ text-align: center; }}
    .tag {{ font-size: 8pt; font-weight: 600; }}
    </style></head><body><div dir="{_dir()}">{body}</div></body></html>"""


def header(s, title: str) -> str:
    inst = SETTINGS["institution"] or ""
    bits = [s.class_name, s.exam.get("subject"), s.exam.get("exam_date")]
    meta = " · ".join(esc(b) for b in bits if b)
    return (f"<p class='muted' style='margin:0'>{esc(inst)}</p>" if inst else "") + \
           f"<h1>{esc(title)} — {esc(s.name)}</h1><p class='muted' style='margin-top:0'>{meta}" \
           f"{' · ' if meta else ''}{tr('Generated')} {date.today().isoformat()}</p>"


def table(headers: list, rows: list, widths: list | None = None, aligns: list | None = None,
          font_pt: float | None = None, pad: int = 4, table_width: str = "100%") -> str:
    """HTML table for QTextDocument. Cells may be (text, background colour). The header row repeats on every
    printed page (thead). ``widths`` must cover every column: QTextDocument squeezes the others otherwise."""
    cols = list(range(len(headers)))
    if is_rtl():
        cols = cols[::-1]  # QTextDocument tables do not mirror; lay them out right-to-left ourselves
    fs = f"font-size:{font_pt}pt;" if font_pt else ""

    def wid(c):
        return f" width='{widths[c]}'" if widths and widths[c] else ""

    out = [f"<table width='{table_width}' cellspacing='0' cellpadding='{pad}' style='border-collapse: collapse;'>"
           "<thead><tr>"]
    for c in cols:
        st = f" style='{fs}'" if fs else ""
        out.append(f"<th{wid(c)}{st}>{headers[c]}</th>")
    out.append("</tr></thead>")
    for row in rows:
        out.append("<tr>")
        for c in cols:
            cell = row[c]
            bg = None
            if isinstance(cell, tuple):
                cell, bg = cell
            style = (f"background-color:{bg};" if bg else "") + fs
            style = f" style='{style}'" if style else ""
            al = (aligns[c] if aligns else None) or "center"
            if al == "start":
                al = _align()
            out.append(f"<td align='{al}'{wid(c)}{style}>{cell}</td>")
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def _graded(s, version: str | None = None):
    sheets = s.graded_sheets()
    if version:
        sheets = [sh for sh in sheets if (s.grades[sh["id"]].version == version)]
    return sheets, [s.grades[sh["id"]] for sh in sheets]


def fmt(v, d=1):
    return "—" if v is None else f"{v:.{d}f}"


# ----------------------------------------------------------------- reports
def summary_report(s, resources: dict) -> str:
    sheets, results = _graded(s)
    if not results:
        return page(tr("Test summary"), header(s, tr("Test summary")) + f"<p>{tr('No graded sheets yet.')}</p>")
    ts = test_summary(results, s.questions)
    pc, sc = ts["percent"], ts["score"]
    rel = ts["reliability"]
    rows = [
        (tr("Students graded"), ts["n"]), (tr("Questions scored"), ts["items"]),
        (tr("Points possible"), f"{ts['possible']:g}"),
        (tr("Average"), f"{fmt(sc['mean'], 2)}  ({fmt(pc['mean'])}%)"),
        (tr("Median"), f"{fmt(sc['median'], 2)}  ({fmt(pc['median'])}%)"),
        (tr("Standard deviation"), f"{fmt(sc['sd'], 2)}  ({fmt(pc['sd'])}%)"),
        (tr("Highest / lowest"), f"{fmt(sc['max'], 2)} / {fmt(sc['min'], 2)}"),
        (tr("Range"), fmt(sc["range"], 2)),
        (tr("Reliability (KR-20)"), fmt(rel, 2) if rel is not None else "—"),
        (tr("Standard error of measurement"), fmt(ts["sem"], 2) if ts["sem"] is not None else "—"),
        (tr("Passed (≥ {p:g}%)", p=s.scoring.pass_percent), f"{ts['pass_n']}  ({ts['pass_rate']:.0f}%)"),
    ]
    body = header(s, tr("Test summary"))
    body += table([tr("Statistic"), tr("Value")], [[esc(a), esc(b)] for a, b in rows], ["55%", "45%"], ["start", "start"])
    if rel is not None:
        verdict = tr("good") if rel >= 0.7 else (tr("acceptable") if rel >= 0.5 else tr("low — consider reviewing items"))
        body += f"<p class='muted'>{tr('Reliability')}: {verdict}.</p>"
    hist = histogram([r.percent for r in results])
    resources["chart://hist"] = bar_chart([h[0] for h in hist], [h[1] for h in hist], title=tr("Score distribution (%)"),
                                          rtl=is_rtl())
    body += f"<h2>{tr('Score distribution')}</h2><p align='center'><img src='chart://hist' width='%%W%%'></p>"
    gd = grade_distribution([r.grade for r in results], s.scoring.grade_scale)
    colors = [PALETTE["good"] if i == 0 else (PALETTE["bad"] if i == len(gd) - 1 else PALETTE["bar"]) for i in range(len(gd))]
    resources["chart://grades"] = bar_chart([g for g, _ in gd], [n for _, n in gd], title=tr("Grade distribution"),
                                            colors=colors, height=280, rtl=is_rtl())
    body += f"<h2>{tr('Grades')}</h2><p align='center'><img src='chart://grades' width='%%W2%%'></p>"
    scale = sorted(s.scoring.grade_scale, key=lambda x: -float(x[0]))
    grows = []
    for (mn, g), (_, n) in zip(scale, gd):
        grows.append([esc(g), f"≥ {float(mn):g}%", n, f"{100 * n / len(results):.0f}%"])
    body += table([tr("Grade"), tr("From"), tr("Students"), tr("Share")], grows)
    cats = category_summary(results)
    if cats:
        body += f"<h2>{tr('By learning objective')}</h2>"
        body += table([tr("Objective"), tr("Class average"), tr("Lowest"), tr("Highest")],
                      [[esc(c["category"]), f"{c['mean_percent']:.1f}%", f"{c['min']:.0f}%", f"{c['max']:.0f}%"] for c in cats],
                      aligns=["start", None, None, None])
    return page(tr("Test summary"), body)


FLAG_TEXT = {"hard": ("Hard", WARN), "easy": ("Easy", GOOD), "negative": ("Negative discrimination", BAD),
             "low_disc": ("Low discrimination", WARN), "miskey": ("Check key", BAD),
             "nonfunctional": ("Unused option", "#EEF2F8"), "bonus": ("Bonus", "#EEF2F8")}


def items_report(s, resources: dict, version: str | None = None) -> str:
    sheets, results = _graded(s, version)
    body = header(s, tr("Item analysis") + (f" — {tr('Version')} {s.version_label(version)}" if version else ""))
    if not results:
        return page(tr("Item analysis"), body + f"<p>{tr('No graded sheets yet.')}</p>")
    choices = s.choice_values
    scope = s.scope_labels()  # questions left empty in the key are skipped
    ia = [x for x in item_analysis(results, s.questions, choices) if scope is None or x["label"] in scope]
    usable = [x for x in ia if not x["excluded"]]
    resources["chart://difficulty"] = bar_chart(
        [str(x["num"]) for x in usable], [round(x["p"] * 100) for x in usable], height=280,
        title=tr("Percent correct per question"), y_max=100, value_fmt=lambda v: f"{v:.0f}",
        colors=[PALETTE["bad"] if x["p"] < 0.3 else (PALETTE["good"] if x["p"] > 0.9 else PALETTE["bar"]) for x in usable],
        ref_lines=[(30, tr("hard < 30%"), PALETTE["bad"]), (90, tr("easy > 90%"), PALETTE["good"])], rtl=is_rtl())
    body += f"<p align='center'><img src='chart://difficulty' width='%%W%%'></p>"
    body += f"<p class='muted'>{tr('P = share correct · D = upper 27% minus lower 27% · r = point-biserial. Shaded option = key; amber option = chosen more than the key by top students.')}</p>"
    heads = ["#", tr("Key"), "P", "D", "r"] + [esc(s.choice_labels.get(c, c)) for c in choices] + [tr("Blank"), tr("Multi"), tr("Flags")]
    rows = []
    for x in ia:
        if x["excluded"]:
            rows.append([x["num"], "—", "", "", ""] + [""] * len(choices) + ["", "", esc(tr("Dropped") if x["reason"] == "dropped" else tr("No key"))])
            continue
        n = x["n"] or 1
        key = x["key"]
        cells = []
        for c in choices:
            pct = 100 * x["dist"].get(c, 0) / n
            bg = GOOD if c in key and not x["versions_differ"] else None
            if "miskey" in x["flags"] and c not in key and pct > 0 and bg is None:
                pass
            cells.append((f"{pct:.0f}%", bg))
        flags = ", ".join(tr(FLAG_TEXT[f][0]) for f in x["flags"])
        fbg = BAD if any(f in ("negative", "miskey") for f in x["flags"]) else (WARN if x["flags"] and "bonus" not in x["flags"] else None)
        disc_bg = BAD if x["disc"] < 0 else (WARN if x["disc"] < 0.2 else None)
        rows.append([x["num"], esc(s.display_answer(key) if not x["versions_differ"] else tr("varies")),
                     (f"{x['p']:.2f}", WARN if x["p"] < 0.3 else None), (f"{x['disc']:.2f}", disc_bg),
                     fmt(x["rpb"], 2) if x["rpb"] is not None else "—"] + cells +
                    [f"{100 * x['dist']['blank'] / n:.0f}%", f"{100 * x['dist']['multi'] / n:.0f}%", (esc(flags), fbg)])
    body += table(heads, rows)
    return page(tr("Item analysis"), body)


def scores_report(s, resources: dict) -> str:
    sheets, results = _graded(s)
    body = header(s, tr("Student scores"))
    rk = ranked(s)
    rows = []
    for sh in sorted(sheets, key=lambda x: (s.student_name(x) or x.get("student_code") or "").lower()):
        g = s.grades[sh["id"]]
        rows.append([rk.get(sh["id"], ""), esc(sh.get("student_code") or ""), esc(s.student_name(sh) or "—"),
                     f"{g.score:g} / {g.possible:g}", f"{g.percent:.1f}%", esc(g.grade),
                     (tr("Pass") if g.passed else tr("Fail"), GOOD if g.passed else BAD)])
    body += table([tr("Rank"), tr("Student ID"), tr("Name"), tr("Score"), "%", tr("Grade"), tr("Result")], rows,
                  aligns=[None, None, "start", None, None, None, None])
    missing = [sh for sh in s.sheets if not sh["is_key"] and sh["status"] == "error"]
    if missing:
        body += f"<p class='muted'>{tr('{n} sheet(s) could not be read and are not included.', n=len(missing))}</p>"
    if s.roster:
        seen = {sh.get("student_code") for sh in sheets}
        from ..session import norm_code

        seen_norm = {norm_code(c) for c in seen if c}
        absent = [st for code, st in s.roster.items() if code not in seen_norm]
        if absent:
            body += f"<h2>{tr('No sheet found for')}</h2><p>" + ", ".join(esc(f"{a['name']} ({a['code']})") for a in absent) + "</p>"
    return page(tr("Student scores"), body)


KEY_BG = "#E7EFFE"
ANSWER_BG = {CORRECT: GOOD, BONUS: GOOD, WRONG: BAD, MULTI: BAD, PARTIAL: WARN, BLANK: BLANK_BG}


def _status_text(s, sh) -> str:
    if sh["status"] == "error":
        return tr("Not readable")
    if s.scoring.use_versions and (sh.get("version") or "") not in s.key_versions():
        return tr("version not set")
    return tr("No answer key")


def results_table_report(s, resources: dict, sheet_ids: list, with_answers: bool = True, with_summary: bool = True,
                         with_key: bool = True, max_per_table: int = 30) -> str:
    """The Results grid as a printable report: one row per student (in the given order), optionally followed by
    every answer colour-coded like on screen (green right, red wrong, violet not answered)."""
    import statistics

    title = tr("Results")
    body = header(s, title)
    sheets = [s.by_id[i] for i in sheet_ids if i in s.by_id and not s.by_id[i]["is_key"]]
    if not sheets:
        return page(title, body + f"<p>{tr('No students to show.')}</p>")
    graded = [s.grades[sh["id"]] for sh in sheets if sh["id"] in s.grades]
    if with_summary and graded:
        pcts = [g.percent for g in graded]
        passed = sum(1 for g in graded if g.passed)
        stats = [(tr("Students"), str(len(sheets))), (tr("Graded"), str(len(graded))),
                 (tr("Average"), f"{statistics.mean(pcts):.1f}%"), (tr("Median"), f"{statistics.median(pcts):.1f}%"),
                 (tr("Highest"), f"{max(pcts):.0f}%"), (tr("Lowest"), f"{min(pcts):.0f}%"),
                 (tr("Pass rate"), f"{100 * passed / len(graded):.0f}%")]
        body += table([esc(a) for a, _ in stats], [[f"<b>{esc(b)}</b>" for _, b in stats]])
    show_section = bool(s.roster and any(st.get("section") for st in s.roster.values()))
    show_version = bool(s.scoring.use_versions and s.version_values())
    heads = ["#", tr("Student ID"), tr("Name")] + ([tr("Section")] if show_section else []) + \
            ([tr("Version")] if show_version else []) + \
            [tr("Score"), "%", tr("Grade"), tr("Result"), tr("Correct"), tr("Wrong"), tr("Blank")]
    aligns = [None, None, "start"] + [None] * (len(heads) - 3)
    rows = []
    for sh in sheets:
        g = s.grades.get(sh["id"])
        st = s.student_for(sh.get("student_code"))
        row = [sh["seq"], esc(sh.get("student_code") or "—"), esc(s.student_name(sh) or "—")]
        if show_section:
            row.append(esc((st or {}).get("section", "")))
        if show_version:
            row.append(esc(s.version_label(sh.get("version") or "") or "—"))
        if g:
            row += [f"<b>{g.score:g}</b> / {g.possible:g}", f"<b>{g.percent:.1f}%</b>", f"<b>{esc(g.grade)}</b>",
                    (tr("Pass") if g.passed else tr("Fail"), GOOD if g.passed else BAD), g.correct, g.wrong + g.multi,
                    g.blank]
        else:
            row += ["—", "—", "—", (esc(_status_text(s, sh)), WARN), "", "", ""]
        rows.append(row)
    body += f"<h2>{tr('Scores')}</h2>" + table(heads, rows, aligns=aligns, font_pt=8.5)
    if with_answers:
        qs = s.scoped_questions()  # questions left empty in the key are skipped
        versions = s.key_versions() if s.scoring.use_versions else s.key_versions()[:1]
        n_tables = max(1, -(-len(qs) // max_per_table))
        per_table = max(1, -(-len(qs) // n_tables))  # even blocks: 60 → 2 × 30, 40 → 2 × 20 (not 30 + 10)
        big = len(sheets) + len(versions) > 12  # a block fills most of a page: give each block its own page
        for start in range(0, len(qs), per_table):
            part = qs[start:start + per_table]
            brk = " style='page-break-before: always;'" if (start == 0 or big) else ""  # heading stays with table
            body += f"<h2{brk}>{tr('Answers')} — {tr('questions {a}–{b}', a=part[0][0] + 1, b=part[-1][0] + 1)}</h2>"
            heads = [tr("Student")] + [str(i + 1) for i, _ in part]
            arows = []
            if with_key:
                for v in versions:
                    key = s.keys.get(v) or []
                    name = tr("Key") + (f" {s.version_label(v)}" if len(versions) > 1 else "")
                    arows.append([(f"<b>{esc(name)}</b>", KEY_BG)] +
                                 [(f"<b>{esc(s.display_answer(key[i]) if i < len(key) else '')}</b>", KEY_BG)
                                  for i, _ in part])
            for sh in sheets:
                g = s.grades.get(sh["id"])
                who = s.student_name(sh) or sh.get("student_code") or tr("Sheet {n}", n=sh["seq"])
                cells = [esc(who)]
                for i, q in part:
                    if g:
                        it = g.items[i]
                        cells.append((esc(s.display_answer(it.answer) or "–"), ANSWER_BG.get(it.status)))
                    else:
                        cells.append(esc(s.display_answer(sh["answers"].get(q.label, "")) or "–"))
                arows.append(cells)
            # every column gets a width (QTextDocument squeezes columns without one); a shorter last block keeps
            # the same column sizes and a narrower table
            name_w, q_w = 22.0, 78.0 / per_table
            total = name_w + q_w * len(part)
            widths = [f"{100 * name_w / total:.2f}%"] + [f"{100 * q_w / total:.2f}%"] * len(part)
            body += table(heads, arows, widths=widths, aligns=["start"] + [None] * len(part), font_pt=8, pad=3,
                          table_width=f"{total:.1f}%")
        sw = "<span style='background-color:{c};'>&nbsp;&nbsp;&nbsp;&nbsp;</span>"
        body += (f"<p class='muted'>{sw.format(c=GOOD)} {tr('correct')} &nbsp; {sw.format(c=BAD)} {tr('wrong')} &nbsp; "
                 f"{sw.format(c=WARN)} {tr('partial credit')} &nbsp; {sw.format(c=BLANK_BG)} {tr('not answered')} "
                 f"&nbsp; {sw.format(c=KEY_BG)} {tr('answer key')}</p>")
    return page(title, body)


def student_page(s, sh, rank: int | None, n_total: int, resources: dict, with_image: bool = False,
                 new_page: bool = False) -> str:
    g = s.grades[sh["id"]]
    code = sh.get("student_code") or ""
    name = s.student_name(sh) or (f"{tr('Student')} {code}" if code else tr("Sheet {n}", n=sh["seq"]))
    inst = SETTINGS["institution"] or ""
    brk = " page-break-before: always;" if new_page else ""
    body = (f"<p class='muted' style='margin:0;{brk}'>{esc(inst)}</p>" if inst else "")
    body += f"<h1 style='{'' if inst else brk}'>{esc(name)}</h1><p class='muted' style='margin-top:0'>{esc(s.name)} · {tr('ID')} {esc(sh.get('student_code') or '—')}"
    if s.scoring.use_versions and sh.get("version"):
        body += f" · {tr('Version')} {esc(s.version_label(sh['version']))}"
    body += f" · {esc(s.exam.get('exam_date') or '')}</p>"
    color = "#178A55" if g.passed else "#D23B3B"
    rank_txt = f" · {tr('Rank')} {rank} / {n_total}" if (rank and SETTINGS["report_show_rank"]) else ""
    body += (f"<table cellpadding='8' style='background-color:#F3F6FB;' width='100%'><tr>"
             f"<td><span style='font-size:20pt; font-weight:700; color:{color}'>{g.percent:.0f}%</span></td>"
             f"<td>{tr('Score')}: <b>{g.score:g} / {g.possible:g}</b><br>{tr('Grade')}: <b>{esc(g.grade)}</b>{rank_txt}</td>"
             f"<td>{tr('Correct')}: <b>{g.correct}</b><br>{tr('Wrong')}: <b>{g.wrong + g.multi}</b> · {tr('Blank')}: <b>{g.blank}</b></td>"
             f"</tr></table>")
    if g.categories:
        body += f"<h2>{tr('By learning objective')}</h2>"
        body += table([tr("Objective"), tr("Points"), "%"],
                      [[esc(c), f"{e:g} / {p:g}", f"{(100 * e / p if p else 0):.0f}%"] for c, (e, p) in sorted(g.categories.items())],
                      aligns=["start", None, None])
    body += f"<h2>{tr('Answers')}</h2>"
    per_row = 3
    rows, cur = [], []
    scope = s.question_scope(sh.get("version") or "")
    for i, (q, it) in enumerate(zip(s.questions, g.items)):
        if scope is not None and q.label not in scope:
            continue  # not in the answer key: skipped
        mark = {CORRECT: "✓", WRONG: "✗", MULTI: "✗", BLANK: "–", BONUS: "★", PARTIAL: "½"}.get(it.status, "")
        bg = GOOD if it.status in (CORRECT, BONUS) else (BAD if it.status in (WRONG, MULTI) else
                                                         (WARN if it.status == PARTIAL else (BLANK_BG if it.status == BLANK else None)))
        ans = s.display_answer(it.answer) or "–"
        key = s.display_answer(it.key) or "–"
        cur += [(f"<b>{i + 1}</b>", bg), (esc(ans), bg), (esc(key), bg), (mark, bg)]
        if len(cur) == per_row * 4:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur + [""] * (per_row * 4 - len(cur)))
    heads = []
    for _ in range(per_row):
        heads += ["#", tr("Yours"), tr("Key"), ""]
    body += table(heads, rows)
    if with_image and sh.get("aligned"):
        key = f"sheet://{sh['id']}"
        try:
            from .annotate import annotated_image

            resources[key] = annotated_image(s, sh)
            body += f"<p align='center'><img src='{key}' width='%%W2%%'></p>"
        except Exception:
            pass
    return body


def students_report(s, resources: dict, sheet_ids: list | None = None, with_image: bool | None = None,
                    keep_order: bool = False) -> str:
    """One page per graded student. ``keep_order``: in the order of ``sheet_ids`` (else by name)."""
    sheets, results = _graded(s)
    if sheet_ids:
        sheets = [sh for sh in sheets if sh["id"] in sheet_ids]
    if not sheets:
        return page(tr("Student reports"), header(s, tr("Student reports")) + f"<p>{tr('No graded sheets yet.')}</p>")
    rk = ranked(s)
    imgs = SETTINGS["report_include_images"] if with_image is None else with_image
    parts = []
    if keep_order and sheet_ids:
        pos = {sid: i for i, sid in enumerate(sheet_ids)}
        ordered = sorted(sheets, key=lambda x: pos.get(x["id"], 0))
    else:
        ordered = sorted(sheets, key=lambda x: (s.student_name(x) or x.get("student_code") or "").lower())
    for i, sh in enumerate(ordered):
        parts.append(student_page(s, sh, rk.get(sh["id"]), len(results), resources, imgs, new_page=i > 0))
    return page(tr("Student reports"), "".join(parts))


def objectives_report(s, resources: dict) -> str:
    sheets, results = _graded(s)
    body = header(s, tr("Learning objectives"))
    cats = sorted({q.category for q in s.questions if q.category})
    if not cats:
        return page(tr("Learning objectives"), body + f"<p>{tr('No categories yet. On the Answer key tab, give questions a category / objective (e.g. Algebra, Grammar) to get sub-scores.')}</p>")
    summ = category_summary(results)
    resources["chart://cats"] = bar_chart([c["category"] for c in summ], [round(c["mean_percent"]) for c in summ],
                                          title=tr("Class average by objective (%)"), y_max=100, height=280, rtl=is_rtl(),
                                          value_fmt=lambda v: f"{v:.0f}")
    body += "<p align='center'><img src='chart://cats' width='%%W2%%'></p>"
    counts = {c: sum(1 for q in s.questions if q.category == c and not q.dropped) for c in cats}
    body += table([tr("Objective"), tr("Questions"), tr("Class average"), tr("Lowest"), tr("Highest")],
                  [[esc(c["category"]), counts.get(c["category"], 0), f"{c['mean_percent']:.1f}%", f"{c['min']:.0f}%",
                    f"{c['max']:.0f}%"] for c in summ], aligns=["start", None, None, None, None])
    body += f"<h2>{tr('Each student')}</h2>"
    rows = []
    for sh in sorted(sheets, key=lambda x: (s.student_name(x) or "").lower()):
        g = s.grades[sh["id"]]
        row = [esc(s.student_name(sh) or sh.get("student_code") or "")]
        for c in cats:
            e, p = g.categories.get(c, (0, 0))
            pct = 100 * e / p if p else 0
            row.append((f"{pct:.0f}%", GOOD if pct >= 75 else (BAD if pct < 50 else None)))
        rows.append(row)
    body += table([tr("Student")] + [esc(c) for c in cats], rows, aligns=["start"] + [None] * len(cats))
    return page(tr("Learning objectives"), body)


def similarity_report(s, resources: dict) -> str:
    sheets, results = _graded(s)
    body = header(s, tr("Response similarity"))
    body += f"<p class='muted'>{tr('Screening only: a high number of identical wrong answers can have innocent causes (same study group, a misleading question). Use it as a prompt to look closer, never as proof.')}</p>"
    rows_in = []
    idx = [i for i, _ in s.scoped_questions()]
    for sh in sheets:
        g = s.grades[sh["id"]]
        rows_in.append((sh["id"], s.display_name(sh), [g.items[i].answer for i in idx],
                        [g.items[i].status in (WRONG, MULTI) for i in idx]))
    pairs = similarity_pairs(rows_in, int(SETTINGS["similarity_min_shared"]), float(SETTINGS["similarity_ratio"]))
    if not pairs:
        return page(tr("Response similarity"), body + f"<p><b>{tr('No unusual pairs found.')}</b></p>")
    body += table([tr("Student A"), tr("Student B"), tr("Identical wrong answers"), tr("Share of wrong answers"),
                   tr("Identical answers overall")],
                  [[esc(p["a_name"]), esc(p["b_name"]), (p["shared_wrong"], WARN), f"{100 * p['ratio']:.0f}%",
                    p["same_answers"]] for p in pairs], aligns=["start", "start", None, None, None])
    return page(tr("Response similarity"), body)


def changes_report(s, resources: dict) -> str:
    body = header(s, tr("Change log"))
    rows = []
    by_id = s.by_id
    for c in s.db.changes_for_exam(s.exam_id):
        sh = by_id.get(c["sheet_id"])
        if not sh:
            continue
        field = c["field"]
        q_label = field
        for i, q in enumerate(s.questions):
            if q.label == field:
                q_label = f"Q{i + 1}"
                old, new = s.display_answer(c["old"]), s.display_answer(c["new"])
                break
        else:
            old, new = c["old"], c["new"]
            q_label = tr(field)
        rows.append([(c["at"] or "").replace("T", " ")[:16], esc(c["user"]), sh["seq"], esc(s.display_name(sh)),
                     esc(q_label), esc(old or "–"), esc(new or "–")])
    if not rows:
        return page(tr("Change log"), body + f"<p>{tr('No answers have been changed by hand.')}</p>")
    body += table([tr("When"), tr("User"), "#", tr("Student"), tr("Field"), tr("From"), tr("To")], rows,
                  aligns=[None, None, None, "start", None, None, None])
    return page(tr("Change log"), body)


BUILDERS = {"summary": summary_report, "items": items_report, "scores": scores_report, "students": students_report,
            "objectives": objectives_report, "similarity": similarity_report, "changes": changes_report}
