import hashlib
import threading

import pytest

from signage_pusher import device_ops as ops
from signage_pusher.models import Settings
from signage_pusher.pipeline import Callbacks, Outcome, UpdatePipeline

from .fake_adb import FOLDER, MB, FakeAdb, FakeDevice

OLD = FOLDER + "/old_ad.mp4"
STAGING = "/sdcard/yunbiao/_incoming.tmp"


class Clock:
    def __init__(self):
        self.t = 0.0

    def sleep(self, s):
        self.t += s

    def __call__(self):
        return self.t


@pytest.fixture
def video(tmp_path):
    p = tmp_path / "New Promo.mp4"
    p.write_bytes(b"NEWVIDEO" * (512 * 1024))  # 4 MB
    return p


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def make_device(**kw):
    kw.setdefault("files", {OLD: b"OLDVIDEO" * (256 * 1024)})  # 2 MB, playing
    return FakeDevice(**kw)


def run(dev, video, settings=None, confirm=False, cancel=None, address=None):
    adb = FakeAdb(dev)
    logs, steps = [], []
    asked = []

    def confirm_fn(seconds):
        asked.append(seconds)
        return confirm

    cb = Callbacks(step=steps.append, log=logs.append, confirm_delete_first=confirm_fn)
    clock = Clock()
    pipe = UpdatePipeline(adb, "Lobby", address or dev.serial, str(video), md5(video), settings or Settings(), cb,
                          sleep=clock.sleep, clock=clock, cancel=cancel)
    result = pipe.run()
    result.logs, result.steps, result.asked = logs, steps, asked
    return result


NEW = FOLDER + "/New_Promo.mp4"


# ------------------------------------------------------------ happy paths

def test_safe_mode_success(video):
    dev = make_device()
    r = run(dev, video)
    assert r.outcome is Outcome.OK, r.message
    assert r.mode == "safe" and r.verified == "md5"
    assert dev.files_in(FOLDER) == [NEW]
    assert dev.files[NEW] == video.read_bytes()
    assert STAGING not in dev.files
    assert dev.playing == NEW and not dev.playing_deleted
    assert "<reboot>" in dev.history
    assert ops.is_png(r.screenshot)
    assert r.asked == []  # no delete-first question needed
    # upload happened before the old file was removed
    assert dev.deleted == [OLD]


def test_safe_mode_order_upload_before_delete(video):
    dev = make_device()
    run(dev, video)
    hist = dev.history
    md5_idx = next(i for i, c in enumerate(hist) if c.startswith("md5sum"))
    rm_old_idx = next(i for i, c in enumerate(hist) if c.startswith("rm -f") and "old_ad" in c)
    assert md5_idx < rm_old_idx


def test_usb_serial_skips_connect(video):
    dev = make_device(serial="R58M12ABCDE")
    r = run(dev, video)
    assert r.outcome is Outcome.OK, r.message


def test_folder_missing_is_created(video):
    dev = make_device(files={})
    dev.dirs.discard(FOLDER)
    r = run(dev, video)
    assert r.outcome is Outcome.OK, r.message
    assert dev.files_in(FOLDER) == [NEW]


def test_leftover_staging_removed_first(video):
    dev = make_device()
    dev.put(STAGING, b"junk from last time")
    r = run(dev, video)
    assert r.outcome is Outcome.OK
    assert any(c.startswith("rm -f") and "_incoming.tmp" in c for c in dev.history[:10])


def test_subfolders_are_never_deleted(video):
    dev = make_device()
    dev.dirs.add(FOLDER + "/keep_me")
    r = run(dev, video)
    assert r.outcome is Outcome.OK
    assert FOLDER + "/keep_me" in dev.dirs
    assert all("keep_me" not in c for c in dev.history if c.startswith("rm"))


def test_no_glob_in_rm(video):
    dev = make_device(files={OLD: b"a" * 100, FOLDER + "/second clip.mp4": b"b" * 100})
    r = run(dev, video)
    assert r.outcome is Outcome.OK
    rms = [c for c in dev.history if c.startswith("rm")]
    assert all("*" not in c for c in rms)
    assert "rm -f '/sdcard/yunbiao/row1_col1/second clip.mp4'" in rms


