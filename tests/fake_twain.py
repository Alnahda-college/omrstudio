"""A scriptable stand-in for TWAINDSM.dll + scanner data sources, for testing TWAIN scanning without a scanner.

``create(config)`` returns a C-callable DSM_Entry (same signature as the real one). The fake follows the TWAIN
state machine strictly: any call the specification does not allow in the current state is recorded in
``violations`` and fails with TWCC_SEQERROR, so the tests prove OMR Studio drives a real driver correctly.

Config (dict, JSON text or the path of a JSON file):
  sources        [{"name", "manufacturer", "family"}]           default: one "Fake DS-870"
  pages          image files in the feeder (read as grayscale)
  twain2         source supports DF_DS2 callbacks (else XFERREADY arrives through MSG_PROCESSEVENT)
  warmup_ms      delay before MSG_XFERREADY;  page_ms: time one page takes to scan
  count_mode     "exact" (pending count) | "unknown" (-1 then 0) | "nomedia" (-1, then the transfer fails NOMEDIA)
  fail_at        {"page": n, "cc": code}  the n-th transfer (1-based) fails with that condition code
  crash_at       n: the process dies during the n-th transfer;  hang_at: n: the n-th transfer never returns
  in_path        sheets already inside the scanner when MSG_STOPFEEDER arrives (default 2)
  no_stopfeeder  MSG_STOPFEEDER unsupported;  unsupported: [cap ids] MSG_SET fails with CAPUNSUPPORTED
  feeder_loaded  value of CAP_FEEDERLOADED (None = cap unsupported);  glass_page: image for the flatbed
  open_fail / enable_fail: condition code;  ui_batches: with ShowUI, how many stacks the user scans
  report         path of a JSON file the fake writes at MSG_CLOSEDSM (calls, caps, violations)
"""
from __future__ import annotations

import collections
import ctypes
import json
import os
import struct
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from omrstudio.scanning import twain as T  # noqa: E402

_u32 = ctypes.WinDLL("user32")
_u32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]


