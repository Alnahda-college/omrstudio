"""Which scanners are there and which driver scans with each one.

A scanner usually has two Windows drivers. TWAIN (from the scanner maker, e.g. Epson Scan 2) keeps the document
feeder running for the whole stack; WIA (built into Windows) starts a new scan for every page, which makes the
feeder stop between sheets. ``scan_driver`` = "auto" lists each scanner once and uses TWAIN when it has one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

TWAIN_PREFIX = "twain:"


@dataclass
class Scanner:
    id: str  # what scanning uses: "twain:<product name>" or a WIA device id
    name: str  # shown to the user
    driver: str  # "twain" | "wia"
    ids: tuple = field(default_factory=tuple)  # every id of this scanner, so a saved WIA id finds its TWAIN twin


def is_twain(scanner_id: str | None) -> bool:
    return bool(scanner_id) and scanner_id.startswith(TWAIN_PREFIX)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def same_device(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    return bool(na and nb) and (na == nb or (min(len(na), len(nb)) >= 5 and (na in nb or nb in na)))


def list_scanners(driver: str = "auto", refresh: bool = False) -> list[Scanner]:
    """Scanners for the Scan step (call from a worker thread: finding TWAIN drivers takes a moment)."""
    from . import wia
    from .twain_thread import twain_sources

    wia_list = wia.list_scanners() if driver in ("auto", "wia") else []
    twain_list = twain_sources(refresh) if driver in ("auto", "twain") else []
    out: list[Scanner] = []
    for src in twain_list:
        sid = TWAIN_PREFIX + src["name"]
        twins = [wid for wid, wname in wia_list if same_device(wname, src["name"])]
        out.append(Scanner(sid, src["name"], "twain", (sid, *twins)))
    for wid, wname in wia_list:
        if not any(wid in s.ids for s in out):
            out.append(Scanner(wid, wname, "wia", (wid,)))
    return out


def find(scanners: list[Scanner], scanner_id: str | None) -> Scanner | None:
    return next((s for s in scanners if scanner_id and scanner_id in s.ids), None)


def make_scan_thread(scanner_id: str, out_dir: Path, dpi: int = 200, color: str = "gray", feeder: bool = True,
                     duplex: bool = False, parent=None, max_pages: int = 0, flatbed_fallback: bool = False,
                     show_ui: bool = False, parent_rect=None):
    """A scanner thread for that scanner's driver (both have the same signals and controls)."""
    from ..settings import SETTINGS

    if is_twain(scanner_id):
        from .twain_thread import TwainScanThread

        return TwainScanThread(scanner_id[len(TWAIN_PREFIX):], out_dir, dpi, color, feeder, duplex, parent,
                               max_pages=max_pages, flatbed_fallback=flatbed_fallback, show_ui=show_ui,
                               paper=SETTINGS["scan_paper"], double_feed=bool(SETTINGS["scan_double_feed"]),
                               parent_rect=parent_rect)
    from .wia import ScanThread

    return ScanThread(scanner_id, out_dir, dpi, color, feeder, duplex, parent, max_pages=max_pages,
                      flatbed_fallback=flatbed_fallback)
