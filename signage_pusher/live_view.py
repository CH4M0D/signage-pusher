"""Live view / remote control of a screen through scrcpy.

scrcpy mirrors the screen into a window on the PC. Mouse clicks become taps,
drags become swipes, the keyboard types, and right-click is Back. Nothing is
installed on the screen: scrcpy copies a small helper to /data/local/tmp while
it runs and removes it when the window closes.

scrcpy is told to use the app's own adb (``ADB`` env var), so two different
adb versions never fight over the adb server.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import device_ops as ops

ROTATIONS = (0, 90, 180, 270)
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@dataclass
class LiveViewOptions:
    rotation: int = 0          # clockwise degrees applied to the window
    view_only: bool = False    # mirror without sending touches/keys
    max_size: int = 1280       # longest side of the window video, 0 = full size
    bit_rate: str = "4M"
    always_on_top: bool = False


def build_command(scrcpy_path: str, serial: str, title: str, opts: LiveViewOptions) -> list[str]:
    if opts.rotation not in ROTATIONS:
        raise ValueError(f"Rotation must be one of {ROTATIONS}, not {opts.rotation}")
    cmd = [
        scrcpy_path,
        f"--serial={serial}",
        f"--window-title={title}",
        f"--video-bit-rate={opts.bit_rate}",
        "--no-audio",                       # signage audio isn't needed, and Android 9 can't share it
    ]
    if opts.max_size:
        cmd.append(f"--max-size={int(opts.max_size)}")
    if opts.rotation:
        cmd.append(f"--display-orientation={opts.rotation}")
    if opts.view_only:
        cmd.append("--no-control")
    if opts.always_on_top:
        cmd.append("--always-on-top")
    return cmd


def build_env(adb_path: str) -> dict:
    env = dict(os.environ)
    if adb_path:
        env["ADB"] = adb_path
    return env


@dataclass
class LiveViewHandle:
    process: Optional[subprocess.Popen]
    error: str = ""
    log_file: str = ""

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None


def launch(adb, scrcpy_path: str, adb_path: str, address: str, title: str, opts: LiveViewOptions,
           log_dir: Path, startup_wait: float = 4.0) -> LiveViewHandle:
    """Connect (for network screens) and open a scrcpy window. Call off the UI thread.

    Waits ``startup_wait`` seconds to catch an immediate failure (screen offline,
    wrong serial) so the user gets a message instead of a window that never opens.
    """
    if not scrcpy_path or not Path(scrcpy_path).is_file():
        return LiveViewHandle(None, "scrcpy was not found. Install it or set its path in Settings.")
    serial = ops.serial_for(address)
    if ops.is_network_address(address):
        ok, text = ops.parse_connect(adb.connect(serial).output)
        if not ok:
            return LiveViewHandle(None, f"Can't reach the screen: {text}")

    log_dir.mkdir(parents=True, exist_ok=True)
    safe = ops.sanitize_filename(serial.replace(":", "_"))
    log_path = log_dir / f"liveview_{safe}_{time.strftime('%Y%m%d-%H%M%S')}.log"
    log = open(log_path, "w", encoding="utf-8", errors="replace")
    try:
        proc = subprocess.Popen(
            build_command(scrcpy_path, serial, title, opts),
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            env=build_env(adb_path), creationflags=_NO_WINDOW,
        )
    except OSError as e:
        log.close()
        return LiveViewHandle(None, f"Could not start scrcpy: {e}", str(log_path))
    finally:
        # The child keeps its own handle to the log file.
        if not log.closed:
            log.close()

    deadline = time.monotonic() + startup_wait
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            text = log_path.read_text(encoding="utf-8", errors="replace").strip()
            errors = [l for l in text.splitlines() if "ERROR" in l or "error" in l.lower()]
            reason = (errors[-1] if errors else text.splitlines()[-1] if text else f"exit code {proc.returncode}")
            return LiveViewHandle(None, f"Live view closed immediately: {reason}", str(log_path))
        time.sleep(0.2)
    return LiveViewHandle(proc, "", str(log_path))
