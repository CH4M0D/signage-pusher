"""Push a set of videos/images to a screen running our Signage Player.

Unlike the Xiaoda pipeline, nothing needs a reboot: the player watches its folder.

Steps:
  1. Connect, check the player is installed.
  2. Look at what's on the screen already (names, sizes, MD5s) and the free space.
  3. Plan: files already on the screen (same MD5) are reused, everything else uploaded.
  4. Upload each new file to a staging folder outside the content folder, verify its MD5.
  5. Swap: move reused and uploaded files into place, delete everything else,
     write the screen's player settings, ask the player to reload.
  6. Confirm from the player's status.json that it plays exactly the new set.
  7. Screenshot.

Until step 5 the content folder is untouched, so any failure leaves the screen as it was.
"""

from __future__ import annotations

import json
import posixpath
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import device_ops as ops
from .adb_client import AdbResult, q
from .models import Settings
from .pipeline import MB, SPACE_MARGIN, Callbacks, Cancelled, Outcome, PipelineResult, StepFailed

PLAYER_PKG = "com.signage.player"
PLAYER_ACTIVITY = f"{PLAYER_PKG}/.MainActivity"
PLAYER_FILES = f"/sdcard/Android/data/{PLAYER_PKG}/files"
PLAYER_CONTENT = f"{PLAYER_FILES}/content"
PLAYER_STAGING = f"{PLAYER_FILES}/incoming"
PLAYER_STATUS = f"{PLAYER_FILES}/status.json"
PLAYER_CONFIG = f"{PLAYER_FILES}/config.properties"
RELOAD_ACTION = f"{PLAYER_PKG}.RELOAD"

PLAYABLE = {"mp4", "m4v", "mkv", "mov", "avi", "ts", "webm", "3gp", "mpg", "mpeg", "wmv", "flv",
            "jpg", "jpeg", "png", "webp", "bmp", "gif"}


def is_playable(name: str) -> bool:
    return "." in name and name.rsplit(".", 1)[1].lower() in PLAYABLE


@dataclass
class ContentItem:
    """One local file to show, and the name it gets on the screen."""
    local_path: str
    md5: str
    size: int
    device_name: str = ""


def assign_device_names(items: list[ContentItem]) -> list[ContentItem]:
    """Number the files so the player (which plays in name order) keeps the chosen order."""
    for i, it in enumerate(items, 1):
        it.device_name = f"{i:02d}_{ops.sanitize_filename(Path(it.local_path).name)}"
    return items


@dataclass
class PlayerOptions:
    """Per-screen player settings, written to config.properties."""
    rotation: int = 0
    image_seconds: int = 10
    scale: str = "fit"
    volume: int = 100

    def to_properties(self) -> str:
        return (f"rotation={self.rotation}\nimage_seconds={self.image_seconds}\n"
                f"scale={self.scale}\nvolume={self.volume}\norder=name\nplay=all\n")


def parse_status(text: str) -> Optional[dict]:
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


@dataclass
class _Existing:
    name: str
    size: int
    md5: str = ""


