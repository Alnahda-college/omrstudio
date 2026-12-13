"""The app's side of TWAIN scanning: runs the scanner helper process (``twain_worker.py``).

``TwainScanThread`` has the same interface as ``wia.ScanThread`` (signals, ``step_mode``, release / hold /
resume / stop), so live scanning, "pause at a problem" and the key scan work the same with both drivers.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .twain import MSG_STOP_UNSAFE

log = logging.getLogger(__name__)

MSG_HELPER = "The scanner helper could not be started. Restart OMR Studio and try again."
MSG_CRASHED = ("The scanner driver stopped unexpectedly. Sheets already scanned are kept. Turn the scanner off and on, "
               "then press Scan again.")
STOP_GRACE_S = 30.0  # after Stop the sheets inside the scanner are still transferred; then the helper is ended


def worker_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--twain-worker"]
    return [sys.executable, "-m", "omrstudio.scanning.twain_worker"]


def worker_env() -> dict:
    """The helper (and any program the driver starts) gets no Qt settings and none of our bundled folders on PATH."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("QT_", "QML"))}
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if p and not p.lower().startswith(meipass.lower()))
    else:  # running from source: the helper imports the package from here
        root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def spawn_worker() -> subprocess.Popen:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=worker_env(), cwd=os.path.dirname(sys.executable),
                            creationflags=flags)
    try:  # the scanner's own window (if the user asked for it) may come to the front
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(proc.pid)
    except (AttributeError, OSError):
        pass
    return proc


# ------------------------------------------------------------------ discovery
_cache: list | None = None
_cache_lock = threading.Lock()
helper_answered = False  # the last listing got an answer from the helper process (the self-test checks it)


def twain_sources(refresh: bool = False, timeout: float = 20.0) -> list[dict]:
    """Installed TWAIN scanner drivers of this bitness ([{name, manufacturer, family, …}]); [] without TWAIN."""
    global _cache, helper_answered
    with _cache_lock:
        if _cache is not None and not refresh:
            return list(_cache)
        items: list = []
        helper_answered = False
        try:
            proc = spawn_worker()
            try:
                out, _ = proc.communicate((json.dumps({"cmd": "list"}) + "\n").encode(), timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                log.warning("listing TWAIN scanners timed out")
                out = b""
            for line in out.splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("ev") == "sources":
                    items = list(ev.get("items") or [])
                    helper_answered = True
        except OSError as e:
            log.warning("TWAIN helper could not start: %s", e)
        _cache = items
        return list(items)


# ------------------------------------------------------------------- scanning
class TwainScanThread(QThread):
    pageScanned = Signal(str)  # saved file path
    status = Signal(str, int)  # English message with {n} (translated by the receiver), page number
    finishedScan = Signal(int, str)  # pages, error message ('' when fine)

    driver = "TWAIN"

    def __init__(self, source: str, out_dir: Path, dpi: int = 200, color: str = "gray", feeder: bool = True,
                 duplex: bool = False, parent=None, max_pages: int = 0, flatbed_fallback: bool = False,
                 show_ui: bool = False, paper: str = "auto", double_feed: bool = True, parent_rect=None):
        super().__init__(parent)
        self.job = {"cmd": "scan", "source": source, "out_dir": str(out_dir), "dpi": int(dpi), "color": color,
                    "feeder": bool(feeder), "duplex": bool(duplex), "max_pages": int(max_pages),
                    "flatbed_fallback": bool(flatbed_fallback), "show_ui": bool(show_ui), "paper": paper,
                    "double_feed": bool(double_feed), "parent_rect": parent_rect}
        self._step_mode = False
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._queued: list = []
        self._stop = False
        self._killed = False
        self.ppm = 0.0  # pages per minute measured by the helper

    # -- control (any thread) ---------------------------------------------
    @property
    def step_mode(self) -> bool:
        return self._step_mode

    @step_mode.setter
    def step_mode(self, on: bool):
        self._step_mode = bool(on)
        self._send({"cmd": "step", "on": self._step_mode})

    def release(self):
        self._send({"cmd": "release"})

    def hold(self):
        self._send({"cmd": "hold"})

    def resume(self):
        self._send({"cmd": "resume"})

    def stop(self):
        if self._stop:
            return
        self._stop = True
        self._send({"cmd": "stop"})
        t = threading.Timer(STOP_GRACE_S, self.kill)
        t.daemon = True
        t.start()

    def kill(self):
        """End the helper at once (it did not stop in time, or the app is closing)."""
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            self._killed = True
            log.warning("ending the scanner helper")
            try:
                proc.kill()
            except OSError:
                pass

    def _send(self, cmd: dict):
        with self._lock:
            if self._proc is None:
                if cmd["cmd"] != "step":  # the step mode travels with the job
                    self._queued.append(cmd)
                return
            self._write(cmd)

    def _write(self, cmd: dict):
        try:
            self._proc.stdin.write((json.dumps(cmd) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except (OSError, ValueError):
            pass  # the helper has already finished

    # -- thread -----------------------------------------------------------
    def run(self):
        pages, error, done = 0, "", False
        self.status.emit("Connecting to the scanner…", 0)
        try:
            with self._lock:
                if self._stop:
                    self.finishedScan.emit(0, "")
                    return
                self._proc = spawn_worker()
                self._write(dict(self.job, step_mode=self._step_mode))
                for cmd in self._queued:
                    self._write(cmd)
                self._queued.clear()
            for raw in self._proc.stdout:
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                kind = ev.get("ev")
                if kind == "page":
                    pages += 1
                    self.pageScanned.emit(ev["path"])
                elif kind == "status":
                    self.status.emit(str(ev.get("key") or ""), int(ev.get("n") or 0))
                elif kind == "done":
                    done = True
                    error = ev.get("error") or ""
                    self.ppm = float(ev.get("ppm") or 0)
            code = self._proc.wait()
            if not done:
                log.error("scanner helper ended without finishing (exit code %s)", code)
                error = MSG_STOP_UNSAFE if self._killed and self._stop else MSG_CRASHED
        except OSError as e:
            log.error("scanner helper: %s", e)
            error = MSG_HELPER if self._proc is None else MSG_CRASHED
        finally:
            with self._lock:
                proc, self._proc = self._proc, None
            if proc is not None:
                for f in (proc.stdin, proc.stdout):
                    try:
                        f.close()
                    except (OSError, ValueError):
                        pass
        self.finishedScan.emit(pages, error)

    def wait_or_kill(self, ms: int = 3000) -> bool:
        """For closing the app: give the helper a moment, then end it."""
        if self.wait(ms):
            return True
        self.kill()
        return self.wait(2000)
