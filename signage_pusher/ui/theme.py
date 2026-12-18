"""The app's look: a light theme with one blue accent, applied to the whole application."""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#2563eb"
ACCENT_HOVER = "#1d4ed8"
ACCENT_SOFT = "#dbeafe"
BG = "#f4f6fa"
CARD = "#ffffff"
BORDER = "#dfe3ea"
TEXT = "#1f2937"
MUTED = "#6b7280"
SUCCESS = "#16a34a"
DANGER = "#dc2626"
WARNING = "#d97706"

STYLE = f"""
QMainWindow, QDialog {{ background: {BG}; }}
QWidget {{ color: {TEXT}; }}
QToolTip {{ background: #111827; color: #f9fafb; border: none; padding: 6px 8px; border-radius: 4px; }}

/* toolbar */
QToolBar {{ background: {CARD}; border: none; border-bottom: 1px solid {BORDER}; padding: 6px 8px; spacing: 4px; }}
QToolBar::separator {{ background: {BORDER}; width: 1px; margin: 6px 6px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 5px 9px; }}
QToolButton:hover {{ background: #eef2f7; border-color: {BORDER}; }}
QToolButton:pressed {{ background: #e2e8f0; }}
QToolButton:disabled {{ color: #a3acb9; }}
QToolButton#accentTool {{ background: {ACCENT}; color: white; font-weight: 600; }}
QToolButton#accentTool:hover {{ background: {ACCENT_HOVER}; }}
QToolButton#accentTool:disabled {{ background: #93b4f5; }}
QLabel#summary {{ color: {MUTED}; padding: 0 8px; }}

/* cards */
QGroupBox {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; margin-top: 14px;
             padding: 14px 10px 10px 10px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; top: 2px; padding: 0 4px; color: {MUTED}; }}

/* buttons */
QPushButton {{ background: {CARD}; border: 1px solid #cfd6e0; border-radius: 6px; padding: 6px 12px;
               min-height: 20px; }}
QPushButton:hover {{ background: #f1f5f9; border-color: #b8c2d0; }}
QPushButton:pressed {{ background: #e2e8f0; }}
QPushButton:disabled {{ color: #a3acb9; background: #f8fafc; border-color: #e5e9f0; }}
QPushButton:default, QPushButton#primary {{ background: {ACCENT}; color: white; border: 1px solid {ACCENT};
                                             font-weight: 600; }}
QPushButton:default:hover, QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#primary {{ padding: 9px 16px; font-size: 13px; }}
QPushButton#primary:disabled {{ background: #93b4f5; border-color: #93b4f5; color: #eef3fe; }}
QPushButton#danger {{ color: {DANGER}; }}
QPushButton#danger:hover {{ background: #fef2f2; border-color: #f5b5b5; }}
QPushButton#danger:disabled {{ color: #e5a3a3; }}

/* inputs */
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QListWidget {{ background: {CARD}; border: 1px solid #cfd6e0;
               border-radius: 6px; padding: 4px 6px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({{down}}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {BORDER}; selection-background-color: {ACCENT_SOFT};
                               selection-color: {TEXT}; outline: none; padding: 4px; }}
QSpinBox {{ padding-right: 22px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 20px; border: none;
                                              background: transparent; }}
QSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: #eef2f7; }}
QSpinBox::up-arrow {{ image: url({{up}}); width: 10px; height: 10px; }}
QSpinBox::down-arrow {{ image: url({{down}}); width: 10px; height: 10px; }}
QListWidget::item {{ padding: 5px 4px; border-radius: 4px; }}
QListWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
QPlainTextEdit#log {{ background: #0f172a; color: #cbd5e1; border: none; border-radius: 8px;
                      font-family: Consolas, "Cascadia Mono", monospace; font-size: 12px; padding: 6px; }}

/* table */
QTableWidget {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; gridline-color: transparent;
                alternate-background-color: #f8fafc; selection-background-color: {ACCENT_SOFT}; }}
QTableWidget::item {{ padding: 0 6px; border-bottom: 1px solid #eef1f5; }}
QHeaderView::section {{ background: {CARD}; color: {MUTED}; font-weight: 600; border: none;
                        border-bottom: 1px solid {BORDER}; padding: 7px 6px; }}
QTableCornerButton::section {{ background: {CARD}; border: none; }}

/* progress */
QProgressBar {{ background: #e8edf3; border: none; border-radius: 5px; text-align: center; color: {TEXT};
                font-size: 11px; min-height: 14px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QProgressBar[state="ok"]::chunk {{ background: {SUCCESS}; }}
QProgressBar[state="error"]::chunk {{ background: {DANGER}; }}

/* splitters and scrollbars */
QSplitter::handle {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #c7cfda; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #c7cfda; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* panel header */
QLabel#panelTitle {{ font-size: 18px; font-weight: 700; }}
QLabel#panelSub {{ color: {MUTED}; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#thumb {{ background: #0b1220; color: #94a3b8; border-radius: 8px; }}
QLabel#emptyTitle {{ font-size: 18px; font-weight: 700; }}
QLabel#emptyText {{ color: {MUTED}; }}
QWidget#emptyState {{ background: {CARD}; border: 1px dashed #c3ccd8; border-radius: 12px; }}
"""


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    font = QFont("Segoe UI", 9)
    app.setFont(font)
    pal = app.palette()
    pal.setColor(QPalette.Window, QColor(BG))
    pal.setColor(QPalette.Base, QColor(CARD))
    pal.setColor(QPalette.AlternateBase, QColor("#f8fafc"))
    pal.setColor(QPalette.Text, QColor(TEXT))
    pal.setColor(QPalette.WindowText, QColor(TEXT))
    pal.setColor(QPalette.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.Button, QColor(CARD))
    pal.setColor(QPalette.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.PlaceholderText, QColor(MUTED))
    app.setPalette(pal)
    arrows = _arrow_files()
    app.setStyleSheet(STYLE.replace("{down}", arrows["down"]).replace("{up}", arrows["up"]))


def _arrow_files() -> dict:
    """Small chevron images for combo boxes and spin boxes (style sheets need files)."""
    folder = Path(tempfile.gettempdir()) / "SignagePusher-theme"
    folder.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, d in (("down", "M6 9l6 6 6-6"), ("up", "M6 15l6-6 6 6")):
        path = folder / f"chevron-{name}.svg"
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{MUTED}" '
               f'stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="{d}"/></svg>')
        if not path.exists() or path.read_text(encoding="utf-8") != svg:
            path.write_text(svg, encoding="utf-8")
        paths[name] = path.as_posix()
    return paths