def test_fixed_filename(video):
    dev = make_device()
    r = run(dev, video, Settings(filename_mode="fixed", fixed_filename_stem="video"))
    assert r.outcome is Outcome.OK
    assert dev.files_in(FOLDER) == [FOLDER + "/video.mp4"]


def test_md5sum_missing_size_verified(video):
    dev = make_device(md5sum_available=False)
    r = run(dev, video)
    assert r.outcome is Outcome.OK
    assert r.verified == "size"
    assert "size-verified only" in r.message


@pytest.mark.parametrize("fmt", ["toolbox", "wrapped"])
def test_other_df_formats(video, fmt):
    r = run(make_device(df_format=fmt), video)
    assert r.outcome is Outcome.OK, r.message


def test_backup_to_pc(video, tmp_path):
    dev = make_device()
    backup = tmp_path / "backups"
    r = run(dev, video, Settings(backup_enabled=True, backup_folder=str(backup)))
    assert r.outcome is Outcome.OK
    pulled = list(backup.rglob("old_ad.mp4"))
    assert len(pulled) == 1 and pulled[0].read_bytes() == b"OLDVIDEO" * (256 * 1024)


# ------------------------------------------------------------ space

def test_delete_first_mode(video):
    dev = make_device(capacity=7 * MB)  # 2 MB old + 4 MB new doesn't fit with margin... nor does new alone
    dev.capacity = 2 * MB + 4 * MB + 21 * MB - 2 * MB  # free = 23 MB < 4+20 ; free+old = 25 >= 24
    r = run(dev, video, confirm=True)
    assert r.asked, "should have asked before delete-first"
    assert r.outcome is Outcome.OK, r.message
    assert r.mode == "delete-first"
    hist = dev.history
    rm_idx = next(i for i, c in enumerate(hist) if c.startswith("rm -f") and "old_ad" in c)
    md5_idx = next(i for i, c in enumerate(hist) if c.startswith("md5sum"))
    assert rm_idx < md5_idx
    assert dev.files_in(FOLDER) == [NEW]


def test_delete_first_declined_touches_nothing(video):
    dev = make_device(capacity=25 * MB)
    r = run(dev, video, confirm=False)
    assert r.asked
    assert r.outcome is Outcome.FAILED
    assert OLD in dev.files and dev.deleted == []
    assert not r.folder_empty


def test_not_enough_space(video):
    dev = make_device(capacity=10 * MB)
    r = run(dev, video, confirm=True)
    assert r.outcome is Outcome.FAILED
    assert "Not enough space" in r.message
    assert r.asked == []
    assert dev.deleted == [] and OLD in dev.files


# ------------------------------------------------------------ failures

def test_md5_mismatch_keeps_old_video(video):
    dev = make_device(corrupt_push=True)
    r = run(dev, video)
    assert r.outcome is Outcome.FAILED
    assert "Checksum mismatch" in r.message
    assert dev.files_in(FOLDER) == [OLD]
    assert STAGING not in dev.files
    assert not r.folder_empty
    assert "<reboot>" not in dev.history


def test_offline_mid_upload_safe_mode(video):
    dev = make_device(offline_during_push=True)
    r = run(dev, video)
    assert r.outcome is Outcome.FAILED
    assert "Upload failed" in r.message
    assert OLD in dev.files and dev.deleted == []
    assert not r.folder_empty


def test_offline_mid_upload_delete_first_warns_empty(video):
    dev = make_device(capacity=25 * MB, offline_during_push=True)
    r = run(dev, video, confirm=True)
    assert r.outcome is Outcome.FAILED
    assert r.folder_empty
    assert r.message.startswith("Folder is empty — screen has no video")


def test_mv_fails_once_then_retry_succeeds(video):
    dev = make_device(mv_failures=1)
    r = run(dev, video)
    assert r.outcome is Outcome.OK, r.message
    assert sum(1 for c in dev.history if c.startswith("mv ")) == 2


def test_mv_fails_twice_reports_empty_and_keeps_staging(video):
    dev = make_device(mv_failures=2)
    r = run(dev, video)
    assert r.outcome is Outcome.FAILED
    assert r.folder_empty and r.staging_kept
    assert "Folder is empty" in r.message and STAGING in r.message
    assert dev.files[STAGING] == video.read_bytes()
    assert "<reboot>" not in dev.history


