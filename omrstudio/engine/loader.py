"""Load scanned pages from images, multi-page TIFFs and PDFs (Unicode-safe paths)."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".jfif"}
PDF_EXTS = {".pdf"}
SUPPORTED_EXTS = IMAGE_EXTS | PDF_EXTS


def is_supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_EXTS


def read_gray(path: str | Path) -> np.ndarray | None:
    data = np.fromfile(str(path), dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)


def write_image(path: str | Path, img: np.ndarray, quality: int = 88) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower() or ".jpg"
    params = [cv2.IMWRITE_JPEG_QUALITY, quality] if ext in (".jpg", ".jpeg") else []
    ok, buf = cv2.imencode(ext, img, params)
    if not ok:
        raise IOError(f"Could not encode image {path.name}")
    buf.tofile(str(path))


def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:  # older PyMuPDF
        import fitz
    return fitz


def _pdf_doc(path):
    return _fitz().open(str(path))


def count_pages(path: str | Path) -> int:
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if ext in PDF_EXTS:
            with _pdf_doc(path) as doc:
                return len(doc)
        if ext in (".tif", ".tiff"):
            return max(1, cv2.imcount(str(path))) if path.name.isascii() else len(_tiff_pages(path))
    except Exception:
        return 1
    return 1


def _tiff_pages(path: Path) -> list:
    data = np.fromfile(str(path), dtype=np.uint8)
    ok, pages = cv2.imdecodemulti(data, cv2.IMREAD_GRAYSCALE)
    if ok and pages:
        return list(pages)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    return [img] if img is not None else []


def _pdf_page_dpi(page) -> int:
    """Render scanned PDFs at their native image resolution (bounded)."""
    try:
        pw = page.rect.width
        best = 0
        for info in page.get_images(full=True):
            xref = info[0]
            w = page.parent.extract_image(xref)["width"]
            best = max(best, int(w * 72 / pw))
        if best:
            return max(100, min(300, best))
    except Exception:
        pass
    return 200


def iter_pages(path: str | Path):
    """Yield (page_index, gray ndarray) for every page in the file."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in PDF_EXTS:
        fitz = _fitz()
        with _pdf_doc(path) as doc:
            for i, page in enumerate(doc):
                dpi = _pdf_page_dpi(page)
                pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
                img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]
                yield i, img.copy()
        return
    if ext in (".tif", ".tiff"):
        for i, img in enumerate(_tiff_pages(path)):
            yield i, img
        return
    img = read_gray(path)
    if img is None:
        raise ValueError(f"'{path.name}' is not a readable image.")
    yield 0, img
