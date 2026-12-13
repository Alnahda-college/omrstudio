"""TWAIN 2 scanning through the TWAIN Data Source Manager (TWAINDSM.dll) with ctypes.

Why TWAIN: with a document feeder, one TWAIN session transfers the whole stack while the scanner keeps
feeding (``CAP_AUTOFEED``), so a 60-pages-per-minute scanner really scans at that speed. WIA (see
``wia.py``) starts a new scan job for every page, so the feeder stops and starts between sheets.

This module only speaks the protocol (no Qt). It runs inside the scanner helper process
(``twain_worker.py``), so a misbehaving scanner driver can never freeze or crash the app.

Structures follow twain.h 2.x: 2-byte packing; TW_UINT32/TW_INT32 are 32-bit; handles and pointers are
pointer-sized. The TWAIN state numbers (1-7) in the comments are the specification's.
"""
from __future__ import annotations

import collections
import ctypes
import logging
import os
import struct
import sys
import threading
import time
from ctypes import POINTER, Structure, byref, c_void_p, sizeof
from pathlib import Path

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------- types
TW_INT8, TW_UINT8 = ctypes.c_int8, ctypes.c_uint8
TW_INT16, TW_UINT16 = ctypes.c_int16, ctypes.c_uint16
TW_INT32, TW_UINT32 = ctypes.c_int32, ctypes.c_uint32
TW_BOOL = ctypes.c_uint16
TW_HANDLE = TW_MEMREF = c_void_p
TW_STR32 = ctypes.c_char * 34


class TW_VERSION(Structure):
    _pack_ = 2
    _fields_ = [("MajorNum", TW_UINT16), ("MinorNum", TW_UINT16), ("Language", TW_UINT16), ("Country", TW_UINT16),
                ("Info", TW_STR32)]


class TW_IDENTITY(Structure):
    _pack_ = 2
    _fields_ = [("Id", TW_UINT32), ("Version", TW_VERSION), ("ProtocolMajor", TW_UINT16), ("ProtocolMinor", TW_UINT16),
                ("SupportedGroups", TW_UINT32), ("Manufacturer", TW_STR32), ("ProductFamily", TW_STR32),
                ("ProductName", TW_STR32)]


class TW_USERINTERFACE(Structure):
    _pack_ = 2
    _fields_ = [("ShowUI", TW_BOOL), ("ModalUI", TW_BOOL), ("hParent", TW_HANDLE)]


class TW_CAPABILITY(Structure):
    _pack_ = 2
    _fields_ = [("Cap", TW_UINT16), ("ConType", TW_UINT16), ("hContainer", TW_HANDLE)]


class TW_ONEVALUE(Structure):
    _pack_ = 2
    _fields_ = [("ItemType", TW_UINT16), ("Item", TW_UINT32)]


class TW_ARRAY(Structure):  # followed by NumItems items
    _pack_ = 2
    _fields_ = [("ItemType", TW_UINT16), ("NumItems", TW_UINT32)]


class TW_ENUMERATION(Structure):  # followed by NumItems items
    _pack_ = 2
    _fields_ = [("ItemType", TW_UINT16), ("NumItems", TW_UINT32), ("CurrentIndex", TW_UINT32),
                ("DefaultIndex", TW_UINT32)]


class TW_RANGE(Structure):
    _pack_ = 2
    _fields_ = [("ItemType", TW_UINT16), ("MinValue", TW_UINT32), ("MaxValue", TW_UINT32), ("StepSize", TW_UINT32),
                ("DefaultValue", TW_UINT32), ("CurrentValue", TW_UINT32)]


class TW_PENDINGXFERS(Structure):
    _pack_ = 2
    _fields_ = [("Count", TW_UINT16), ("EOJ", TW_UINT32)]


class TW_EVENT(Structure):
    _pack_ = 2
    _fields_ = [("pEvent", TW_MEMREF), ("TWMessage", TW_UINT16)]


class TW_STATUS(Structure):
    _pack_ = 2
    _fields_ = [("ConditionCode", TW_UINT16), ("Data", TW_UINT16)]


class TW_CALLBACK(Structure):
    _pack_ = 2
    _fields_ = [("CallBackProc", TW_MEMREF), ("RefCon", TW_UINT32), ("Message", TW_INT16)]


class TW_IMAGEINFO(Structure):
    _pack_ = 2
    _fields_ = [("XResolution", TW_UINT32), ("YResolution", TW_UINT32), ("ImageWidth", TW_INT32),
                ("ImageLength", TW_INT32), ("SamplesPerPixel", TW_INT16), ("BitsPerSample", TW_INT16 * 8),
                ("BitsPerPixel", TW_INT16), ("Planar", TW_BOOL), ("PixelType", TW_INT16), ("Compression", TW_UINT16)]


# DSM_Entry and the callback a TWAIN 2 source calls have the same signature (WINAPI = stdcall on 32-bit).
_FUNCTYPE = ctypes.WINFUNCTYPE if sys.platform == "win32" else ctypes.CFUNCTYPE
DSMENTRYPROC = _FUNCTYPE(TW_UINT16, POINTER(TW_IDENTITY), POINTER(TW_IDENTITY), TW_UINT32, TW_UINT16, TW_UINT16,
                         TW_MEMREF)

# ------------------------------------------------------------------------ constants
DG_CONTROL, DG_IMAGE = 0x0001, 0x0002
DF_DSM2, DF_APP2, DF_DS2 = 0x10000000, 0x20000000, 0x40000000

DAT_NULL, DAT_CAPABILITY, DAT_EVENT, DAT_IDENTITY, DAT_PARENT = 0x0000, 0x0001, 0x0002, 0x0003, 0x0004
DAT_PENDINGXFERS, DAT_STATUS, DAT_USERINTERFACE, DAT_CALLBACK = 0x0005, 0x0008, 0x0009, 0x0010
DAT_IMAGEINFO, DAT_IMAGENATIVEXFER = 0x0101, 0x0104

