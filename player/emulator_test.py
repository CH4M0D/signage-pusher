"""End-to-end test of the player on an Android EMULATOR (never a real screen).

    python emulator_test.py --media <folder with test files> [--serial emulator-5554]

The media folder needs: "Video A.mp4", video_b.mp4, portrait.mp4, image1.jpg, image2.png.
Each step pushes content the way the PC app will (upload to a staging file, then
rename into the content folder) and checks status.json and a screenshot.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from signage_pusher.adb_client import AdbClient, find_adb, q  # noqa: E402

PKG = "com.signage.player"
FILES = f"/sdcard/Android/data/{PKG}/files"
CONTENT = f"{FILES}/content"
STAGING = f"{FILES}/incoming.tmp"
APK = Path(__file__).resolve().parent / "build" / "SignagePlayer.apk"

results: list[tuple[str, bool, str]] = []


class Dev:
    def __init__(self, serial: str, shots: Path):
        if not serial.startswith("emulator-"):
            sys.exit(f"Refusing to run on {serial}: this test only runs on an emulator.")
        self.serial = serial
        self.adb = AdbClient(find_adb())
        self.shots = shots
        shots.mkdir(parents=True, exist_ok=True)

    def sh(self, cmd: str, timeout: float = 30) -> str:
        return self.adb.shell(self.serial, cmd, timeout=timeout).output

    def status(self) -> dict:
        try:
            return json.loads(self.sh(f"cat {q(FILES + '/status.json')}"))
        except ValueError:
            return {}

    def push_content(self, local: Path, name: str | None = None) -> None:
        """Upload to staging, then rename into place: the player never sees a half file."""
        name = name or local.name
        res = self.adb.push(self.serial, str(local), STAGING, timeout=120)
        assert res.ok, res.output
        self.sh(f"mv {q(STAGING)} {q(CONTENT + '/' + name)}")

    def clear_content(self) -> None:
        for line in self.sh(f"ls -1 {q(CONTENT + '/')}").splitlines():
            line = line.strip()
            if line and "No such file" not in line:
                self.sh(f"rm -f {q(CONTENT + '/' + line)}")

    def write_config(self, text: str) -> None:
        self.sh(f"printf %s {q(text)} > {q(FILES + '/config.properties')}")

    def screenshot(self, label: str) -> Path:
        _, data = self.adb.exec_out(self.serial, "screencap -p")
        p = self.shots / f"{label}.png"
        p.write_bytes(data)
        return p

    def wait_for(self, pred, timeout: float = 20, poll: float = 1.0) -> dict:
        end = time.monotonic() + timeout
        st = {}
        while time.monotonic() < end:
            st = self.status()
            if st and pred(st):
                return st
            time.sleep(poll)
        return st


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


def current_name(st: dict) -> str:
    return (st.get("current") or {}).get("name", "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default="emulator-5554")
    ap.add_argument("--media", required=True)
    ap.add_argument("--shots", default=str(Path(__file__).resolve().parent / "build" / "emulator-shots"))
    args = ap.parse_args()
    media = Path(args.media)
    d = Dev(args.serial, Path(args.shots))

    # 0. install / update, become home app
    r = d.adb.run(["-s", d.serial, "install", "-r", str(APK)], timeout=120)
    check("install", "Success" in r.output, r.output.strip())
    d.sh(f"cmd package set-home-activity {PKG}/.MainActivity")
    d.sh(f"mkdir -p {q(CONTENT)}")
    d.clear_content()
    d.sh(f"rm -f {q(FILES + '/config.properties')}")
    time.sleep(2)
    d.sh(f"am start -n {PKG}/.MainActivity")
    st = d.wait_for(lambda s: s.get("state") == "idle")
    check("starts idle with no content", st.get("state") == "idle", str(st.get("state")))

    # 1. first video
    d.push_content(media / "Video A.mp4")
    st = d.wait_for(lambda s: current_name(s) == "Video A.mp4")
    check("picks up a new video by itself", current_name(st) == "Video A.mp4", current_name(st))
    d.screenshot("1_video_a")
    time.sleep(10)
    st = d.status()
    check("single video keeps looping", st.get("state") == "playing" and current_name(st) == "Video A.mp4"
          and not st.get("errors"), json.dumps(st)[:300])

    # 2. replace: new video in, old video out, no blank in between
    d.push_content(media / "video_b.mp4")
    d.sh(f"rm -f {q(CONTENT + '/Video A.mp4')}")
    st = d.wait_for(lambda s: s.get("playlist") == ["video_b.mp4"] and current_name(s) == "video_b.mp4")
    check("replacing the video switches to the new one", current_name(st) == "video_b.mp4", current_name(st))
    d.screenshot("2_video_b")

    # 3. two videos loop in turn
    d.push_content(media / "Video A.mp4")
    st = d.wait_for(lambda s: len(s.get("playlist", [])) == 2)
    check("two videos form a playlist (sorted by name)", st.get("playlist") == ["Video A.mp4", "video_b.mp4"],
          str(st.get("playlist")))
    seen = set()
    end = time.monotonic() + 30
    while time.monotonic() < end and len(seen) < 2:
        seen.add(current_name(d.status()))
        time.sleep(1)
    check("both videos play in turn", {"Video A.mp4", "video_b.mp4"} <= seen, str(seen))

    # 4. half-uploaded and junk files are ignored, a broken file is skipped
    d.sh(f"echo partial > {q(CONTENT + '/next.mp4.tmp')}")
    d.sh(f"echo notes > {q(CONTENT + '/readme.txt')}")
    d.sh(f"echo 'this is not a video' > {q(CONTENT + '/broken.mp4')}")
    st = d.wait_for(lambda s: "broken.mp4" in s.get("playlist", []))
    check(".tmp and .txt files are ignored", "next.mp4.tmp" not in st.get("playlist", [])
          and "readme.txt" not in st.get("playlist", []), str(st.get("playlist")))
    st = d.wait_for(lambda s: any("broken.mp4" in e for e in s.get("errors", [])), timeout=40)
    check("a broken file is skipped and reported", any("broken.mp4" in e for e in st.get("errors", [])),
          str(st.get("errors")))
    time.sleep(3)
    st = d.status()
    check("playback continues after a broken file", st.get("state") == "playing", str(st.get("state")))
    d.clear_content()

    # 5. image slideshow
    d.write_config("image_seconds=3\n")
    d.push_content(media / "image1.jpg")
    d.push_content(media / "image2.png")
    st = d.wait_for(lambda s: len(s.get("playlist", [])) == 2)
    seen = set()
    end = time.monotonic() + 15
    while time.monotonic() < end and len(seen) < 2:
        seen.add(current_name(d.status()))
        time.sleep(0.5)
    check("image slideshow changes images", {"image1.jpg", "image2.png"} <= seen, str(seen))
    d.screenshot("5_slideshow")

    # 6. mixed images and video
    d.push_content(media / "video_b.mp4")
    seen = set()
    end = time.monotonic() + 30
    while time.monotonic() < end and len(seen) < 3:
        seen.add(current_name(d.status()))
        time.sleep(0.5)
    check("mixed images and video play in turn", {"image1.jpg", "image2.png", "video_b.mp4"} <= seen, str(seen))
    d.clear_content()

    # 7. rotation for a portrait-mounted screen
    d.write_config("rotation=90\n")
    d.push_content(media / "portrait.mp4")
    st = d.wait_for(lambda s: current_name(s) == "portrait.mp4" and s.get("rotation") == 90)
    check("rotation setting applied", st.get("rotation") == 90 and current_name(st) == "portrait.mp4", str(st)[:200])
    time.sleep(2)
    d.screenshot("7_rotation_90")
    d.write_config("")
    d.wait_for(lambda s: s.get("rotation") == 0)

    # 8. reload broadcast
    before = d.status().get("current", {}) or {}
    d.sh(f"am broadcast -a {PKG}.RELOAD -p {PKG}")
    st = d.wait_for(lambda s: (s.get("current") or {}).get("started_at") != before.get("started_at"))
    check("reload broadcast restarts playback", (st.get("current") or {}).get("started_at") != before.get("started_at"))

    # 9. crash recovery: kill the process, it must come back
    d.adb.run(["-s", d.serial, "root"], timeout=20)
    time.sleep(3)
    pid = d.sh(f"pidof {PKG}").strip()
    d.sh(f"kill -9 {pid}")
    time.sleep(1)
    # The watchdog alarm fires about once a minute.
    st = d.wait_for(lambda s: s.get("state") == "playing" and d.sh(f"pidof {PKG}").strip() not in ("", pid),
                    timeout=150, poll=3)
    newpid = d.sh(f"pidof {PKG}").strip()
    check("comes back after being killed", newpid not in ("", pid) and st.get("state") == "playing",
          f"old {pid} new {newpid}")

    # 10. reboot: starts by itself and resumes the content
    d.adb.reboot(d.serial)
    time.sleep(5)
    d.adb.run(["-s", d.serial, "wait-for-device"], timeout=180)
    end = time.monotonic() + 180
    while time.monotonic() < end:
        if d.sh("getprop sys.boot_completed").strip() == "1":
            break
        time.sleep(2)
    st = d.wait_for(lambda s: s.get("state") == "playing" and current_name(s) == "portrait.mp4", timeout=90)
    check("starts by itself after reboot and plays", current_name(st) == "portrait.mp4", str(st)[:200])
    d.screenshot("10_after_reboot")

    ok = sum(1 for _, good, _ in results if good)
    print(f"\n{ok}/{len(results)} checks passed. Screenshots in {args.shots}")
    sys.exit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    main()
