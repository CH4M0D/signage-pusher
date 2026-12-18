"""Parsers for device command output, plus path-safety and naming helpers.

Everything here is pure (no I/O) so it can be unit-tested with real output samples.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from typing import Optional

# ---------------------------------------------------------------- addresses

_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
DEFAULT_ADB_PORT = 5555


def is_network_address(address: str) -> bool:
    """True for ``IP[:port]`` or ``host.name[:port]``; False for a USB serial."""
    a = address.strip()
    host = a.rsplit(":", 1)[0] if ":" in a else a
    return bool(_IPV4.match(host)) or ("." in host and not host.startswith("emulator-"))


def serial_for(address: str) -> str:
    """adb serial for an address: network addresses get the default port."""
    a = address.strip()
    if is_network_address(a) and ":" not in a:
        return f"{a}:{DEFAULT_ADB_PORT}"
    return a


def parse_connect(output: str) -> tuple[bool, str]:
    """Interpret ``adb connect`` output. adb exits 0 even when it fails."""
    text = output.strip()
    low = text.lower()
    if "connected to" in low and not any(w in low for w in ("failed", "unable", "cannot")):
        return True, text
    return False, text or "no response from adb connect"


def parse_devices(output: str) -> dict[str, str]:
    """``adb devices`` → {serial: state}."""
    result: dict[str, str] = {}
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            result[parts[0]] = parts[1]
    return result


# ---------------------------------------------------------------- df

_SIZE_SUFFIX = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}
_NUM = re.compile(r"^(\d+(?:\.\d+)?)([KMGT]?)i?B?$", re.IGNORECASE)


def _parse_size_token(token: str, default_unit: int) -> Optional[int]:
    m = _NUM.match(token)
    if not m:
        return None
    value = float(m.group(1))
    suffix = m.group(2).upper()
    if suffix:
        return int(value * _SIZE_SUFFIX[suffix])
    return int(value * default_unit)


def parse_df_available(output: str) -> Optional[int]:
    """Free bytes from ``df -k <path>`` output, or None if it can't be read.

    Handles:
      * toybox/coreutils: ``Filesystem 1K-blocks Used Available Use% Mounted on``
      * old toolbox: ``Filesystem Size Used Free Blksize`` with ``12.5G`` style values
      * busybox ``Avail`` headers, and data lines wrapped after a long filesystem name.
    """
    lines = [l for l in output.splitlines() if l.strip()]
    header_idx = None
    for i, line in enumerate(lines):
        low = line.lower()
        if low.startswith("filesystem") or ("avail" in low or " free" in low) and "used" in low:
            header_idx = i
            break
    if header_idx is None:
        return None

    header = lines[header_idx].replace("Mounted on", "Mounted_on").split()
    col = None
    for i, name in enumerate(header):
        if name.lower() in ("available", "avail", "free"):
            col = i
            break
    if col is None:
        return None

    unit = 1024
    for name in header:
        nl = name.lower()
        if nl.startswith("512-block"):
            unit = 512
        elif nl in ("1k-blocks", "1024-blocks"):
            unit = 1024

    # Gather data tokens, joining a line that holds only a long filesystem name
    # with the line after it.
    tokens: list[str] = []
    for line in lines[header_idx + 1:]:
        parts = line.split()
        if line.lower().startswith("df:"):
            continue
        if tokens and len(tokens) == 1:
            tokens.extend(parts)
        else:
            tokens = parts
        if len(tokens) > col:
            break
    if len(tokens) <= col:
        return None
    return _parse_size_token(tokens[col], unit)


# ---------------------------------------------------------------- ls

@dataclass
class LsEntry:
    name: str
    size: int
    kind: str  # "file", "dir", "link", "other"
    link_target: str = ""

    @property
    def is_file(self) -> bool:
        return self.kind == "file"

    @property
    def is_dir(self) -> bool:
        return self.kind == "dir"


_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
# perms [links] owner group size date time name
_LS_ISO = re.compile(
    r"^(?P<perms>[-dlcbps][-rwxsStTl.+@]{9}\S*)\s+(?:\d+\s+)?\S+\s+\S+\s+(?P<size>\d+)\s+"
    r"(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<time>\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)(?:\s+[+-]\d{4})?\s(?P<name>.+)$"
)
_LS_BUSYBOX = re.compile(
    r"^(?P<perms>[-dlcbps][-rwxsStTl.+@]{9}\S*)\s+(?:\d+\s+)?\S+\s+\S+\s+(?P<size>\d+)\s+"
    rf"(?P<date>(?:{_MONTHS})\s+\d{{1,2}})\s+(?P<time>\d{{1,2}}:\d{{2}}|\d{{4}})\s(?P<name>.+)$"
)
# /proc fd links and device nodes show "major, minor" instead of a size
_LS_DEVNODE = re.compile(r"^[cb][-rwxsStT]{9}")


def parse_ls(output: str) -> list[LsEntry]:
    """Parse ``ls -l`` / ``ls -la`` output from toybox, toolbox or busybox.

    Skips ``total``, ``.``/``..`` and error lines. Names may contain spaces.
    """
    entries: list[LsEntry] = []
    for raw in output.splitlines():
        line = raw.rstrip()
        if not line or line.startswith("total ") or _LS_DEVNODE.match(line):
            continue
        m = _LS_ISO.match(line) or _LS_BUSYBOX.match(line)
        if not m:
            continue
        perms = m.group("perms")
        name = m.group("name")
        target = ""
        kind = {"-": "file", "d": "dir", "l": "link"}.get(perms[0], "other")
        if kind == "link" and " -> " in name:
            name, target = name.split(" -> ", 1)
        if name in (".", ".."):
            continue
        entries.append(LsEntry(name=name, size=int(m.group("size")), kind=kind, link_target=target))
    return entries


def is_missing_path_error(output: str) -> bool:
    low = output.lower()
    return "no such file" in low or "not found" in low


# ---------------------------------------------------------------- small parsers

_MD5 = re.compile(r"\b([0-9a-fA-F]{32})\b")


def parse_md5sum(output: str) -> Optional[str]:
    for line in output.splitlines():
        m = _MD5.match(line.strip())
        if m:
            return m.group(1).lower()
    return None


def parse_stat_size(output: str) -> Optional[int]:
    text = output.strip()
    return int(text) if text.isdigit() else None


def parse_boot_completed(output: str) -> bool:
    return output.strip() == "1"


def parse_is_root(id_output: str) -> bool:
    return "uid=0(" in id_output or id_output.strip().startswith("uid=0")


def parse_pids(output: str) -> list[int]:
    return [int(t) for t in output.split() if t.isdigit()]


def parse_packages(output: str, pattern: str = r"yunbiao|xiaoda|ideafactory") -> list[str]:
    rx = re.compile(pattern, re.IGNORECASE)
    pkgs = []
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            name = line[len("package:"):].strip()
            if rx.search(name):
                pkgs.append(name)
    return sorted(set(pkgs))


def is_png(data: bytes) -> bool:
    return data[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------- /proc/<pid>/fd

_STORAGE_PREFIXES = (
    "/sdcard/",
    "/storage/emulated/0/",
    "/storage/self/primary/",
    "/mnt/sdcard/",
    "/mnt/runtime/default/emulated/0/",
    "/mnt/runtime/read/emulated/0/",
    "/mnt/runtime/write/emulated/0/",
    "/mnt/user/0/primary/",
    "/data/media/0/",
)


def storage_relative(path: str) -> str:
    """Strip any of the aliases for internal storage, e.g. → ``yunbiao/row1_col1/a.mp4``."""
    p = path.strip()
    for prefix in _STORAGE_PREFIXES:
        if p.startswith(prefix):
            return p[len(prefix):]
    return p.lstrip("/")


@dataclass
class FdTarget:
    path: str
    deleted: bool


def parse_fd_links(output: str) -> list[FdTarget]:
    """Targets of ``ls -l /proc/<pid>/fd`` symlinks, with ``(deleted)`` flagged."""
    targets = []
    for line in output.splitlines():
        if " -> " not in line:
            continue
        target = line.split(" -> ", 1)[1].strip()
        deleted = target.endswith(" (deleted)")
        if deleted:
            target = target[: -len(" (deleted)")]
        targets.append(FdTarget(target, deleted))
    return targets


VIDEO_EXTENSIONS = ("mp4", "mkv", "avi", "mov", "ts", "webm", "3gp", "m4v", "flv", "wmv", "mpg", "mpeg")
# For device-side ``grep -iE``: any open video file.
VIDEO_GREP = r"\.(" + "|".join(VIDEO_EXTENSIONS) + r")( \(deleted\))?$"


def is_video_path(path: str) -> bool:
    return path.lower().rsplit(".", 1)[-1] in VIDEO_EXTENSIONS if "." in path else False


@dataclass
class FdCheck:
    new_open: bool
    deleted_open: list[str]
    other_videos_open: list[str] = None  # videos open from somewhere else (e.g. cloud content)


def check_fds(targets: list[FdTarget], new_file: str, folder: str) -> FdCheck:
    """Is the new file open? Is a deleted file from the target folder still open?"""
    new_rel = storage_relative(new_file)
    folder_rel = storage_relative(folder.rstrip("/") + "/")
    new_open = False
    deleted = []
    other = []
    for t in targets:
        rel = storage_relative(t.path)
        if rel == new_rel and not t.deleted:
            new_open = True
        elif t.deleted and rel.startswith(folder_rel):
            deleted.append(t.path)
        elif not t.deleted and is_video_path(t.path) and t.path not in other:
            other.append(t.path)
    return FdCheck(new_open, deleted, other)


# ---------------------------------------------------------------- paths & names

class UnsafePathError(ValueError):
    pass


_FORBIDDEN_TARGETS = {
    "/", "/sdcard", "/storage", "/storage/emulated", "/storage/emulated/0",
    "/storage/self", "/storage/self/primary", "/mnt", "/data", "/system",
}


def check_target_folder(path: str) -> str:
    """Validate the folder we are allowed to empty. Returns it normalised (no trailing /)."""
    if not path or not path.strip():
        raise UnsafePathError("Target folder is empty.")
    raw = path.strip()
    if ".." in raw.split("/"):
        raise UnsafePathError(f"Target folder must not contain '..': {raw}")
    if any(c in raw for c in "*?[]\n\r\0"):
        raise UnsafePathError(f"Target folder must not contain wildcards or control characters: {raw}")
    norm = posixpath.normpath(raw)
    if norm in _FORBIDDEN_TARGETS:
        raise UnsafePathError(f"Refusing to use {norm} as the target folder.")
    if not (norm.startswith("/sdcard/") or norm.startswith("/storage/")):
        raise UnsafePathError(f"Target folder must be under /sdcard/ or /storage/: {norm}")
    return norm


def check_staging_path(staging: str, target_folder: str) -> str:
    """The staging file must be on shared storage and outside the target folder."""
    if not staging or not staging.strip():
        raise UnsafePathError("Staging file path is empty.")
    norm = posixpath.normpath(staging.strip())
    if not (norm.startswith("/sdcard/") or norm.startswith("/storage/")):
        raise UnsafePathError(f"Staging file must be under /sdcard/ or /storage/: {norm}")
    if norm.endswith("/") or norm in _FORBIDDEN_TARGETS:
        raise UnsafePathError(f"Staging path must be a file: {norm}")
    folder = posixpath.normpath(target_folder)
    if storage_relative(norm).startswith(storage_relative(folder + "/")):
        raise UnsafePathError("Staging file must not be inside the target folder.")
    return norm


_BAD_CHARS = re.compile(r"[^A-Za-z0-9_.\-]")


def sanitize_filename(name: str) -> str:
    """Letters, digits, ``_ - .`` only; spaces → ``_``. Never empty or hidden."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = base.replace(" ", "_")
    base = _BAD_CHARS.sub("", base)
    if base.startswith(".") and base.count(".") == 1 and len(base) > 1:
        base = "video" + base          # ".mp4" → "video.mp4"
    base = base.lstrip(".")
    if not base:
        base = "video.mp4"
    return base[:120]


def device_filename(local_name: str, mode: str, fixed_stem: str = "video") -> str:
    """Name for the file on the device: the original (sanitised) or a fixed stem + extension."""
    clean = sanitize_filename(local_name)
    if mode == "fixed":
        ext = clean.rsplit(".", 1)[1] if "." in clean else "mp4"
        return sanitize_filename(f"{fixed_stem}.{ext}")
    return clean


def logcat_mentions(log_text: str, filename: str, folder: str) -> str:
    """'' if no mention, else 'file' (filename seen) or 'folder' (only the folder path seen)."""
    if filename and filename in log_text:
        return "file"
    rel = storage_relative(folder.rstrip("/") + "/")
    if rel and rel in log_text:
        return "folder"
    return ""
