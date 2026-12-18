import pytest

from signage_pusher import device_ops as ops

# ------------------------------------------------------------------ df

DF_TOYBOX = """Filesystem     1K-blocks    Used Available Use% Mounted on
/data/media     26657844 2652744  24005100  10% /mnt/runtime/write/emulated
"""  # captured from the real screen (Android 9)

DF_TOOLBOX = """Filesystem               Size     Used     Free   Blksize
/mnt/sdcard              5.6G     1.2G     4.4G   4096
"""

DF_WRAPPED = """Filesystem           1K-blocks      Used Available Use% Mounted on
/dev/fuse/some/really/long/device/name
                       3096880    2096880   1000000  68% /storage/emulated
"""

DF_BUSYBOX = """Filesystem                Size      Used Available Use% Mounted on
/dev/block/mmcblk0p9      2.4G      1.1G      1.3G  46% /data
"""

DF_ERROR_THEN_DATA = """df: /mnt/secure: Permission denied
Filesystem     1K-blocks    Used Available Use% Mounted on
/data/media       100000   50000     50000  50% /storage/emulated
"""


def test_df_toybox():
    assert ops.parse_df_available(DF_TOYBOX) == 24005100 * 1024


def test_df_toolbox_suffixes():
    assert ops.parse_df_available(DF_TOOLBOX) == int(4.4 * 1024 ** 3)


def test_df_wrapped_line():
    assert ops.parse_df_available(DF_WRAPPED) == 1000000 * 1024


def test_df_busybox_human():
    assert ops.parse_df_available(DF_BUSYBOX) == int(1.3 * 1024 ** 3)


def test_df_error_line_before_header():
    assert ops.parse_df_available(DF_ERROR_THEN_DATA) == 50000 * 1024


@pytest.mark.parametrize("text", ["", "df: /sdcard: No such file or directory", "garbage\nlines"])
def test_df_unreadable(text):
    assert ops.parse_df_available(text) is None


# ------------------------------------------------------------------ ls

LS_TOYBOX = """total 252
drwxrwx--x 9 root sdcard_rw   4096 2025-07-22 20:21 .
drwxrwx--x 4 root sdcard_rw   4096 2025-07-22 20:21 ..
drwxrwx--x 2 root sdcard_rw   4096 2025-07-22 20:21 local
-rw-rw---- 1 root sdcard_rw 228146 2026-12-18 13:09 readme.png
-rw-rw---- 1 root sdcard_rw 52428800 2026-12-18 13:09 my promo video.mp4
lrwxrwxrwx 1 root root          21 2026-12-18 13:09 link -> /sdcard/somewhere
"""

LS_TOOLBOX = """drwxrwx--- root     sdcard_r          2014-01-01 12:00 sub
-rw-rw---- root     sdcard_r 10485760 2014-01-01 12:00 old.mp4
"""

LS_BUSYBOX = """-rw-rw----    1 root     sdcard_rw  1048576 Dec 18 13:09 clip.mp4
drwxrwx---    2 root     sdcard_rw     4096 Jan  1  2020 dir
"""


def test_ls_toybox():
    entries = ops.parse_ls(LS_TOYBOX)
    names = {e.name: e for e in entries}
    assert set(names) == {"local", "readme.png", "my promo video.mp4", "link"}
    assert names["local"].is_dir
    assert names["readme.png"].is_file and names["readme.png"].size == 228146
    assert names["my promo video.mp4"].size == 52428800
    assert names["link"].kind == "link" and names["link"].link_target == "/sdcard/somewhere"


def test_ls_toolbox_no_link_count():
    entries = ops.parse_ls(LS_TOOLBOX)
    files = [e for e in entries if e.is_file]
    assert [(f.name, f.size) for f in files] == [("old.mp4", 10485760)]


def test_ls_busybox_month_dates():
    entries = ops.parse_ls(LS_BUSYBOX)
    assert [(e.name, e.size, e.kind) for e in entries] == [("clip.mp4", 1048576, "file"), ("dir", 4096, "dir")]


def test_ls_empty_folder_real_output():
    assert ops.parse_ls("total 0\n") == []


def test_ls_missing_folder():
    out = "ls: /sdcard/yunbiao/row1_col1/: No such file or directory"
    assert ops.parse_ls(out) == []
    assert ops.is_missing_path_error(out)


