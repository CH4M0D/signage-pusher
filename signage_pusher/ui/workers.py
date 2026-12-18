"""Background jobs for the UI. Every device operation runs here, never on the UI thread."""

from __future__ import annotations

import hashlib
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QRunnable, Signal

from .. import device_ops as ops
from .. import discovery
from ..device_setup import player_status, restore_xiaoda, setup_screen
from ..models import Screen, Settings
from ..pipeline import Callbacks, Outcome, PipelineResult, take_screenshot
from ..player_pipeline import (PLAYER_PKG, ContentItem, PlayerContentPipeline, PlayerOptions,
                               assign_device_names)


class JobSignals(QObject):
    step = Signal(str, str)              # screen id, text
    progress = Signal(str, int)          # screen id, 0-100
    log = Signal(str, str)               # screen id, line
    finished = Signal(str, str, object)  # screen id, job kind, result object


class Job(QRunnable):
    """Runs ``fn(job)`` in the thread pool; the result goes out through ``signals.finished``."""

    def __init__(self, screen_id: str, kind: str, fn: Callable[["Job"], object]):
        super().__init__()
        self.screen_id = screen_id
        self.kind = kind
        self.fn = fn
        self.signals = JobSignals()
        self.cancel = threading.Event()
        self.setAutoDelete(True)

    def log(self, line: str) -> None:
        self.signals.log.emit(self.screen_id, line)

    def step(self, text: str) -> None:
        self.signals.step.emit(self.screen_id, text)

    def progress(self, pct: int) -> None:
        self.signals.progress.emit(self.screen_id, pct)

    def callbacks(self) -> Callbacks:
        return Callbacks(step=self.step, progress=self.progress, log=self.log)

    def run(self) -> None:
        try:
            result = self.fn(self)
        except Exception as e:  # report, never crash the app
            self.log(traceback.format_exc())
            result = RuntimeError(f"Unexpected error: {e}")
        self.signals.finished.emit(self.screen_id, self.kind, result)


# ------------------------------------------------------------------ MD5 cache

_md5_cache: dict[tuple, str] = {}
_md5_lock = threading.Lock()


def file_md5(path: str, cancel: Optional[threading.Event] = None) -> str:
    p = Path(path)
    st = p.stat()
    key = (str(p.resolve()), st.st_size, st.st_mtime_ns)
    with _md5_lock:
        if key in _md5_cache:
            return _md5_cache[key]
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            if cancel is not None and cancel.is_set():
                raise InterruptedError("cancelled")
            h.update(chunk)
    digest = h.hexdigest()
    with _md5_lock:
        _md5_cache[key] = digest
    return digest


# ------------------------------------------------------------------ jobs

def push_job(adb, screen: Screen, settings: Settings) -> Callable[[Job], PipelineResult]:
    paths = list(screen.content)
    opts = PlayerOptions(screen.player_rotation, screen.image_seconds, screen.scale, screen.volume)
    name, address = screen.name, screen.address
    saved = screen.identity()

    def fn(job: Job) -> PipelineResult:
        missing = [p for p in paths if not Path(p).is_file()]
        if missing:
            return PipelineResult(Outcome.FAILED, "File(s) not found on this PC: "
                                  + ", ".join(Path(m).name for m in missing))
        job.step("Checking files")
        items = []
        for p in paths:
            items.append(ContentItem(p, file_md5(p, job.cancel), Path(p).stat().st_size))
        assign_device_names(items)
        if saved.known and ops.is_network_address(address):
            serial = ops.serial_for(address)
            if ops.parse_connect(adb.connect(serial, timeout=10).output)[0]:
                ident = discovery.read_identity(adb, serial)
                if ident.known and not saved.matches(ident.android_id, ident.macs):
                    job.log(f"Identity check: expected ID {saved.android_id}, found {ident.android_id}")
                    return PipelineResult(Outcome.FAILED,
                                          f"A different screen answers at {address}; nothing was sent. "
                                          f"Its IP has probably changed: click Refresh IPs.")
        pipe = PlayerContentPipeline(adb, name, address, items, settings, opts, job.callbacks(), cancel=job.cancel)
        return pipe.run()

    return fn


@dataclass
class StatusInfo:
    online: bool
    message: str = ""
    free_mb: Optional[int] = None
    player_installed: bool = False
    player: Optional[dict] = None
    home: str = ""
    identity: Optional[discovery.Identity] = None


