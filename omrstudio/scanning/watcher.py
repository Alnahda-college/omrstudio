"""Hot folder: import every new scan that a scanner/copier saves into a folder."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..engine.loader import is_supported


class FolderWatcher(QObject):
    fileReady = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.folder: Path | None = None
        self._seen: set = set()
        self._pending: dict = {}  # path -> (size, stable polls)
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._poll)

    def start(self, folder: str, include_existing: bool = False) -> bool:
        p = Path(folder)
        if not p.is_dir():
            return False
        self.folder = p
        self._pending.clear()
        self._seen = set() if include_existing else {e.path for e in self._scan()}
        self._timer.start()
        return True

    def stop(self):
        self._timer.stop()
        self.folder = None

    def active(self) -> bool:
        return self._timer.isActive()

    def _scan(self):
        try:
            return [e for e in os.scandir(self.folder) if e.is_file() and is_supported(e.name)]
        except OSError:
            return []

    def _poll(self):
        if not self.folder:
            return
        for e in self._scan():
            if e.path in self._seen:
                continue
            try:
                size = e.stat().st_size
            except OSError:
                continue
            prev = self._pending.get(e.path)
            if prev and prev[0] == size and size > 0:
                if prev[1] >= 1 and self._unlocked(e.path):
                    self._seen.add(e.path)
                    self._pending.pop(e.path, None)
                    self.fileReady.emit(e.path)
                else:
                    self._pending[e.path] = (size, prev[1] + 1)
            else:
                self._pending[e.path] = (size, 0)

    @staticmethod
    def _unlocked(path: str) -> bool:
        try:
            with open(path, "rb"):
                return True
        except OSError:
            return False
