"""Base class for exam tabs: session wiring, debounced visibility-aware refresh, and unsaved edits.

Tabs that edit important data (answer key, Review corrections, Results cells) keep the edits pending
until Save; ``resolve_unsaved()`` asks Save / Discard / Cancel before the tab is left.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget

from .. import widgets


class ExamTab(QWidget):
    def __init__(self, ws):
        super().__init__()
        self.ws = ws
        self.mw = ws.mw
        self.session = None
        self._dirty = True
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._do_refresh)
        save = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self)  # Ctrl+S
        save.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        save.activated.connect(self._save_shortcut)

    # --------------------------------------------- unsaved edits (Save / Discard)
    def unsaved_changes(self) -> str:
        """What is edited but not saved yet, in a few words ("" = nothing). Editing tabs override it."""
        return ""

    def save_changes(self) -> bool:
        """Store the pending edits. Returns False if they could not be saved."""
        return True

    def discard_changes(self):
        """Throw the pending edits away."""

    def resolve_unsaved(self, title: str | None = None) -> bool:
        """Before leaving the tab, or running a command that needs the saved state: Save / Discard / Cancel.
        False = the user chose to stay."""
        return widgets.resolve_unsaved(self, self.unsaved_changes(), self.save_changes, self.discard_changes, title)

    def unsaved_state_changed(self):
        """Edits became pending or were saved/discarded: update the step bar's marker."""
        self.ws.update_unsaved_marks()

    def _save_shortcut(self):
        if self.unsaved_changes():
            self.save_changes()

    @property
    def info_bar(self):
        return self.ws.info_bar

    def set_session(self, s):
        if self.session is not None:
            for sig, slot in self._connections():
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
        self.session = s
        for sig, slot in self._connections():
            sig.connect(slot)
        self.session_changed()
        self.mark_dirty()

    def _connections(self):
        s = self.session
        return [(s.sheetsChanged, self.mark_dirty), (s.keyChanged, self.mark_dirty),
                (s.examChanged, self.mark_dirty), (s.sheetUpdated, self.on_sheet_updated)]

    def session_changed(self):
        """Override: rebuild things that depend on the layout (columns, choices)."""

    def mark_dirty(self, *_):
        self._dirty = True
        if self.isVisible():
            self._timer.start()

    def on_sheet_updated(self, sheet_id: int):
        self.mark_dirty()

    def activated(self):
        if self._dirty:
            self._do_refresh()

    def showEvent(self, e):
        super().showEvent(e)
        if self._dirty:
            self._timer.start(0)

    def _do_refresh(self):
        if self.session is None:
            return
        self._dirty = False
        self.refresh()

    def refresh(self):
        """Override."""
