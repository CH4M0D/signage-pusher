import hashlib

import pytest

from signage_pusher.device_setup import restore_xiaoda, setup_screen
from signage_pusher.models import Settings
from signage_pusher.pipeline import Callbacks, Outcome
from signage_pusher.player_pipeline import (PLAYER_CONFIG, PLAYER_CONTENT, PLAYER_STAGING, ContentItem,
                                            PlayerContentPipeline, PlayerOptions, assign_device_names)

from .fake_adb import MB, FakeAdb, FakeDevice

C = PLAYER_CONTENT


class Clock:
    def __init__(self):
        self.t = 0.0

    def sleep(self, s):
        self.t += s

    def __call__(self):
        return self.t


def item(path):
    data = path.read_bytes()
    return ContentItem(str(path), hashlib.md5(data).hexdigest(), len(data))


@pytest.fixture
def files(tmp_path):
    out = {}
    for name, content in [("Promo Video.mp4", b"V1" * 300_000), ("second.mp4", b"V2" * 200_000),
                          ("poster.jpg", b"JP" * 50_000)]:
        p = tmp_path / name
        p.write_bytes(content)
        out[name] = p
    return out


def player_device(**kw):
    dev = FakeDevice(files={}, player_installed=True, player_running=True, **kw)
    dev.dirs.update({"/sdcard/Android", "/sdcard/Android/data", "/sdcard/Android/data/com.signage.player",
                     "/sdcard/Android/data/com.signage.player/files"})
    return dev


def push(dev, paths, opts=None, settings=None):
    adb = FakeAdb(dev)
    logs = []
    clock = Clock()
    items = assign_device_names([item(p) for p in paths])
    pipe = PlayerContentPipeline(adb, "Mall", dev.serial, items, settings or Settings(playback_timeout=20), opts,
                                 Callbacks(log=logs.append), sleep=clock.sleep, clock=clock)
    r = pipe.run()
    r.logs = logs
    return r


def content_names(dev):
    return [p.rsplit("/", 1)[1] for p in dev.files_in(C)]


def test_first_push_single_video(files):
    dev = player_device()
    r = push(dev, [files["Promo Video.mp4"]])
    assert r.outcome is Outcome.OK, r.message
    assert content_names(dev) == ["01_Promo_Video.mp4"]
    assert dev.files_in(PLAYER_STAGING) == []
    assert "<reboot>" not in dev.history
    assert any(c.startswith("am broadcast") for c in dev.history)


def test_replace_removes_old_content(files):
    dev = player_device()
    push(dev, [files["Promo Video.mp4"]])
    r = push(dev, [files["second.mp4"]])
    assert r.outcome is Outcome.OK, r.message
    assert content_names(dev) == ["01_second.mp4"]


def test_playlist_order_and_mixed_media(files):
    dev = player_device()
    r = push(dev, [files["second.mp4"], files["poster.jpg"], files["Promo Video.mp4"]])
    assert r.outcome is Outcome.OK, r.message
    assert content_names(dev) == ["01_second.mp4", "02_poster.jpg", "03_Promo_Video.mp4"]


def test_unchanged_file_is_not_uploaded_again(files):
    dev = player_device()
    push(dev, [files["Promo Video.mp4"]])
    pushes_before = len([c for c in dev.history if c.startswith("md5sum") and ".tmp" in c])
    r = push(dev, [files["second.mp4"], files["Promo Video.mp4"]])   # reorder + add
    assert r.outcome is Outcome.OK, r.message
    assert content_names(dev) == ["01_second.mp4", "02_Promo_Video.mp4"]
    assert any("Already on the screen" in l for l in r.logs)
    staged_md5 = [c for c in dev.history if c.startswith("md5sum") and ".tmp" in c]
    assert len(staged_md5) - pushes_before == 1   # only second.mp4 was uploaded


def test_same_file_twice_in_playlist(files):
    dev = player_device()
    push(dev, [files["Promo Video.mp4"]])
    r = push(dev, [files["Promo Video.mp4"], files["poster.jpg"], files["Promo Video.mp4"]])
    assert r.outcome is Outcome.OK, r.message
    assert content_names(dev) == ["01_Promo_Video.mp4", "02_poster.jpg", "03_Promo_Video.mp4"]


def test_player_not_installed(files):
    dev = player_device()
    dev.player_installed = False
    r = push(dev, [files["second.mp4"]])
    assert r.outcome is Outcome.FAILED
    assert "Set up screen" in r.message


def test_checksum_mismatch_leaves_screen_unchanged(files):
    dev = player_device()
    push(dev, [files["Promo Video.mp4"]])
    dev.corrupt_push = True
    r = push(dev, [files["second.mp4"]])
    assert r.outcome is Outcome.FAILED and "damaged" in r.message
    assert content_names(dev) == ["01_Promo_Video.mp4"]
    assert dev.files_in(PLAYER_STAGING) == []


