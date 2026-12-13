"""The scanner helper process: ``OMR Studio.exe --twain-worker`` (from source: ``python -m omrstudio.scanning.twain_worker``).

Only this process talks to the TWAIN driver, so a driver that hangs or crashes can never take the app with it,
and the driver's own libraries never mix with the app's Qt.

Protocol (UTF-8 JSON, one object per line). The app writes the job as the first line on stdin —
``{"cmd": "list"}`` or ``{"cmd": "scan", "source": …, "out_dir": …, "dpi": …, …}`` — and then commands:
``release`` / ``hold`` / ``resume`` / ``step`` (``"on": bool``) / ``stop``. Closing stdin also means stop.
The worker answers on stdout with ``{"ev": "status", "key", "n"}``, ``{"ev": "page", "path", "n"}``,
``{"ev": "sources", "items"}`` and finally ``{"ev": "done", "pages", "error", "ppm"}``.
"""
from __future__ import annotations

import json
import logging
import os
import struct
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

log = logging.getLogger("omrstudio.twain")

FAKE_ENV = "OMRSTUDIO_TWAIN_FAKE"  # tests: path of a Python file whose create(config) returns a stand-in DSM_Entry
FAKE_CONFIG_ENV = "OMRSTUDIO_TWAIN_FAKE_CONFIG"


def _std_streams():
    """Binary stdin/stdout, also in the windowed build (the app hands us pipes)."""
    def stream(std, handle_id, mode):
        if std is not None:
            return std.buffer
        import ctypes
        import msvcrt

        k32 = ctypes.windll.kernel32
        k32.GetStdHandle.restype = ctypes.c_void_p
        flags = (os.O_RDONLY if "r" in mode else os.O_WRONLY) | os.O_BINARY
        return os.fdopen(msvcrt.open_osfhandle(k32.GetStdHandle(handle_id), flags), mode, buffering=0)

    return stream(sys.stdin, -10, "rb"), stream(sys.stdout, -11, "wb")  # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE


class LineReader:
    """Lines from the stdin pipe without ever leaving a read pending.

    A pending synchronous read blocks every other use of the handle on Windows, and the start-up code of a
    DLL (a scanner driver, or numpy in the tests) looks at the standard handles when it loads: a reading thread
    would freeze the driver. So the pipe is polled with PeekNamedPipe and only data that is there is read.
    """

    def __init__(self, stream):
        import ctypes
        import msvcrt
        from ctypes import wintypes

        self._ct, self._wt = ctypes, wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD,
                                      wintypes.LPDWORD, wintypes.LPDWORD]
        k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD, wintypes.LPVOID]
        k32.GetFileType.argtypes = [wintypes.HANDLE]
        self._k32 = k32
        self.stream = stream
        self.handle = msvcrt.get_osfhandle(stream.fileno())
        self.pipe = k32.GetFileType(self.handle) == 3  # FILE_TYPE_PIPE (a console when run by hand)
        self.buf = bytearray()
        self.closed = False

    def readline(self, timeout: float | None = None) -> bytes | None:
        """The next line; b"" when none arrived within ``timeout``; None when the pipe was closed."""
        if not self.pipe:
            return self.stream.readline() or None
        deadline = None if timeout is None else time.monotonic() + timeout
        avail, got = self._wt.DWORD(), self._wt.DWORD()
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                line = bytes(self.buf[:i + 1])
                del self.buf[:i + 1]
                return line
            if self.closed:
                rest, self.buf = bytes(self.buf), bytearray()
                return rest or None
            if not self._k32.PeekNamedPipe(self.handle, None, 0, None, self._ct.byref(avail), None):
                self.closed = True  # broken pipe: the app is gone
                continue
            if avail.value:
                chunk = self._ct.create_string_buffer(avail.value)
                if self._k32.ReadFile(self.handle, chunk, avail.value, self._ct.byref(got), None):
                    self.buf += chunk.raw[:got.value]
                else:
                    self.closed = True
                continue
            if deadline is not None and time.monotonic() >= deadline:
                return b""
            time.sleep(0.02)


def _clean_environment():
    """Drivers may start programs of their own (Epson Scan 2 does): they must not inherit our Qt settings
    or find our bundled DLLs first on PATH."""
    for k in list(os.environ):
        if k.upper().startswith(("QT_", "QML")):
            del os.environ[k]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        parts = os.environ.get("PATH", "").split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join(p for p in parts if p and not p.lower().startswith(meipass.lower()))


