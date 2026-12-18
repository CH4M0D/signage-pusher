"""In-memory fake of the adb layer, with a simulated signage device.

Implements the same methods as ``AdbClient`` (connect, get_state, shell, push,
pull, reboot, exec_out, remote_size) and interprets the shell commands the
pipeline sends. Failure modes are switched on with attributes of ``FakeDevice``.
"""

from __future__ import annotations

import hashlib
import posixpath
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from signage_pusher.adb_client import AdbResult

MB = 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
FOLDER = "/sdcard/yunbiao/row1_col1"


def norm(path: str) -> str:
    p = path.strip()
    for alias in ("/storage/emulated/0", "/storage/self/primary", "/mnt/sdcard"):
        if p == alias or p.startswith(alias + "/"):
            p = "/sdcard" + p[len(alias):]
    p = posixpath.normpath(p) if p else p
    return p


@dataclass
class FakeDevice:
    serial: str = "192.168.1.10:5555"
    capacity: int = 1000 * MB
    files: dict = field(default_factory=dict)          # path → bytes
    dirs: set = field(default_factory=lambda: {"/sdcard", "/sdcard/yunbiao", FOLDER})
    package: str = "tv.yunbiao.yblauncher"

    # capabilities
    adb_root: bool = True           # adb shell runs as uid=0
    su_available: bool = False
    md5sum_available: bool = True
    stat_available: bool = True
    df_format: str = "toybox"       # toybox | toolbox | wrapped

    # player behaviour
    player_opens_fd: bool = True    # the player keeps the video open (seen in /proc/*/fd)
    player_logs_file: bool = True   # the player writes the file name to logcat
    playing: Optional[str] = None
    playing_deleted: bool = False
    cloud_video: Optional[str] = None  # if set, the player ignores the target folder and plays this

    # our Signage Player (simulated)
    player_installed: bool = False
    player_running: bool = False
    player_broken: set = field(default_factory=set)   # file names the player fails to play
    player_errors: list = field(default_factory=list)
    home: str = "tv.yunbiao.yblauncher/.Launcher"
    packages: dict = field(default_factory=lambda: {"tv.yunbiao.yblauncher": "enabled",
                                                    "com.ideafactory.client": "enabled"})
    install_fails: bool = False

    # identity (blank android_id = derived from the serial, so every fake device differs)
    android_id: str = ""
    macs: list = field(default_factory=list)

    # failure injection
    online: bool = True
    connectable: bool = True
    corrupt_push: bool = False
    offline_during_push: bool = False
    mv_failures: int = 0
    never_reboots: bool = False
    reboot_offline_polls: int = 2
    boot_polls: int = 2

    # internal state
    _offline_left: int = 0
    _boot_left: int = 0
    _booting: bool = False
    logcat: list = field(default_factory=list)
    history: list = field(default_factory=list)       # every shell command received
    deleted: list = field(default_factory=list)       # every path removed

    def __post_init__(self):
        self.files = {norm(k): v for k, v in self.files.items()}
        if not self.android_id:
            self.android_id = hashlib.md5(self.serial.encode()).hexdigest()[:16]
        if self.playing is None:
            self.start_player()

    # ---------------------------------------------------------- model

    @property
    def used(self) -> int:
        return sum(len(v) for v in self.files.values())

    @property
    def free(self) -> int:
        return self.capacity - self.used

    def files_in(self, folder: str) -> list[str]:
        folder = norm(folder)
        return sorted(p for p in self.files if posixpath.dirname(p) == folder)

    def start_player(self):
        vids = self.files_in(FOLDER)
        self.playing = self.cloud_video or (vids[0] if vids else None)
        self.playing_deleted = False
        if self.playing and self.player_logs_file:
            self.logcat.append("I/VideoPlayer: play /storage/emulated/0/" + self.playing[len("/sdcard/"):])

    def stop_player(self):
        self.playing = None
        self.playing_deleted = False

    def put(self, path: str, data: bytes):
        self.files[norm(path)] = data

    def player_status(self) -> str:
        import json
        content = "/sdcard/Android/data/com.signage.player/files/content"
        names = [posixpath.basename(p) for p in self.files_in(content)]
        ok_ext = (".mp4", ".mkv", ".mov", ".jpg", ".jpeg", ".png", ".webp", ".ts", ".avi", ".webm")
        playlist = sorted((n for n in names if n.lower().endswith(ok_ext) and not n.startswith(".")),
                          key=lambda n: (n.lower(), n))
        errors = list(self.player_errors) + [f"2026-12-18T12:00:00+0400 {n}: media error 1/-1"
                                             for n in playlist if n in self.player_broken]
        playable = [n for n in playlist if n not in self.player_broken]
        cur = playable[0] if playable else None
        state = "playing" if cur else ("error" if playlist else "idle")
        return json.dumps({
            "app_version": "0.1.2", "state": state,
            "current": {"name": cur, "path": content + "/" + cur, "type": "video", "size": 1,
                        "started_at": ""} if cur else None,
            "playlist": playlist, "errors": errors, "rotation": 0, "heartbeat_ms": 1,
        })


