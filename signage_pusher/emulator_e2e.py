"""Run the PC app's real setup and push code against an Android EMULATOR.

    python -m signage_pusher.emulator_e2e --media <folder> [--serial emulator-5554]

Refuses to run on anything but an emulator. The emulator's own launcher plays the
part of Xiaoda (turned off by setup, turned back on by restore).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

from .adb_client import AdbClient, find_adb
from .device_setup import find_player_apk, player_status, restore_xiaoda, setup_screen
from .models import Settings
from .pipeline import Callbacks, Outcome
from .player_pipeline import ContentItem, PlayerContentPipeline, PlayerOptions, assign_device_names

STAND_IN_XIAODA = ("com.google.android.apps.nexuslauncher",)


def item(p: Path) -> ContentItem:
    data = p.read_bytes()
    return ContentItem(str(p), hashlib.md5(data).hexdigest(), len(data))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default="emulator-5554")
    ap.add_argument("--media", required=True)
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    if not a.serial.startswith("emulator-"):
        sys.exit(f"Refusing to run on {a.serial}: emulator only.")
    media = Path(a.media)
    adb = AdbClient(find_adb())
    log = print if a.verbose else (lambda s: None)
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  ({detail})"))

    # Start from a clean slate: player removed, stand-in launcher on.
    adb.run(["-s", a.serial, "uninstall", "com.signage.player"], timeout=60)
    for pkg in STAND_IN_XIAODA:
        adb.shell(a.serial, f"pm enable {pkg}")

    r = setup_screen(adb, a.serial, find_player_apk(), PlayerOptions(rotation=0, image_seconds=3),
                     xiaoda_packages=STAND_IN_XIAODA, log=log)
    check("set up screen", r.ok, r.message)
    print("     ", "; ".join(r.steps))
    state = adb.shell(a.serial, f"pm list packages -d").stdout
    check("stand-in Xiaoda turned off", all(p in state for p in STAND_IN_XIAODA), state)

    settings = Settings(playback_timeout=40)

    def push(files, opts=None):
        items = assign_device_names([item(media / f) for f in files])
        steps = []
        pipe = PlayerContentPipeline(adb, "Emulator", a.serial, items, settings, opts,
                                     Callbacks(step=steps.append, log=log))
        res = pipe.run()
        return res, steps

    res, steps = push(["Video A.mp4"])
    check("push one video", res.outcome is Outcome.OK, res.message)
    check("progress steps reported", any(s.startswith("Uploading") for s in steps), str(steps))
    check("screenshot returned", bool(res.screenshot))

    t = time.monotonic()
    res, _ = push(["video_b.mp4", "Video A.mp4"])
    check("replace with two videos (one reused)", res.outcome is Outcome.OK, res.message)
    print(f"      took {time.monotonic() - t:.1f}s")

    res, _ = push(["image1.jpg", "image2.png", "video_b.mp4"], PlayerOptions(image_seconds=3))
    check("slideshow + video", res.outcome is Outcome.OK, res.message)
    st = player_status(adb, a.serial)
    check("status lists exactly the new set",
          st and st.get("playlist") == ["01_image1.jpg", "02_image2.png", "03_video_b.mp4"], str(st))

    res, _ = push(["portrait.mp4"], PlayerOptions(rotation=90))
    check("rotation via player settings", res.outcome is Outcome.OK and player_status(adb, a.serial).get("rotation") == 90,
          res.message)
    if res.screenshot:
        out = Path(__file__).resolve().parent.parent / "player" / "build" / "emulator-shots" / "pc_push_rotation.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(res.screenshot)

    r = restore_xiaoda(adb, a.serial, xiaoda_packages=STAND_IN_XIAODA, log=log)
    check("restore Xiaoda", r.ok, r.message)
    state = adb.shell(a.serial, "pm list packages -d").stdout
    check("stand-in Xiaoda back on", not any(p in state for p in STAND_IN_XIAODA), state)

    # Leave the emulator set up with the player again for further manual testing.
    setup_screen(adb, a.serial, find_player_apk(), PlayerOptions(), xiaoda_packages=STAND_IN_XIAODA, log=log)

    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