MSG_NULL, MSG_GET, MSG_GETCURRENT, MSG_GETDEFAULT = 0x0000, 0x0001, 0x0002, 0x0003
MSG_GETFIRST, MSG_GETNEXT, MSG_SET, MSG_RESET, MSG_QUERYSUPPORT = 0x0004, 0x0005, 0x0006, 0x0007, 0x0008
MSG_XFERREADY, MSG_CLOSEDSREQ, MSG_CLOSEDSOK, MSG_DEVICEEVENT = 0x0101, 0x0102, 0x0103, 0x0104
MSG_OPENDSM, MSG_CLOSEDSM, MSG_OPENDS, MSG_CLOSEDS = 0x0301, 0x0302, 0x0401, 0x0402
MSG_DISABLEDS, MSG_ENABLEDS, MSG_PROCESSEVENT = 0x0501, 0x0502, 0x0601
MSG_ENDXFER, MSG_STOPFEEDER, MSG_REGISTER_CALLBACK = 0x0701, 0x0702, 0x0902

TWRC_SUCCESS, TWRC_FAILURE, TWRC_CHECKSTATUS, TWRC_CANCEL = 0, 1, 2, 3
TWRC_DSEVENT, TWRC_NOTDSEVENT, TWRC_XFERDONE, TWRC_ENDOFLIST = 4, 5, 6, 7

TWCC_SUCCESS, TWCC_BUMMER, TWCC_LOWMEMORY, TWCC_NODS, TWCC_MAXCONNECTIONS = 0, 1, 2, 3, 4
TWCC_OPERATIONERROR, TWCC_BADCAP, TWCC_BADPROTOCOL, TWCC_BADVALUE, TWCC_SEQERROR = 5, 6, 9, 10, 11
TWCC_CAPUNSUPPORTED, TWCC_CAPBADOPERATION, TWCC_CAPSEQERROR, TWCC_DENIED = 13, 14, 15, 16
TWCC_PAPERJAM, TWCC_PAPERDOUBLEFEED, TWCC_CHECKDEVICEONLINE, TWCC_INTERLOCK = 20, 21, 23, 24
TWCC_DAMAGEDCORNER, TWCC_NOMEDIA = 25, 29

TWON_ARRAY, TWON_ENUMERATION, TWON_ONEVALUE, TWON_RANGE = 3, 4, 5, 6
TWTY_INT8, TWTY_INT16, TWTY_INT32, TWTY_UINT8, TWTY_UINT16, TWTY_UINT32 = 0, 1, 2, 3, 4, 5
TWTY_BOOL, TWTY_FIX32, TWTY_FRAME, TWTY_STR32 = 6, 7, 8, 9

CAP_XFERCOUNT, ICAP_COMPRESSION, ICAP_PIXELTYPE, ICAP_UNITS, ICAP_XFERMECH = 0x0001, 0x0100, 0x0101, 0x0102, 0x0103
CAP_FEEDERENABLED, CAP_FEEDERLOADED, CAP_AUTOFEED, CAP_INDICATORS = 0x1002, 0x1003, 0x1007, 0x100b
CAP_PAPERDETECTABLE, CAP_DEVICEONLINE, CAP_DUPLEX, CAP_DUPLEXENABLED = 0x100d, 0x100f, 0x1012, 0x1013
CAP_DOUBLEFEEDDETECTION, CAP_DOUBLEFEEDDETECTIONRESPONSE = 0x103f, 0x1042
ICAP_XRESOLUTION, ICAP_YRESOLUTION, ICAP_SUPPORTEDSIZES, ICAP_BITDEPTH = 0x1118, 0x1119, 0x1122, 0x112b
ICAP_AUTODISCARDBLANKPAGES, ICAP_AUTOSIZE = 0x1134, 0x1156

TWPT_BW, TWPT_GRAY, TWPT_RGB = 0, 1, 2
TWSX_NATIVE = 0
TWUN_INCHES = 0
TWSS_NONE, TWSS_A4, TWSS_USLETTER = 0, 1, 3
TWAS_NONE, TWAS_AUTO = 0, 1
TWBP_DISABLE = -2
TWDF_ULTRASONIC, TWDF_BYLENGTH = 0, 1
TWDP_STOP = 0
TWLG_ENGLISH, TWCY_USA = 2, 1

PIXEL_TYPES = {"bw": TWPT_BW, "gray": TWPT_GRAY, "color": TWPT_RGB}
CAP_NAMES = {
    CAP_XFERCOUNT: "XFERCOUNT", ICAP_PIXELTYPE: "PIXELTYPE", ICAP_UNITS: "UNITS", ICAP_XFERMECH: "XFERMECH",
    CAP_FEEDERENABLED: "FEEDERENABLED", CAP_FEEDERLOADED: "FEEDERLOADED", CAP_AUTOFEED: "AUTOFEED",
    CAP_INDICATORS: "INDICATORS", CAP_PAPERDETECTABLE: "PAPERDETECTABLE", CAP_DEVICEONLINE: "DEVICEONLINE",
    CAP_DUPLEX: "DUPLEX", CAP_DUPLEXENABLED: "DUPLEXENABLED", CAP_DOUBLEFEEDDETECTION: "DOUBLEFEEDDETECTION",
    CAP_DOUBLEFEEDDETECTIONRESPONSE: "DOUBLEFEEDDETECTIONRESPONSE", ICAP_XRESOLUTION: "XRESOLUTION",
    ICAP_YRESOLUTION: "YRESOLUTION", ICAP_SUPPORTEDSIZES: "SUPPORTEDSIZES", ICAP_BITDEPTH: "BITDEPTH",
    ICAP_AUTODISCARDBLANKPAGES: "AUTODISCARDBLANKPAGES", ICAP_AUTOSIZE: "AUTOSIZE",
}

# item type -> (struct format of one item, size in bytes)
_ITEM = {TWTY_INT8: ("<b", 1), TWTY_INT16: ("<h", 2), TWTY_INT32: ("<i", 4), TWTY_UINT8: ("<B", 1),
         TWTY_UINT16: ("<H", 2), TWTY_UINT32: ("<I", 4), TWTY_BOOL: ("<H", 2), TWTY_FIX32: ("<hH", 4),
         TWTY_FRAME: ("<16s", 16), TWTY_STR32: ("<34s", 34)}

