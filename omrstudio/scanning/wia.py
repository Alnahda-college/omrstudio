"""Windows Image Acquisition (WIA 2.0) scanning: flatbed, document feeder (ADF) and duplex.

Used for scanners without a TWAIN driver (``twain.py`` is preferred: WIA starts a new scan for every page, so
the feeder stops between sheets). Pages are transferred one by one until the feeder is empty and written as image
files, so processing can start while the scanner is still feeding. Because each
page is a separate transfer, the scanner can be held between two pages: in
``step_mode`` the thread waits for ``release()`` after every page (the app uses
this to stop the feeder at a sheet that needs a human), and ``hold()`` /
``resume()`` pause it on request.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QThread, Signal

log = logging.getLogger(__name__)

WIA_DEVICE_SCANNER = 1
FORMAT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"
FORMAT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"

PROP_DOC_HANDLING_SELECT = 3088
PROP_DOC_HANDLING_STATUS = 3087
PROP_PAGES = 3096
PROP_INTENT = 6146
PROP_HRES = 6147
PROP_VRES = 6148
FEEDER, FLATBED, DUPLEX = 1, 2, 4
FEED_READY = 1
INTENT = {"color": 1, "gray": 2, "bw": 4}

ERR_PAPER_EMPTY = 0x80210003
WIA_ERRORS = {
    0x80210001: "The scanner reported a general error. Turn it off and on, then try again.",
    0x80210002: "Paper jam. Clear the feeder and press Scan again.",
    0x80210003: "The document feeder is empty. Load the sheets and press Scan again.",
    0x80210004: "There is a problem with the document feeder.",
    0x80210005: "The scanner is offline. Check the cable/network and that it is turned on.",
    0x80210006: "The scanner is busy. Wait a moment and try again.",
    0x80210007: "The scanner is warming up. Try again in a few seconds.",
    0x8021000A: "The scanner is not responding. Check that it is connected and turned on.",
    0x8021000C: "The scanner settings are not supported. Try a lower resolution or turn off duplex.",
    0x80210016: "The scanner cover is open. Close it and try again.",
    0x80210017: "The scanner lamp is off.",
    0x80210064: "The scan was cancelled.",
}


def _hresult(e) -> int:
    try:
        args = e.args
        if len(args) > 2 and args[2] and len(args[2]) > 5 and args[2][5]:
            return args[2][5] & 0xFFFFFFFF
        return args[0] & 0xFFFFFFFF
    except Exception:
        return 0


def friendly_wia_error(e) -> str:
    code = _hresult(e)
    return WIA_ERRORS.get(code, f"The scanner reported an error (0x{code:08X}).")


def _set_prop(props, prop_id: int, value) -> bool:
    try:
        for i in range(1, props.Count + 1):
            p = props.Item(i)
            if p.PropertyID == prop_id:
                p.Value = value
                return True
    except Exception as e:
        log.info("WIA property %s=%s not accepted: %s", prop_id, value, e)
    return False


def _get_prop(props, prop_id: int, default=None):
    try:
        for i in range(1, props.Count + 1):
            p = props.Item(i)
            if p.PropertyID == prop_id:
                return p.Value
    except Exception:
        pass
    return default


def list_scanners() -> list[tuple[str, str]]:
    """[(device_id, name)] of WIA scanners. Empty list if WIA is unavailable."""
    try:
        import win32com.client

        dm = win32com.client.Dispatch("WIA.DeviceManager")
        out = []
        for i in range(1, dm.DeviceInfos.Count + 1):
            info = dm.DeviceInfos.Item(i)
            if info.Type == WIA_DEVICE_SCANNER:
                name = info.Properties("Name").Value
                out.append((info.DeviceID, str(name)))
        return out
    except Exception as e:
        log.info("WIA unavailable: %s", e)
        return []


def acquire_with_driver_dialog(out_dir: Path) -> list[Path]:
    """Scan through the scanner driver's own WIA dialog (GUI thread). Returns saved files."""
    import win32com.client

    dlg = win32com.client.Dispatch("WIA.CommonDialog")
    img = dlg.ShowAcquireImage(WIA_DEVICE_SCANNER, 2, 0, FORMAT_BMP, False, True, False)
    if img is None:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"scan-{uuid.uuid4().hex[:10]}.{img.FileExtension or 'bmp'}"
    img.SaveFile(str(path))
    return [path]


