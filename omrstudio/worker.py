"""Background processing queue: pages are read on a worker thread, results are stored on the GUI thread."""
from __future__ import annotations

import logging
import queue
import uuid
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .engine.loader import count_pages, iter_pages, write_image
from .engine.pipeline import runtime_for

log = logging.getLogger(__name__)


def friendly_error(e: Exception) -> str:
    msg = str(e) or e.__class__.__name__
    if isinstance(e, MemoryError):
        return "Not enough memory to open this page. Try scanning at 200–300 dpi."
    if isinstance(e, PermissionError):
        return "The file is in use or access is denied. Close other programs using it and try again."
    if isinstance(e, FileNotFoundError):
        return "The file could not be found. It may have been moved or deleted."
    return msg


class ProcessingQueue(QThread):
    pageDone = Signal(dict)
    progress = Signal(int, int, str)  # done, total, current file name
    jobError = Signal(str, str)  # file name, friendly message
    idle = Signal(int)  # pages processed in the finished run

    def __init__(self, parent=None):
        super().__init__(parent)
        self._q: queue.Queue = queue.Queue()
        self._total = 0
        self._done = 0
        self._run_pages = 0
        self._cancel = False

    # -- API (GUI thread) ------------------------------------------------
    def enqueue_files(self, ctx: dict, paths: list) -> int:
        pages = 0
        first = True
        for p in paths:
            n = count_pages(p)
            pages += n
            self._q.put({"kind": "file", "ctx": ctx, "path": str(p), "first": first})
            first = False
        self._total += pages
        self._cancel = False
        if not self.isRunning():
            self.start()
        return pages

    def enqueue_reread(self, ctx: dict, sheet_id: int, image_rel: str, corners: dict | None = None):
        self._total += 1
        self._q.put({"kind": "reread", "ctx": ctx, "sheet_id": sheet_id, "image": image_rel, "corners": corners})
        if not self.isRunning():
            self.start()

    def cancel(self):
        self._cancel = True
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def busy(self) -> bool:
        return self._done < self._total

    def stop(self):
        self.cancel()
        self._q.put(None)
        self.wait(5000)

    # -- worker thread ----------------------------------------------------
    def run(self):
        while True:
            job = self._q.get()
            if job is None:
                return
            try:
                if job["kind"] == "file":
                    self._do_file(job)
                else:
                    self._do_reread(job)
            except Exception as e:  # never let the worker die
                log.exception("processing job failed")
                self.jobError.emit(Path(job.get("path") or job.get("image") or "").name, friendly_error(e))
            if self._q.empty():
                done = self._run_pages
                self._total = self._done = self._run_pages = 0
                self.idle.emit(done)

    def _runtime(self, ctx):
        return runtime_for(ctx["layout_dir"], ctx["info"], ctx.get("stamp", ""))

    def _do_file(self, job):
        ctx = job["ctx"]
        path = Path(job["path"])
        folder = Path(ctx["folder"])
        rt = self._runtime(ctx)
        first_page = True
        try:
            pages = iter_pages(path)
            for page_idx, gray in pages:
                if self._cancel:
                    return
                self.progress.emit(self._done, self._total, path.name)
                base = uuid.uuid4().hex[:12]
                res = rt.process(gray, path.name, ctx.get("reading"), auto_rotate=ctx.get("auto_rotate", True),
                                 refine=ctx.get("refine", True))
                image_rel = ""
                if ctx.get("keep_pages", True) or not res.ok:
                    image_rel = f"pages/{base}.jpg"
                    write_image(folder / image_rel, gray, 90)
                aligned_rel = ""
                if res.ok:
                    aligned_rel = f"aligned/{base}.jpg"
                    write_image(folder / aligned_rel, res.aligned, 88)
                self._done += 1
                self._run_pages += 1
                self.pageDone.emit({
                    "exam_id": ctx["exam_id"], "batch": ctx.get("batch", ""), "source": path.name,
                    "page": page_idx, "image": image_rel, "aligned": aligned_rel, "ok": res.ok,
                    "error": res.error, "error_code": res.error_code, "answers": res.answers,
                    "student_code": res.student_code, "id_status": res.id_status, "version": res.version,
                    "version_status": res.version_status, "fields": res.fields, "meta": res.meta,
                    "first_is_key": ctx.get("first_is_key", False),
                    "first_in_batch": bool(job.get("first") and first_page),
                    "batch_version": ctx.get("batch_version", ""),
                })
                first_page = False
                self.progress.emit(self._done, self._total, path.name)
        except Exception as e:
            self.jobError.emit(path.name, friendly_error(e))
            return
        if ctx.get("delete_source"):
            try:
                path.unlink()
            except OSError:
                pass

    def _do_reread(self, job):
        ctx = job["ctx"]
        folder = Path(ctx["folder"])
        from .engine.loader import read_gray

        gray = read_gray(folder / job["image"])
        if gray is None:
            raise FileNotFoundError(job["image"])
        rt = self._runtime(ctx)
        res = rt.process(gray, job["image"], ctx.get("reading"), manual_corners=job.get("corners"),
                         auto_rotate=ctx.get("auto_rotate", True), refine=ctx.get("refine", True))
        aligned_rel = ""
        if res.ok:
            aligned_rel = f"aligned/{uuid.uuid4().hex[:12]}.jpg"
            write_image(folder / aligned_rel, res.aligned, 88)
        self._done += 1
        self._run_pages += 1
        self.pageDone.emit({
            "exam_id": ctx["exam_id"], "reread": job["sheet_id"], "ok": res.ok, "error": res.error,
            "aligned": aligned_rel, "answers": res.answers, "student_code": res.student_code,
            "id_status": res.id_status, "version": res.version, "version_status": res.version_status,
            "fields": res.fields, "meta": res.meta, "corners": job.get("corners"),
        })
        self.progress.emit(self._done, self._total, job["image"])