# ------------------------------------------------------------- friendly messages
# English text; the app translates it (i18n_ar.py). Values are never put in the text so it stays translatable.
MSG_NO_DSM = ("TWAIN is not installed on this PC. Install your scanner's software, or choose the WIA driver in "
              "Settings → Scanning.")
MSG_NOT_FOUND = "The selected scanner was not found. Check that it is connected and turned on."
MSG_OFFLINE = "The scanner is not responding. Check that it is connected and turned on."
MSG_EMPTY = "The document feeder is empty. Load the sheets and press Scan again."
MSG_IN_USE = "The scanner is in use by another program. Close other scanning programs and try again."
MSG_GENERAL = "The scanner reported a general error. Turn it off and on, then try again."
MSG_CANT_OPEN = ("The scanner could not be opened. Check that it is connected and turned on, and that no other "
                 "program is using it.")
MSG_NO_DRIVER = ("The scanner driver could not be loaded. Reinstall the scanner software, or choose the WIA driver in "
                 "Settings → Scanning.")
MSG_STOP_UNSAFE = ("The scanner was stopped. Sheets that were already inside it may not have been read: compare the "
                   "last sheets in the output tray with the list.")
STATUS_UI = "The scanner's own window is open: press Scan there."  # status while the driver's window waits
TWCC_MESSAGES = {
    TWCC_LOWMEMORY: "The computer ran out of memory while scanning. Close other programs or scan at 200 dpi.",
    TWCC_NODS: MSG_NO_DRIVER,
    TWCC_MAXCONNECTIONS: MSG_IN_USE,
    TWCC_DENIED: MSG_IN_USE,
    TWCC_OPERATIONERROR: MSG_GENERAL,
    TWCC_BADVALUE: "The scanner settings are not supported. Try a lower resolution or turn off duplex.",
    TWCC_CAPUNSUPPORTED: "The scanner settings are not supported. Try a lower resolution or turn off duplex.",
    TWCC_PAPERJAM: "Paper jam. Clear the feeder and press Scan again.",
    TWCC_PAPERDOUBLEFEED: ("Two sheets went through together (double feed). Take the last sheet out of the output "
                           "tray, put it back on top of the stack and press Scan again."),
    TWCC_CHECKDEVICEONLINE: MSG_OFFLINE,
    TWCC_INTERLOCK: "The scanner cover is open. Close it and try again.",
    TWCC_DAMAGEDCORNER: ("A sheet with a folded or torn corner was detected. Straighten it, put it back on top of the "
                         "stack and press Scan again."),
    TWCC_NOMEDIA: MSG_EMPTY,
}


def friendly_cc(cc: int | None, default: str = MSG_GENERAL) -> str:
    return TWCC_MESSAGES.get(cc, default) if cc is not None else default


class TwainError(Exception):
    """A scanning problem with a message for the user (English, translated by the app)."""

    def __init__(self, message: str, cc: int | None = None):
        super().__init__(message)
        self.cc = cc


# --------------------------------------------------------------------- memory
if sys.platform == "win32":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    _k32.GlobalAlloc.restype = c_void_p
    _k32.GlobalLock.argtypes = [c_void_p]
    _k32.GlobalLock.restype = c_void_p
    _k32.GlobalUnlock.argtypes = [c_void_p]
    _k32.GlobalUnlock.restype = ctypes.c_int
    _k32.GlobalFree.argtypes = [c_void_p]
    _k32.GlobalFree.restype = c_void_p
    _k32.GlobalSize.argtypes = [c_void_p]
    _k32.GlobalSize.restype = ctypes.c_size_t
GHND = 0x0042  # GMEM_MOVEABLE | GMEM_ZEROINIT (TWAINDSM's DSM_MemAllocate is GlobalAlloc as well)


def mem_alloc(size: int) -> int:
    h = _k32.GlobalAlloc(GHND, size)
    if not h:
        raise MemoryError("GlobalAlloc failed")
    return h


def mem_free(h):
    if h:
        _k32.GlobalFree(h)


class _Locked:
    """``with _Locked(h) as ptr:`` — GlobalLock/GlobalUnlock around a handle."""

    def __init__(self, h):
        self.h = h

    def __enter__(self) -> int:
        self.ptr = _k32.GlobalLock(self.h)
        if not self.ptr:
            raise MemoryError("GlobalLock failed")
        return self.ptr

    def __exit__(self, *exc):
        _k32.GlobalUnlock(self.h)