def _res(args, rc=0, out="", err="") -> AdbResult:
    return AdbResult(list(args), rc, out, err, False, 0.01)


class FakeAdb:
    def __init__(self, *devices: FakeDevice):
        self.devices = {d.serial: d for d in devices}
        self.connected: set = set()

    def _dev(self, serial) -> Optional[FakeDevice]:
        d = self.devices.get(serial)
        if d is None or not d.online:
            return None
        if d._offline_left > 0:
            return None
        return d

    def _offline(self, args, serial):
        return _res(args, 1, "", f"error: device '{serial}' not found")

    # ---------------------------------------------------------- AdbClient API

    def connect(self, address, timeout=15.0):
        d = self.devices.get(address)
        if d is None or not d.connectable or not d.online:
            return _res(["connect", address], 0, f"failed to connect to {address}")
        if d._offline_left > 0:
            d._offline_left -= 1
            return _res(["connect", address], 0, f"failed to connect to '{address}': Connection refused")
        if address in self.connected:
            return _res(["connect", address], 0, f"already connected to {address}")
        self.connected.add(address)
        return _res(["connect", address], 0, f"connected to {address}")

    def disconnect(self, address, timeout=10.0):
        self.connected.discard(address)
        self.disconnected = getattr(self, "disconnected", []) + [address]
        return _res(["disconnect", address], 0, f"disconnected {address}")

    def port_open(self, host, port):
        """Stands in for a TCP probe during network scans."""
        d = self.devices.get(f"{host}:{port}")
        return d is not None and d.online and d.connectable

    def disconnect_all(self, timeout=10.0):
        self.connected.clear()
        return _res(["disconnect"], 0, "disconnected everything")

    def kill_server(self, timeout=10.0):
        self.connected.clear()
        self.server_killed = True
        return _res(["kill-server"], 0, "")

    def get_state(self, serial, timeout=10.0):
        args = ["-s", serial, "get-state"]
        d = self.devices.get(serial)
        if d is not None and d._offline_left > 0:
            d._offline_left -= 1
            return self._offline(args, serial)
        if self._dev(serial) is None:
            return self._offline(args, serial)
        return _res(args, 0, "device\n")

    def reboot(self, serial, timeout=20.0):
        d = self._dev(serial)
        if d is None:
            return self._offline(["reboot"], serial)
        d.history.append("<reboot>")
        if d.never_reboots:
            return _res(["reboot"])
        d.stop_player()
        d.logcat.clear()
        d._offline_left = d.reboot_offline_polls
        d._boot_left = d.boot_polls
        d._booting = True
        self.connected.discard(serial)
        return _res(["reboot"])

    def install(self, serial, apk, timeout=180.0):
        d = self._dev(serial)
        if d is None:
            return self._offline(["install"], serial)
        d.history.append("<install>")
        if d.install_fails:
            return _res(["install"], 1, "", "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]")
        d.player_installed = True
        d.dirs.update({"/sdcard/Android", "/sdcard/Android/data", "/sdcard/Android/data/com.signage.player",
                       "/sdcard/Android/data/com.signage.player/files"})
        return _res(["install"], 0, "Performing Streamed Install\nSuccess\n")

    def pull(self, serial, remote, local, timeout=600.0):
        d = self._dev(serial)
        if d is None:
            return self._offline(["pull"], serial)
        data = d.files.get(norm(remote))
        if data is None:
            return _res(["pull"], 1, "", f"adb: error: remote object '{remote}' does not exist")
        Path(local).write_bytes(data)
        return _res(["pull"], 0, f"{remote}: 1 file pulled.")

    def exec_out(self, serial, command, timeout=30.0):
        d = self._dev(serial)
        if d is None:
            return self._offline(["exec-out", command], serial), b""
        if command == "screencap -p":
            return _res(["exec-out", command], 0, f"<{len(PNG)} bytes>"), PNG
        return _res(["exec-out", command], 1, "", "unsupported"), b""

    def push(self, serial, local, remote, timeout, on_progress=None, cancel=None):
        args = ["-s", serial, "push", local, remote]
        d = self._dev(serial)
        if d is None:
            return self._offline(args, serial)
        data = Path(local).read_bytes()
        path = norm(remote)
        if posixpath.dirname(path) not in d.dirs:
            return _res(args, 1, "", f"adb: error: failed to copy: {remote}: No such file or directory")
        d.files.pop(path, None)
        for frac in (0.25, 0.5, 0.75):
            part = data[: int(len(data) * frac)]
            if len(part) > d.free:
                d.files[path] = data[: d.free]
                return _res(args, 1, "", "adb: error: failed to copy: No space left on device")
            d.files[path] = part
            if on_progress:
                on_progress(len(part))
            if d.offline_during_push and frac == 0.5:
                d.online = False
                return _res(args, 1, "", "adb: error: failed to copy: device offline")
        if len(data) > d.free + len(d.files.get(path, b"")):
            return _res(args, 1, "", "adb: error: failed to copy: No space left on device")
        if d.corrupt_push and data:
            data = bytes([data[0] ^ 0xFF]) + data[1:]
        d.files[path] = data
        return _res(args, 0, f"{local}: 1 file pushed. 10.0 MB/s")

    def remote_size(self, serial, path, device_ops=None):
        d = self._dev(serial)
        if d is None:
            return None
        data = d.files.get(norm(path))
        return None if data is None else len(data)

    def shell(self, serial, command, timeout=20.0):
        args = ["-s", serial, "shell", command]
        d = self.devices.get(serial)
        if d is not None and d._offline_left > 0:
            return self._offline(args, serial)
        d = self._dev(serial)
        if d is None:
            return self._offline(args, serial)
        d.history.append(command)
        out, err, rc = self._run(d, command, root=d.adb_root)
        return _res(args, rc, out, err)

    # ---------------------------------------------------------- shell emulation

    def _run(self, d: FakeDevice, command: str, root: bool) -> tuple[str, str, int]:
        command = command.replace("2>/dev/null", " ").strip()
        if command.startswith("settings get secure android_id;"):
            return "\n".join([d.android_id, *d.macs]) + "\n", "", 0
        if command.startswith("su "):
            argv = shlex.split(command)
            if not d.su_available:
                return "", "/system/bin/sh: su: not found", 127
            return self._run(d, argv[2], root=True) if argv[1:2] == ["-c"] else ("", "", 0)
        if " | " in command:
            left, right = command.split(" | ", 1)
            out, err, rc = self._run(d, left, root)
            return self._grep(out, right), "", 0
        argv = shlex.split(command)
        if not argv:
            return "", "", 0
        cmd, rest = argv[0], argv[1:]

        if cmd == "su":
            if not d.su_available:
                return "", "/system/bin/sh: su: not found", 127
            if rest[:1] == ["-c"]:
                return self._run(d, rest[1], root=True)
            return "", "", 0
        if cmd == "id":
            if root:
                return "uid=0(root) gid=0(root) groups=0(root) context=u:r:su:s0\n", "", 0
            return "uid=2000(shell) gid=2000(shell) groups=2000(shell) context=u:r:shell:s0\n", "", 0
        if cmd == "getprop" and rest == ["sys.boot_completed"]:
            if d._booting:
                if d._boot_left > 0:
                    d._boot_left -= 1
                    return "\n", "", 0
                d._booting = False
                d.start_player()
            return "1\n", "", 0
        if cmd == "date":
            return "12-18 13:09:00.000\n", "", 0
        if cmd == "mkdir":
            for p in [a for a in rest if not a.startswith("-")]:
                p = norm(p)
                while p and p != "/":
                    d.dirs.add(p)
                    p = posixpath.dirname(p)
            return "", "", 0
        if cmd == "rm":
            for p in [a for a in rest if not a.startswith("-")]:
                p = norm(p)
                if p in d.dirs:
                    return "", f"rm: {p}: is a directory", 1
                if p in d.files:
                    del d.files[p]
                    d.deleted.append(p)
                    if d.playing == p:
                        d.playing_deleted = True
            return "", "", 0
        if cmd == "mv":
            if d.mv_failures > 0:
                d.mv_failures -= 1
                return "", "mv: rename failed: I/O error", 1
            src, dst = norm(rest[0]), norm(rest[1])
            if src not in d.files:
                return "", f"mv: {rest[0]}: No such file or directory", 1
            d.files[dst] = d.files.pop(src)
            return "", "", 0
        if cmd == "stat":
            if not d.stat_available:
                return "", "/system/bin/sh: stat: not found", 127
            p = norm(rest[-1])
            if p not in d.files:
                return "", f"stat: '{rest[-1]}': No such file or directory", 1
            return f"{len(d.files[p])}\n", "", 0
        if cmd == "md5sum":
            if not d.md5sum_available:
                return "", "/system/bin/sh: md5sum: not found", 127
            p = norm(rest[-1])
            if p not in d.files:
                return "", f"md5sum: {rest[-1]}: No such file or directory", 1
            return f"{hashlib.md5(d.files[p]).hexdigest()}  {rest[-1]}\n", "", 0
        if cmd == "df":
            return self._df(d), "", 0
        if cmd == "ls":
            return self._ls(d, rest, root)
        if cmd == "logcat":
            return "".join(l + "\n" for l in d.logcat), "", 0
        if cmd == "am" and rest[:1] == ["force-stop"]:
            if rest[1] == d.package:
                d.stop_player()
            if rest[1] == "com.signage.player":
                d.player_running = False
            return "", "", 0
        if cmd == "am" and rest[:1] == ["start"] and "-n" in rest:
            if rest[rest.index("-n") + 1].startswith("com.signage.player") and d.player_installed:
                d.player_running = True
                return "Starting: Intent { }\n", "", 0
            return "", "Error: Activity class does not exist.", 1
        if cmd == "am" and rest[:1] == ["start"]:
            if "-p" in rest and rest[rest.index("-p") + 1] != d.package:
                return "", "Error: Activity not started, unable to resolve Intent", 1
            d.start_player()
            return "Starting: Intent { }\n", "", 0
        if cmd == "monkey":
            if rest[1] == d.package:
                d.start_player()
                return "Events injected: 1\n", "", 0
            return "", "** No activities found to run, monkey aborted.", 251
        if cmd == "pm" and rest[:1] == ["path"]:
            pkg = rest[1]
            if pkg == "com.signage.player":
                return ("package:/data/app/com.signage.player-1/base.apk\n", "", 0) if d.player_installed \
                    else ("", "", 1)
            return (f"package:/data/app/{pkg}/base.apk\n", "", 0) if pkg in d.packages else ("", "", 1)
        if cmd == "pm" and rest[:1] == ["disable-user"]:
            pkg = rest[-1]
            d.packages[pkg] = "disabled-user"
            return f"Package {pkg} new state: disabled-user\n", "", 0
        if cmd == "pm" and rest[:1] == ["enable"]:
            d.packages[rest[-1]] = "enabled"
            return f"Package {rest[-1]} new state: enabled\n", "", 0
        if cmd == "pm":
            return f"package:com.android.settings\npackage:{d.package}\n", "", 0
        if cmd == "cmd" and rest[:2] == ["package", "set-home-activity"]:
            comp = rest[2]
            if comp.startswith("com.signage.player") and not d.player_installed:
                return "", "java.lang.IllegalArgumentException: Component cannot be home", 255
            d.home = comp
            return "Success\n", "", 0
        if cmd == "cmd" and rest[:2] == ["package", "resolve-activity"]:
            if "-p" in rest:
                pkg = rest[rest.index("-p") + 1]
                comp = {"tv.yunbiao.yblauncher": "tv.yunbiao.yblauncher/.Launcher",
                        "com.signage.player": "com.signage.player/.MainActivity"}.get(pkg)
                return (f"priority=0\n{comp}\n", "", 0) if comp else ("No activity found\n", "", 0)
            return f"priority=0 isDefault=true\n{d.home}\n", "", 0
        if cmd == "pidof":
            if rest == ["com.signage.player"]:
                return ("4242\n", "", 0) if d.player_running else ("", "", 1)
            return "", "", 1
        if cmd == "cat":
            p = norm(rest[0])
            if p.endswith("com.signage.player/files/status.json"):
                if d.player_installed and d.player_running:
                    return d.player_status(), "", 0
                return "", f"cat: {rest[0]}: No such file or directory", 1
            if p in d.files:
                return d.files[p].decode("utf-8", "replace"), "", 0
            return "", f"cat: {rest[0]}: No such file or directory", 1
        if cmd == "cp":
            src, dst = norm(rest[0]), norm(rest[1])
            if src not in d.files:
                return "", f"cp: {rest[0]}: No such file or directory", 1
            d.files[dst] = d.files[src]
            return "", "", 0
        if cmd == "am" and rest[:1] == ["broadcast"]:
            return "Broadcasting: Intent\nBroadcast completed: result=0\n", "", 0
        return "", f"/system/bin/sh: {cmd}: not found", 127

    def _grep(self, text: str, grep_cmd: str) -> str:
        import re
        argv = shlex.split(grep_cmd)
        flags = "".join(a[1:] for a in argv[1:] if a.startswith("-") and a != "-e")
        pats, i = [], 1
        while i < len(argv):
            if argv[i] == "-e":
                pats.append(argv[i + 1])
                i += 2
            elif argv[i].startswith("-"):
                i += 1
            else:
                pats.append(argv[i])
                i += 1
        if "E" in flags:
            rx = [re.compile(p, re.IGNORECASE if "i" in flags else 0) for p in pats]
            return "".join(l + "\n" for l in text.splitlines() if any(r.search(l) for r in rx))
        return "".join(l + "\n" for l in text.splitlines() if any(p in l for p in pats))

    def _df(self, d: FakeDevice) -> str:
        total_k, used_k, free_k = d.capacity // 1024, d.used // 1024, d.free // 1024
        if d.df_format == "toolbox":
            return ("Filesystem               Size     Used     Free   Blksize\n"
                    f"/mnt/sdcard            {d.capacity / 1024**3:.1f}G   {d.used / MB:.1f}M   "
                    f"{d.free / MB:.1f}M   4096\n")
        if d.df_format == "wrapped":
            return ("Filesystem           1K-blocks      Used Available Use% Mounted on\n"
                    "/dev/fuse/a/very/long/filesystem/name\n"
                    f"                      {total_k} {used_k} {free_k}  10% /storage/emulated\n")
        return ("Filesystem     1K-blocks    Used Available Use% Mounted on\n"
                f"/data/media     {total_k} {used_k}  {free_k}  10% /mnt/runtime/write/emulated\n")

    def _ls(self, d: FakeDevice, rest: list, root: bool) -> tuple[str, str, int]:
        paths = [a for a in rest if not a.startswith("-")]
        target = paths[0] if paths else "/"
        if target.startswith("/proc/"):
            if not root:
                return "", "ls: /proc/1/fd: Permission denied", 1
            if d.playing and d.player_opens_fd:
                rel = d.playing[len("/sdcard/"):]
                line = (f"lr-x------ 1 u0_a50 u0_a50 64 2026-12-18 13:09 45 -> "
                        f"/storage/emulated/0/{rel}" + (" (deleted)" if d.playing_deleted else ""))
                return "/proc/1234/fd/:\ntotal 0\n" + line + "\n", "", 0
            return "", "", 0
        p = norm(target)
        if p in d.files:
            name = posixpath.basename(p)
            return f"-rw-rw---- 1 root sdcard_rw {len(d.files[p])} 2026-12-18 13:09 {target}\n", "", 0
        if p not in d.dirs:
            return "", f"ls: {target}: No such file or directory", 1
        lines = ["total 8",
                 "drwxrwx--x 2 root sdcard_rw 4096 2026-12-18 13:09 .",
                 "drwxrwx--x 9 root sdcard_rw 4096 2026-12-18 13:09 .."]
        for sub in sorted(x for x in d.dirs if posixpath.dirname(x) == p):
            lines.append(f"drwxrwx--x 2 root sdcard_rw 4096 2026-12-18 13:09 {posixpath.basename(sub)}")
        for f in d.files_in(p):
            lines.append(f"-rw-rw---- 1 root sdcard_rw {len(d.files[f])} 2026-12-18 13:09 {posixpath.basename(f)}")
        return "\n".join(lines) + "\n", "", 0
