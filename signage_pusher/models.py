"""Screens, settings, and their JSON storage in the user's config folder."""

from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Optional

from platformdirs import user_config_dir, user_documents_dir

from .device_ops import serial_for, is_network_address

APP_NAME = "SignagePusher"

DEFAULT_TARGET_FOLDER = "/sdcard/yunbiao/row1_col1/"
DEFAULT_STAGING = "/sdcard/yunbiao/_incoming.tmp"
DEFAULT_PACKAGE = "tv.yunbiao.yblauncher"


@dataclass
class Screen:
    name: str
    address: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    selected: bool = True
    last_update: str = ""        # ISO timestamp of last successful/attempted push
    last_result: str = ""        # e.g. "ok", "unconfirmed", "failed: reason"
    last_file: str = ""
    live_rotation: int = 0       # clockwise degrees for the live view window (0/90/180/270)
    # Our Signage Player
    content: list = field(default_factory=list)   # local file paths to show, in order
    player_rotation: int = 0     # clockwise degrees the player turns the picture (portrait mounting)
    image_seconds: int = 10
    scale: str = "fit"           # fit | fill | stretch
    volume: int = 100
    now_playing: str = ""        # from the last status check
    # Who the screen is, so it can be found again if its IP changes (read from the device)
    device_id: str = ""          # Android ID
    macs: list = field(default_factory=list)

    def identity(self):
        from .discovery import Identity
        return Identity(self.device_id, list(self.macs))

    @property
    def serial(self) -> str:
        return serial_for(self.address)

    @property
    def is_network(self) -> bool:
        return is_network_address(self.address)


@dataclass
class Settings:
    adb_path: str = ""
    ffprobe_path: str = ""
    scrcpy_path: str = ""
    target_folder: str = DEFAULT_TARGET_FOLDER
    staging_path: str = DEFAULT_STAGING
    filename_mode: str = "original"   # "original" | "fixed"
    fixed_filename_stem: str = "video"
    restart_method: str = "reboot"    # "reboot" | "app"
    package_name: str = DEFAULT_PACKAGE
    backup_enabled: bool = False
    backup_folder: str = ""
    max_parallel: int = 3
    playback_timeout: int = 90
    reboot_timeout: int = 180
    live_view_only: bool = False      # mirror without control
    live_max_size: int = 1280
    live_bit_rate: str = "4M"
    live_always_on_top: bool = False
    player_apk_path: str = ""         # blank = SignagePlayer.apk next to the app
    xiaoda_packages: str = "com.ideafactory.client, tv.yunbiao.yblauncher"

    def xiaoda_package_list(self) -> tuple:
        return tuple(p.strip() for p in self.xiaoda_packages.replace(";", ",").split(",") if p.strip())

    def effective_backup_folder(self) -> str:
        return self.backup_folder or str(Path(user_documents_dir()) / APP_NAME / "backups")


def _from_dict(cls, data: dict):
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in known})


class Store:
    """Loads and saves screens.json / settings.json. Thread-safe for saves."""

    def __init__(self, config_dir: Optional[Path] = None):
        self.dir = Path(config_dir) if config_dir else Path(user_config_dir(APP_NAME, appauthor=False))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.screens: list[Screen] = self._load_screens()
        self.settings: Settings = self._load_settings()

    @property
    def screens_file(self) -> Path:
        return self.dir / "screens.json"

    @property
    def settings_file(self) -> Path:
        return self.dir / "settings.json"

    @property
    def logs_dir(self) -> Path:
        return self.dir / "logs"

    def _read_json(self, path: Path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            # Keep the broken file for inspection rather than overwriting it silently.
            try:
                path.replace(path.with_suffix(path.suffix + ".broken"))
            except OSError:
                pass
            return default

    def _write_json(self, path: Path, data) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def _load_screens(self) -> list[Screen]:
        data = self._read_json(self.screens_file, [])
        return [_from_dict(Screen, d) for d in data if isinstance(d, dict) and d.get("address")]

    def _load_settings(self) -> Settings:
        data = self._read_json(self.settings_file, {})
        return _from_dict(Settings, data) if isinstance(data, dict) else Settings()

    def save_screens(self) -> None:
        with self._lock:
            self._write_json(self.screens_file, [asdict(s) for s in self.screens])

    def save_settings(self) -> None:
        with self._lock:
            self._write_json(self.settings_file, asdict(self.settings))

    def screen_by_id(self, screen_id: str) -> Optional[Screen]:
        return next((s for s in self.screens if s.id == screen_id), None)
