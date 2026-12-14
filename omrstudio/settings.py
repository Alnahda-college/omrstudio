"""User preferences (JSON in %APPDATA%\\OMR Studio\\settings.json).

Every behaviour that real OMR suites let you switch on/off lives here so the
Settings dialog can expose it.
"""
from __future__ import annotations

import json
import logging
from copy import deepcopy

from .paths import config_dir, default_data_dir

log = logging.getLogger(__name__)

DEFAULTS = {
    # General
    "language": "en",  # en | ar
    "theme": "light",  # light | dark | system
    "data_dir": "",  # empty = Documents\OMR Studio
    "auto_backup": True,
    "backup_keep": 10,
    "confirm_deletes": True,
    "autosave_edits": False,  # False: important edits wait for Save (Discard puts them back); True: saved at once
    "show_tips": True,
    "user_name": "",  # shown in the activity log; empty = Windows user
    # Scanning & import
    "scanner_id": "",
    "scan_driver": "auto",  # auto: TWAIN when the scanner has one (continuous feeding), else WIA | twain | wia
    "scan_dpi": 200,
    "scan_color": "gray",  # gray | color | bw
    "scan_feeder": True,
    "scan_duplex": False,
    "scan_paper": "auto",  # TWAIN page size: auto (detected by the scanner) | a4 | letter | driver
    "scan_double_feed": True,  # TWAIN: stop when two sheets are pulled in together
    "scan_show_driver_ui": False,
    "scan_on_problem": "end",  # pause: hold the scanner at a sheet that needs a check | end: review all at the end
    "keep_page_images": True,
    "watch_folder_enabled": False,
    "watch_folder": "",
    "watch_delete_after_import": False,
    "sound_on_finish": True,
    # Recognition
    "reading_sensitivity": 50,  # 0-100 %: default mark sensitivity for new exams (each exam can change it)
    "sensitivity": 0,  # (old, unused)
    "auto_rotate": True,
    "refine_alignment": True,  # custom forms: fine-tune each scan on the printed bubbles (fixes prints of another size)
    "straighten_form": True,  # template editor: straighten a form scan that went through the feeder crooked
    "detect_key_by_zero_id": True,  # a sheet whose student ID is all zeros is the answer key
    # Review flags
    "flag_blank": True,  # unanswered questions get their own flag and colour
    "flag_multi": True,
    "flag_uncertain": True,
    "uncertain_margin": 6,
    "flag_id_problems": True,
    "flag_unknown_id": True,
    "flag_duplicate_id": True,
    "flag_layout_mismatch": True,  # a box printed a row/column away from the answer sheet (layout) is flagged
    "review_auto_advance": True,
    "review_zoom_to_issue": True,
    "color_correct": "#1E9E62",
    "color_wrong": "#D93B3B",
    "color_flag": "#E8A317",
    "color_blank": "#8B5CF6",  # unanswered questions (Review flags, Results grid)
    # Grading defaults for new exams
    "default_key_only": True,  # skip questions that are left empty in the answer key
    "default_points": 1.0,
    "default_penalty": 0.0,
    "default_multi_policy": "wrong",  # wrong | blank
    "default_pass_percent": 50.0,
    "grade_scale": [[90, "A"], [80, "B"], [70, "C"], [60, "D"], [50, "E"], [0, "F"]],
    "decimals": 2,
    # Reports
    "institution": "",
    "report_logo": "",
    "report_include_images": False,
    "report_show_rank": True,
    "similarity_enabled": True,
    "similarity_min_shared": 5,
    "similarity_ratio": 0.75,
    # Window state
    "window_geometry": "",
    "recent_exam": 0,
    "settings_rev": 2,  # bumped when a default changes for everyone (see Settings._migrate)
}


class Settings:
    def __init__(self):
        self._path = config_dir() / "settings.json"
        self._data = deepcopy(DEFAULTS)
        self._listeners = []
        self.load()

    def load(self):
        try:
            if self._path.exists():
                stored = json.loads(self._path.read_text(encoding="utf-8-sig"))  # tolerate Notepad's BOM
                for k, v in stored.items():
                    if k in DEFAULTS:
                        self._data[k] = v
                self._migrate(int(stored.get("settings_rev") or 1))
        except Exception as e:  # corrupt file: keep defaults, never crash
            log.warning("Could not read settings: %s", e)

    def _migrate(self, rev: int):
        """Older settings files stored every default; switch on what is now on for everyone."""
        if rev >= DEFAULTS["settings_rev"]:
            return
        if rev < 2:
            self._data["flag_blank"] = True  # unanswered questions are flagged (own colour) since rev 2
        self._data["settings_rev"] = DEFAULTS["settings_rev"]
        self.save()

    def save(self):
        try:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._path)
        except Exception as e:
            log.warning("Could not save settings: %s", e)

    def get(self, key):
        return self._data.get(key, DEFAULTS.get(key))

    def __getitem__(self, key):
        return self.get(key)

    def set(self, key, value, save: bool = True):
        if self._data.get(key) == value:
            return
        self._data[key] = value
        if save:
            self.save()
        for cb in list(self._listeners):
            try:
                cb(key, value)
            except Exception:
                log.exception("settings listener failed")

    def update(self, values: dict):
        for k, v in values.items():
            self.set(k, v, save=False)
        self.save()

    def on_change(self, cb):
        self._listeners.append(cb)

    def data_dir(self):
        from pathlib import Path

        d = Path(self.get("data_dir") or default_data_dir())
        d.mkdir(parents=True, exist_ok=True)
        return d

    def snapshot(self) -> dict:
        return deepcopy(self._data)


SETTINGS = Settings()
