"""Application settings."""

from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..adb_client import find_adb, find_ffprobe, find_scrcpy
from ..device_setup import find_player_apk
from ..models import Settings


def _path_row(edit: QLineEdit, detect, filt: str, parent) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(edit, 1)
    browse = QPushButton("Browse…")
    browse.clicked.connect(lambda: _browse(edit, filt, parent))
    lay.addWidget(browse)
    if detect:
        auto = QPushButton("Detect")
        auto.clicked.connect(lambda: edit.setText(detect("") or edit.text()))
        lay.addWidget(auto)
    return w


def _browse(edit: QLineEdit, filt: str, parent) -> None:
    path, _ = QFileDialog.getOpenFileName(parent, "Choose file", edit.text(), filt)
    if path:
        edit.setText(path)


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(620)
        s = settings

        self.adb = QLineEdit(s.adb_path or find_adb())
        self.scrcpy = QLineEdit(s.scrcpy_path or find_scrcpy())
        self.ffprobe = QLineEdit(s.ffprobe_path or find_ffprobe())
        self.apk = QLineEdit(s.player_apk_path or find_player_apk())
        tools = QGroupBox("Tools")
        f = QFormLayout(tools)
        f.addRow("adb", _path_row(self.adb, find_adb, "adb (adb.exe adb)", self))
        f.addRow("scrcpy (live view)", _path_row(self.scrcpy, find_scrcpy, "scrcpy (scrcpy.exe scrcpy)", self))
        f.addRow("ffprobe (video check)", _path_row(self.ffprobe, find_ffprobe, "ffprobe (ffprobe.exe ffprobe)", self))
        f.addRow("Player app (APK)", _path_row(self.apk, find_player_apk, "Android app (*.apk)", self))

        self.parallel = QSpinBox()
        self.parallel.setRange(1, 10)
        self.parallel.setValue(s.max_parallel)
        self.timeout = QSpinBox()
        self.timeout.setRange(10, 600)
        self.timeout.setSuffix(" s")
        self.timeout.setValue(s.playback_timeout)
        self.xiaoda = QLineEdit(s.xiaoda_packages)
        push = QGroupBox("Pushing")
        f2 = QFormLayout(push)
        f2.addRow("Screens updated at the same time", self.parallel)
        f2.addRow("Wait for playback confirmation", self.timeout)
        f2.addRow("Apps to turn off at setup", self.xiaoda)

        self.view_only = QCheckBox("Watch only (no clicks sent to the screen)")
        self.view_only.setChecked(s.live_view_only)
        self.on_top = QCheckBox("Keep the live view window on top")
        self.on_top.setChecked(s.live_always_on_top)
        self.max_size = QComboBox()
        for label, val in (("Full size", 0), ("1920", 1920), ("1280", 1280), ("960", 960), ("720", 720)):
            self.max_size.addItem(label, val)
        idx = self.max_size.findData(s.live_max_size)
        self.max_size.setCurrentIndex(idx if idx >= 0 else 2)
        self.bitrate = QComboBox()
        for b in ("1M", "2M", "4M", "8M"):
            self.bitrate.addItem(b, b)
        idx = self.bitrate.findData(s.live_bit_rate)
        self.bitrate.setCurrentIndex(idx if idx >= 0 else 2)
        live = QGroupBox("Live view")
        f3 = QFormLayout(live)
        f3.addRow(self.view_only)
        f3.addRow(self.on_top)
        f3.addRow("Window size", self.max_size)
        f3.addRow("Picture quality (lower for slow links)", self.bitrate)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        for w in (tools, push, live):
            lay.addWidget(w)
        lay.addWidget(buttons)

    def apply_to(self, s: Settings) -> None:
        s.adb_path = self.adb.text().strip()
        s.scrcpy_path = self.scrcpy.text().strip()
        s.ffprobe_path = self.ffprobe.text().strip()
        s.player_apk_path = self.apk.text().strip()
        s.max_parallel = self.parallel.value()
        s.playback_timeout = self.timeout.value()
        s.xiaoda_packages = self.xiaoda.text().strip()
        s.live_view_only = self.view_only.isChecked()
        s.live_always_on_top = self.on_top.isChecked()
        s.live_max_size = self.max_size.currentData()
        s.live_bit_rate = self.bitrate.currentData()
