"""Main window: the screens list, each screen's content and settings, pushing, and seeing the screen."""

from __future__ import annotations

import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, Slot
from PySide6.QtGui import QAction, QBrush, QColor, QPalette, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSpinBox, QSplitter,
                               QStackedWidget, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QToolBar,
                               QVBoxLayout, QWidget)

from .. import __version__
from .. import discovery
from ..adb_client import AdbClient, AdbError, find_adb, find_ffprobe, find_scrcpy
from ..device_setup import find_player_apk
from ..models import Screen, Store
from ..pipeline import Outcome, PipelineResult
from . import icons, workers
from .icons import icon
from .screen_dialog import ScreenDialog
from .screenshot_viewer import BLACK_NOTE, ScreenshotViewer
from .settings_dialog import SettingsDialog

MEDIA_FILTER = ("Videos and images (*.mp4 *.m4v *.mkv *.mov *.avi *.ts *.webm *.3gp *.mpg *.mpeg *.wmv *.flv "
                "*.jpg *.jpeg *.png *.webp *.bmp *.gif);;All files (*)")
COL_CHECK, COL_NAME, COL_ADDR, COL_STATUS, COL_PLAYING, COL_FREE, COL_LAST, COL_PROGRESS = range(8)
GREEN, GREY, RED, AMBER = QColor("#15803d"), QColor("#6b7280"), QColor("#dc2626"), QColor("#b45309")
VIDEO_EXT = {".mp4", ".m4v", ".mkv", ".mov", ".avi", ".ts", ".webm", ".3gp", ".mpg", ".mpeg", ".wmv", ".flv"}


def icon_button(text: str, name: str, slot=None, tip: str = "", obj: str = "", color: str = icons.INK) -> QPushButton:
    b = QPushButton(icon(name, color), text)
    b.setIconSize(QSize(16, 16))
    if obj:
        b.setObjectName(obj)
    if tip:
        b.setToolTip(tip)
    if slot:
        b.clicked.connect(slot)
    b.setCursor(Qt.PointingHandCursor)
    return b
_NUM_PREFIX = re.compile(r"^\d{2}_")


def human_mb(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MB"


class KeepColorDelegate(QStyledItemDelegate):
    """Selected rows keep each cell's own text colour (status green/red) instead of turning white."""

    def initStyleOption(self, option, index):  # noqa: N802 (Qt name)
        super().initStyleOption(option, index)
        fg = index.data(Qt.ForegroundRole)
        color = fg.color() if isinstance(fg, QBrush) else QColor("#1f2937")
        option.palette.setColor(QPalette.HighlightedText, color)


class ClickableLabel(QLabel):
    def __init__(self, on_click: Callable[[], None]):
        super().__init__()
        self._on_click = on_click
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, ev):  # noqa: N802 (Qt name)
        self._on_click()