def _setup_log():
    from ..paths import log_dir

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    try:
        handler = RotatingFileHandler(log_dir() / "twain.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(process)d %(levelname)s %(message)s"))
        root.addHandler(handler)
        import faulthandler

        faulthandler.enable(open(log_dir() / "twain-crash.log", "a", encoding="utf-8"))  # noqa: SIM115 (kept open)
    except OSError:
        pass


def dsm_entry():
    fake = os.environ.get(FAKE_ENV)
    if fake:
        import importlib.util

        spec = importlib.util.spec_from_file_location("omrstudio_fake_twain", fake)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.create(os.environ.get(FAKE_CONFIG_ENV, ""))
    from .twain import load_dsm

    return load_dsm()


def list_sources() -> list[dict]:
    from .twain import Twain, create_hidden_window, destroy_window, is_wia_bridge, source_info

    hwnd = create_hidden_window()
    tw = Twain(dsm_entry(), hwnd)
    try:
        tw.open_dsm()
        items = [source_info(s) for s in tw.sources()]
    finally:
        tw.close()
        destroy_window(hwnd)
    log.info("TWAIN sources: %s", items)
    return [i for i in items if i["name"] and not is_wia_bridge(i)]


class _Emitter:
    """Writes events for the app and keeps the numbers for the log (pages, pages per minute)."""

    def __init__(self, out):
        self.out = out
        self.lock = threading.Lock()
        self.pages = 0
        self.times: list = []

    def __call__(self, event: dict):
        if event.get("ev") == "page":
            self.pages += 1
            self.times.append(time.monotonic())
            if len(self.times) > 1:
                log.info("page %d (+%.2f s)", self.pages, self.times[-1] - self.times[-2])
        data = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        with self.lock:
            try:
                self.out.write(data)
                self.out.flush()
            except (OSError, ValueError):
                pass  # the app went away; stdin will close and stop us

    def ppm(self) -> float:
        if len(self.times) < 3:
            return 0.0
        gaps = sorted(b - a for a, b in zip(self.times, self.times[1:]))
        median = gaps[len(gaps) // 2]
        return round(60.0 / median, 1) if median > 0 else 0.0


def _read_commands(reader: LineReader, ctl):
    try:
        while True:
            line = reader.readline()
            if line is None:
                break
            try:
                ctl.command(json.loads(line))
            except (ValueError, AttributeError):
                continue
    except (OSError, ValueError):
        pass
    ctl.command({"cmd": "stop"})  # stdin closed: the app is gone or wants us to stop


def scan(job: dict, reader: LineReader, emit: _Emitter) -> tuple[int, str]:
    from .twain import MSG_GENERAL, Control, Twain, TwainError, create_hidden_window, destroy_window, run_scan

    ctl = Control(step_mode=bool(job.get("step_mode")))
    threading.Thread(target=_read_commands, args=(reader, ctl), daemon=True, name="commands").start()
    hwnd = create_hidden_window(job.get("parent_rect"))
    tw = Twain(dsm_entry(), hwnd)
    error = ""
    try:
        _pages, error = run_scan(tw, job, ctl, emit)
    except TwainError as e:
        error = str(e)
    except Exception:
        log.exception("scanning failed")
        error = MSG_GENERAL
    finally:
        tw.close()
        destroy_window(hwnd)
    if tw.trace:
        log.info("failed TWAIN calls: %s", tw.trace[-20:])
    return emit.pages, error


def main() -> int:
    inp, out = _std_streams()
    reader = LineReader(inp)
    _clean_environment()
    _setup_log()
    try:
        import ctypes

        ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # drivers may use COM/OLE: give them an apartment thread
    except (AttributeError, OSError):
        pass
    emit = _Emitter(out)
    line = reader.readline()
    if not line:
        return 2
    try:
        job = json.loads(line)
    except ValueError:
        emit({"ev": "done", "pages": 0, "error": "bad job"})
        return 2
    log.info("job %s (pid %d, %d-bit)", {k: v for k, v in job.items() if k != "out_dir"}, os.getpid(),
             8 * struct.calcsize("P"))
    if job.get("cmd") == "list":
        try:
            emit({"ev": "sources", "items": list_sources()})
        except Exception as e:  # no TWAIN on this PC: an empty list, never an error box
            log.info("no TWAIN sources: %s", e)
            emit({"ev": "sources", "items": [], "error": str(e)})
        return 0
    t0 = time.monotonic()
    pages, error = scan(job, reader, emit)
    log.info("done: %d page(s) in %.1f s, %.1f pages/min%s", pages, time.monotonic() - t0, emit.ppm(),
             f", error: {error}" if error else "")
    emit({"ev": "done", "pages": pages, "error": error, "ppm": emit.ppm()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