# ---------------------------------------------------------------- value coding
def fix32(value: float) -> tuple[int, int]:
    whole = int(value // 1)
    frac = int(round((value - whole) * 65536))
    if frac >= 65536:
        whole, frac = whole + 1, 0
    return whole, frac


def pack_item(item_type: int, value) -> bytes:
    fmt, size = _ITEM[item_type]
    if item_type == TWTY_FIX32:
        return struct.pack(fmt, *fix32(float(value)))
    if item_type == TWTY_BOOL:
        value = 1 if value else 0
    return struct.pack(fmt, int(value))


def unpack_item(item_type: int, raw: bytes):
    fmt, size = _ITEM[item_type]
    if item_type == TWTY_FIX32:
        whole, frac = struct.unpack(fmt, raw[:4])
        return whole + frac / 65536.0
    val = struct.unpack(fmt, raw[:size])[0]
    if item_type == TWTY_BOOL:
        return bool(val)
    if isinstance(val, bytes):
        return val.split(b"\0", 1)[0].decode("latin-1")
    return val


def text(field) -> str:
    raw = bytes(field)
    return raw.split(b"\0", 1)[0].decode("mbcs" if sys.platform == "win32" else "latin-1", "replace").strip()


def set_text(field_owner, name: str, value: str):
    setattr(field_owner, name, value.encode("ascii", "replace")[:33])


def app_identity() -> TW_IDENTITY:
    ident = TW_IDENTITY()
    ident.Id = 0
    ident.Version.MajorNum, ident.Version.MinorNum = 1, 0
    ident.Version.Language, ident.Version.Country = TWLG_ENGLISH, TWCY_USA
    set_text(ident.Version, "Info", "OMR Studio")
    ident.ProtocolMajor, ident.ProtocolMinor = 2, 4
    ident.SupportedGroups = DG_CONTROL | DG_IMAGE | DF_APP2
    set_text(ident, "Manufacturer", "OMR Studio")
    set_text(ident, "ProductFamily", "OMR Studio")
    set_text(ident, "ProductName", "OMR Studio")
    return ident


def source_info(ident: TW_IDENTITY) -> dict:
    return {"name": text(ident.ProductName), "manufacturer": text(ident.Manufacturer),
            "family": text(ident.ProductFamily), "version": text(ident.Version.Info),
            "protocol": f"{ident.ProtocolMajor}.{ident.ProtocolMinor}",
            "twain2": bool(ident.SupportedGroups & DF_DS2)}


def is_wia_bridge(info: dict) -> bool:
    """Windows' WIA-to-TWAIN compatibility sources ("WIA-<scanner>") would only scan through WIA again."""
    return info["name"].upper().startswith("WIA-")


# ----------------------------------------------------------------- DIB -> BMP
def dib_to_bmp(dib: bytes) -> bytes:
    """A packed DIB (BITMAPINFOHEADER + colour table + pixels, as TWAIN native transfers deliver it) as a .bmp file."""
    if len(dib) < 40:
        raise ValueError("The scanner sent an empty image.")
    hsize, width, height, _planes, bits, compression, image_size, _xppm, _yppm, clr_used = \
        struct.unpack_from("<IiiHHIIiiI", dib, 0)
    if hsize < 40 or width <= 0 or height == 0 or bits not in (1, 4, 8, 16, 24, 32):
        raise ValueError("The scanner sent an image in a format OMR Studio cannot read.")
    colors = clr_used or (1 << bits if bits <= 8 else 0)
    masks = 12 if compression == 3 and hsize == 40 else 0  # BI_BITFIELDS keeps three masks after a v1 header
    stride = ((width * bits + 31) // 32) * 4
    pixels = stride * abs(height) if compression in (0, 3) else (image_size or 0)
    offset = hsize + masks + colors * 4
    total = min(len(dib), offset + pixels) if pixels else len(dib)
    if total < offset + (pixels or 1):
        raise ValueError("The scanner sent an incomplete image.")
    header = struct.pack("<2sIHHI", b"BM", 14 + total, 0, 0, 14 + offset)
    return header + dib[:total]


def read_native_image(handle) -> bytes:
    """Copy (and free) the global-memory DIB a native transfer returned."""
    try:
        size = _k32.GlobalSize(handle)
        with _Locked(handle) as ptr:
            return ctypes.string_at(ptr, size)
    finally:
        mem_free(handle)


# -------------------------------------------------------------- message loop
if sys.platform == "win32":
    from ctypes import wintypes

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                     wintypes.HINSTANCE, wintypes.LPVOID]
    _u32.CreateWindowExW.restype = wintypes.HWND
    _u32.DestroyWindow.argtypes = [wintypes.HWND]
    _u32.PeekMessageW.argtypes = [POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    _u32.TranslateMessage.argtypes = [POINTER(wintypes.MSG)]
    _u32.DispatchMessageW.argtypes = [POINTER(wintypes.MSG)]
    _u32.DispatchMessageW.restype = ctypes.c_ssize_t
    _u32.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, c_void_p, wintypes.BOOL, wintypes.DWORD,
                                               wintypes.DWORD]
    _u32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _k32.GetModuleHandleW.restype = wintypes.HMODULE
    _k32.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
PM_REMOVE, QS_ALLINPUT, WS_POPUP = 0x0001, 0x04FF, 0x80000000


def create_hidden_window(rect=None) -> int:
    """An invisible top-level window: TWAIN needs a parent window and its messages run through our loop. It sits
    over the app window (``rect``) so a driver window that centres on its parent appears over OMR Studio."""
    if rect:
        x, y, w, h = (int(v) for v in rect)
    else:
        sw, sh = _u32.GetSystemMetrics(0), _u32.GetSystemMetrics(1)
        w, h = 800, 600
        x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2)
    hwnd = _u32.CreateWindowExW(0, "STATIC", "OMR Studio scanner", WS_POPUP, x, y, max(w, 200), max(h, 150), None,
                                None, _k32.GetModuleHandleW(None), None)
    if not hwnd:
        raise OSError(f"CreateWindowEx failed ({ctypes.get_last_error()})")
    return hwnd


def destroy_window(hwnd):
    if hwnd:
        _u32.DestroyWindow(hwnd)


def load_dsm():
    """DSM_Entry of the TWAIN Data Source Manager of this process's bitness (64-bit: System32\\TWAINDSM.dll)."""
    buf = ctypes.create_unicode_buffer(260)
    _k32.GetSystemDirectoryW(buf, 260)
    path = Path(buf.value) / "TWAINDSM.dll"  # never from the current folder or PATH
    if not path.exists():
        raise TwainError(MSG_NO_DSM)
    try:
        dll = ctypes.WinDLL(str(path))
        entry = dll.DSM_Entry
    except (OSError, AttributeError) as e:
        log.error("loading %s failed: %s", path, e)
        raise TwainError(MSG_NO_DSM) from e
    entry.argtypes = [POINTER(TW_IDENTITY), POINTER(TW_IDENTITY), TW_UINT32, TW_UINT16, TW_UINT16, TW_MEMREF]
    entry.restype = TW_UINT16
    entry._omr_dll = dll  # keep the DLL loaded as long as the function is used
    return entry


