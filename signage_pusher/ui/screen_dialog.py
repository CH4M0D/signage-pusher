"""Add / edit a screen."""

from __future__ import annotations

import re

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QMessageBox, QVBoxLayout)

from ..models import Screen

_ADDRESS = re.compile(r"^[A-Za-z0-9._\-]+(:\d{1,5})?$")


class ScreenDialog(QDialog):
    def __init__(self, parent=None, screen: Screen | None = None, existing_addresses: set[str] = frozenset()):
        super().__init__(parent)
        self.setWindowTitle("Edit screen" if screen else "Add screen")
        self.setMinimumWidth(420)
        self._existing = {a.lower() for a in existing_addresses}
        self.name = QLineEdit(screen.name if screen else "")
        self.name.setPlaceholderText("e.g. Downtown store entrance")
        self.address = QLineEdit(screen.address if screen else "")
        self.address.setPlaceholderText("192.168.1.20  or  192.168.1.20:5555  or a USB serial")
        self.live_rotation = QComboBox()
        for deg in (0, 90, 180, 270):
            self.live_rotation.addItem(f"{deg}°", deg)
        if screen:
            self.live_rotation.setCurrentIndex([0, 90, 180, 270].index(screen.live_rotation)
                                               if screen.live_rotation in (0, 90, 180, 270) else 0)

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Address", self.address)
        form.addRow("Live view rotation", self.live_rotation)
        hint = QLabel("Network screens use port 5555 if none is given.")
        hint.setStyleSheet("color: gray")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(hint)
        lay.addWidget(buttons)

    def _accept(self) -> None:
        name = self.name.text().strip()
        addr = self.address.text().strip()
        if not name:
            QMessageBox.warning(self, "Missing name", "Give the screen a name.")
            return
        if not _ADDRESS.match(addr):
            QMessageBox.warning(self, "Address", "Enter an IP address (optionally with :port) or a USB serial.")
            return
        if addr.lower() in self._existing:
            QMessageBox.warning(self, "Address", "Another screen already uses this address.")
            return
        self.accept()

    def values(self) -> tuple[str, str, int]:
        return self.name.text().strip(), self.address.text().strip(), self.live_rotation.currentData()
