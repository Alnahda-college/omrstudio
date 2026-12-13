"""Corner anchor-mark alignment for OMR Studio sheets.

Finds the four solid square marks printed in the page corners, maps them onto
their known template positions with a perspective transform (fixes skew,
scale, offset and mild perspective), then uses the orientation bar to detect
sheets that were fed upside down. Sideways scans are rotated first.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

CORNERS = ("tl", "tr", "br", "bl")


class AlignmentError(Exception):
    """Raised when a page cannot be aligned to the template."""

    def __init__(self, code: str, message: str, found: int = 0):
        super().__init__(message)
        self.code = code
        self.found = found


@dataclass
class AlignResult:
    image: np.ndarray
    corners: dict = field(default_factory=dict)  # detected marker centres (source px)
    rotated: int = 0  # degrees applied to the source before warping (0/90/180/270)
    skew_deg: float = 0.0
    method: str = "markers"


def _candidates(gray: np.ndarray, expected_side: float):
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, bw = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    bw = cv2.morphologyEx(bw, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    lo, hi = (expected_side * 0.45) ** 2, (expected_side * 2.4) ** 2
    out = []
    for c in contours:
        area = cv2.contourArea(c)
        if area < lo or area > hi:
            continue
        (cx, cy), (rw, rh), _ang = cv2.minAreaRect(c)
        if rw <= 0 or rh <= 0:
            continue
        aspect = rw / rh
        if aspect < 0.7 or aspect > 1.43:
            continue
        if area / (rw * rh) < 0.82:  # squares ~1.0, circles ~0.785
            continue
        hull = cv2.convexHull(c)
        if area / max(cv2.contourArea(hull), 1) < 0.9:
            continue
        x, y, w, h = cv2.boundingRect(c)
        fill = cv2.countNonZero(bw[y:y + h, x:x + w]) / float(w * h)
        if fill < 0.75:
            continue
        m = cv2.moments(c)
        if m["m00"]:
            cx, cy = m["m10"] / m["m00"], m["m01"] / m["m00"]
        out.append((cx, cy, float(np.sqrt(area))))
    return out


def find_markers(gray: np.ndarray, page_w: float, page_h: float, marker_px: float) -> dict:
    """Return {corner: (x, y)} in source pixels for the markers that were found."""
    h, w = gray.shape[:2]
    scale = 1.0
    longest = max(h, w)
    if longest > 1600:
        scale = 1600.0 / longest
        work = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        work = gray
    wh, ww = work.shape[:2]
    # Expected marker side in the work image: the page fills most of the scan.
    expected = marker_px / page_w * ww
    cands = _candidates(work, expected)
    if not cands:
        return {}
    targets = {"tl": (0, 0), "tr": (ww, 0), "br": (ww, wh), "bl": (0, wh)}
    zone_x, zone_y = ww * 0.35, wh * 0.30
    found = {}
    sides = []
    for key, (tx, ty) in targets.items():
        best, best_d = None, None
        for (cx, cy, side) in cands:
            if abs(cx - tx) > zone_x or abs(cy - ty) > zone_y:
                continue
            d = (cx - tx) ** 2 + (cy - ty) ** 2
            if best_d is None or d < best_d:
                best, best_d = (cx, cy, side), d
        if best:
            found[key] = best
            sides.append(best[2])
    if len(found) >= 3:
        med = float(np.median(sides))
        found = {k: v for k, v in found.items() if 0.6 * med <= v[2] <= 1.6 * med}
    return {k: (v[0] / scale, v[1] / scale) for k, v in found.items()}


def _sanity(corners: dict, targets: dict) -> bool:
    tl, tr, br, bl = (np.array(corners[k]) for k in CORNERS)
    top, bottom = np.linalg.norm(tr - tl), np.linalg.norm(br - bl)
    left, right = np.linalg.norm(bl - tl), np.linalg.norm(br - tr)
    if min(top, bottom, left, right) < 10:
        return False
    if not (0.85 < top / bottom < 1.18 and 0.85 < left / right < 1.18):
        return False
    aspect = ((top + bottom) / 2) / ((left + right) / 2)
    t_aspect = (targets["tr"][0] - targets["tl"][0]) / max(1e-6, targets["bl"][1] - targets["tl"][1])
    return abs(aspect / t_aspect - 1) < 0.15


def _warp(gray, corners, targets, page_w, page_h):
    keys = [k for k in CORNERS if k in corners]
    src = np.float32([corners[k] for k in keys])
    dst = np.float32([targets[k] for k in keys])
    size = (int(round(page_w)), int(round(page_h)))
    if len(keys) == 4:
        m = cv2.getPerspectiveTransform(src, dst)
        return cv2.warpPerspective(gray, m, size, flags=cv2.INTER_LINEAR, borderValue=255)
    m = cv2.getAffineTransform(src[:3], dst[:3])
    return cv2.warpAffine(gray, m, size, flags=cv2.INTER_LINEAR, borderValue=255)


def _region_mean(img, rect):
    x, y, w, h = (int(v) for v in rect)
    roi = img[max(0, y):y + h, max(0, x):x + w]
    return float(roi.mean()) if roi.size else 255.0


def _infer_fourth(corners: dict) -> dict:
    """Complete a parallelogram when exactly one marker is missing (torn/stapled corner)."""
    missing = [k for k in CORNERS if k not in corners]
    if len(missing) != 1:
        return corners
    c = {k: np.array(v, dtype=float) for k, v in corners.items()}
    m = missing[0]
    if m == "tl":
        p = c["tr"] + c["bl"] - c["br"]
    elif m == "tr":
        p = c["tl"] + c["br"] - c["bl"]
    elif m == "br":
        p = c["tr"] + c["bl"] - c["tl"]
    else:
        p = c["tl"] + c["br"] - c["tr"]
    out = dict(corners)
    out[m] = (float(p[0]), float(p[1]))
    return out


def align_markers(gray: np.ndarray, info: dict, manual_corners: dict | None = None,
                  auto_rotate: bool = True) -> AlignResult:
    page_w, page_h = info["page_px"]
    targets = {k: tuple(v) for k, v in info["markers_px"].items()}
    marker_px = float(info.get("marker_size_px", 41))

    if manual_corners:
        corners = {k: tuple(v) for k, v in manual_corners.items() if k in CORNERS}
        if len(corners) < 3:
            raise AlignmentError("manual", "Mark at least 3 corners to align this page manually.", len(corners))
        corners = _infer_fourth(corners)
        warped = _warp(gray, corners, targets, page_w, page_h)
        return AlignResult(warped, corners, 0, 0.0, "manual")

    attempts = []
    h, w = gray.shape[:2]
    portrait_page = page_h >= page_w
    if auto_rotate and (w > h * 1.12) == portrait_page:  # sideways scan
        attempts = [(cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE), 90), (gray, 0)]
    else:
        attempts = [(gray, 0)]

    best_found = 0
    for src, rot in attempts:
        corners = find_markers(src, page_w, page_h, marker_px)
        best_found = max(best_found, len(corners))
        if len(corners) == 3:
            corners = _infer_fourth(corners)
        if len(corners) < 4 or not _sanity(corners, targets):
            continue
        warped = _warp(src, corners, targets, page_w, page_h)
        if auto_rotate and info.get("orientation_px") and info.get("orientation_rot_px"):
            bar = _region_mean(warped, info["orientation_px"])
            bar_rot = _region_mean(warped, info["orientation_rot_px"])
            if bar_rot < bar - 40:  # orientation bar ended up bottom-right: page is upside down
                warped = cv2.rotate(warped, cv2.ROTATE_180)
                rot = (rot + 180) % 360
        tl, tr = np.array(corners["tl"]), np.array(corners["tr"])
        skew = float(np.degrees(np.arctan2(tr[1] - tl[1], tr[0] - tl[0])))
        return AlignResult(warped, {k: [float(v[0]), float(v[1])] for k, v in corners.items()}, rot, skew)

    raise AlignmentError(
        "markers",
        f"Found {best_found} of 4 corner marks. Make sure the whole page is scanned, "
        "including the black squares in each corner.",
        best_found,
    )


class FeatureAligner:
    """Align any scan to a reference image of the blank form (no corner marks needed).

    SIFT keypoints + Lowe's ratio test reject the ambiguous matches that the many
    identical bubbles of an answer sheet produce; a RANSAC homography is then
    sanity-checked (it must keep the page roughly page-sized and convex).
    Rotation-invariant, so upside-down and sideways scans also work.
    """

    WORK = 1100  # px: width used for feature detection

    def __init__(self, ref_gray: np.ndarray, page_w: int, page_h: int):
        self.page_w, self.page_h = int(page_w), int(page_h)
        ref = cv2.resize(ref_gray, (self.page_w, self.page_h), interpolation=cv2.INTER_AREA)
        self.s_ref = self.WORK / self.page_w
        small = cv2.resize(ref, None, fx=self.s_ref, fy=self.s_ref, interpolation=cv2.INTER_AREA)
        if hasattr(cv2, "SIFT_create"):
            self.det = cv2.SIFT_create(nfeatures=5000)
            self.norm = cv2.NORM_L2
        else:  # pragma: no cover - very old OpenCV
            self.det = cv2.ORB_create(6000)
            self.norm = cv2.NORM_HAMMING
        self.kp_r, self.des_r = self.det.detectAndCompute(small, None)
        if self.des_r is None or len(self.kp_r) < 20:
            raise AlignmentError("features", "The blank form has too little detail to match scans against.")

    def align(self, gray: np.ndarray) -> np.ndarray:
        return self.warp(gray, self.homography(gray))

    def warp(self, gray: np.ndarray, H: np.ndarray) -> np.ndarray:
        return cv2.warpPerspective(gray, H, (self.page_w, self.page_h), flags=cv2.INTER_LINEAR, borderValue=255)

    def homography(self, gray: np.ndarray) -> np.ndarray:
        """3 x 3 matrix that maps the scan onto the blank form's page (raises AlignmentError when it cannot)."""
        h, w = gray.shape[:2]
        s = self.WORK / max(1, min(w, h) if w > h else w)
        small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        kp, des = self.det.detectAndCompute(small, None)
        if des is None or len(kp) < 20:
            raise AlignmentError("features", "The scan is blank or too faint to match with the form.")
        pairs = cv2.BFMatcher(self.norm).knnMatch(des, self.des_r, k=2)
        good = [m for m, n in (p for p in pairs if len(p) == 2) if m.distance < 0.72 * n.distance]
        if len(good) < 15:
            raise AlignmentError("features", "This scan does not look like the blank form of this template.")
        src = np.float32([kp[m.queryIdx].pt for m in good]) / s
        dst = np.float32([self.kp_r[m.trainIdx].pt for m in good]) / self.s_ref
        H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
        if H is None or int(mask.sum()) < 12:
            raise AlignmentError("features", "The scan could not be matched reliably with the blank form.")
        corners = cv2.perspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2), H)
        area = cv2.contourArea(corners)
        ratio = area / float(self.page_w * self.page_h)
        if not (0.45 < ratio < 2.2) or not cv2.isContourConvex(corners.astype(np.float32)):
            raise AlignmentError("features", "The match with the blank form looks distorted. Try re-scanning the page.")
        return H


def warp_to_page(gray: np.ndarray, page_w: int, page_h: int) -> np.ndarray:
    return cv2.resize(gray, (int(page_w), int(page_h)), interpolation=cv2.INTER_AREA)