# ------------------------------------------------------------------- session
class Twain:
    """One application connection to the TWAIN DSM and (at most) one open data source.

    ``entry`` is DSM_Entry (or a stand-in with the same C signature, used by the tests). All calls must come
    from the thread that created the window ``hwnd``, which also has to run :meth:`pump`.
    """

    def __init__(self, entry, hwnd: int):
        self.entry = entry
        self.hwnd = hwnd
        self._hwnd = c_void_p(hwnd)
        self.app = app_identity()
        self.src: TW_IDENTITY | None = None
        self.state = 2
        self.events: collections.deque = collections.deque()  # MSG_XFERREADY / MSG_CLOSEDSREQ … from the source
        self._callback = None
        self.ui = TW_USERINTERFACE()
        self.trace: list = []  # (triplet, rc, cc) of failed calls, for the log

    # -- raw calls -----------------------------------------------------------
    def call(self, dest, dg: int, dat: int, msg: int, data) -> int:
        """DSM_Entry(app, dest, DG, DAT, MSG, &data). ``data`` is a ctypes object (passed by address) or None."""
        pdata = None if data is None else ctypes.addressof(data)
        return self.entry(byref(self.app), byref(dest) if dest is not None else None, dg, dat, msg, pdata)

    def condition(self, dest=None) -> int:
        st = TW_STATUS()
        rc = self.call(dest, DG_CONTROL, DAT_STATUS, MSG_GET, st)
        return st.ConditionCode if rc == TWRC_SUCCESS else TWCC_BUMMER

    def _fail(self, what: str, rc: int, dest=None) -> int:
        cc = self.condition(dest)
        self.trace.append((what, rc, cc))
        log.info("TWAIN %s -> rc=%s cc=%s", what, rc, cc)
        return cc

    # -- DSM -----------------------------------------------------------------
    def open_dsm(self):
        rc = self.call(None, DG_CONTROL, DAT_PARENT, MSG_OPENDSM, self._hwnd)
        if rc != TWRC_SUCCESS:
            cc = self._fail("OPENDSM", rc)
            raise TwainError(MSG_NO_DSM, cc)
        self.state = 3
        if not self.app.SupportedGroups & DF_DSM2:
            log.info("the TWAIN manager is not TWAIN 2 (no callbacks)")

    def close_dsm(self):
        if self.state == 3:
            self.call(None, DG_CONTROL, DAT_PARENT, MSG_CLOSEDSM, self._hwnd)
            self.state = 2

    def sources(self) -> list[TW_IDENTITY]:
        out = []
        ident = TW_IDENTITY()
        rc = self.call(None, DG_CONTROL, DAT_IDENTITY, MSG_GETFIRST, ident)
        while rc == TWRC_SUCCESS:
            out.append(ident)
            ident = TW_IDENTITY()
            rc = self.call(None, DG_CONTROL, DAT_IDENTITY, MSG_GETNEXT, ident)
        return out

    # -- data source -----------------------------------------------------------
    def open_source(self, name: str):
        match = next((s for s in self.sources() if text(s.ProductName) == name), None)
        if match is None:
            raise TwainError(MSG_NOT_FOUND)
        rc = self.call(None, DG_CONTROL, DAT_IDENTITY, MSG_OPENDS, match)
        if rc != TWRC_SUCCESS:
            cc = self._fail("OPENDS", rc)
            specific = (TWCC_NODS, TWCC_MAXCONNECTIONS, TWCC_DENIED, TWCC_CHECKDEVICEONLINE, TWCC_LOWMEMORY)
            raise TwainError(TWCC_MESSAGES[cc] if cc in specific else MSG_CANT_OPEN, cc)
        self.src = match
        self.state = 4
        log.info("opened %s", source_info(match))

    def register_callback(self) -> bool:
        """TWAIN 2: the source tells us about XFERREADY/CLOSEDSREQ through a callback (on any thread)."""
        if not (self.app.SupportedGroups & DF_DSM2 and self.src.SupportedGroups & DF_DS2):
            return False

        def on_event(_origin, _dest, _dg, _dat, msg, _data):
            self.events.append(int(msg))  # deque.append is thread-safe; the loop picks it up
            return TWRC_SUCCESS

        self._callback = DSMENTRYPROC(on_event)  # keep a reference for as long as the source is open
        cb = TW_CALLBACK(ctypes.cast(self._callback, c_void_p).value, 0, 0)
        rc = self.call(self.src, DG_CONTROL, DAT_CALLBACK, MSG_REGISTER_CALLBACK, cb)
        if rc != TWRC_SUCCESS:
            self._fail("REGISTER_CALLBACK", rc, self.src)
            return False
        return True

    def close_source(self):
        if self.state == 4 and self.src is not None:
            self.call(None, DG_CONTROL, DAT_IDENTITY, MSG_CLOSEDS, self.src)
            self.state = 3

    # -- capabilities -----------------------------------------------------------
    def set_cap(self, cap: int, item_type: int, value) -> bool:
        """MSG_SET with a one-value container; True when the source took it (maybe rounded: see get_cap)."""
        h = mem_alloc(sizeof(TW_ONEVALUE))
        try:
            with _Locked(h) as ptr:
                ov = TW_ONEVALUE.from_address(ptr)
                ov.ItemType = item_type
                ctypes.memmove(ptr + TW_ONEVALUE.Item.offset, pack_item(item_type, value).ljust(4, b"\0"), 4)
            return self._set(cap, TWON_ONEVALUE, h, value)
        finally:
            mem_free(h)

    def set_cap_array(self, cap: int, item_type: int, values: list) -> bool:
        _fmt, size = _ITEM[item_type]
        h = mem_alloc(sizeof(TW_ARRAY) + size * max(1, len(values)))
        try:
            with _Locked(h) as ptr:
                arr = TW_ARRAY.from_address(ptr)
                arr.ItemType, arr.NumItems = item_type, len(values)
                for i, v in enumerate(values):
                    ctypes.memmove(ptr + sizeof(TW_ARRAY) + i * size, pack_item(item_type, v), size)
            return self._set(cap, TWON_ARRAY, h, values)
        finally:
            mem_free(h)

    def _set(self, cap, con_type, h, value) -> bool:
        c = TW_CAPABILITY(cap, con_type, h)
        rc = self.call(self.src, DG_CONTROL, DAT_CAPABILITY, MSG_SET, c)
        name = CAP_NAMES.get(cap, hex(cap))
        if rc in (TWRC_SUCCESS, TWRC_CHECKSTATUS):
            log.info("set %s=%s%s", name, value, " (changed by the scanner)" if rc == TWRC_CHECKSTATUS else "")
            return True
        cc = self._fail(f"SET {name}={value}", rc, self.src)
        return cc == TWCC_SUCCESS

    def get_cap(self, cap: int, msg: int = MSG_GETCURRENT):
        """The current value (a list for an array), or None when the source does not support the capability."""
        c = TW_CAPABILITY(cap, 0, None)
        rc = self.call(self.src, DG_CONTROL, DAT_CAPABILITY, msg, c)
        if rc != TWRC_SUCCESS:
            self._fail(f"GET {CAP_NAMES.get(cap, hex(cap))}", rc, self.src)
            return None
        try:
            return self._read_container(c.ConType, c.hContainer) if c.hContainer else None
        except (KeyError, ValueError, struct.error, MemoryError) as e:
            log.info("unreadable value of %s: %s", CAP_NAMES.get(cap, hex(cap)), e)
            return None
        finally:
            mem_free(c.hContainer)

    @staticmethod
    def _read_container(con_type: int, h):
        with _Locked(h) as ptr:
            if con_type == TWON_ONEVALUE:
                ov = TW_ONEVALUE.from_address(ptr)
                return unpack_item(ov.ItemType, ctypes.string_at(ptr + TW_ONEVALUE.Item.offset, 4))
            if con_type == TWON_RANGE:
                rg = TW_RANGE.from_address(ptr)
                return unpack_item(rg.ItemType, struct.pack("<I", rg.CurrentValue))
            if con_type in (TWON_ENUMERATION, TWON_ARRAY):
                head = TW_ENUMERATION if con_type == TWON_ENUMERATION else TW_ARRAY
                hd = head.from_address(ptr)
                _fmt, size = _ITEM[hd.ItemType]
                n = min(int(hd.NumItems), 4096)
                items = [unpack_item(hd.ItemType, ctypes.string_at(ptr + sizeof(head) + i * size, size))
                         for i in range(n)]
                if con_type == TWON_ENUMERATION:
                    return items[hd.CurrentIndex] if 0 <= hd.CurrentIndex < n else None
                return items
        raise ValueError(f"container type {con_type}")

    # -- acquisition -----------------------------------------------------------
    def enable(self, show_ui: bool):
        self.ui = TW_USERINTERFACE(1 if show_ui else 0, 0, self.hwnd)
        rc = self.call(self.src, DG_CONTROL, DAT_USERINTERFACE, MSG_ENABLEDS, self.ui)
        if rc == TWRC_CANCEL:
            return False  # the user closed the scanner's window
        if rc not in (TWRC_SUCCESS, TWRC_CHECKSTATUS):
            cc = self._fail("ENABLEDS", rc, self.src)
            specific = (TWCC_PAPERJAM, TWCC_INTERLOCK, TWCC_NOMEDIA, TWCC_LOWMEMORY, TWCC_MAXCONNECTIONS, TWCC_DENIED,
                        TWCC_BADVALUE, TWCC_CAPUNSUPPORTED, TWCC_PAPERDOUBLEFEED)
            raise TwainError(TWCC_MESSAGES[cc] if cc in specific else MSG_OFFLINE, cc)  # mostly: scanner switched off
        self.state = 5
        return True

    def disable(self):
        if self.state >= 6:
            self.reset()
        if self.state == 5:
            self.call(self.src, DG_CONTROL, DAT_USERINTERFACE, MSG_DISABLEDS, self.ui)
            self.state = 4

    def pump(self, wait_ms: int = 0):
        """Run the window messages of this thread (the driver needs them) and pick up the source's messages."""
        if wait_ms:
            _u32.MsgWaitForMultipleObjects(0, None, False, wait_ms, QS_ALLINPUT)
        msg = wintypes.MSG()
        while _u32.PeekMessageW(byref(msg), None, 0, 0, PM_REMOVE):
            handled = False
            if self.state >= 5 and self.src is not None:
                ev = TW_EVENT(ctypes.addressof(msg), MSG_NULL)
                rc = self.call(self.src, DG_CONTROL, DAT_EVENT, MSG_PROCESSEVENT, ev)
                if ev.TWMessage != MSG_NULL:
                    self.events.append(int(ev.TWMessage))
                handled = rc == TWRC_DSEVENT
            if not handled:
                _u32.TranslateMessage(byref(msg))
                _u32.DispatchMessageW(byref(msg))

    def wait_event(self, give_up, timeout: float | None = None):
        """The next message from the source (MSG_XFERREADY, MSG_CLOSEDSREQ…), or None when ``give_up()``."""
        t0 = time.monotonic()
        while True:
            while self.events:
                ev = self.events.popleft()
                if ev != MSG_DEVICEEVENT:
                    return ev
            if give_up() or (timeout is not None and time.monotonic() - t0 > timeout):
                return None
            self.pump(30)

    def native_transfer(self) -> tuple[int, int | None]:
        """State 6 -> 7: (TWRC_XFERDONE, handle) / (TWRC_CANCEL, None) / (TWRC_FAILURE, None: still state 6)."""
        h = c_void_p()
        rc = self.call(self.src, DG_IMAGE, DAT_IMAGENATIVEXFER, MSG_GET, h)
        if rc == TWRC_XFERDONE:
            self.state = 7
            return rc, h.value
        if rc == TWRC_CANCEL:
            self.state = 7
            if h.value:
                mem_free(h.value)
            return rc, None
        return TWRC_FAILURE, None

    def _pending(self, msg: int, what: str) -> int | None:
        px = TW_PENDINGXFERS()
        rc = self.call(self.src, DG_CONTROL, DAT_PENDINGXFERS, msg, px)
        if rc != TWRC_SUCCESS:
            self._fail(what, rc, self.src)
            return None
        return ctypes.c_int16(px.Count).value  # -1 = more to come, number unknown

    def end_transfer(self) -> int:
        """State 7 -> 6 (more pages pending) or 5 (done). Returns the pending count."""
        count = self._pending(MSG_ENDXFER, "ENDXFER")
        if count is None:  # should not happen: fall back to ending the batch
            self.state = 6
            self.reset()
            return 0
        self.state = 6 if count != 0 else 5
        return count

    def stop_feeder(self) -> int | None:
        """State 6: stop pulling in new sheets; sheets already in the scanner are still transferred."""
        count = self._pending(MSG_STOPFEEDER, "STOPFEEDER")
        if count == 0:
            self.state = 5
        return count

    def reset(self):
        """State 6 -> 5: drop all pending transfers."""
        if self.state >= 6:
            self._pending(MSG_RESET, "RESET")
            self.state = 5

    def close(self):
        """Back to state 2 from wherever we are (best effort, never raises)."""
        try:
            if self.state == 7:
                self._pending(MSG_ENDXFER, "ENDXFER")
                self.state = 6
            self.disable()
            self.close_source()
            self.close_dsm()
        except Exception:
            log.exception("closing TWAIN failed")


