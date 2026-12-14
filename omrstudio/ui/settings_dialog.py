"""Settings: every feature that can be switched on/off, grouped like a professional suite."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSlider,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from ..i18n import tr
from ..settings import DEFAULTS, SETTINGS
from .icons import icon
from .widgets import InfoBar, ToggleSwitch, button, confirm, label


class ColorButton(QPushButton):
    def __init__(self, color: str):
        super().__init__()
        self.setFixedSize(54, 26)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, c):
        self.color = c
        self.setStyleSheet(f"QPushButton {{ background: {c}; border: 1px solid #8a93a5; border-radius: 6px; }}")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self)
        if c.isValid():
            self.set_color(c.name())


class SettingsDialog(QDialog):
    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setWindowTitle(tr("Settings"))
        self.setMinimumSize(860, 620)
        self.w = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setFixedWidth(210)
        self.nav.setStyleSheet("QListWidget { border: none; border-radius: 0; padding: 12px 8px; }")
        self.stack = QStackedWidget()
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)
        self.info_bar = InfoBar()

        self._page("settings", tr("General"), self._general)
        self._page("scanner", tr("Scanning & import"), self._scanning)
        self._page("eye", tr("Recognition"), self._recognition)
        self._page("review", tr("Review flags"), self._review)
        self._page("grade", tr("Grading defaults"), self._grading)
        self._page("report", tr("Reports"), self._reports)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

        foot = QHBoxLayout()
        foot.setContentsMargins(16, 10, 16, 14)
        foot.addWidget(button(tr("Restore defaults"), "refresh", "ghost", slot=self._defaults))
        foot.addStretch(1)
        foot.addWidget(button(tr("Cancel"), slot=self.reject))
        foot.addWidget(button(tr("Save"), "check", "primary", slot=self._save))
        root.addLayout(foot)

    # -------------------------------------------------------------- helpers
    def _page(self, ic, title, builder):
        it = QListWidgetItem(icon(ic), title)
        self.nav.addItem(it)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(26, 22, 26, 16)
        v.setSpacing(10)
        v.addWidget(label(title, "title"))
        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        builder(form)
        v.addLayout(form)
        v.addStretch(1)
        scroll.setWidget(host)
        self.stack.addWidget(scroll)

    def _toggle(self, form, key, text, help_text=""):
        t = ToggleSwitch(bool(SETTINGS[key]))
        self.w[key] = t
        self._row(form, text, t, help_text)

    def _row(self, form, text, widget, help_text=""):
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(text))
        if help_text:
            col.addWidget(label(help_text, "small", wrap=True))
        holder = QWidget()
        holder.setLayout(col)
        holder.setMinimumWidth(330)
        form.addRow(holder, widget)

    def _combo(self, form, key, text, items, help_text=""):
        cb = QComboBox()
        for t, v in items:
            cb.addItem(t, v)
        i = cb.findData(SETTINGS[key])
        cb.setCurrentIndex(max(0, i))
        self.w[key] = cb
        self._row(form, text, cb, help_text)

    def _spin(self, form, key, text, lo, hi, help_text="", double=False, step=1.0, suffix=""):
        sb = QDoubleSpinBox() if double else QSpinBox()
        sb.setRange(lo, hi)
        if double:
            sb.setDecimals(2)
            sb.setSingleStep(step)
        if suffix:
            sb.setSuffix(suffix)
        sb.setValue(SETTINGS[key])
        self.w[key] = sb
        self._row(form, text, sb, help_text)

    def _folder(self, form, key, text, help_text=""):
        le = QLineEdit(SETTINGS[key] or "")
        le.setPlaceholderText(tr("Not set"))
        b = button("", "folder_open", slot=lambda: self._pick_folder(le))
        row = QHBoxLayout()
        row.addWidget(le, 1)
        row.addWidget(b)
        w = QWidget()
        w.setLayout(row)
        self.w[key] = le
        self._row(form, text, w, help_text)

    def _pick_folder(self, le):
        d = QFileDialog.getExistingDirectory(self, tr("Choose folder"), le.text())
        if d:
            le.setText(d)

    # ---------------------------------------------------------------- pages
    def _general(self, form):
        self._combo(form, "language", tr("Language"), [("English", "en"), ("العربية", "ar")],
                    tr("Arabic switches the whole interface to right-to-left."))
        self._combo(form, "theme", tr("Theme"), [(tr("Light"), "light"), (tr("Dark"), "dark"),
                                                 (tr("Follow Windows"), "system")])
        le = QLineEdit(SETTINGS["user_name"] or "")
        le.setPlaceholderText(tr("Windows user name"))
        self.w["user_name"] = le
        self._row(form, tr("Your name"), le, tr("Shown in the activity log and change history."))
        self._folder(form, "data_dir", tr("Data folder"),
                     tr("Where exams, scans and the database are stored. Default: Documents\\OMR Studio."))
        self._toggle(form, "auto_backup", tr("Daily automatic backup"), tr("Copies the database to Backups once a day."))
        self._spin(form, "backup_keep", tr("Backups to keep"), 1, 100)
        self._toggle(form, "confirm_deletes", tr("Ask before deleting"))
        self._toggle(form, "autosave_edits", tr("Save edits automatically"),
                     tr("Off (recommended): changes to answer keys, points, scoring rules, students' answers and "
                        "class lists wait until you press Save, and Discard puts them back — a slip of the mouse "
                        "changes nothing. On: every change is saved at once."))
        self._toggle(form, "show_tips", tr("Show tips and guides"))

    def _scanning(self, form):
        self._combo(form, "scan_driver", tr("Scanner driver"),
                    [(tr("Automatic: TWAIN when available (recommended)"), "auto"), (tr("TWAIN only"), "twain"),
                     (tr("WIA only (built into Windows)"), "wia")],
                    tr("TWAIN, from your scanner maker (e.g. Epson Scan 2), keeps the document feeder running for the "
                       "whole stack, like dedicated OMR software. WIA is built into Windows but starts a new scan for "
                       "every page, so big stacks take much longer."))
        self._combo(form, "scan_dpi", tr("Scan resolution"), [("150 dpi", 150), ("200 dpi " + tr("(recommended)"), 200),
                                                              ("300 dpi", 300)],
                    tr("Bubble sheets read reliably at 150–200 dpi. Higher resolutions scan slower."))
        self._combo(form, "scan_color", tr("Colour mode"), [(tr("Grayscale (recommended)"), "gray"),
                                                            (tr("Colour"), "color"), (tr("Black & white"), "bw")],
                    tr("Colour sends three times more data per page and scans slower."))
        self._toggle(form, "scan_feeder", tr("Use the document feeder (ADF)"), tr("Scan the whole stack in one go."))
        self._toggle(form, "scan_duplex", tr("Duplex (both sides)"), tr("Only for double-sided forms."))
        self._combo(form, "scan_paper", tr("Page size (TWAIN)"),
                    [(tr("Detected by the scanner (recommended)"), "auto"), ("A4", "a4"), (tr("Letter"), "letter"),
                     (tr("The scanner's own setting"), "driver")],
                    tr("The whole printed sheet must be scanned, corner squares included. Scanners that cannot detect "
                       "the size get A4."))
        self._toggle(form, "scan_double_feed", tr("Stop when two sheets feed together (TWAIN)"),
                     tr("Scanners with double-feed detection stop instead of skipping a student's sheet that went "
                        "through stuck to another. Turn off only if thick or folded sheets stop the scanner."))
        self._toggle(form, "scan_show_driver_ui", tr("Show the scanner's own dialog"),
                     tr("Opens your scanner's settings window before scanning. TWAIN: the whole stack is then read as "
                        "usual. WIA: its dialog scans one page."))
        self._combo(form, "scan_on_problem", tr("When a scanned sheet has a problem"),
                    [(tr("Pause the scanner at that sheet"), "pause"), (tr("Keep scanning, review at the end"), "end")],
                    tr("Problems are unclear marks, two answers, unanswered questions and ID problems — never wrong "
                       "answers. Can also be switched on the Scan step."))
        self._toggle(form, "keep_page_images", tr("Keep original page images"),
                     tr("Needed to re-read sheets or align them by hand. Uses more disk space."))
        self._toggle(form, "watch_delete_after_import", tr("Hot folder: delete files after import"))
        self._toggle(form, "sound_on_finish", tr("Play a sound when reading finishes"))

    def _recognition(self, form):
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(0, 100)
        sl.setTickInterval(10)
        sl.setTickPosition(QSlider.TickPosition.TicksBelow)
        sl.setValue(int(SETTINGS["reading_sensitivity"]))
        sl.setMinimumWidth(220)
        val = QLabel(f"{sl.value()}%")
        val.setMinimumWidth(44)
        sl.valueChanged.connect(lambda v: val.setText(f"{v}%"))
        row = QHBoxLayout()
        row.addWidget(label(tr("Less"), "small"))
        row.addWidget(sl, 1)
        row.addWidget(label(tr("More"), "small"))
        row.addWidget(val)
        w = QWidget()
        w.setLayout(row)
        self.w["reading_sensitivity"] = sl
        self._row(form, tr("Mark sensitivity for new exams"),
                  w, tr("50% suits most pencils and pens. Lower it if double answers are reported where students "
                        "marked one. Each exam can be adjusted on its Review tab (Sensitivity button)."))
        self._toggle(form, "auto_rotate", tr("Fix upside-down and sideways scans"))
        self._toggle(form, "refine_alignment", tr("Fine-tune each scan on the printed bubbles"),
                     tr("Sheets of your own form are lined up on their printed bubbles, so every mark is read on the "
                        "bubble itself — also sheets printed a little larger or smaller, stretched by the feeder, or "
                        "that the form match placed far off or could not place at all. Turn off only to compare with "
                        "the old reading."))
        self._toggle(form, "straighten_form", tr("Straighten a tilted form scan"),
                     tr("When you load a scan of your own form into the template editor, a page that went through "
                        "the scanner crooked is straightened first, so the boxes sit squarely on the bubbles. "
                        "Templates you already saved are not changed."))
        self._toggle(form, "detect_key_by_zero_id", tr("Detect the answer key automatically"),
                     tr("A sheet whose student ID is all zeros (000…) becomes the answer key."))

    def _review(self, form):
        self._toggle(form, "flag_multi", tr("Flag questions with more than one answer"))
        self._toggle(form, "flag_blank", tr("Flag unanswered questions"),
                     tr("Questions the student left empty get their own violet flag on the Review tab. Only "
                        "questions in the answer key are checked."))
        self._toggle(form, "flag_uncertain", tr("Flag unclear marks"), tr("Light marks, heavy erasures and smudges."))
        self._toggle(form, "flag_id_problems", tr("Flag blank or incomplete student IDs"))
        self._toggle(form, "flag_unknown_id", tr("Flag IDs that are not in the class list"))
        self._toggle(form, "flag_duplicate_id", tr("Flag the same ID on two sheets"))
        self._toggle(form, "flag_layout_mismatch", tr("Flag boxes that the printing puts somewhere else"),
                     tr("If the student-ID grid or a block of questions is printed a whole row or column away from "
                        "where the answer sheet (layout) has it, every mark in it would be read wrong. Such sheets "
                        "are flagged so you can choose the matching answer sheet. Works for your own forms."))
        self._toggle(form, "review_auto_advance", tr("Move to the next question after typing an answer"))
        self._toggle(form, "review_zoom_to_issue", tr("Zoom to the problem on the scan"))
        for key, text in (("color_correct", tr("Colour: correct")), ("color_wrong", tr("Colour: wrong")),
                          ("color_flag", tr("Colour: needs review")), ("color_blank", tr("Colour: not answered"))):
            cb = ColorButton(SETTINGS[key])
            self.w[key] = cb
            self._row(form, text, cb)

    def _grading(self, form):
        self._toggle(form, "default_key_only", tr("Only questions in the answer key"),
                     tr("Questions left empty in the key are skipped: not graded, not flagged for review, not shown "
                        "in results."))
        self._spin(form, "default_points", tr("Points per question"), 0, 100, double=True, step=0.5)
        self._spin(form, "default_penalty", tr("Penalty per wrong answer"), 0, 100, tr("Negative marking, e.g. 0.25."),
                   double=True, step=0.25)
        self._combo(form, "default_multi_policy", tr("More than one answer counts as"),
                    [(tr("Wrong (penalty applies)"), "wrong"), (tr("Blank (no credit, no penalty)"), "blank")])
        self._spin(form, "default_pass_percent", tr("Pass mark"), 0, 100, double=True, suffix=" %")
        self._spin(form, "decimals", tr("Decimal places"), 0, 4)
        form.addRow(label(tr("These apply to new exams. Each exam can change them on its Answer key tab."), "small",
                          wrap=True))

    def _reports(self, form):
        le = QLineEdit(SETTINGS["institution"] or "")
        self.w["institution"] = le
        self._row(form, tr("School / institution name"), le, tr("Printed on reports and new answer sheets."))
        self._toggle(form, "report_show_rank", tr("Show rank in student reports"))
        self._toggle(form, "report_include_images", tr("Include the scanned sheet in student reports"))
        self._toggle(form, "similarity_enabled", tr("Response-similarity screening"),
                     tr("Lists pairs of students with many identical wrong answers."))
        self._spin(form, "similarity_min_shared", tr("Similarity: identical wrong answers at least"), 2, 100)
        self._spin(form, "similarity_ratio", tr("Similarity: share of wrong answers at least"), 0.3, 1.0, double=True,
                   step=0.05)

    # ----------------------------------------------------------------- save
    def _values(self) -> dict:
        out = {}
        for k, w in self.w.items():
            if isinstance(w, ToggleSwitch):
                out[k] = w.isChecked()
            elif isinstance(w, QComboBox):
                out[k] = w.currentData()
            elif isinstance(w, (QSpinBox, QDoubleSpinBox, QSlider)):
                out[k] = w.value()
            elif isinstance(w, ColorButton):
                out[k] = w.color
            elif isinstance(w, QLineEdit):
                out[k] = w.text().strip()
        return out

    def _save(self):
        vals = self._values()
        changed = {k: v for k, v in vals.items() if SETTINGS[k] != v}
        restart = any(k in changed for k in ("language", "theme", "data_dir"))
        SETTINGS.update(vals)
        if changed:
            self.mw.db.log_activity("settings_changed", ", ".join(sorted(changed)))
            for s in self.mw.sessions.values():
                s.sheetsChanged.emit()
        self.accept()
        if restart and confirm(self.mw, tr("Restart to apply"),
                               tr("Language, theme and data-folder changes take effect after a restart. Restart now?"),
                               tr("Restart now")):
            self.mw.restart()

    def _defaults(self):
        for k, w in self.w.items():
            d = DEFAULTS[k]
            if isinstance(w, ToggleSwitch):
                w.setChecked(bool(d))
            elif isinstance(w, QComboBox):
                w.setCurrentIndex(max(0, w.findData(d)))
            elif isinstance(w, (QSpinBox, QDoubleSpinBox, QSlider)):
                w.setValue(d)
            elif isinstance(w, ColorButton):
                w.set_color(d)
            elif isinstance(w, QLineEdit) and k not in ("data_dir", "user_name", "institution"):
                w.setText(str(d))
