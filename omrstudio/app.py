"""Application bootstrap: logging, settings, language/theme, database, friendly crash handling."""
from __future__ import annotations

import logging
import os
import sys
import traceback
from datetime import date
from logging.handlers import RotatingFileHandler


def _setup_logging():
    from .paths import log_dir

    if sys.stdout is None:  # windowed build: give libraries somewhere harmless to write
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    handler = RotatingFileHandler(log_dir() / "omrstudio.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    logging.getLogger("src.logger").setLevel(logging.WARNING)


def _excepthook(exc_type, exc, tb):
    logging.getLogger("omrstudio").error("Unhandled error:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        from .i18n import tr
        from .paths import log_dir

        if QApplication.instance():
            box = QMessageBox(QApplication.activeWindow())
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(tr("Something went wrong"))
            box.setText(tr("OMR Studio hit an unexpected problem, but your data is safe."))
            box.setInformativeText(tr("You can keep working. If it happens again, send the log file to support:") +
                                   f"\n{log_dir() / 'omrstudio.log'}")
            box.exec()
    except Exception:
        pass


def _daily_backup(db, settings):
    if not settings.get("auto_backup"):
        return
    folder = settings.data_dir() / "Backups"
    today = date.today().strftime("%Y%m%d")
    if folder.exists() and any(p.name.startswith(f"omrstudio-{today}") for p in folder.glob("omrstudio-*.db")):
        return
    db.backup(folder, int(settings.get("backup_keep") or 10))


def selftest() -> int:
    """`OMR Studio.exe --selftest`: verify the engine, PDF and Excel stack and the scanner helper without a window.

    Writes a report to %LOCALAPPDATA%\\OMR Studio\\logs\\selftest.txt (exit code 0 = all good).
    """
    import json
    import random
    import tempfile
    from pathlib import Path

    from .paths import log_dir

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    report = {"ok": False}
    try:
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication(sys.argv[:1])  # noqa: F841
        from .demo import fill_sheet, qimage_to_gray, random_key, scanner_distort, student_answers
        from .engine.layout import SheetSpec, build_geometry, build_info, build_template
        from .engine.loader import iter_pages
        from .engine.pipeline import LayoutRuntime
        from .engine.render import export_pdf, render_image

        rng = random.Random(1)
        spec = SheetSpec(num_questions=30, num_choices=4, id_digits=6, versions=2)
        g = build_geometry(spec)
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "layout"
            folder.mkdir()
            (folder / "template.json").write_text(json.dumps(build_template(g)), encoding="utf-8")
            rt = LayoutRuntime(folder, build_info(g))
            key = random_key(30, 4, rng)
            truth = student_answers(key, 4, 0.8, rng, 0, 0)
            img = fill_sheet(qimage_to_gray(render_image(g, dpi=200)), g, 200, truth, "123456", "B", rng)
            res = rt.process(scanner_distort(img, rng, 1.0, upside_down=True), "selftest")
            report["read_ok"] = res.ok and res.answers == truth and res.student_code == "123456" and res.version == "B"
            import cv2  # the template editor straightens a crooked scan of the user's own form

            from .engine.straighten import lattice_tilt, straighten_page

            blank = qimage_to_gray(render_image(g, dpi=150))
            bh, bw = blank.shape
            crooked = cv2.warpAffine(blank, cv2.getRotationMatrix2D((bw / 2, bh / 2), 1.2, 1.0), (bw, bh),
                                     flags=cv2.INTER_CUBIC, borderValue=255)
            straight, tilt = straighten_page(crooked)
            left = lattice_tilt(straight)
            report["straighten_tilt"] = tilt["tilt"]
            report["straighten_ok"] = bool(tilt["applied"] and abs(tilt["tilt"] - 1.2) < 0.15 and left is not None
                                           and max(abs(left[0]), abs(left[1])) < 0.1)
            import numpy as np  # a page the keypoints left far off is found again on its printed bubbles

            from .engine.lattice import refine_to_lattice, window_centres

            blocks = window_centres(rt.template)
            page = cv2.resize(blank, (rt.page_w, rt.page_h), interpolation=cv2.INTER_AREA)
            M = np.array([[1.03, 0.0, 18.0], [0.0, 0.97, -22.0], [0.0, 0.0, 1.0]])
            far = cv2.warpPerspective(page, M, (rt.page_w, rt.page_h), flags=cv2.INTER_LINEAR, borderValue=255)
            Hm, lat = refine_to_lattice(far, blocks)
            H0, _ = refine_to_lattice(page, blocks)  # where the undisturbed page lands (its own fine fit, if any)
            H0 = np.eye(3) if H0 is None else H0
            pts = np.vstack(blocks).reshape(-1, 1, 2)
            miss = (float(np.abs(cv2.perspectiveTransform(pts, Hm @ M) - cv2.perspectiveTransform(pts, H0)).max())
                    if Hm is not None else 99.0)
            report["lattice_miss_px"] = round(miss, 2)
            report["lattice_ok"] = bool(Hm is not None and miss < 1.5 and (lat.get("boot") or {}).get("used"))
            pdf = Path(td) / "sheet.pdf"
            export_pdf(pdf, g, copies=2)
            report["pdf_pages"] = sum(1 for _ in iter_pages(pdf))
            from .reports.html import page, table  # the report / results-table PDF path (QTextDocument)
            from .reports.pdf import html_to_pdf

            rpdf = Path(td) / "results.pdf"
            html_to_pdf(page("Self-test", table(["#", "Name", "Score"], [[1, "Test", ("10 / 10", "#E2F5EA")]])),
                        {}, rpdf, title="Self-test", landscape=True)
            report["report_pdf_pages"] = sum(1 for _ in iter_pages(rpdf))
            from openpyxl import Workbook

            wb = Workbook()
            wb.active["A1"] = "ok"
            wb.save(str(Path(td) / "t.xlsx"))
            report["excel_ok"] = True
        from src.processors.manager import PROCESSOR_MANAGER

        report["omrchecker_processors"] = sorted(PROCESSOR_MANAGER.processors)
        from .scanning import twain_thread  # the scanner helper process starts and answers (no scanner needed)

        report["twain_sources"] = [s["name"] for s in twain_thread.twain_sources(refresh=True, timeout=60)]
        report["twain_helper"] = twain_thread.helper_answered
        report["ok"] = bool(report["read_ok"] and report["straighten_ok"] and report["lattice_ok"] and
                            report["pdf_pages"] == 2 and
                            report["report_pdf_pages"] >= 1 and
                            "CropOnMarkers" in report["omrchecker_processors"] and report["twain_helper"])
    except Exception as e:  # report, never crash
        report["error"] = "".join(traceback.format_exception(type(e), e, e.__traceback__))
    (log_dir() / "selftest.txt").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["ok"] else 1


def main() -> int:
    if "--twain-worker" in sys.argv:  # the scanner helper process (see scanning/twain_worker.py): no window
        from .scanning.twain_worker import main as twain_worker

        return twain_worker()
    if "--selftest" in sys.argv:
        _setup_logging()
        return selftest()
    _setup_logging()
    sys.excepthook = _excepthook
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QGuiApplication
    from PySide6.QtWidgets import QApplication

    from . import APP_NAME, ORG_NAME, __version__
    from .i18n import is_rtl, set_language
    from .settings import SETTINGS

    try:  # own taskbar group + icon instead of python.exe's
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OMRStudio.Desktop")
    except Exception:
        pass
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))

    set_language(SETTINGS.get("language"))
    if is_rtl():
        app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

    from .ui import theme

    theme.use_theme(SETTINGS.get("theme"))
    app.setPalette(theme.palette())
    app.setStyleSheet(theme.stylesheet(is_rtl()))

    from .db import Database
    from .layouts import ensure_presets

    data_dir = SETTINGS.data_dir()
    db = Database(data_dir / "omrstudio.db")
    try:
        ensure_presets(db, data_dir)
    except Exception:
        logging.exception("presets failed")
    try:
        _daily_backup(db, SETTINGS)
    except Exception:
        logging.exception("backup failed")

    from .ui.main_window import MainWindow

    win = MainWindow(db)
    win.show()
    rc = app.exec()
    db.close()
    return rc


if __name__ == "__main__":
    sys.exit(main())