# ---------------------------------------------------------------- the scan job
class Control:
    """Commands from the app (any thread): release / hold / resume / stop, and the step mode of "pause"."""

    def __init__(self, step_mode: bool = False):
        self.step_mode = step_mode
        self.stop = False
        self.hold = False
        self.go = threading.Event()
        self.go.set()

    def command(self, cmd: dict):
        name = cmd.get("cmd")
        if name == "release":
            self.go.set()
        elif name == "hold":
            self.hold = True
        elif name == "resume":
            self.hold = False
            self.go.set()
        elif name == "step":
            self.step_mode = bool(cmd.get("on"))
            if not self.step_mode:
                self.go.set()
        elif name == "stop":
            self.stop = True
            self.go.set()

    def must_wait(self) -> bool:
        return not self.stop and (self.hold or not self.go.is_set())


def negotiate(tw: Twain, job: dict) -> dict:
    """Set the capabilities for a fast, clean OMR scan (state 4). Unsupported ones are skipped and logged."""
    got = {}
    tw.set_cap(ICAP_XFERMECH, TWTY_UINT16, TWSX_NATIVE)
    feeder = bool(job.get("feeder", True))
    if feeder:
        on = tw.get_cap(CAP_FEEDERENABLED) if not tw.set_cap(CAP_FEEDERENABLED, TWTY_BOOL, True) else True
        if on is None:  # no feeder switch: a feeder-only scanner (like most document scanners) still has one
            on = tw.get_cap(CAP_FEEDERLOADED) is not None or tw.get_cap(CAP_AUTOFEED) is not None
        feeder = bool(on)
    else:
        tw.set_cap(CAP_FEEDERENABLED, TWTY_BOOL, False)
    if feeder:
        tw.set_cap(CAP_DUPLEXENABLED, TWTY_BOOL, bool(job.get("duplex")))
        # continuous feeding: the next sheet is pulled in while this one is transferred
        got["autofeed"] = tw.set_cap(CAP_AUTOFEED, TWTY_BOOL, int(job.get("max_pages") or 0) != 1)
    pixel = PIXEL_TYPES.get(job.get("color") or "gray", TWPT_GRAY)
    tw.set_cap(ICAP_PIXELTYPE, TWTY_UINT16, pixel)
    if pixel == TWPT_GRAY:
        tw.set_cap(ICAP_BITDEPTH, TWTY_UINT16, 8)
    tw.set_cap(ICAP_UNITS, TWTY_UINT16, TWUN_INCHES)
    dpi = int(job.get("dpi") or 200)
    tw.set_cap(ICAP_XRESOLUTION, TWTY_FIX32, dpi)
    tw.set_cap(ICAP_YRESOLUTION, TWTY_FIX32, dpi)
    paper = job.get("paper") or "auto"
    if paper == "auto":
        if not tw.set_cap(ICAP_AUTOSIZE, TWTY_UINT16, TWAS_AUTO):
            tw.set_cap(ICAP_SUPPORTEDSIZES, TWTY_UINT16, TWSS_A4)  # the printed sheets are A4
    elif paper in ("a4", "letter"):
        tw.set_cap(ICAP_AUTOSIZE, TWTY_UINT16, TWAS_NONE)
        tw.set_cap(ICAP_SUPPORTEDSIZES, TWTY_UINT16, TWSS_A4 if paper == "a4" else TWSS_USLETTER)
    tw.set_cap(ICAP_AUTODISCARDBLANKPAGES, TWTY_INT32, TWBP_DISABLE)  # a lightly marked sheet must never vanish
    if feeder and job.get("double_feed", True):
        got["double_feed"] = (tw.set_cap_array(CAP_DOUBLEFEEDDETECTION, TWTY_UINT16, [TWDF_ULTRASONIC])
                              or tw.set_cap(CAP_DOUBLEFEEDDETECTION, TWTY_UINT16, TWDF_ULTRASONIC))
        if got["double_feed"]:
            if not tw.set_cap_array(CAP_DOUBLEFEEDDETECTIONRESPONSE, TWTY_UINT16, [TWDP_STOP]):
                tw.set_cap(CAP_DOUBLEFEEDDETECTIONRESPONSE, TWTY_UINT16, TWDP_STOP)
    elif feeder and job.get("double_feed") is False:
        tw.set_cap_array(CAP_DOUBLEFEEDDETECTION, TWTY_UINT16, [])
    if not job.get("show_ui"):
        tw.set_cap(CAP_INDICATORS, TWTY_BOOL, False)  # no progress window popping up over the app
    tw.set_cap(CAP_XFERCOUNT, TWTY_INT16, int(job.get("max_pages") or 0) or -1)
    got.update(feeder=feeder, dpi=tw.get_cap(ICAP_XRESOLUTION), pixel=tw.get_cap(ICAP_PIXELTYPE),
               duplex=tw.get_cap(CAP_DUPLEXENABLED) if feeder else False)
    log.info("negotiated %s", got)
    return got


