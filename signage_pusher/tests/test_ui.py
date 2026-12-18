"""Drives the real main window against the fake device, without a display."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from signage_pusher.models import Screen, Store  # noqa: E402
from signage_pusher.ui import main_window as mw  # noqa: E402

from .fake_adb import FakeAdb, FakeDevice  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialogs(monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2] if len(a) > 2 else ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append("WARN " + (a[2] if len(a) > 2 else "")))
    return shown


def wait(app, cond, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def make(tmp_path, app, devices):
    store = Store(tmp_path / "cfg")
    store.settings.playback_timeout = 5
    for name, dev in devices:
        store.screens.append(Screen(name, dev.serial))
    adb = FakeAdb(*[d for _, d in devices])
    win = mw.MainWindow(store, adb_factory=lambda path: adb)
    return store, win


def player_dev(serial):
    d = FakeDevice(serial=serial, files={}, player_installed=True, player_running=True)
    d.dirs.update({"/sdcard/Android", "/sdcard/Android/data", "/sdcard/Android/data/com.signage.player",
                   "/sdcard/Android/data/com.signage.player/files"})
    return d


def test_status_refresh_shows_rows(tmp_path, app, dialogs):
    a, b = player_dev("10.0.0.1:5555"), FakeDevice(serial="10.0.0.2:5555", connectable=False)
    store, win = make(tmp_path, app, [("Mall", a), ("Airport", b)])
    assert win.table.rowCount() == 2
    assert wait(app, lambda: "Online" in win.table.item(0, mw.COL_STATUS).text()
                and "Offline" in win.table.item(1, mw.COL_STATUS).text())
    assert "idle" in win.table.item(0, mw.COL_STATUS).text()
    assert win.table.item(0, mw.COL_FREE).text().endswith("GB")
    win.close()


def test_push_from_ui(tmp_path, app, dialogs):
    dev = player_dev("10.0.0.1:5555")
    store, win = make(tmp_path, app, [("Mall", dev)])
    video = tmp_path / "Summer Promo.mp4"
    video.write_bytes(b"VIDEO" * 100_000)
    s = store.screens[0]
    s.content = [str(video)]
    s.player_rotation = 90
    win.table.selectRow(0)
    win.push_current()
    assert wait(app, lambda: not win.jobs and s.last_result != "")
    assert s.last_result.startswith("ok"), s.last_result
    assert dev.files_in("/sdcard/Android/data/com.signage.player/files/content") == \
        ["/sdcard/Android/data/com.signage.player/files/content/01_Summer_Promo.mp4"]
    assert "rotation=90" in dev.files["/sdcard/Android/data/com.signage.player/files/config.properties"].decode()
    assert any("Push finished" in str(x) or "Playing" in str(x) for x in dialogs)
    assert wait(app, lambda: win.table.item(0, mw.COL_PLAYING).text() == "Summer_Promo.mp4")
    assert win.panel_bar.value() == 100
    # saved between sessions
    assert Store(tmp_path / "cfg").screens[0].last_result.startswith("ok")
    assert (store.logs_dir).glob("*.log")
    win.close()


def test_push_checked_pushes_each_screen_its_own_content(tmp_path, app, dialogs):
    a, b = player_dev("10.0.0.1:5555"), player_dev("10.0.0.2:5555")
    store, win = make(tmp_path, app, [("A", a), ("B", b)])
    va, vb = tmp_path / "a.mp4", tmp_path / "b.jpg"
    va.write_bytes(b"A" * 50_000)
    vb.write_bytes(b"B" * 50_000)
    store.screens[0].content = [str(va)]
    store.screens[1].content = [str(vb)]
    win.push_checked()
    assert wait(app, lambda: all(s.last_result for s in store.screens) and not win.jobs)
    assert [p.rsplit("/", 1)[1] for p in a.files_in("/sdcard/Android/data/com.signage.player/files/content")] \
        == ["01_a.mp4"]
    assert [p.rsplit("/", 1)[1] for p in b.files_in("/sdcard/Android/data/com.signage.player/files/content")] \
        == ["01_b.jpg"]
    win.close()


def test_push_without_player_reports_setup_needed(tmp_path, app, dialogs):
    dev = FakeDevice(serial="10.0.0.1:5555", files={})
    store, win = make(tmp_path, app, [("Mall", dev)])
    v = tmp_path / "x.mp4"
    v.write_bytes(b"x" * 1000)
    store.screens[0].content = [str(v)]
    win.table.selectRow(0)
    win.push_current()
    assert wait(app, lambda: store.screens[0].last_result != "")
    assert store.screens[0].last_result.startswith("failed") and "Set up screen" in store.screens[0].last_result
    win.close()


def test_screenshot_and_setup(tmp_path, app, dialogs, monkeypatch):
    dev = FakeDevice(serial="10.0.0.1:5555", files={})
    store, win = make(tmp_path, app, [("Mall", dev)])
    apk = tmp_path / "SignagePlayer.apk"
    apk.write_bytes(b"PK")
    store.settings.player_apk_path = str(apk)
    win.table.selectRow(0)
    win.take_screenshot()
    assert wait(app, lambda: store.screens[0].id in win.screenshots)
    monkeypatch.setattr(mw.workers, "setup_screen",
                        lambda adb, address, apk, opts, pkgs, log: __import__(
                            "signage_pusher.device_setup", fromlist=["x"]).setup_screen(
                            adb, address, apk, opts, pkgs, log=log, sleep=lambda s: None, wait_seconds=1))
    win.setup_current()
    assert wait(app, lambda: not win.jobs and dev.player_installed and "Online" in
                win.table.item(0, mw.COL_STATUS).text())
    assert dev.home.startswith("com.signage.player")
    win.close()


def test_add_and_reorder_content(tmp_path, app, dialogs, monkeypatch):
    dev = player_dev("10.0.0.1:5555")
    store, win = make(tmp_path, app, [("Mall", dev)])
    files = []
    for n in ("one.mp4", "two.jpg", "three.png"):
        p = tmp_path / n
        p.write_bytes(b"1")
        files.append(str(p))
    monkeypatch.setattr(mw.QFileDialog, "getOpenFileNames", lambda *a, **k: (files, ""))
    win.table.selectRow(0)
    win.add_content()
    s = store.screens[0]
    assert [os.path.basename(p) for p in s.content] == ["one.mp4", "two.jpg", "three.png"]
    win.content_list.setCurrentRow(2)
    win.move_content(-1)
    assert [os.path.basename(p) for p in s.content] == ["one.mp4", "three.png", "two.jpg"]
    win.content_list.setCurrentRow(0)
    win.content_list.item(0).setSelected(True)
    win.remove_content()
    assert [os.path.basename(p) for p in s.content] == ["three.png", "two.jpg"]
    win.rotation.setCurrentIndex(win.rotation.findData(270))
    assert s.player_rotation == 270
    win.close()


def test_close_drops_all_connections(tmp_path, app, dialogs):
    dev = player_dev("10.0.0.1:5555")
    store, win = make(tmp_path, app, [("Mall", dev)])
    adb = win.adb()
    assert wait(app, lambda: "Online" in win.table.item(0, mw.COL_STATUS).text())
    assert adb.connected
    win.close()
    assert not adb.connected
    assert getattr(adb, "server_killed", False)


def test_status_saves_id_and_refresh_ips_follows_a_move(tmp_path, app, dialogs):
    dev = player_dev("10.0.0.1:5555")
    store, win = make(tmp_path, app, [("Mall", dev)])
    s = store.screens[0]
    assert wait(app, lambda: s.device_id == dev.android_id)
    # the router hands the screen a new address
    adb = win.adb()
    moved = player_dev("10.0.0.77:5555")
    moved.android_id = dev.android_id
    adb.devices = {moved.serial: moved}
    win.refresh_ips()
    assert wait(app, lambda: not win._ip_pending)
    assert s.address == "10.0.0.77:5555"
    assert Store(tmp_path / "cfg").screens[0].address == "10.0.0.77:5555"
    assert any("IP changed" in str(x) for x in dialogs)
    assert wait(app, lambda: "Online" in win.table.item(0, mw.COL_STATUS).text())
    assert win.table.item(0, mw.COL_ADDR).text() == "10.0.0.77:5555"
    win.close()


def test_push_refused_when_a_different_screen_has_the_ip(tmp_path, app, dialogs):
    dev = player_dev("10.0.0.1:5555")
    store, win = make(tmp_path, app, [("Mall", dev)])
    s = store.screens[0]
    s.device_id = "0000aaaa1111"          # saved ID of the real Mall screen
    video = tmp_path / "a.mp4"
    video.write_bytes(b"V" * 1000)
    s.content = [str(video)]
    win.table.selectRow(0)
    win.push_current()
    assert wait(app, lambda: not win.jobs and s.last_result != "")
    assert "different screen" in s.last_result
    assert not dev.files_in("/sdcard/Android/data/com.signage.player/files/content")
    win.close()
