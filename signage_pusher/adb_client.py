"""Thin wrapper over the adb executable.

Every device operation in the app goes through the methods of ``AdbClient``.
``tests/fake_adb.py`` implements the same methods against an in-memory device,
so the pipeline can be tested without hardware.

All calls use argument lists (never ``shell=True`` on the PC) and every call has
a timeout so a stuck screen cannot hang the app.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

# Hide the console window that would otherwise flash up for every adb call
# when the app runs as a windowed .exe.
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

DEFAULT_TIMEOUT = 20.0


@dataclass
class AdbResult:
    """Outcome of one adb invocation."""

    args: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration: float = 0.0

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def output(self) -> str:
        """stdout and stderr combined (adb is inconsistent about which it uses)."""
        if self.stdout and self.stderr:
            return self.stdout.rstrip("\n") + "\n" + self.stderr
        return self.stdout or self.stderr

    def summary(self, limit: int = 400) -> str:
        if self.timed_out:
            state = "TIMEOUT"
        else:
            state = f"exit {self.returncode}"
        text = self.output.strip()
        if len(text) > limit:
            text = text[:limit] + " …"
        return f"[{state}, {self.duration:.1f}s] {text}" if text else f"[{state}, {self.duration:.1f}s]"


class AdbError(Exception):
    pass


def q(path: str) -> str:
    """Quote one argument for the device-side shell."""
    return shlex.quote(path)


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def find_tool(name: str, configured: str = "", extra_dirs: Sequence[Path] = ()) -> str:
    """Locate an executable: configured path, then dirs next to the app, then PATH."""
    if configured and Path(configured).is_file():
        return configured
    exe = name + (".exe" if sys.platform == "win32" else "")
    for d in extra_dirs:
        candidate = Path(d) / exe
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    return found or ""


def app_dir() -> Path:
    """Folder containing the app (the .exe when frozen, else the project root)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def tool_search_dirs(tool_folder: str) -> list[Path]:
    base = app_dir()
    return [base / tool_folder, base / "tools" / tool_folder, base]


def find_adb(configured: str = "") -> str:
    return find_tool("adb", configured, tool_search_dirs("platform-tools"))


def winget_dirs(package_glob: str, sub_glob: str) -> list[Path]:
    """Folders of a tool installed with winget (found even before PATH is refreshed)."""
    import glob
    import os
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return []
    root = Path(local) / "Microsoft" / "WinGet"
    found = [Path(p) for p in sorted(glob.glob(str(root / "Packages" / package_glob / sub_glob)), reverse=True)]
    return found + [root / "Links"]


def find_ffprobe(configured: str = "") -> str:
    return find_tool("ffprobe", configured, tool_search_dirs("ffmpeg") + [app_dir() / "ffmpeg" / "bin"]
                     + winget_dirs("Gyan.FFmpeg*", "ffmpeg-*/bin"))


def find_scrcpy(configured: str = "") -> str:
    return find_tool("scrcpy", configured, tool_search_dirs("scrcpy")
                     + winget_dirs("Genymobile.scrcpy*", "scrcpy-win64-*"))


ProgressFn = Callable[[int], None]


