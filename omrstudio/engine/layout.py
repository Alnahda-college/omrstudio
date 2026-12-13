"""Answer-sheet designer geometry.

One ``SheetSpec`` (what the teacher chose) is turned into one
``SheetGeometry`` (every mark on the page, in millimetres).  The same
geometry drives:

* the printable PDF / preview renderer (``render.py``),
* the OMRChecker ``template.json`` (bubble grid in 150-dpi page pixels),
* the corner-mark aligner targets and the review overlay.

Keeping a single source of truth guarantees that what is printed is exactly
what is read.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

DPI = 150
PX_PER_MM = DPI / 25.4

PAPERS = {"A4": (210.0, 297.0), "Letter": (215.9, 279.4)}
VALUES = list("ABCDEFGH")

CHOICE_STYLES = {
    "letters": list("ABCDEFGH"),
    "numbers": [str(i) for i in range(1, 9)],
    "arabic": ["أ", "ب", "ج", "د", "هـ", "و", "ز", "ح"],
    "tf_en": ["T", "F"],
    "tf_ar": ["ص", "خ"],
}

MARKER_OFFSET = 7.0  # mm from page edge to the marker's outer edge
MARKER_SIZE = 7.0
ORIENT_BAR = (19.0, 8.5, 24.0, 4.0)  # x, y, w, h (mm) right of the top-left marker
MARGIN_X = 12.0
TOP_Y = 17.0
BOTTOM_GAP = 18.0

SHEET_TEXT = {
    "en": {
        "name": "Name", "class": "Class", "date": "Date", "signature": "Signature",
        "student_id": "Student ID", "version": "Version", "instructions": "Instructions",
        "default_instructions": (
            "Use a dark pencil or a black/blue pen. Fill each bubble completely. "
            "Erase changes cleanly. Do not fold or staple this sheet."
        ),
        "correct": "Correct", "wrong": "Wrong",
    },
    "ar": {
        "name": "الاسم", "class": "الصف", "date": "التاريخ", "signature": "التوقيع",
        "student_id": "رقم الطالب", "version": "النموذج", "instructions": "التعليمات",
        "default_instructions": (
            "استخدم قلم رصاص داكنًا أو قلمًا أزرق/أسود. ظلّل الدائرة بالكامل. "
            "امسح أي تعديل جيدًا. لا تطوِ الورقة ولا تدبّسها."
        ),
        "correct": "صحيح", "wrong": "خطأ",
    },
}


class LayoutError(ValueError):
    """The requested sheet cannot be laid out (e.g. too many questions for one page)."""


@dataclass
class SheetSpec:
    title: str = "Answer Sheet"
    institution: str = ""
    paper: str = "A4"
    num_questions: int = 50
    num_choices: int = 5
    choice_style: str = "letters"  # letters | numbers | arabic | tf
    id_digits: int = 8
    versions: int = 0  # 0 = no version bubbles, else 2..6
    show_name: bool = True
    show_class: bool = True
    show_date: bool = True
    instructions: str = ""
    language: str = "en"  # language of the printed labels
    rtl: bool = False  # questions & choices flow right-to-left
    columns: int = 0  # 0 = automatic
    group_size: int = 5

    @classmethod
    def from_dict(cls, d: dict) -> "SheetSpec":
        known = {k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def to_dict(self) -> dict:
        return asdict(self)

    def choice_labels(self) -> list[str]:
        if self.choice_style == "tf":
            return CHOICE_STYLES["tf_ar" if self.language == "ar" else "tf_en"]
        return CHOICE_STYLES.get(self.choice_style, CHOICE_STYLES["letters"])[: self.num_choices]

    def effective_choices(self) -> int:
        return 2 if self.choice_style == "tf" else max(2, min(8, int(self.num_choices)))

    def version_labels(self) -> list[str]:
        style = "arabic" if self.choice_style == "arabic" else "letters"
        return CHOICE_STYLES[style][: self.versions]


@dataclass
class Bubble:
    cx: float
    cy: float
    d: float
    label: str
    field: str = ""
    value: str = ""
    kind: str = "question"  # question | id | version | example


@dataclass
class Text:
    x: float
    y: float
    w: float
    h: float
    text: str
    size: float = 9.0
    bold: bool = False
    align: str = "left"  # left | right | center
    color: str = "#000000"
    wrap: bool = False
    rtl: bool = False


@dataclass
class SheetGeometry:
    spec: SheetSpec
    width: float
    height: float
    scale: float = 1.0
    rects: list = field(default_factory=list)  # (x, y, w, h, style)
    lines: list = field(default_factory=list)  # (x1, y1, x2, y2, width_mm, color)
    texts: list = field(default_factory=list)
    bubbles: list = field(default_factory=list)
    examples: list = field(default_factory=list)  # (Bubble, style)
    field_blocks: dict = field(default_factory=dict)
    question_rects: dict = field(default_factory=dict)  # label -> (x, y, w, h) mm
    id_rect: tuple | None = None
    version_rect: tuple | None = None
    name_slot: tuple | None = None  # where a personalised name is printed
    class_slot: tuple | None = None
    rows_per_column: int = 0
    columns: int = 0


def marker_centers_mm(width: float, height: float) -> dict:
    c = MARKER_OFFSET + MARKER_SIZE / 2
    return {"tl": (c, c), "tr": (width - c, c), "br": (width - c, height - c), "bl": (c, height - c)}


def _estimate_text_height(text: str, width_mm: float, size_pt: float) -> float:
    if not text:
        return 0.0
    char_w = size_pt * 0.19  # average glyph width in mm for UI fonts
    per_line = max(8, int(width_mm / char_w))
    lines = 0
    for para in text.split("\n"):
        lines += max(1, math.ceil(len(para) / per_line))
    return lines * size_pt * 0.47 + 1.0


def build_geometry(spec: SheetSpec) -> SheetGeometry:
    """Lay the sheet out, shrinking density until every question fits on one page."""
    last_error = None
    for scale in (1.25, 1.12, 1.0, 0.9, 0.8, 0.72):
        try:
            return _layout(spec, scale)
        except LayoutError as e:
            last_error = e
    raise last_error or LayoutError("Layout failed")


def capacity_hint(spec: SheetSpec) -> int:
    """Largest question count that fits with the current options (for the designer UI)."""
    lo, hi = 1, 400
    probe = SheetSpec.from_dict(spec.to_dict())
    while lo < hi:
        mid = (lo + hi + 1) // 2
        probe.num_questions = mid
        try:
            build_geometry(probe)
            lo = mid
        except LayoutError:
            hi = mid - 1
    return lo


def _layout(spec: SheetSpec, s: float) -> SheetGeometry:
    W, H = PAPERS.get(spec.paper, PAPERS["A4"])
    txt = SHEET_TEXT.get(spec.language, SHEET_TEXT["en"])
    ar = spec.language == "ar"
    nq = max(1, int(spec.num_questions))
    nc = spec.effective_choices()
    labels = spec.choice_labels()[:nc]
    g = SheetGeometry(spec=spec, width=W, height=H, scale=s)

    # Corner anchor marks + orientation bar (lets us fix sheets scanned upside down)
    for (cx, cy) in marker_centers_mm(W, H).values():
        g.rects.append((cx - MARKER_SIZE / 2, cy - MARKER_SIZE / 2, MARKER_SIZE, MARKER_SIZE, "marker"))
    g.rects.append((*ORIENT_BAR, "marker"))

    content_w = W - 2 * MARGIN_X
    y = TOP_Y
    if spec.institution.strip():
        g.texts.append(Text(MARGIN_X, y, content_w, 5.5, spec.institution.strip(), 10, False, "center", "#333333", rtl=ar))
        y += 6.0
    g.texts.append(Text(MARGIN_X, y, content_w, 8, spec.title.strip() or "Answer Sheet", 15, True, "center", rtl=ar))
    y += 9.5

    # Name / class / date write-in lines
    slots = [(k, w) for k, w, on in (("name", 2.0, spec.show_name), ("class", 1.0, spec.show_class),
                                     ("date", 1.0, spec.show_date)) if on]
    if slots:
        y += 1.0
        total = sum(w for _, w in slots)
        gap = 6.0
        avail = content_w - gap * (len(slots) - 1)
        order = list(reversed(slots)) if ar else slots
        x = MARGIN_X
        for key, w in order:
            seg = avail * w / total
            label = txt[key] + ":"
            lw = max(12.0, len(label) * 2.0 + 3)
            if ar:
                g.texts.append(Text(x + seg - lw, y, lw, 7, label, 9.5, True, "right", rtl=True))
                line_x1, line_x2 = x, x + seg - lw - 1.5
            else:
                g.texts.append(Text(x, y, lw, 7, label, 9.5, True, "left"))
                line_x1, line_x2 = x + lw + 1.5, x + seg
            g.lines.append((line_x1, y + 6.2, line_x2, y + 6.2, 0.25, "#555555"))
            slot = (line_x1 + 1, y, line_x2 - line_x1 - 2, 6)
            if key == "name":
                g.name_slot = slot
            elif key == "class":
                g.class_slot = slot
            x += seg + gap
        y += 9.0
    g.lines.append((MARGIN_X, y, W - MARGIN_X, y, 0.3, "#999999"))
    y += 3.5
    band_top = y

    # ---- Student ID block -------------------------------------------------
    band_h = 0.0
    id_w = 0.0
    if spec.id_digits > 0:
        n = int(spec.id_digits)
        idp, idv, idd, pad = 6.0 * s, 5.3 * s, 4.3 * s, 2.5
        id_w = 2 * pad + n * idp
        id_h = 5.5 + 6.0 + 1.5 + 10 * idv + 1.5
        x0 = W - MARGIN_X - id_w if ar else MARGIN_X
        g.id_rect = (x0, band_top, id_w, id_h)
        g.rects.append((x0, band_top, id_w, id_h, "box"))
        g.texts.append(Text(x0, band_top + 0.5, id_w, 5, txt["student_id"], 8.5, True, "center", rtl=ar))
        bub_top = band_top + 5.5 + 6.0 + 1.5
        for c in range(n):
            cx = x0 + pad + c * idp + idp / 2
            g.rects.append((cx - (idp - 1.0) / 2, band_top + 5.5, idp - 1.0, 5.5, "boxlight"))
            for dgt in range(10):
                cy = bub_top + dgt * idv + idv / 2
                g.bubbles.append(Bubble(cx, cy, idd, str(dgt), f"id{c + 1}", str(dgt), "id"))
        first = (x0 + pad + idp / 2 - idd / 2, bub_top + idv / 2 - idd / 2)
        g.field_blocks["StudentID"] = {
            "origin": first, "bubblesGap": idv, "labelsGap": idp,
            "fieldLabels": [f"id1..{n}" if n > 1 else "id1"],
            "bubbleValues": [str(i) for i in range(10)], "direction": "vertical",
            "bubbleDimensions": (idd, idd),
        }
        band_h = id_h

    # ---- Right area: version block + instructions -------------------------
    if id_w:
        area_x0 = MARGIN_X if ar else MARGIN_X + id_w + 6.0
        area_w = content_w - id_w - 6.0
    else:
        area_x0, area_w = MARGIN_X, content_w
    cursor = area_w
    vx = None
    if spec.versions >= 2:
        nv = min(6, int(spec.versions))
        vp, vd = 7.0 * s, 4.6 * s
        vw = max(30.0, 5 + nv * vp)
        vh = 5.5 + vd + 4.5
        vx = area_x0 + area_w - vw if ar else area_x0
        g.version_rect = (vx, band_top, vw, vh)
        g.rects.append((vx, band_top, vw, vh, "box"))
        g.texts.append(Text(vx, band_top + 0.5, vw, 5, txt["version"], 8.5, True, "center", rtl=ar))
        start = vx + (vw - nv * vp) / 2
        cy = band_top + 5.5 + vd / 2 + 1.0
        vlabels = spec.version_labels()
        for i in range(nv):
            cx = start + i * vp + vp / 2
            g.bubbles.append(Bubble(cx, cy, vd, vlabels[i], "version", VALUES[i], "version"))
        g.field_blocks["Version"] = {
            "origin": (start + vp / 2 - vd / 2, cy - vd / 2), "bubblesGap": vp, "labelsGap": vp,
            "fieldLabels": ["version"], "bubbleValues": VALUES[:nv], "direction": "horizontal",
            "bubbleDimensions": (vd, vd),
        }
        band_h = max(band_h, vh)
        cursor = area_w - vw - 5.0

    instr = spec.instructions.strip() or txt["default_instructions"]
    ix_w = cursor
    ix0 = area_x0 if ar else area_x0 + (area_w - cursor)
    if ix_w > 30:
        th = _estimate_text_height(instr, ix_w - 4, 8)
        ih = 5.5 + th + 9.0
        g.rects.append((ix0, band_top, ix_w, ih, "boxlight"))
        g.texts.append(Text(ix0 + 2, band_top + 0.5, ix_w - 4, 5, txt["instructions"], 8.5, True,
                            "right" if ar else "left", rtl=ar))
        g.texts.append(Text(ix0 + 2, band_top + 5.5, ix_w - 4, th, instr, 8, False,
                            "right" if ar else "left", "#333333", wrap=True, rtl=ar))
        ey = band_top + 5.5 + th + 4.5
        # "Correct ●   Wrong ✓ ✗ ◐" example row
        items = [(txt["correct"] + ":", ["filled"]), (txt["wrong"] + ":", ["check", "cross", "dot", "half"])]
        left, right = ix0 + 2, ix0 + ix_w - 2

        def mirror(x: float, w: float) -> float:  # flow right-to-left for Arabic sheets
            return right - (x - left) - w if ar else x

        ex = left
        for label, styles in items:
            tw = len(label) * 1.9 + 3
            g.texts.append(Text(mirror(ex, tw), ey - 2.5, tw, 5, label, 8, True, "right" if ar else "left", rtl=ar))
            ex += tw
            for st in styles:
                g.examples.append((Bubble(mirror(ex, 5.2) + 2.6, ey, 4.2, "", kind="example"), st))
                ex += 6.2
            ex += 5
        band_h = max(band_h, ih)

    # ---- Answers ----------------------------------------------------------
    ans_top = band_top + band_h + 5.0
    ans_bottom = H - BOTTOM_GAP
    avail_h = ans_bottom - ans_top
    d, cp, rp, gg, nw = 4.6 * s, 6.4 * s, 6.0 * s, 2.4 * s, 8.0 * s
    gsz = max(1, int(spec.group_size))
    cw = nw + 1.5 + nc * cp
    max_cols = max(1, int((content_w + 4) // (cw + 4)))

    def rows_height(rows: int) -> float:
        return rows * rp + max(0, math.ceil(rows / gsz) - 1) * gg

    rows_fit = 0
    while rows_height(rows_fit + 1) <= avail_h:
        rows_fit += 1
    if rows_fit == 0 or nq > rows_fit * max_cols:
        raise LayoutError(
            f"{nq} questions do not fit on one page (max {rows_fit * max_cols} with these options)."
        )
    if spec.columns:
        cols = max(1, min(max_cols, int(spec.columns)))
        cols = max(cols, math.ceil(nq / rows_fit))
    else:
        cols = min(max_cols, max(math.ceil(nq / rows_fit), math.ceil(nq / 10)))
    rows = math.ceil(nq / cols)
    cols = math.ceil(nq / rows)
    free = content_w - cols * cw
    colgap = min(14.0, free / (cols - 1)) if cols > 1 else 0.0
    total_w = cols * cw + (cols - 1) * colgap
    x_start = MARGIN_X + (content_w - total_w) / 2
    g.rows_per_column, g.columns = rows, cols

    values_lr = VALUES[:nc] if not spec.rtl else list(reversed(VALUES[:nc]))
    labels_by_value = dict(zip(VALUES[:nc], labels))
    for c in range(cols):
        col_idx = (cols - 1 - c) if spec.rtl else c
        x = x_start + col_idx * (cw + colgap)
        q_first = c * rows
        q_last = min(nq, q_first + rows) - 1
        if q_first > q_last:
            continue
        if spec.rtl:
            num_rect_x, bub_x0 = x + cw - nw, x
        else:
            num_rect_x, bub_x0 = x, x + nw + 1.5
        group_start = None
        for i in range(q_first, q_last + 1):
            r = i - q_first
            yy = ans_top + r * rp + (r // gsz) * gg
            cy = yy + rp / 2
            label = f"q{i + 1}"
            g.texts.append(Text(num_rect_x, yy, nw - 0.8 if not spec.rtl else nw, rp, str(i + 1), 8.5 * max(s, 0.85),
                                True, "left" if spec.rtl else "right"))
            for k, val in enumerate(values_lr):
                cx = bub_x0 + k * cp + cp / 2
                g.bubbles.append(Bubble(cx, cy, d, labels_by_value[val], label, val, "question"))
            g.question_rects[label] = (x - 0.5, yy, cw + 1.0, rp)
            if r % gsz == 0:
                group_start = (i, cy)
            end_of_group = (r % gsz == gsz - 1) or i == q_last
            if end_of_group:
                gi, gcy = group_start
                name = f"Q{gi + 1}" if gi == i else f"Q{gi + 1}-{i + 1}"
                g.field_blocks[name] = {
                    "origin": (bub_x0 + cp / 2 - d / 2, gcy - d / 2), "bubblesGap": cp, "labelsGap": rp,
                    "fieldLabels": [f"q{gi + 1}..{i + 1}" if gi != i else f"q{gi + 1}"],
                    "bubbleValues": list(values_lr), "direction": "horizontal",
                    "bubbleDimensions": (d, d),
                }
                if i != q_last:
                    ly = yy + rp + gg / 2
                    g.lines.append((x, ly, x + cw, ly, 0.2, "#c8c8c8"))

    footer = f"{spec.title.strip()[:40]}  ·  {nq} Q  ·  OMR Studio"
    g.texts.append(Text(W / 2 - 45, H - 13.0, 90, 4.5, footer, 6.5, False, "center", "#777777"))
    return g


# --------------------------------------------------------------------------
# Template / layout-info generation (150-dpi page pixels)
# --------------------------------------------------------------------------

def _px(v: float) -> float:
    return v * PX_PER_MM


def build_template(g: SheetGeometry) -> dict:
    """OMRChecker template.json for this geometry."""
    page = [round(_px(g.width)), round(_px(g.height))]
    blocks = {}
    bubble_px = None
    for name, fb in g.field_blocks.items():
        bd = [max(4, round(_px(fb["bubbleDimensions"][0]))), max(4, round(_px(fb["bubbleDimensions"][1])))]
        if name.startswith("Q") and bubble_px is None:
            bubble_px = bd
        blocks[name] = {
            "origin": [round(_px(fb["origin"][0])), round(_px(fb["origin"][1]))],
            "bubblesGap": round(_px(fb["bubblesGap"]), 3),
            "labelsGap": round(_px(fb["labelsGap"]), 3),
            "fieldLabels": fb["fieldLabels"],
            "bubbleValues": fb["bubbleValues"],
            "direction": fb["direction"],
            "bubbleDimensions": bd,
        }
    template = {
        "pageDimensions": page,
        "bubbleDimensions": bubble_px or [27, 27],
        "preProcessors": [],
        "fieldBlocks": blocks,
        "emptyValue": "",
    }
    if "StudentID" in g.field_blocks:
        template["customLabels"] = {"StudentID": g.field_blocks["StudentID"]["fieldLabels"]}
    return template


def build_info(g: SheetGeometry) -> dict:
    """Extra metadata OMR Studio needs beyond template.json."""
    spec = g.spec
    nc = spec.effective_choices()
    rect_px = lambda r: [round(_px(v)) for v in r]  # noqa: E731
    bx, by, bw, bh = ORIENT_BAR
    return {
        "kind": "designed",
        "aligner": "markers",
        "page_px": [round(_px(g.width)), round(_px(g.height))],
        "markers_px": {k: [round(_px(x), 2), round(_px(y), 2)] for k, (x, y) in marker_centers_mm(g.width, g.height).items()},
        "marker_size_px": round(_px(MARKER_SIZE), 2),
        "orientation_px": rect_px((bx, by, bw, bh)),
        "orientation_rot_px": rect_px((g.width - bx - bw, g.height - by - bh, bw, bh)),
        "questions": [f"q{i + 1}" for i in range(spec.num_questions)],
        "choice_values": VALUES[:nc],
        "choice_labels": spec.choice_labels()[:nc],
        "id_field": "StudentID" if spec.id_digits > 0 else None,
        "id_digits": int(spec.id_digits),
        "version_field": "version" if spec.versions >= 2 else None,
        "version_values": VALUES[: spec.versions] if spec.versions >= 2 else [],
        "version_labels": spec.version_labels() if spec.versions >= 2 else [],
        "question_rects": {k: rect_px(v) for k, v in g.question_rects.items()},
        "id_rect": rect_px(g.id_rect) if g.id_rect else None,
        "version_rect": rect_px(g.version_rect) if g.version_rect else None,
        "bubble_inset": 0.18,
        "rtl": bool(spec.rtl),
    }