# ------------------------------------------------------------------ md5 / stat / misc

def test_md5sum():
    assert ops.parse_md5sum("D41D8CD98F00B204E9800998ECF8427E  /sdcard/x.mp4\n") == "d41d8cd98f00b204e9800998ecf8427e"
    assert ops.parse_md5sum("/system/bin/sh: md5sum: not found") is None


def test_stat_size():
    assert ops.parse_stat_size("12345\n") == 12345
    assert ops.parse_stat_size("stat: '/x': No such file or directory") is None


def test_root_detection_real_output():
    real = ("uid=0(root) gid=0(root) groups=0(root),1004(input),1007(log) context=u:r:su:s0")
    assert ops.parse_is_root(real)
    assert not ops.parse_is_root("uid=2000(shell) gid=2000(shell) groups=2000(shell)")


def test_boot_completed():
    assert ops.parse_boot_completed("1\n")
    assert not ops.parse_boot_completed("\n")
    assert not ops.parse_boot_completed("0")


def test_packages():
    out = ("package:com.android.settings\npackage:tv.yunbiao.yblauncher\npackage:com.xiaoda.player\n"
           "package:com.ideafactory.client\n")
    assert ops.parse_packages(out) == ["com.ideafactory.client", "com.xiaoda.player", "tv.yunbiao.yblauncher"]


def test_connect():
    assert ops.parse_connect("connected to 192.168.3.40:5555")[0]
    assert ops.parse_connect("already connected to 192.168.3.40:5555")[0]
    assert not ops.parse_connect("failed to connect to '192.168.3.99:5555': Connection refused")[0]
    assert not ops.parse_connect("cannot connect to 1.2.3.4:5555: No route to host")[0]
    assert not ops.parse_connect("")[0]


def test_devices():
    out = "List of devices attached\n192.168.3.40:5555\tdevice\nABC123\toffline\n\n"
    assert ops.parse_devices(out) == {"192.168.3.40:5555": "device", "ABC123": "offline"}


def test_addresses():
    assert ops.serial_for("192.168.3.40") == "192.168.3.40:5555"
    assert ops.serial_for("192.168.3.40:5556") == "192.168.3.40:5556"
    assert ops.serial_for("R58M12ABCDE") == "R58M12ABCDE"
    assert ops.is_network_address("screen1.local")
    assert not ops.is_network_address("emulator-5554")


# ------------------------------------------------------------------ /proc fd

FD_LISTING = """/proc/1234/fd/:
total 0
lr-x------ 1 u0_a50 u0_a50 64 2026-12-18 13:09 0 -> /dev/null
lr-x------ 1 u0_a50 u0_a50 64 2026-12-18 13:09 45 -> /storage/emulated/0/yunbiao/row1_col1/new_video.mp4
lr-x------ 1 u0_a50 u0_a50 64 2026-12-18 13:09 46 -> /mnt/runtime/read/emulated/0/yunbiao/row1_col1/old video.mp4 (deleted)
lrwx------ 1 u0_a50 u0_a50 64 2026-12-18 13:09 47 -> socket:[12345]
"""


def test_fd_links_and_deleted():
    targets = ops.parse_fd_links(FD_LISTING)
    assert len(targets) == 4
    deleted = [t for t in targets if t.deleted]
    assert deleted[0].path.endswith("old video.mp4")


def test_check_fds_new_open_via_alias():
    check = ops.check_fds(ops.parse_fd_links(FD_LISTING), "/sdcard/yunbiao/row1_col1/new_video.mp4",
                          "/sdcard/yunbiao/row1_col1")
    assert check.new_open
    assert check.deleted_open and "old video.mp4" in check.deleted_open[0]


def test_check_fds_only_old():
    listing = "x 1 a b 64 2026-12-18 13:09 46 -> /data/media/0/yunbiao/row1_col1/old.mp4 (deleted)\n"
    check = ops.check_fds(ops.parse_fd_links(listing), "/sdcard/yunbiao/row1_col1/new.mp4", "/sdcard/yunbiao/row1_col1/")
    assert not check.new_open
    assert check.deleted_open


# ------------------------------------------------------------------ path safety