def make_dib(gray: np.ndarray, pixel: int, top_down: bool = False) -> bytes:
    """A packed DIB like a scanner driver hands over in a native transfer."""
    h, w = gray.shape[:2]
    if pixel == T.TWPT_RGB:
        bits, data = 24, np.repeat(gray[:, :, None], 3, axis=2).reshape(h, w * 3)
        palette = b""
    elif pixel == T.TWPT_BW:
        bits, data = 1, np.packbits(gray > 127, axis=1)
        palette = bytes([0, 0, 0, 0, 255, 255, 255, 0])
    else:
        bits, data = 8, gray
        palette = b"".join(bytes([i, i, i, 0]) for i in range(256))
    stride = ((w * bits + 31) // 32) * 4
    rows = np.zeros((h, stride), np.uint8)
    rows[:, :data.shape[1]] = data
    if not top_down:
        rows = rows[::-1]
    header = struct.pack("<IiiHHIIiiII", 40, w, -h if top_down else h, 1, bits, 0, stride * h, 7874, 7874,
                         len(palette) // 4, 0)
    return header + palette + rows.tobytes()


def read_gray(path) -> np.ndarray:
    import cv2

    img = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(f"cannot read {path}")
    return img


class FakeTwain:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.state = 2
        self.hwnd = None
        self.app = T.TW_IDENTITY()
        self.sources = cfg.get("sources") or [{"name": "Fake DS-870", "manufacturer": "Fake", "family": "Fake Scan"}]
        self.open_src = None
        self.cc = T.TWCC_SUCCESS
        self.violations: list = []
        self.calls: list = []
        self.caps: dict = {}
        self.caps_log: list = []
        self.pages = list(cfg.get("pages") or [])
        self.sent = 0  # transfers done
        self.callback = None
        self.msgs = collections.deque()
        self.stopped = False
        self.left_in_path = None
        self.batches = 0
        self.ui = False
        self.xfer_times: list = []
        self.enum_index = 0
        self.lock = threading.RLock()

    # ---------------------------------------------------------------- plumbing
    def entry(self, p_origin, p_dest, dg, dat, msg, p_data):
        try:
            with self.lock:
                self.calls.append((dg, dat, msg))
            return self._entry(p_origin, p_dest, dg, dat, msg, p_data)
        except Exception as e:  # an exception must never look like TWRC_SUCCESS
            self.violations.append(f"exception in fake: {e!r}")
            return T.TWRC_FAILURE

    def _bad(self, what):
        self.violations.append(f"{what} in state {self.state}")
        self.cc = T.TWCC_SEQERROR
        return T.TWRC_FAILURE

    def _fail(self, cc):
        self.cc = cc
        return T.TWRC_FAILURE

    def _post(self, msg):
        """The source has news for the app: through its callback (TWAIN 2) or the window's message queue."""
        if self.callback and self.cfg.get("twain2", True):
            src = T.TW_IDENTITY()
            self.callback(ctypes.byref(src), ctypes.byref(self.app), T.DG_CONTROL, T.DAT_NULL, msg, None)
        else:
            self.msgs.append(msg)
            _u32.PostMessageW(self.hwnd, 0, 0, 0)  # WM_NULL wakes the app's loop, which asks MSG_PROCESSEVENT

    def _later(self, ms, fn):
        t = threading.Timer(ms / 1000.0, fn)
        t.daemon = True
        t.start()

    def _xferready(self):
        with self.lock:
            if self.state != 5:
                return
            self.state = 6
            self.batches += 1
        self._post(T.MSG_XFERREADY)

    def remaining(self) -> int:
        n = len(self.pages) - self.sent
        if self.left_in_path is not None:
            n = min(n, self.left_in_path)
        return max(0, n)

    def report(self):
        path = self.cfg.get("report")
        if path:
            Path(path).write_text(json.dumps({
                "violations": self.violations, "calls": self.calls, "caps": {str(k): v for k, v in self.caps.items()},
                "caps_log": self.caps_log, "sent": self.sent, "state": self.state, "xfer_times": self.xfer_times,
                "batches": self.batches}, default=str), encoding="utf-8")

    # ------------------------------------------------------------------ triplets
    def _entry(self, p_origin, p_dest, dg, dat, msg, p_data):
        C = T
        if dg == C.DG_CONTROL and dat == C.DAT_STATUS and msg == C.MSG_GET:
            st = C.TW_STATUS.from_address(p_data)
            st.ConditionCode, self.cc = self.cc, C.TWCC_SUCCESS
            return C.TWRC_SUCCESS
        if dg == C.DG_CONTROL and dat == C.DAT_PARENT:
            if msg == C.MSG_OPENDSM:
                if self.state != 2:
                    return self._bad("OPENDSM")
                self.hwnd = ctypes.c_void_p.from_address(p_data).value
                if not self.hwnd:
                    self.violations.append("OPENDSM without a window")
                origin = p_origin.contents
                origin.Id = 1
                origin.SupportedGroups |= C.DF_DSM2
                ctypes.memmove(ctypes.addressof(self.app), ctypes.addressof(origin), ctypes.sizeof(C.TW_IDENTITY))
                self.state = 3
                return C.TWRC_SUCCESS
            if msg == C.MSG_CLOSEDSM:
                if self.state != 3:
                    return self._bad("CLOSEDSM")
                self.state = 2
                self.report()
                return C.TWRC_SUCCESS
        if self.state < 3:
            return self._bad(f"call {dat:#x}/{msg:#x} before OPENDSM")
        if dg == C.DG_CONTROL and dat == C.DAT_IDENTITY:
            return self._identity(msg, p_data)
        if self.open_src is None:
            return self._bad(f"call {dat:#x}/{msg:#x} without an open source")
        if dg == C.DG_CONTROL and dat == C.DAT_CALLBACK and msg == C.MSG_REGISTER_CALLBACK:
            if self.state != 4:
                return self._bad("REGISTER_CALLBACK")
            cb = C.TW_CALLBACK.from_address(p_data)
            self.callback = C.DSMENTRYPROC(cb.CallBackProc)
            return C.TWRC_SUCCESS
        if dg == C.DG_CONTROL and dat == C.DAT_CAPABILITY:
            return self._capability(msg, p_data)
        if dg == C.DG_CONTROL and dat == C.DAT_USERINTERFACE:
            return self._userinterface(msg, p_data)
        if dg == C.DG_CONTROL and dat == C.DAT_EVENT and msg == C.MSG_PROCESSEVENT:
            if self.state < 5:
                return self._bad("PROCESSEVENT")
            ev = C.TW_EVENT.from_address(p_data)
            with self.lock:
                if self.msgs:
                    ev.TWMessage = self.msgs.popleft()
                    return C.TWRC_DSEVENT
            ev.TWMessage = C.MSG_NULL
            return C.TWRC_NOTDSEVENT
        if dg == C.DG_IMAGE and dat == C.DAT_IMAGENATIVEXFER and msg == C.MSG_GET:
            return self._transfer(p_data)
        if dg == C.DG_CONTROL and dat == C.DAT_PENDINGXFERS:
            return self._pending(msg, p_data)
        self.cc = C.TWCC_BADPROTOCOL
        return C.TWRC_FAILURE

    def _identity(self, msg, p_data):
        C = T
        if msg in (C.MSG_GETFIRST, C.MSG_GETNEXT):
            if msg == C.MSG_GETFIRST:
                self.enum_index = 0
            if self.enum_index >= len(self.sources):
                return C.TWRC_ENDOFLIST
            self._fill(C.TW_IDENTITY.from_address(p_data), self.enum_index)
            self.enum_index += 1
            return C.TWRC_SUCCESS
        if msg == C.MSG_OPENDS:
            if self.state != 3:
                return self._bad("OPENDS")
            ident = C.TW_IDENTITY.from_address(p_data)
            names = [s["name"] for s in self.sources]
            name = C.text(ident.ProductName)
            if name not in names:
                return self._fail(C.TWCC_NODS)
            if self.cfg.get("open_fail"):
                return self._fail(int(self.cfg["open_fail"]))
            self._fill(ident, names.index(name))
            self.open_src = name
            self.state = 4
            return C.TWRC_SUCCESS
        if msg == C.MSG_CLOSEDS:
            if self.state != 4:
                return self._bad("CLOSEDS")
            self.open_src = None
            self.callback = None
            self.state = 3
            return C.TWRC_SUCCESS
        return self._fail(C.TWCC_BADPROTOCOL)

    def _fill(self, ident, i):
        s = self.sources[i]
        ident.Id = 100 + i
        ident.ProtocolMajor, ident.ProtocolMinor = 2, 4
        ident.SupportedGroups = T.DG_CONTROL | T.DG_IMAGE | (T.DF_DS2 if self.cfg.get("twain2", True) else 0)
        T.set_text(ident, "ProductName", s["name"])
        T.set_text(ident, "Manufacturer", s.get("manufacturer", "Fake"))
        T.set_text(ident, "ProductFamily", s.get("family", "Fake"))
        T.set_text(ident.Version, "Info", "1.0")

    # -------------------------------------------------------------- capabilities
    DEFAULTS = {T.CAP_FEEDERENABLED: True, T.CAP_DUPLEXENABLED: False, T.CAP_AUTOFEED: False, T.ICAP_PIXELTYPE: 2,
                T.ICAP_XRESOLUTION: 300.0, T.ICAP_YRESOLUTION: 300.0, T.CAP_PAPERDETECTABLE: True,
                T.CAP_XFERCOUNT: -1, T.CAP_INDICATORS: True}
    TYPES = {T.CAP_FEEDERENABLED: T.TWTY_BOOL, T.CAP_DUPLEXENABLED: T.TWTY_BOOL, T.CAP_AUTOFEED: T.TWTY_BOOL,
             T.ICAP_PIXELTYPE: T.TWTY_UINT16, T.ICAP_XRESOLUTION: T.TWTY_FIX32, T.ICAP_YRESOLUTION: T.TWTY_FIX32,
             T.CAP_PAPERDETECTABLE: T.TWTY_BOOL, T.CAP_FEEDERLOADED: T.TWTY_BOOL, T.CAP_XFERCOUNT: T.TWTY_INT16,
             T.CAP_INDICATORS: T.TWTY_BOOL}

    def _capability(self, msg, p_data):
        C = T
        cap = C.TW_CAPABILITY.from_address(p_data)
        if msg == C.MSG_SET:
            if self.state != 4:
                return self._bad(f"SET {C.CAP_NAMES.get(cap.Cap, hex(cap.Cap))}")
            if cap.Cap in (self.cfg.get("unsupported") or []):
                return self._fail(C.TWCC_CAPUNSUPPORTED)
            if cap.Cap == C.CAP_FEEDERENABLED and self.cfg.get("no_glass") and not self._read_set(cap):
                return self._fail(C.TWCC_BADVALUE)
            value = self._read_set(cap)
            self.caps[cap.Cap] = value
            self.caps_log.append((C.CAP_NAMES.get(cap.Cap, hex(cap.Cap)), value))
            return C.TWRC_SUCCESS
        if msg in (C.MSG_GET, C.MSG_GETCURRENT):
            if self.state < 4:
                return self._bad("GET")
            if cap.Cap in (self.cfg.get("unsupported") or []):
                return self._fail(C.TWCC_CAPUNSUPPORTED)
            if cap.Cap == C.CAP_FEEDERLOADED:
                loaded = self.cfg.get("feeder_loaded", True)
                if loaded is None:
                    return self._fail(C.TWCC_CAPUNSUPPORTED)
                value = bool(loaded) and self.sent < len(self.pages)
            elif cap.Cap in self.caps:
                value = self.caps[cap.Cap]
            elif cap.Cap in self.DEFAULTS:
                value = self.DEFAULTS[cap.Cap]
            else:
                return self._fail(C.TWCC_CAPUNSUPPORTED)
            self._write_get(cap, value)
            return C.TWRC_SUCCESS
        return self._fail(C.TWCC_CAPBADOPERATION)

    @staticmethod
    def _read_set(cap):
        with T._Locked(cap.hContainer) as ptr:
            if cap.ConType == T.TWON_ONEVALUE:
                ov = T.TW_ONEVALUE.from_address(ptr)
                return T.unpack_item(ov.ItemType, ctypes.string_at(ptr + T.TW_ONEVALUE.Item.offset, 4))
            if cap.ConType == T.TWON_ARRAY:
                arr = T.TW_ARRAY.from_address(ptr)
                size = T._ITEM[arr.ItemType][1]
                return [T.unpack_item(arr.ItemType, ctypes.string_at(ptr + ctypes.sizeof(T.TW_ARRAY) + i * size,
                                                                     size)) for i in range(arr.NumItems)]
        raise ValueError(f"container {cap.ConType}")

    def _write_get(self, cap, value):
        """Answer like real drivers do: one value, but the pixel type as an enumeration and Y resolution as a range."""
        ty = self.TYPES.get(cap.Cap, T.TWTY_UINT16)
        if isinstance(value, list):
            ty = T.TWTY_UINT16
            h = T.mem_alloc(ctypes.sizeof(T.TW_ARRAY) + 2 * max(1, len(value)))
            with T._Locked(h) as ptr:
                arr = T.TW_ARRAY.from_address(ptr)
                arr.ItemType, arr.NumItems = ty, len(value)
                for i, v in enumerate(value):
                    ctypes.memmove(ptr + ctypes.sizeof(T.TW_ARRAY) + 2 * i, T.pack_item(ty, v), 2)
            cap.ConType, cap.hContainer = T.TWON_ARRAY, h
        elif cap.Cap == T.ICAP_PIXELTYPE:
            items = [0, 1, 2]
            h = T.mem_alloc(ctypes.sizeof(T.TW_ENUMERATION) + 2 * len(items))
            with T._Locked(h) as ptr:
                en = T.TW_ENUMERATION.from_address(ptr)
                en.ItemType, en.NumItems, en.CurrentIndex, en.DefaultIndex = ty, len(items), items.index(value), 2
                for i, v in enumerate(items):
                    ctypes.memmove(ptr + ctypes.sizeof(T.TW_ENUMERATION) + 2 * i, T.pack_item(ty, v), 2)
            cap.ConType, cap.hContainer = T.TWON_ENUMERATION, h
        elif cap.Cap == T.ICAP_YRESOLUTION:
            h = T.mem_alloc(ctypes.sizeof(T.TW_RANGE))
            with T._Locked(h) as ptr:
                rg = T.TW_RANGE.from_address(ptr)
                rg.ItemType = ty
                rg.MinValue = struct.unpack("<I", T.pack_item(ty, 50))[0]
                rg.MaxValue = struct.unpack("<I", T.pack_item(ty, 600))[0]
                rg.CurrentValue = struct.unpack("<I", T.pack_item(ty, value))[0]
            cap.ConType, cap.hContainer = T.TWON_RANGE, h
        else:
            h = T.mem_alloc(ctypes.sizeof(T.TW_ONEVALUE))
            with T._Locked(h) as ptr:
                ov = T.TW_ONEVALUE.from_address(ptr)
                ov.ItemType = ty
                ctypes.memmove(ptr + T.TW_ONEVALUE.Item.offset, T.pack_item(ty, value).ljust(4, b"\0"), 4)
            cap.ConType, cap.hContainer = T.TWON_ONEVALUE, h

    # ---------------------------------------------------------------- acquiring
    def _userinterface(self, msg, p_data):
        C = T
        ui = C.TW_USERINTERFACE.from_address(p_data)
        if msg == C.MSG_ENABLEDS:
            if self.state != 4:
                return self._bad("ENABLEDS")
            if self.cfg.get("enable_fail"):
                return self._fail(int(self.cfg["enable_fail"]))
            self.ui = bool(ui.ShowUI)
            self.state = 5
            self.stopped, self.left_in_path = False, None
            self._later(int(self.cfg.get("warmup_ms", 30)), self._xferready)
            return C.TWRC_SUCCESS
        if msg == C.MSG_DISABLEDS:
            if self.state != 5:
                return self._bad("DISABLEDS")
            self.state = 4
            return C.TWRC_SUCCESS
        return self._fail(C.TWCC_BADPROTOCOL)

    def _transfer(self, p_data):
        C = T
        if self.state != 6:
            return self._bad("IMAGENATIVEXFER")
        n = self.sent + 1
        if self.cfg.get("crash_at") == n:
            os._exit(3)  # the driver takes the process down
        if self.cfg.get("hang_at") == n:
            time.sleep(3600)
        time.sleep(int(self.cfg.get("page_ms", 15)) / 1000.0)
        fail = self.cfg.get("fail_at") or {}
        if fail.get("page") == n:
            self.cfg["fail_at"] = {}
            return self._fail(int(fail["cc"]))
        glass = not self.caps.get(C.CAP_FEEDERENABLED, True)
        if glass:
            src = self.cfg.get("glass_page")
            if not src:
                return self._fail(C.TWCC_NOMEDIA)
        else:
            if self.sent >= len(self.pages) or (self.left_in_path is not None and self.left_in_path <= 0):
                return self._fail(C.TWCC_NOMEDIA)
            src = self.pages[self.sent]
        pixel = int(self.caps.get(C.ICAP_PIXELTYPE, C.TWPT_GRAY))
        dib = make_dib(read_gray(src), pixel, top_down=bool(self.cfg.get("top_down")))
        h = T.mem_alloc(len(dib))
        with T._Locked(h) as ptr:
            ctypes.memmove(ptr, dib, len(dib))
        ctypes.c_void_p.from_address(p_data).value = h
        if glass:
            self.cfg["glass_page"] = None
        else:
            self.sent += 1
            if self.left_in_path is not None:
                self.left_in_path -= 1
        self.xfer_times.append(time.monotonic())
        self.state = 7
        return C.TWRC_XFERDONE

    def _pending(self, msg, p_data):
        C = T
        px = C.TW_PENDINGXFERS.from_address(p_data)
        if msg == C.MSG_ENDXFER:
            if self.state not in (6, 7):
                return self._bad("ENDXFER")
            glass = not self.caps.get(C.CAP_FEEDERENABLED, True)
            left = 0 if glass else self.remaining()
            mode = self.cfg.get("count_mode", "exact")
            if mode == "exact" or glass:
                count = left
            elif mode == "unknown":
                count = -1 if left > 0 else 0
            else:  # "nomedia": the source never knows; the next transfer fails with TWCC_NOMEDIA
                count = -1
            limit = int(self.caps.get(C.CAP_XFERCOUNT, -1))
            if limit > 0 and self.sent >= limit:
                count = 0
            px.Count = count & 0xFFFF
            self.state = 6 if count != 0 else 5
            if count == 0:
                self._batch_done()
            return C.TWRC_SUCCESS
        if msg == C.MSG_STOPFEEDER:
            if self.state != 6:
                return self._bad("STOPFEEDER")
            if self.cfg.get("no_stopfeeder"):
                return self._fail(C.TWCC_BADPROTOCOL)
            self.stopped = True
            self.left_in_path = min(len(self.pages) - self.sent, int(self.cfg.get("in_path", 2)))
            px.Count = self.left_in_path & 0xFFFF
            if self.left_in_path == 0:
                self.state = 5
                self._batch_done()
            return C.TWRC_SUCCESS
        if msg == C.MSG_RESET:
            if self.state != 6:
                return self._bad("RESET")
            px.Count = 0
            self.state = 5
            self._batch_done()
            return C.TWRC_SUCCESS
        return self._fail(C.TWCC_BADPROTOCOL)

    def _batch_done(self):
        """With its own window open, the "user" scans another stack or closes the window."""
        if not self.ui:
            return
        if self.batches < int(self.cfg.get("ui_batches", 1)):
            self.pages += list(self.cfg.get("more_pages") or [])
            self.stopped, self.left_in_path = False, None
            self._later(40, self._xferready)
        else:
            self._later(40, lambda: self._post(T.MSG_CLOSEDSREQ))


def load_config(config) -> dict:
    if isinstance(config, dict):
        return dict(config)
    config = (config or "").strip()
    if not config:
        return {}
    if config.startswith("{"):
        return json.loads(config)
    return json.loads(Path(config).read_text(encoding="utf-8"))


def create(config=""):
    fake = FakeTwain(load_config(config))
    entry = T.DSMENTRYPROC(fake.entry)
    entry.fake = fake
    return entry