class PlayerContentPipeline:
    def __init__(
        self,
        adb,
        screen_name: str,
        address: str,
        items: list[ContentItem],
        settings: Settings,
        player_options: Optional[PlayerOptions] = None,
        callbacks: Optional[Callbacks] = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        cancel: Optional[threading.Event] = None,
    ):
        if not items:
            raise ValueError("Nothing to push.")
        self.adb = adb
        self.name = screen_name
        self.address = address.strip()
        self.serial = ops.serial_for(self.address)
        self.network = ops.is_network_address(self.address)
        self.items = items
        if any(not it.device_name for it in items):
            assign_device_names(items)
        names = [it.device_name for it in items]
        if len(set(names)) != len(names):
            raise ValueError("Two files would get the same name on the screen.")
        self.s = settings
        self.opts = player_options
        self.cb = callbacks or Callbacks()
        self.sleep = sleep
        self.clock = clock
        self.cancel = cancel or threading.Event()
        self.content = ops.check_target_folder(PLAYER_CONTENT)
        self.staging = PLAYER_STAGING
        self.swapped = False
        self.staged: list[str] = []

    # ------------------------------------------------------------ helpers

    def log(self, line: str) -> None:
        self.cb.log(line)

    def step(self, text: str, pct: Optional[int] = None) -> None:
        self.cb.step(text)
        self.log(f"── {text}")
        if pct is not None:
            self.cb.progress(pct)

    def _logged(self, desc: str, res: AdbResult) -> AdbResult:
        self.log(f"$ adb {desc}")
        self.log(f"  {res.summary()}")
        return res

    def sh(self, cmd: str, timeout: float = 20.0) -> AdbResult:
        return self._logged(f"-s {self.serial} shell {cmd}", self.adb.shell(self.serial, cmd, timeout=timeout))

    def _check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled("Cancelled. The screen was not changed.")

    # ------------------------------------------------------------ run

    def run(self) -> PipelineResult:
        total = sum(it.size for it in self.items)
        self.log(f"Pushing {len(self.items)} file(s), {total / MB:.1f} MB, to {self.name} ({self.serial})")
        try:
            self._connect()
            self._check_player()
            self._check_cancel()
            existing, free = self._inspect()
            uploads, reuse = self._plan(existing, free)
            self._check_cancel()
            self._upload_all(uploads)
            self._check_cancel()
            self._swap(reuse, existing)
        except StepFailed as e:
            return self._failed(str(e))
        except Exception as e:  # one screen must never take the batch down
            return self._failed(f"Unexpected error: {e!r}")

        outcome, message = self._confirm()
        shot = self._screenshot()
        self.step("Done ✔" if outcome is Outcome.OK else "Done ⚠", 100)
        return PipelineResult(outcome, message, ", ".join(it.device_name for it in self.items), "md5", "player",
                              False, False, shot, datetime.now().isoformat(timespec="seconds"))

    def _failed(self, reason: str) -> PipelineResult:
        if self.staged and not self.swapped:
            for path in self.staged:
                self.sh(f"rm -f {q(path)}")
        if self.swapped:
            reason += " (the content folder was partly updated; push again to finish)"
        self.step(f"Failed ✖ {reason}")
        return PipelineResult(Outcome.FAILED, reason, "", "", "player", False, False, None,
                              datetime.now().isoformat(timespec="seconds"))

    # ------------------------------------------------------------ 1. connect

    def _connect(self) -> None:
        self.step("Connecting", 2)
        last = ""
        for _ in range(3):
            if self.network:
                res = self._logged(f"connect {self.serial}", self.adb.connect(self.serial))
                ok, text = ops.parse_connect(res.output)
                if not ok:
                    last = text
                    self.sleep(2)
                    continue
            state = self._logged(f"-s {self.serial} get-state", self.adb.get_state(self.serial))
            if state.stdout.strip() == "device":
                return
            last = state.output.strip() or "no response"
            self.sleep(2)
        raise StepFailed(f"Can't reach the screen ({last}).")

    def _check_player(self) -> None:
        res = self.sh(f"pm path {PLAYER_PKG}")
        if "package:" not in res.stdout:
            raise StepFailed("The Signage Player is not installed on this screen. Use 'Set up screen' first.")

    # ------------------------------------------------------------ 2. inspect

    def _list(self, folder: str) -> list[ops.LsEntry]:
        res = self.sh(f"ls -la {q(folder + '/')}")
        return [e for e in ops.parse_ls(res.stdout) if e.is_file]

    def _inspect(self) -> tuple[list[_Existing], int]:
        self.step("Checking the screen", 5)
        self.sh(f"mkdir -p {q(self.content)} {q(self.staging)}")
        # Anything left in staging from an interrupted push is ours to remove.
        for e in self._list(self.staging):
            self.sh(f"rm -f {q(posixpath.join(self.staging, e.name))}")
        existing = [_Existing(e.name, e.size) for e in self._list(self.content)]
        wanted_sizes = {it.size for it in self.items}
        for ex in existing:
            if ex.size in wanted_sizes:   # only worth hashing if it could be one of ours
                res = self.sh(f"md5sum {q(posixpath.join(self.content, ex.name))}", timeout=60 + ex.size / (10 * MB))
                ex.md5 = ops.parse_md5sum(res.stdout) or ""
        res = self.sh(f"df -k {q(self.content)}")
        free = ops.parse_df_available(res.stdout)
        if free is None:
            free = ops.parse_df_available(self.sh("df -k /sdcard").stdout)
        if free is None:
            raise StepFailed("Could not read free space on the screen.")
        self.log(f"Free: {free / MB:.0f} MB. On screen now: "
                 + (", ".join(e.name for e in existing) or "nothing"))
        return existing, free

    # ------------------------------------------------------------ 3. plan

    def _plan(self, existing: list[_Existing], free: int) -> tuple[list[ContentItem], dict[str, str]]:
        """Returns (items to upload, {device_name: existing name to reuse})."""
        by_md5 = {}
        for ex in existing:
            if ex.md5:
                by_md5.setdefault(ex.md5, ex.name)
        uploads, reuse = [], {}
        for it in self.items:
            src = by_md5.get(it.md5.lower())
            if src:
                reuse[it.device_name] = src
            else:
                uploads.append(it)
        if reuse:
            self.log("Already on the screen, not uploading again: " + ", ".join(reuse))
        need = sum(it.size for it in uploads)
        if uploads and free < need + SPACE_MARGIN:
            raise StepFailed(f"Not enough space on the screen (needs {(need + SPACE_MARGIN) / MB:.0f} MB, "
                             f"has {free / MB:.0f} MB).")
        return uploads, reuse

    # ------------------------------------------------------------ 4. upload

    def _upload_all(self, uploads: list[ContentItem]) -> None:
        total = max(sum(it.size for it in uploads), 1)
        done = 0
        for n, it in enumerate(uploads, 1):
            staged = posixpath.join(self.staging, it.device_name + ".tmp")
            label = f"Uploading {n}/{len(uploads)}"
            self.step(f"{label} 0%", 10 + int(done * 70 / total))

            started = time.monotonic()

            def on_progress(received: int, base=done, label=label, size=it.size, started=started) -> None:
                self.cb.step(upload_text(label, min(received, size), size, time.monotonic() - started))
                self.cb.progress(10 + int((base + min(received, size)) * 70 / total))

            self.staged.append(staged)
            res = self._logged(
                f"-s {self.serial} push {it.local_path} {staged}",
                self.adb.push(self.serial, it.local_path, staged, timeout=max(300.0, it.size / (100 * 1024)),
                              on_progress=on_progress, cancel=self.cancel),
            )
            if not res.ok:
                if self.cancel.is_set():
                    raise Cancelled("Cancelled during upload. The screen was not changed.")
                raise StepFailed(f"Upload of {Path(it.local_path).name} failed: "
                                 f"{res.output.strip() or 'adb push error'}")
            self._verify(staged, it)
            done += it.size
        self.cb.progress(80)

    def _verify(self, staged: str, it: ContentItem) -> None:
        size = self.adb.remote_size(self.serial, staged)
        if size != it.size:
            raise StepFailed(f"{Path(it.local_path).name} arrived incomplete ({size} of {it.size} bytes).")
        res = self.sh(f"md5sum {q(staged)}", timeout=60 + it.size / (10 * MB))
        md5 = ops.parse_md5sum(res.stdout)
        if md5 is not None and md5 != it.md5.lower():
            raise StepFailed(f"{Path(it.local_path).name} was damaged in transfer (checksum mismatch).")
        self.log(f"{it.device_name}: {'MD5 verified' if md5 else 'size verified (no md5sum)'}")

    # ------------------------------------------------------------ 5. swap

    def _swap(self, reuse: dict[str, str], existing: list[_Existing]) -> None:
        self.step("Swapping content", 82)
        self.swapped = True
        # Reused files go through staging first, so renames can't collide (e.g. two files swapping order).
        parked = {}
        for new_name, old_name in reuse.items():
            if old_name in parked.values():
                # The same existing file is used twice: copy it.
                src = next(p for p, o in parked.items() if o == old_name)
                tmp = posixpath.join(self.staging, new_name + ".tmp")
                self.sh(f"cp {q(src)} {q(tmp)}", timeout=120)
            else:
                tmp = posixpath.join(self.staging, new_name + ".tmp")
                self.sh(f"mv {q(posixpath.join(self.content, old_name))} {q(tmp)}")
            parked[tmp] = old_name
        wanted = [it.device_name for it in self.items]
        # Move everything into place.
        for name in wanted:
            src = posixpath.join(self.staging, name + ".tmp")
            self.sh(f"mv {q(src)} {q(posixpath.join(self.content, name))}")
        # Remove what no longer belongs.
        for e in self._list(self.content):
            if e.name not in wanted:
                if "/" in e.name or e.name in (".", ".."):
                    continue
                self.sh(f"rm -f {q(posixpath.join(self.content, e.name))}")
        names = sorted(e.name for e in self._list(self.content))
        if names != sorted(wanted):
            raise StepFailed(f"The screen's folder doesn't match after the swap: {names}")
        self.staged = []
        if self.opts is not None:
            self._write_config()
        self._kick_player()

    def _write_config(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".properties", delete=False, encoding="utf-8") as f:
            f.write(self.opts.to_properties())
            local = f.name
        try:
            tmp = PLAYER_CONFIG + ".tmp"
            res = self._logged(f"-s {self.serial} push config.properties",
                               self.adb.push(self.serial, local, tmp, timeout=60))
            if res.ok:
                self.sh(f"mv {q(tmp)} {q(PLAYER_CONFIG)}")
            else:
                self.log("Could not write player settings; content is updated anyway.")
        finally:
            Path(local).unlink(missing_ok=True)

    def _kick_player(self) -> None:
        if not self.sh(f"pidof {PLAYER_PKG}").stdout.strip():
            self.sh(f"am start -n {PLAYER_ACTIVITY}")
        self.sh(f"am broadcast -a {RELOAD_ACTION} -p {PLAYER_PKG}")

    # ------------------------------------------------------------ 6. confirm

    def read_status(self) -> Optional[dict]:
        return parse_status(self.adb.shell(self.serial, f"cat {q(PLAYER_STATUS)}", timeout=15).stdout)

    def _confirm(self) -> tuple[Outcome, str]:
        self.step("Confirming playback", 90)
        wanted = [it.device_name for it in self.items]
        deadline = self.clock() + self.s.playback_timeout
        st = None
        while True:
            st = self.read_status()
            if st and st.get("playlist") == wanted and st.get("state") == "playing":
                cur = (st.get("current") or {}).get("name", "")
                bad = [e for e in st.get("errors", []) if any(n in e for n in wanted)]
                if bad:
                    return Outcome.UNCONFIRMED, ("Playing, but the player reported problems: " + "; ".join(bad[-3:]))
                return Outcome.OK, f"Playing {len(wanted)} file(s); now showing {cur}."
            if self.clock() >= deadline:
                break
            self.sleep(2)
        if not st:
            return Outcome.UNCONFIRMED, "Content is on the screen, but the player isn't reporting its status."
        if st.get("playlist") != wanted:
            return Outcome.UNCONFIRMED, f"Content is on the screen, but the player lists {st.get('playlist')}."
        errs = st.get("errors", [])[-3:]
        return Outcome.UNCONFIRMED, f"Player state is '{st.get('state')}'" + (f": {'; '.join(errs)}" if errs else ".")

    # ------------------------------------------------------------ 7. screenshot

    def _screenshot(self) -> Optional[bytes]:
        self.step("Screenshot", 97)
        res, data = self.adb.exec_out(self.serial, "screencap -p", timeout=30)
        self._logged(f"-s {self.serial} exec-out screencap -p", res)
        return data if res.ok and ops.is_png(data) else None


def upload_text(label: str, received: int, size: int, elapsed: float) -> str:
    """e.g. "Uploading 1/2: 45% (36.6 of 81.4 MB, 3.2 MB/s, about 14 s left)"."""
    pct = min(100, int(received * 100 / max(size, 1)))
    text = f"{label}: {pct}% ({received / MB:.1f} of {size / MB:.1f} MB"
    if elapsed >= 2 and received > 0:
        speed = received / elapsed
        left = (size - received) / speed
        text += f", {speed / MB:.1f} MB/s, about {_duration(left)} left"
    return text + ")"


def _duration(seconds: float) -> str:
    seconds = int(seconds + 0.5)
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60:02d} s"
