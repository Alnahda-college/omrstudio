"""Help & tips: quick start, scanning advice, keyboard shortcuts, about."""
from __future__ import annotations

from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

from .. import __version__
from ..i18n import is_rtl, tr
from ..paths import log_dir
from ..settings import SETTINGS
from . import theme
from .widgets import PageHeader, button


def help_html() -> str:
    d = "rtl" if is_rtl() else "ltr"
    c = theme.C
    return f"""
<div dir="{d}" style="color:{c('text')};">
<h2>{tr('Quick start')}</h2>
<ol>
<li><b>{tr('Create an exam')}</b> — {tr('Home → New exam. Pick a ready answer sheet or design your own.')}</li>
<li><b>{tr('Print the sheets')}</b> — {tr('Exam → Sheet → Print. Choose personalised sheets to pre-fill each student’s ID.')}</li>
<li><b>{tr('Enter the answer key')}</b> — {tr('Click the correct bubbles, type the letters (A, B, C… moves to the next question), paste a key, or scan a filled key sheet.')}</li>
<li><b>{tr('Scan')}</b> — {tr('Put the stack in the scanner’s feeder and press Scan, or drop PDFs/images anywhere in the window.')}</li>
<li><b>{tr('Review')}</b> — {tr('Only sheets with problems are listed: blank or double marks, unclear marks, unknown or duplicate IDs. Fix and press Enter.')}</li>
<li><b>{tr('Results & reports')}</b> — {tr('Marks appear in a spreadsheet. Export to Excel, or print item analysis and student reports as PDF.')}</li>
</ol>
<h2>{tr('Saving your changes')}</h2>
<ul>
<li>{tr('Important edits are never saved by themselves: the answer key, points and scoring rules, corrections on the Review tab, cells edited in Results and class lists wait until you press Save. A blue bar shows what is not saved yet; Discard puts everything back.')}</li>
<li>{tr('Leaving a screen with unsaved edits asks: Save, Discard or Cancel. A dot (●) on a step means it has unsaved edits.')}</li>
<li>{tr('On the Review tab, Enter saves your corrections and moves to the next sheet. Clicking a bubble on the scan changes it only on a real click — dragging the page never changes an answer.')}</li>
<li>{tr('Prefer the old way? Settings → General → “Save edits automatically”.')}</li>
</ul>
<h2>{tr('Results as PDF')}</h2>
<ul>
<li>{tr('Results → Export → “PDF — results table” prints every student’s score, grade and pass/fail, with an optional class summary and every answer colour-coded. “PDF — one page per student” makes a report to hand out. Choose all students, the ones shown, or the selected ones, and the order.')}</li>
</ul>
<h2>{tr('Scanning tips')}</h2>
<ul>
<li><b>{tr('Fastest scanning')}</b> — {tr('OMR Studio uses your scanner’s TWAIN driver (for example Epson Scan 2) when it has one: the feeder then runs through the whole stack without stopping, and the Scan step shows the speed in pages per minute. Windows’ WIA driver starts a new scan for every page. Also choose grayscale 200 dpi, connect the scanner to a USB 3 port, and pick “Review at the end” for the very fastest run.')}</li>
<li>{tr('Grayscale, 200 dpi is ideal (150–300 dpi works). Black & white also works.')}</li>
<li>{tr('Page size: choose A4 in the printer window (the same as the printed sheet), and A4 or “auto-detect” in the scanner software. A smaller scan size cuts off the corner squares.')}</li>
<li>{tr('Turn off “blank page removal” and “auto-crop to content” in the scanner software.')}</li>
<li>{tr('Sheets may go in upside down or slightly crooked — OMR Studio straightens them using the corner squares.')}</li>
<li>{tr('All four black corner squares must be visible on the scan.')}</li>
<li>{tr('Copiers: “Scan to PDF / folder” works great. Turn on the hot folder to import new files automatically.')}</li>
<li>{tr('Duplex: if your form is single-sided, scan single-sided to avoid blank back pages.')}</li>
<li>{tr('Two answers reported where a student marked one? Lower the exam’s Sensitivity (Review tab). Missing faint marks? Raise it. Already scanned sheets update instantly.')}</li>
<li>{tr('Scan step → “Sheet with a problem”: “Pause the scanner” stops the feeder at a sheet with an unclear mark, two answers, an unanswered question or an ID problem — fix it and press Enter to scan on. “Review at the end” never stops and lists every problem when the stack is done.')}</li>
<li>{tr('The answer key can be scanned too: Answer key → Scan key sheet. Questions you leave empty in the key are skipped everywhere (switch “Only questions in the key” off to check every question).')}</li>
<li>{tr('Using your own form: if some circles of a box are off the printed bubbles, drag a circle sideways to move its whole column, or up/down to move its whole row.')}</li>
<li>{tr('Using your own form: make the template from a scan of the same printing your students get. A crooked scan of the form is straightened automatically. Solid marks reported as “unclear” at the ends of long rows mean the boxes sit beside the bubbles: load the form scan again, press Snap all boxes, save, then Re-read all sheets.')}</li>
<li>{tr('Using your own form: a sheet flagged “printed differently from the answer sheet” comes from a printing in which the student-ID grid or a block of questions sits a whole row or column away. Duplicate the answer sheet, move that box onto the printed bubbles in the form editor, and use the copy for exams printed that way.')}</li>
<li>{tr('Several models (versions A, B…) in one exam: choose the number of versions when creating the exam and enter one key per version. Without version bubbles, scan each version’s stack separately and choose its version on the Scan step.')}</li>
</ul>
<h2>{tr('Colours on the Review tab')}</h2>
<ul>
<li><span style="color:{SETTINGS['color_flag']}">■</span> {tr('Amber: needs a look — two answers, an unclear mark, an ID problem.')}</li>
<li><span style="color:{SETTINGS['color_blank']}">■</span> {tr('Violet (dashed): not answered by the student.')}</li>
<li>{tr('Faded: not in the answer key, so it is skipped.')}</li>
</ul>
<h2>{tr('Keyboard shortcuts')}</h2>
<table cellpadding="5">
<tr><td><b>Ctrl+N</b></td><td>{tr('New exam')}</td></tr>
<tr><td><b>Ctrl+,</b></td><td>{tr('Settings')}</td></tr>
<tr><td><b>F1</b></td><td>{tr('Help')}</td></tr>
<tr><td><b>A–H / 1–8</b></td><td>{tr('Answer key & review: set the answer of the selected question and move on')}</td></tr>
<tr><td><b>Space</b></td><td>{tr('Answer key & review: clear the selected question')}</td></tr>
<tr><td><b>Enter</b></td><td>{tr('Review: save your corrections, accept this sheet and go to the next one')}</td></tr>
<tr><td><b>Ctrl+S</b></td><td>{tr('Save the edits on this screen (answer key, Review, Results, class list)')}</td></tr>
<tr><td><b>Ctrl+→ / Ctrl+←</b></td><td>{tr('Review: next / previous sheet')}</td></tr>
<tr><td><b>Ctrl+C</b></td><td>{tr('Results: copy the selected cells (paste into Excel)')}</td></tr>
<tr><td><b>Delete</b></td><td>{tr('Results: delete the selected student records (click #, ID or name; Ctrl/Shift for several) — Undo is offered')}</td></tr>
<tr><td><b>← → ↑ ↓</b></td><td>{tr('Own-form editor: after clicking a circle, nudge its column (← →) or row (↑ ↓) by 1 px; Shift = 5 px')}</td></tr>
<tr><td><b>Ctrl+Z / Ctrl+Y</b></td><td>{tr('Own-form editor: undo / redo')}</td></tr>
<tr><td><b>Ctrl+F</b></td><td>{tr('Results: search')}</td></tr>
</table>
<h2>{tr('Reading the statistics')}</h2>
<ul>
<li><b>{tr('Difficulty (P)')}</b> — {tr('share of students who answered correctly. Below 0.30 is hard, above 0.90 is easy.')}</li>
<li><b>{tr('Discrimination (D)')}</b> — {tr('upper 27% minus lower 27% correct. 0.30+ is good; negative values suggest a wrong key or a confusing question.')}</li>
<li><b>{tr('Point-biserial')}</b> — {tr('correlation between the item and the rest of the test. 0.20+ is good.')}</li>
<li><b>{tr('Reliability (KR-20)')}</b> — {tr('consistency of the whole test. 0.70+ is good for classroom tests.')}</li>
</ul>
<h2>{tr('About')}</h2>
<p>OMR Studio {__version__}. {tr('Recognition engine built on')} <a href="https://github.com/Udayraj123/OMRChecker">OMRChecker</a>
(MIT License, © Udayraj Deshmukh and contributors). {tr('Icons: Material Design Icons via QtAwesome.')}</p>
<p>{tr('Your data folder')}: {SETTINGS.data_dir()}<br>{tr('Log files')}: {log_dir()}</p>
</div>"""


class HelpPage(QWidget):
    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.setObjectName("Page")
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(12)
        header = PageHeader(tr("Help & tips"), tr("Everything you need to grade your first test."))
        header.add_action(button(tr("Open data folder"), "folder_open",
                                 slot=lambda: __import__("os").startfile(str(SETTINGS.data_dir()))))
        v.addWidget(header)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        v.addWidget(self.text, 1)

    def refresh(self):
        self.text.setHtml(help_html())
