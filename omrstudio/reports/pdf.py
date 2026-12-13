"""PDF output: HTML reports via QTextDocument, per-student split files, annotated scans."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt, QUrl
from PySide6.QtGui import (QFont, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument, QTextOption)

from ..i18n import is_rtl
from ..paths import safe_filename


SCREEN_WIDTHS = {"%%W%%": "660", "%%W2%%": "560"}
PRINT_WIDTHS = {"%%W%%": "500", "%%W2%%": "430"}  # print layout is in points (A4 content is about 515 pt)


def sized(html: str, for_print: bool) -> str:
    for k, v in (PRINT_WIDTHS if for_print else SCREEN_WIDTHS).items():
        html = html.replace(k, v)
    return html


def make_document(html: str, resources: dict, for_print: bool = True) -> QTextDocument:
    html = sized(html, for_print)
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Segoe UI", 9))
    if is_rtl():
        opt = QTextOption()
        opt.setTextDirection(Qt.LayoutDirection.RightToLeft)
        doc.setDefaultTextOption(opt)
    for url, img in resources.items():
        doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(url), img)
    doc.setHtml(html)
    return doc


def html_to_pdf(html: str, resources: dict, path: str | Path, title: str = "", landscape: bool = False) -> None:
    writer = QPdfWriter(str(path))
    writer.setTitle(title)
    writer.setCreator("OMR Studio")
    writer.setResolution(300)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4),
                                     QPageLayout.Orientation.Landscape if landscape else QPageLayout.Orientation.Portrait,
                                     QMarginsF(14, 14, 14, 14), QPageLayout.Unit.Millimeter))
    doc = make_document(html, resources)
    doc.print_(writer)


def students_split(s, folder: str | Path, builder) -> int:
    """One PDF per student (named 'Name - ID.pdf')."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for sh in s.graded_sheets():
        resources = {}
        html = builder(s, resources, [sh["id"]])
        name = safe_filename(f"{s.student_name(sh) or tr_student()} - {sh.get('student_code') or sh['seq']}")
        html_to_pdf(html, resources, folder / f"{name}.pdf", title=name)
        n += 1
    return n


def tr_student():
    from ..i18n import tr

    return tr("Student")


def annotated_pdf(s, path: str | Path, sheet_ids: list | None = None) -> int:
    from .annotate import annotated_image

    writer = QPdfWriter(str(path))
    writer.setCreator("OMR Studio")
    writer.setTitle(s.name)
    writer.setResolution(150)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                                     QMarginsF(0, 0, 0, 0)))
    sheets = [sh for sh in s.graded_sheets() if sh.get("aligned") and (not sheet_ids or sh["id"] in sheet_ids)]
    sheets.sort(key=lambda x: (s.student_name(x) or x.get("student_code") or "").lower())
    p = QPainter(writer)
    n = 0
    try:
        for sh in sheets:
            try:
                img = annotated_image(s, sh)
            except Exception:
                continue
            if n:
                writer.newPage()
            page = QRectF(0, 0, writer.width(), writer.height())
            size = QSizeF(img.width(), img.height()).scaled(page.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRectF((page.width() - size.width()) / 2, (page.height() - size.height()) / 2, size.width(), size.height())
            p.drawImage(target, img)
            n += 1
    finally:
        p.end()
    return n
