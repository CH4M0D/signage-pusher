"""Full-size view of a screenshot, with Save."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QLabel, QScrollArea, QVBoxLayout)

BLACK_NOTE = ("If the picture area is black, the screen draws video on a layer that screenshots can't "
              "capture. The player's own status (Now playing) is the reliable check.")


class ScreenshotViewer(QDialog):
    def __init__(self, png: bytes, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.png = png
        self.title = title
        pix = QPixmap()
        pix.loadFromData(png, "PNG")
        label = QLabel()
        label.setAlignment(Qt.AlignCenter)
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen and (pix.width() > screen.width() * 0.85 or pix.height() > screen.height() * 0.8):
            pix = pix.scaled(int(screen.width() * 0.85), int(screen.height() * 0.8), Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
        label.setPixmap(pix)
        area = QScrollArea()
        area.setWidget(label)
        area.setWidgetResizable(True)
        note = QLabel(BLACK_NOTE)
        note.setWordWrap(True)
        note.setStyleSheet("color: gray")
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Close)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(area, 1)
        lay.addWidget(note)
        lay.addWidget(buttons)
        self.resize(min(pix.width() + 40, 1700), min(pix.height() + 120, 1000))

    def _save(self) -> None:
        default = f"{self.title}_{datetime.now():%Y%m%d-%H%M%S}.png".replace(" ", "_")
        path, _ = QFileDialog.getSaveFileName(self, "Save screenshot", default, "PNG image (*.png)")
        if path:
            with open(path, "wb") as f:
                f.write(self.png)
