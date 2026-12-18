"""The per-screen update pipeline (PLAN.md section 4).

Plain Python with callbacks, so it runs the same in tests (against FakeAdb) and in
the UI (inside a QRunnable). Nothing here touches Qt.

Order of steps:
  Safe mode:          connect → inspect → [backup] → upload → verify → clear → move → restart → confirm → screenshot
  Delete-first mode:  connect → inspect → [backup] → clear → upload → verify → move → restart → confirm → screenshot

Nothing on the device is removed before the "clear" step, so any failure up to
then leaves the old video playing.
"""

from __future__ import annotations

import enum
import posixpath
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import device_ops as ops
from .adb_client import AdbResult, q
from .models import Settings

MB = 1024 * 1024
SPACE_MARGIN = 20 * MB


class Outcome(str, enum.Enum):
    OK = "ok"                    # uploaded, verified, and confirmed playing
    UNCONFIRMED = "unconfirmed"  # uploaded and verified, playback not confirmed
    FAILED = "failed"


class Mode(str, enum.Enum):
    SAFE = "safe"
    DELETE_FIRST = "delete-first"


@dataclass
class PipelineResult:
    outcome: Outcome
    message: str
    device_file: str = ""
    verified: str = ""            # "md5", "size", or ""
    mode: str = ""
    folder_empty: bool = False    # True means the screen is left with no video
    staging_kept: bool = False
    screenshot: Optional[bytes] = None
    finished_at: str = ""


@dataclass
class Callbacks:
    step: Callable[[str], None] = lambda s: None
    progress: Callable[[int], None] = lambda p: None
    log: Callable[[str], None] = lambda line: None
    # Asked once if the screen needs delete-first mode. Return True to continue.
    confirm_delete_first: Callable[[float], bool] = lambda seconds: False


class StepFailed(Exception):
    pass


class Cancelled(StepFailed):
    pass


@dataclass
class FolderInfo:
    free: int
    files: list[ops.LsEntry] = field(default_factory=list)

    @property
    def files_size(self) -> int:
        return sum(f.size for f in self.files)