class AdbClient:
    """Calls the real adb executable."""

    def __init__(self, adb_path: str):
        if not adb_path:
            raise AdbError("adb was not found. Set its path in Settings.")
        self.adb_path = adb_path

    # ---- low level -------------------------------------------------------

    def run(self, args: Sequence[str], timeout: float = DEFAULT_TIMEOUT) -> AdbResult:
        cmd = [self.adb_path, *args]
        start = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as e:
            return AdbResult(list(args), -1, _decode(e.stdout), _decode(e.stderr), True, time.monotonic() - start)
        except OSError as e:
            return AdbResult(list(args), -1, "", f"could not run adb: {e}", False, time.monotonic() - start)
        return AdbResult(list(args), proc.returncode, _decode(proc.stdout), _decode(proc.stderr), False,
                         time.monotonic() - start)

    # ---- operations used by the pipeline ---------------------------------

    def connect(self, address: str, timeout: float = 15.0) -> AdbResult:
        return self.run(["connect", address], timeout)

    def disconnect(self, address: str, timeout: float = 10.0) -> AdbResult:
        return self.run(["disconnect", address], timeout)

    def disconnect_all(self, timeout: float = 10.0) -> AdbResult:
        """Drop every network connection (``adb disconnect`` with no address)."""
        return self.run(["disconnect"], timeout)

    def kill_server(self, timeout: float = 10.0) -> AdbResult:
        """Stop the background adb server, so nothing stays connected to any screen."""
        return self.run(["kill-server"], timeout)

    def devices(self, timeout: float = 10.0) -> AdbResult:
        return self.run(["devices"], timeout)

    def get_state(self, serial: str, timeout: float = 10.0) -> AdbResult:
        return self.run(["-s", serial, "get-state"], timeout)

    def shell(self, serial: str, command: str, timeout: float = DEFAULT_TIMEOUT) -> AdbResult:
        """Run one command string in the device shell. Quote paths with ``q()``."""
        return self.run(["-s", serial, "shell", command], timeout)

    def install(self, serial: str, apk: str, timeout: float = 180.0) -> AdbResult:
        """Install or update an app (-r keeps its data, -g grants its permissions)."""
        return self.run(["-s", serial, "install", "-r", "-g", apk], timeout)

    def reboot(self, serial: str, timeout: float = 20.0) -> AdbResult:
        return self.run(["-s", serial, "reboot"], timeout)

    def pull(self, serial: str, remote: str, local: str, timeout: float = 600.0) -> AdbResult:
        return self.run(["-s", serial, "pull", remote, local], timeout)

    def exec_out(self, serial: str, command: str, timeout: float = 30.0) -> tuple[AdbResult, bytes]:
        """Run a command and return its raw stdout bytes (used for screenshots)."""
        args = ["-s", serial, "exec-out", command]
        start = time.monotonic()
        try:
            proc = subprocess.run(
                [self.adb_path, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            return AdbResult(args, -1, "", "", True, time.monotonic() - start), b""
        except OSError as e:
            return AdbResult(args, -1, "", f"could not run adb: {e}", False, time.monotonic() - start), b""
        res = AdbResult(args, proc.returncode, f"<{len(proc.stdout)} bytes>", _decode(proc.stderr), False,
                        time.monotonic() - start)
        return res, proc.stdout

    def push(self, serial: str, local: str, remote: str, timeout: float,
             on_progress: Optional[ProgressFn] = None, cancel: Optional[threading.Event] = None) -> AdbResult:
        """Push a file, reporting bytes received on the device about once a second.

        ``adb push`` prints no progress when its output is not a terminal, so we
        poll the remote file size with ``stat`` (falling back to ``ls -l``).
        """
        from . import device_ops  # local import avoids a cycle

        args = ["-s", serial, "push", local, remote]
        start = time.monotonic()
        try:
            proc = subprocess.Popen(
                [self.adb_path, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=_NO_WINDOW,
            )
        except OSError as e:
            return AdbResult(args, -1, "", f"could not run adb: {e}", False, 0.0)

        # Drain pipes in the background so a chatty adb can never block.
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        readers = [
            threading.Thread(target=lambda: out_chunks.append(proc.stdout.read()), daemon=True),
            threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()), daemon=True),
        ]
        for t in readers:
            t.start()

        timed_out = False
        cancelled = False
        while proc.poll() is None:
            if time.monotonic() - start > timeout:
                timed_out = True
                break
            if cancel is not None and cancel.is_set():
                cancelled = True
                break
            time.sleep(1.0)
            if on_progress and proc.poll() is None:
                size = self.remote_size(serial, remote, device_ops)
                if size is not None:
                    on_progress(size)
        if timed_out or cancelled:
            proc.kill()
        proc.wait(timeout=10)
        for t in readers:
            t.join(timeout=5)
        stderr = _decode(b"".join(err_chunks))
        if cancelled:
            stderr += "\ncancelled"
        return AdbResult(args, proc.returncode if not timed_out else -1, _decode(b"".join(out_chunks)),
                         stderr, timed_out, time.monotonic() - start)

    def remote_size(self, serial: str, path: str, device_ops=None) -> Optional[int]:
        if device_ops is None:
            from . import device_ops
        r = self.shell(serial, f"stat -c %s {q(path)}", timeout=10)
        size = device_ops.parse_stat_size(r.stdout)
        if size is None:
            r = self.shell(serial, f"ls -l {q(path)}", timeout=10)
            entries = device_ops.parse_ls(r.stdout)
            if entries:
                size = entries[0].size
        return size