def test_unreachable_screen(video):
    dev = make_device(connectable=False)
    r = run(dev, video)
    assert r.outcome is Outcome.FAILED
    assert "Can't reach" in r.message
    assert dev.history == []


def test_cancel_before_start_changes_nothing(video):
    dev = make_device()
    ev = threading.Event()
    ev.set()
    r = run(dev, video, cancel=ev)
    assert r.outcome is Outcome.FAILED
    assert dev.deleted == [] and STAGING not in dev.files


# ------------------------------------------------------------ restart & confirmation

def test_reboot_with_reconnect(video):
    dev = make_device(reboot_offline_polls=4, boot_polls=3)
    r = run(dev, video)
    assert r.outcome is Outcome.OK, r.message
    assert "Boot completed." in r.logs


def test_reboot_never_happens_is_unconfirmed(video):
    dev = make_device(never_reboots=True)
    r = run(dev, video)
    assert r.outcome is Outcome.UNCONFIRMED
    assert "restart failed" in r.message
    assert dev.files_in(FOLDER) == [NEW]  # the video is still in place


def test_root_confirms_via_fd(video):
    dev = make_device(player_logs_file=False)
    r = run(dev, video)
    assert r.outcome is Outcome.OK
    assert "open" in r.message


def test_su_root_confirms_via_fd(video):
    dev = make_device(adb_root=False, su_available=True, player_logs_file=False)
    r = run(dev, video)
    assert r.outcome is Outcome.OK, r.message
    assert any(c.startswith("su -c") and "/proc/" in c for c in dev.history)


def test_no_root_confirms_via_logcat(video):
    dev = make_device(adb_root=False)
    r = run(dev, video)
    assert r.outcome is Outcome.OK, r.message
    assert "logged" in r.message


def test_no_root_no_logs_is_unconfirmed(video):
    dev = make_device(adb_root=False, player_logs_file=False)
    r = run(dev, video, Settings(playback_timeout=30))
    assert r.outcome is Outcome.UNCONFIRMED
    assert "playback not confirmed" in r.message


def test_app_restart_mode(video):
    dev = make_device(player_logs_file=False)
    r = run(dev, video, Settings(restart_method="app"))
    assert r.outcome is Outcome.OK, r.message
    assert "<reboot>" not in dev.history
    assert any(c.startswith("am force-stop") for c in dev.history)


def test_app_restart_wrong_package_old_still_open(video):
    dev = make_device(player_logs_file=False)
    r = run(dev, video, Settings(restart_method="app", package_name="com.wrong.player", playback_timeout=10))
    assert r.outcome is Outcome.UNCONFIRMED
    assert "OLD video is still open" in r.message


def test_app_restart_without_package(video):
    dev = make_device()
    r = run(dev, video, Settings(restart_method="app", package_name=""))
    assert r.outcome is Outcome.UNCONFIRMED
    assert "package" in r.message


# ------------------------------------------------------------ path safety

@pytest.mark.parametrize("folder", ["", "/", "/sdcard", "/sdcard/", "/storage/emulated/0", "/data/x", "/sdcard/*"])
def test_dangerous_target_rejected_before_anything(video, folder):
    dev = make_device()
    with pytest.raises(ops.UnsafePathError):
        run(dev, video, Settings(target_folder=folder))
    assert dev.history == []


def test_staging_inside_target_rejected(video):
    dev = make_device()
    with pytest.raises(ops.UnsafePathError):
        run(dev, video, Settings(staging_path=FOLDER + "/incoming.tmp"))
    assert dev.history == []


def test_player_stays_on_cloud_content_is_reported(video):
    cloud = "/sdcard/touchquery/pagedata/page0001/video001.mp4"
    dev = make_device(files={cloud: b"cloud"}, player_logs_file=False)
    dev.dirs.add("/sdcard/touchquery/pagedata/page0001")
    dev.cloud_video = cloud
    dev.start_player()
    r = run(dev, video, Settings(playback_timeout=10))
    assert r.outcome is Outcome.UNCONFIRMED
    assert "different video" in r.message and "touchquery" in r.message
    assert cloud in dev.files  # cloud content is never touched