def status_job(adb, screen: Screen) -> Callable[[Job], StatusInfo]:
    address = screen.address

    def fn(job: Job) -> StatusInfo:
        serial = ops.serial_for(address)
        job.log(f"Status check: {serial}")
        if ops.is_network_address(address):
            res = adb.connect(serial, timeout=10)
            ok, text = ops.parse_connect(res.output)
            job.log(f"$ adb connect {serial}\n  {res.summary()}")
            if not ok:
                return StatusInfo(False, text)
        res = adb.get_state(serial)
        state = res.stdout.strip()
        if state != "device":
            job.log(f"$ adb -s {serial} get-state\n  {res.summary()}")
            return StatusInfo(False, state or res.output.strip() or "offline")
        free = ops.parse_df_available(adb.shell(serial, "df -k /sdcard", timeout=15).stdout)
        installed = "package:" in adb.shell(serial, f"pm path {PLAYER_PKG}", timeout=15).stdout
        st = player_status(adb, address) if installed else None
        ident = discovery.read_identity(adb, serial)
        return StatusInfo(True, "online", free // (1024 * 1024) if free is not None else None, installed, st,
                          identity=ident)

    return fn


def find_ip_job(adb, screen: Screen, keep_serials: set) -> Callable[[Job], discovery.FindResult]:
    address, saved = screen.address, screen.identity()
    probe = getattr(adb, "port_open", discovery.tcp_open)   # the fake adb supplies its own

    def fn(job: Job) -> discovery.FindResult:
        job.log("Refresh IP")
        return discovery.find_screen(adb, address, saved, log=job.log, probe=probe,
                                     keep=lambda serial: serial in keep_serials)

    return fn


def screenshot_job(adb, screen: Screen) -> Callable[[Job], object]:
    address = screen.address

    def fn(job: Job):
        serial = ops.serial_for(address)
        if ops.is_network_address(address):
            adb.connect(serial, timeout=10)
        data, err = take_screenshot(adb, serial)
        return data if data else RuntimeError(err or "Screenshot failed")

    return fn


def setup_job(adb, screen: Screen, settings: Settings, apk: str) -> Callable[[Job], object]:
    opts = PlayerOptions(screen.player_rotation, screen.image_seconds, screen.scale, screen.volume)
    address = screen.address
    pkgs = settings.xiaoda_package_list()

    def fn(job: Job):
        job.step("Setting up")
        return setup_screen(adb, address, apk, opts, pkgs, log=job.log)

    return fn


def restore_job(adb, screen: Screen, settings: Settings) -> Callable[[Job], object]:
    address = screen.address
    pkgs = settings.xiaoda_package_list()

    def fn(job: Job):
        job.step("Restoring Xiaoda")
        return restore_xiaoda(adb, address, pkgs, log=job.log)

    return fn


def live_view_job(adb, screen: Screen, settings: Settings, scrcpy: str, adb_path: str, log_dir: Path):
    from ..live_view import LiveViewOptions, launch
    opts = LiveViewOptions(screen.live_rotation, settings.live_view_only, settings.live_max_size,
                           settings.live_bit_rate, settings.live_always_on_top)
    address, title = screen.address, f"{screen.name} — live view"

    def fn(job: Job):
        return launch(adb, scrcpy, adb_path, address, title, opts, log_dir)

    return fn


def probe_job(ffprobe: str, path: str) -> Callable[[Job], object]:
    def fn(job: Job):
        return probe_media(ffprobe, path)
    return fn


def probe_media(ffprobe: str, path: str) -> list[str]:
    """Warnings about a video the screens may struggle with. Empty list = fine or not checkable."""
    import json
    import subprocess
    import sys
    if not ffprobe or not path.lower().endswith((".mp4", ".m4v", ".mkv", ".mov", ".avi", ".ts", ".webm",
                                                  ".3gp", ".mpg", ".mpeg", ".wmv", ".flv")):
        return []
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=codec_name,width,height", "-of", "json", path],
                             capture_output=True, timeout=30,
                             creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        streams = json.loads(out.stdout or b"{}").get("streams") or []
    except Exception:
        return []
    if not streams:
        return ["no video stream found"]
    s = streams[0]
    warn = []
    codec = s.get("codec_name", "")
    if codec not in ("h264", "hevc"):
        warn.append(f"codec {codec} (H.264 is safest)")
    w, h = int(s.get("width") or 0), int(s.get("height") or 0)
    if max(w, h) > 1920 or min(w, h) > 1080:
        warn.append(f"{w}x{h} is larger than the screens (1920x1080)")
    return warn