class ScanThread(QThread):
    pageScanned = Signal(str)  # saved file path
    status = Signal(str, int)  # English message with {n} (translated by the receiver), page number
    finishedScan = Signal(int, str)  # pages, error message ('' when fine)

    driver = "WIA"

    def __init__(self, device_id: str, out_dir: Path, dpi: int = 200, color: str = "gray",
                 feeder: bool = True, duplex: bool = False, parent=None, max_pages: int = 0,
                 flatbed_fallback: bool = False):
        super().__init__(parent)
        self.device_id, self.out_dir = device_id, Path(out_dir)
        self.dpi, self.color, self.feeder, self.duplex = int(dpi), color, feeder, duplex
        self.max_pages = int(max_pages)  # 0 = until the feeder is empty
        self.flatbed_fallback = flatbed_fallback  # empty feeder on the first page -> scan the glass instead
        self.step_mode = False  # wait for release() after every page
        self._stop = False
        self._hold = False
        self._go = threading.Event()
        self._go.set()

    # -- control (any thread) ---------------------------------------------
    def stop(self):
        self._stop = True
        self._go.set()

    def release(self):
        """Let the next page through after a step (step_mode)."""
        self._go.set()

    def hold(self):
        """Pause before the next page until resume()."""
        self._hold = True

    def resume(self):
        self._hold = False
        self._go.set()

    def _wait_turn(self):
        if self._go.is_set() and not self._hold:
            return
        self.status.emit("Scanner paused", 0)
        while not self._stop and (self._hold or not self._go.is_set()):
            self._go.wait(0.1)

    def run(self):
        pages, error = 0, ""
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
        except Exception:
            self.finishedScan.emit(0, "Scanner support (WIA) is not available on this PC.")
            return
        try:
            dm = win32com.client.Dispatch("WIA.DeviceManager")
            info = None
            for i in range(1, dm.DeviceInfos.Count + 1):
                cand = dm.DeviceInfos.Item(i)
                if cand.DeviceID == self.device_id or (not self.device_id and cand.Type == WIA_DEVICE_SCANNER):
                    info = cand
                    break
            if info is None:
                raise RuntimeError("The selected scanner was not found. Check that it is connected and turned on.")
            self.status.emit("Connecting to the scanner…", 0)
            dev = info.Connect()
            use_feeder = self.feeder
            if use_feeder:
                mode = FEEDER | (DUPLEX if self.duplex else 0)
                if not _set_prop(dev.Properties, PROP_DOC_HANDLING_SELECT, mode):
                    use_feeder = False  # flatbed-only device
                else:
                    _set_prop(dev.Properties, PROP_PAGES, 1)
            else:
                _set_prop(dev.Properties, PROP_DOC_HANDLING_SELECT, FLATBED)
            item = dev.Items(1)
            _set_prop(item.Properties, PROP_INTENT, INTENT.get(self.color, 2))
            _set_prop(item.Properties, PROP_HRES, self.dpi)
            _set_prop(item.Properties, PROP_VRES, self.dpi)
            self.out_dir.mkdir(parents=True, exist_ok=True)
            while not self._stop:
                self._wait_turn()  # paused at a sheet that needs a check, or by the user
                if self._stop:
                    break
                if use_feeder and pages > 0:
                    st = _get_prop(dev.Properties, PROP_DOC_HANDLING_STATUS, FEED_READY)
                    if st is not None and not (int(st) & FEED_READY):
                        break
                self.status.emit("Scanning page {n}…", pages + 1)
                try:
                    img = item.Transfer(FORMAT_BMP)
                except Exception as e:
                    code = _hresult(e)
                    if code == ERR_PAPER_EMPTY and pages > 0:
                        break  # feeder finished
                    if code == ERR_PAPER_EMPTY and self.flatbed_fallback and use_feeder:
                        use_feeder = False  # nothing in the feeder: the sheet is on the glass
                        _set_prop(dev.Properties, PROP_DOC_HANDLING_SELECT, FLATBED)
                        item = dev.Items(1)
                        _set_prop(item.Properties, PROP_INTENT, INTENT.get(self.color, 2))
                        _set_prop(item.Properties, PROP_HRES, self.dpi)
                        _set_prop(item.Properties, PROP_VRES, self.dpi)
                        img = item.Transfer(FORMAT_BMP)
                    else:
                        raise
                path = self.out_dir / f"scan-{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}.{img.FileExtension or 'bmp'}"
                img.SaveFile(str(path))
                pages += 1
                if self.step_mode:
                    self._go.clear()  # before emitting, so a quick release() is never lost
                self.pageScanned.emit(str(path))
                if (self.max_pages and pages >= self.max_pages) or not use_feeder:
                    break  # flatbed: one page per click
        except Exception as e:
            log.exception("scan failed")
            error = friendly_wia_error(e) if hasattr(e, "args") and e.args and isinstance(e.args[0], int) else str(e)
        finally:
            try:
                import pythoncom

                pythoncom.CoUninitialize()
            except Exception:
                pass
        self.finishedScan.emit(pages, error)