@pytest.mark.parametrize("bad", [
    "", "  ", "/", "/sdcard", "/sdcard/", "/storage", "/storage/emulated/0", "/storage/emulated/0/",
    "/data/local/tmp", "/system/media", "yunbiao/row1_col1", "/sdcard/../system",
    "/sdcard/yunbiao/*", "/sdcard/yunbiao/row?",
])
def test_target_folder_rejected(bad):
    with pytest.raises(ops.UnsafePathError):
        ops.check_target_folder(bad)


@pytest.mark.parametrize("good,expected", [
    ("/sdcard/yunbiao/row1_col1/", "/sdcard/yunbiao/row1_col1"),
    ("/storage/emulated/0/yunbiao/row1_col1", "/storage/emulated/0/yunbiao/row1_col1"),
])
def test_target_folder_accepted(good, expected):
    assert ops.check_target_folder(good) == expected


def test_staging_must_be_outside_target():
    with pytest.raises(ops.UnsafePathError):
        ops.check_staging_path("/sdcard/yunbiao/row1_col1/_incoming.tmp", "/sdcard/yunbiao/row1_col1")
    with pytest.raises(ops.UnsafePathError):
        ops.check_staging_path("/storage/emulated/0/yunbiao/row1_col1/x.tmp", "/sdcard/yunbiao/row1_col1")
    with pytest.raises(ops.UnsafePathError):
        ops.check_staging_path("/data/local/tmp/x", "/sdcard/yunbiao/row1_col1")
    assert ops.check_staging_path("/sdcard/yunbiao/_incoming.tmp", "/sdcard/yunbiao/row1_col1") == \
        "/sdcard/yunbiao/_incoming.tmp"


# ------------------------------------------------------------------ names

@pytest.mark.parametrize("raw,clean", [
    ("My Promo (final).mp4", "My_Promo_final.mp4"),
    ("C:\\videos\\ad 2025.MP4", "ad_2025.MP4"),
    ("vidéo été.mp4", "vido_t.mp4"),
    ("'; rm -rf /.mp4", "video.mp4"),
    ("'; rm -rf x.mp4", "_rm_-rf_x.mp4"),
    (".hidden.mp4", "hidden.mp4"),
    ("$$$", "video.mp4"),
    (".mp4", "video.mp4"),
])
def test_sanitize_filename(raw, clean):
    assert ops.sanitize_filename(raw) == clean


def test_device_filename_fixed():
    assert ops.device_filename("Some Ad.mov", "fixed", "video") == "video.mov"
    assert ops.device_filename("Some Ad.mov", "original") == "Some_Ad.mov"


def test_logcat_mentions():
    log = "I/VideoPlayer: play /storage/emulated/0/yunbiao/row1_col1/new.mp4\n"
    assert ops.logcat_mentions(log, "new.mp4", "/sdcard/yunbiao/row1_col1") == "file"
    assert ops.logcat_mentions(log, "other.mp4", "/sdcard/yunbiao/row1_col1") == "folder"
    assert ops.logcat_mentions("", "new.mp4", "/sdcard/yunbiao/row1_col1") == ""


def test_png_signature():
    assert ops.is_png(b"\x89PNG\r\n\x1a\nrest")
    assert not ops.is_png(b"error: closed")


def test_check_fds_reports_other_videos_real_output():
    # captured from a screen that plays cloud content
    listing = ("lr-x------ 1 u0_a57 u0_a57 64 2026-12-18 14:36 193 -> /storage/emulated/0/touchquery/pagedata/"
               "11111111-2222-4333-8444-555555555555/aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee.mp4\n")
    check = ops.check_fds(ops.parse_fd_links(listing), "/sdcard/yunbiao/row1_col1/new.mp4", "/sdcard/yunbiao/row1_col1")
    assert not check.new_open
    assert check.other_videos_open and "touchquery" in check.other_videos_open[0]


def test_check_fds_real_local_layout_output():
    listing = ("lr-x------ 1 media audio 64 2026-12-18 10:33 25 -> /storage/emulated/0/yunbiao/row1_col1/promo 1.mp4\n"
               "lr-x------ 1 media audio 64 2026-12-18 10:33 26 -> /storage/emulated/0/yunbiao/row1_col1/promo 1.mp4\n")
    check = ops.check_fds(ops.parse_fd_links(listing), "/sdcard/yunbiao/row1_col1/promo 1.mp4", "/sdcard/yunbiao/row1_col1")
    assert check.new_open and not check.other_videos_open