class MainWindow(QMainWindow):
    def __init__(self, store: Store, adb_factory: Optional[Callable[[str], object]] = None):
        super().__init__()
        self.store = store
        self.adb_factory = adb_factory
        self._adb = None
        self.push_pool = QThreadPool()
        self.push_pool.setMaxThreadCount(max(1, store.settings.max_parallel))
        self.misc_pool = QThreadPool()
        self.misc_pool.setMaxThreadCount(6)
        self.jobs: dict[str, workers.Job] = {}          # screen id → running push/setup job
        self.logs: dict[str, list[str]] = {}
        self.screenshots: dict[str, bytes] = {}
        self.status_text: dict[str, tuple[str, QColor]] = {}
        self.progress: dict[str, int] = {}
        self.probe: dict[str, list[str]] = {}
        self.live: dict[str, object] = {}
        self._log_lock = threading.Lock()
        self._loading_panel = False
        self._batch: list[tuple[str, PipelineResult]] = []
        self._batch_size = 0
        self._ip_pending: set = set()
        self._ip_results: list[tuple[str, discovery.FindResult]] = []

        self.setWindowTitle(f"Signage Pusher {__version__}")
        self.setWindowIcon(icons.app_icon())
        self.resize(1400, 860)
        self._build_toolbar()
        self._build_body()
        self.refresh_table()
        if self.store.screens:
            self.table.selectRow(0)
        else:
            self._load_panel()
        QTimer.singleShot(300, self.refresh_all)

    # ================================================================== building

    def _build_toolbar(self) -> None:
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)

        def act(text, slot, tip="", ico="", color=icons.INK):
            a = QAction(icon(ico, color), text, self) if ico else QAction(text, self)
            a.triggered.connect(slot)
            a.setToolTip(tip or text)
            tb.addAction(a)
            tb.widgetForAction(a).setCursor(Qt.PointingHandCursor)
            return a

        act("Add screen", self.add_screen, "Add a screen by its IP address", "screen-add", icons.ACCENT)
        act("Edit", self.edit_screen, "Change the selected screen's name or address", "edit")
        act("Remove", self.remove_screen, "Remove the selected screen from the list (nothing on it changes)",
            "trash")
        tb.addSeparator()
        act("Refresh status", self.refresh_all, "Check every screen: online, free space, what it's playing",
            "refresh")
        self.refresh_ips_action = act(
            "Refresh IPs", self.refresh_ips,
            "Check each screen is still at its IP address. If one moved to a new IP on its network, "
            "find it there and update the address.", "radar")
        tb.addSeparator()
        act("Select all", lambda: self._set_all_checked(True), "Tick every screen", "check-all")
        act("Select none", lambda: self._set_all_checked(False), "Untick every screen", "check-none")
        self.push_checked_action = act("Push to ticked screens", self.push_checked,
                                       "Each ticked screen gets its own content list", "send", icons.WHITE)
        tb.widgetForAction(self.push_checked_action).setObjectName("accentTool")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.summary = QLabel("")
        self.summary.setObjectName("summary")
        tb.addWidget(self.summary)
        act("Settings", self.open_settings, "Tool paths, parallel updates, live view quality", "settings")

    def _build_body(self) -> None:
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["", "Name", "Address", "Status", "Now playing", "Free",
                                              "Last update", "Progress"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setWordWrap(False)
        self.table.setItemDelegate(KeepColorDelegate(self.table))
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setSectionResizeMode(COL_CHECK, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(COL_PLAYING, QHeaderView.Stretch)
        h.setMinimumSectionSize(40)
        for col, w in ((COL_NAME, 150), (COL_ADDR, 120), (COL_STATUS, 190), (COL_FREE, 65), (COL_LAST, 120),
                       (COL_PROGRESS, 100)):
            self.table.setColumnWidth(col, w)
        self.table.itemSelectionChanged.connect(self._load_panel)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.doubleClicked.connect(lambda _: self.edit_screen())

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setPlaceholderText("Every adb command for the selected screen and its result appears here.")
        log_box = QGroupBox("Log (selected screen)")
        QVBoxLayout(log_box).addWidget(self.log_view)

        # shown instead of the table while there are no screens
        empty = QWidget()
        empty.setObjectName("emptyState")
        el = QVBoxLayout(empty)
        el.addStretch(1)
        art = QLabel()
        art.setPixmap(icons.app_icon().pixmap(72, 72))
        art.setAlignment(Qt.AlignCenter)
        el.addWidget(art)
        t = QLabel("No screens yet")
        t.setObjectName("emptyTitle")
        t.setAlignment(Qt.AlignCenter)
        el.addWidget(t)
        d = QLabel("Add your first screen with its IP address, e.g. 192.168.1.20.\n"
                   "Then set it up once, add videos or images, and push.")
        d.setObjectName("emptyText")
        d.setAlignment(Qt.AlignCenter)
        el.addWidget(d)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(icon_button("Add screen", "screen-add", self.add_screen, obj="primary", color=icons.WHITE))
        row.addStretch(1)
        el.addLayout(row)
        el.addStretch(2)
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.table)
        self.table_stack.addWidget(empty)

        left = QSplitter(Qt.Vertical)
        left.addWidget(self.table_stack)
        left.addWidget(log_box)
        left.setSizes([520, 280])

        main = QSplitter(Qt.Horizontal)
        main.addWidget(left)
        main.addWidget(self._build_panel())
        main.setSizes([900, 500])
        self.setCentralWidget(main)

    def _build_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(6, 8, 8, 8)
        self.panel_title = QLabel("Select a screen")
        self.panel_title.setObjectName("panelTitle")
        lay.addWidget(self.panel_title)
        self.panel_sub = QLabel("")
        self.panel_sub.setObjectName("panelSub")
        lay.addWidget(self.panel_sub)

        # ---- content
        content = QGroupBox("Content for this screen (plays in this order, loops forever)")
        cl = QVBoxLayout(content)
        self.content_list = QListWidget()
        self.content_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.content_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.content_list.model().rowsMoved.connect(self._content_reordered)
        cl.addWidget(self.content_list)
        self.content_list.setIconSize(QSize(18, 18))
        self.content_list.setMinimumHeight(110)
        row = QHBoxLayout()
        row.addWidget(icon_button("Add files…", "file-plus", self.add_content, "Add videos or images",
                                  color=icons.ACCENT))
        row.addWidget(icon_button("Remove", "trash", self.remove_content, "Remove the selected files from the list"))
        row.addStretch(1)
        for name, step, tip in (("up", -1, "Move up"), ("down", 1, "Move down")):
            b = icon_button("", name, lambda _=False, st=step: self.move_content(st), tip)
            b.setFixedWidth(40)
            row.addWidget(b)
        cl.addLayout(row)
        self.content_total = QLabel("")
        self.content_total.setObjectName("muted")
        cl.addWidget(self.content_total)
        lay.addWidget(content, 3)

        # ---- player settings
        ps = QGroupBox("Player settings for this screen (sent with the next push)")
        f = QFormLayout(ps)
        self.rotation = QComboBox()
        for label, deg in (("0° (normal)", 0), ("90° (portrait)", 90), ("180° (upside down)", 180),
                           ("270° (portrait, other way)", 270)):
            self.rotation.addItem(label, deg)
        self.image_seconds = QSpinBox()
        self.image_seconds.setRange(1, 3600)
        self.image_seconds.setSuffix(" s")
        self.scale = QComboBox()
        for label, val in (("Fit (black bars)", "fit"), ("Fill (crop edges)", "fill"), ("Stretch", "stretch")):
            self.scale.addItem(label, val)
        self.volume = QSpinBox()
        self.volume.setRange(0, 100)
        self.volume.setSuffix(" %")
        f.addRow("Rotate picture", self.rotation)
        f.addRow("Each image shows for", self.image_seconds)
        f.addRow("Picture fit", self.scale)
        f.addRow("Volume", self.volume)
        for w in (self.rotation, self.scale):
            w.currentIndexChanged.connect(self._save_player_settings)
        for w in (self.image_seconds, self.volume):
            w.valueChanged.connect(self._save_player_settings)
        lay.addWidget(ps)

        # ---- actions
        act = QHBoxLayout()
        self.push_btn = icon_button("Push to this screen", "upload", self.push_current,
                                    "Send this content and these settings to the screen", "primary", icons.WHITE)
        self.cancel_btn = icon_button("Cancel", "x", self.cancel_current, "Stop the update; the screen keeps "
                                      "its current content", "danger", icons.DANGER)
        act.addWidget(self.push_btn, 1)
        act.addWidget(self.cancel_btn)
        lay.addLayout(act)
        self.panel_bar = QProgressBar()
        self.panel_bar.setRange(0, 100)
        self.panel_bar.setValue(0)
        self.panel_bar.setFormat("%p%")
        self.panel_bar.setMinimumHeight(20)
        lay.addWidget(self.panel_bar)
        self.panel_step = QLabel("")
        self.panel_step.setWordWrap(True)
        self.panel_step.setObjectName("muted")
        lay.addWidget(self.panel_step)

        # ---- seeing the screen
        see = QGroupBox("The screen")
        sl = QVBoxLayout(see)
        self.thumb = ClickableLabel(self.enlarge_screenshot)
        self.thumb.setMinimumHeight(150)
        self.thumb.setMaximumHeight(200)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setObjectName("thumb")
        self.thumb.setText("No screenshot yet")
        self.thumb.setToolTip("Click to enlarge.\n" + BLACK_NOTE)
        sl.addWidget(self.thumb)
        r2 = QHBoxLayout()
        r2.addWidget(icon_button("Screenshot", "camera", self.take_screenshot, "Take a picture of the screen now"))
        r2.addWidget(icon_button("Live view", "monitor", self.live_view,
                                 "Open the screen in a window you can click and type in (scrcpy)"))
        sl.addLayout(r2)
        r3 = QHBoxLayout()
        r3.addWidget(icon_button("Set up screen…", "wrench", self.setup_current,
                                 "Install the player and make it the screen's app"))
        r3.addWidget(icon_button("Restore Xiaoda…", "undo", self.restore_current, "Turn the Xiaoda apps back on",
                                 "danger", icons.DANGER))
        sl.addLayout(r3)
        lay.addWidget(see, 0)
        self.panel_widgets = [content, ps, see, self.push_btn, self.cancel_btn]
        return panel

    # ================================================================== helpers

    def adb(self):
        if self._adb is None:
            path = self.store.settings.adb_path or find_adb()
            self._adb = self.adb_factory(path) if self.adb_factory else AdbClient(path)
        return self._adb

    def current_screen(self) -> Optional[Screen]:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), COL_NAME)
        return self.store.screen_by_id(item.data(Qt.UserRole)) if item else None

    def _row_of(self, screen_id: str) -> int:
        for r in range(self.table.rowCount()):
            it = self.table.item(r, COL_NAME)
            if it and it.data(Qt.UserRole) == screen_id:
                return r
        return -1

    def _write_log_file(self, screen: Optional[Screen], line: str) -> None:
        stamp = datetime.now()
        path = self.store.logs_dir / f"{stamp:%Y-%m-%d}.log"
        who = screen.name if screen else "-"
        with self._log_lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{stamp:%H:%M:%S} [{who}] {line}\n")

    def _append_log(self, screen_id: str, line: str) -> None:
        stamped = f"{datetime.now():%H:%M:%S}  {line}"
        self.logs.setdefault(screen_id, []).append(stamped)
        if len(self.logs[screen_id]) > 5000:
            del self.logs[screen_id][:1000]
        self._write_log_file(self.store.screen_by_id(screen_id), line)
        cur = self.current_screen()
        if cur and cur.id == screen_id:
            self.log_view.appendPlainText(stamped)

    def _start(self, screen: Screen, kind: str, fn, pool: QThreadPool, track: bool = False) -> workers.Job:
        job = workers.Job(screen.id, kind, fn)
        job.signals.step.connect(self._on_step)
        job.signals.progress.connect(self._on_progress)
        job.signals.log.connect(self._on_log)
        job.signals.finished.connect(self._on_finished)
        if track:
            self.jobs[screen.id] = job
        pool.start(job)
        return job

    def _table_bar(self, row: int) -> Optional[QProgressBar]:
        w = self.table.cellWidget(row, COL_PROGRESS)
        return w.findChild(QProgressBar) if w is not None else None

    def _style_bar(self, bar: QProgressBar, sid: str) -> None:
        """Green when a job finished well, red when it failed, blue while it runs."""
        color = self.status_text.get(sid, ("", GREY))[1]
        pct = self.progress.get(sid, 0)
        state = "ok" if (color == GREEN and pct >= 100) else "error" if (color == RED and pct > 0) else ""
        if bar.property("state") != state:
            bar.setProperty("state", state)
            bar.style().unpolish(bar)
            bar.style().polish(bar)

    def _update_summary(self) -> None:
        total = len(self.store.screens)
        texts = [self.status_text.get(s.id, ("", GREY))[0] for s in self.store.screens]
        online = sum(t.startswith("● Online") for t in texts)
        offline = sum(t.startswith("● Offline") for t in texts)
        parts = [f"{total} screen{'s' if total != 1 else ''}"]
        if online:
            parts.append(f"<span style='color:#15803d'>● {online} online</span>")
        if offline:
            parts.append(f"<span style='color:#dc2626'>● {offline} offline</span>")
        self.summary.setText("  ·  ".join(parts))

    def _busy(self, screen: Screen) -> bool:
        return screen.id in self.jobs

    def _set_status(self, screen_id: str, text: str, color: QColor) -> None:
        self.status_text[screen_id] = (text, color)
        cur = self.current_screen()
        if cur and cur.id == screen_id:
            self.panel_step.setText(text)
            self._style_bar(self.panel_bar, screen_id)
        r0 = self._row_of(screen_id)
        bar = self._table_bar(r0) if r0 >= 0 else None
        if bar is not None:
            self._style_bar(bar, screen_id)
        self._update_summary()
        r = self._row_of(screen_id)
        if r >= 0:
            it = self.table.item(r, COL_STATUS)
            it.setText(text)
            it.setForeground(QBrush(color))
            it.setToolTip(text)

    # ================================================================== table

    def refresh_table(self) -> None:
        self.table.blockSignals(True)
        sel = self.current_screen()
        self.table.setRowCount(0)
        for s in self.store.screens:
            r = self.table.rowCount()
            self.table.insertRow(r)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            chk.setCheckState(Qt.Checked if s.selected else Qt.Unchecked)
            self.table.setItem(r, COL_CHECK, chk)
            name = QTableWidgetItem(s.name)
            name.setData(Qt.UserRole, s.id)
            f = name.font()
            f.setBold(True)
            name.setFont(f)
            self.table.setItem(r, COL_NAME, name)
            self.table.setItem(r, COL_ADDR, QTableWidgetItem(s.address))
            text, color = self.status_text.get(s.id, ("not checked yet", GREY))
            st = QTableWidgetItem(text)
            st.setForeground(QBrush(color))
            self.table.setItem(r, COL_STATUS, st)
            self.table.setItem(r, COL_PLAYING, QTableWidgetItem(s.now_playing))
            self.table.setItem(r, COL_FREE, QTableWidgetItem(""))
            self.table.setItem(r, COL_LAST, self._last_item(s))
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(self.progress.get(s.id, 0))
            bar.setTextVisible(True)
            holder = QWidget()
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(6, 9, 6, 9)
            hl.addWidget(bar)
            self.table.setCellWidget(r, COL_PROGRESS, holder)
            self._style_bar(bar, s.id)
        self.table.blockSignals(False)
        self.table_stack.setCurrentIndex(0 if self.store.screens else 1)
        self._update_summary()
        if sel:
            r = self._row_of(sel.id)
            if r >= 0:
                self.table.selectRow(r)

    def _last_item(self, s: Screen) -> QTableWidgetItem:
        icon = {"ok": "✔ ", "unconfirmed": "⚠ "}.get(s.last_result.split(":")[0], "✖ " if s.last_result else "")
        when = s.last_update.replace("T", " ")[:16]
        it = QTableWidgetItem(f"{icon}{when}" if when else "")
        it.setToolTip(s.last_result)
        return it

    @Slot(QTableWidgetItem)
    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != COL_CHECK:
            return
        name = self.table.item(item.row(), COL_NAME)
        s = self.store.screen_by_id(name.data(Qt.UserRole)) if name else None
        if s:
            s.selected = item.checkState() == Qt.Checked
            self.store.save_screens()

    def _set_all_checked(self, on: bool) -> None:
        for s in self.store.screens:
            s.selected = on
        self.store.save_screens()
        self.refresh_table()

    # ================================================================== screens

    def add_screen(self) -> None:
        dlg = ScreenDialog(self, existing_addresses={s.address for s in self.store.screens})
        if dlg.exec():
            name, addr, rot = dlg.values()
            s = Screen(name=name, address=addr, live_rotation=rot)
            self.store.screens.append(s)
            self.store.save_screens()
            self.refresh_table()
            self.table.selectRow(self._row_of(s.id))
            self.refresh_one(s)

    def edit_screen(self) -> None:
        s = self.current_screen()
        if not s:
            return
        dlg = ScreenDialog(self, s, {x.address for x in self.store.screens if x.id != s.id})
        if dlg.exec():
            old = s.address
            s.name, s.address, s.live_rotation = dlg.values()
            if s.address != old and s.device_id and QMessageBox.question(
                    self, "Same screen?",
                    f"Is {s.address} still the same physical screen as before?\n\n"
                    f"Yes: keep its saved ID, so a wrong address is caught before any push.\n"
                    f"No (a replacement screen): forget the old ID; the new one is read on the next "
                    f"status check.") != QMessageBox.Yes:
                s.device_id, s.macs = "", []
            self.store.save_screens()
            self.refresh_table()
            self._load_panel()

    def remove_screen(self) -> None:
        s = self.current_screen()
        if not s:
            return
        if self._busy(s):
            QMessageBox.information(self, "Busy", f"{s.name} is being updated. Wait or cancel first.")
            return
        if QMessageBox.question(self, "Remove screen",
                                f"Remove {s.name} ({s.address}) from the list?\nNothing on the screen is changed."
                                ) == QMessageBox.Yes:
            self.store.screens.remove(s)
            self.store.save_screens()
            self.refresh_table()
            self._load_panel()

    # ================================================================== panel

    def _load_panel(self) -> None:
        s = self.current_screen()
        self._loading_panel = True
        for w in self.panel_widgets:
            w.setEnabled(s is not None)
        if not s:
            self.panel_title.setText("Select a screen")
            self.panel_sub.setText("Pick a screen on the left to see and change its content.")
            self.content_list.clear()
            self.log_view.clear()
            self._loading_panel = False
            return
        self.panel_title.setText(s.name)
        self.panel_sub.setText(s.address)
        self._fill_content_list(s)
        self.rotation.setCurrentIndex(max(0, self.rotation.findData(s.player_rotation)))
        self.image_seconds.setValue(s.image_seconds)
        self.scale.setCurrentIndex(max(0, self.scale.findData(s.scale)))
        self.volume.setValue(s.volume)
        self.log_view.setPlainText("\n".join(self.logs.get(s.id, [])))
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())
        self._show_thumb(s)
        self.panel_bar.setValue(self.progress.get(s.id, 0))
        self._style_bar(self.panel_bar, s.id)
        self.panel_step.setText(self.status_text.get(s.id, ("", GREY))[0])
        self._update_buttons()
        self._loading_panel = False

    def _update_buttons(self) -> None:
        s = self.current_screen()
        busy = bool(s and self._busy(s))
        self.push_btn.setEnabled(bool(s) and not busy)
        self.cancel_btn.setEnabled(busy)

    def _fill_content_list(self, s: Screen) -> None:
        self.content_list.blockSignals(True)
        self.content_list.clear()
        total = 0
        for p in s.content:
            path = Path(p)
            exists = path.is_file()
            size = path.stat().st_size if exists else 0
            total += size
            warn = self.probe.get(p, [])
            label = f"{path.name}   —   {human_mb(size)}" if exists else f"{path.name}   —   MISSING on this PC"
            if warn:
                label = "⚠ " + label
            it = QListWidgetItem(label)
            it.setIcon(icon("video" if path.suffix.lower() in VIDEO_EXT else "image",
                            icons.ACCENT if exists else icons.DANGER))
            it.setData(Qt.UserRole, p)
            it.setToolTip(p + ("\n⚠ " + "\n⚠ ".join(warn) if warn else ""))
            if not exists:
                it.setForeground(QBrush(RED))
            elif warn:
                it.setForeground(QBrush(AMBER))
            self.content_list.addItem(it)
        self.content_list.blockSignals(False)
        n = len(s.content)
        self.content_total.setText(f"{n} file(s), {human_mb(total)}" if n else
                                   "No content yet. Add videos or images.")

    def _content_paths(self) -> list[str]:
        return [self.content_list.item(i).data(Qt.UserRole) for i in range(self.content_list.count())]

    def _content_reordered(self, *args) -> None:
        s = self.current_screen()
        if s:
            s.content = self._content_paths()
            self.store.save_screens()

    def add_content(self) -> None:
        s = self.current_screen()
        if not s:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Add videos or images", "", MEDIA_FILTER)
        if not paths:
            return
        s.content.extend(paths)
        self.store.save_screens()
        self._fill_content_list(s)
        ffprobe = self.store.settings.ffprobe_path or find_ffprobe()
        if ffprobe:
            for p in paths:
                self._start(s, "probe:" + p, workers.probe_job(ffprobe, p), self.misc_pool)

    def remove_content(self) -> None:
        s = self.current_screen()
        if not s:
            return
        rows = sorted({self.content_list.row(i) for i in self.content_list.selectedItems()}, reverse=True)
        for r in rows:
            del s.content[r]
        self.store.save_screens()
        self._fill_content_list(s)

    def move_content(self, delta: int) -> None:
        s = self.current_screen()
        row = self.content_list.currentRow()
        if not s or row < 0:
            return
        new = row + delta
        if 0 <= new < len(s.content):
            s.content[row], s.content[new] = s.content[new], s.content[row]
            self.store.save_screens()
            self._fill_content_list(s)
            self.content_list.setCurrentRow(new)

    def _save_player_settings(self) -> None:
        if self._loading_panel:
            return
        s = self.current_screen()
        if not s:
            return
        s.player_rotation = self.rotation.currentData()
        s.image_seconds = self.image_seconds.value()
        s.scale = self.scale.currentData()
        s.volume = self.volume.value()
        self.store.save_screens()

    # ================================================================== pushing

    def _confirm_push(self, screens: list[Screen]) -> bool:
        lines = []
        for s in screens:
            names = ", ".join(Path(p).name for p in s.content)
            lines.append(f"• {s.name}: {names}")
        text = ("Replace what these screens show?\n\n" + "\n".join(lines) +
                "\n\nAnything else on these screens' player is removed. The current content keeps playing "
                "until the new files have arrived and been checked.")
        return QMessageBox.question(self, "Push content", text) == QMessageBox.Yes

    def push_current(self) -> None:
        s = self.current_screen()
        if not s:
            return
        if not s.content:
            QMessageBox.information(self, "No content", "Add at least one video or image for this screen first.")
            return
        if self._confirm_push([s]):
            self._batch, self._batch_size = [], 1
            self._start_push(s)

    def push_checked(self) -> None:
        ticked = [s for s in self.store.screens if s.selected]
        if not ticked:
            QMessageBox.information(self, "Nothing ticked", "Tick the screens to update in the first column.")
            return
        ready = [s for s in ticked if s.content and not self._busy(s)]
        skipped = [s.name for s in ticked if s not in ready]
        if not ready:
            QMessageBox.information(self, "Nothing to push", "None of the ticked screens has content to push "
                                    "(or they are busy).")
            return
        if skipped:
            QMessageBox.information(self, "Skipping", "Skipped (no content or busy): " + ", ".join(skipped))
        if self._confirm_push(ready):
            self._batch, self._batch_size = [], len(ready)
            for s in ready:
                self._start_push(s)

    def _start_push(self, s: Screen) -> None:
        self.logs[s.id] = []
        if self.current_screen() and self.current_screen().id == s.id:
            self.log_view.clear()
        self._set_status(s.id, "Queued", GREY)
        self._on_progress(s.id, 0)
        self.push_pool.setMaxThreadCount(max(1, self.store.settings.max_parallel))
        self._start(s, "push", workers.push_job(self.adb(), s, self.store.settings), self.push_pool, track=True)
        self._update_buttons()

    def cancel_current(self) -> None:
        s = self.current_screen()
        job = self.jobs.get(s.id) if s else None
        if job:
            job.cancel.set()
            self._set_status(s.id, "Cancelling…", AMBER)

    # ================================================================== status / screenshots / live

    def refresh_all(self) -> None:
        for s in self.store.screens:
            if not self._busy(s):
                self.refresh_one(s)

    def refresh_one(self, s: Screen) -> None:
        self._set_status(s.id, "Checking…", GREY)
        try:
            adb = self.adb()
        except AdbError as e:
            self._set_status(s.id, str(e), RED)
            return
        self._start(s, "status", workers.status_job(adb, s), self.misc_pool)

    def refresh_ips(self) -> None:
        if self._ip_pending:
            return
        try:
            adb = self.adb()
        except AdbError as e:
            QMessageBox.warning(self, "Refresh IPs", str(e))
            return
        todo = [s for s in self.store.screens if s.is_network and not self._busy(s)]
        if not todo:
            QMessageBox.information(self, "Refresh IPs", "No network screens to check (or they are busy).")
            return
        self._ip_results = []
        self.refresh_ips_action.setEnabled(False)
        for s in todo:
            keep = {x.serial for x in self.store.screens if x.id != s.id}
            self._ip_pending.add(s.id)
            self._set_status(s.id, "Checking IP…", GREY)
            self._start(s, "findip", workers.find_ip_job(adb, s, keep), self.misc_pool)

    def _ip_done(self, s: Screen, res: object) -> None:
        self._ip_pending.discard(s.id)
        if not isinstance(res, discovery.FindResult):
            res = discovery.FindResult("not_found", s.address, f"Error: {res}")
        self._append_log(s.id, res.message)
        if res.identity is not None and res.identity.known and (res.status == "moved" or not s.identity().known):
            s.device_id, s.macs = res.identity.android_id, list(res.identity.macs)
        if res.status == "moved":
            old = s.address
            s.address = res.address
            clash = [x.name for x in self.store.screens if x.id != s.id and x.serial == s.serial]
            if clash:
                self._append_log(s.id, f"Note: {', '.join(clash)} also has the address {s.address} saved; "
                                       f"its IP must have changed too — it's checked in this same run.")
            self.store.save_screens()
            self.refresh_table()
            self._append_log(s.id, f"Address updated: {old} → {s.address}")
            self.refresh_one(s)
        elif res.status == "same":
            self.store.save_screens()
            self.refresh_one(s)
        else:
            self._set_status(s.id, f"● {res.message}", RED)
        self._ip_results.append((s.name, res))
        if not self._ip_pending:
            self.refresh_ips_action.setEnabled(True)
            self._ip_summary()

    def _ip_summary(self) -> None:
        moved = [f"• {n}: {r.message}" for n, r in self._ip_results if r.status == "moved"]
        bad = [f"• {n}: {r.message}" for n, r in self._ip_results if r.status in ("not_found", "no_id")]
        same = [n for n, r in self._ip_results if r.status == "same"]
        parts = []
        if moved:
            parts.append("IP changed and updated:\n" + "\n".join(moved))
        if bad:
            parts.append("Could not find:\n" + "\n".join(bad))
        if same:
            parts.append("Same IP, no change: " + ", ".join(same))
        QMessageBox.information(self, "Refresh IPs", "\n\n".join(parts) or "Nothing checked.")

    def take_screenshot(self) -> None:
        s = self.current_screen()
        if s:
            self.thumb.setText("Taking screenshot…")
            self._start(s, "screenshot", workers.screenshot_job(self.adb(), s), self.misc_pool)

    def _show_thumb(self, s: Screen) -> None:
        data = self.screenshots.get(s.id)
        if not data:
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText("No screenshot yet. Click Screenshot.")
            return
        pix = QPixmap()
        pix.loadFromData(data, "PNG")
        self.thumb.setPixmap(pix.scaled(self.thumb.width(), self.thumb.height(), Qt.KeepAspectRatio,
                                        Qt.SmoothTransformation))

    def enlarge_screenshot(self) -> None:
        s = self.current_screen()
        if s and s.id in self.screenshots:
            ScreenshotViewer(self.screenshots[s.id], s.name, self).exec()

    def live_view(self) -> None:
        s = self.current_screen()
        if not s:
            return
        scrcpy = self.store.settings.scrcpy_path or find_scrcpy()
        if not scrcpy:
            QMessageBox.information(self, "Live view", "scrcpy was not found. Install it, or set its path in "
                                    "Settings.")
            return
        adb_path = self.store.settings.adb_path or find_adb()
        self._append_log(s.id, "Opening live view…")
        self._start(s, "live", workers.live_view_job(self.adb(), s, self.store.settings, scrcpy, adb_path,
                                                     self.store.logs_dir), self.misc_pool)

    # ================================================================== setup / restore

    def setup_current(self) -> None:
        s = self.current_screen()
        if not s or self._busy(s):
            return
        apk = self.store.settings.player_apk_path or find_player_apk()
        if not apk:
            QMessageBox.warning(self, "Player app missing", "SignagePlayer.apk was not found. Set its path in "
                                "Settings.")
            return
        pkgs = ", ".join(self.store.settings.xiaoda_package_list()) or "(none)"
        msg = (f"Set up {s.name} ({s.address}) to run the Signage Player?\n\n"
               f"• Install (or update) the player app\n• Make it the screen's home app, so it starts at boot\n"
               f"• Turn off: {pkgs}\n  (not uninstalled; 'Restore Xiaoda' turns them back on)\n"
               f"• Apply this screen's player settings\n\n"
               f"After this the screen shows only what you push from here.")
        if QMessageBox.question(self, "Set up screen", msg) != QMessageBox.Yes:
            return
        self.logs[s.id] = []
        self._set_status(s.id, "Setting up…", GREY)
        self._start(s, "setup", workers.setup_job(self.adb(), s, self.store.settings, apk), self.push_pool,
                    track=True)
        self._update_buttons()

    def restore_current(self) -> None:
        s = self.current_screen()
        if not s or self._busy(s):
            return
        msg = (f"Turn the Xiaoda apps back on for {s.name}?\n\nThe Signage Player is stopped but stays "
               f"installed, with its content. Xiaoda will only show content if its subscription is active.")
        if QMessageBox.question(self, "Restore Xiaoda", msg) != QMessageBox.Yes:
            return
        self._set_status(s.id, "Restoring Xiaoda…", GREY)
        self._start(s, "restore", workers.restore_job(self.adb(), s, self.store.settings), self.push_pool,
                    track=True)
        self._update_buttons()

    # ================================================================== settings

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.store.settings, self)
        if dlg.exec():
            dlg.apply_to(self.store.settings)
            self.store.save_settings()
            self._adb = None   # pick up a new adb path
            self.push_pool.setMaxThreadCount(max(1, self.store.settings.max_parallel))

    # ================================================================== job signals

    @Slot(str, str)
    def _on_step(self, sid: str, text: str) -> None:
        self._set_status(sid, text, GREY)

    @Slot(str, int)
    def _on_progress(self, sid: str, pct: int) -> None:
        self.progress[sid] = pct
        cur = self.current_screen()
        if cur and cur.id == sid:
            self.panel_bar.setValue(pct)
            self._style_bar(self.panel_bar, sid)
        r = self._row_of(sid)
        if r >= 0:
            bar = self._table_bar(r)
            if bar is not None:
                bar.setValue(pct)
                self._style_bar(bar, sid)

    @Slot(str, str)
    def _on_log(self, sid: str, line: str) -> None:
        self._append_log(sid, line)

    @Slot(str, str, object)
    def _on_finished(self, sid: str, kind: str, result: object) -> None:
        s = self.store.screen_by_id(sid)
        if kind in ("push", "setup", "restore"):
            self.jobs.pop(sid, None)
            self._update_buttons()
        if s is None and kind == "findip":   # screen removed while it was being looked for
            self._ip_pending.discard(sid)
            if not self._ip_pending:
                self.refresh_ips_action.setEnabled(True)
        if s is None:
            return
        if kind == "push":
            self._push_done(s, result)
        elif kind == "status":
            self._status_done(s, result)
        elif kind == "findip":
            self._ip_done(s, result)
        elif kind == "screenshot":
            if isinstance(result, (bytes, bytearray)):
                self.screenshots[sid] = bytes(result)
            else:
                self._append_log(sid, f"Screenshot: {result}")
            cur = self.current_screen()
            if cur and cur.id == sid:
                self._show_thumb(s)
        elif kind in ("setup", "restore"):
            ok = getattr(result, "ok", False)
            msg = getattr(result, "message", str(result))
            self._append_log(sid, msg)
            self._set_status(sid, ("✔ " if ok else "✖ ") + msg, GREEN if ok else RED)
            (QMessageBox.information if ok else QMessageBox.warning)(self, s.name, msg)
            self.refresh_one(s)
        elif kind == "live":
            if getattr(result, "error", ""):
                self._append_log(sid, result.error)
                QMessageBox.warning(self, "Live view", result.error)
            else:
                self.live[sid] = result
                self._append_log(sid, "Live view opened.")
        elif kind.startswith("probe:"):
            path = kind[len("probe:"):]
            self.probe[path] = result if isinstance(result, list) else []
            cur = self.current_screen()
            if cur and cur.id == sid:
                self._fill_content_list(s)

    def _push_done(self, s: Screen, result: object) -> None:
        if not isinstance(result, PipelineResult):
            result = PipelineResult(Outcome.FAILED, str(result))
        s.last_update = result.finished_at or datetime.now().isoformat(timespec="seconds")
        s.last_result = result.outcome.value + ": " + result.message
        self.store.save_screens()
        color = {Outcome.OK: GREEN, Outcome.UNCONFIRMED: AMBER}.get(result.outcome, RED)
        icon = {Outcome.OK: "✔", Outcome.UNCONFIRMED: "⚠"}.get(result.outcome, "✖")
        self._set_status(s.id, f"{icon} {result.message}", color)
        r = self._row_of(s.id)
        if r >= 0:
            self.table.setItem(r, COL_LAST, self._last_item(s))
        if result.screenshot:
            self.screenshots[s.id] = result.screenshot
            cur = self.current_screen()
            if cur and cur.id == s.id:
                self._show_thumb(s)
        self._batch.append((s.name, result))
        if len(self._batch) >= self._batch_size:
            self._show_summary()
        self.refresh_one(s)

    def _show_summary(self) -> None:
        if not self._batch:
            return
        lines = []
        for name, r in self._batch:
            icon = {Outcome.OK: "✔", Outcome.UNCONFIRMED: "⚠"}.get(r.outcome, "✖")
            lines.append(f"{icon} {name}: {r.message}")
        ok = all(r.outcome is Outcome.OK for _, r in self._batch)
        self._batch, self._batch_size = [], 0
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Push finished", "\n\n".join(lines))

    def _status_done(self, s: Screen, info: object) -> None:
        r = self._row_of(s.id)
        if not isinstance(info, workers.StatusInfo):
            self._set_status(s.id, f"Error: {info}", RED)
            return
        if not info.online:
            self._set_status(s.id, f"● Offline — {info.message}", RED)
            return
        ident = info.identity
        if ident is not None and ident.known:
            if not s.identity().known:
                s.device_id, s.macs = ident.android_id, list(ident.macs)
                self._append_log(s.id, f"Saved this screen's ID ({ident.android_id}) to recognise it if its "
                                       f"IP changes.")
            elif not s.identity().matches(ident.android_id, ident.macs):
                self._set_status(s.id, "● A different screen is at this IP — click Refresh IPs", RED)
                self._append_log(s.id, f"Expected ID {s.device_id}, but {s.address} answers with "
                                       f"{ident.android_id}. Pushing to it is blocked.")
                self.store.save_screens()
                return
        if r >= 0 and info.free_mb is not None:
            self.table.item(r, COL_FREE).setText(f"{info.free_mb / 1024:.1f} GB")
        if not info.player_installed:
            self._set_status(s.id, "● Online — player not set up", AMBER)
            s.now_playing = ""
        else:
            st = info.player or {}
            state = st.get("state", "no status")
            cur = (st.get("current") or {}).get("name", "")
            s.now_playing = _NUM_PREFIX.sub("", cur) if cur else ""
            n = len(st.get("playlist") or [])
            color = GREEN if state == "playing" else AMBER
            extra = f" ({n} file{'s' if n != 1 else ''})" if n else ""
            self._set_status(s.id, f"● Online — {state}{extra}", color)
        if r >= 0:
            self.table.item(r, COL_PLAYING).setText(s.now_playing)
        self.store.save_screens()

    # ================================================================== closing

    def closeEvent(self, ev):  # noqa: N802
        if self.jobs:
            if QMessageBox.question(self, "Updates running",
                                    "Some screens are still being updated. Cancel them and quit?\n"
                                    "(Screens are never left half-updated: unfinished uploads are discarded.)"
                                    ) != QMessageBox.Yes:
                ev.ignore()
                return
            for job in self.jobs.values():
                job.cancel.set()
            self.push_pool.waitForDone(15000)
        self.misc_pool.waitForDone(3000)
        self._drop_connections()
        ev.accept()

    def _drop_connections(self) -> None:
        """Leave no link to any screen: close live views, disconnect all, stop the adb server."""
        for handle in list(self.live.values()):
            proc = getattr(handle, "process", None)
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self.live.clear()
        try:
            adb = self.adb()
            adb.disconnect_all(timeout=5)
            adb.kill_server(timeout=5)
        except Exception:
            pass
