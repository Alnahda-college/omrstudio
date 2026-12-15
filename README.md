# OMR Studio — bubble-sheet test grading for Windows

**OMR Studio** is a desktop program that grades multiple-choice bubble sheets (OMR answer sheets) with an
ordinary scanner or copier. You design and print the answer sheets, scan the stack, and get marks, item
analysis and student reports. It is built on the open-source
[OMRChecker](https://github.com/Udayraj123/OMRChecker) recognition engine, with a full graphical interface
modelled on what teachers like about Remark Office OMR, ZipGrade, Akindi and GradeCam. The interface works
in English and Arabic (right-to-left).

> Print → Answer key → Scan → Review → Results → Reports. One window, six steps, no template files to edit.

---

## Features

### Answer sheets
- **Sheet designer** with live preview. You choose 1–300 questions, 2–8 choices, and labels as letters
  (A B C D), numbers, Arabic letters (أ ب ج د) or True/False. You can also set student-ID digits, exam
  versions (A–F), name/class/date lines, instructions, A4 or Letter paper, and English or Arabic
  (right-to-left) layout.
- It produces a **print-ready vector PDF** and generates the OMRChecker `template.json` automatically.
  The PDF is exactly A4 (or Letter, as chosen in the designer's *Paper size*) with no margins. In the
  printer window choose the **same paper size** — for A4 “A4 210 x 297 mm”, not “A4 Plus”, Letter or Legal —
  and print at 100 % (“Actual size”). The Print dialog and the Sheet step remind you.
- **Personalised sheets**: the student's name is printed and their ID bubbles are pre-filled from the class
  list, so no ID mistakes.
- **Use your own form (template editor)**: load a scan of any existing bubble form and drag boxes over the
  bubble groups. Each box **snaps onto the printed bubbles automatically** (or use **Snap all boxes**). It
  measures each column's and row's real position and the bubble size, so a box drawn roughly still reads
  precisely, even on forms with uneven spacing (e.g. A–D closer together than E–L). Rows can have up to 26
  choices (A–Z), for matching sections. A form that already has scanned sheets can still be corrected;
  afterwards **Re-read all sheets** reads them again from their saved scans and keeps your manual corrections. Pages can be straightened by corner squares, by
  page edges, or by **matching the blank form** (feature matching, no marks needed, works with upside-down
  pages). You can test with a filled sheet before saving.
- **A crooked scan of the form is straightened for you.** A page that went through the feeder tilted would
  stay tilted inside the template: the boxes are straight grids, so toward the ends of long rows (e.g. 12-choice
  matching rows) they slide off the bubbles and solid marks get reported as *unclear* or are missed. When you
  load the form scan, OMR Studio measures the tilt from the printed bubbles themselves and straightens the page
  (it tells you by how much). Switch it off in **Settings → Recognition → Straighten a tilted form scan**.
  Templates you already saved are never changed by this.
- **Every scan is lined up on its own printed bubbles.** Sheets of your own form are first matched to the blank
  form, then fine-tuned on the ~500 printed bubbles: a sheet that was printed a little larger or smaller than the
  form the template was made from (a printer's "fit to page"), or stretched by the feeder, used to end up 5–19 px
  off at the far columns, so marks there were measured on bare paper and reported as *not answered* (a whole
  sheet in the worst case, or a student ID with a "?"). Now every block lands within about 2 px. On some forms
  the match with the blank form is plain luck (mostly identical bubbles, few distinctive features) and lands a
  sheet 10–30 px off, or fails ("could not be matched"): such a sheet is then **found again on its bubbles
  alone** — the bubble grid is located as a whole and checked against every box at once, so it can never end up
  one row or column off. Switch it off in **Settings → Recognition → Fine-tune each scan on the printed bubbles**;
  **Re-read all sheets** applies it to sheets that were scanned earlier (manual corrections are kept).
- **Warns when the printing does not match the answer sheet.** If the student-ID grid or a block of questions of
  a printed sheet sits a whole row or column away from where the answer sheet (layout) has it, every mark in it
  would be read wrong — e.g. a student ID read one digit too high everywhere. Moving the page cannot fix one box,
  so the sheet is flagged in red on Review (*printed differently from the answer sheet*): duplicate the answer
  sheet, move that box in the form editor and use the copy for that printing. Sheets that match are never
  flagged. Switch: **Settings → Review → Flag boxes that the printing puts somewhere else**.
- **Reading area.** Printed bubbles are outlines; measuring the outline along with the inside makes every empty
  bubble look partly filled. **Automatic** (the default for new forms) looks at the blank form and measures the
  largest part of each bubble that stays clear of the printed circle; you can also choose *Most of the bubble*,
  *Inside the printed outline* or *Centre only*. A saved template keeps its own reading area when you open
  and save it again.
- **Move single columns and rows of bubbles.** In a box, drag any circle sideways to move its whole
  column, or up/down to move its whole row. The selected box also shows tabs above it (A, B, C… or
  digit positions) and beside it (question numbers or digits 0–9) that you can drag. A guide line and a
  live read-out (for example `C +4.5 px`) show the move. Click a circle and the arrow keys nudge its
  column (←/→) or row (↑/↓) by 1 px (Shift: 5 px). Columns and rows never cross, and the box follows its
  outer columns and rows. **Even spacing** puts them back at equal distances, **Undo / Redo** (Ctrl+Z /
  Ctrl+Y) cover every change in the editor, and the ⠿ tab moves the whole box. Closing with unsaved changes
  asks first.
- **Import OMRChecker templates** (`template.json` + markers/config) unchanged.
- Six ready-made sheets on first start, including an Arabic one.

### Scanning & import
- **Scan directly from your scanner at full speed (TWAIN)**. When your scanner has a TWAIN driver (from its
  maker, for example *Epson Scan 2*), OMR Studio uses it: one scan session takes the whole stack and the
  feeder never stops between sheets, as in dedicated OMR software. The Scan step and the activity log show
  the speed in **pages per minute**. Scanners without TWAIN use Windows' **WIA** driver, which starts a
  new scan for every page (slower). Each scanner is listed once and the driver is chosen automatically
  (Settings → Scanning → *Scanner driver*: Automatic / TWAIN only / WIA only).
- The document feeder (ADF) scans the whole stack in one go, duplex is supported, and you can pick
  150/200/300 dpi in grayscale, colour or black & white. With TWAIN the scanner also detects the paper size,
  **stops on a double feed** (two sheets pulled in together would otherwise skip a student), never drops
  "blank" pages, and **Stop** still brings in the sheets that were already inside the scanner. You can
  also open the scanner's own settings window (**Scanner dialog…**); with TWAIN the stack is then read as
  usual.
- The scanner driver runs in a separate helper process, so a driver that hangs or crashes never takes
  OMR Studio with it: you get a clear message and the sheets already scanned are kept.
- **Drag & drop anywhere**: PDFs (multi-page), TIFF (multi-page), JPG, PNG and BMP, or a whole folder.
- **Hot folder**: watches the folder your copier or scanner app saves to and grades new files
  automatically.
- Pages are read in the background while you work (about 0.1–0.2 s per page).
- **When a scanned sheet has a problem** (an unclear mark, two answers, an unanswered question or an ID
  problem; a wrong answer is never a problem), you choose one of two modes on the Scan step:
  - **Pause the scanner**: the feeder stops right after that sheet. The sheet opens on the Review tab with
    the problem zoomed in. Fix it and press **Enter** (*Accept & continue scanning*) and the next sheet is
    fed. **Scan it again** deletes the sheet so you can put it back on the stack and re-feed it.
  - **Review at the end**: the scanner never stops. When the stack is finished, a summary lists every
    sheet that needs a check (for example *Not answered: Q20, Q24*). Double-click one to open it.

  A scan bar on every step shows what the scanner is doing and offers **Pause / Continue** and **Stop**.
  Wrong answers never stop the scanner.
- **Automatic straightening** uses the four corner squares. It fixes skew, offset, scale and slight
  perspective, and automatically turns pages that were fed upside down or sideways.

### Answer key
- Click bubbles, or select a row and **type the letters**: the cursor moves to the next question, which
  makes entry very fast.
- **Paste** a key in any common format (`ABCDA…`, `1-A, 2-C`, one per line), or import it from Excel/CSV.
- **Scan the key sheet with your scanner**: **Scan key sheet** feeds one filled key sheet from the feeder,
  or from the glass if the feeder is empty, and reads it straight into the key. The ▾ part also offers the
  scanner's own dialog or a scanned file (or drop the file on the panel). Unclear marks on the key sheet
  are highlighted so you can check them, and **Undo** puts the previous key back.
- A sheet whose student ID is all zeros is detected automatically as the key (this can be switched off).
- **Only questions in the key** (on by default): questions you leave empty in the key are **skipped**.
  They are not graded, not flagged on the Review tab (they appear faded on the scan), and not shown in
  Results, exports or reports. Use this when an exam uses only part of the answer sheet. Switch it off to
  check every question on the form.
- **Several versions (models) in one exam**, each with its own key (Version A, B, C…, with a ✓ or ⚠ showing
  which keys are still empty). Choose the number of versions when you create the exam (or switch on
  **Several versions (models)** on the Answer key tab). This works with **any** answer sheet:
  - with version bubbles, each sheet's version is read from them;
  - without them (e.g. your own form), scan one version's stack at a time and pick its version on the Scan
    step (**Version (model) of the next sheets**). If you scan or drop files without choosing, OMR Studio
    asks once. A sheet without a version is flagged on the Review tab, where you pick it. In Results,
    right-click → **Set version** fixes a whole stack at once.

  A sheet is only ever graded with its own version's key: a version without a key (or a sheet whose version
  isn't known yet) shows no score instead of a wrong one.
- **Different points per question.** Click a question's Points cell to change it, or use **Set points…**
  for a range (for example questions 21–30 = 2 points each). Weighted questions are highlighted and the
  total possible score is always shown.
- **Partial credit** per choice: type `B=0.5` (or `B=0.5, C=0.25`) in the Partial credit column.
- Per question you can also set category / learning objective, "any of" or "all of" multiple correct
  answers, **bonus** (everyone gets credit) and **drop** (excluded).
- Scoring options: negative marking (penalty), how double marks count, negative totals, pass mark,
  decimal places, and an editable **grade scale**.
- **Nothing on this tab is saved by itself.** Answers, points, partial credit, categories, bonus/drop, the
  scoring options, versions and the grade scale (also a pasted, imported or scanned key) wait in a blue
  **Unsaved changes** bar that says exactly what changed, for example *answer key A: 3 answer(s) · points of
  10 question(s) · pass mark 50% → 60%*. **Save answer key** (Ctrl+S) stores everything at once and logs it
  (*Q21–30: points 1 → 2*); **Discard** puts the saved key back. Grades only change when you save.

### Review exceptions
- Only the sheets that need a human are listed: double marks, unclear or light marks, **questions the
  student did not answer**, blank or incomplete IDs, IDs not in the class list, duplicate IDs, a missing
  version, and pages that could not be read. Only questions in the answer key are checked.
- **Not answered** has its own flag and colour: **violet** (a dashed frame on the scan, a violet row and
  icon in the lists), separate from amber "needs a look" (two answers, unclear marks, ID problems). A
  faint mark on an empty question is reported as "faint mark — answered or not?" instead. The most urgent
  problem is listed first, and the colour legend is under the scan. Press **Enter** to accept a sheet with
  unanswered questions as it is.
- The scan **zooms to the problem** and shows a colour overlay: green = correct, red = wrong, dashed =
  the right answer.
- **Click a bubble on the scan** or type a letter to fix it, then press **Enter** to accept and move to the
  next sheet. Corrections (answers, student ID, version) stay **pending** until then: the scan, the answer
  list and the score already show them (the score in blue), the action bar says how many there are, and
  **Enter / Save & next** saves them, **Discard changes** throws them away. Moving to another sheet with
  pending corrections asks *Save / Discard / Cancel*. A bubble changes only on a real click: pressing on
  it to drag the page around changes nothing.
- The sheet's commands — **Use as answer key**, **Delete**, **Discard changes** and **Accept & next ⏎**
  (**Accept & continue scanning ⏎** while the scanner waits) — sit in an action bar below the whole review
  area, so they never cover the answer list. On short screens the details panel scrolls instead of
  squeezing, and in a narrow scan column Align / Re-read / Sensitivity show as icons.
- Using a sheet as the answer key asks first when that version already has a key.
- **Align by hand**: click the four corners when automatic alignment fails.
- Erasures next to a clear answer are recognised as erasures, not flagged as problems.
- **Mark sensitivity 0–100 %** per exam (Review tab → **Sensitivity**). The reading rule is "darkest mark
  wins": a second bubble counts as another answer only if it is nearly as dark as the darkest one (at the
  default 50 %, at least 68 % as dark). Lower the slider if the program reports two answers where
  students marked one; raise it if faint marks or real double answers are missed. A live preview shows
  what changes, for example "questions read as two answers: 23 → 4". Applying it re-judges the sheets
  already scanned instantly, without rescanning, and keeps your manual corrections.

### Results — spreadsheet view
- An Excel-like grid with frozen ID/name columns. Every answer is colour-coded, and you can sort, filter
  (passed/failed/needs review) and search.
- You can switch the grid between **Answers**, **✓ ✗** and **Points** views.
- **Edit cells inline** (answers and student IDs). An edited cell gets a **blue frame** and the row's score
  shows the result in blue, but nothing is stored until **Save corrections** (Ctrl+S); **Discard** puts the
  saved values back. Every saved change is **tracked**: a corner mark on the cell shows who changed it,
  when, and from what to what.
- **Delete student records with the Delete key.** Click #, ID or Name to select a whole row (Ctrl+click or
  Shift+click for several), then press **Delete** or use the **Delete (n)** button. A confirmation names the
  students, and **Undo** brings the records back with their answers, corrections, scans and change history.
- Unanswered questions are shown in violet, as on the Review tab.
- **Ctrl+C** copies cells for pasting into Excel. Exports: **PDF**, **Excel workbook** (results, item
  analysis, statistics, raw responses, change log), **CSV**, and **gradebook CSV** (ID, name, score).
- **Export → PDF — results table**: an A4 PDF of the results — every student's score, %, grade, pass/fail,
  correct/wrong/blank, with an optional class summary (average, median, highest, lowest, pass rate) and,
  printed landscape, **every answer colour-coded** like the grid (green right, red wrong, violet not
  answered) under the answer key, in even blocks of up to 30 questions with the header repeated on every
  page. **Export → PDF — one page per student** makes hand-out reports. Choose **all students**, **the ones
  shown** (current search/filter) or **the selected ones** (also from the right-click menu), and the order
  (as sorted on screen, name, ID, score, sheet number). Arabic PDFs are laid out right-to-left.

### Reports (PDF / print / Excel)
- **Test summary**: mean, median, standard deviation, range, **KR-20 reliability**, standard error of
  measurement, pass rate, histogram and grade distribution.
- **Item analysis**: difficulty (P), discrimination (upper/lower 27%), point-biserial, how often each
  option was chosen, and flags (hard, easy, negative discrimination, possible wrong key, unused option).
- **Student scores** with rank, plus a list of students who have no sheet.
- **Student reports**: one page per student with their answers against the key and sub-scores. These can
  be saved as one PDF or **one PDF per student**.
- **Learning objectives**: sub-scores by category.
- **Response-similarity screening**: identical wrong answers between pairs of students.
- **Annotated scans**: each student's sheet with right and wrong answers drawn on it, plus the score.
- **Change log**: every hand correction.

### Admin & safety
- **Nothing important changes by accident.** The answer key and its settings, Review corrections, Results
  cells and class lists (typing, adding or removing students) are edited as *unsaved changes* with **Save**
  and **Discard**. A dot (●) on a step shows it has unsaved edits; leaving the screen, opening another
  exam, duplicating, exporting or closing the app asks *Save / Discard / Cancel*. Closing the sheet
  designer with changes asks before throwing them away; **Re-read all sheets** asks first. Prefer instant
  saving? Settings → General → **Save edits automatically**.
- **Activity log** of who did what and when: imports, scans (and the scanner mode used), key changes and
  scanned keys (with what changed, e.g. *Q21–30: points 1 → 2*), corrections, class-list changes, exports,
  deletions (with the names of the students removed) and restores. It can be exported to CSV.
- **Undo for deletions**: deleted sheets keep their scans in the exam's `trash` folder until the Undo has
  gone. The trash is emptied the next time the exam is opened.
- **Daily automatic backup** of the database, with a configurable number of copies to keep.
- Friendly inline messages instead of crashes. Technical details go to a log file.
- **Settings** switch every behaviour on or off: review flags (including "Flag unanswered questions",
  now on by default), colours (including the "not answered" colour), mark sensitivity, auto-rotate, key
  detection, scanner defaults (including what happens when a scanned sheet has a problem), grading
  defaults (including "Only questions in the answer key" for new exams), report options, language and
  theme (light, dark, or follow Windows).

---

## Install & run

### Source code
The project lives in the private repository
[`Alnahda-college/omrstudio`](https://github.com/Alnahda-college/omrstudio) (branch `main`):
```bat
git clone https://github.com/Alnahda-college/omrstudio.git OMRStudio
```
Only the source is tracked. The build and install folders (`build*`, `dist*`), `__pycache__`, the generated
`assets\omrstudio.ico` and any `*.db` are ignored, so **no exam or student data is ever committed** — your
data lives outside the project, in `Documents\OMR Studio` (see [Where your data lives](#where-your-data-lives)).

#### Moving to another computer (answer sheets + settings, no exams)
The [`seed/`](seed) folder carries the things you set up once, so a second PC starts out the same:
your **custom answer-sheet layouts** (template, form image, reading boxes) and your **preferences**
(reading, flags, grading defaults, colours, scan options). It never contains exams, scanned sheets, results,
exports, backups, class lists or student names, and it leaves out settings that belong to one machine
(scanner, window position, folders, last-open exam, your name).
```bat
git clone https://github.com/Alnahda-college/omrstudio.git OMRStudio
cd OMRStudio
python -m pip install -r requirements.txt
python tools\seed.py import --dry-run     (shows what would be added, changes nothing)
python tools\seed.py import               (close OMR Studio first)
```
`import` only **adds**: layouts that already exist (same name) are skipped, and a settings file that already
exists is kept (add `--settings` to replace it; the old one is saved as `settings.before-seed.json` and the
scanner/folder values of that PC are kept). On a new PC the six built-in sheets are created first, so the
layouts get the same numbers as on the laptop. After that, pick the **scanner** in Settings.

To refresh `seed/` after you change a layout or a setting on the laptop, run `python tools\seed.py export`,
then commit and push.

### Option A — run from source
```bat
cd OMRStudio
python -m pip install -r requirements.txt
run.bat            (or:  python launcher.py)
```
This needs Python 3.10 or newer on Windows 10/11. It was tested with Python 3.14 and PySide6 6.11.

### Option B — build a standalone app
```bat
build.bat
```
`build.bat` installs the requirements, runs the tests, and builds `dist\OMR Studio\OMR Studio.exe`.
If the app is open while you build, build into a folder outside the project instead
(`python -m PyInstaller --noconfirm --distpath "%TEMP%\omrstudio-build\dist" --workpath "%TEMP%\omrstudio-build\work" omrstudio.spec`)
and then run `update_app.bat`. It waits until OMR Studio is closed, installs the new version into
`dist\OMR Studio` (and refreshes any older copies in `dist_new` / `dist_stage`) and starts it. Your data is
not touched. Always start the app from `dist\OMR Studio\OMR Studio.exe`, never from a build folder: building
into a folder whose program is running fails and can delete files from that running copy.
Copy the whole `dist\OMR Studio` folder to any Windows PC; Python is not needed there. If
[Inno Setup 6](https://jrsoftware.org/isinfo.php) is installed, it also builds `dist\OMRStudio-Setup.exe`.

---

## Quick start (5 minutes)
1. **Home → Try the demo exam.** This creates a class, an exam and 25 realistic scanned sheets, and grades
   them, so you can explore every screen without a scanner.
2. **Home → New exam.** Give it a name, choose an answer sheet and, optionally, a class list.
3. **Answer sheet** step: **Print answer sheets…** gives you blank or personalised sheets.
4. **Answer key** step: type the letters, or press **Scan key sheet** with the filled key in the scanner,
   then **Save answer key**. Questions you leave empty in the key are skipped.
5. **Scan & import** step: choose **Pause the scanner** or **Review at the end** for problem sheets, put
   the stack in the feeder and press **Scan**, or drop PDFs or images.
6. **Review**: fix the flagged sheets and press **Enter** for each (this saves your corrections). Violet
   means not answered.
7. **Results / Reports**: export to PDF or Excel, or save PDF reports.

## Scanner tips
- **For speed**: install the scanner maker's software (it brings the TWAIN driver; the Scan step says
  *Fast continuous scanning* when it is used), scan **grayscale, 200 dpi**, plug the scanner into a
  **USB 3** port (not a hub), keep duplex off for single-sided forms, and choose **Review at the end**
  for the very fastest run. Every extra in the scanner software (blank-page removal, text enhancement,
  colour) slows the scanner down.
- Use **grayscale, 200 dpi**. 150–300 dpi works, and black & white also works.
- Turn **off** "blank page removal" and "auto-crop" in the scanner software.
- All four black corner squares must be on the scan. Upside-down or slightly crooked pages are fine.
- Choose **A4** (or *auto-detect*) as the page size in the scanner software, the same as the printed sheet:
  a smaller size, or a cropped scan area, cuts off the corner squares.
- Scanners without a TWAIN or WIA driver, such as ScanSnap, can save to a folder: use the **hot folder**
  or drag & drop the files.
- If a TWAIN scanner misbehaves, `%LOCALAPPDATA%\OMR Studio\logs\twain.log` shows every setting the
  driver accepted and the time per page; Settings → Scanning → *Scanner driver* → *WIA only* is the
  fallback.
- Copiers: "Scan to PDF / folder / e-mail" all work. Multi-page PDFs are split into sheets.

## Where your data lives
- Exams, scans, the database (`omrstudio.db`), exports and backups are in `Documents\OMR Studio`. You can
  change this in Settings.
- Settings are in `%APPDATA%\OMR Studio\settings.json`.
- Logs are in `%LOCALAPPDATA%\OMR Studio\logs`.

## Tests
```bat
python tests\test_grading.py          :: scoring rules & statistics
set QT_QPA_PLATFORM=offscreen
python tests\test_engine.py           :: recognition accuracy on synthetic scans
python tests\test_custom_form.py      :: "use my own form": corner squares + feature matching
python tests\test_snap.py             :: snap-to-bubbles, incl. unevenly spaced columns and row gaps
python tests\test_straighten.py       :: a crooked form scan is straightened (tilt + shear, two resolutions),
                                      ::  marks at the ends of wide rows read cleanly, the reading area keeps
                                      ::  clear of the printed outline, saved templates keep their own
python tests\test_lattice_align.py    :: sheets printed too large / stretched read correctly only with the bubble-lattice
                                      ::  alignment, an aligned page is left alone, a page a whole row/column off (or
                                      ::  far off) is put back exactly, a page the keypoints reject is placed on its
                                      ::  bubbles, a box printed one row lower is flagged, the setting switches it off
python tests\test_reading_robustness.py 30 50 70 :: false double answers / false alarms / silent errors
                                         ::  under real-world marks (bad erasures, overfill, show-through,
                                         ::  black-letter forms, boxes drawn off) at several sensitivities
python tests\test_twain.py           :: TWAIN without a scanner: structures vs twain.h, every image format,
                                         ::  continuous feeding, pause/release, hold, stop (sheets inside the scanner
                                         ::  still come in), jams, double feeds, empty feeder, key sheet from the
                                         ::  glass, missing capabilities, the scanner's own window, the helper
                                         ::  process (crash, hang, app gone) and this PC's real TWAIN manager —
                                         ::  against a strict stand-in driver (tests\fake_twain.py) that fails on
                                         ::  any call the TWAIN state machine does not allow
python tests\interaction_ui.py        :: ~165 interactive checks (key typing, review, grid edits, key-only scope,
                                         ::  "not answered" flags, Delete + Undo, pause / review-at-end scanning and
                                         ::  scanning the key with a stand-in scanner, the real TWAIN helper process
                                         ::  through the whole app (pause, stop, double feed, key sheet, pages/min),
                                         ::  dragging columns/rows in the
                                         ::  form editor incl. a real mouse drag, arrow keys, undo/redo, Save /
                                         ::  Discard / Cancel on every editing screen, autosave, class-list drafts,
                                         ::  PDF export (pages, landscape, order), the Review action bar never
                                         ::  covering the answers in a small window, click vs drag on the scan…)
python tests\smoke_ui.py out --real   :: whole app end-to-end + screenshots (uses a temporary data folder)
```
A built app can check itself: `"OMR Studio.exe" --selftest` writes `%LOCALAPPDATA%\OMR Studio\logs\selftest.txt`
(recognition, PDF, Excel, OMRChecker processors, the scanner helper process and the TWAIN scanners it
finds) and returns exit code 0 when everything works.
The recognition tests generate thousands of filled bubbles with pencil texture, erasures, light marks,
double marks, skew, scale, perspective, blur, noise, JPEG artefacts and upside-down pages. The current
result is **0 silent errors**: anything ambiguous is flagged for review.

## FAQ
**Is OMR Studio a free alternative to Remark Office OMR?**
Yes for classroom test grading. It covers sheet design, scanning (TWAIN with continuous feeding, WIA,
ADF), multiple answer keys and
versions, exception review, item analysis, student reports and Excel export. It does not do ICR
(handwriting) or barcodes.

**Do I need special OMR paper or an OMR scanner?**
No. Print on plain paper (photocopies are fine) and use any document scanner, multifunction copier or
even PDFs from a copier.

**Can students mark answers in pen?**
Yes. Dark pencil or blue/black pen both work. Light marks and heavy erasures are flagged for a quick human
check.

**Scanning is slow. How do I make it faster?**
Check the hint under the scanner on the Scan step. *Fast continuous scanning with the scanner's TWAIN
driver* means the feeder runs through the stack without stopping; the scan bar shows the speed in pages
per minute. If it says *Windows WIA driver*, install the scanner maker's software (for Epson: Epson Scan 2)
and press ⟳: WIA starts a new scan for every page. Then scan grayscale at 200 dpi, use a USB 3 port, and
choose **Review at the end** (with **Pause the scanner** each sheet is checked before the scanner goes
on; with TWAIN it keeps feeding into its memory meanwhile, so the difference is small).

**Can the scanner stop when a sheet has a problem?**
Yes. On the Scan step, choose **Pause the scanner** and the feeder stops right after a sheet with an
unclear mark, two answers, an unanswered question or an ID problem. Fix it on the Review tab and press
Enter to continue. Choose **Review at the end** to scan the whole stack without stopping and get a list of
the problem sheets at the end.

**How do I grade several models (versions A, B…) of one exam?**
Create one exam and choose **Versions (models): 2** (or more) in the New exam dialog, then enter one answer
key per version. If your sheet has version bubbles, they are read automatically. If not, scan each version's
stack separately and choose its version on the Scan step. Don't create a separate exam per model: one exam
keeps every student in one results table and one set of reports (item analysis can still be shown per
version).

**I changed something by mistake. Is it saved?**
No. Answer keys, points, scoring rules, Review corrections, Results cells and class lists are only stored
when you press **Save** (or Enter on the Review tab). Until then a blue bar lists the changes and
**Discard** puts everything back; leaving the screen asks first. Saved changes are listed in the activity
log, and a corrected answer cell shows who changed it and from what.

**How do I print or send the results as a PDF?**
Results → **Export** → **PDF — results table** (one row per student, optionally with every answer
colour-coded) or **PDF — one page per student**. To export only some students, select them (or search /
filter first) and right-click → **Export as PDF…**.

**My exam uses only part of the answer sheet. What happens to the other questions?**
Leave them empty in the answer key (or on the scanned key sheet). With **Only questions in the key** on
(the default), they are skipped: not graded, not flagged and not shown in results or reports.

**Does it work with forms I already have?**
Yes. Use **Answer sheets → Use my own form…** to draw boxes over the bubbles of your existing form, or
import an OMRChecker template.

**Arabic?**
The whole interface, the printed sheets (right-to-left question order, Arabic choice letters) and the PDF
reports support Arabic.

**Clearly filled bubbles are reported as "unclear mark", or not read, at the ends of a row. Why?**
The template was almost certainly made from a form scan that was a little crooked, or from a different printing
of the form than the students' sheets. The boxes then sit slightly beside the bubbles, mostly at the far ends of
wide rows. Open the template (**Answer sheets → Edit**), load the form scan again (it is straightened
automatically), press **Snap all boxes**, save, and use **Re-read all sheets** on the exam: manual corrections
are kept. Build the template from a scan of the same printing the students get, and scan at 200 dpi or more:
at 100 dpi a bubble is only about 11 pixels wide, so one or two pixels already matter.

**Some sheets show many "not answered" questions, or a student ID with a "?", although the paper is filled in. Why?**
The sheet was printed or scanned at a slightly different size than the form the template was made from, and the
reading windows (about half a bubble wide) landed beside the bubbles, mostly toward the right and bottom of the
page. OMR Studio now corrects this by itself (**Settings → Recognition → Fine-tune each scan on the printed
bubbles**, on by default). It also covers sheets the match with the blank form placed far off or rejected — on
the ANAT210 final (Dec 2026) that was half of the 56 sheets, 84 of the 560 keyed answers read "not answered" and
2 sheets "could not be matched"; after the update every sheet read completely. For exams read before this
existed, use **Re-read all sheets** once. If a question is still reported as not answered, check the paper: a
bubble marked very lightly in pencil, or in a colour the scanner drops (some scanners wash out blue ink in
grayscale mode), is not on the scan either. Pencil (HB/2B) reads best; black pen next.

**Every student ID of an exam starts with the wrong digits (e.g. 36… instead of 25…). Why?**
The sheets come from a different printing of the form, in which the student-ID grid sits one row lower than on
the form the answer sheet (layout) was made from: every digit is then read one too high. OMR Studio flags such
sheets in red on Review (*the student-ID grid sits one row lower than in the answer sheet*). Use an answer sheet
that matches the printing — for the AlNahda form there are two: *AlNahda sheet · ID + 40 MCQ + 20 Matching*
(the usual printing) and *AlNahda sheet · ID one row lower (ANAT210 print)* — or duplicate the answer sheet and
move the ID box in the form editor. Check a printed sheet against the answer sheet before a big exam.

## Credits & licences
- Recognition engine: [OMRChecker](https://github.com/Udayraj123/OMRChecker) by Udayraj Deshmukh and
  contributors, MIT licence. It is vendored in `vendor/omrchecker`; local patches are listed in
  `vendor/omrchecker/VENDOR_PATCHES.md`.
- Other third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

See [ARCHITECTURE.md](ARCHITECTURE.md) for how it works inside.
