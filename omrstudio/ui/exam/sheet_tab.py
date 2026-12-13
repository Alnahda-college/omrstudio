"""Step 1 — the exam's answer sheet: preview, print blank or personalised copies, change design."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ...i18n import tr
from ...layouts import layout_folder
from ..icons import icon
from ..layouts_page import PAPER_NAMES, PrintSheetsDialog, describe_layout
from ..widgets import Card, button, label
from .base import ExamTab


class SheetTab(ExamTab):
    def __init__(self, ws):
        super().__init__(ws)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(20, 12, 20, 16)
        outer.setSpacing(16)
        prev_card = Card(margins=(14, 14, 14, 14))
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(380, 520)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.preview)
        prev_card.add(scroll)
        outer.addWidget(prev_card, 3)

        side = QVBoxLayout()
        side.setSpacing(14)
        info = Card()
        self.name = label("", "h2")
        self.details = label("", "subtitle", wrap=True)
        info.add(label(tr("Answer sheet"), "statlabel"))
        info.add(self.name)
        info.add(self.details)
        self.print_btn = button(tr("Print answer sheets…"), "print", "primary", slot=self._print)
        info.add(self.print_btn)
        row = QHBoxLayout()
        self.edit_btn = button(tr("Edit design"), "edit", slot=self._edit)
        row.addWidget(self.edit_btn)
        row.addWidget(button(tr("Use another sheet"), "sheet", slot=self._change))
        info.add(row)
        side.addWidget(info)
        tips = Card(soft=True)
        tips.add(label(tr("Printing tips"), "h3"))
        self.paper_tip = label("", "small", wrap=True)  # which paper size to pick in the printer window
        tips.add(self.paper_tip)
        for t in (tr("Print at 100% / “Actual size” — never “Fit to page”."),
                  tr("Plain white paper and photocopies are fine."),
                  tr("Keep the four black corner squares clean and visible."),
                  tr("Personalised sheets pre-fill each student’s ID and print their name.")):
            tips.add(label("•  " + t, "small", wrap=True))
        side.addWidget(tips)
        side.addStretch(1)
        nxt = button(tr("Next: answer key"), "forward", slot=lambda: self.ws.show_tab("key"))
        side.addWidget(nxt, 0, Qt.AlignmentFlag.AlignRight)
        holder = QWidget()
        holder.setLayout(side)
        holder.setMaximumWidth(420)
        outer.addWidget(holder, 2)

    def refresh(self):
        s = self.session
        lay = s.layout
        if not lay:
            self.name.setText(tr("No answer sheet"))
            return
        self.name.setText(lay["name"])
        self.details.setText(describe_layout(lay))
        designed = lay["kind"] == "designed"
        self.print_btn.setEnabled(designed)
        self.edit_btn.setEnabled(designed)
        paper = (lay.get("spec") or {}).get("paper") or "A4"
        self.paper_tip.setVisible(designed)  # your own form is printed elsewhere: nothing to say about its paper
        self.paper_tip.setText("•  " + tr("Paper size: {p} — choose the same size in the printer window.",
                                          p=PAPER_NAMES.get(paper, paper)))
        p = layout_folder(self.mw.data_dir, lay) / "preview.png"
        if designed:
            try:
                from ...engine.layout import SheetSpec, build_geometry
                from ...engine.render import render_image

                img = render_image(build_geometry(SheetSpec.from_dict(lay["spec"])), dpi=96, grayscale=False)
                pm = QPixmap.fromImage(img)
            except Exception:
                pm = QPixmap(str(p))
        else:
            pm = QPixmap(str(p)) if p.exists() else QPixmap()
        if pm.isNull():
            self.preview.setPixmap(icon("template").pixmap(96, 96))
        else:
            h = max(500, self.height() - 80)
            self.preview.setPixmap(pm.scaledToHeight(h, Qt.TransformationMode.SmoothTransformation))

    def _print(self):
        PrintSheetsDialog(self.mw, self.session.layout).exec()

    def _edit(self):
        from ..designer import SheetDesignerDialog

        dlg = SheetDesignerDialog(self.mw, self.session.layout)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if dlg.layout_id != self.session.exam.get("layout_id"):
                if not self.session.sheets:
                    self._apply_layout(dlg.layout_id)
                else:
                    self.info_bar.show_message(tr("Saved as a new sheet in the library because this exam already has "
                                                  "scans. New exams can use it."), "info")
            else:
                self.session.reload()
                self.session.keyChanged.emit()
                self.mark_dirty()

    def _change(self):
        if self.session.sheets:
            self.info_bar.show_message(tr("The answer sheet can't be changed after sheets were scanned. Duplicate the "
                                          "exam instead (More → Duplicate)."), "warning")
            return
        self.ws._edit()

    def _apply_layout(self, layout_id):
        from ...grading import QuestionCfg

        lay = self.mw.db.layout(layout_id)
        qs = [QuestionCfg(q).to_dict() for q in (lay["info"] or {}).get("questions", [])]
        self.session.update_exam(layout_id=layout_id, questions=qs, keys={})
        self.session.reload()
        for t in self.ws.tabs.values():
            t.set_session(self.session)
        self.session.keyChanged.emit()