class UpdatePipeline:
    def __init__(
        self,
        adb,
        screen_name: str,
        address: str,
        local_path: str,
        local_md5: str,
        settings: Settings,
        callbacks: Optional[Callbacks] = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        cancel: Optional[threading.Event] = None,
    ):
        self.adb = adb
        self.name = screen_name
        self.address = address.strip()
        self.serial = ops.serial_for(self.address)
        self.network = ops.is_network_address(self.address)
        self.local_path = local_path
        self.local_size = Path(local_path).stat().st_size
        self.local_md5 = local_md5.lower()
        self.s = settings
        self.cb = callbacks or Callbacks()
        self.sleep = sleep
        self.clock = clock
        self.cancel = cancel or threading.Event()

        self.folder = ops.check_target_folder(settings.target_folder)
        self.staging = ops.check_staging_path(settings.staging_path, self.folder)
        self.filename = ops.device_filename(Path(local_path).name, settings.filename_mode,
                                            settings.fixed_filename_stem)
        self.device_file = posixpath.join(self.folder, self.filename)

        self.mode: Optional[Mode] = None
        self.folder_empty = False
        self.staging_kept = False
        self.verified = ""
        self._root: Optional[str] = None  # "", "su", or None (no root) once detected
        self._root_checked = False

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

    def root_sh(self, cmd: str, timeout: float = 30.0) -> Optional[AdbResult]:
        """Run as root if available; None if the device has no root."""
        root = self._detect_root()
        if root is None:
            return None
        return self.sh(cmd if root == "" else f"su -c {q(cmd)}", timeout)

    def _check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled("Cancelled before any change was made.")

    # ------------------------------------------------------------ run

    def run(self) -> PipelineResult:
        self.log(f"Updating {self.name} ({self.serial}) with {Path(self.local_path).name} "
                 f"({self.local_size / MB:.1f} MB, md5 {self.local_md5})")
        try:
            self._connect()
            self._check_cancel()
            info = self._inspect()
            self.mode = self._choose_mode(info)
            self._check_cancel()
            if self.s.backup_enabled and info.files:
                self._backup(info.files)
                self._check_cancel()

            if self.mode is Mode.SAFE:
                self._upload()
                self._verify()
                self._clear_folder()
                self._move_into_place()
            else:
                self._clear_folder()
                self._upload()
                self._verify()
                self._move_into_place()
        except StepFailed as e:
            return self._failed(str(e))
        except Exception as e:  # never let one screen crash the batch
            return self._failed(f"Unexpected error: {e!r}")

        # The new video is now in place. Problems from here on don't undo that.
        outcome, message = self._restart_and_confirm()
        shot = self._screenshot()
        self.step("Done ✔" if outcome is Outcome.OK else "Done ⚠", 100)
        return PipelineResult(outcome, message, self.device_file, self.verified, self.mode.value,
                              False, False, shot, datetime.now().isoformat(timespec="seconds"))

    def _failed(self, reason: str) -> PipelineResult:
        if self.folder_empty:
            reason = f"Folder is empty — screen has no video. {reason}"
        if self.staging_kept:
            reason += f" The verified video is kept at {self.staging} for a retry."
        self.step(f"Failed ✖ {reason}")
        return PipelineResult(Outcome.FAILED, reason, self.device_file, self.verified,
                              self.mode.value if self.mode else "", self.folder_empty, self.staging_kept,
                              None, datetime.now().isoformat(timespec="seconds"))

    # ------------------------------------------------------------ 1. connect

    def _connect(self) -> None:
        self.step("Connecting", 2)
        last = ""
        for attempt in range(3):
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

    # ------------------------------------------------------------ 2. inspect

    def _list_folder(self) -> Optional[list[ops.LsEntry]]:
        res = self.sh(f"ls -la {q(self.folder + '/')}")
        if ops.is_missing_path_error(res.output) and not ops.parse_ls(res.stdout):
            return None
        if not res.ok and not res.stdout.strip():
            raise StepFailed(f"Can't list {self.folder}: {res.output.strip()}")
        return ops.parse_ls(res.stdout)

    def _files_in_folder(self) -> list[ops.LsEntry]:
        entries = self._list_folder()
        return [e for e in (entries or []) if e.is_file]

    def _inspect(self) -> FolderInfo:
        self.step("Checking space", 5)
        entries = self._list_folder()
        if entries is None:
            self.log(f"{self.folder} does not exist; creating it.")
            res = self.sh(f"mkdir -p {q(self.folder)}")
            entries = self._list_folder()
            if entries is None:
                raise StepFailed(f"Could not create {self.folder}: {res.output.strip()}")
        files = [e for e in entries if e.is_file]
        others = [e.name for e in entries if not e.is_file]
        if others:
            self.log(f"Not touching non-file entries in the folder: {others}")

        # Leftover staging file from an earlier attempt: it's ours, remove it.
        if self.adb.remote_size(self.serial, self.staging) is not None:
            self.log(f"Removing leftover staging file {self.staging}")
            self.sh(f"rm -f {q(self.staging)}")
        self.sh(f"mkdir -p {q(posixpath.dirname(self.staging))}")

        free = None
        for path in (self.folder, "/sdcard"):
            res = self.sh(f"df -k {q(path)}")
            free = ops.parse_df_available(res.stdout)
            if free is not None:
                break
        if free is None:
            raise StepFailed("Could not read free space on the screen.")
        info = FolderInfo(free, files)
        self.log(f"Free: {free / MB:.1f} MB. Files in folder: "
                 + (", ".join(f"{f.name} ({f.size / MB:.1f} MB)" for f in files) or "none"))
        return info

    # ------------------------------------------------------------ 3. mode

    def _choose_mode(self, info: FolderInfo) -> Mode:
        need = self.local_size + SPACE_MARGIN
        if info.free >= need:
            self.log("Safe mode: upload first, then swap.")
            return Mode.SAFE
        if info.free + info.files_size >= need:
            seconds = self.local_size / ((3 if self.network else 15) * MB)
            self.log(f"Not enough room for both videos; delete-first mode needed (~{seconds:.0f}s blank).")
            if not self.cb.confirm_delete_first(seconds):
                raise StepFailed("Skipped: not enough room for both videos and delete-first was declined.")
            return Mode.DELETE_FIRST
        raise StepFailed(f"Not enough space (needs {need / MB:.0f} MB, has "
                         f"{(info.free + info.files_size) / MB:.0f} MB including the old video).")

    # ------------------------------------------------------------ 4. backup

    def _backup(self, files: list[ops.LsEntry]) -> None:
        self.step("Backing up old video to PC", 8)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = Path(self.s.effective_backup_folder()) / ops.sanitize_filename(self.name) / stamp
        dest.mkdir(parents=True, exist_ok=True)
        for f in files:
            remote = posixpath.join(self.folder, f.name)
            timeout = max(120.0, f.size / (200 * 1024))
            res = self._logged(f"-s {self.serial} pull {remote} {dest}",
                               self.adb.pull(self.serial, remote, str(dest / f.name), timeout=timeout))
            if not res.ok:
                raise StepFailed(f"Backup of {f.name} failed: {res.output.strip()}")
        self.log(f"Backed up to {dest}")

    # ------------------------------------------------------------ 5. upload

    def _upload(self) -> None:
        self.step("Uploading 0%", 10)
        total = max(self.local_size, 1)

        def on_progress(received: int) -> None:
            pct = min(100, int(received * 100 / total))
            self.cb.step(f"Uploading {pct}%")
            self.cb.progress(10 + int(pct * 0.6))

        timeout = max(300.0, self.local_size / (200 * 1024))
        res = self._logged(
            f"-s {self.serial} push {self.local_path} {self.staging}",
            self.adb.push(self.serial, self.local_path, self.staging, timeout=timeout,
                          on_progress=on_progress, cancel=self.cancel if self.mode is Mode.SAFE else None),
        )
        if not res.ok:
            self.sh(f"rm -f {q(self.staging)}")
            if self.cancel.is_set() and self.mode is Mode.SAFE:
                raise Cancelled("Cancelled during upload. Old video untouched.")
            raise StepFailed(f"Upload failed: {res.output.strip() or 'adb push returned an error'}")
        self.cb.progress(70)

    # ------------------------------------------------------------ 7. verify

    def _verify(self) -> None:
        self.step("Verifying", 72)
        size = self.adb.remote_size(self.serial, self.staging)
        self.log(f"Remote size: {size}, local size: {self.local_size}")
        if size != self.local_size:
            self.sh(f"rm -f {q(self.staging)}")
            raise StepFailed(f"Upload is incomplete (device has {size} bytes, expected {self.local_size}).")
        timeout = 30 + self.local_size / (10 * MB)
        res = self.sh(f"md5sum {q(self.staging)}", timeout=timeout)
        remote_md5 = ops.parse_md5sum(res.stdout)
        if remote_md5 is None:
            self.log("md5sum not available on the device; size matched.")
            self.verified = "size"
            return
        if remote_md5 != self.local_md5:
            self.sh(f"rm -f {q(self.staging)}")
            raise StepFailed(f"Checksum mismatch (device {remote_md5}, PC {self.local_md5}). Upload discarded.")
        self.log("MD5 matches.")
        self.verified = "md5"

    # ------------------------------------------------------------ 6. clear

    def _clear_folder(self) -> None:
        self.step("Swapping", 76)
        # Guard again right before deleting, in case anything changed.
        folder = ops.check_target_folder(self.folder)
        files = self._files_in_folder()
        for f in files:
            if "/" in f.name or f.name in (".", ".."):
                raise StepFailed(f"Refusing to delete odd entry {f.name!r}.")
            self.sh(f"rm -f {q(posixpath.join(folder, f.name))}")
        if files:
            self.folder_empty = True
        remaining = self._files_in_folder()
        if remaining:
            if self.mode is Mode.SAFE:
                self.staging_kept = True
            self.folder_empty = False
            raise StepFailed("Could not delete old file(s): " + ", ".join(r.name for r in remaining))
        self.folder_empty = True

    # ------------------------------------------------------------ 8. move

    def _move_into_place(self) -> None:
        self.step("Swapping", 80)
        last = ""
        for attempt in range(2):
            res = self.sh(f"mv {q(self.staging)} {q(self.device_file)}")
            files = self._files_in_folder()
            names = [f.name for f in files]
            if names == [self.filename]:
                self.folder_empty = False
                self.staging_kept = False
                return
            last = res.output.strip() or f"folder now contains {names}"
            self.log(f"Move attempt {attempt + 1} failed: {last}")
            self.sleep(2)
        self.staging_kept = self.adb.remote_size(self.serial, self.staging) is not None
        raise StepFailed(f"Could not move the video into place: {last}")

    # ------------------------------------------------------------ 9/10. restart & confirm

    def _restart_and_confirm(self) -> tuple[Outcome, str]:
        verified_note = "MD5-verified" if self.verified == "md5" else "size-verified only"
        self.step("Restarting", 85)
        since = ""
        try:
            if self.s.restart_method == "app":
                since = self._restart_app()
            else:
                self._reboot()
        except StepFailed as e:
            return Outcome.UNCONFIRMED, f"Uploaded and {verified_note}, but restart failed: {e}"

        self.step("Confirming playback", 92)
        confirmed, detail = self._confirm_playback(since)
        if confirmed:
            return Outcome.OK, f"Playing {self.filename} ({verified_note}; {detail})."
        return Outcome.UNCONFIRMED, f"Uploaded and {verified_note}, playback not confirmed ({detail})."

    def _reboot(self) -> None:
        self._logged(f"-s {self.serial} reboot", self.adb.reboot(self.serial))
        self._root_checked = False
        # Wait for the device to drop off.
        deadline = self.clock() + 45
        dropped = False
        while self.clock() < deadline:
            self.sleep(2)
            if self.adb.get_state(self.serial).stdout.strip() != "device":
                dropped = True
                break
        if not dropped:
            raise StepFailed("the screen did not go offline after the reboot command")
        self.log("Screen went offline; waiting for it to come back.")

        deadline = self.clock() + self.s.reboot_timeout
        while self.clock() < deadline:
            self.sleep(3)
            if self.network:
                ok, _ = ops.parse_connect(self.adb.connect(self.serial).output)
                if not ok:
                    continue
            if self.adb.get_state(self.serial).stdout.strip() != "device":
                continue
            res = self.adb.shell(self.serial, "getprop sys.boot_completed", timeout=10)
            if ops.parse_boot_completed(res.stdout):
                self.log("Boot completed.")
                return
        raise StepFailed(f"the screen did not come back within {self.s.reboot_timeout}s")

    def _restart_app(self) -> str:
        pkg = self.s.package_name.strip()
        if not pkg or not re.fullmatch(r"[A-Za-z0-9_.]+", pkg):
            raise StepFailed("no valid player package name is set")
        since = self.sh("date '+%m-%d %H:%M:%S.000'").stdout.strip()
        self.sh(f"am force-stop {q(pkg)}")
        self.sleep(1)
        res = self.sh(f"monkey -p {q(pkg)} -c android.intent.category.LAUNCHER 1")
        if "No activities found" in res.output or "aborted" in res.output.lower():
            self.log("Package has no launcher activity; starting it as the home app.")
            self.sh(f"am start -a android.intent.action.MAIN -c android.intent.category.HOME -p {q(pkg)}")
        return since

    def _detect_root(self) -> Optional[str]:
        if not self._root_checked:
            self._root_checked = True
            if ops.parse_is_root(self.sh("id").stdout):
                self._root = ""
            elif ops.parse_is_root(self.sh("su -c id").stdout):
                self._root = "su"
            else:
                self._root = None
            self.log(f"Root: {'adb shell is root' if self._root == '' else 'via su' if self._root else 'no'}")
        return self._root

    def _confirm_playback(self, since: str) -> tuple[bool, str]:
        deadline = self.clock() + self.s.playback_timeout
        folder_rel = ops.storage_relative(self.folder + "/")
        has_root = self._detect_root() is not None
        old_open: list[str] = []
        other_open: list[str] = []
        while True:
            if has_root:
                res = self.root_sh(f"ls -l /proc/[0-9]*/fd/ 2>/dev/null | grep -iE -e {q(ops.VIDEO_GREP)} "
                                   f"-e {q(re.escape(folder_rel))}")
                check = ops.check_fds(ops.parse_fd_links(res.stdout if res else ""), self.device_file, self.folder)
                if check.new_open:
                    return True, "the player has the new file open"
                old_open = check.deleted_open
                other_open = check.other_videos_open
            mention = self._logcat_mention(since)
            if mention == "file":
                return True, "the player logged the new file name"
            if self.clock() >= deadline:
                break
            self.sleep(3)
        if old_open:
            return False, "the OLD video is still open by the player: " + ", ".join(old_open)
        if other_open:
            return False, ("the screen is playing a different video, not the one in the target folder: "
                           + ", ".join(other_open))
        if mention == "folder":
            return False, "the player logged the folder but not the new file name"
        return False, "no sign of the new file within " + f"{self.s.playback_timeout}s"

    def _logcat_mention(self, since: str) -> str:
        folder_rel = ops.storage_relative(self.folder + "/")
        since_arg = f"-T {q(since)} " if since else ""
        res = self.adb.shell(
            self.serial,
            f"logcat -d {since_arg}| grep -F -e {q(self.filename)} -e {q(folder_rel)}",
            timeout=30,
        )
        return ops.logcat_mentions(res.stdout, self.filename, self.folder)

    # ------------------------------------------------------------ 11. screenshot

    def _screenshot(self) -> Optional[bytes]:
        self.step("Screenshot", 97)
        res, data = self.adb.exec_out(self.serial, "screencap -p", timeout=30)
        self._logged(f"-s {self.serial} exec-out screencap -p", res)
        if res.ok and ops.is_png(data):
            return data
        self.log("Screenshot failed; continuing.")
        return None


def take_screenshot(adb, serial: str) -> tuple[Optional[bytes], str]:
    """One-off screenshot for the View button. Streams to the PC, nothing saved on the device."""
    res, data = adb.exec_out(serial, "screencap -p", timeout=30)
    if res.ok and ops.is_png(data):
        return data, ""
    return None, res.output.strip() or "screencap failed"
