import sys

import pytest

from signage_pusher import live_view
from signage_pusher.live_view import LiveViewOptions, build_command, build_env, launch
from signage_pusher.models import Settings, Screen, Store

from .fake_adb import FakeAdb, FakeDevice


def test_default_command():
    cmd = build_command("scrcpy.exe", "192.168.2.30:5555", "Lobby", LiveViewOptions())
    assert cmd[0] == "scrcpy.exe"
    assert "--serial=192.168.2.30:5555" in cmd
    assert "--window-title=Lobby" in cmd
    assert "--no-audio" in cmd
    assert "--max-size=1280" in cmd
    assert not any(a.startswith("--display-orientation") for a in cmd)
    assert "--no-control" not in cmd


def test_rotation_view_only_full_size():
    cmd = build_command("s", "X", "T", LiveViewOptions(rotation=90, view_only=True, max_size=0, always_on_top=True))
    assert "--display-orientation=90" in cmd
    assert "--no-control" in cmd
    assert "--always-on-top" in cmd
    assert not any(a.startswith("--max-size") for a in cmd)


def test_bad_rotation():
    with pytest.raises(ValueError):
        build_command("s", "X", "T", LiveViewOptions(rotation=45))


def test_env_points_scrcpy_at_our_adb():
    assert build_env(r"C:\tools\adb.exe")["ADB"] == r"C:\tools\adb.exe"


def test_missing_scrcpy(tmp_path):
    h = launch(FakeAdb(FakeDevice()), str(tmp_path / "nope.exe"), "", "192.168.1.10", "T", LiveViewOptions(), tmp_path)
    assert not h.running and "not found" in h.error


def test_unreachable_screen(tmp_path):
    exe = tmp_path / "scrcpy.exe"
    exe.write_text("")
    h = launch(FakeAdb(FakeDevice(connectable=False)), str(exe), "", "192.168.1.10", "T", LiveViewOptions(), tmp_path)
    assert not h.running and "Can't reach" in h.error


def test_immediate_exit_is_reported(tmp_path, monkeypatch):
    # Stand in for scrcpy with a Python process that prints an error and exits.
    script = tmp_path / "fake_scrcpy.py"
    script.write_text("import sys; print('ERROR: Could not find any ADB device'); sys.exit(1)")
    exe = tmp_path / "scrcpy.exe"
    exe.write_text("")
    monkeypatch.setattr(live_view, "build_command", lambda *a, **k: [sys.executable, str(script)])
    h = launch(FakeAdb(FakeDevice()), str(exe), "", "192.168.1.10", "T", LiveViewOptions(), tmp_path / "logs",
               startup_wait=10)
    assert not h.running
    assert "Could not find any ADB device" in h.error


def test_still_running_is_success(tmp_path, monkeypatch):
    script = tmp_path / "fake_scrcpy.py"
    script.write_text("import time; time.sleep(30)")
    exe = tmp_path / "scrcpy.exe"
    exe.write_text("")
    monkeypatch.setattr(live_view, "build_command", lambda *a, **k: [sys.executable, str(script)])
    h = launch(FakeAdb(FakeDevice()), str(exe), "", "192.168.1.10", "T", LiveViewOptions(), tmp_path / "logs",
               startup_wait=1)
    try:
        assert h.running and h.error == ""
    finally:
        h.process.kill()
        h.process.wait()


def test_rotation_saved_per_screen(tmp_path):
    st = Store(tmp_path)
    st.screens.append(Screen("Lobby", "192.168.1.20", live_rotation=90))
    st.save_screens()
    assert Store(tmp_path).screens[0].live_rotation == 90
