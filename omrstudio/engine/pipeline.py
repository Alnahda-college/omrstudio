"""Page processing pipeline: align -> measure bubbles -> classify -> interpret (answers, student ID, version).

Measurements are kept with each sheet, so ``LayoutRuntime.reclassify`` can re-judge a sheet with a new
sensitivity instantly, without the image.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .aligner import AlignmentError, FeatureAligner, align_markers, warp_to_page
from .lattice import refine_to_lattice, window_centres
from .omr_bridge import load_template
from .reader import classify_fields, measure, reading_params, template_bubbles
from .straighten import MAX_TILT_DEG, MIN_TILT_DEG, _tilt_matrix, lattice_tilt


@dataclass
class PageResult:
    ok: bool
    error_code: str = ""
    error: str = ""
    aligned: np.ndarray | None = None
    answers: dict = field(default_factory=dict)
    student_code: str = ""
    id_status: str = "none"  # none | ok | blank | partial | multi
    version: str = ""
    version_status: str = "none"  # none | ok | blank | multi
    fields: dict = field(default_factory=dict)  # label -> compact field result
    meta: dict = field(default_factory=dict)


class LayoutRuntime:
    """Everything needed to read pages of one sheet layout (one per worker thread)."""

    def __init__(self, folder: str | Path, info: dict):
        self.folder = Path(folder)
        self.info = info
        kind_designed = info.get("kind") == "designed"
        processing = tuple(info["page_px"]) if kind_designed else None
        self.template = load_template(self.folder, processing_size=processing)
        self._apply_offsets(info.get("bubble_offsets") or {})
        self.page_w, self.page_h = (int(v) for v in self.template.page_dimensions)
        self.bubbles = template_bubbles(self.template)
        self.questions = info.get("questions") or self._guess_questions()
        id_field = info.get("id_field")
        if id_field and id_field in self.template.custom_labels:
            self.id_labels = list(self.template.custom_labels[id_field])
        elif id_field and id_field in self.bubbles:
            self.id_labels = [id_field]
        else:
            self.id_labels = []
        vf = info.get("version_field")
        self.version_label = vf if vf and vf in self.bubbles else None
        self.page_check = bool(info.get("page_check", kind_designed))
        self._features = None
        self._blocks = None
        self._block_names: list[str] = []

    def _apply_offsets(self, offsets: dict):
        """Move bubbles onto unevenly spaced printed columns/rows (measured by snap-to-bubbles)."""
        for block in self.template.field_blocks:
            off = offsets.get(block.name)
            if not off:
                continue
            dx, dy = off.get("dx") or [], off.get("dy") or []
            vertical = off.get("dir") == "vertical"
            for i, strip in enumerate(block.traverse_bubbles):
                for j, b in enumerate(strip):
                    col, row = (i, j) if vertical else (j, i)
                    b.x = int(round(b.x + (dx[col] if col < len(dx) else 0.0)))
                    b.y = int(round(b.y + (dy[row] if row < len(dy) else 0.0)))

    def _guess_questions(self):
        import re

        labels = [lbl for lbl in self.bubbles if re.fullmatch(r"[qQ]\d+", lbl)]
        labels += [c for c in getattr(self.template, "custom_labels", {}) if re.fullmatch(r"[qQ]\d+", c)]
        return sorted(set(labels), key=lambda s: int(s[1:]))

    # ------------------------------------------------------------------
    def _window_blocks(self):
        if self._blocks is None:
            self._blocks, self._block_names = window_centres(self.template, names=True)
        return self._blocks

    def _refine(self, page: np.ndarray):
        """Fine alignment on the printed bubbles; whatever goes wrong there, the sheet is still read."""
        try:
            return refine_to_lattice(page, self._window_blocks())
        except Exception:
            return None, {"applied": False, "reason": "error"}

    def _lattice_start(self, gray: np.ndarray) -> np.ndarray:
        """Scan -> page by size alone, straightened by the tilt of the bubble rows (start of a placement by bubbles)."""
        h, w = gray.shape[:2]
        S = np.diag([self.page_w / float(w), self.page_h / float(h), 1.0])
        try:
            t = lattice_tilt(cv2.resize(gray, (self.page_w, self.page_h), interpolation=cv2.INTER_AREA))
        except cv2.error:
            t = None
        if t is not None and MIN_TILT_DEG <= max(abs(t[0]), abs(t[1])) <= MAX_TILT_DEG:
            S = _tilt_matrix(t[0], t[1], self.page_w, self.page_h) @ S
        return S

    def _meta(self, how: str, lat: dict) -> dict:
        """Alignment meta; blocks printed a row/column away from the layout are named (see lattice._offgrid)."""
        lat = dict(lat)
        if lat.get("offgrid"):
            names = getattr(self, "_block_names", [])
            by_name = {b.name: b for b in self.template.field_blocks}
            out = []
            for i, cols, rows, own, cover in lat["offgrid"]:
                name = names[i] if i < len(names) else ""
                labels = list(getattr(by_name.get(name), "parsed_field_labels", []) or [])
                out.append({"block": name, "id": name == self.info.get("id_field") or name in self.id_labels,
                            "first": labels[0] if labels else "", "last": labels[-1] if labels else "",
                            "cols": int(cols), "rows": int(rows), "own": own, "cover": cover})
            lat["offgrid"] = out
        return {"align": how, "lattice": lat}

    def align(self, gray: np.ndarray, name: str = "page", manual_corners: dict | None = None,
              auto_rotate: bool = True, refine: bool = True):
        aligner = self.info.get("aligner", "template")
        if manual_corners or aligner == "markers":
            info = self.info
            if "markers_px" not in info:
                if not manual_corners:
                    raise AlignmentError("config", "This layout has no corner-mark positions.")
                w, h = self.page_w, self.page_h  # hand-picked page corners map to the page corners
                info = {**info, "markers_px": {"tl": [0, 0], "tr": [w - 1, 0], "br": [w - 1, h - 1], "bl": [0, h - 1]},
                        "page_px": [w, h]}
            res = align_markers(gray, info, manual_corners, auto_rotate)
            return res.image, {"align": res.method, "rotated": res.rotated, "skew": round(res.skew_deg, 2),
                               "corners": res.corners}
        if aligner == "none":
            return warp_to_page(gray, self.page_w, self.page_h), {"align": "resize"}
        if aligner == "features":
            if self._features is None:
                from .loader import read_gray

                ref = read_gray(self.folder / "reference.png")
                if ref is None:
                    raise AlignmentError("config", "The reference image of the blank form is missing.")
                self._features = FeatureAligner(ref, self.page_w, self.page_h)
            failure, aligned, lat = None, None, {}
            try:
                H = self._features.homography(gray)
            except AlignmentError as e:
                if not refine:
                    raise
                H, failure = None, e
            if H is not None:
                aligned = self._features.warp(gray, H)
                if not refine:
                    return aligned, {"align": "features"}
                H2, lat = self._refine(aligned)
                if H2 is not None:
                    return self._features.warp(gray, H2 @ H), self._meta("features", lat)  # one resampling only
                if not lat.get("lost"):
                    return aligned, self._meta("features", lat)
            # the keypoints failed, or left the page where even the global search could not place it: place it on
            # its printed bubbles alone, starting from the scan scaled to the page and straightened
            S = self._lattice_start(gray)
            H3, lat3 = self._refine(self._features.warp(gray, S))
            if H3 is not None or lat3.get("reason") == "already aligned":
                M = S if H3 is None else H3 @ S
                return self._features.warp(gray, M), self._meta("lattice", lat3)
            if failure is not None:
                raise failure
            return aligned, self._meta("features", lat)
        ops = self.template.image_instance_ops
        out = ops.apply_preprocessors(name, gray, self.template)
        if out is None:
            raise AlignmentError("template", "The page could not be aligned with this template "
                                             "(page edges or markers were not found).")
        return warp_to_page(out, self.page_w, self.page_h), {"align": "omrchecker"}

    def process(self, gray: np.ndarray, name: str = "page", params: dict | None = None,
                manual_corners: dict | None = None, auto_rotate: bool = True, refine: bool = True) -> PageResult:
        try:
            aligned, meta = self.align(gray, name, manual_corners, auto_rotate, refine)
        except AlignmentError as e:
            return PageResult(False, e.code, str(e))
        except Exception as e:  # OMRChecker pre-processors can fail on unusual pages
            return PageResult(False, "align", f"The page could not be aligned: {e}")
        measured, rmeta = measure(aligned, self.template, float(self.info.get("bubble_inset", 0.0)))
        meta.update(rmeta)
        res = PageResult(True, aligned=aligned, meta=meta)
        res.fields = classify_fields(measured, meta, self.bubbles, params or reading_params(), self.page_check)
        for k, v in self.interpret(res.fields).items():
            setattr(res, k, v)
        return res

    def reclassify(self, fields: dict, meta: dict, params: dict) -> tuple[dict, dict]:
        """Re-judge stored measurements with new parameters -> (fields, interpretation)."""
        new_fields = classify_fields(fields, meta, self.bubbles, params, self.page_check)
        return new_fields, self.interpret(new_fields)

    def interpret(self, fields: dict) -> dict:
        """Answers, student ID and version from classified fields."""

        def count(label):
            f = fields.get(label)
            return int(f.get("n", len(f.get("v", "")))) if f else 0

        def value_of(label: str) -> str:
            if label in fields:  # multi-marks in canonical order (RTL sheets store bubbles mirrored)
                return "".join(sorted(fields[label]["v"]))
            if label in self.template.custom_labels:  # concatenated multi-column answers
                return "".join(fields[p]["v"] for p in self.template.custom_labels[label] if p in fields)
            return ""

        out = {"answers": {q: value_of(q) for q in self.questions}, "student_code": "", "id_status": "none",
               "version": "", "version_status": "none"}
        if self.id_labels:
            parts = []
            for lbl in self.id_labels:
                n = count(lbl)
                parts.append(fields[lbl]["v"] if n == 1 else ("?" if n == 0 else "*"))
            code = "".join(parts).strip("?")
            out["student_code"] = code
            out["id_status"] = ("blank" if not code else "multi" if "*" in code else
                                "partial" if "?" in code else "ok")
        if self.version_label and self.version_label in fields:
            n = count(self.version_label)
            out["version"] = fields[self.version_label]["v"] if n == 1 else ""
            out["version_status"] = "ok" if n == 1 else ("blank" if n == 0 else "multi")
        return out


_local = threading.local()


def runtime_for(folder: str | Path, info: dict, stamp: str = "") -> LayoutRuntime:
    """Thread-local cache of LayoutRuntime objects (OMRChecker templates hold per-run state)."""
    cache = getattr(_local, "cache", None)
    if cache is None:
        cache = _local.cache = {}
    key = (str(folder), stamp)
    rt = cache.get(key)
    if rt is None:
        rt = cache[key] = LayoutRuntime(folder, info)
    return rt
