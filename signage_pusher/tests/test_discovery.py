"""Finding a screen again after its IP changed (fake devices, no network)."""

from signage_pusher import discovery as dz

from .fake_adb import FakeAdb, FakeDevice


def ident_of(dev):
    return dz.Identity(dev.android_id, list(dev.macs))


def find(adb, address, saved, keep=lambda _: False):
    return dz.find_screen(adb, address, saved, probe=adb.port_open, keep=keep)


def test_parse_identity_real_output():
    out = "3f2a9c71d08e5b4\n02:11:22:33:44:55\n02:66:77:88:99:aa\n"
    i = dz.parse_identity(out)
    assert i.android_id == "3f2a9c71d08e5b4"
    assert i.macs == ["02:11:22:33:44:55", "02:66:77:88:99:aa"]
    assert dz.parse_identity("null\n00:00:00:00:00:00\n").known is False


def test_matching_prefers_android_id_then_mac():
    a = dz.Identity("abc123", ["02:11:22:33:44:55"])
    assert a.matches("abc123", [])
    assert not a.matches("ffff99", ["02:11:22:33:44:55"])     # IDs differ: different device
    assert dz.Identity("", ["02:11:22:33:44:55"]).matches("abc123", ["02:11:22:33:44:55"])
    assert not dz.Identity().matches("abc123", [])


def test_subnet_hosts_nearest_first():
    hosts = dz.subnet_hosts("192.168.1.20")
    assert len(hosts) == 254 and hosts[0] == "192.168.1.20" and set(hosts[1:3]) == {"192.168.1.19", "192.168.1.21"}
    assert "192.168.1.0" not in hosts and "192.168.1.255" not in hosts
    assert dz.subnet_hosts("screen.local") == [] and dz.subnet_hosts("300.1.1.1") == []


def test_same_ip():
    dev = FakeDevice(serial="192.168.1.20:5555")
    r = find(FakeAdb(dev), "192.168.1.20:5555", ident_of(dev))
    assert r.status == "same" and r.address == "192.168.1.20:5555"


def test_first_time_learns_id():
    dev = FakeDevice(serial="192.168.1.20:5555", macs=["02:11:22:33:44:55"])
    r = find(FakeAdb(dev), "192.168.1.20:5555", dz.Identity())
    assert r.status == "same" and r.identity.android_id == dev.android_id


def test_moved_and_old_address_offline():
    saved = ident_of(FakeDevice(serial="192.168.1.20:5555"))
    moved = FakeDevice(serial="192.168.1.67:5555", android_id=saved.android_id)
    stranger = FakeDevice(serial="192.168.1.50:5555")
    adb = FakeAdb(moved, stranger)
    r = find(adb, "192.168.1.20:5555", saved)
    assert r.status == "moved" and r.address == "192.168.1.67:5555"
    assert r.others == ["192.168.1.50"]
    assert "192.168.1.50:5555" in adb.disconnected          # strangers are let go
    assert stranger.history == [dz.IDENTITY_CMD]              # only the read-only ID query


def test_moved_keeps_address_style_without_port():
    saved = dz.Identity("aaa111", [])
    adb = FakeAdb(FakeDevice(serial="10.0.0.9:5555", android_id="aaa111"))
    assert find(adb, "10.0.0.5", saved).address == "10.0.0.9"


def test_another_device_took_the_old_ip():
    saved = dz.Identity("aaa111", [])
    imposter = FakeDevice(serial="192.168.1.20:5555", android_id="bbb222")
    real = FakeDevice(serial="192.168.1.80:5555", android_id="aaa111")
    adb = FakeAdb(imposter, real)
    r = find(adb, "192.168.1.20:5555", saved)
    assert r.status == "moved" and r.address == "192.168.1.80:5555"


def test_keep_connections_of_other_listed_screens():
    saved = dz.Identity("aaa111", [])
    other = FakeDevice(serial="192.168.1.50:5555")
    adb = FakeAdb(other, FakeDevice(serial="192.168.1.90:5555", android_id="aaa111"))
    find(adb, "192.168.1.20:5555", saved, keep=lambda s: s == "192.168.1.50:5555")
    assert "192.168.1.50:5555" not in getattr(adb, "disconnected", [])


def test_not_found():
    saved = dz.Identity("aaa111", [])
    r = find(FakeAdb(FakeDevice(serial="192.168.1.50:5555")), "192.168.1.20:5555", saved)
    assert r.status == "not_found" and "192.168.1.x" in r.message


def test_offline_without_saved_id():
    r = find(FakeAdb(FakeDevice(serial="192.168.1.50:5555")), "192.168.1.20:5555", dz.Identity())
    assert r.status == "no_id"


def test_usb_serial_is_not_searched():
    assert find(FakeAdb(), "emulator-5554", dz.Identity("a1b2c3", [])).status == "not_network"
