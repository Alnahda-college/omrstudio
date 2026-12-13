"""Where OMR Studio keeps its files."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path


def app_root() -> Path:
    """Folder containing bundled resources (source tree or PyInstaller bundle)."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def config_dir() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    d = base / "OMR Studio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    d = base / "OMR Studio" / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_data_dir() -> Path:
    docs = Path.home() / "Documents"
    try:  # honour a relocated "Documents" folder
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            docs = Path(buf.value)
    except Exception:
        pass
    return docs / "OMR Studio"


def slugify(text: str, max_len: int = 40) -> str:
    text = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "", text or "").strip().replace(" ", "-")
    return (text[:max_len].rstrip("-.") or "item")


def safe_filename(text: str, max_len: int = 80) -> str:
    text = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", text or "").strip()
    return (text[:max_len].rstrip(". ") or "file")