def feeder_is_empty(tw: Twain) -> bool:
    if tw.get_cap(CAP_PAPERDETECTABLE) is False:
        return False  # the scanner cannot tell: just try
    return tw.get_cap(CAP_FEEDERLOADED) is False


def run_scan(tw: Twain, job: dict, ctl: Control, emit) -> tuple[int, str]:
    """Scan until the feeder is empty, ``max_pages`` pages were scanned or the app says stop.

    Pages are written to ``job["out_dir"]`` as .bmp files; ``emit(event_dict)`` reports them. In step mode the
    next sheet is only transferred after ``release`` (the app checks each sheet first). Returns (pages, error).
    """
    out_dir = Path(job["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    max_pages = int(job.get("max_pages") or 0)
    show_ui = bool(job.get("show_ui"))
    pages, error = 0, ""
    emit({"ev": "status", "key": "Connecting to the scanner…", "n": 0})
    tw.open_dsm()
    tw.open_source(job["source"])
    tw.register_callback()
    got = negotiate(tw, job)
    feeder = got.get("feeder")
    if feeder and not show_ui and feeder_is_empty(tw):
        if job.get("flatbed_fallback") and tw.set_cap(CAP_FEEDERENABLED, TWTY_BOOL, False):
            log.info("feeder empty: scanning from the glass")
            feeder = False
            tw.set_cap(CAP_XFERCOUNT, TWTY_INT16, max_pages or 1)
        else:
            raise TwainError(MSG_EMPTY, TWCC_NOMEDIA)
    if ctl.stop:
        return 0, ""
    if not tw.enable(show_ui):
        return 0, ""
    if show_ui:
        emit({"ev": "status", "key": STATUS_UI, "n": 0})
    stop_sent = stop_unsafe = False
    drain = 0  # sheets transferred after Stop (those already inside the scanner)
    while True:
        ev = tw.wait_event(lambda: ctl.stop)
        if ev is None or ev in (MSG_CLOSEDSREQ, MSG_CLOSEDSOK):
            break
        if ev != MSG_XFERREADY:
            continue
        tw.state = 6
        while tw.state == 6:
            if ctl.stop:
                if not stop_sent:
                    stop_sent = True
                    left = tw.stop_feeder()
                    log.info("stop: %s sheet(s) still in the scanner", left)
                    if left is None:  # the source cannot stop its feeder politely
                        tw.reset()
                        stop_unsafe = pages > 0
                        break
                    if left == 0:
                        tw.reset()
                        break
                elif drain >= 10:  # a source that keeps feeding after STOPFEEDER: cut it off
                    tw.reset()
                    break
            elif ctl.must_wait():
                emit({"ev": "status", "key": "Scanner paused", "n": 0})
                while ctl.must_wait():
                    tw.pump(30)
                continue  # look at Stop first
            emit({"ev": "status", "key": "Scanning page {n}…", "n": pages + 1})
            rc, handle = tw.native_transfer()
            if rc == TWRC_XFERDONE:
                try:
                    path = save_page(out_dir, handle)
                except (ValueError, MemoryError, OSError) as e:
                    log.error("page %d: %s", pages + 1, e)
                    tw.end_transfer()
                    tw.reset()
                    error = str(e)
                    break
                pages += 1
                drain += 1 if stop_sent else 0
                if ctl.step_mode:
                    ctl.go.clear()  # before telling the app, so a quick release is never lost
                emit({"ev": "page", "path": str(path), "n": pages})
                left = tw.end_transfer()
                if left != 0 and max_pages and pages >= max_pages:
                    tw.reset()
            elif rc == TWRC_CANCEL:  # cancelled in the scanner's own window
                tw.end_transfer()
                tw.reset()
                if not show_ui:
                    break
            else:
                cc = tw._fail("IMAGENATIVEXFER", rc, tw.src)
                tw.reset()
                if cc == TWCC_NOMEDIA and pages > 0:
                    break  # the feeder ran empty: done
                if cc == TWCC_NOMEDIA and job.get("flatbed_fallback") and feeder and pages == 0:
                    pages, error = _scan_glass(tw, out_dir, ctl, emit)
                    break
                error = friendly_cc(cc)
                break
        if not show_ui or error or ctl.stop or (max_pages and pages >= max_pages):
            break
        # the scanner's own window stays open for another stack until the user closes it
    if stop_unsafe:
        error = error or MSG_STOP_UNSAFE
    return pages, error


def save_page(out_dir: Path, handle) -> Path:
    """Write a native transfer's image as scan-<time>-<random>.bmp (complete before the app hears of it)."""
    bmp = dib_to_bmp(read_native_image(handle))
    path = out_dir / f"scan-{time.strftime('%H%M%S')}-{os.urandom(3).hex()}.bmp"
    part = path.with_suffix(".part")
    part.write_bytes(bmp)
    os.replace(part, path)
    return path


def _scan_glass(tw: Twain, out_dir: Path, ctl: Control, emit) -> tuple[int, str]:
    """The key sheet was not in the feeder: scan the glass instead (state 5 -> 4 -> 7 -> 5)."""
    tw.disable()
    if not tw.set_cap(CAP_FEEDERENABLED, TWTY_BOOL, False):
        return 0, MSG_EMPTY
    tw.set_cap(CAP_XFERCOUNT, TWTY_INT16, 1)
    if not tw.enable(False):
        return 0, ""
    if tw.wait_event(lambda: ctl.stop, timeout=60) != MSG_XFERREADY:
        return 0, "" if ctl.stop else MSG_EMPTY
    tw.state = 6
    rc, handle = tw.native_transfer()
    if rc != TWRC_XFERDONE:
        cc = tw._fail("IMAGENATIVEXFER (glass)", rc, tw.src) if rc == TWRC_FAILURE else None
        if rc == TWRC_CANCEL:
            tw.end_transfer()
        tw.reset()
        return 0, friendly_cc(cc, MSG_EMPTY) if rc == TWRC_FAILURE else ""
    path = save_page(out_dir, handle)
    emit({"ev": "page", "path": str(path), "n": 1})
    if tw.end_transfer() != 0:
        tw.reset()
    return 1, ""
