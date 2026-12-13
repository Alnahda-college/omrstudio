"""Icon helper over QtAwesome (Material Design Icons); degrades to no icon if unavailable."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtGui import QIcon

from . import theme

try:
    import qtawesome as qta
except Exception:  # pragma: no cover
    qta = None

ALIASES = {
    "home": "mdi6.home-variant-outline", "exams": "mdi6.file-document-multiple-outline",
    "sheet": "mdi6.file-table-box-outline", "classes": "mdi6.account-group-outline", "activity": "mdi6.history",
    "settings": "mdi6.cog-outline", "help": "mdi6.help-circle-outline", "scanner": "mdi6.scanner",
    "import": "mdi6.tray-arrow-down", "folder": "mdi6.folder-outline", "folder_open": "mdi6.folder-open-outline",
    "ok": "mdi6.check-circle", "check": "mdi6.check", "warn": "mdi6.alert", "error": "mdi6.alert-circle",
    "info": "mdi6.information-outline", "pdf": "mdi6.file-pdf-box", "excel": "mdi6.microsoft-excel",
    "print": "mdi6.printer-outline", "search": "mdi6.magnify", "add": "mdi6.plus", "edit": "mdi6.pencil-outline",
    "delete": "mdi6.trash-can-outline", "chart": "mdi6.chart-bar", "table": "mdi6.table", "key": "mdi6.key-variant",
    "review": "mdi6.eye-check-outline", "back": "mdi6.arrow-left", "forward": "mdi6.arrow-right",
    "next": "mdi6.chevron-right", "prev": "mdi6.chevron-left", "zoom_in": "mdi6.magnify-plus-outline",
    "zoom_out": "mdi6.magnify-minus-outline", "fit": "mdi6.fit-to-page-outline", "refresh": "mdi6.refresh",
    "copy": "mdi6.content-copy", "export": "mdi6.export-variant", "upload": "mdi6.upload", "download": "mdi6.download",
    "close": "mdi6.close", "flag": "mdi6.flag-outline", "image": "mdi6.file-image-outline",
    "dashboard": "mdi6.view-dashboard-outline", "design": "mdi6.pencil-ruler", "template": "mdi6.vector-square",
    "corners": "mdi6.crop-free", "eye": "mdi6.eye-outline", "eye_off": "mdi6.eye-off-outline",
    "more": "mdi6.dots-horizontal", "student": "mdi6.account-outline", "report": "mdi6.file-chart-outline",
    "stats": "mdi6.chart-box-outline", "similar": "mdi6.account-multiple-check-outline",
    "objectives": "mdi6.target", "annotate": "mdi6.draw", "sparkle": "mdi6.creation-outline",
    "keyboard": "mdi6.keyboard-outline", "paste": "mdi6.content-paste", "clear": "mdi6.eraser",
    "watch": "mdi6.folder-eye-outline", "stop": "mdi6.stop-circle-outline", "play": "mdi6.play-circle-outline",
    "drop": "mdi6.cloud-upload-outline", "school": "mdi6.school-outline", "list": "mdi6.format-list-checks",
    "grade": "mdi6.trophy-outline", "duplicate": "mdi6.content-duplicate", "archive": "mdi6.archive-outline",
    "language": "mdi6.translate", "theme": "mdi6.theme-light-dark", "backup": "mdi6.backup-restore",
    "rotate": "mdi6.rotate-right", "filter": "mdi6.filter-variant", "columns": "mdi6.view-column-outline",
    "calendar": "mdi6.calendar-blank-outline", "hash": "mdi6.pound", "version": "mdi6.alpha-v-box-outline",
    "logo": "mdi6.checkbox-marked-circle-outline", "tune": "mdi6.tune-variant",
    "points": "mdi6.numeric", "partial": "mdi6.circle-half-full", "snap": "mdi6.magnet",
    "pause": "mdi6.pause-circle-outline", "undo": "mdi6.undo-variant", "redo": "mdi6.redo-variant",
    "chevron_down": "mdi6.chevron-down",
    "at_end": "mdi6.playlist-check", "rescan": "mdi6.file-restore-outline",
    # review problem kinds
    "blank": "mdi6.circle-off-outline", "multi": "mdi6.circle-multiple-outline", "unclear": "mdi6.help-circle-outline",
    "id_card": "mdi6.card-account-details-outline",
}


@lru_cache(maxsize=512)
def _icon(name: str, color: str, color_active: str) -> QIcon:
    if qta is None:
        return QIcon()
    try:
        return qta.icon(ALIASES.get(name, name), color=color, color_active=color_active)
    except Exception:
        return QIcon()


def icon(name: str, color: str | None = None, active: str | None = None) -> QIcon:
    c = color or theme.C("text2")
    return _icon(name, c, active or c)


def clear_cache():
    _icon.cache_clear()
