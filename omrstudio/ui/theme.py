"""Design tokens and the application style sheet (light & dark)."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

LIGHT = {
    "bg": "#F3F5F9", "surface": "#FFFFFF", "surface2": "#F7F8FB", "hover": "#EEF2F8",
    "border": "#E2E6EE", "border2": "#CDD3DF",
    "text": "#18202F", "text2": "#566074", "text3": "#8A93A5",
    "primary": "#2F6FED", "primary_hover": "#2561D8", "primary_soft": "#E7EFFE", "on_primary": "#FFFFFF",
    "success": "#178A55", "success_soft": "#E2F5EA",
    "warning": "#B76E00", "warning_soft": "#FFF2D6",
    "danger": "#D23B3B", "danger_soft": "#FCE7E7",
    "info_soft": "#E7EFFE",
    "sidebar": "#101828", "sidebar_text": "#B7C0D1", "sidebar_active": "#1F2B45", "sidebar_hover": "#18233A",
    "grid": "#E8EBF1", "selection": "#D5E3FD",
    "shadow": "#1018281A",
}

DARK = {
    "bg": "#0D121C", "surface": "#151B28", "surface2": "#1A2131", "hover": "#202940",
    "border": "#273046", "border2": "#34405A",
    "text": "#E7EBF3", "text2": "#A6AFC2", "text3": "#707B93",
    "primary": "#5B8DEF", "primary_hover": "#6E9BF2", "primary_soft": "#1C2A48", "on_primary": "#FFFFFF",
    "success": "#3CC47E", "success_soft": "#12301F",
    "warning": "#E9A23B", "warning_soft": "#352810",
    "danger": "#F06A6A", "danger_soft": "#3A1818",
    "info_soft": "#1C2A48",
    "sidebar": "#090D16", "sidebar_text": "#9AA4B8", "sidebar_active": "#18233A", "sidebar_hover": "#121A2B",
    "grid": "#222A3C", "selection": "#24365C",
    "shadow": "#00000055",
}

_current = dict(LIGHT)
_dark = False


def is_dark() -> bool:
    return _dark


def C(name: str) -> str:
    return _current.get(name, "#FF00FF")


def qc(name: str, alpha: int | None = None) -> QColor:
    c = QColor(C(name))
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def use_theme(mode: str) -> None:
    """mode: light | dark | system"""
    global _current, _dark
    if mode == "system":
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QGuiApplication

            _dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        except Exception:
            _dark = False
    else:
        _dark = mode == "dark"
    _current = dict(DARK if _dark else LIGHT)


def palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window, qc("bg"))
    p.setColor(QPalette.ColorRole.WindowText, qc("text"))
    p.setColor(QPalette.ColorRole.Base, qc("surface"))
    p.setColor(QPalette.ColorRole.AlternateBase, qc("surface2"))
    p.setColor(QPalette.ColorRole.Text, qc("text"))
    p.setColor(QPalette.ColorRole.Button, qc("surface"))
    p.setColor(QPalette.ColorRole.ButtonText, qc("text"))
    p.setColor(QPalette.ColorRole.Highlight, qc("primary"))
    p.setColor(QPalette.ColorRole.HighlightedText, qc("on_primary"))
    p.setColor(QPalette.ColorRole.ToolTipBase, qc("surface"))
    p.setColor(QPalette.ColorRole.ToolTipText, qc("text"))
    p.setColor(QPalette.ColorRole.PlaceholderText, qc("text3"))
    p.setColor(QPalette.ColorRole.Link, qc("primary"))
    return p


def stylesheet(rtl: bool = False) -> str:
    t = _current
    start, end = ("right", "left") if rtl else ("left", "right")  # reading-direction edges for joined buttons
    return f"""
* {{ font-family: "Segoe UI Variable Text", "Segoe UI", "Tahoma", sans-serif; font-size: 10pt; }}
QWidget {{ color: {t['text']}; }}
QMainWindow, QDialog {{ background: {t['bg']}; }}
QWidget#Page, QWidget#Content, QStackedWidget#Pages {{ background: {t['bg']}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