def test_offline_during_upload_leaves_screen_unchanged(files):
    dev = player_device()
    push(dev, [files["Promo Video.mp4"]])
    dev.offline_during_push = True
    r = push(dev, [files["second.mp4"]])
    assert r.outcome is Outcome.FAILED and "Upload" in r.message
    dev.online = True
    assert content_names(dev) == ["01_Promo_Video.mp4"]


def test_not_enough_space(files):
    dev = player_device(capacity=20 * MB)  # 0.6 MB file + 20 MB margin does not fit
    r = push(dev, [files["Promo Video.mp4"]])
    assert r.outcome is Outcome.FAILED and "Not enough space" in r.message
    assert content_names(dev) == []


def test_player_reports_broken_file(files):
    dev = player_device()
    dev.player_broken = {"02_poster.jpg"}
    r = push(dev, [files["second.mp4"], files["poster.jpg"]])
    assert r.outcome is Outcome.UNCONFIRMED
    assert "02_poster.jpg" in r.message


def test_player_not_running_gets_started(files):
    dev = player_device()
    dev.player_running = False
    r = push(dev, [files["second.mp4"]])
    assert r.outcome is Outcome.OK, r.message
    assert any(c.startswith("am start -n com.signage.player") for c in dev.history)


def test_player_options_written(files):
    dev = player_device()
    r = push(dev, [files["second.mp4"]], PlayerOptions(rotation=90, image_seconds=7, scale="fill", volume=0))
    assert r.outcome is Outcome.OK
    cfg = dev.files["/sdcard/Android/data/com.signage.player/files/config.properties"].decode()
    assert "rotation=90" in cfg and "image_seconds=7" in cfg and "scale=fill" in cfg and "volume=0" in cfg


def test_other_files_in_content_removed_but_not_folders(files):
    dev = player_device()
    dev.put(C + "/stray.txt", b"x")
    dev.dirs.add(C + "/subdir")
    r = push(dev, [files["second.mp4"]])
    assert r.outcome is Outcome.OK
    assert content_names(dev) == ["01_second.mp4"]
    assert C + "/subdir" in dev.dirs


def test_rejects_duplicate_device_names(files, tmp_path):
    a = item(files["second.mp4"])
    b = item(files["second.mp4"])
    a.device_name = b.device_name = "same.mp4"
    with pytest.raises(ValueError):
        PlayerContentPipeline(FakeAdb(player_device()), "x", "1.2.3.4", [a, b], Settings())


# ------------------------------------------------------------ setup / restore

@pytest.fixture
def apk(tmp_path):
    p = tmp_path / "SignagePlayer.apk"
    p.write_bytes(b"PK fake apk")
    return str(p)


def test_setup_screen(apk):
    dev = FakeDevice(files={})
    clock = Clock()
    r = setup_screen(FakeAdb(dev), dev.serial, apk, PlayerOptions(rotation=270), sleep=clock.sleep, wait_seconds=5)
    assert r.ok, r.message
    assert dev.player_installed and dev.player_running
    assert dev.home == "com.signage.player/.MainActivity"
    assert dev.packages == {"tv.yunbiao.yblauncher": "disabled-user", "com.ideafactory.client": "disabled-user"}
    assert "rotation=270" in dev.files[PLAYER_CONFIG].decode()


def test_setup_install_failure_leaves_xiaoda_alone(apk):
    dev = FakeDevice(files={}, install_fails=True)
    r = setup_screen(FakeAdb(dev), dev.serial, apk, PlayerOptions(), sleep=lambda s: None, wait_seconds=1)
    assert not r.ok and "Installing" in r.message
    assert dev.packages["com.ideafactory.client"] == "enabled"
    assert dev.home.startswith("tv.yunbiao")


def test_setup_missing_apk():
    dev = FakeDevice(files={})
    r = setup_screen(FakeAdb(dev), dev.serial, "", PlayerOptions(), sleep=lambda s: None)
    assert not r.ok and "not found" in r.message
    assert dev.history == []


def test_restore_xiaoda(apk):
    dev = FakeDevice(files={})
    adb = FakeAdb(dev)
    setup_screen(adb, dev.serial, apk, PlayerOptions(), sleep=lambda s: None, wait_seconds=2)
    r = restore_xiaoda(adb, dev.serial)
    assert r.ok, r.message
    assert dev.packages == {"tv.yunbiao.yblauncher": "enabled", "com.ideafactory.client": "enabled"}
    assert dev.home == "tv.yunbiao.yblauncher/.Launcher"
    assert not dev.player_running


def test_upload_text():
    from signage_pusher.player_pipeline import upload_text
    MB = 1024 * 1024
    assert upload_text("Uploading 1/1", 0, 80 * MB, 0.5) == "Uploading 1/1: 0% (0.0 of 80.0 MB)"
    t = upload_text("Uploading 1/2", 40 * MB, 80 * MB, 10)
    assert t == "Uploading 1/2: 50% (40.0 of 80.0 MB, 4.0 MB/s, about 10 s left)"
    assert "about 1 min 40 s left" in upload_text("Uploading 1/1", 10 * MB, 110 * MB, 10)