/* Sidebar */
QWidget#Sidebar {{ background: {t['sidebar']}; }}
QLabel#Brand {{ color: #FFFFFF; font-size: 13.5pt; font-weight: 700; }}
QLabel#BrandSub {{ color: {t['sidebar_text']}; font-size: 8.5pt; }}
QToolButton[nav="true"] {{
    color: {t['sidebar_text']}; background: transparent; border: none; border-radius: 8px;
    padding: 9px 12px; text-align: left; font-size: 10pt; }}
QToolButton[nav="true"]:hover {{ background: {t['sidebar_hover']}; color: #FFFFFF; }}
QToolButton[nav="true"]:checked {{ background: {t['sidebar_active']}; color: #FFFFFF; font-weight: 600; }}
QLabel#NavSection {{ color: #6B7790; font-size: 8pt; font-weight: 700; letter-spacing: 1px; padding: 10px 14px 4px 14px; }}

/* Typography */
QLabel[role="title"] {{ font-size: 19pt; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 13pt; font-weight: 650; }}
QLabel[role="h3"] {{ font-size: 11pt; font-weight: 650; }}
QLabel[role="subtitle"] {{ color: {t['text2']}; font-size: 10pt; }}
QLabel[role="muted"] {{ color: {t['text3']}; }}
QLabel[role="small"] {{ color: {t['text2']}; font-size: 8.8pt; }}
QLabel[role="stat"] {{ font-size: 20pt; font-weight: 700; }}
QLabel[role="statlabel"] {{ color: {t['text2']}; font-size: 8.8pt; font-weight: 600; }}
QLabel[role="link"] {{ color: {t['primary']}; }}

/* Cards */
QFrame[card="true"] {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 12px; }}
QFrame[card="soft"] {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 10px; }}
QFrame[sep="true"] {{ background: {t['border']}; border: none; max-height: 1px; min-height: 1px; }}
QFrame#ExamCard:hover {{ border: 1px solid {t['primary']}; }}

/* Buttons */
QPushButton {{
    background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border2']}; border-radius: 8px;
    padding: 7px 14px; font-weight: 600; }}
QPushButton:hover {{ background: {t['hover']}; }}
QPushButton:pressed {{ background: {t['border']}; }}
QPushButton:disabled {{ color: {t['text3']}; background: {t['surface2']}; border-color: {t['border']}; }}
QPushButton[kind="primary"] {{ background: {t['primary']}; color: {t['on_primary']}; border: 1px solid {t['primary']}; }}
QPushButton[kind="primary"]:hover {{ background: {t['primary_hover']}; }}
QPushButton[kind="primary"]:disabled {{ background: {t['border2']}; border-color: {t['border2']}; color: {t['surface']}; }}
QPushButton[kind="danger"] {{ color: {t['danger']}; }}
QPushButton[kind="danger"]:hover {{ background: {t['danger_soft']}; }}
QPushButton[kind="ghost"] {{ background: transparent; border: 1px solid transparent; }}
QPushButton[kind="ghost"]:hover {{ background: {t['hover']}; }}
QPushButton[kind="big"] {{ padding: 12px 20px; font-size: 11pt; }}
QPushButton::menu-indicator {{ subcontrol-position: {'left' if rtl else 'right'} center; {'left' if rtl else 'right'}: 8px; }}
QPushButton[split="main"] {{ border-top-{end}-radius: 0px; border-bottom-{end}-radius: 0px; }}
QPushButton[split="arrow"] {{ border-top-{start}-radius: 0px; border-bottom-{start}-radius: 0px; padding: 7px 7px;
    border-{start}: 1px solid rgba(255, 255, 255, 110); }}
QPushButton[split="arrow"]::menu-indicator {{ image: none; width: 0px; }}
QPushButton[seg="true"] {{ background: {t['surface']}; color: {t['text2']}; border: 1px solid {t['border2']};
    border-radius: 0px; padding: 6px 12px; font-weight: 600; }}
QPushButton[seg="true"]:hover {{ background: {t['hover']}; color: {t['text']}; }}
QPushButton[seg="true"]:checked {{ background: {t['primary_soft']}; color: {t['primary']}; border-color: {t['primary']}; }}
QPushButton[pos="first"] {{ border-top-{start}-radius: 8px; border-bottom-{start}-radius: 8px; }}
QPushButton[pos="last"] {{ border-top-{end}-radius: 8px; border-bottom-{end}-radius: 8px; }}
QFrame#ScanBar {{ border-radius: 10px; }}
QFrame#SaveBar {{ background: {t['primary_soft']}; border: 1px solid {t['primary']}; border-radius: 10px; }}
QFrame#ActionBar {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px; }}
QFrame#ActionBar[pending="true"] {{ background: {t['primary_soft']}; border: 1px solid {t['primary']}; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 5px; }}
QToolButton:hover {{ background: {t['hover']}; border-color: {t['border']}; }}
QToolButton:checked {{ background: {t['primary_soft']}; border-color: {t['primary']}; }}

/* Inputs */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QPlainTextEdit, QTextEdit {{
    background: {t['surface']}; border: 1px solid {t['border2']}; border-radius: 8px; padding: 6px 9px;
    selection-background-color: {t['primary']}; selection-color: #FFFFFF; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus,
QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid {t['primary']}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {t['text3']}; background: {t['surface2']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 8px;
    selection-background-color: {t['primary_soft']}; selection-color: {t['text']}; padding: 4px; outline: none; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 18px; border: none; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}

/* Tables / lists */
QTableView, QTableWidget, QListView, QListWidget, QTreeView {{
    background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px;
    gridline-color: {t['grid']}; selection-background-color: {t['selection']}; selection-color: {t['text']};
    alternate-background-color: {t['surface2']}; outline: none; }}
QTableView::item {{ padding: 2px 6px; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {t['selection']}; color: {t['text']}; }}
QListWidget::item:hover {{ background: {t['hover']}; }}
QHeaderView::section {{ background: {t['surface2']}; color: {t['text2']}; padding: 6px 8px; border: none;
    border-bottom: 1px solid {t['border']}; border-right: 1px solid {t['grid']}; font-weight: 650; font-size: 9pt; }}
QTableCornerButton::section {{ background: {t['surface2']}; border: none; border-bottom: 1px solid {t['border']}; }}

/* Tabs */
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {t['text2']}; padding: 8px 14px; border: none;
    border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:selected {{ color: {t['primary']}; border-bottom: 2px solid {t['primary']}; }}
QTabBar::tab:hover {{ color: {t['text']}; }}

/* Step bar */
QPushButton[step="true"] {{ background: transparent; border: none; border-radius: 0px;
    border-bottom: 3px solid transparent; color: {t['text2']}; padding: 10px 14px; font-weight: 600; }}
QPushButton[step="true"]:hover {{ color: {t['text']}; background: {t['hover']}; }}
QPushButton[step="true"]:checked {{ color: {t['primary']}; border-bottom: 3px solid {t['primary']}; }}
QWidget#StepBar {{ background: {t['surface']}; border-bottom: 1px solid {t['border']}; }}
QWidget#ExamHeader {{ background: {t['surface']}; }}

/* Progress, scrollbars, menus, tooltips */
QProgressBar {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 6px; height: 10px;
    text-align: center; color: {t['text2']}; font-size: 8pt; }}
QProgressBar::chunk {{ background: {t['primary']}; border-radius: 5px; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['border2']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {t['text3']}; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['border2']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMenu {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {t['primary_soft']}; color: {t['text']}; }}
QMenu::separator {{ height: 1px; background: {t['border']}; margin: 4px 6px; }}
QToolTip {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border2']}; padding: 6px 8px; border-radius: 6px; }}
QSplitter::handle {{ background: {t['border']}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QGroupBox {{ border: 1px solid {t['border']}; border-radius: 10px; margin-top: 14px; padding: 12px 10px 10px 10px; font-weight: 650; }}
QGroupBox::title {{ subcontrol-origin: margin; {'right' if rtl else 'left'}: 12px; padding: 0 4px; }}
QTextBrowser {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px; }}
"""
